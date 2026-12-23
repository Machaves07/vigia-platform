"""``vigia-admin recompute-exposure`` (A-153) sin base: qué meses recorre y cómo dice cada uno.

- ``--period`` es un mes ``AAAA-MM``;
- sin ``--period`` recorre los meses guardados de la zona y, con él, solo ese;
- una zona que no existe en la organización es ``not_found``;
- un mes inválido, sin insumos o no calculable se dice con su motivo y no corta los demás; uno
  sellado o con el informe generándose no se recalcula, y si el informe empieza entre la lectura y
  el guardado, ``report_locked``;
- confirmada, la orden audita los meses que va a escribir y recalcula solo esos.

La orden entera, con la base real, la auditoría y el informe sellado, está en
``tests/integration/test_exposure_time_in_zone.py``. Solo datos generados.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from vigia_platform.accreditation.detail_codes import AccreditationDetailCode
from vigia_platform.accreditation.exposure import recompute_admin
from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposureMonthReported,
    ExposurePeriodInvalid,
    ExposureRecomputation,
)
from vigia_platform.identity.application.admin_cli import AdminConfig, Streams, build_parser
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.ledger.application.audit_writer import AuditOperation
from vigia_platform.loop.domain.enums import ExposureStatus

_ORGANIZATION = uuid.uuid5(uuid.NAMESPACE_URL, "vigia/recompute-exposure/organization")
_ZONE = uuid.uuid5(uuid.NAMESPACE_URL, "vigia/recompute-exposure/zone")


@dataclass
class _Rows:
    rows: list[Any]

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return self.rows


@dataclass
class _Transaction:
    zone: bool
    stored: list[str]
    reported: dict[str, str]

    async def execute(self, statement: Any, parameters: Any) -> _Rows:
        sql = str(statement)
        if "identity.zone" in sql:
            return _Rows([SimpleNamespace(code="ZN-SINTETICA")] if self.zone else [])
        if "monthly_package" in sql:
            return _Rows([SimpleNamespace(period=p, state=s) for p, s in self.reported.items()])
        return _Rows([SimpleNamespace(period=p) for p in self.stored])


@dataclass
class _Database:
    transaction_value: _Transaction

    @contextlib.asynccontextmanager
    async def transaction(self, context: Any) -> AsyncIterator[_Transaction]:
        yield self.transaction_value


@dataclass
class _Service:
    """``ExposureService.recompute`` guionado por mes: un fallo, o el indicador de siempre."""

    failures: dict[str, Exception] = field(default_factory=dict)
    not_computable: frozenset[str] = frozenset()
    asked: list[tuple[str, bool]] = field(default_factory=list)

    async def recompute(
        self, context: Any, zone_id: uuid.UUID, period: str, *, write: bool
    ) -> ExposureRecomputation:
        self.asked.append((period, write))
        if period in self.failures:
            raise self.failures[period]
        empty = period in self.not_computable
        indicator = SimpleNamespace(
            status=ExposureStatus.NOT_COMPUTABLE if empty else ExposureStatus.COMPUTED,
            confirmed_minutes=None if empty else 1.5,
            pending_classification_minutes=None if empty else 0.0,
            observable_coverage_percent=None if empty else 100.0,
        )
        return ExposureRecomputation(before=None, after=indicator)  # type: ignore[arg-type]


def _args(*argv: str) -> argparse.Namespace:
    return build_parser().parse_args(
        [
            "recompute-exposure",
            *("--organization", str(_ORGANIZATION)),
            *("--zone", str(_ZONE)),
            *("--operator", str(uuid.uuid4())),
            *argv,
        ]
    )


def _runtime(*, zone: bool = True, stored: tuple[str, ...], reported: dict[str, str] | None) -> Any:
    async def operator(_: Any) -> object:
        return object()

    return SimpleNamespace(
        database=_Database(_Transaction(zone, list(stored), dict(reported or {}))),
        contexts=SimpleNamespace(
            context_for_organization=lambda task, organization: object(),
            context_from_operator=operator,
        ),
        audit=_Audit(),
    )


@dataclass
class _Audit:
    entries: list[dict[str, Any]] = field(default_factory=list)

    async def append(self, operator: Any, operation: Any, **fields: Any) -> None:
        self.entries.append({"operation": operation, **fields})


def _run(
    args: argparse.Namespace,
    service: _Service,
    *,
    zone: bool = True,
    stored: tuple[str, ...] = ("2026-10", "2026-11"),
    reported: dict[str, str] | None = None,
) -> dict[str, Any]:
    runtime = _runtime(zone=zone, stored=stored, reported=reported)
    output: dict[str, Any] = asyncio.run(
        recompute_admin._recompute(args, runtime, service, write=False)  # type: ignore[arg-type]
    )
    return output


def test_the_period_argument_is_a_month() -> None:
    assert _args("--period", "2026-11").period == "2026-11"
    for wrong in ("2026-13", "2026-1", "noviembre"):
        with pytest.raises(SystemExit):
            _args("--period", wrong)


def test_the_order_reads_only_the_chosen_period() -> None:
    every = _Service()
    out = _run(_args(), every)
    assert [month["period"] for month in out["months"]] == ["2026-10", "2026-11"]
    assert every.asked == [("2026-10", False), ("2026-11", False)]
    assert out["months"][0]["before"] is None
    assert out["months"][0]["after"]["confirmed_minutes"] == "1.500"
    chosen = _Service()
    out = _run(_args("--period", "2026-11"), chosen)
    assert [month["period"] for month in out["months"]] == ["2026-11"]
    assert chosen.asked == [("2026-11", False)]


def test_an_unknown_zone_is_not_found() -> None:
    with pytest.raises(ResourceNotFound):
        _run(_args(), _Service(), zone=False)


def test_invalid_or_unavailable_months_are_reported_one_by_one() -> None:
    service = _Service(
        failures={
            "2026-09": ExposurePeriodInvalid(),
            "2026-10": ExposureInputMissing(AccreditationDetailCode.COVERAGE_UNAVAILABLE),
            "2026-12": ExposureMonthReported(),
        },
        not_computable=frozenset({"2027-01"}),
    )
    stored = ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01")
    out = _run(
        _args(), service, stored=stored, reported={"2026-07": "generating", "2026-08": "sealed"}
    )
    results = [(month["period"], month["result"]) for month in out["months"]]
    assert results == [
        ("2026-07", "generating"),
        ("2026-08", "sealed"),
        ("2026-09", "invalid_period"),
        ("2026-10", "input_missing"),
        ("2026-11", "would_recompute"),
        ("2026-12", "report_locked"),
        ("2027-01", "not_computable"),
    ]
    assert out["months"][3]["detail_code"] == AccreditationDetailCode.COVERAGE_UNAVAILABLE.value
    assert out["months"][6]["after"]["confirmed_minutes"] is None
    # Los del informe ni se preguntan.
    assert [period for period, _ in service.asked] == [
        "2026-09",
        "2026-10",
        "2026-11",
        "2026-12",
        "2027-01",
    ]


def test_the_confirmed_order_audits_and_writes_only_what_it_can_recompute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _Service(not_computable=frozenset({"2026-11"}))
    monkeypatch.setattr(recompute_admin, "_service", lambda runtime: service)
    runtime = _runtime(stored=("2026-09", "2026-10", "2026-11"), reported={"2026-09": "sealed"})
    config = AdminConfig.from_environ(
        {"VIGIA_ENVIRONMENT": "test", "VIGIA_PROVIDER_ORGANIZATION_ID": str(uuid.uuid4())}
    )
    stdout = io.StringIO()
    streams = Streams(io.StringIO(), stdout, io.StringIO())
    asyncio.run(recompute_admin.run(_args("--yes"), config, runtime, streams))
    (entry,) = runtime.audit.entries
    assert entry["operation"] is AuditOperation.EXPOSURE_RECOMPUTED
    assert entry["filters"]["periods"] == ["2026-10"]
    # La segunda pasada, la que escribe, es solo la del mes auditado.
    writes = [period for period, write in service.asked if write]
    assert writes == ["2026-10"]
    out = json.loads(stdout.getvalue())
    results = [(month["period"], month["result"]) for month in out["months"]]
    assert results == [
        ("2026-09", "sealed"),
        ("2026-10", "recomputed"),
        ("2026-11", "not_computable"),
    ]


def test_an_indicator_without_figures_says_so_without_numbers() -> None:
    empty = SimpleNamespace(
        status=SimpleNamespace(value="not_computable"),
        confirmed_minutes=None,
        pending_classification_minutes=None,
        observable_coverage_percent=None,
    )
    assert recompute_admin._figures(empty) == {  # type: ignore[arg-type]
        "status": "not_computable",
        "confirmed_minutes": None,
        "pending_classification_minutes": None,
        "observable_coverage_percent": None,
    }
    assert recompute_admin._figures(None) is None
