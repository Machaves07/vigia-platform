"""El paquete mensual se genera desde que la zona opera y un mes fallido no frena (O-94).

Sobre el mismo mundo que ``test_monthly_package_task`` (PostgreSQL 16, LocalStack y un punto de
control real), pero con el puerto de métricas **real** (``ProgramMetricsService``), como en la
plataforma instalada: ese puerto rechaza un mes que terminó antes de existir la zona
(``MetricsRequestInvalid``). Con la tarea de antes, la recuperación de 36 meses empezaba por un mes
así, fallaba siempre en el primero, dejaba la fila en ``generating`` y abandonaba la zona: nunca
llegaba a los meses de verdad.

- ``m_desde_hace_36_meses``: la zona empezó a operar en noviembre de 2026; el 01-01-2027, con
  ``monthly_package_generation_day = 1``, se sellan noviembre y diciembre de 2026 y no se reclama
  ningún mes anterior;
- ``m_sella_fuera_de_orden``: si un mes falla, el siguiente de la zona espera a que se selle (sus
  compromisos vienen del mes anterior sellado); al día siguiente van los dos, en orden;
- ``m_filas_viejas_estorban``: una fila de un mes anterior a la operación, atascada en
  ``generating`` (como las de 2023 del ensayo), no se vuelve a reclamar ni impide sellar los meses
  de verdad;
- ``m_zona_sin_activar``: una zona que nunca tuvo el uso aprobado no genera ningún paquete;
- **«Cuenta desde»** (A-152): con ``counts_from``, el primer informe es el del mes de esa fecha y
  cuenta solo desde ella; el mes anterior, que se sellaría ese mismo día, ni se reclama.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import pytest

from tests.integration.test_monthly_package_task import World, world
from tests.laz_support import LoopOrganization
from tests.ledger_clock_support import ledger_clock
from vigia_platform.accreditation.exposure.service import ExposureService
from vigia_platform.accreditation.metrics.service import (
    MetricsRequestInvalid,
    ProgramMetricsService,
)
from vigia_platform.accreditation.monthly.package import MonthlyPackageComposer
from vigia_platform.accreditation.monthly.task import MonthlyPackageTask
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository

pytestmark = pytest.mark.integration

__all__ = ["world"]

_CREATED = datetime(2026, 1, 1, tzinfo=UTC)
_ACTIVATED = datetime(2026, 11, 11, 17, tzinfo=UTC)
_NEW_YEAR = datetime(2027, 1, 1, 14, tzinfo=UTC)
"""El 01-01-2027 a las 09:00 de Bogotá."""


def _metrics(world: World) -> ProgramMetricsService:
    """El puerto de métricas de la plataforma, con su exposición, como en ``registration``."""
    database: Any = world.database
    sessions = world.loop.stack.authz.sessions
    ports = catalog_query_ports(database)
    exposure = ExposureService(
        database=database,
        authorizer=world.loop.stack.authz.authorizer,
        catalog=ports.catalog,
        gates=ports.gates,
        coverage=CoverageService(database=database, audit=sessions.audit, clock=sessions.clock),
        settings=PostgresLoopConfigurationRepository(database),
        clock=sessions.clock,
    )
    return ProgramMetricsService(
        database=database,
        authorizer=world.loop.stack.authz.authorizer,
        exposure=exposure,
        clock=sessions.clock,
    )


def _task(world: World, composer: MonthlyPackageComposer | None = None) -> MonthlyPackageTask:
    """La tarea con su recuperación de siempre (36 meses) y el puerto de métricas real."""
    if composer is None:
        composer = world.composer()
        composer._program_metrics = _metrics(world)
    return MonthlyPackageTask(
        config=world.config, repository=world.repository, composer=composer, clock=world.clock
    )


def _activated_zone(world: World, *, activated: datetime | None = _ACTIVATED) -> LoopOrganization:
    """Una zona creada el 01-01-2026 cuyo uso se aprueba en ``activated`` (``None``: nunca)."""
    world.clock.set(_CREATED)
    organization = LoopOrganization(world.loop.stack.site(usage_approved=False))
    world.configure(organization, monthly_package_generation_day=1)
    world.grant_coordinator(organization)
    if activated is not None:
        world.loop.stack.usage(organization.site, approved=True, at=activated)
        # Algo en la cadena de la planta (sin ello, ``MonthlyPackageUnsealable``).
        world.clock.set(datetime(2026, 12, 3, tzinfo=UTC))
        world.loop.ingest_finding(organization)
    return organization


def _run(world: World, organization: LoopOrganization, task: MonthlyPackageTask) -> None:
    context = world.loop.event_context(organization)

    async def run_once() -> None:
        async with world.database.transaction(context) as transaction:
            await task(transaction)

    world.loop.stack.run(run_once())


def _rows(world: World, organization: LoopOrganization) -> dict[str, str]:
    return {
        row["period"].strftime("%Y-%m"): row["state"]
        for row in world.sealed_rows(organization.zone_id)
    }


def test_m_desde_hace_36_meses_december_2026_is_sealed_on_new_year(world: World) -> None:
    organization = _activated_zone(world)
    world.clock.set(_NEW_YEAR)

    _run(world, organization, _task(world))

    # Ningún mes anterior a la operación se reclama: ni una fila de 2024 ni de 2025.
    assert _rows(world, organization) == {"2026-11": "sealed", "2026-12": "sealed"}
    assert world.produced_periods(organization.zone_id) == ["2026-11", "2026-12"]


def test_m_dia_de_generacion_december_waits_for_its_day(world: World) -> None:
    """El 31-12-2026 diciembre aún no vence: solo noviembre."""
    organization = _activated_zone(world)
    world.clock.set(datetime(2026, 12, 31, 20, tzinfo=UTC))

    _run(world, organization, _task(world))

    assert _rows(world, organization) == {"2026-11": "sealed"}


def test_m_sella_fuera_de_orden_the_next_month_waits_for_the_failed_one(world: World) -> None:
    organization = _activated_zone(world)
    world.clock.set(_NEW_YEAR)
    composer = world.composer()
    composer._program_metrics = _metrics(world)
    real = composer.compose_and_seal

    async def failing(context: Any, zone: Any, period: str, *args: Any, **more: Any) -> Any:
        if period == "2026-11":
            raise RuntimeError("fallo sintético de noviembre")
        return await real(context, zone, period, *args, **more)

    composer.compose_and_seal = failing  # type: ignore[method-assign]
    _run(world, organization, _task(world, composer))

    # Diciembre no se sella antes que noviembre: perdería los compromisos de noviembre.
    assert _rows(world, organization) == {}

    # Al día siguiente, sin el fallo, van los dos y en orden.
    world.clock.set(datetime(2027, 1, 2, 14, tzinfo=UTC))
    _run(world, organization, _task(world))
    assert _rows(world, organization) == {"2026-11": "sealed", "2026-12": "sealed"}
    assert world.produced_periods(organization.zone_id) == ["2026-11", "2026-12"]


def test_m_filas_viejas_estorban_a_stuck_old_row_is_left_alone(world: World) -> None:
    organization = _activated_zone(world)
    zone = world.zone(organization)
    context = world.loop.event_context(organization)

    # Una fila de un mes anterior a la operación, reclamada y nunca sellada (como las de 2023).
    async def stuck() -> None:
        async with world.database.transaction(context) as transaction:
            await world.repository.claim(
                transaction,
                package_id=uuid.uuid4(),
                plant_id=zone.plant_id,
                zone_id=zone.zone_id,
                period="2024-01",
                generated_at=datetime(2026, 12, 1, 4, tzinfo=UTC),
            )

    world.loop.stack.run(stuck())
    world.clock.set(_NEW_YEAR)

    _run(world, organization, _task(world))

    rows = _rows(world, organization)
    assert rows == {"2024-01": "generating", "2026-11": "sealed", "2026-12": "sealed"}
    (old,) = world.loop.stack.fetch(
        "SELECT generated_at FROM accreditation.monthly_package WHERE zone_id = $1"
        " AND period = DATE '2024-01-01'",
        zone.zone_id,
    )
    # No se volvió a reclamar: conserva la hora de su intento de entonces.
    assert old["generated_at"] == datetime(2026, 12, 1, 4, tzinfo=UTC)


def test_m_zona_sin_activar_never_generates(world: World) -> None:
    organization = _activated_zone(world, activated=None)
    # Una decisión sobre el uso que no fue aprobarlo (revocado) tampoco cuenta como operar.
    world.loop.stack.usage(organization.site, approved=False, at=_ACTIVATED)
    world.clock.set(_NEW_YEAR)

    _run(world, organization, _task(world))

    assert _rows(world, organization) == {}


def test_the_reproduction_the_old_catchup_starts_before_the_zone_existed(world: World) -> None:
    """La causa, aislada: el puerto real de métricas rechaza un mes anterior a la zona, que es por
    donde empezaba la recuperación de 36 meses."""
    organization = _activated_zone(world)
    world.clock.set(_NEW_YEAR)
    context = world.loop.event_context(organization)
    with pytest.raises(MetricsRequestInvalid):
        world.loop.stack.run(_metrics(world).snapshot(context, organization.zone_id, "2024-01"))


# --- «Cuenta desde» (A-152): el primer informe es el del mes de la fecha -------------------------

_RUN_OF_JANUARY_1: Final = datetime(2027, 1, 2, 4, tzinfo=UTC)
"""La pasada de las 04:00 UTC del 2 de enero: las 23:00 del 1 de enero en Bogotá."""
_RUN_OF_FEBRUARY_1: Final = datetime(2027, 2, 2, 4, tzinfo=UTC)


def _counts_from(world: World, organization: LoopOrganization, day: date | None) -> None:
    world.loop.stack.execute(
        "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1", organization.zone_id, day
    )


def _december_zone(world: World) -> LoopOrganization:
    return _activated_zone(world, activated=datetime(2026, 12, 2, 17, tzinfo=UTC))


def test_december_is_never_generated_nor_sealed_and_january_is_the_first(world: World) -> None:
    dated, plain = _december_zone(world), _december_zone(world)
    _counts_from(world, dated, date(2027, 1, 1))
    # La víspera, a las 23:00 locales del 31: todavía no toca ningún informe.
    world.clock.set(datetime(2027, 1, 1, 4, tzinfo=UTC))
    _run(world, dated, _task(world))
    assert _rows(world, dated) == {}

    # El día en que diciembre se sellaría: la zona sin fecha lo sella; la otra, ni lo reclama.
    world.clock.set(_RUN_OF_JANUARY_1)
    for organization in (dated, plain):
        _run(world, organization, _task(world))
    assert _rows(world, plain) == {"2026-12": "sealed"}
    assert _rows(world, dated) == {}
    assert world.produced_periods(dated.zone_id) == []

    # Los días siguientes tampoco, y el primero es enero.
    for moment in (_RUN_OF_JANUARY_1 + timedelta(days=9), _RUN_OF_FEBRUARY_1):
        world.clock.set(moment)
        _run(world, dated, _task(world))
    assert _rows(world, dated) == {"2027-01": "sealed"}
    assert world.produced_periods(dated.zone_id) == ["2027-01"]


def test_the_reports_respect_a_date_from_the_moment_it_is_set(world: World) -> None:
    """La única excepción a «hasta que llega no cambia nada»: un mes sellado no se rehace, así que
    ningún informe anterior al mes de la fecha se genera, aunque la fecha aún no haya llegado."""
    organization = _activated_zone(world)
    _counts_from(world, organization, date(2027, 2, 1))
    world.clock.set(_NEW_YEAR)
    _run(world, organization, _task(world))
    assert _rows(world, organization) == {}


@pytest.mark.parametrize("moved", ["en diciembre", "en enero"])
def test_postponing_the_date_to_february_seals_neither_december_nor_january(
    world: World, moved: str
) -> None:
    organization = _december_zone(world)
    february = date(2027, 2, 1)
    _counts_from(world, organization, february if moved == "en diciembre" else date(2027, 1, 1))
    world.clock.set(_RUN_OF_JANUARY_1)
    _run(world, organization, _task(world))
    _counts_from(world, organization, february)
    for moment in (
        _RUN_OF_JANUARY_1 + timedelta(days=1),
        _RUN_OF_JANUARY_1 + timedelta(days=9),
        _RUN_OF_FEBRUARY_1,
    ):
        world.clock.set(moment)
        _run(world, organization, _task(world))
        assert _rows(world, organization) == {}, moment
    # El primero es febrero.
    world.clock.set(datetime(2027, 3, 2, 4, tzinfo=UTC))
    _run(world, organization, _task(world))
    assert _rows(world, organization) == {"2027-02": "sealed"}


def test_the_run_reads_the_time_once(world: World) -> None:
    """La pasada empieza un instante antes de la medianoche del 1 de febrero en la planta y termina
    después: es la de enero, para todas sus zonas y para toda la cuenta."""
    organization = _december_zone(world)
    _counts_from(world, organization, date(2027, 1, 1))
    midnight = datetime(2027, 2, 1, 5, tzinfo=UTC)
    task = _task(world)
    task._clock = _Ticking(midnight - timedelta(milliseconds=1))  # type: ignore[assignment]
    _run(world, organization, task)
    assert _rows(world, organization) == {}


class _Ticking:
    """Un reloj que avanza un segundo en cada lectura."""

    def __init__(self, at: datetime) -> None:
        self.at = at

    def now(self) -> datetime:
        self.at += timedelta(seconds=1)
        return self.at - timedelta(seconds=1)


def _summary(world: World, organization: LoopOrganization, period: str) -> dict[str, Any]:
    (row,) = world.loop.stack.fetch(
        "SELECT ledger.vigia_bytes_to_jsonb(content)::text AS content FROM ledger.ledger_record"
        " WHERE record_type = 'monthly_package_produced' AND scope_zone_id = $1"
        " AND ledger.vigia_bytes_to_jsonb(content) ->> 'period' = $2",
        organization.zone_id,
        period,
    )
    content: dict[str, Any] = json.loads(row["content"])
    return content


def test_the_january_report_counts_only_from_the_date(world: World) -> None:
    """Un caso del ensayo que se confirma en enero, con el lazo abierto, no entra en el informe de
    enero: ni recibido, ni confirmado, ni abierto al cierre. El de después, sí."""
    start = datetime(2027, 1, 1, 5, tzinfo=UTC)
    stack = world.loop.stack
    reports = {}
    with ledger_clock(stack.execute, stack.fetch, world.clock.now()) as set_ledger:

        def at(moment: datetime) -> None:
            world.clock.set(moment)
            set_ledger(moment)

        for counted in (True, False):
            # Dada de alta en julio: el certificado de su nodo dura un año y se ingiere en enero.
            at(datetime(2026, 7, 1, tzinfo=UTC))
            organization = LoopOrganization(stack.site(usage_approved=False))
            world.configure(organization, monthly_package_generation_day=1)
            world.grant_coordinator(organization)
            activated = datetime(2026, 12, 11, 17, tzinfo=UTC)
            stack.usage(organization.site, approved=True, at=activated)
            if counted:
                _counts_from(world, organization, date(2027, 1, 1))
            # Las dos se clasifican en enero. La tercera pasó la víspera según su nodo, que lleva el
            # reloj atrasado: llegó el día 1, así que cuenta.
            findings = []
            for happened, received in (
                (start - timedelta(minutes=1), start - timedelta(seconds=10)),
                (start, start + timedelta(hours=1)),
                (start - timedelta(hours=1), start + timedelta(hours=7)),
            ):
                at(received)
                finding = world.loop.ingest_finding(
                    organization, started=happened, duration=timedelta(seconds=30)
                )
                assert world.loop.project(finding).applied
                findings.append(finding)
            for finding in findings:
                world.classify(finding)
            at(_RUN_OF_FEBRUARY_1)
            _run(world, organization, _task(world))
            assert "2027-01" in _rows(world, organization)
            reports[counted] = _summary(world, organization, "2027-01")

    def figures(report: dict[str, Any]) -> tuple[int, ...]:
        found = report["findings_summary"]
        return tuple(found[key] for key in ("received", "classified", "confirmed", "open_at_end"))

    assert figures(reports[True]) == (2, 2, 2, 2)
    assert figures(reports[False]) == (3, 3, 3, 3)
