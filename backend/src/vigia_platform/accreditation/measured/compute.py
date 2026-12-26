"""Cálculo puro del día de Métricas de una zona (A-139; A-154, E5).

Módulo **puro**: sin FastAPI, sin SQLAlchemy, sin E/S y sin hora del sistema. ``service`` le pasa
lo que leyó (los minutos recibidos, los episodios con su última clasificación, las señales y los
meses de la serie única) y la consola muestra lo que devuelve: no suma ni recalcula nada.

**La exposición del día** (A-154, E5; R-EXP-6) es la del tiempo en zona: ``DayReport.in_zone``
pliega la serie única de la zona (``measured.in_zone``) con el día, sus horas, sus franjas (o las
ventanas de una zona unipersonal) y la cifra de cada observación (``ObservationReport.in_zone``).
Todo lo de abajo es **otra magnitud** (R-EXP-11): «visto por la cámara con la máquina en marcha»
(A-139, ``Totals.seen_running_ms``), que se sigue dando con su nombre y nunca se rotula
«Exposición».

**Definiciones de lo visto en marcha** (A-139; valen para ``Totals``, ``hours``, ``bands``,
``presence`` y ``moments``):

- **Visto en marcha**: suma de ``presence_running_ms`` de los minutos recibidos: alguien dentro
  con la máquina en marcha. Lo medido con la máquina parada no cuenta (sale aparte, en
  ``stopped_presence_ms``).
- **A qué observación pertenece un minuto** (``owner``): a la que tiene su episodio, de inicio a fin
  y con su ventana de agrupación, encima de ese minuto. Si hay varias, gana la que **no** es de
  riesgo controlado y, entre las que queden, la más cercana al centro del minuto. Un minuto sin
  observación es ``unobserved`` (por ejemplo, antes de activar la zona). El minuto entero es de
  una sola observación: no se reparte.
- **No suman** los minutos de una falsa alarma ni de un trabajo autorizado: salen aparte.
- **Lo visto en marcha que no se descarta** (``Totals.exposure_ms``, nombre de A-139 que se retira
  en E8) = medido sin falsas alarmas ni autorizadas = confirmada + por revisar + riesgo controlado +
  sin observación, exactamente.
- **Porcentaje** = exposición total / tiempo en marcha con dato. Sin marcha, ``None``: nunca 0 ni
  100 %.
- **Varias zonas de un nodo** (``node_totals``): la suma de las zonas. El denominador es el
  **mayor** tiempo en marcha de las zonas, no la suma, y el porcentaje se lee «hasta»: con personas
  en dos zonas a la vez, cuenta en cada una. Nunca pasa de 1.

**Horas, franjas y días** reparten los mismos minutos por su inicio en la hora de la planta: lo de
por hora y lo de por franja suman lo del día.

**Zona unipersonal** (BR-LAZ-06): nada más fino que su ventana sale de aquí. Los minutos se suman
en ventanas de la cuadrícula de ``loop.domain.time_aggregation``; una ventana es del día en que
**empieza** y solo cuenta cuando terminó antes de ``closed_before``. Los puntos no dicen a qué
observación pertenecen, las marcas de las observaciones son el inicio de su ventana y no salen ni
las bajadas de la máquina ni las señales de resguardo, que llevan el minuto.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.measured.in_zone import (
    InZoneDay,
    ZoneInZone,
    day_in_zone,
    observation_figures,
    single_day_in_zone,
)
from vigia_platform.loop.domain.enums import ClassificationOutcome, FindingLifecycleState
from vigia_platform.loop.domain.episode_time_in_zone import EpisodeFacts, ListedTimeInZone
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import state_of

__all__ = [
    "DEFAULT_BAND_STARTS",
    "MEASURED_NOTICE_ES",
    "MINUTE",
    "RECEIVE_GRACE",
    "SPEED_STEP_MINUTES",
    "Band",
    "Counts",
    "DayReport",
    "HourTotals",
    "MinuteInput",
    "MinuteState",
    "Moment",
    "NodeTotals",
    "ObservationInput",
    "ObservationReport",
    "PresencePoint",
    "SignalReport",
    "Span",
    "SpeedSeries",
    "Stop",
    "Totals",
    "band_spans",
    "day_report",
    "node_totals",
    "observation_state",
    "owner",
    "ratio",
]

MINUTE: Final = timedelta(minutes=1)
_HALF: Final = timedelta(seconds=30)
_ZERO: Final = timedelta(0)
RECEIVE_GRACE: Final = timedelta(minutes=2)
"""Un minuto se espera cuando terminó hace este tiempo: antes todavía está de camino."""
SPEED_STEP_MINUTES: Final = 5
"""La velocidad sale como la media de cada 5 minutos (o de la ventana, si es unipersonal)."""
DEFAULT_BAND_STARTS: Final = (time(0), time(6), time(12), time(18))
"""Las franjas del día de una planta sin turnos configurados."""

MEASURED_NOTICE_ES: Final = (
    "Exposición: el tiempo en zona de las observaciones, de la primera a la última detección. Lo"
    " visto por la cámara con la máquina en marcha es otro dato y sale aparte. Es un hecho medido y"
    " un insumo interno para priorizar mejoras; no es una meta ni mide el desempeño de nadie."
)
"""Texto fijo de BR-LAZ-123 que acompaña a toda presentación de Métricas (A-139; A-154, E5)."""

type Span = tuple[int, int]
"""``[desde, hasta)`` en minutos transcurridos desde el inicio del día."""


class MinuteState(enum.StrEnum):
    """Cómo cuenta un minuto con presencia en marcha."""

    CONFIRMED = "confirmed"
    PENDING = "pending"
    CONTROLLED = "controlled"
    UNOBSERVED = "unobserved"
    FALSE_ALARM = "false_alarm"
    AUTHORIZED = "authorized"


EXCLUDED: Final = frozenset({MinuteState.FALSE_ALARM, MinuteState.AUTHORIZED})
"""Lo que se midió y no suma en la exposición total."""

_STATES: Final[Mapping[str | None, MinuteState]] = {
    None: MinuteState.PENDING,
    ClassificationOutcome.CONFIRMED.value: MinuteState.CONFIRMED,
    ClassificationOutcome.FALSE_POSITIVE.value: MinuteState.FALSE_ALARM,
    ClassificationOutcome.AUTHORIZED_OPERATION.value: MinuteState.AUTHORIZED,
    ClassificationOutcome.CONTROLLED_RISK.value: MinuteState.CONTROLLED,
}


def observation_state(outcome: str | None) -> MinuteState:
    """El estado de una observación por su última clasificación; sin ninguna, por revisar."""
    return _STATES[outcome]


# --- Entradas ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class MinuteInput:
    """Un minuto recibido de la zona (si lo mandaron dos nodos, ya sumado)."""

    minute: datetime
    running_ms: int
    presence_ms: int = 0
    presence_running_ms: int = 0
    entries: int = 0
    speed: float | None = None
    stopped_ms: int = 0
    """Lo que la señal de energía dijo «parada» en el minuto: ni en marcha ni sin lectura."""
    fell: bool = False
    """¿La señal de energía cayó dentro del minuto?"""
    stop_seen: bool = True
    """¿Hay prueba de la parada, o solo falta la lectura de marcha (el nodo volvía de un corte)?"""


@dataclass(frozen=True, slots=True, kw_only=True)
class ObservationInput:
    """Un episodio de la zona con la última clasificación de su hallazgo."""

    finding_state_id: uuid.UUID | None
    started_at: datetime
    ended_at: datetime
    condition_ms: int
    standard_id: uuid.UUID
    standard_version: int
    lifecycle_state: str
    outcome: str | None
    window_minutes: int | None = None
    """Si la zona era unipersonal cuando ocurrió, la ventana con que se marcó su hallazgo."""
    episode_id: uuid.UUID | None = None
    """Para su tiempo en zona (A-154, E5): sin él, la observación no lleva cifra."""
    family: str = ""
    tier: str = ""
    continues_open: bool = False
    closing_wait_ms: int | None = None
    """La espera de cierre del catálogo vigente en ``ended_at`` (``closing_wait``)."""
    trial: bool = False
    """Del ensayo (A-152, ``shared.trial``): no aporta nada."""

    @property
    def state(self) -> MinuteState:
        return observation_state(self.outcome)

    def facts(self) -> EpisodeFacts | None:
        """El episodio como lo leen la serie y la fila de ``loop.episode_time_in_zone``."""
        if self.episode_id is None:
            return None
        return EpisodeFacts(
            episode_id=self.episode_id,
            family=self.family,
            tier=self.tier,
            state=state_of(self.outcome),
            trial=self.trial,
            started_at=self.started_at,
            ended_at=self.ended_at,
            continues_open=self.continues_open,
            closing_wait_ms=self.closing_wait_ms,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class SignalReport:
    """Una señal en un día: lo que estuvo activa, lo que tuvo lectura, sus cambios y tramos."""

    signal_code: str
    asserted_ms: int
    valid_ms: int
    changes: int
    spans: tuple[Span, ...] = ()


# --- Salidas -------------------------------------------------------------------------------------


def ratio(exposure_ms: int, running_ms: int) -> float | None:
    """Exposición / tiempo en marcha; ``None`` sin marcha (nunca 0 ni 100 %)."""
    if running_ms <= 0:
        return None
    return exposure_ms / running_ms


@dataclass(frozen=True, slots=True, kw_only=True)
class Totals:
    """Sumas de un conjunto de minutos. ``+`` une conjuntos disjuntos."""

    minutes_expected: int = 0
    minutes_received: int = 0
    running_ms: int = 0
    stopped_presence_ms: int = 0
    confirmed_ms: int = 0
    pending_ms: int = 0
    controlled_ms: int = 0
    unobserved_ms: int = 0
    false_alarm_ms: int = 0
    authorized_ms: int = 0

    def __add__(self, other: Totals) -> Totals:
        return Totals(
            **{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(Totals)}
        )

    @property
    def exposure_ms(self) -> int:
        """La exposición total: lo medido menos falsas alarmas y trabajos autorizados."""
        return self.confirmed_ms + self.pending_ms + self.controlled_ms + self.unobserved_ms

    @property
    def measured_ms(self) -> int:
        """Todo lo medido con la máquina en marcha: Σ ``presence_running_ms``."""
        return self.exposure_ms + self.false_alarm_ms + self.authorized_ms

    @property
    def seen_running_ms(self) -> int:
        """«Visto por la cámara con la máquina en marcha» (R-EXP-11): ``measured_ms`` con el nombre
        que nunca se confunde con la exposición (A-154, R4)."""
        return self.measured_ms

    @property
    def exposure_ratio(self) -> float | None:
        return ratio(self.exposure_ms, self.running_ms)


@dataclass(frozen=True, slots=True, kw_only=True)
class Counts:
    """Las observaciones por estado. Las de riesgo controlado no cuentan como registradas."""

    confirmed: int = 0
    pending: int = 0
    controlled: int = 0
    false_alarm: int = 0
    authorized: int = 0

    def __add__(self, other: Counts) -> Counts:
        return Counts(
            **{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(Counts)}
        )

    @property
    def reviewed(self) -> int:
        return self.confirmed + self.false_alarm + self.authorized

    @property
    def registered(self) -> int:
        return self.reviewed + self.pending


@dataclass(frozen=True, slots=True)
class HourTotals:
    hour: int
    """La hora local del día (0 a 23); en una ventana de varias horas, la hora en que empieza."""
    totals: Totals


@dataclass(frozen=True, slots=True)
class Band:
    """Una franja del día: los turnos de la planta, sin nombre, o cuatro franjas de 6 horas."""

    span: Span
    exposure_ms: int


@dataclass(frozen=True, slots=True)
class Stop:
    """Una bajada de la máquina: el minuto en que empezó y cuánto duró."""

    at: int
    duration_ms: int


@dataclass(frozen=True, slots=True)
class PresencePoint:
    at: int
    measured_ms: int
    entries: int
    state: MinuteState
    observation: int | None
    """Su posición en ``observations``; ``None`` sin observación, si empezó otro día o en una
    zona unipersonal."""


@dataclass(frozen=True, slots=True)
class Moment:
    """Minutos seguidos con presencia del mismo estado y de la misma observación."""

    span: Span
    measured_ms: int
    entries: int
    state: MinuteState
    observation: int | None


@dataclass(frozen=True, slots=True)
class SpeedSeries:
    step_minutes: int
    start: int
    values: tuple[float | None, ...]
    running_mean: float | None
    """La media de los minutos con la máquina en marcha."""


@dataclass(frozen=True, slots=True)
class ObservationReport:
    finding_state_id: uuid.UUID | None
    started_at: datetime
    ended_at: datetime
    at: int
    """Minutos desde el inicio del día hasta su inicio."""
    condition_ms: int
    exposure_ms: int | None
    """Lo visto en marcha en los minutos que le pertenecen (A-139); ``None`` en una zona
    unipersonal."""
    state: MinuteState
    lifecycle_state: str
    closed: bool
    standard_id: uuid.UUID
    standard_version: int
    in_zone: ListedTimeInZone | None = None
    """Su tiempo en zona y lo que aporta a la serie (A-154, R-EXP-8), con los campos de las listas
    del lazo; ``None`` en una zona unipersonal (R-EXP-9), sin los meses leídos o sin episodio."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DayReport:
    day: date
    start: datetime
    minutes: int
    """Lo que dura el día: 1 440, o 1 380 o 1 500 en un cambio de hora."""
    elapsed_minutes: int
    """Hasta dónde se espera algún dato: lo demás no ha pasado o aún está de camino."""
    totals: Totals
    counts: Counts
    active: tuple[Span, ...]
    hours: tuple[HourTotals, ...]
    bands: tuple[Band, ...]
    gaps: tuple[Span, ...]
    running: tuple[Span, ...]
    stops: tuple[Stop, ...]
    presence: tuple[PresencePoint, ...]
    moments: tuple[Moment, ...]
    exposure_moments: int
    """Los momentos que suman en la exposición total."""
    longest_moment: int | None
    """La posición en ``moments`` del más largo de los que suman."""
    speed: SpeedSeries | None
    signals: tuple[SignalReport, ...] | None
    """``None`` si no se leyeron (periodos largos)."""
    observations: tuple[ObservationReport, ...]
    in_zone: InZoneDay | None = None
    """La exposición del día desde la serie única (A-154, E5); ``None`` sin los meses leídos."""


