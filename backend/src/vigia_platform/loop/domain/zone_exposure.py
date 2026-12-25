"""La serie única de exposición de una zona (A-154; R-EXP-3 a 6; BR-LAZ-118 a 122).

Toda cifra de exposición de la plataforma sale de **una** serie por minuto: el indicador mensual
(``accreditation.exposure``) ya la pliega y, entrega a entrega, Métricas, las listas, el historial,
los indicadores de Proceso y el comprobador harán lo mismo. Nadie suma por su cuenta.

**Política de qué suma** (R-EXP-3, D5): solo los episodios de las familias ``COUNTED_FAMILIES``
con ``COUNTED_TIER``, igual en toda la plataforma. Esta lista vive **solo aquí**: cambiarla pide
otra adenda y una versión nueva de la fórmula (``exposure-vN``).

**Instantes contados** (R-EXP-5, ``counted_instants``): lo observable de U-02 (no lo degradado)
dentro del periodo, menos el tiempo con la compuerta de uso revocada y menos lo anterior a
``counts_from``, el instante desde el que cuenta la zona (A-152).

**De quién es cada instante** (R-EXP-4, ``exposure_series``): cada instante contado que cae en el
intervalo en zona ``[entró, última detección)`` de algún episodio (``loop.domain.time_in_zone``) es
de **un solo** episodio:

- por estado, con esta prioridad: confirmado, luego por revisar (sin ninguna clasificación), luego
  riesgo controlado;
- entre episodios del mismo estado, el que empezó primero y, si empatan, el de menor
  ``episode_id``;
- la falsa alarma y la operación autorizada no se quedan ningún instante (ni se lo quitan a nadie).

Así un mismo rato con varios hallazgos cuenta una vez (la unión por zona de A-153), lo pendiente
nunca suma lo ya confirmado y el riesgo controlado va aparte, sin restar nada a los otros dos (D3).

**La serie** (R-EXP-6): porciones ``MinuteSlice(minute_utc, episode_id, state, ms)`` en
milisegundos enteros, una por minuto UTC, episodio y estado. Cada porción cabe en su minuto y,
como toda zona horaria vigente desplaza la hora en minutos enteros, un minuto UTC es también un
minuto de la planta: los plegados por día, hora o franja local cortan **por instante** y suman
exactamente el todo. Un rato que cruza de hora se reparte entre las dos (D6).

**Plegados**: ``totals`` (un periodo cualquiera alineado al minuto; un borde que no lo está se
corta recalculando la serie con ese periodo), ``by_local_day``, ``by_local_hour``,
``by_local_slot`` (franjas de un ancho desde la medianoche local), ``hour_of_day`` (los cubos del
día del indicador mensual) y ``by_episode`` (el aporte de cada episodio). ``own_counted_ms`` da el
tiempo **propio** de un episodio en instantes contados, sin quitarle lo que comparte: su aporte
nunca lo supera (R-EXP-8).

Módulo **puro**: sin base, sin reloj, sin E/S y sin marco.
"""

from __future__ import annotations

import enum
import uuid
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Final, NamedTuple

from vigia_platform.loop.domain.enums import ClassificationOutcome
from vigia_platform.loop.domain.time_aggregation import (
    GRID_ORIGIN,
    MAX_WINDOW_MINUTES,
    MIN_WINDOW_MINUTES,
    bucket_start,
)

__all__ = [
    "COUNTED_FAMILIES",
    "COUNTED_STATES",
    "COUNTED_TIER",
    "MINUTES_PER_DAY",
    "MINUTE_MS",
    "RULE_VERSION",
    "EpisodeState",
    "LocalHour",
    "MinuteSlice",
    "Span",
    "StateTotals",
    "ZoneEpisode",
    "by_episode",
    "by_local_day",
    "by_local_hour",
    "by_local_slot",
    "counted_instants",
    "counts",
    "exposure_series",
    "fold",
    "from_ms",
    "hour_of_day",
    "measure_ms",
    "own_counted_ms",
    "state_of",
    "to_ms",
    "totals",
    "window_of_day",
]

