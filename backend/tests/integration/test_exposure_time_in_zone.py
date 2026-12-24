"""El indicador de exposición como tiempo en zona (A-153; BR-LAZ-118) sobre PostgreSQL 16 real como
``vigia_app``.

Con hallazgos ingresados por la ruta del nodo, proyectados y clasificados por el escritor real
(``tests/exposure_support.py``) y la línea de tiempo guionada:

- **dos hallazgos del mismo tramo** (otro estándar, las mismas horas) cuentan una vez; uno
  pendiente del mismo tramo no se declara aparte si ya está confirmado;
- **la espera de cierre es la del catálogo vigente al cierre** de cada episodio: uno cerrado con
  la versión de 3 s y otro con la de 30 s restan cada uno la suya;
- **un mes materializado con otra regla** se sirve tal cual hasta que ``ExposureService.recompute``
  lo recalcula: sin ``write`` no escribe nada; con él guarda la cifra nueva, materializada, y
  repetirlo deja lo mismo;
- **``vigia-admin recompute-exposure``**: ``--dry-run`` no escribe ni audita; confirmada, deja una
  entrada ``exposure_recomputed`` y la fila recalculada; un mes con el informe generándose o
  sellado no se toca, tampoco si el informe empieza entre la lectura y el guardado;
- **un episodio que cierra al borde del mes**: los dos meses ven la misma última detección.
- **un episodio de riesgo controlado** (A-154, D3) se lee para la cifra informativa de la serie,
  pero no mueve ni los confirmados ni los pendientes.

Solo datos generados; reloj simulado desde la hora de la base (retro 14).
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest

from tests.accreditation_db import AccreditationScope, monthly_package
from tests.exposure_support import ExposureStack, exposure_stack
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import LoopOrganization
from vigia_platform.accreditation.exposure.indicator import USAGE_NOTICE_ES
from vigia_platform.accreditation.exposure.repository import ExposureRepository
from vigia_platform.accreditation.exposure.service import ExposureMonthReported
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    ExitCode,
    Streams,
    build_parser,
    execute,
)
from vigia_platform.ledger.application.audit_writer import AuditWriter

pytestmark = pytest.mark.integration

_MS = timedelta(milliseconds=1)


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[ExposureStack]:
    with exposure_stack(postgres_endpoint, "exposure_time_in_zone") as built:
        yield built


@pytest.fixture
def closed(postgres_endpoint: PostgresEndpoint) -> Iterator[ExposureStack]:
    with exposure_stack(postgres_endpoint, "exposure_recompute") as built:
        yield built


def _closing_wait_since(
    stack: ExposureStack, organization: LoopOrganization, wait_ms: int, since: datetime
) -> None:
    """Una versión nueva del catálogo de la zona, vigente desde ``since``, con otra espera de
    cierre (``episode.grouping_window_ms``); la anterior queda sustituida en ese instante."""
    (current,) = stack.fetch(
        "SELECT catalog_version FROM catalog.zone_catalog_version"
        " WHERE zone_id = $1 AND superseded_at IS NULL",
        organization.zone_id,
    )
    version = int(current["catalog_version"])
    stack.execute(
        "UPDATE catalog.zone_catalog_version SET superseded_at = $3"
        " WHERE zone_id = $1 AND catalog_version = $2",
        organization.zone_id,
        version,
        since,
    )
    stack.execute(
        "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
        " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
        " payload, envelope, single_occupancy, aggregation_window_minutes, ledger_record_id)"
        " SELECT organization_id, plant_id, zone_id, catalog_version + 1, $3, issued_by,"
        " role_in_use, reason_es, ARRAY['episode'],"
        " jsonb_set(jsonb_set(payload, '{version}', to_jsonb(catalog_version + 1)),"
        " '{episode,grouping_window_ms}', to_jsonb($4::integer)),"
        " jsonb_set(envelope, '{payload,version}', to_jsonb(catalog_version + 1)),"
        " single_occupancy, aggregation_window_minutes, $5 FROM catalog.zone_catalog_version"
        " WHERE zone_id = $1 AND catalog_version = $2",
        organization.zone_id,
        version,
        since,
        wait_ms,
        uuid.uuid4(),
    )


def test_two_findings_of_the_same_segment_count_once(stack: ExposureStack) -> None:
    organization = stack.world.organization()
    context = stack.context(organization)
    started = stack.now() - timedelta(minutes=20)
    # El mismo tramo da un hallazgo por estándar: mismas horas, otro episodio.
    stack.finding(organization, started=started, duration=timedelta(seconds=30))
    stack.finding(organization, started=started, duration=timedelta(seconds=30))
    stack.finding(organization, started=started, duration=timedelta(seconds=30), confirmed=False)
    episodes = stack.fetch(
        "SELECT episode_id FROM loop.episode WHERE zone_id = $1", organization.zone_id
    )
    assert len(episodes) == 3

    # Sin nada guardado, ``recompute`` sin escribir lo dice y no deja fila.
    preview = stack.run(
        stack.service().recompute(context, organization.zone_id, stack.period(), write=False)
    )
    assert preview.before is None
    assert preview.after.confirmed_minutes == 0.45
    assert stack.rows(organization.zone_id) == []

    indicator = stack.run(stack.service().indicator(context, organization.zone_id, stack.period()))

    # 30 s de tramo menos la espera de cierre de 3 s: 27 s, una sola vez.
    assert indicator.confirmed_minutes == 0.45
    assert indicator.pending_classification_minutes == 0.0
    assert sum(bucket.confirmed_ms for bucket in indicator.hourly_distribution) == 27_000


def test_each_episode_subtracts_the_closing_wait_of_its_own_catalog_version(
    stack: ExposureStack,
) -> None:
    organization = stack.world.organization()
    context = stack.context(organization)
    now = stack.now()
    # Cierra con la versión de 3 s.
    stack.finding(organization, started=now - timedelta(minutes=20), duration=timedelta(seconds=30))
    # Desde hace 10 minutos rige una versión con 30 s de espera; este cierra con ella.
    _closing_wait_since(stack, organization, 30_000, now - timedelta(minutes=10))
    stack.finding(organization, started=now - timedelta(minutes=8), duration=timedelta(seconds=45))

    indicator = stack.run(stack.service().indicator(context, organization.zone_id, stack.period()))

    # 27 s (30 - 3) más 15 s (45 - 30).
    assert indicator.confirmed_minutes == 42 / 60
    assert sum(bucket.confirmed_ms for bucket in indicator.hourly_distribution) == 42_000


def _stale(stack: ExposureStack, organization: LoopOrganization, end: datetime) -> dict[str, Any]:
    """La fila materializada del mes reescrita como si viniera de otra regla (99 minutos)."""
    (row,) = stack.rows(organization.zone_id)
    buckets = [
        {"start_minute": index * 60, "width_minutes": 60, "confirmed_ms": 0} for index in range(24)
    ]
    buckets[0]["confirmed_ms"] = 99 * 60_000
    values = {
        "exposure_id": row["exposure_id"],
        "plant_id": organization.plant_id,
        "zone_id": organization.zone_id,
        "period": row["period"],
        "status": "computed",
        "confirmed_minutes": 99.0,
        "pending_classification_minutes": 0.0,
        "observable_coverage_percent": 100.0,
        "coverage_timeline_ref": json.loads(row["coverage_timeline_ref"])
        if isinstance(row["coverage_timeline_ref"], str)
        else row["coverage_timeline_ref"],
        "hourly_distribution": buckets,
        "partial_reason_es": None,
        "usage_notice_es": USAGE_NOTICE_ES,
        "computed_at": row["materialized_at"],
        "recomputed_at": None,
        "inputs_digest": row["inputs_digest"],
    }
    repository = stack.service()._repository

    async def save() -> Any:
        async with stack.database.transaction(stack.context(organization)) as transaction:
            return await repository.save(
                transaction, values=values, definitive=True, period_end=end
            )

    assert stack.run(save()) is not None
    (stale,) = stack.rows(organization.zone_id)
    assert float(stale["confirmed_minutes"]) == 99.0
    return stale


def _materialized_month(stack: ExposureStack) -> tuple[LoopOrganization, str, datetime]:
    """Un hallazgo confirmado de 30 s en un mes ya terminado y materializado."""
    organization = stack.world.a
    stack.finding(
        organization, started=stack.now() - timedelta(minutes=20), duration=timedelta(seconds=30)
    )
    period = stack.period()
    _, end = stack.bounds(period)
    stack.advance((end - stack.now()).total_seconds() + 3600)
    first = stack.run(
        stack.service().indicator(stack.context(organization), organization.zone_id, period)
    )
    assert first.confirmed_minutes == 0.45
    (row,) = stack.rows(organization.zone_id)
    assert row["materialized_at"] >= end
    return organization, period, end


def test_a_month_materialized_with_another_rule_is_recomputed_only_on_demand(
    closed: ExposureStack,
) -> None:
    organization, period, end = _materialized_month(closed)
    context = closed.context(organization)
    stale = _stale(closed, organization, end)
    # Materializado: se sirve tal cual, aunque la regla haya cambiado.
    served = closed.run(closed.service().indicator(context, organization.zone_id, period))
    assert served.confirmed_minutes == 99.0

    preview = closed.run(
        closed.service().recompute(context, organization.zone_id, period, write=False)
    )
    assert preview.before is not None and preview.before.confirmed_minutes == 99.0
    assert preview.after.confirmed_minutes == 0.45
    assert closed.rows(organization.zone_id) == [stale]

    closed.advance(60)
    done = closed.run(closed.service().recompute(context, organization.zone_id, period, write=True))
    assert done.after.confirmed_minutes == 0.45
    (row,) = closed.rows(organization.zone_id)
    assert float(row["confirmed_minutes"]) == 0.45
    assert row["materialized_at"] >= end
    assert row["recomputed_at"] is None
    assert row["materialized_at"] > stale["materialized_at"]
    assert (
        closed.run(closed.service().indicator(context, organization.zone_id, period)) == done.after
    )

    again = closed.run(
        closed.service().recompute(context, organization.zone_id, period, write=True)
    )
    assert (again.before, again.after.confirmed_minutes) == (done.after, 0.45)
    assert len(closed.rows(organization.zone_id)) == 1


class _Database:
    """La base de la pila, sin que ``vigia-admin`` la cierre al terminar."""

    def __init__(self, database: Any) -> None:
        self._database = database

    def __getattr__(self, name: str) -> Any:
        return getattr(self._database, name)

    async def dispose(self) -> None:
        return None


class _Runtime:
    """Lo que usa la orden de ``AdminRuntime``."""

    def __init__(self, stack: ExposureStack) -> None:
        authz = stack.world.stack.authz
        self.database = _Database(stack.database)
        self.contexts = authz.contexts
        self.authorizer = authz.authorizer
        self.clock = authz.sessions.clock
        self.audit = AuditWriter(
            database=stack.database,
            clock=self.clock,
            provider_organization_id=authz.provider_organization_id,
        )


def _order(
    stack: ExposureStack, organization: LoopOrganization, *argv: str
) -> tuple[int, dict[str, Any]]:
    authz = stack.world.stack.authz
    runtime = _Runtime(stack)

    async def builder(_config: Any, _provider: uuid.UUID) -> Any:
        return runtime

    stdout, stderr = io.StringIO(), io.StringIO()
    arguments = build_parser().parse_args(
        [
            "recompute-exposure",
            *("--organization", str(organization.organization_id)),
            *("--zone", str(organization.zone_id)),
            *("--operator", str(authz.operator_id)),
            *argv,
        ]
    )
    config = AdminConfig.from_environ(
        {
            "VIGIA_ENVIRONMENT": "test",
            "VIGIA_PROVIDER_ORGANIZATION_ID": str(authz.provider_organization_id),
        }
    )
    code: int = stack.run(
        execute(arguments, config, builder, Streams(io.StringIO(), stdout, stderr))
    )
    text = stdout.getvalue().strip() or stderr.getvalue().strip().splitlines()[-1]
    return code, json.loads(text)


def _audited(stack: ExposureStack, organization: LoopOrganization) -> list[Any]:
    return [
        json.loads(row["filters"])
        for row in stack.fetch(
            "SELECT filters FROM shared.audit_entry WHERE operation = 'exposure_recomputed'"
            " AND resource_kind = 'zone' AND resource_id = $1 ORDER BY chain_sequence",
            organization.zone_id,
        )
    ]


def test_the_admin_order_recomputes_audited_and_never_touches_a_sealed_month(
    closed: ExposureStack,
) -> None:
    organization, period, end = _materialized_month(closed)
    stale = _stale(closed, organization, end)

    code, out = _order(closed, organization, "--dry-run")
    assert code == ExitCode.OK, out
    ((month,),) = [out["months"]]
    assert (month["period"], month["result"]) == (period, "would_recompute")
    assert month["before"]["confirmed_minutes"] == "99.000"
    assert closed.rows(organization.zone_id) == [stale]
    assert _audited(closed, organization) == []

    code, out = _order(closed, organization, "--yes")
    assert code == ExitCode.OK, out
    ((month,),) = [out["months"]]
    assert month["result"] == "recomputed"
    (row,) = closed.rows(organization.zone_id)
    assert abs(float(row["confirmed_minutes"]) - float(month["after"]["confirmed_minutes"])) < 1e-3
    assert float(row["confirmed_minutes"]) != 99.0
    assert _audited(closed, organization) == [
        {
            "organization_id": str(organization.organization_id),
            "zone_id": str(organization.zone_id),
            "periods": [period],
        }
    ]

    # Con el informe del mes sellado, la orden no lo recalcula ni audita nada más.
    scope = AccreditationScope(
        organization.organization_id,
        organization.plant_id,
        organization.zone_id,
        closed.world.stack.authz.operator_id,
    )
    sql, values = monthly_package(scope, closed.now(), period=row["period"])
    closed.execute(sql, *values)
    _stale(closed, organization, end)
    for state in ("generating", "sealed"):
        _report_state(closed, organization, row["period"], state)
        code, out = _order(closed, organization, "--yes", "--period", period)
        assert code == ExitCode.OK, out
        assert out["months"] == [{"period": period, "result": state}]
        (kept,) = closed.rows(organization.zone_id)
        assert float(kept["confirmed_minutes"]) == 99.0
    assert len(_audited(closed, organization)) == 1

    # Aunque la orden no lo viera (el informe empieza entre la lectura y el guardado), el
    # guardado del recálculo comprueba el informe en la misma sentencia y no escribe.
    for state in ("generating", "sealed"):
        _report_state(closed, organization, row["period"], state)
        with pytest.raises(ExposureMonthReported):
            closed.run(
                closed.service().recompute(
                    closed.context(organization), organization.zone_id, period, write=True
                )
            )
        (kept,) = closed.rows(organization.zone_id)
        assert float(kept["confirmed_minutes"]) == 99.0
    # Un informe fallido no bloquea: se puede recalcular.
    _report_state(closed, organization, row["period"], "failed")
    redone = closed.run(
        closed.service().recompute(
            closed.context(organization), organization.zone_id, period, write=True
        )
    )
    (kept,) = closed.rows(organization.zone_id)
    assert float(kept["confirmed_minutes"]) == redone.after.confirmed_minutes != 99.0


def _report_state(
    stack: ExposureStack, organization: LoopOrganization, period: Any, state: str
) -> None:
    stack.execute(
        "UPDATE accreditation.monthly_package SET state = $3 WHERE zone_id = $1 AND period = $2",
        organization.zone_id,
        period,
        state,
    )


def test_an_episode_closing_at_the_month_border_sees_the_same_last_detection(
    closed: ExposureStack,
) -> None:
    """Un episodio que cierra 10 s después del fin del mes, con 30 s de espera, y la zona perdida
    5 s después del fin: los dos meses ven que no hubo espera completa y no la restan. El primero
    lo sabe porque lee la línea un poco más allá de su fin."""
    organization = closed.world.organization()
    context = closed.context(organization)
    first = closed.period()
    _, end = closed.bounds(first)
    _closing_wait_since(closed, organization, 30_000, end - timedelta(hours=1))
    closed.advance((end - closed.now()).total_seconds() + 1200)
    closed.coverage.gaps.append((end + timedelta(seconds=5), end + timedelta(hours=2)))
    closed.finding(
        organization, started=end - timedelta(seconds=35), duration=timedelta(seconds=45)
    )
    second = closed.period()
    assert second != first

    before = closed.run(closed.service().indicator(context, organization.zone_id, first))
    after = closed.run(closed.service().indicator(context, organization.zone_id, second))

    # Sin restar la espera: los 35 s de antes del fin en el primero (restándola, serían 15 s) y,
    # en el segundo, los 5 s observables de después.
    assert before.confirmed_minutes == 35 / 60
    assert after.confirmed_minutes == 5 / 60


def test_a_controlled_risk_episode_is_read_but_never_moves_the_confirmed_nor_the_pending(
    stack: ExposureStack,
) -> None:
    organization = stack.world.organization()
    context = stack.context(organization)
    period = stack.period()
    start, end = stack.bounds(period)
    started = stack.now() - timedelta(minutes=20)
    stack.finding(organization, started=started, duration=timedelta(seconds=30))
    stack.finding(
        organization,
        started=started - timedelta(minutes=5),
        duration=timedelta(seconds=30),
        confirmed=False,
    )
    before = stack.run(
        stack.service().recompute(context, organization.zone_id, period, write=False)
    ).after
    # Un riesgo controlado que empieza antes y se solapa con lo confirmado: la serie solo le da
    # lo que queda libre (los 10 s anteriores).
    controlled = stack.finding(
        organization,
        started=started - timedelta(seconds=10),
        duration=timedelta(seconds=30),
        confirmed=False,
    )
    stack.execute(
        "UPDATE loop.finding_state SET current_classification_outcome = 'controlled_risk',"
        " classification_count = 1, lifecycle_state = 'controlled_risk'"
        " WHERE zone_id = $1 AND subject_kind = 'finding' AND subject_id = $2",
        organization.zone_id,
        controlled.subject_id,
    )

    async def read() -> tuple[Any, ...]:
        async with stack.database.transaction(context) as transaction:
            return await ExposureRepository().episodes(
                transaction,
                plant_id=organization.plant_id,
                zone_id=organization.zone_id,
                period_start=start,
                period_end=end,
            )

    outcomes = sorted(str(facts.classification_outcome) for facts in stack.run(read()))
    assert outcomes == ["None", "confirmed", "controlled_risk"]
    after = stack.run(
        stack.service().recompute(context, organization.zone_id, period, write=False)
    ).after
    assert (after.confirmed_minutes, after.pending_classification_minutes) == (
        before.confirmed_minutes,
        before.pending_classification_minutes,
    )
    assert (before.confirmed_minutes, before.pending_classification_minutes) == (0.45, 0.45)
