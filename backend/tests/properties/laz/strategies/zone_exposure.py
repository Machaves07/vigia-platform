"""Generadores de la serie única de exposición (A-154; R-EXP-3 a 6): ``series_cases``.

Cada caso es una zona durante unas horas alrededor de un instante delicado de la hora de su planta:

- husos con cambio de hora (Madrid, Santiago de Chile, Chatham, de +12:45 a +13:45), con un
  desfase de cuarto de hora (Katmandú, +05:45) y sin cambio (Bogotá, UTC);
- alrededor del cambio de hora (la hora que se salta y la que se repite), de una medianoche que
  cierra el mes y de la que cierra el año;
- marcas al milisegundo, al segundo y al minuto, para que los bordes caigan dentro y fuera del
  minuto;
- episodios de **todas** las familias y los dos tiers, en los cinco estados, que cruzan la hora,
  el día y el mes, a menudo solapados, a veces con la misma entrada (para el desempate por
  ``episode_id``) y a veces repetidos con las mismas horas (otro estándar del mismo tramo);
- cobertura con huecos, compuerta revocada y, a veces, un ``counts_from`` (A-152) dentro del rato.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from hypothesis import strategies as st

from tests.properties.laz.strategies.exposure_a153 import A153Totals, a153_totals
from vigia_platform.accreditation.exposure.compute import (
    EpisodeInput,
    ExposureFigures,
    compute_exposure,
)
from vigia_platform.loop.domain.zone_exposure import (
    MinuteSlice,
    Span,
    ZoneEpisode,
    counted_instants,
    exposure_series,
)

__all__ = [
    "ANCHORS",
    "FAMILIES",
    "HORIZON_MS",
    "OUTCOMES",
    "TIMEZONES",
    "SeriesCase",
    "series_cases",
]

TIMEZONES: Final = (
    "America/Bogota",
    "America/Santiago",
    "Europe/Madrid",
    "Asia/Kathmandu",
    "Pacific/Chatham",
    "UTC",
)
ANCHORS: Final[tuple[tuple[int, int, int, int, int], ...]] = (
    (2026, 3, 29, 0, 30),  # Madrid adelanta la hora a las 02:00
    (2026, 10, 25, 1, 30),  # Madrid atrasa la hora a las 03:00
    (2026, 4, 4, 22, 30),  # Santiago atrasa la hora a medianoche
    (2026, 9, 5, 22, 30),  # Santiago adelanta la hora a medianoche
    (2026, 4, 5, 1, 30),  # Chatham atrasa la hora a las 03:45
    (2026, 9, 27, 1, 30),  # Chatham adelanta la hora a las 02:45
    (2026, 11, 30, 22, 30),  # fin de mes
    (2026, 12, 31, 22, 45),  # fin de año
)
"""Hora de pared de la planta en que empieza el rato generado (año, mes, día, hora y minuto)."""
HORIZON_MS: Final = 4 * 3_600_000
FAMILIES: Final = ("coexistence", "dwell", "guard_bypass", "startup_transition", "zone_intrusion")
OUTCOMES: Final = (None, "confirmed", "controlled_risk", "false_positive", "authorized_operation")
_MAX_EPISODE_MS: Final = 90 * 60_000


@dataclass(frozen=True)
class SeriesCase:
    timezone: ZoneInfo
    origin: datetime
    """El inicio del rato, en UTC."""
    period: tuple[int, int]
    """En milisegundos desde ``origin``; lo mismo los demás campos."""
    observable: tuple[tuple[int, int], ...]
    revoked: tuple[tuple[int, int], ...]
    counts_from: int | None
    episodes: tuple[EpisodeInput, ...]

    def at(self, offset_ms: int) -> datetime:
        return self.origin + timedelta(milliseconds=offset_ms)

    def span(self, pair: tuple[int, int]) -> Span:
        return Span(self.at(pair[0]), self.at(pair[1]))

    @property
    def period_span(self) -> Span:
        return self.span(self.period)

    @property
    def counts_from_at(self) -> datetime | None:
        return None if self.counts_from is None else self.at(self.counts_from)

    def zone_episodes(self) -> tuple[ZoneEpisode, ...]:
        return tuple(episode.zone_episode() for episode in self.episodes)

    def counted(self, period: Span | None = None) -> tuple[tuple[int, int], ...]:
        return counted_instants(
            (self.span(pair) for pair in self.observable),
            (self.span(pair) for pair in self.revoked),
            self.period_span if period is None else period,
            counts_from=self.counts_from_at,
        )

    def series(self, period: Span | None = None) -> tuple[MinuteSlice, ...]:
        chosen = self.period_span if period is None else period
        return exposure_series(self.zone_episodes(), self.counted(chosen), chosen)

    def figures(self, *, single_occupancy: bool = False, window: int = 60) -> ExposureFigures:
        return compute_exposure(
            period=self.period_span,
            episodes=self.episodes,
            observable=tuple(self.span(pair) for pair in self.observable),
            revoked=tuple(self.span(pair) for pair in self.revoked),
            hard_signal=True,
            threshold_percent=80,
            timezone=self.timezone,
            single_occupancy=single_occupancy,
            window_minutes=window,
            counts_from=self.counts_from_at,
        )

    def a153(self, period: Span | None = None) -> A153Totals:
        """El oráculo congelado de A-153 sobre ``period`` (por defecto, el del caso), con el corte
        de ``counts_from`` como recorte del periodo."""
        chosen = self.period_span if period is None else period
        start = chosen.start
        if self.counts_from_at is not None:
            start = max(start, self.counts_from_at)
        return a153_totals(
            period=(start, max(start, chosen.end)),
            episodes=(
                (
                    e.episode_id,
                    e.family,
                    e.tier,
                    e.classification_outcome,
                    e.started_at,
                    e.last_seen_at,
                )
                for e in self.episodes
            ),
            observable=((self.at(a), self.at(b)) for a, b in self.observable),
            revoked=((self.at(a), self.at(b)) for a, b in self.revoked),
        )

    def with_episodes(self, episodes: tuple[EpisodeInput, ...]) -> SeriesCase:
        return replace(self, episodes=episodes)


def _instant(draw: st.DrawFn, low: int, high: int) -> int:
    """Un instante de ``[low, high]`` al milisegundo, al segundo o al minuto."""
    grain = draw(st.sampled_from((1, 1000, 60_000)))
    first, last = -(-low // grain), high // grain
    if first > last:
        return draw(st.integers(low, high))
    return draw(st.integers(first, last)) * grain


def _pair(draw: st.DrawFn, low: int, high: int, longest: int) -> tuple[int, int]:
    start = _instant(draw, low, high)
    return start, _instant(draw, start, min(high, start + longest))


@st.composite
def _episodes(draw: st.DrawFn, origin: datetime) -> tuple[EpisodeInput, ...]:
    def at(offset: int) -> datetime:
        return origin + timedelta(milliseconds=offset)

    episodes: list[EpisodeInput] = []
    used: set[uuid.UUID] = set()

    def new_id() -> uuid.UUID:
        while True:
            candidate = uuid.UUID(int=draw(st.integers(0, 2**128 - 1)))
            if candidate not in used:
                used.add(candidate)
                return candidate

    for _ in range(draw(st.integers(0, 8))):
        if episodes and draw(st.integers(0, 4)) == 0:
            # Misma entrada que otro: el desempate es el ``episode_id``.
            start = to_offset(episodes[-1].started_at, origin)
        else:
            start = _instant(draw, -_MAX_EPISODE_MS // 4, HORIZON_MS)
        end = _instant(draw, start, start + _MAX_EPISODE_MS)
        last_seen = draw(st.one_of(st.just(end), st.integers(start, end)))
        episode = EpisodeInput(
            episode_id=new_id(),
            family=draw(
                st.one_of(st.sampled_from(("coexistence", "dwell")), st.sampled_from(FAMILIES))
            ),
            tier=draw(st.one_of(st.just("tier_1"), st.sampled_from(("tier_1", "tier_2")))),
            started_at=at(start),
            ended_at=at(end),
            last_seen_at=at(last_seen),
            classification_outcome=draw(st.sampled_from(OUTCOMES)),
        )
        episodes.append(episode)
        if draw(st.integers(0, 4)) == 0:
            # Otro estándar del mismo tramo: las mismas horas, otro hallazgo.
            episodes.append(
                replace(
                    episode,
                    episode_id=new_id(),
                    classification_outcome=draw(st.sampled_from(OUTCOMES)),
                )
            )
    return tuple(episodes)


def to_offset(moment: datetime, origin: datetime) -> int:
    return (moment - origin) // timedelta(milliseconds=1)


@st.composite
def series_cases(draw: st.DrawFn) -> SeriesCase:
    timezone = ZoneInfo(draw(st.sampled_from(TIMEZONES)))
    origin = datetime(*draw(st.sampled_from(ANCHORS)), tzinfo=timezone).astimezone(UTC)
    if draw(st.booleans()):
        period = (0, HORIZON_MS)
    else:
        period = _pair(draw, 0, HORIZON_MS - 1, HORIZON_MS)
        if period[1] == period[0]:
            period = (period[0], period[0] + 1)
    observable = tuple(
        _pair(draw, -60_000, HORIZON_MS + 60_000, HORIZON_MS // 2)
        for _ in range(draw(st.integers(0, 4)))
    )
    if draw(st.booleans()):
        observable = ((-60_000, HORIZON_MS + 60_000), *observable)
    revoked = tuple(
        _pair(draw, 0, HORIZON_MS, HORIZON_MS // 4) for _ in range(draw(st.integers(0, 2)))
    )
    counts_from = draw(st.one_of(st.none(), st.none(), st.integers(0, HORIZON_MS)))
    return SeriesCase(
        timezone=timezone,
        origin=origin,
        period=period,
        observable=observable,
        revoked=revoked,
        counts_from=counts_from,
        episodes=draw(_episodes(origin)),
    )
