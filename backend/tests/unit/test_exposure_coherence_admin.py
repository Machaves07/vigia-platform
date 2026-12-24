"""``vigia-admin check-exposure-coherence`` sin base: el uso y la salida (A-154, E3).

Un uso incorrecto sale con 2 antes de tocar la base; la salida ``--json`` y la legible salen de la
misma estructura. Se comparan campos, nunca textos fijos.
"""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from vigia_platform.accreditation.coherence import admin, reader
from vigia_platform.accreditation.coherence.checks import Check, Unit, View, ZoneResult
from vigia_platform.accreditation.coherence.reader import CoherenceReport, MissingInput
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    Streams,
    build_parser,
    execute,
)

_NS = uuid.uuid5(uuid.NAMESPACE_URL, "vigia/exposure-coherence/admin")
_PROVIDER = uuid.uuid5(_NS, "provider")
_ORGANIZATION = uuid.uuid5(_NS, "organization")
_ZONE = uuid.uuid5(_NS, "zone")


class _Untouchable:
    """Un ``AdminRuntime`` que falla si la orden llega a usarlo."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"la orden usó {name} con un uso incorrecto")


def _run(*argv: str) -> tuple[int, list[dict[str, Any]]]:
    async def builder(_config: Any, _provider: uuid.UUID) -> Any:
        return _Untouchable()

    config = AdminConfig.from_environ(
        {"VIGIA_ENVIRONMENT": "test", "VIGIA_PROVIDER_ORGANIZATION_ID": str(_PROVIDER)}
    )
    stdout, stderr = io.StringIO(), io.StringIO()
    code = asyncio.run(
        execute(
            build_parser().parse_args(["check-exposure-coherence", *argv]),
            config,
            builder,
            Streams(io.StringIO(), stdout, stderr),
        )
    )
    assert stdout.getvalue() == ""
    return code, [json.loads(line) for line in stderr.getvalue().splitlines()]


@pytest.mark.parametrize(
    "argv",
    [
        ("--from", "2026-12-10", "--to", "2026-12-09"),
        ("--from", "2025-11-30", "--to", "2026-12-01"),  # 367 días
        ("--from", "2026-12-01", "--to", "2026-12-02", "--zone", str(_ZONE)),
    ],
)
def test_a_wrong_use_exits_2_before_touching_anything(argv: tuple[str, ...]) -> None:
    code, errors = _run(*argv)
    assert code == 2
    assert [error["error"] for error in errors] == ["invalid_request"]


def test_a_range_of_a_whole_year_is_accepted_by_the_parser() -> None:
    args = build_parser().parse_args(
        ["check-exposure-coherence", "--from", "2026-01-01", "--to", "2026-12-31", "--json"]
    )
    assert (args.first_day, args.last_day) == (date(2026, 1, 1), date(2026, 12, 31))
    assert args.json is True
    assert (args.organization, args.zone) == (None, None)


@pytest.mark.parametrize("value", ["2026-02-30", "20261201", "2026-12-1"])
def test_a_day_that_is_not_aaaa_mm_dd_is_a_usage_error(value: str) -> None:
    with pytest.raises(SystemExit) as raised:
        build_parser().parse_args(
            ["check-exposure-coherence", "--from", value, "--to", "2026-12-31"]
        )
    assert raised.value.code == 2


def test_the_json_output_has_stable_keys_and_the_text_comes_from_it() -> None:
    report = CoherenceReport(
        now=datetime(2026, 12, 24, 5, 0, tzinfo=UTC),
        first_day=date(2026, 12, 1),
        last_day=date(2026, 12, 2),
        missing=[MissingInput(_ORGANIZATION, _ZONE, "2026-12", "coverage_unavailable")],
    )
    output = admin.report_json(report)
    assert set(output) == {
        "command",
        "rule",
        "clock",
        "from",
        "to",
        "result",
        "exit_code",
        "checks",
        "zones",
        "discrepancies",
        "sealed",
        "packages",
        "missing_inputs",
    }
    assert (output["result"], output["exit_code"]) == ("input_missing", 2)
    assert [row["check"] for row in output["checks"]] == [f"C{n}" for n in range(1, 15)]
    assert {row["status"] for row in output["checks"]} == {"not_applicable"}
    assert output["missing_inputs"] == [
        {
            "organization_id": str(_ORGANIZATION),
            "zone_id": str(_ZONE),
            "period": "2026-12",
            "detail_code": "coverage_unavailable",
        }
    ]
    # La legible sale de la misma estructura y no lleva nada que no esté en ella.
    assert admin.render_text(output) == admin.render_text(json.loads(json.dumps(output)))


def test_each_check_says_its_status_the_delivery_that_closes_it_and_each_discrepancy() -> None:
    day = date(2026, 12, 1)
    zone = ZoneResult(zone_id=_ZONE, single_occupancy=False)
    zone.compare(Check.C13, View.METRICS_DAY, "confirmed", 27_000, 26_900, day=day)
    zone.compare(Check.C7, View.LISTS, "episodio:1", 27_000, None, day=day)
    zone.compare(Check.C1, View.MONTHLY, "pending", 0, 1, period="2026-11", sealed=True)
    zone.compare(Check.C5, View.REFERENCE, "confirmed", 1, 1, day=day)
    zone.compare(
        Check.C10, View.PROCESS_DAY, "status", "not_computable", 27_000, unit=Unit.STATUS, day=day
    )
    report = CoherenceReport(
        now=datetime(2026, 12, 24, 5, 0, tzinfo=UTC),
        first_day=day,
        last_day=day,
        zones=[(_ORGANIZATION, zone)],
        missing=[MissingInput(None, None, None, "no_closed_day")],
    )
    output = admin.report_json(report)
    rows = {row["check"]: row for row in output["checks"]}
    assert (rows["C13"]["status"], rows["C13"]["closes_in"]) == ("mismatch", ["E5"])
    assert (rows["C7"]["status"], rows["C7"]["closes_in"]) == ("mismatch", ["E4"])
    assert (rows["C10"]["status"], rows["C10"]["closes_in"]) == ("mismatch", ["E7"])
    assert (rows["C1"]["status"], rows["C1"]["sealed"], rows["C1"]["closes_in"]) == ("ok", 1, [])
    assert (rows["C5"]["status"], rows["C5"]["compared"]) == ("ok", 1)
    assert rows["C9"]["status"] == "not_applicable"
    assert (output["result"], output["exit_code"]) == ("incoherent", 1)
    common = {"organization_id": str(_ORGANIZATION), "zone_id": str(_ZONE)}
    assert output["discrepancies"][0] == {
        **common,
        "day": "2026-12-01",
        "period": None,
        "check": "C13",
        "view": "metricas_dia",
        "part": "confirmed",
        "unit": "ms",
        "expected": 27_000,
        "found": 26_900,
        "difference_ms": -100,
        "closes_in": "E5",
    }
    assert output["sealed"] == [
        {
            **common,
            "day": None,
            "period": "2026-11",
            "check": "C1",
            "view": "indicador_mensual",
            "part": "pending",
            "unit": "ms",
            "expected": 0,
            "found": 1,
            "difference_ms": 1,
            "closes_in": "E8",
        }
    ]
    assert output["missing_inputs"] == [
        {"organization_id": None, "zone_id": None, "period": None, "detail_code": "no_closed_day"}
    ]
    lines = [admin._line(item) for item in (*output["discrepancies"], *output["sealed"])]
    assert lines == [
        f"  zona {_ZONE} · 2026-12-01 · C13 · metricas_dia · confirmed: esperado 27000 ms,"
        " encontrado 26900 ms, diferencia -100 ms (lo cierra E5)",
        f"  zona {_ZONE} · 2026-12-01 · C7 · listas · episodio:1: esperado 27000 ms,"
        " encontrado — (lo cierra E4)",
        f"  zona {_ZONE} · 2026-12-01 · C10 · proceso_dia · status: esperado not_computable,"
        " encontrado 27000 (lo cierra E7)",
        f"  zona {_ZONE} · 2026-11 · C1 · indicador_mensual · pending: esperado 0 ms,"
        " encontrado 1 ms, diferencia +1 ms (lo cierra E8)",
    ]


def test_the_coverage_of_the_checker_reads_through_the_read_only_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La línea de tiempo sin auditar recibe ``ReadOnlyDatabase``, nunca la base tal cual: así una
    escritura suya también fallaría."""
    built: list[Any] = []

    class _Stop(Exception):
        pass

    class _Contexts:
        def provider_audit_context(self) -> Any:
            raise _Stop

        def context_for_organization(self, task: Any, organization_id: uuid.UUID) -> Any:
            raise _Stop

    class _Clock:
        def now(self) -> datetime:
            return datetime(2026, 12, 24, 5, 0, tzinfo=UTC)

        def monotonic(self) -> float:
            return 0.0

        def sleep(self, seconds: float) -> None:
            return None

    def recorder(**arguments: Any) -> Any:
        built.append(arguments)
        return object()

    monkeypatch.setattr(reader, "UnauditedCoverage", recorder)
    database = object()
    with pytest.raises(_Stop):
        asyncio.run(
            reader.check_coherence(
                database=database,  # type: ignore[arg-type]
                authorizer=object(),  # type: ignore[arg-type]
                contexts=_Contexts(),
                clock=_Clock(),
                first_day=date(2026, 12, 1),
                last_day=date(2026, 12, 1),
                organization_id=_ORGANIZATION,
                zone_id=None,
            )
        )
    ((arguments,),) = [built]
    assert isinstance(arguments["database"], reader.ReadOnlyDatabase)
    assert arguments["database"]._database is database