# --- A qué observación pertenece un minuto -------------------------------------------------------


def _covers(observation: ObservationInput, start: datetime, end: datetime) -> bool:
    return observation.started_at < end and (
        observation.ended_at > start or observation.started_at >= start
    )


def _distance(observation: ObservationInput, moment: datetime) -> timedelta:
    if observation.started_at > moment:
        return observation.started_at - moment
    if observation.ended_at < moment:
        return moment - observation.ended_at
    return _ZERO


def owner(minute: datetime, observations: Sequence[ObservationInput]) -> int | None:
    """La posición en ``observations`` de la observación dueña del minuto, o ``None``."""
    end = minute + MINUTE
    center = minute + _HALF
    candidates = [
        (
            observation.state is MinuteState.CONTROLLED,
            _distance(observation, center),
            abs(observation.started_at - center),
            index,
        )
        for index, observation in enumerate(observations)
        if _covers(observation, minute, end)
    ]
    return min(candidates)[-1] if candidates else None


# --- Piezas del día ------------------------------------------------------------------------------


def _offset(moment: datetime, start: datetime) -> int:
    return (moment - start) // MINUTE


def _runs(offsets: Iterable[int], width: int) -> tuple[Span, ...]:
    """Los tramos seguidos de casillas de ``width`` minutos (``offsets``, en orden)."""
    spans: list[Span] = []
    for at in offsets:
        if spans and spans[-1][1] == at:
            spans[-1] = (spans[-1][0], at + width)
        else:
            spans.append((at, at + width))
    return tuple(spans)


