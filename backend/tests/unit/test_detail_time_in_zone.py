"""El detalle del hallazgo pregunta a U-02 si la zona dejó de ser observable al cierre del episodio
(A-153; ``FindingDetailService._closes_unobservable``).

- Solo la línea **observable** cuenta: un tramo degradado que termina en el cierre no lo hace
  aproximado, uno observable sí.
- Un episodio cuyo último tramo sigue no pregunta (no hay espera que restar).
- La ventana se recorta a ahora: un cierre en el futuro del reloj no pregunta.
- La ventana es ``ended_at ± 1 s``, al milisegundo, para ``CoveragePort.linea_de_tiempo``.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from vigia_platform.ledger.application.coverage import CoverageTimeline
from vigia_platform.ledger.domain.coverage import (
    ClockBasis,
    CoverageInterval,
    CoverageLayer,
    CoveragePeriod,
    CoverageState,
    CoverageSummary,
)
from vigia_platform.loop.application.detail import (
    COVERAGE_STATEMENT_TIMEOUT,
    FindingDetailService,
)

_CLOSE = datetime(2026, 11, 3, 15, 0, 30, tzinfo=UTC)
_ZONE = uuid.uuid5(uuid.NAMESPACE_URL, "vigia/detail-time-in-zone/zone")


def _interval(start: datetime, end: datetime, state: CoverageState) -> CoverageInterval:
    return CoverageInterval(
        starts_at=start,
        ends_at=end,
        layer=CoverageLayer.NODE_REPORT,
        state=state,
        causes=() if state is CoverageState.OBSERVABLE else ("camera_offline",),
        subject=None,
        source_record_ids=(),
        clock_basis=ClockBasis.PLATFORM,
    )


@dataclass
class _Coverage:
    """La línea de tiempo guionada: ``first`` hasta ``cut`` y ``then`` después."""

    first: CoverageState
    cut: datetime
    then: CoverageState = CoverageState.NOT_OBSERVABLE
    periods: list[CoveragePeriod] = field(default_factory=list)

    async def linea_de_tiempo(
        self,
        context: Any,
        zone_id: uuid.UUID,
        period: CoveragePeriod,
        *,
        statement_timeout: timedelta | None = None,
    ) -> CoverageTimeline:
        assert statement_timeout == COVERAGE_STATEMENT_TIMEOUT
        self.periods.append(period)
        return CoverageTimeline(
            organization_id=uuid.UUID(int=0),
            plant_id=uuid.UUID(int=0),
            zone_id=zone_id,
            period=period,
            intervals=(
                _interval(period.start, self.cut, self.first),
                _interval(self.cut, period.end, self.then),
            ),
            node_intervals=(),
            summary=CoverageSummary(),
        )


def _ask(
    coverage: _Coverage,
    *,
    continues: bool = False,
    now: datetime | None = None,
    wait_ms: int | None = None,
) -> Any:
    clock = SimpleNamespace(now=lambda: now if now is not None else _CLOSE + timedelta(hours=1))
    service = SimpleNamespace(_clock=clock, _coverage=coverage)
    episode = {"ended_at": _CLOSE, "continues_open": continues, "closing_wait_ms": wait_ms}
    return asyncio.run(
        FindingDetailService._closes_unobservable(service, object(), _ZONE, episode)  # type: ignore[arg-type]
    )


def test_only_the_observable_line_tells_the_close() -> None:
    near = _CLOSE + timedelta(milliseconds=400)
    observable = _Coverage(CoverageState.OBSERVABLE, near)
    assert _ask(observable) is True
    (period,) = observable.periods
    # Sin espera conocida, la ventana es el cierre ± 1 s, con 1 s más de margen antes.
    assert period == CoveragePeriod(
        start=_CLOSE - timedelta(seconds=2), end=_CLOSE + timedelta(seconds=1, milliseconds=1)
    )
    # Un tramo degradado que termina en el cierre no es la línea observable: cierre normal.
    assert _ask(_Coverage(CoverageState.DEGRADED, near)) is False


def test_the_window_covers_the_whole_closing_wait() -> None:
    # Con 30 s de espera, una pérdida a los 20 s de empezarla lo hace aproximado; la lectura
    # empieza 1 s antes de la espera.
    during = _Coverage(CoverageState.OBSERVABLE, _CLOSE - timedelta(seconds=10))
    assert _ask(during, wait_ms=30_000) is True
    assert during.periods[0].start == _CLOSE - timedelta(seconds=31)
    before = _Coverage(CoverageState.OBSERVABLE, _CLOSE - timedelta(seconds=30, milliseconds=1))
    assert _ask(before, wait_ms=30_000) is False


def test_an_open_segment_never_asks_for_the_coverage() -> None:
    coverage = _Coverage(CoverageState.OBSERVABLE, _CLOSE)
    assert _ask(coverage, continues=True) is None
    assert coverage.periods == []


def test_a_close_in_the_future_never_asks_for_the_coverage() -> None:
    coverage = _Coverage(CoverageState.OBSERVABLE, _CLOSE)
    assert _ask(coverage, now=_CLOSE - timedelta(seconds=2)) is None
    assert coverage.periods == []
    # Con ahora justo después del cierre, la ventana acaba en ahora (y ese borde no cuenta).
    soon = _CLOSE + timedelta(milliseconds=200)
    late = _Coverage(CoverageState.OBSERVABLE, soon, then=CoverageState.OBSERVABLE)
    assert _ask(late, now=soon) is False
    assert late.periods[0].end == soon
