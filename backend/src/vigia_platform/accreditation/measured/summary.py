"""Resumen puro de Métricas: por día, por hora y por franja (A-139, entrega 3; A-154, E5).

Módulo **puro**, como ``compute``: sin E/S ni hora del sistema. Sirve la Semana y el Mes de
Métricas, que no necesitan los minutos ni las señales del día, solo sus sumas. Las definiciones
son las de ``compute`` y las cifras **coinciden** con ``day_report`` de los mismos minutos
(``p_resumen_igual_al_dia``):

- lo recibido llega ya sumado de la base, por día, hora local y franja (``SlotInput``); solo los
  minutos con presencia en marcha llegan uno a uno (``PresenceInput``), porque cada uno es de la
  observación que tiene encima (``owner``);
- **minutos esperados**: los terminados (con el margen ``RECEIVE_GRACE``) desde que existe la zona,
  más los recibidos fuera de ese tramo (``SlotInput.unexpected``): nunca hay más recibidos;
- **franjas**: las de la planta (los turnos, sin nombre, BR-LAZ-122), dadas como el minuto del día
  local en que empieza cada una (``band_cuts``). Una franja puede cruzar la medianoche
  («22:00 a 06:00»): sus horas de los dos lados del día van juntas. Cada observación cuenta en la
  franja de su inicio.

**La exposición** (A-154, E5) sale de la serie única (``measured.in_zone``), no de los minutos: cada
día lleva ``DaySummary.in_zone``, igual a ``DayReport.in_zone`` del mismo día
(``p_resumen_igual_al_dia``), y el periodo, sus horas de pared y sus franjas
(``PeriodSummary.in_zone_hours`` y ``BandSummary.in_zone``): suman el periodo estado por estado. Las
franjas del resumen van por el minuto de pared de la planta y las del día por instante; la única
diferencia, un corte de turno dentro de la hora repetida del atraso, está en ``measured.in_zone``.
Lo de arriba (``Totals``) es lo visto en marcha (A-139), otra magnitud.

Una zona **unipersonal** (BR-LAZ-06) no pasa por aquí: su día sale de ``day_report`` con su ventana
(``from_reports``) y no tiene ni horas ni franjas.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.measured.compute import (
    MINUTE,
    RECEIVE_GRACE,
    Counts,
    DayReport,
    MinuteState,
    ObservationInput,
    Totals,
    owner,
)
from vigia_platform.accreditation.measured.in_zone import (
    InZoneFigures,
    InZoneHour,
    ZoneInZone,
    band_index,
    combine,
    period_figures,
    summary_in_zone,
)
from vigia_platform.loop.domain.zone_exposure import StateTotals

__all__ = [
    "BandSummary",
    "DaySummary",
    "HourSummary",
    "PeriodSummary",
    "PresenceInput",
    "SlotInput",
    "band_cuts",
    "band_index",
    "from_reports",
    "period_summary",
]

_DAY_MINUTES: Final = 24 * 60
_FIELD: Final = {state: f"{state.value}_ms" for state in MinuteState}


@dataclass(frozen=True, slots=True, kw_only=True)
class SlotInput:
    """Lo recibido de una zona en una hora local de un día y una franja, sumado en la base. Puede
    haber varias filas con la misma clave (lecturas por tramos): se suman."""

    day: date
    hour: int
    band: int
    """La posición de la franja en ``band_cuts``."""
    received: int
    """Minutos distintos recibidos (dos nodos en el mismo minuto cuentan uno)."""
    running_ms: int
    stopped_presence_ms: int
    unexpected: int
    """Recibidos fuera de lo esperado: antes de existir la zona o aún de camino."""
    last: datetime
    """El inicio del último minuto recibido."""


@dataclass(frozen=True, slots=True)
class PresenceInput:
    """Un minuto con presencia en marcha (Σ ``presence_running_ms`` de sus nodos)."""

    minute: datetime
    measured_ms: int


@dataclass(frozen=True, slots=True, kw_only=True)
class DaySummary:
    day: date
    minutes: int
    elapsed_minutes: int
    totals: Totals
    counts: Counts
    in_zone: InZoneFigures | None = None
    """La exposición del día desde la serie única (A-154, E5); ``None`` sin los meses leídos."""


@dataclass(frozen=True, slots=True)
class HourSummary:
    """Una hora local del día, sumada en todos los días del periodo (sin minutos esperados)."""

    hour: int
    totals: Totals


@dataclass(frozen=True, slots=True)
class BandSummary:
    """Una franja del día, sumada en todos los días del periodo (sin minutos esperados)."""

    start: time
    end: time
    """La hora en que empieza la siguiente: si no es mayor que ``start``, cruza la medianoche."""
    totals: Totals
    counts: Counts
    """Las observaciones que empezaron en la franja."""
    in_zone: StateTotals | None = None
    """La exposición de la franja en todos los días del periodo, por instante (A-154, E5)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PeriodSummary:
    days: tuple[DaySummary, ...]
    hours: tuple[HourSummary, ...] | None
    bands: tuple[BandSummary, ...] | None
    """``None`` en una zona unipersonal."""
    in_zone_hours: tuple[InZoneHour, ...] | None = None
    """La exposición de cada hora de pared en todos los días (A-154, E5); ``None`` en una zona
    unipersonal o sin cifras."""

    @property
    def in_zone(self) -> InZoneFigures | None:
        """La exposición del periodo: sus días juntos (``in_zone.combine``); ``None`` si a algún día
        le faltan los meses leídos."""
        found = [day.in_zone for day in self.days]
        if not found or any(each is None for each in found):
            return None
        return combine([each for each in found if each is not None])

    @property
    def totals(self) -> Totals:
        return sum((day.totals for day in self.days), Totals())

    @property
    def counts(self) -> Counts:
        return sum((day.counts for day in self.days), Counts())

    @property
    def days_expected(self) -> int:
        """Los días en que se esperaba algún minuto."""
        return sum(day.totals.minutes_expected > 0 for day in self.days)

    @property
    def days_with_data(self) -> int:
        """Los días con algún minuto recibido."""
        return sum(day.totals.minutes_received > 0 for day in self.days)


