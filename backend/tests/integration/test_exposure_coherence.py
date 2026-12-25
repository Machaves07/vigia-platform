"""``vigia-admin check-exposure-coherence`` (A-154, E3) sobre PostgreSQL 16 real como ``vigia_app``.

Con un hallazgo ingresado por la ruta del nodo, proyectado y clasificado por el escritor real
(``tests/exposure_support.py``), lo visto en marcha del minuto (``fleet.zone_minute``) sembrado
igual que su tiempo en zona, el mes cerrado y su indicador materializado por el servicio real:

- **todo cuadra** (sale 0), la orden no escribe ni audita nada, y la salida legible es la misma
  que la de ``--json``; el día se corta en la hora de la planta (el caso es de las 21 h de Bogotá,
  ya otro día en UTC);
- **lo visto en marcha (A-139) difiere** del tiempo en zona: sale 1, lo nombra ``C13`` y lo
  informa aparte (``seen_running_ms``), sin mover la referencia;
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
from tests.exposure_support import TIMEZONE, ExposureStack, exposure_stack
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import LoopOrganization
from vigia_platform.accreditation.coherence import admin, reader
from vigia_platform.accreditation.coherence.reader import ReadOnlyDatabase
from vigia_platform.accreditation.detail_codes import AccreditationDetailCode
from vigia_platform.accreditation.exposure.indicator import USAGE_NOTICE_ES
from vigia_platform.accreditation.exposure.time_in_zone_worker import EpisodeTimeInZoneWorker
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    ExitCode,
    Streams,
    build_parser,
    execute,
)
from vigia_platform.ledger.application.coverage import CoverageZoneNotFound
from vigia_platform.loop.domain.zone_exposure import RULE_VERSION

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
    assert (fill.episodes, fill.inserted, fill.missing) == (1, 1, [])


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

    assert code == ExitCode.FAILURE
    assert [error["error"] for error in errors] == ["exposure_incoherent"]
    assert output["result"] == "incoherent"
    found = _discrepancies(output)
    assert ("C13", "metricas_dia", "confirmed", time_in_zone, time_in_zone - 100, -100) in found
    assert ("C13", "proceso_dia", "total", time_in_zone, time_in_zone - 100, -100) in found
    assert _checks(output)["C13"] == "mismatch"
    # Lo visto en marcha sale aparte, con su nombre; la exposición sigue siendo el tiempo en zona.
    ((zone,),) = [output["zones"]]
    ((summary,),) = [zone["days"]]
    assert summary["reference"]["confirmed_ms"] == time_in_zone
    assert summary["seen_running_ms"] == time_in_zone - 100
    c13 = next(row for row in output["checks"] if row["check"] == "C13")
    assert c13["closes_in"] == ["E5", "E7"]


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

    # Hoy el detalle da la cifra de la observación también en una zona unipersonal (D4, R-EXP-9):
    # es lo único que no cuadra, y el comprobador tampoco da nada más fino que el día.
    assert code == ExitCode.FAILURE
    assert _discrepancies(output) == [("C12", "detalle", "con_cifra", 0, 1, None)]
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
    day, _, time_in_zone = _seed(stack, organization, hard_signal=False)

    code, output, _ = _order(stack, *_range(organization, day))

    # Sin señal dura el indicador no guarda nada (D11), pero Métricas y Proceso dan una cifra.
    assert code == ExitCode.FAILURE
    assert sorted(_discrepancies(output)) == [
        ("C10", "metricas_dia", "status", "not_computable", time_in_zone, None),
        ("C10", "proceso_dia", "status", "not_computable", time_in_zone, None),
    ]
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