COUNTED_FAMILIES: Final = frozenset({"coexistence", "dwell"})
"""Familias que suman en la exposición (BR-LAZ-118; R-EXP-3). La única lista de la plataforma."""
COUNTED_TIER: Final = "tier_1"
"""Solo tier 1: exige señal dura válida (RF-BOR-03)."""
RULE_VERSION: Final = "exposure-v4"
"""La versión de la regla de la serie (R-EXP-13), la misma para toda cifra guardada: el indicador
mensual (``accreditation.exposure.service.EXPOSURE_FORMULA``) y la fila de cada episodio
(``loop.episode_time_in_zone``). Cambiar esta política, la serie o sus plegados la sube."""
MINUTE_MS: Final = 60_000
MINUTES_PER_DAY: Final = 24 * 60

_MS: Final = timedelta(milliseconds=1)


def counts(family: str, tier: str) -> bool:
    """¿Suma en la exposición un episodio de ``family`` y ``tier``? (R-EXP-3)."""
    return family in COUNTED_FAMILIES and tier == COUNTED_TIER


class EpisodeState(enum.StrEnum):
    """El estado de un episodio para la exposición (R-EXP-4)."""

    CONFIRMED = "confirmed"
    PENDING = "pending"
    """Sin ninguna clasificación todavía: «por revisar»."""
    CONTROLLED = "controlled"
    """Riesgo controlado (``controlled_risk``): se muestra aparte y nunca suma a los otros (D3)."""
    FALSE_POSITIVE = "false_positive"
    AUTHORIZED = "authorized"
    """Operación autorizada."""


COUNTED_STATES: Final = (EpisodeState.CONFIRMED, EpisodeState.PENDING, EpisodeState.CONTROLLED)
"""Los estados que se quedan instantes, en orden de prioridad (R-EXP-4)."""
_RANK: Final = {state: rank for rank, state in enumerate(COUNTED_STATES)}

_BY_OUTCOME: Final = {
    ClassificationOutcome.CONFIRMED.value: EpisodeState.CONFIRMED,
    ClassificationOutcome.CONTROLLED_RISK.value: EpisodeState.CONTROLLED,
    ClassificationOutcome.FALSE_POSITIVE.value: EpisodeState.FALSE_POSITIVE,
    ClassificationOutcome.AUTHORIZED_OPERATION.value: EpisodeState.AUTHORIZED,
}


def state_of(classification_outcome: str | None) -> EpisodeState:
    """El estado de un episodio por la última clasificación de su hallazgo (``None``: pendiente).
    Una clasificación desconocida es un error: nunca se adivina en qué estado suma."""
    if classification_outcome is None:
        return EpisodeState.PENDING
    try:
        return _BY_OUTCOME[classification_outcome]
    except KeyError:
        raise ValueError(f"clasificación desconocida: {classification_outcome!r}") from None


# --- instantes -------------------------------------------------------------------------------


def to_ms(moment: datetime) -> int:
    """Milisegundos desde 1970-01-01T00:00Z (la marca tiene que llevar zona horaria)."""
    if moment.utcoffset() is None:
        raise ValueError("marca sin zona horaria")
    return (moment.astimezone(UTC) - GRID_ORIGIN) // _MS


def from_ms(value: int) -> datetime:
    """La marca UTC de ``value`` milisegundos desde 1970-01-01T00:00Z."""
    return GRID_ORIGIN + value * _MS