def band_cuts(starts: Iterable[time]) -> tuple[int, ...]:
    """Los minutos del día en que empieza cada franja, en orden; sin ninguno, una sola franja."""
    cuts = tuple(sorted({value.hour * 60 + value.minute for value in starts}))
    return cuts or (0,)


def _clock(minutes: int) -> time:
    return time(minutes // 60, minutes % 60)


class _Sums:
    """Un acumulador de ``Totals``."""

    __slots__ = ("values",)

    def __init__(self) -> None:
        self.values: dict[str, int] = {}

    def add(self, name: str, value: int) -> None:
        self.values[name] = self.values.get(name, 0) + value

    def received(self, slot: SlotInput) -> None:
        self.add("minutes_received", slot.received)
        self.add("running_ms", slot.running_ms)
        self.add("stopped_presence_ms", slot.stopped_presence_ms)

    def totals(self) -> Totals:
        return Totals(**self.values)


def _tally(states: Iterable[MinuteState]) -> Counts:
    found: dict[str, int] = {}
    for state in states:
        found[state.value] = found.get(state.value, 0) + 1
    return Counts(**found)


def _local(moment: datetime, zone: ZoneInfo) -> tuple[int, int]:
    """La hora local de un instante y su minuto del día."""
    local = moment.astimezone(zone)
    return local.hour, local.hour * 60 + local.minute


def _day_start(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)


def period_summary(
    *,
    days: Sequence[date],
    zone: ZoneInfo,
    now: datetime,
    created_at: datetime,
    slots: Iterable[SlotInput],
    presence: Iterable[PresenceInput],
    observations: Sequence[ObservationInput],
    cuts: Sequence[int] = (0,),
    in_zone: ZoneInZone | None = None,
) -> PeriodSummary:
    """El resumen de una zona que no es unipersonal en ``days`` (días locales).

    ``slots`` y ``presence`` pueden traer de más (los bordes del periodo en UTC): solo cuenta lo
    de ``days``. ``observations``: las de la zona que tocan el periodo, en cualquier orden.
    ``in_zone``: los meses de la serie única (A-154, E5), de los que sale la exposición.
    """
    wanted = set(days)
    by_day: dict[date, list[SlotInput]] = {}
    for slot in slots:
        if slot.day in wanted:
            by_day.setdefault(slot.day, []).append(slot)
    present: dict[date, list[PresenceInput]] = {}
    for point in presence:
        local = point.minute.astimezone(zone).date()
        if local in wanted and point.measured_ms > 0:
            present.setdefault(local, []).append(point)
    ordered = sorted(observations, key=lambda o: (o.started_at, str(o.finding_state_id)))
    hours: dict[int, _Sums] = {}
    bands = [_Sums() for _ in cuts]
    band_states: list[list[MinuteState]] = [[] for _ in cuts]
    reports = []
    for day in days:
        start, end = _day_start(day, zone), _day_start(day + timedelta(days=1), zone)
        length = (end - start) // MINUTE
        settled = (now - RECEIVE_GRACE - start) // MINUTE
        low = -(-(max(start, created_at) - start) // MINUTE)
        expected = max(0, min(length, settled) - low)
        total = _Sums()
        last = -1
        for slot in by_day.get(day, ()):
            for each in (total, hours.setdefault(slot.hour, _Sums()), bands[slot.band]):
                each.received(slot)
            expected += slot.unexpected
            last = max(last, (slot.last - start) // MINUTE)
        total.add("minutes_expected", expected)
        mine = [
            o
            for o in ordered
            if o.started_at < end + MINUTE and (o.ended_at > start or o.started_at >= start)
        ]
        for point in present.get(day, ()):
            found = owner(point.minute, mine)
            state = MinuteState.UNOBSERVED if found is None else mine[found].state
            hour, minute_of_day = _local(point.minute, zone)
            band = bands[band_index(minute_of_day, cuts)]
            for each in (total, hours.setdefault(hour, _Sums()), band):
                each.add(_FIELD[state], point.measured_ms)
        listed = [o for o in mine if start <= o.started_at < end]
        for observation in listed:
            _, minute_of_day = _local(observation.started_at, zone)
            band_states[band_index(minute_of_day, cuts)].append(observation.state)
        reports.append(
            DaySummary(
                day=day,
                minutes=length,
                elapsed_minutes=max(0, min(length, max(settled, last + 1))),
                totals=total.totals(),
                counts=_tally(o.state for o in listed),
                in_zone=None if in_zone is None else period_figures(in_zone, start, end, now),
            )
        )
    edges = [*cuts, cuts[0] + _DAY_MINUTES]
    folded = (
        None
        if in_zone is None
        else summary_in_zone(
            in_zone,
            days=[
                (_day_start(day, zone), _day_start(day + timedelta(days=1), zone)) for day in days
            ],
            timezone=zone,
            cuts=cuts,
            now=now,
        )
    )
    return PeriodSummary(
        days=tuple(reports),
        hours=tuple(HourSummary(hour, hours[hour].totals()) for hour in sorted(hours)),
        bands=tuple(
            BandSummary(
                _clock(edges[index]),
                _clock(edges[index + 1] % _DAY_MINUTES),
                bands[index].totals(),
                _tally(band_states[index]),
                None if folded is None else folded[1][index],
            )
            for index in range(len(cuts))
        ),
        in_zone_hours=None if folded is None else folded[0],
    )


def from_reports(reports: Iterable[DayReport]) -> PeriodSummary:
    """El resumen de una zona unipersonal: sus días de ``day_report``, sin horas ni franjas."""
    return PeriodSummary(
        days=tuple(
            DaySummary(
                day=report.day,
                minutes=report.minutes,
                elapsed_minutes=report.elapsed_minutes,
                totals=report.totals,
                counts=report.counts,
                in_zone=None if report.in_zone is None else report.in_zone.figures,
            )
            for report in reports
        ),
        hours=None,
        bands=None,
    )