def _clipped(
    spans: Iterable[tuple[datetime, datetime]], start: datetime, end: datetime
) -> tuple[Span, ...]:
    """Intervalos de instantes recortados al día, en minutos (el final, hacia arriba)."""
    result = []
    for since, until in spans:
        low, high = max(since, start), min(until, end)
        if low < high:
            result.append((_offset(low, start), -(-(high - start) // MINUTE)))
    return tuple(sorted(result))


def band_spans(starts: Iterable[time], day: date, zone: ZoneInfo) -> tuple[Span, ...]:
    """Las franjas de un día: de 00:00 al siguiente 00:00, cortado en cada ``starts`` local."""
    low = datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)
    high = datetime.combine(day + timedelta(days=1), time(), tzinfo=zone).astimezone(UTC)
    cuts = {
        _offset(datetime.combine(day, value, tzinfo=zone).astimezone(UTC), low) for value in starts
    }
    edges = [0, *sorted(cut for cut in cuts if 0 < cut < _offset(high, low)), _offset(high, low)]
    return tuple(pairwise(edges))


def _stops(minutes: Mapping[int, MinuteInput]) -> tuple[Stop, ...]:
    """Las bajadas: tramos seguidos con la máquina parada que empezaron estando en marcha.

    Un día que amanece parado, o un arranque tras un hueco, no es una bajada: no se vio caer. Un
    minuto sin prueba de parada (``stop_seen``) continúa la que ya hay, pero no empieza otra.
    """
    stops: list[Stop] = []
    current: tuple[int, int, bool] | None = None
    last = None
    ran = False  # ¿estaba en marcha, sin un hueco desde entonces?
    for at in sorted(minutes):
        row = minutes[at]
        joined = last == at - 1
        ran = ran and joined
        if row.stopped_ms > 0 and (row.stop_seen or (current is not None and joined)):
            if current is not None and joined:
                current = (current[0], current[1] + row.stopped_ms, current[2])
            else:
                if current is not None and current[2]:
                    stops.append(Stop(current[0], current[1]))
                current = (at, row.stopped_ms, row.fell or ran)
        elif current is not None:
            if current[2]:
                stops.append(Stop(current[0], current[1]))
            current = None
        if row.stopped_ms == 0:
            ran = True
        elif row.stop_seen:
            ran = False
        last = at
    if current is not None and current[2]:
        stops.append(Stop(current[0], current[1]))
    return tuple(stops)


def _moments(points: Sequence[PresencePoint], width: int) -> tuple[Moment, ...]:
    found: list[Moment] = []
    latest: dict[tuple[MinuteState, int | None], int] = {}
    for point in points:
        key = (point.state, point.observation)
        index = latest.get(key)
        if index is not None and found[index].span[1] == point.at:
            previous = found[index]
            found[index] = Moment(
                (previous.span[0], point.at + width),
                previous.measured_ms + point.measured_ms,
                previous.entries + point.entries,
                *key,
            )
            continue
        latest[key] = len(found)
        found.append(Moment((point.at, point.at + width), point.measured_ms, point.entries, *key))
    return tuple(found)


def _speed(minutes: Mapping[int, MinuteInput], step: int, start: int) -> SpeedSeries | None:
    sums: dict[int, list[float]] = {}
    running: list[float] = []
    for at, row in minutes.items():
        if row.speed is not None:
            if row.running_ms > 0:
                running.append(row.speed)
            found = sums.setdefault((at - start) // step, [0.0, 0.0])
            found[0] += row.speed
            found[1] += 1
    if not sums:
        return None
    return SpeedSeries(
        step,
        start,
        tuple(
            round(sums[index][0] / sums[index][1], 1) if index in sums else None
            for index in range(max(sums) + 1)
        ),
        round(sum(running) / len(running), 1) if running else None,
    )


_FIELD: Final[Mapping[MinuteState, str]] = {state: f"{state.value}_ms" for state in MinuteState}


@dataclass(slots=True)
class _Sums:
    """Un acumulador de ``Totals`` (la suma de ``Totals`` por minuto sería lenta en un mes)."""

    values: dict[str, int] = field(default_factory=dict)

    def add(self, name: str, value: int) -> None:
        self.values[name] = self.values.get(name, 0) + value

    def totals(self) -> Totals:
        return Totals(**self.values)


def _closed(observation: ObservationInput) -> bool:
    return observation.lifecycle_state == FindingLifecycleState.CLOSED.value


def day_report(
    *,
    day: date,
    zone: ZoneInfo,
    now: datetime,
    created_at: datetime,
    minutes: Iterable[MinuteInput],
    observations: Sequence[ObservationInput],
    band_starts: Iterable[time] = DEFAULT_BAND_STARTS,
    active: Iterable[tuple[datetime, datetime]] = (),
    signals: Iterable[SignalReport] | None = (),
    window_minutes: int | None = None,
    closed_before: datetime | None = None,
    in_zone: ZoneInZone | None = None,
) -> DayReport:
    """El día de Métricas de una zona en un día local.

    ``minutes`` y ``observations`` pueden traer de más (el día siguiente o el anterior): solo
    cuenta lo del día, pero un minuto puede ser de una observación que empezó antes.
    ``window_minutes`` es la ventana de una zona unipersonal (``None`` si no lo es) y
    ``closed_before``, cuándo tiene que haber terminado una ventana para salir. ``in_zone``: los
    meses de la serie única de la zona (A-154, E5), de los que salen la exposición del día y la
    cifra de cada observación.
    """
    start = datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=zone).astimezone(UTC)
    single = window_minutes is not None
    width = window_minutes or 1
    length = _offset(end, start)
    since = max(start, created_at)

    def slot(moment: datetime) -> datetime:
        return bucket_start(moment, width) if single else moment

    # Las casillas que se esperan: cada minuto terminado, o cada ventana cerrada, y con su margen.
    if single:
        first = slot(since)
        first = first if first >= since else first + timedelta(minutes=width)
        closed = closed_before if closed_before is not None else now
        settled = _offset(slot(closed), start)
        expected = [
            _offset(moment, start)
            for moment in _steps(first, end, width)
            if moment + timedelta(minutes=width) <= closed
        ]
    else:
        settled = _offset(now - RECEIVE_GRACE, start)
        expected = list(range(-(-(since - start) // MINUTE), min(length, settled)))
    servable = set(expected) if single else None

    received: dict[int, MinuteInput] = {}
    slots: dict[int, int] = {}
    for row in minutes:
        at = _offset(slot(row.minute), start)
        if not 0 <= at < length or (servable is not None and at not in servable):
            continue
        received[_offset(row.minute, start)] = row
        slots[at] = slots.get(at, 0) + row.running_ms
    if not single:
        # Un minuto que llegó antes de su margen también cuenta: nunca hay más recibidos.
        expected = sorted({*expected, *slots})
        settled = max(settled, max(slots, default=-1) + 1)

    mine = [
        o
        for o in sorted(observations, key=lambda o: (o.started_at, str(o.finding_state_id)))
        if o.started_at < end + timedelta(minutes=width)
        and (o.ended_at > start or o.started_at >= start)
    ]
    listed = [index for index, o in enumerate(mine) if start <= slot(o.started_at) < end]
    position = {index: place for place, index in enumerate(listed)}

    total, hours = _Sums(), dict[int, _Sums]()
    points: dict[tuple[int, MinuteState, int | None], list[int]] = {}
    own: dict[int, int] = {}
    for real, row in sorted(received.items()):
        at = _offset(slot(row.minute), start)
        sums = (total, hours.setdefault(_hour(start, at, length, zone), _Sums()))
        for each in sums:
            each.add("minutes_received", 1)
            each.add("running_ms", row.running_ms)
            each.add("stopped_presence_ms", row.presence_ms - row.presence_running_ms)
        if row.presence_running_ms <= 0:
            continue
        found = owner(row.minute, mine)
        state = MinuteState.UNOBSERVED if found is None else mine[found].state
        for each in sums:
            each.add(_FIELD[state], row.presence_running_ms)
        if found is not None:
            own[found] = own.get(found, 0) + row.presence_running_ms
        link = None if single or found is None else position.get(found)
        point = points.setdefault((at if single else real, state, link), [0, 0])
        point[0] += row.presence_running_ms
        point[1] += row.entries
    for at in expected:
        for each in (total, hours.setdefault(_hour(start, at, length, zone), _Sums())):
            each.add("minutes_expected", width)

    presence = tuple(
        PresencePoint(at, values[0], values[1], state, link)
        for (at, state, link), values in sorted(points.items(), key=lambda item: item[0][0])
    )
    moments = _moments(presence, width)
    counted = [index for index, moment in enumerate(moments) if moment.state not in EXCLUDED]
    spans = () if single else band_spans(band_starts, day, zone)
    exposure = [(p.at, p.measured_ms) for p in presence if p.state not in EXCLUDED]
    step = max(SPEED_STEP_MINUTES, width)
    reports = tuple(
        ObservationReport(
            finding_state_id=mine[index].finding_state_id,
            started_at=slot(mine[index].started_at),
            ended_at=slot(mine[index].ended_at),
            at=_offset(slot(mine[index].started_at), start),
            condition_ms=mine[index].condition_ms,
            exposure_ms=None if single else own.get(index, 0),
            state=mine[index].state,
            lifecycle_state=mine[index].lifecycle_state,
            closed=_closed(mine[index]),
            standard_id=mine[index].standard_id,
            standard_version=mine[index].standard_version,
        )
        for index in listed
    )
    zone_day: InZoneDay | None = None
    if in_zone is not None:
        if single:
            zone_day = single_day_in_zone(
                in_zone,
                start=start,
                end=end,
                window_minutes=width,
                closed_before=closed_before if closed_before is not None else now,
                now=now,
            )
        else:
            zone_day = day_in_zone(
                in_zone, start=start, end=end, timezone=zone, band_spans=spans, now=now
            )
            # La cifra de cada observación: su tiempo en zona y lo que aporta (R-EXP-8).
            facts = [fact for index in listed if (fact := mine[index].facts()) is not None]
            figures = observation_figures(in_zone, facts)
            reports = tuple(
                replace(report, in_zone=figures.get(episode_id))
                if (episode_id := mine[index].episode_id) is not None
                else report
                for index, report in zip(listed, reports, strict=True)
            )
    tally: dict[str, int] = {}
    for report in reports:
        tally[report.state.value] = tally.get(report.state.value, 0) + 1
    return DayReport(
        day=day,
        start=start,
        minutes=length,
        elapsed_minutes=max(0, min(length, settled)),
        totals=total.totals(),
        counts=Counts(**tally),
        active=_clipped(active, start, end),
        hours=tuple(HourTotals(hour, hours[hour].totals()) for hour in sorted(hours)),
        bands=tuple(
            Band((low, high), sum(ms for at, ms in exposure if low <= at < high))
            for low, high in spans
        ),
        gaps=_runs((at for at in expected if at not in slots), width),
        running=_runs((at for at in sorted(slots) if slots[at] > 0), width),
        stops=() if single else _stops(received),
        presence=presence,
        moments=moments,
        exposure_moments=len(counted),
        longest_moment=max(
            counted, key=lambda index: (moments[index].measured_ms, -index), default=None
        ),
        speed=_speed(received, step, min(slots, default=0) % width if single else 0),
        signals=None if signals is None else () if single else tuple(signals),
        observations=reports,
        in_zone=zone_day,
    )


def _steps(first: datetime, end: datetime, width: int) -> Iterable[datetime]:
    moment = first
    while moment < end:
        yield moment
        moment += timedelta(minutes=width)


def _hour(start: datetime, at: int, length: int, zone: ZoneInfo) -> int:
    """La hora local de una casilla (en un día de 24 h, sin pasar por la zona horaria)."""
    if length == 24 * 60:
        return at // 60
    return (start + timedelta(minutes=at)).astimezone(zone).hour


# --- Varias zonas de un nodo ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NodeTotals:
    """La suma de las zonas de un nodo; el porcentaje se lee «hasta»."""

    totals: Totals
    """Las sumas; ``running_ms``, el **mayor** de las zonas, y los minutos esperados y recibidos,
    los de la zona con **menos** dato (nunca la suma: es la misma máquina y el mismo día) entre las
    que mandaron alguno: una zona muda no dice cuánto se sabe de las demás."""
    counts: Counts
    exposure_ratio: float | None
    top_zone: int | None
    """La posición de la zona con más exposición; ``None`` sin exposición."""
    top_share: float | None
    """Su parte de la exposición del nodo."""


def _received_share(totals: Totals) -> float:
    if totals.minutes_expected == 0:
        return 1.0
    return totals.minutes_received / totals.minutes_expected


def node_totals(zones: Sequence[tuple[Totals, Counts]], *, same_machine: bool = True) -> NodeTotals:
    """El total de las zonas de un nodo (ver el módulo). Las zonas **sin** nodo no miden la misma
    máquina (``same_machine`` falso): con más de una con datos, no hay porcentaje conjunto."""
    summed = sum((totals for totals, _ in zones), Totals())
    counts = sum((found for _, found in zones), Counts())
    if not zones:
        return NodeTotals(summed, counts, None, None, None)
    heard = [totals for totals, _ in zones if totals.minutes_received > 0]
    worst = min(heard or [totals for totals, _ in zones], key=_received_share)
    running = max(totals.running_ms for totals, _ in zones)
    values = {f.name: getattr(summed, f.name) for f in fields(Totals)}
    values.update(
        running_ms=running,
        minutes_expected=worst.minutes_expected,
        minutes_received=worst.minutes_received,
    )
    share = ratio(summed.exposure_ms, running) if same_machine or len(heard) < 2 else None
    top = max(range(len(zones)), key=lambda index: (zones[index][0].exposure_ms, -index))
    part = ratio(zones[top][0].exposure_ms, summed.exposure_ms)
    return NodeTotals(
        Totals(**values),
        counts,
        None if share is None else min(1.0, share),
        None if part is None else top,
        part,
    )
