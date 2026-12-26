"""``vigia-admin check-exposure-coherence`` (A-154, E3) sobre PostgreSQL 16 real como ``vigia_app``.

Con un hallazgo ingresado por la ruta del nodo, proyectado y clasificado por el escritor real
(``tests/exposure_support.py``), lo visto en marcha del minuto (``fleet.zone_minute``) sembrado
igual que su tiempo en zona, el mes cerrado y su indicador materializado por el servicio real:

- **todo cuadra** (sale 0), la orden no escribe ni audita nada, y la salida legible es la misma
  que la de ``--json``; el día se corta en la hora de la planta (el caso es de las 21 h de Bogotá,
  ya otro día en UTC);
- **lo visto en marcha (A-139) difiere** del tiempo en zona: cuadra igual. Métricas (A-154, E5)
  y Proceso (A-154, E7) pliegan la serie, y lo visto en marcha sale aparte
  (``seen_running_ms``), sin mover la referencia;
- **una planta con turnos** (A-154, E7): cada turno de Proceso, con su exposición de la serie,
  cuadra con la referencia de su rato (``C4``), y un día cuyo turno de noche sigue abierto no se
  da por cerrado hasta que el turno termina;
- **1 ms más de pendientes** en el indicador guardado: sale 1 y lo nombra ``C1`` (sin tolerancia);
- el mismo mes con su **paquete sellado**: se informa y sale 0;
- **solo lee**: toda transacción del comprobador es ``READ ONLY`` y una escritura falla en la base;
  la cobertura real se lee sin la entrada ``coverage_read``;
- **falta un insumo** (zona inexistente o cobertura que no responde): sale 2.

Solo datos generados; reloj simulado desde la hora de la base (retro 14). Ningún tope de tiempo
decide el resultado y se comparan campos del JSON, nunca textos.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from tests.accreditation_db import AccreditationScope, monthly_package
from tests.exposure_support import SAME_ORIGIN, TIMEZONE, ExposureStack, exposure_stack
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import LoopOrganization
from vigia_platform.accreditation.coherence import admin, reader
from vigia_platform.accreditation.coherence.reader import ReadOnlyDatabase
from vigia_platform.accreditation.detail_codes import AccreditationDetailCode
from vigia_platform.accreditation.exposure.indicator import USAGE_NOTICE_ES
from vigia_platform.accreditation.exposure.time_in_zone_worker import EpisodeTimeInZoneWorker
from vigia_platform.accreditation.measured.controlled_days import ControlledDaysFromSeries
from vigia_platform.accreditation.measured.service import MeasuredExposure
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    ExitCode,
    Streams,
    build_parser,
    execute,
)
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME
from vigia_platform.ledger.application.coverage import CoverageZoneNotFound
from vigia_platform.loop.application.history import ClosedFindingsService
from vigia_platform.loop.domain.zone_exposure import RULE_VERSION
from vigia_platform.shared.cpu_pool import CpuPool

pytestmark = pytest.mark.integration

_MS = timedelta(milliseconds=1)
_PLANT = ZoneInfo(TIMEZONE)


@pytest.fixture
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[ExposureStack]:
    with exposure_stack(postgres_endpoint, "exposure_coherence") as built:
        yield built


# --- siembra ---------------------------------------------------------------------------------


def _to_the_evening(stack: ExposureStack) -> None:
    """El reloj a las 21:30 de la planta: el caso de las 21:10 ya es otro día en UTC (-05:00)."""
    local = stack.now().astimezone(_PLANT)
    target = datetime.combine(local.date(), time(21, 30), tzinfo=_PLANT)
    if target <= local:
        target += timedelta(days=1)
    stack.advance((target - local).total_seconds())


def _closing_wait(stack: ExposureStack, organization: LoopOrganization) -> timedelta:
    (row,) = stack.fetch(
        "SELECT CAST(payload -> 'episode' ->> 'grouping_window_ms' AS integer) AS wait"
        " FROM catalog.zone_catalog_version WHERE zone_id = $1 AND superseded_at IS NULL",
        organization.zone_id,
    )
    return int(row["wait"]) * _MS


def _seen_running(
    stack: ExposureStack,
    organization: LoopOrganization,
    entered: datetime,
    last_seen: datetime,
    change_ms: int,
) -> None:
    """Lo visto en marcha de cada minuto, igual a lo que el tiempo en zona tiene en él (A-139),
    más ``change_ms`` en el primero."""
    cursor, first = entered, True
    while cursor < last_seen:
        minute = cursor - timedelta(seconds=cursor.second, microseconds=cursor.microsecond)
        until = min(last_seen, minute + timedelta(minutes=1))
        presence = (until - cursor) // _MS + (change_ms if first else 0)
        stack.execute(
            "INSERT INTO fleet.zone_minute (organization_id, plant_id, zone_id, node_id, minute,"
            " row_id, received_at, catalog_version, running_ms, presence_ms, presence_running_ms,"
            ' entries, "values", heartbeat_id) VALUES ($1, $2, $3, $4, $5, gen_random_uuid(),'
            " $5, 1, 60000, $6, $6, 1, '{}', gen_random_uuid())",
            organization.organization_id,
            organization.plant_id,
            organization.zone_id,
            organization.site.node_id,
            minute,
            presence,
        )
        cursor, first = until, False


def _seed(
    stack: ExposureStack,
    organization: LoopOrganization,
    *,
    change_ms: int = 0,
    single: bool = False,
    hard_signal: bool = True,
    controlled: bool = False,
) -> tuple[date, str, int]:
    """Un caso confirmado de 30 s a las 21:10 de la planta, lo visto en marcha de sus minutos y
    el mes cerrado con su indicador materializado. Devuelve el día, el mes y el tiempo en zona.

    El mundo del lazo marca sus hallazgos como de zona unipersonal (``single_occupancy_zone``), y
    Métricas y las listas agregan entonces toda la zona (BR-LAZ-06). Sin ``single``, la marca se
    quita: la zona sale al minuto. Sin ``hard_signal``, todas las señales de la zona pasan a
    auxiliares antes de cerrar el mes: el indicador no es calculable y no se guarda."""
    _to_the_evening(stack)
    finding = stack.finding(
        organization, started=stack.now() - timedelta(minutes=20), duration=timedelta(seconds=30)
    )
    if not single:
        stack.execute(
            "UPDATE loop.finding_state SET single_occupancy_zone = false"
            " WHERE zone_id = $1 AND subject_id = $2",
            organization.zone_id,
            finding.subject_id,
        )
    if controlled:
        # Un riesgo controlado de 25 s diez minutos antes, en el mismo día de la planta.
        other = stack.finding(
            organization,
            started=stack.now() - timedelta(minutes=30),
            duration=timedelta(seconds=25),
            confirmed=False,
        )
        stack.execute(
            "UPDATE loop.finding_state SET current_classification_outcome = 'controlled_risk',"
            " classification_count = 1, lifecycle_state = 'controlled_risk',"
            " single_occupancy_zone = false"
            " WHERE zone_id = $1 AND subject_kind = 'finding' AND subject_id = $2",
            organization.zone_id,
            other.subject_id,
        )
    episode = stack.world.episode(finding)
    assert episode is not None
    entered = episode["started_at"]
    last_seen = episode["ended_at"] - _closing_wait(stack, organization)
    _seen_running(stack, organization, entered, last_seen, change_ms)
    day = entered.astimezone(_PLANT).date()
    assert entered.astimezone(ZoneInfo("UTC")).date() != day  # el día de la planta no es el UTC
    period = stack.period(entered)
    _, end = stack.bounds(period)
    if not hard_signal:
        stack.set_signal_roles(organization, "auxiliary")
    stack.advance((end - stack.now()).total_seconds() + 3600)
    indicator = stack.run(
        stack.service().indicator(stack.context(organization), organization.zone_id, period)
    )
    _fill_time_in_zone(stack, organization, period)
    time_in_zone = (last_seen - entered) // _MS
    expected = time_in_zone / 60_000 if hard_signal else None
    assert indicator.confirmed_minutes == expected
    return day, period, time_in_zone


def _fill_time_in_zone(stack: ExposureStack, organization: LoopOrganization, period: str) -> None:
    """La fila de ``loop.episode_time_in_zone`` del caso (A-154, E4), con el trabajador real y la
    línea de tiempo guionada de la pila, como la deja el relleno tras cerrar el mes."""
    worker = EpisodeTimeInZoneWorker(
        database=stack.database,
        exposure=stack.service(),
        clock=stack.world.stack.authz.sessions.clock,
    )
    fill = stack.run(
        worker.fill(
            stack.context(organization),
            zone_id=organization.zone_id,
            plant_id=organization.plant_id,
            timezone=TIMEZONE,
            months=(period,),
            write=True,
        )
    )
    assert fill.missing == []
    assert fill.episodes == fill.inserted >= 1


def _rewrite_pending(
    stack: ExposureStack, organization: LoopOrganization, period: str, pending_ms: int
) -> None:
    """La fila materializada del mes con ``pending_ms`` de pendientes (como si viniera de otra
    regla), por el repositorio real."""
    (row,) = stack.rows(organization.zone_id)
    _, end = stack.bounds(period)
    values = {
        "exposure_id": row["exposure_id"],
        "plant_id": organization.plant_id,
        "zone_id": organization.zone_id,
        "period": row["period"],
        "status": row["status"],
        "confirmed_minutes": float(row["confirmed_minutes"]),
        "pending_classification_minutes": pending_ms / 60_000,
        "observable_coverage_percent": float(row["observable_coverage_percent"]),
        "coverage_timeline_ref": json.loads(row["coverage_timeline_ref"])
        if isinstance(row["coverage_timeline_ref"], str)
        else row["coverage_timeline_ref"],
        "hourly_distribution": json.loads(row["hourly_distribution"])
        if isinstance(row["hourly_distribution"], str)
        else row["hourly_distribution"],
        "partial_reason_es": row["partial_reason_es"],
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


def _writes(stack: ExposureStack) -> dict[str, int]:
    """Cuántas filas hay en lo que el comprobador podría tocar (como superusuario)."""
    counts = {}
    for table in (
        "shared.audit_entry",
        "ledger.ledger_record",
        "accreditation.exposure_indicator",
        "accreditation.program_metric_snapshot",
        "accreditation.monthly_package",
    ):
        (row,) = stack.fetch(f"SELECT count(*) AS n FROM {table}")  # noqa: S608
        counts[table] = int(row["n"])
    return counts


# --- la orden ---------------------------------------------------------------------------------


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


def _order(
    stack: ExposureStack, *argv: str, as_json: bool = True
) -> tuple[int, Any, list[dict[str, Any]]]:
    authz = stack.world.stack.authz
    runtime = _Runtime(stack)

    async def builder(_config: Any, _provider: uuid.UUID) -> Any:
        return runtime

    stdout, stderr = io.StringIO(), io.StringIO()
    arguments = build_parser().parse_args(
        ["check-exposure-coherence", *argv, *(("--json",) if as_json else ())]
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
    errors = [json.loads(line) for line in stderr.getvalue().splitlines() if line.startswith("{")]
    out = stdout.getvalue()
    return code, json.loads(out) if as_json else out, errors


def _range(organization: LoopOrganization, day: date) -> tuple[str, ...]:
    return (
        *("--from", day.isoformat()),
        *("--to", day.isoformat()),
        *("--organization", str(organization.organization_id)),
        *("--zone", str(organization.zone_id)),
    )


@pytest.fixture
def scripted(stack: ExposureStack, monkeypatch: pytest.MonkeyPatch) -> ExposureStack:
    """La orden con la línea de tiempo guionada de la pila (observable salvo sus huecos)."""
    monkeypatch.setattr(reader, "UnauditedCoverage", lambda **_: stack.coverage)
    return stack


def _checks(output: dict[str, Any]) -> dict[str, str]:
    return {row["check"]: row["status"] for row in output["checks"]}


def _discrepancies(output: dict[str, Any], key: str = "discrepancies") -> list[tuple[Any, ...]]:
    return [
        (d["check"], d["view"], d["part"], d["expected"], d["found"], d["difference_ms"])
        for d in output[key]
    ]


# --- pruebas -----------------------------------------------------------------------------------


def test_coherent_data_exits_0_reads_only_and_says_the_same_in_both_outputs(
    scripted: ExposureStack,
) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, period, time_in_zone = _seed(stack, organization)
    before = _writes(stack)

    code, output, errors = _order(stack, *_range(organization, day))

    assert (code, errors) == (ExitCode.OK, []), output["discrepancies"]
    assert (output["result"], output["exit_code"], output["rule"]) == ("coherent", 0, RULE_VERSION)
    assert output["discrepancies"] == [] and output["sealed"] == []
    assert output["missing_inputs"] == []
    statuses = _checks(output)
    for check in ("C1", "C2", "C3", "C5", "C6", "C7", "C8", "C13", "C14"):
        assert statuses[check] == "ok", check
    ((zone,),) = [output["zones"]]
    ((summary,),) = [zone["days"]]
    assert summary["day"] == day.isoformat()
    assert summary["reference"] == {
        "confirmed_ms": time_in_zone,
        "pending_ms": 0,
        "controlled_ms": 0,
    }
    assert summary["seen_running_ms"] == time_in_zone
    # Solo lee: ni una fila nueva en la auditoría, la cadena ni lo guardado.
    assert _writes(stack) == before

    text_code, shown, _ = _order(stack, *_range(organization, day), as_json=False)
    assert text_code == ExitCode.OK
    assert shown == admin.render_text(output)
    assert period == f"{day:%Y-%m}"


def test_where_seen_running_differs_it_is_measured_apart_from_the_exposure(
    scripted: ExposureStack,
) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, _, time_in_zone = _seed(stack, organization, change_ms=-100)

    code, output, errors = _order(stack, *_range(organization, day))

    # A-154, E5 y E7: Métricas y Proceso pliegan la serie; lo visto en marcha no los mueve.
    assert (code, errors) == (ExitCode.OK, []), output["discrepancies"]
    assert output["result"] == "coherent"
    assert _discrepancies(output) == []
    assert _checks(output)["C13"] == "ok"
    # Lo visto en marcha sale aparte, con su nombre; la exposición sigue siendo el tiempo en zona.
    ((zone,),) = [output["zones"]]
    ((summary,),) = [zone["days"]]
    assert summary["reference"]["confirmed_ms"] == time_in_zone
    assert summary["seen_running_ms"] == time_in_zone - 100
    # La misma Métricas que sirve la consola: la exposición del día, de su resumen y de la
    # observación es el tiempo en zona; lo visto en marcha, aparte y con su nombre.
    report, summary_report = _metrics(stack, organization, day)
    ((zone_day,),) = [report.zones[0].days]
    assert zone_day.in_zone is not None
    figures = zone_day.in_zone.figures
    assert (figures.status.value, figures.confirmed_ms, figures.pending_ms) == (
        "computed",
        time_in_zone,
        0,
    )
    assert sum(hour.totals.confirmed_ms for hour in zone_day.in_zone.hours) == time_in_zone
    assert zone_day.totals.seen_running_ms == time_in_zone - 100
    ((observation,),) = [zone_day.observations]
    assert observation.in_zone is not None
    assert (observation.in_zone.time_in_zone_ms, observation.in_zone.counted_ms) == (
        time_in_zone,
        time_in_zone,
    )
    assert observation.exposure_ms == time_in_zone - 100
    ((summary_day,),) = [summary_report.zones[0].period.days]
    assert summary_day.in_zone == figures


def _metrics(
    stack: ExposureStack, organization: LoopOrganization, day: date, last: date | None = None
) -> tuple[Any, Any]:
    """El día (o ``[day, last]``) y el resumen de Métricas con el servicio de producción, la
    cobertura guionada de la pila y su reloj (A-154, E5)."""
    clock = stack.world.stack.authz.sessions.clock
    measured = MeasuredExposure(
        database=stack.database,
        authorizer=stack.world.stack.authz.authorizer,
        catalog=catalog_query_ports(stack.database).catalog,
        exposure=stack.service(),
        clock=clock,
        pool=CpuPool(clock, max_workers=1),
    )
    context = stack.context(organization)
    until = day if last is None else last
    report = stack.run(
        measured.report(context, first_day=day, last_day=until, zone_id=organization.zone_id)
    )
    summary = stack.run(
        measured.summary(context, first_day=day, last_day=until, zone_ids=[organization.zone_id])
    )
    return report, summary


def test_the_lists_and_the_stored_row_square_c7_and_c8_to_the_millisecond(
    scripted: ExposureStack,
) -> None:
    """A-154, E4: las listas leen la fila guardada de cada episodio (``loop.episode_time_in_zone``),
    así que C7 cuadra con ella; 1 ms de menos en lo que aporta la fila lo nombran C7 en las listas y
    C8 en la fila, sin tolerancia, y la referencia no se mueve."""
    stack = scripted
    organization = stack.world.organization()
    day, _, time_in_zone = _seed(stack, organization)
    statuses = _checks(_order(stack, *_range(organization, day))[1])
    assert (statuses["C7"], statuses["C8"]) == ("ok", "ok")
    stack.execute(
        "UPDATE loop.episode_time_in_zone SET counted_ms = counted_ms - 1 WHERE zone_id = $1",
        organization.zone_id,
    )

    code, output, _ = _order(stack, *_range(organization, day))

    assert code == ExitCode.FAILURE
    found = {(d[0], d[1], d[2].split(":")[0]): d[3:] for d in _discrepancies(output)}
    assert found == {
        ("C7", "listas", "aporte"): (time_in_zone, time_in_zone - 1, -1),
        ("C8", "tiempo_en_zona_guardado", "aporte"): (time_in_zone, time_in_zone - 1, -1),
    }


def test_one_millisecond_of_pending_in_the_stored_month_is_named_c1(
    scripted: ExposureStack,
) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, period, _ = _seed(stack, organization)
    _rewrite_pending(stack, organization, period, 1)

    code, output, _ = _order(stack, *_range(organization, day))

    assert code == ExitCode.FAILURE
    assert _discrepancies(output) == [("C1", "indicador_mensual", "pending", 0, 1, 1)]
    assert output["discrepancies"][0]["period"] == period


def test_a_sealed_month_is_reported_and_never_fails(scripted: ExposureStack) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, period, _ = _seed(stack, organization)
    _rewrite_pending(stack, organization, period, 1)
    (row,) = stack.rows(organization.zone_id)
    scope = AccreditationScope(
        organization.organization_id,
        organization.plant_id,
        organization.zone_id,
        stack.world.stack.authz.operator_id,
    )
    sql, values = monthly_package(scope, stack.now(), period=row["period"])
    stack.execute(sql, *values)

    code, output, errors = _order(stack, *_range(organization, day))

    assert (code, errors) == (ExitCode.OK, [])
    assert output["discrepancies"] == []
    assert _discrepancies(output, "sealed") == [("C1", "indicador_mensual", "pending", 0, 1, 1)]
    assert {(p["period"], p["state"]) for p in output["packages"]} == {(period, "sealed")}
    c1 = next(row for row in output["checks"] if row["check"] == "C1")
    assert (c1["status"], c1["mismatches"], c1["sealed"]) == ("ok", 0, 1)


def test_a_single_occupancy_zone_gets_no_fine_grain_and_its_detail_is_measured(
    scripted: ExposureStack,
) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, _, time_in_zone = _seed(stack, organization, single=True)

    code, output, _ = _order(stack, *_range(organization, day))

    # Desde A-154 E7 el detalle no da la cifra de la observación en una zona unipersonal (D4,
    # R-EXP-9): todo cuadra, y el comprobador tampoco da nada más fino que el día.
    assert code == ExitCode.OK, _discrepancies(output)
    assert _discrepancies(output) == []
    assert _checks(output)["C12"] == "ok"
    ((zone,),) = [output["zones"]]
    assert zone["single_occupancy"] is True
    ((summary,),) = [zone["days"]]
    assert summary["reference"]["confirmed_ms"] == time_in_zone
    assert _checks(output)["C7"] == "not_applicable"
    assert _checks(output)["C13"] == "ok"


def test_every_transaction_of_the_checker_is_read_only(stack: ExposureStack) -> None:
    organization = stack.world.organization()
    database = ReadOnlyDatabase(stack.database)
    context = stack.context(organization)

    async def mode() -> str:
        async with database.transaction(context) as transaction:
            return str((await transaction.execute(text("SHOW transaction_read_only"))).scalar())

    async def write() -> None:
        async with database.transaction(context) as transaction:
            await transaction.execute(
                text("UPDATE accreditation.exposure_indicator SET status = status WHERE false")
            )

    assert stack.run(mode()) == "on"
    with pytest.raises(Exception) as raised:
        stack.run(write())
    states = set()
    error: BaseException | None = raised.value
    while error is not None:
        states.add(getattr(error, "sqlstate", None))
        states.add(getattr(getattr(error, "orig", None), "sqlstate", None))
        error = error.__cause__ or error.__context__
    assert "25006" in states  # read_only_sql_transaction


def test_the_real_coverage_is_read_without_audit_inside_read_only(stack: ExposureStack) -> None:
    """Con la cobertura real (``UnauditedCoverage``) la orden lee el mes de la zona sin escribir
    nada: ni una entrada ``coverage_read``, que en una transacción de solo lectura fallaría. Sin
    ningún caso ni minuto, todo cuadra. Un día que aún no terminó no se comprueba: falta el
    insumo."""
    organization = stack.world.organization()
    today = stack.now().astimezone(_PLANT).date()
    before = _writes(stack)

    code, output, errors = _order(stack, *_range(organization, today - timedelta(days=1)))

    assert (code, errors) == (ExitCode.OK, []), output
    assert output["discrepancies"] == []
    assert _writes(stack) == before

    code, output, errors = _order(stack, *_range(organization, today))

    assert code == 2, (output, errors)
    assert [m["detail_code"] for m in output["missing_inputs"]] == ["no_closed_day"]
    assert _writes(stack) == before


def test_without_hard_signal_every_view_must_say_not_computable(
    scripted: ExposureStack,
) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, _, _ = _seed(stack, organization, hard_signal=False)

    code, output, _ = _order(stack, *_range(organization, day))

    # Sin señal dura el indicador no guarda nada (D11), y Métricas (A-154, E5) y Proceso
    # (A-154, E7) dicen «no calculable», como el mensual.
    assert _discrepancies(output) == []
    assert code == ExitCode.OK
    report, _ = _metrics(stack, organization, day)
    ((zone_day,),) = [report.zones[0].days]
    assert zone_day.in_zone is not None
    assert zone_day.in_zone.figures.status.value == "not_computable"
    assert zone_day.in_zone.figures.confirmed_ms is None
    ((zone,),) = [output["zones"]]
    ((summary,),) = [zone["days"]]
    assert (summary["computable"], summary["reference"]) == (False, None)
    assert stack.rows(organization.zone_id) == []


def test_a_missing_input_exits_2(scripted: ExposureStack, monkeypatch: pytest.MonkeyPatch) -> None:
    stack = scripted
    organization = stack.world.organization()
    day, _, _ = _seed(stack, organization)
    unknown = (
        *("--from", day.isoformat()),
        *("--to", day.isoformat()),
        *("--organization", str(organization.organization_id)),
        *("--zone", str(uuid.uuid4())),
    )
    code, output, errors = _order(stack, *unknown)
    assert code == 2
    assert [error["error"] for error in errors] == ["exposure_input_missing"]
    assert "zone_not_found" in {m["detail_code"] for m in output["missing_inputs"]}

    class _Down:
        async def linea_de_tiempo(self, *_: Any, **__: Any) -> Any:
            raise CoverageZoneNotFound()

    monkeypatch.setattr(reader, "UnauditedCoverage", lambda **_: _Down())
    code, output, _ = _order(stack, *_range(organization, day))
    assert code == 2
    assert AccreditationDetailCode.COVERAGE_UNAVAILABLE.value in {
        m["detail_code"] for m in output["missing_inputs"]
    }
    assert output["discrepancies"] == []


# --- Proceso con turnos (A-154, E7) ------------------------------------------------------------


def _schedule(stack: ExposureStack, organization: LoopOrganization) -> None:
    """El horario de tres turnos de la planta (06:00, 14:00 y 22:00), vigente desde mucho antes."""
    stack.execute(
        "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
        " effective_from, set_by, reason_es, created_at) VALUES ($1, $2, 1, $3, $4, $5, $6, $4)"
        " ON CONFLICT DO NOTHING",
        organization.organization_id,
        organization.plant_id,
        json.dumps(
            [
                {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
                {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
                {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
            ]
        ),
        stack.now() - timedelta(days=400),
        stack.world.stack.authz.operator_id,
        "Horario de turnos sintético de la planta",
    )


def _shifts(
    stack: ExposureStack, organization: LoopOrganization, day: date, presence: int
) -> list[tuple[datetime, datetime]]:
    """Las tres filas del resumen por turno del día (como las escribe TASK-618), con lo visto en
    marcha del caso en T2."""
    starts = [datetime.combine(day, time(hour), tzinfo=_PLANT) for hour in (6, 14, 22)]
    spans = [(start, start + timedelta(hours=8)) for start in starts]
    for code, (start, end) in zip(("T1", "T2", "T3"), spans, strict=True):
        seen = presence if code == "T2" else 0
        stack.execute(
            "INSERT INTO fleet.zone_shift_summary (organization_id, plant_id, area_id, zone_id,"
            " shift_date, shift_code, shift_start, shift_end, schedule_version, minutes_expected,"
            " minutes_received, running_ms, presence_ms, presence_running_ms, entries,"
            " computed_at) VALUES ($1, $2, NULL, $3, $4, $5, $6, $7, 1, 480, 480, 28800000, $8,"
            " $8, 1, $7)",
            organization.organization_id,
            organization.plant_id,
            organization.zone_id,
            day,
            code,
            start,
            end,
            seen,
        )
    return spans


def test_with_shifts_each_shift_of_process_squares_with_the_reference_of_its_span(
    scripted: ExposureStack,
) -> None:
    """Proceso con turnos (A-154, E7): la exposición de cada turno es la serie cortada en su rato,
    la misma que la referencia (C4), y el día de Proceso, la suma de sus turnos (C13 y C14)."""
    stack = scripted
    organization = stack.world.organization()
    _schedule(stack, organization)
    day, _, time_in_zone = _seed(stack, organization)
    _shifts(stack, organization, day, time_in_zone)

    code, output, errors = _order(stack, *_range(organization, day))

    assert (code, errors) == (ExitCode.OK, []), output["discrepancies"]
    checks = {row["check"]: row for row in output["checks"]}
    assert checks["C4"]["status"] == "ok"
    assert checks["C4"]["compared"] == 3
    assert (checks["C13"]["status"], checks["C14"]["status"]) == ("ok", "ok")


def test_a_day_whose_night_shift_is_still_open_is_not_closed_in_process(
    scripted: ExposureStack,
) -> None:
    """Un turno de noche (22:00 a 06:00) sigue abierto pasada la medianoche: el día ya terminó en
    el calendario, pero en Proceso no está cerrado y no se compara hasta que el turno termina
    (A-154, E7)."""
    stack = scripted
    organization = stack.world.organization()
    _schedule(stack, organization)
    _to_the_evening(stack)
    finding = stack.finding(
        organization, started=stack.now() - timedelta(minutes=20), duration=timedelta(seconds=30)
    )
    stack.execute(
        "UPDATE loop.finding_state SET single_occupancy_zone = false"
        " WHERE zone_id = $1 AND subject_id = $2",
        organization.zone_id,
        finding.subject_id,
    )
    episode = stack.world.episode(finding)
    assert episode is not None
    entered = episode["started_at"]
    last_seen = episode["ended_at"] - _closing_wait(stack, organization)
    _seen_running(stack, organization, entered, last_seen, 0)
    day = entered.astimezone(_PLANT).date()
    spans = _shifts(stack, organization, day, (last_seen - entered) // _MS)
    night_end = spans[-1][1]
    # Pasada la medianoche de la planta, con T3 aún en curso.
    stack.advance((night_end - timedelta(hours=5) - stack.now()).total_seconds())
    _fill_time_in_zone(stack, organization, stack.period(entered))

    code, output, _ = _order(stack, *_range(organization, day))

    assert output["discrepancies"] == []
    assert all(zone["days"] == [] for zone in output["zones"])
    assert code == ExitCode.USAGE  # 2: falta un día cerrado que comprobar
    assert [m["detail_code"] for m in output["missing_inputs"]] == ["no_closed_day"]

    stack.advance((night_end - stack.now()).total_seconds() + 60)
    code, output, errors = _order(stack, *_range(organization, day))

    assert (code, errors) == (ExitCode.OK, []), output["discrepancies"]
    ((zone,),) = [output["zones"]]
    assert [summary["day"] for summary in zone["days"]] == [day.isoformat()]
    assert _checks(output)["C4"] == "ok"


# --- Ronda de la revisión del #444: el ensayo con una sola regla (B1) ---------------------------


def _counts_from_next_month(
    stack: ExposureStack, organization: LoopOrganization, period: str
) -> date:
    """La zona cuenta desde el día 1 del mes siguiente, y el reloj pasa a ese día ya cerrado; las
    filas del tiempo en zona se rehacen como las rehace el trabajador (cambió la marca del
    ensayo)."""
    _, end = stack.bounds(period)
    cut_day = end.astimezone(_PLANT).date()
    stack.execute(
        "UPDATE identity.zone SET counts_from = $1 WHERE zone_id = $2",
        cut_day,
        organization.zone_id,
    )
    stack.advance((end + timedelta(days=1, hours=2) - stack.now()).total_seconds())
    worker = EpisodeTimeInZoneWorker(
        database=stack.database,
        exposure=stack.service(),
        clock=stack.world.stack.authz.sessions.clock,
    )
    fill = stack.run(
        worker.fill(
            stack.context(organization),
            zone_id=organization.zone_id,
            plant_id=organization.plant_id,
            timezone=TIMEZONE,
            months=(period,),
            write=True,
        )
    )
    assert fill.missing == []
    return cut_day


def test_the_trial_month_alone_after_the_cut_is_trial_in_process(scripted: ExposureStack) -> None:
    """B1: el mes entero anterior al corte, pedido solo y ya llegado el corte. El mensual no lo
    corta (un periodo entero anterior se ve tal como fue), pero en Proceso lo anterior al instante
    desde el que cuenta la zona no suma y sale aparte: la referencia de C13 y C11 hace lo mismo."""
    stack = scripted
    organization = stack.world.organization()
    day, period, _ = _seed(stack, organization)
    _counts_from_next_month(stack, organization, period)

    code, output, _ = _order(stack, *_range(organization, day))

    assert [d for d in _discrepancies(output) if d[1] == "proceso_dia"] == []
    assert _checks(output)["C11"] == "ok"
    assert code == ExitCode.OK, _discrepancies(output)


def test_the_trial_is_the_same_whatever_the_range_crossing_the_cut(scripted: ExposureStack) -> None:
    """B1: dos meses que cruzan el corte dan, para el mismo día, lo mismo que pedir solo ese día
    (antes, cruzar el corte borraba el día de Proceso y el lector daba un C13 falso)."""
    stack = scripted
    organization = stack.world.organization()
    day, period, _ = _seed(stack, organization)
    cut_day = _counts_from_next_month(stack, organization, period)
    base = (
        "--organization",
        str(organization.organization_id),
        "--zone",
        str(organization.zone_id),
    )

    alone = _order(stack, "--from", day.isoformat(), "--to", day.isoformat(), *base)
    crossing = _order(stack, "--from", day.isoformat(), "--to", cut_day.isoformat(), *base)

    assert _discrepancies(crossing[1]) == _discrepancies(alone[1]) == []
    assert crossing[0] == alone[0] == ExitCode.OK
    ((zone,),) = [crossing[1]["zones"]]
    checked = [summary["day"] for summary in zone["days"]]
    assert {day.isoformat(), cut_day.isoformat()} <= set(checked)


def _indicators(
    stack: ExposureStack, who: Any, organization: LoopOrganization, first: date, last: date
) -> dict[str, Any]:
    """``GET /indicators/shifts`` de la zona por día, con ``ZoneIndicators`` y el
    ``ExposureService`` real de la pila (la cobertura guionada de la pila)."""
    from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
    from vigia_platform.fleet.adapters.http.zone_minutes import ZONE_INDICATORS_STATE_KEY
    from vigia_platform.fleet.application.zone_indicators import ZoneIndicators

    app = stack.client._transport.app  # type: ignore[attr-defined]
    setattr(
        app.state,
        ZONE_INDICATORS_STATE_KEY,
        ZoneIndicators(
            database=stack.database,
            authorizer=stack.world.stack.authz.authorizer,
            catalog=catalog_query_ports(stack.database).catalog,
            clock=stack.world.stack.authz.sessions.clock,
            exposure=stack.service(),
        ),
    )
    params = {
        "level": "zone",
        "id": str(organization.zone_id),
        "group_by": "day",
        "from": first.isoformat(),
        "to": last.isoformat(),
    }
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={who.value}"}
    response = stack.run(stack.client.get("/indicators/shifts", params=params, headers=headers))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_the_route_with_the_real_service_keeps_the_trial_apart_in_any_range(
    scripted: ExposureStack,
) -> None:
    """B1 por la ruta, con el ``ExposureService`` real: el día del ensayo pedido solo (un periodo
    entero anterior se ve completo) no suma ni entra en el porcentaje y sale en ``trial_ms``; un
    rango que cruza la fecha suma solo desde ella (A-152, punto 3). Lo que suma es lo mismo."""
    stack = scripted
    organization = stack.world.organization()
    day, period, time_in_zone = _seed(stack, organization)
    cut_day = _counts_from_next_month(stack, organization, period)
    who = stack.member(organization)

    alone = _indicators(stack, who, organization, day, day)
    crossing = _indicators(stack, who, organization, day, cut_day)

    (only,) = alone["groups"]
    in_zone = only["totals"]["in_zone"]
    assert (in_zone["counted_ms"], in_zone["trial_ms"]) == (0, time_in_zone), in_zone
    assert (in_zone["observable_ms"], in_zone["ratio"]) == (0, None)
    assert crossing["counts_from"] == cut_day.isoformat()
    assert [group["period"] for group in crossing["groups"]] == [cut_day.isoformat()]
    counted = sum(group["totals"]["in_zone"]["counted_ms"] for group in crossing["groups"])
    assert counted == in_zone["counted_ms"] == 0
    assert crossing["groups"][0]["totals"]["in_zone"]["trial_ms"] == 0


def test_the_controlled_risk_of_process_is_the_one_of_the_reference(
    scripted: ExposureStack,
) -> None:
    """C14 con riesgo controlado de verdad: Proceso lo da aparte (``controlled_ms``) y es el de la
    referencia del día (``controlado_aparte``)."""
    stack = scripted
    organization = stack.world.organization()
    day, _, _ = _seed(stack, organization, controlled=True)

    _, output, _ = _order(stack, *_range(organization, day))

    ((zone,),) = [output["zones"]]
    ((summary,),) = [zone["days"]]
    assert summary["reference"]["controlled_ms"] > 0
    assert [d for d in _discrepancies(output) if d[1] == "proceso_dia"] == []
    c14 = next(row for row in output["checks"] if row["check"] == "C14")
    assert (c14["status"], c14["compared"] >= 2) == ("ok", True)


def test_a_single_occupancy_day_waits_for_its_grace_in_process(scripted: ExposureStack) -> None:
    """BR-LAZ-06 en el lector: en una zona unipersonal el día de Proceso se compara solo cuando
    cerró con el margen de gracia (``CLOSED_GRACE``), como lo sirve la ruta."""
    stack = scripted
    organization = stack.world.organization()
    stack.set_single_occupancy(organization, 60)
    _to_the_evening(stack)
    finding = stack.finding(
        organization, started=stack.now() - timedelta(minutes=20), duration=timedelta(seconds=30)
    )
    episode = stack.world.episode(finding)
    assert episode is not None
    last_seen = episode["ended_at"] - _closing_wait(stack, organization)
    _seen_running(stack, organization, episode["started_at"], last_seen, 0)
    local = stack.now().astimezone(_PLANT)
    day = local.date()
    midnight = datetime.combine(day + timedelta(days=1), time(), tzinfo=_PLANT)
    # Pasada la medianoche, dentro del margen de gracia.
    stack.advance((midnight + timedelta(minutes=30) - stack.now()).total_seconds())

    _, output, _ = _order(stack, *_range(organization, day))

    assert all(zone["days"] == [] for zone in output["zones"])
    assert [m["detail_code"] for m in output["missing_inputs"]] == ["no_closed_day"]

    stack.advance(3600)
    _, output, _ = _order(stack, *_range(organization, day))

    ((zone,),) = [output["zones"]]
    assert [summary["day"] for summary in zone["days"]] == [day.isoformat()]


# --- A-154, E5: revisión del PR 443 ---------------------------------------------------------


def test_a_trial_case_in_metrics_keeps_its_time_in_zone_and_adds_nothing(
    scripted: ExposureStack,
) -> None:
    """B1: la marca del ensayo sale del SQL de la lectura (``shared.trial`` en
    ``MeasuredQueries.observations``) y llega a la cifra de la observación. El caso pasó y llegó
    antes del día desde el que cuenta la zona: conserva su tiempo en zona y no aporta nada."""
    stack = scripted
    organization = stack.world.organization()
    day, _, time_in_zone = _seed(stack, organization)
    # Ya terminó el mes del caso: la zona cuenta desde el día 1 del mes en curso.
    first_day = stack.now().astimezone(_PLANT).date().replace(day=1)
    assert first_day > day
    stack.execute(
        "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1",
        organization.zone_id,
        first_day,
    )
    report, _ = _metrics(stack, organization, day)
    ((zone_day,),) = [report.zones[0].days]
    ((observation,),) = [zone_day.observations]
    assert observation.in_zone is not None
    assert observation.in_zone.status is not None
    assert observation.in_zone.status.value == "trial"
    assert (observation.in_zone.counted_ms, observation.in_zone.controlled_ms) == (0, 0)
    assert observation.in_zone.time_in_zone_ms == time_in_zone


def test_the_controlled_days_of_the_history_come_from_the_series(scripted: ExposureStack) -> None:
    """Revisión del PR 443: el resumen del historial, con el puerto de producción
    (``ControlledDaysFromSeries`` sobre la misma serie del indicador), da el riesgo controlado del
    día de la planta por instante; lo visto en marcha, aparte."""
    stack = scripted
    organization = stack.world.organization()
    day, _, time_in_zone = _seed(stack, organization, change_ms=-100)
    stack.execute(
        "UPDATE loop.finding_state SET lifecycle_state = 'controlled_risk',"
        " current_classification_outcome = 'controlled_risk'"
        " WHERE zone_id = $1 AND subject_kind = 'finding'",
        organization.zone_id,
    )
    authz = stack.world.stack.authz
    clock = authz.sessions.clock
    history = ClosedFindingsService(
        database=stack.database,
        authorizer=authz.authorizer,
        clock=clock,
        controlled=ControlledDaysFromSeries(stack.service(), CpuPool(clock, max_workers=1)),
    )
    summary = stack.run(history.summary(stack.context(organization)))
    (controlled,) = summary.controlled_days
    assert (controlled.day, controlled.zone_id, controlled.count) == (day, organization.zone_id, 1)
    assert controlled.controlled_ms == time_in_zone
    assert controlled.exposure_ms == time_in_zone - 100


def test_metrics_and_process_say_the_same_trial_in_any_range(scripted: ExposureStack) -> None:
    """A-152 con una sola regla (A-154, E5 y E7): el día del ensayo pedido solo y un rango que
    cruza el corte dan en Métricas (día y resumen) la misma cifra que suma y el mismo ensayo aparte
    (``trial_ms``) que la ruta de Proceso, y el comprobador lo cubre (C11 cuadra)."""
    stack = scripted
    organization = stack.world.organization()
    day, period, time_in_zone = _seed(stack, organization)
    cut_day = _counts_from_next_month(stack, organization, period)
    who = stack.member(organization)
    for first, last in ((day, day), (day, cut_day)):
        process = _indicators(stack, who, organization, first, last)
        counted = sum(g["totals"]["in_zone"]["counted_ms"] for g in process["groups"])
        trial = sum(g["totals"]["in_zone"]["trial_ms"] for g in process["groups"])
        report, summary = _metrics(stack, organization, first, last)
        for figures in (report.zones[0].in_zone, summary.zones[0].in_zone):
            assert figures is not None
            assert (figures.counted_ms, figures.trial_ms) == (counted, trial), (first, last)
    # Pedido solo, el día entero es del ensayo: no suma y sale aparte, en las dos vistas.
    report, _ = _metrics(stack, organization, day)
    alone = report.zones[0].in_zone
    assert alone is not None
    assert (alone.counted_ms, alone.trial_ms, alone.ratio) == (0, time_in_zone, None)
    _, output, _ = _order(stack, *_range(organization, day))
    assert _checks(output)["C11"] == "ok"
    assert [d for d in _discrepancies(output) if d[0] == "C11"] == []
