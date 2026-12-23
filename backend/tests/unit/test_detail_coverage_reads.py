"""Las dos lecturas de U-02 del detalle (A-153; ``FindingDetailService._coverage_reads``): a la
vez y bajo un solo tope. Lo que llega a tiempo se usa; lo que no, es ``None``, sin esperar más que
el tope.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from vigia_platform.loop.application import detail as detail_module
from vigia_platform.loop.application.detail import FindingDetailService
from vigia_platform.shared.clock import SystemClock


def _reads(instant_delay: float, close_delay: float) -> tuple[Any, Any]:
    async def instant(*_: Any) -> str:
        await asyncio.sleep(instant_delay)
        return "cobertura del instante"

    async def close(*_: Any) -> bool:
        await asyncio.sleep(close_delay)
        return True

    service = SimpleNamespace(_coverage_at=instant, _closes_unobservable=close)
    result: tuple[Any, Any] = asyncio.run(
        FindingDetailService._coverage_reads(service, object(), object(), object(), None)  # type: ignore[arg-type]
    )
    return result


def test_both_reads_come_back_together(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(detail_module, "COVERAGE_BUDGET_SECONDS", 1.0)
    started = SystemClock().monotonic()
    assert _reads(0.2, 0.2) == ("cobertura del instante", True)
    # A la vez: las dos esperas de 0,2 s no se suman.
    assert SystemClock().monotonic() - started < 0.38


def test_what_misses_the_budget_is_none_and_the_rest_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(detail_module, "COVERAGE_BUDGET_SECONDS", 0.2)
    started = SystemClock().monotonic()
    assert _reads(0.0, 5.0) == ("cobertura del instante", None)
    assert _reads(5.0, 0.0) == (None, True)
    assert _reads(5.0, 5.0) == (None, None)
    assert SystemClock().monotonic() - started < 2.0
