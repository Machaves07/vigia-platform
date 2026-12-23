"""``vigia-admin recompute-exposure`` (A-153) sin base: qué meses recorre y cómo dice cada uno.

- ``--period`` es un mes ``AAAA-MM``;
- sin ``--period`` recorre los meses guardados de la zona y, con él, solo ese;
- una zona que no existe en la organización es ``not_found``;
- un mes inválido o sin insumos se dice con su motivo y no corta los demás; uno sellado no se
  recalcula.

La orden entera, con la base real, la auditoría y el informe sellado, está en
``tests/integration/test_exposure_time_in_zone.py``. Solo datos generados.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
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
    ExposurePeriodInvalid,
    ExposureRecomputation,
)
from vigia_platform.identity.application.admin_cli import build_parser
from vigia_platform.identity.authz.authorize import ResourceNotFound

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
    sealed: list[str]

    async def execute(self, statement: Any, parameters: Any) -> _Rows:
        sql = str(statement)
        if "identity.zone" in sql:
            return _Rows([SimpleNamespace(code="ZN-SINTETICA")] if self.zone else [])
        if "monthly_package" in sql:
            return _Rows([SimpleNamespace(period=p) for p in self.sealed])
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
    asked: list[tuple[str, bool]] = field(default_factory=list)

    async def recompute(
        self, context: Any, zone_id: uuid.UUID, period: str, *, write: bool
    ) -> ExposureRecomputation:
        self.asked.append((period, write))
        if period in self.failures:
            raise self.failures[period]
        indicator = SimpleNamespace(
            status=SimpleNamespace(value="computed"),
            confirmed_minutes=1.5,
            pending_classification_minutes=0.0,
            observable_coverage_percent=100.0,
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


def _run(
    args: argparse.Namespace,
    service: _Service,
    *,
    zone: bool = True,
    stored: tuple[str, ...] = ("2026-10", "2026-11"),
    sealed: tuple[str, ...] = (),
) -> dict[str, Any]:
    runtime = SimpleNamespace(
        database=_Database(_Transaction(zone, list(stored), list(sealed))),
        contexts=SimpleNamespace(context_for_organization=lambda task, organization: object()),
    )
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
        }
    )
    out = _run(
        _args(), service, stored=("2026-08", "2026-09", "2026-10", "2026-11"), sealed=("2026-08",)
    )
    results = [(month["period"], month["result"]) for month in out["months"]]
    assert results == [
        ("2026-08", "sealed"),
        ("2026-09", "invalid_period"),
        ("2026-10", "input_missing"),
        ("2026-11", "would_recompute"),
    ]
    assert out["months"][2]["detail_code"] == AccreditationDetailCode.COVERAGE_UNAVAILABLE.value
    # El sellado ni se pregunta.
    assert [period for period, _ in service.asked] == ["2026-09", "2026-10", "2026-11"]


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