@dataclass(frozen=True, slots=True)
class Span:
    """Intervalo semiabierto ``[start, end)`` con zona horaria."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if to_ms(self.end) < to_ms(self.start):
            raise ValueError("el intervalo termina antes de empezar")


type _Spans = Sequence[tuple[int, int]]


def _normalized(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Ordenados, sin vacíos y fusionados los que se tocan o se solapan."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(span for span in spans if span[1] > span[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _touching(spans: _Spans, low: int, high: int) -> _Spans:
    """Los de ``spans`` (normalizada) que se solapan con ``[low, high)``, por bisección."""
    first = bisect_right(spans, low, key=lambda span: span[1])
    last = bisect_left(spans, high, key=lambda span: span[0])
    return spans[first:last]


def _subtract(base: _Spans, removed: _Spans) -> list[tuple[int, int]]:
    """``base`` menos ``removed``; las dos normalizadas."""
    result: list[tuple[int, int]] = []
    for start, end in base:
        cursor = start
        for cut_start, cut_end in _touching(removed, start, end):
            if cut_start > cursor:
                result.append((cursor, cut_start))
            cursor = max(cursor, cut_end)
        if cursor < end:
            result.append((cursor, end))
    return result


def _clip(spans: _Spans, low: int, high: int) -> list[tuple[int, int]]:
    """``spans`` (normalizada) dentro de ``[low, high)``."""
    return [(max(low, start), min(high, end)) for start, end in _touching(spans, low, high)]


def _ms_spans(spans: Iterable[Span]) -> list[tuple[int, int]]:
    return [(to_ms(span.start), to_ms(span.end)) for span in spans]


def counted_instants(
    observable: Iterable[Span],
    revoked: Iterable[Span],
    period: Span,
    *,
    counts_from: datetime | None = None,
) -> tuple[tuple[int, int], ...]:
    """Los instantes contados en milisegundos, normalizados (R-EXP-5): observable ∩ periodo, menos
    la compuerta de uso revocada y menos lo anterior a ``counts_from`` (A-152)."""
    low, high = to_ms(period.start), to_ms(period.end)
    if counts_from is not None:
        low = max(low, to_ms(counts_from))
    clipped = ((max(low, start), min(high, end)) for start, end in _ms_spans(observable))
    return tuple(_subtract(_normalized(clipped), _normalized(_ms_spans(revoked))))


def measure_ms(spans: Iterable[tuple[int, int]]) -> int:
    return sum(end - start for start, end in spans)


# --- episodios -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneEpisode:
    """Un episodio de la zona con su estado y su intervalo en zona ``[entered_at, last_seen_at)``
    (``loop.domain.time_in_zone``)."""

    episode_id: uuid.UUID
    family: str
    tier: str
    state: EpisodeState
    entered_at: datetime
    last_seen_at: datetime

    def __post_init__(self) -> None:
        if to_ms(self.last_seen_at) < to_ms(self.entered_at):
            raise ValueError("la última detección es anterior a la entrada")

    @property
    def in_zone(self) -> tuple[int, int]:
        return to_ms(self.entered_at), to_ms(self.last_seen_at)

    @property
    def counts(self) -> bool:
        """¿Se queda instantes en la serie? Familia y tier de la política, y estado contado."""
        return counts(self.family, self.tier) and self.state in _RANK


def own_counted_ms(episode: ZoneEpisode, counted: Sequence[tuple[int, int]]) -> int:
    """El tiempo **propio** del episodio en instantes contados (``counted`` normalizada): su
    intervalo en zona ∩ lo contado, sin quitarle lo que comparte con otros (R-EXP-8)."""
    low, high = episode.in_zone
    return measure_ms(_clip(counted, low, high)) if high > low else 0


def _order(episode: ZoneEpisode) -> tuple[int, int, uuid.UUID]:
    return _RANK[episode.state], to_ms(episode.entered_at), episode.episode_id


# --- la serie --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class MinuteSlice:
    """Lo que un episodio se queda de un minuto UTC: ``ms`` de ``[minute_utc, +1 min)``."""

    minute_utc: datetime
    episode_id: uuid.UUID
    state: EpisodeState
    ms: int


def exposure_series(
    episodes: Iterable[ZoneEpisode], counted: Sequence[tuple[int, int]], period: Span
) -> tuple[MinuteSlice, ...]:
    """La serie del periodo (R-EXP-4 y 6): las porciones por minuto UTC, en orden de minuto, de
    prioridad del estado, de entrada y de ``episode_id``. ``counted``: ``counted_instants``; lo que
    caiga fuera de ``period`` no cuenta."""
    low, high = to_ms(period.start), to_ms(period.end)
    inside = _clip(_normalized(counted), low, high)
    # Lo ya asignado, normalizado: lo que un episodio posterior en el orden ya no puede tomar.
    taken: list[tuple[int, int]] = []
    amounts: dict[tuple[int, int, int, uuid.UUID], int] = {}
    for episode in sorted((e for e in episodes if e.counts), key=_order):
        start, end = episode.in_zone
        if end <= start:
            continue
        mine = _subtract(_clip(inside, start, end), taken)
        if not mine:
            continue
        _take(taken, mine)
        rank, entered, episode_id = _order(episode)
        for piece_start, piece_end in mine:
            minute = piece_start - piece_start % MINUTE_MS
            while minute < piece_end:
                share = min(piece_end, minute + MINUTE_MS) - max(piece_start, minute)
                key = (minute, rank, entered, episode_id)
                amounts[key] = amounts.get(key, 0) + share
                minute += MINUTE_MS
    return tuple(
        MinuteSlice(
            minute_utc=from_ms(minute),
            episode_id=episode_id,
            state=COUNTED_STATES[rank],
            ms=amount,
        )
        for (minute, rank, _, episode_id), amount in sorted(amounts.items())
    )


def _take(taken: list[tuple[int, int]], mine: Sequence[tuple[int, int]]) -> None:
    """Añade ``mine`` (normalizada, disjunta de ``taken``) a ``taken``, fusionando solo el tramo
    afectado."""
    low, high = mine[0][0], mine[-1][1]
    first = bisect_left(taken, low, key=lambda span: span[1])
    last = bisect_right(taken, high, key=lambda span: span[0])
    taken[first:last] = _normalized((*taken[first:last], *mine))


# --- plegados --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class StateTotals:
    """Milisegundos por estado de un plegado de la serie."""

    confirmed_ms: int = 0
    pending_ms: int = 0
    controlled_ms: int = 0

    def __add__(self, other: StateTotals) -> StateTotals:
        return StateTotals(
            confirmed_ms=self.confirmed_ms + other.confirmed_ms,
            pending_ms=self.pending_ms + other.pending_ms,
            controlled_ms=self.controlled_ms + other.controlled_ms,
        )

    def of(self, state: EpisodeState) -> int:
        """Los milisegundos de ``state``; 0 para los estados que no se quedan instantes."""
        if state is EpisodeState.CONFIRMED:
            return self.confirmed_ms
        if state is EpisodeState.PENDING:
            return self.pending_ms
        if state is EpisodeState.CONTROLLED:
            return self.controlled_ms
        return 0


_ZERO: Final = StateTotals()


def _single(piece: MinuteSlice) -> StateTotals:
    if piece.state is EpisodeState.CONFIRMED:
        return StateTotals(confirmed_ms=piece.ms)
    if piece.state is EpisodeState.PENDING:
        return StateTotals(pending_ms=piece.ms)
    return StateTotals(controlled_ms=piece.ms)


def _aligned(moment: datetime) -> int:
    value = to_ms(moment)
    if value % MINUTE_MS:
        raise ValueError("el borde no cae en un minuto: recalcula la serie con ese periodo")
    return value


def totals(
    series: Iterable[MinuteSlice], *, start: datetime | None = None, end: datetime | None = None
) -> StateTotals:
    """El total por estado de la serie, o de ``[start, end)`` si se da (bordes en minuto)."""
    low = None if start is None else _aligned(start)
    high = None if end is None else _aligned(end)
    result = _ZERO
    for piece in series:
        minute = to_ms(piece.minute_utc)
        if (low is None or minute >= low) and (high is None or minute < high):
            result += _single(piece)
    return result


def fold[K: Hashable](
    series: Iterable[MinuteSlice], key: Callable[[MinuteSlice], K]
) -> Mapping[K, StateTotals]:
    """La serie plegada por ``key``: el total por estado de cada clave, en orden de aparición."""
    result: dict[K, StateTotals] = {}
    for piece in series:
        group = key(piece)
        result[group] = result.get(group, _ZERO) + _single(piece)
    return result


def _local(piece: MinuteSlice, timezone: tzinfo) -> datetime:
    """El minuto de la planta en que cae la porción: el mismo instante, en la hora local."""
    local = piece.minute_utc.astimezone(timezone)
    if local.second or local.microsecond:
        raise ValueError("la zona horaria no desplaza la hora en minutos enteros")
    return local


def by_local_day(series: Iterable[MinuteSlice], timezone: tzinfo) -> Mapping[date, StateTotals]:
    """El total por estado de cada día de la planta."""
    return fold(series, lambda piece: _local(piece, timezone).date())


class LocalHour(NamedTuple):
    """Una hora de la planta: su día y su hora de pared, con el desfase con UTC en minutos.

    El desfase separa lo que el reloj de pared junta: el día del cambio de hora, la hora repetida
    sale dos veces y la que se salta, ninguna. En un huso de cuarto de hora que cambia a mitad de
    hora (Chatham, de +12:45 a +13:45 a las 02:45), el trozo de hora de antes del cambio y el de
    después salen aparte."""

    day: date
    hour: int
    utc_offset_minutes: int


def by_local_hour(
    series: Iterable[MinuteSlice], timezone: tzinfo
) -> Mapping[LocalHour, StateTotals]:
    """El total por estado de cada hora de la planta (``LocalHour``)."""

    def hour(piece: MinuteSlice) -> LocalHour:
        local = _local(piece, timezone)
        offset = local.utcoffset() or timedelta(0)
        return LocalHour(local.date(), local.hour, offset // timedelta(minutes=1))

    return fold(series, hour)


def _width(width_minutes: int) -> int:
    if type(width_minutes) is not int or not (
        MIN_WINDOW_MINUTES <= width_minutes <= MAX_WINDOW_MINUTES
    ):
        raise ValueError("ancho de franja fuera de 15 a 480 minutos")
    return width_minutes


def by_local_slot(
    series: Iterable[MinuteSlice], timezone: tzinfo, width_minutes: int
) -> Mapping[tuple[date, int], StateTotals]:
    """El total por estado de cada franja de ``width_minutes`` del reloj de la planta, contadas
    desde la medianoche local: la clave es el día y el minuto del día en que empieza la franja."""
    width = _width(width_minutes)

    def slot(piece: MinuteSlice) -> tuple[date, int]:
        local = _local(piece, timezone)
        return local.date(), (local.hour * 60 + local.minute) // width * width

    return fold(series, slot)


def hour_of_day(
    series: Iterable[MinuteSlice],
    timezone: tzinfo,
    width_minutes: int,
    state: EpisodeState = EpisodeState.CONFIRMED,
) -> tuple[int, ...]:
    """Los cubos del día del indicador mensual: ``ceil(1440 / ancho)`` totales de ``state``, uno
    por cubo del reloj de la planta desde la medianoche, sumando todos los días (D6: por instante,
    no por la hora de inicio). Si el ancho no divide el día, el último cubo termina después de las
    24:00 y ningún instante cae en esa cola."""
    width = _width(width_minutes)
    buckets = [0] * -(-MINUTES_PER_DAY // width)
    for piece in series:
        if piece.state is state:
            local = _local(piece, timezone)
            buckets[(local.hour * 60 + local.minute) // width] += piece.ms
    return tuple(buckets)


def _minute_of_day(moment: datetime, timezone: tzinfo) -> int:
    local = moment.astimezone(timezone)
    if local.second or local.microsecond:
        raise ValueError("la zona horaria no desplaza la hora en minutos enteros")
    return local.hour * 60 + local.minute


def window_of_day(
    series: Iterable[MinuteSlice],
    timezone: tzinfo,
    width_minutes: int,
    period: Span,
    state: EpisodeState = EpisodeState.CONFIRMED,
) -> tuple[tuple[int, int], ...]:
    """Los cubos del día del indicador mensual en una zona unipersonal (R-EXP-9, BR-LAZ-06): las
    ventanas de la **cuadrícula única** (``GRID_ORIGIN``, la misma de ``occurred_at_bucket`` y de
    Métricas), cada una con la clave del minuto del día de la planta en que empieza, sumando todos
    los días del periodo. Cada rato va a la ventana que contiene su instante (D6) y la ventana es
    del día en que empieza. Salen ``(minuto del día, ms de state)`` en orden de minuto, también
    las ventanas del periodo sin nada (0). Si el ancho no divide el día o el huso no es múltiplo
    del ancho, las claves no empiezan a medianoche: es la misma ventana que se presenta en la
    lista y en el detalle."""
    width = _width(width_minutes)
    step = timedelta(minutes=width)
    found: dict[int, int] = {}
    window = bucket_start(period.start.astimezone(UTC), width)
    while window < period.end:
        found.setdefault(_minute_of_day(window, timezone), 0)
        window += step
    for piece in series:
        if piece.state is state:
            key = _minute_of_day(bucket_start(piece.minute_utc, width), timezone)
            found[key] = found.get(key, 0) + piece.ms
    return tuple(sorted(found.items()))


def by_episode(series: Iterable[MinuteSlice]) -> Mapping[uuid.UUID, StateTotals]:
    """El aporte de cada episodio a la serie (lo que se queda, no su tiempo propio)."""
    return fold(series, lambda piece: piece.episode_id)
