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
- ``m_zona_sin_activar``: una zona que nunca tuvo el uso aprobado no genera ningún paquete.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from tests.integration.test_monthly_package_task import World, world
from tests.laz_support import LoopOrganization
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
