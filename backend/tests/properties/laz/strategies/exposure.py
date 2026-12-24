"""Generadores del indicador de exposición (TASK-322, A-153 y A-154; PR-LAZ-36 a 38):
``episodes_with_segments``, ``coverage_inputs`` y el oráculo de fuerza bruta.

Todo se genera sobre una cuadrícula de **segundos** a partir de ``ORIGIN`` (medianoche de Bogotá):
los extremos de periodo, cobertura, revocaciones y episodios, y la última detección de cada
episodio, son segundos enteros. Así el oráculo puede recorrer el tiempo **segundo a segundo**
(``brute_force``) con conjuntos de enteros, sin ninguna aritmética de intervalos: es independiente
de ``accreditation.exposure.compute`` y de ``loop.domain.zone_exposure``.

Los episodios se solapan a menudo y, a veces, se **repiten** con otro ``episode_id`` y las mismas
horas: es el hallazgo de otro estándar en el mismo tramo, que el indicador cuenta una sola vez.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final

from hypothesis import strategies as st

from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span

__all__ = [
    "FAMILIES",
    "ORIGIN",
    "OUTCOMES",
    "ExposureCase",
    "GeneratedEpisode",
    "Oracle",
    "at",
    "brute_force",
    "coverage_inputs",
    "episodes_with_segments",
    "exposure_cases",
    "spans",
]

ORIGIN: Final = datetime(2026, 9, 1, 5, 0, tzinfo=UTC)
"""2026-09-01T00:00 en Bogotá."""
UNIT_MS: Final = 1000
FAMILIES: Final = ("coexistence", "dwell", "guard_bypass", "startup_transition")
OUTCOMES: Final = (None, "confirmed", "authorized_operation", "false_positive", "controlled_risk")
_COUNTED_FAMILIES: Final = frozenset({"coexistence", "dwell"})
"""Copia propia del oráculo, a propósito: si la política de ``zone_exposure`` cambia sin adenda, el
oráculo lo detecta."""
_PRIORITY: Final = {"confirmed": 0, None: 1, "controlled_risk": 2}
"""El orden de R-EXP-4: confirmado, por revisar (sin clasificación), riesgo controlado."""
_HORIZON: Final = 400
"""Segundos de la cuadrícula: episodios y cobertura caen en ``[0, 400)``."""


def at(second: int) -> datetime:
    return ORIGIN + timedelta(seconds=second)


@dataclass(frozen=True)
class GeneratedEpisode:
    start: int
    end: int
    last_seen: int
    """La última detección: ``start ≤ last_seen ≤ end``."""
    family: str
    tier: str
    outcome: str | None
    episode_id: uuid.UUID
    condition_ms: int = 0

    def input(self) -> EpisodeInput:
        return EpisodeInput(
            episode_id=self.episode_id,
            family=self.family,
            tier=self.tier,
            started_at=at(self.start),
            ended_at=at(self.end),
            last_seen_at=at(self.last_seen),
            condition_duration_ms=self.condition_ms,
            classification_outcome=self.outcome,
        )

    @property
    def counts(self) -> bool:
        return self.family in _COUNTED_FAMILIES and self.tier == "tier_1"


@dataclass(frozen=True)
class ExposureCase:
    period: tuple[int, int]
    observable: tuple[tuple[int, int], ...]
    revoked: tuple[tuple[int, int], ...]
    episodes: tuple[GeneratedEpisode, ...]
    threshold: int

    @property
    def period_span(self) -> Span:
        return Span(at(self.period[0]), at(self.period[1]))

    def observable_spans(self) -> tuple[Span, ...]:
        return spans(self.observable)

    def revoked_spans(self) -> tuple[Span, ...]:
        return spans(self.revoked)

    def inputs(self) -> tuple[EpisodeInput, ...]:
        return tuple(episode.input() for episode in self.episodes)

    def with_episodes(self, episodes: tuple[GeneratedEpisode, ...]) -> ExposureCase:
        return replace(self, episodes=episodes)


def spans(pairs: tuple[tuple[int, int], ...]) -> tuple[Span, ...]:
    return tuple(Span(at(start), at(end)) for start, end in pairs)


def _pair(draw: st.DrawFn, low: int, high: int) -> tuple[int, int]:
    start = draw(st.integers(low, high - 1))
    end = draw(st.integers(start, min(high, start + 200)))
    return start, end


@st.composite
def coverage_inputs(draw: st.DrawFn) -> tuple[tuple[tuple[int, int], ...], ...]:
    """``(observable, revoked)``: intervalos sueltos (pueden solaparse, tocarse o estar vacíos);
    a veces la cobertura es completa, para que el umbral se cumpla."""
    observable = tuple(_pair(draw, 0, _HORIZON) for _ in range(draw(st.integers(0, 5))))
    if draw(st.booleans()):
        observable = ((0, _HORIZON), *observable)
    revoked = tuple(_pair(draw, 0, _HORIZON) for _ in range(draw(st.integers(0, 3))))
    return observable, revoked


@st.composite
def _episode(draw: st.DrawFn) -> GeneratedEpisode:
    start, end = _pair(draw, 0, _HORIZON)
    last_seen = draw(
        st.one_of(
            st.just(end),
            st.just(start),
            st.integers(start, end),
            st.integers(max(start, end - 30), end),
        )
    )
    span_ms = (end - start) * UNIT_MS
    return GeneratedEpisode(
        start=start,
        end=end,
        last_seen=last_seen,
        family=draw(
            st.one_of(st.sampled_from(("coexistence", "dwell")), st.sampled_from(FAMILIES))
        ),
        tier=draw(st.one_of(st.just("tier_1"), st.sampled_from(("tier_1", "tier_2")))),
        outcome=draw(st.one_of(st.sampled_from(("confirmed", None)), st.sampled_from(OUTCOMES))),
        episode_id=uuid.UUID(int=draw(st.integers(0, 2**64))),
        condition_ms=draw(st.integers(0, 2 * span_ms)),
    )


@st.composite
def episodes_with_segments(draw: st.DrawFn) -> tuple[GeneratedEpisode, ...]:
    """Episodios de cualquier familia, tier y clasificación, dentro o a caballo del periodo, con
    sesgo hacia los que cuentan (``coexistence``/``dwell``, ``tier_1``, confirmados o pendientes),
    para que la suma rara vez sea trivial. A veces un episodio se repite con otro ``episode_id``,
    las mismas horas y quizá otra clasificación: otro estándar del mismo tramo."""
    episodes: list[GeneratedEpisode] = []
    for _ in range(draw(st.integers(0, 6))):
        episode = draw(_episode())
        episodes.append(episode)
        if draw(st.integers(0, 3)) == 0:
            episodes.append(
                replace(
                    episode,
                    episode_id=uuid.UUID(int=draw(st.integers(2**64 + 1, 2**65))),
                    outcome=draw(st.sampled_from(("confirmed", None, episode.outcome))),
                )
            )
    return tuple(episodes)


@st.composite
def exposure_cases(draw: st.DrawFn) -> ExposureCase:
    period = (0, _HORIZON) if draw(st.booleans()) else _pair(draw, 0, _HORIZON)
    if period[1] == period[0]:
        period = (period[0], period[0] + 1)
    observable, revoked = draw(coverage_inputs())
    return ExposureCase(
        period=period,
        observable=observable,
        revoked=revoked,
        episodes=draw(episodes_with_segments()),
        threshold=draw(st.one_of(st.sampled_from((0, 80, 100)), st.integers(0, 100))),
    )


@dataclass(frozen=True)
class Oracle:
    confirmed_ms: int
    pending_ms: int
    controlled_ms: int
    observable_ms: int
    period_ms: int
    counted_ms: int
    """Los segundos contados del periodo (observables y sin revocación)."""
    contributions: tuple[tuple[GeneratedEpisode, int], ...]
    """Cada episodio confirmado que cuenta, con lo que aporta a la unión."""
    owner: dict[int, GeneratedEpisode]
    """El dueño de cada segundo contado que cae en zona (R-EXP-4)."""


def _inside(second: int, pairs: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= second < end for start, end in pairs)


def brute_force(case: ExposureCase) -> Oracle:
    """Suma directa, segundo a segundo, de lo que el indicador debe contar: un segundo contado
    cuenta una vez si algún episodio que cuenta lo tiene en su intervalo en zona
    ``[start, last_seen)``. Va al de mayor prioridad (confirmado, pendiente, riesgo controlado) y,
    entre los del mismo estado, al que empezó primero (desempate por ``episode_id``): los
    pendientes van aparte y sin los segundos ya confirmados, y el riesgo controlado, sin los de los
    otros dos."""
    low, high = case.period
    observable = {s for s in range(low, high) if _inside(s, case.observable)}
    counted = {s for s in observable if not _inside(s, case.revoked)}
    ranked = sorted(
        (e for e in case.episodes if e.counts and e.outcome in _PRIORITY),
        key=lambda e: (_PRIORITY[e.outcome], e.start, e.episode_id),
    )
    owner: dict[int, GeneratedEpisode] = {}
    for episode in ranked:
        for second in range(episode.start, episode.last_seen):
            if second in counted:
                owner.setdefault(second, episode)

    def owned_by(outcome: str | None) -> int:
        return sum(UNIT_MS for owned in owner.values() if owned.outcome == outcome)

    confirmed = [e for e in ranked if e.outcome == "confirmed"]
    contributions = tuple(
        (episode, sum(UNIT_MS for owned in owner.values() if owned is episode))
        for episode in confirmed
    )
    return Oracle(
        confirmed_ms=owned_by("confirmed"),
        pending_ms=owned_by(None),
        controlled_ms=owned_by("controlled_risk"),
        observable_ms=len(observable) * UNIT_MS,
        period_ms=(high - low) * UNIT_MS,
        counted_ms=len(counted) * UNIT_MS,
        contributions=contributions,
        owner=owner,
    )
