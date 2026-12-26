"""La exposición de Métricas desde la serie única del tiempo en zona (A-154, E5; R-EXP-4 a 10;
D3, D4, D8, D9, D11 y D12).

Módulo **puro**: sin base, sin reloj y sin E/S. ``service`` lee, para cada zona, los insumos de los
meses que tocan los días pedidos con **el mismo cálculo que el indicador mensual**
(``ExposureService.month_inputs``) y aquí se **pliega** su serie (``loop.domain.zone_exposure``).
Nadie suma por su cuenta: el día, sus horas, sus franjas, el resumen de la Semana y el Mes, el
total de un nodo, los días con riesgo controlado del historial y la cifra de cada observación salen
de esa serie.

**Las cifras de un periodo** (``period_figures``), en milisegundos enteros, estado por estado:

- ``confirmed_ms``, ``pending_ms`` («por revisar») y, aparte, ``controlled_ms`` (riesgo
  controlado, D3: nunca suma a los otros dos). Lo que **suma** en la exposición es
  ``counted_ms = confirmed_ms + pending_ms``;
- la falsa alarma y el trabajo autorizado no se quedan ningún instante (R-EXP-4): no suman ni
  restan; lo que no es observable, lo que tiene la compuerta de uso revocada y lo del ensayo
  (A-152) no son instantes contados (R-EXP-5);
- ``observable_ms``: lo observable del periodo desde ``counts_from`` (D8). El porcentaje es
  ``counted_ms / observable_ms``, como el del indicador mensual, nunca sobre el tiempo en marcha;
- el **estado**, con la regla del indicador mensual (R-EXP-7): ``not_computable`` si algún mes que
  toca no tiene señal dura (D11: ninguna cifra, nunca 0); ``partial`` si lo observable queda bajo el
  umbral de cobertura del periodo **entero** (``observable·100 < umbral·periodo``); si no,
  ``computed``. ``in_progress`` dice que el periodo aún no termina («en curso, hasta ahora», D9).
  ``unavailable`` si no se pudo leer un insumo (cobertura o compuerta): ninguna cifra.

**Bordes por instante** (R-EXP-6): cada porción de la serie es de un minuto UTC y toda zona horaria
desplaza la hora en minutos enteros, así que un día, una hora, una franja o una ventana cortan
exactamente: las horas y las franjas suman su día y los días suman el periodo, estado por estado.

**La hora repetida del atraso de hora** (R-EXP-9, decisión de E5): todas las vistas pliegan las
horas por la **hora de pared** de la planta (``zone_exposure.by_local_slot`` con 60 minutos): el
día del atraso, la hora que se repite sale **una vez**, con lo de sus dos pasadas, y la que se salta
el día del adelanto no sale. Es la regla de los cubos del indicador mensual (``hour_of_day``) y de
las franjas, que también van por el reloj de pared; ``by_local_hour``, que las separa por desfase,
no la usa ninguna vista.

**Franjas del día y franjas del resumen** (decisión de E5): las del **día** (``day_in_zone``) son
tramos de instantes, ``compute.band_spans``: cada corte local se pasa a su instante y la porción va
a la franja del instante en que pasó. Las del **resumen** (``summary_in_zone``) van por el minuto de
pared de la planta (``band_index``), porque juntan muchos días. Las dos suman lo mismo en el día y
en el periodo, y solo reparten distinto un caso raro: el día del atraso de hora, si un corte de
turno cae **dentro** de la hora repetida (por ejemplo, 02:30 en Madrid el día que las 03:00 vuelven
a ser las 02:00). Entonces el día manda lo de la segunda pasada anterior al corte a la franja de
después (ya pasó el instante del corte, el de la primera pasada) y el resumen lo manda a la de antes
(por su hora de pared). Con cortes en hora en punto fuera de la hora repetida, coinciden.

**Zona unipersonal** (BR-LAZ-06, R-EXP-9, D4): la serie es exacta por dentro, pero solo sale
**sumada por ventana** de la cuadrícula única (``GRID_ORIGIN``, la de ``occurred_at_bucket`` y del
indicador mensual): una ventana es del día en que empieza y solo cuenta cuando ya cerró. Ni horas,
ni franjas, ni porcentaje (la ventana cruza el día), ni cifra por observación.

**Varias zonas** (R-EXP-10, D12): el total de un nodo es la **suma de sus zonas**; el porcentaje
entre zonas solo se da como «hasta» (sobre lo observable de la zona que más tuvo, nunca más de 1).
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Final

from vigia_platform.fleet.application.indicators import InZoneStatus
from vigia_platform.loop.domain.enums import CountedStatus
from vigia_platform.loop.domain.episode_time_in_zone import (
    EpisodeFacts,
    EpisodeFigures,
    ListedTimeInZone,
    MonthPart,
    episode_figures,
)
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import (
    MINUTE_MS,
    EpisodeState,
    MinuteSlice,
    StateTotals,
    by_local_slot,
    measure_ms,
    to_ms,
    totals,
)

__all__ = [
    "HOUR_MINUTES",
    "InZoneBand",
    "InZoneDay",
    "InZoneFigures",
    "InZoneHour",
    "InZoneMonth",
    "InZoneStatus",
    "InZoneWindow",
    "NodeInZone",
    "ZoneInZone",
    "band_index",
    "combine",
    "controlled_by_day",
    "day_in_zone",
    "hours_of",
    "listed_of",
    "node_in_zone",
    "observation_figures",
    "period_figures",
    "single_day_in_zone",
    "summary_in_zone",
]

HOUR_MINUTES: Final = 60
_MINUTE: Final = timedelta(minutes=1)


_SEVERITY: Final = {
    InZoneStatus.COMPUTED: 0,
    InZoneStatus.PARTIAL: 1,
    InZoneStatus.NOT_COMPUTABLE: 2,
    InZoneStatus.UNAVAILABLE: 3,
}
_WITH_FIGURES: Final = frozenset({InZoneStatus.COMPUTED, InZoneStatus.PARTIAL})


def _worst(statuses: Iterable[InZoneStatus]) -> InZoneStatus:
    return max(statuses, key=_SEVERITY.__getitem__)


# --- entradas --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class InZoneMonth:
    """Un mes de la zona tal como lo lee el indicador mensual (``MonthInputs``)."""

    part: MonthPart
    """Su serie, sus instantes contados y sus pérdidas de cobertura."""
    observable: tuple[tuple[int, int], ...]
    """Lo observable del mes desde ``counts_from`` (D8), en ms, normalizado."""
    threshold_percent: int
    """El umbral de cobertura de la planta (``exposure_coverage_threshold_percent``)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneInZone:
    """Los meses leídos de una zona. ``missing``: el código del insumo que faltó; con él, ninguna
    cifra de la zona (``unavailable``)."""

    months: tuple[InZoneMonth, ...]
    missing: str | None = None
    trial_before: datetime | None = None
    """El instante desde el que cuenta la zona (A-152), **haya llegado o no**: la medianoche de su
    ``counts_from`` en la hora de la planta (``fleet.application.zone_indicators.trial_cuts``, la
    misma regla de Proceso, A-154 E7). Lo anterior, por el minuto de cada porción (o el inicio de
    su ventana), es del ensayo: no suma, no entra en lo observable ni en el porcentaje y sale
    aparte en ``trial_ms``, pidas el rango que pidas."""


# --- cifras de un periodo --------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class InZoneFigures:
    """Las cifras de un periodo (ver el módulo)."""

    status: InZoneStatus
    in_progress: bool
    period_ms: int
    threshold_percent: int
    confirmed_ms: int | None
    pending_ms: int | None
    controlled_ms: int | None
    observable_ms: int | None
    single_occupancy: bool = False
    """De una zona unipersonal: sin porcentaje (la ventana cruza el día)."""
    trial_ms: int | None = None
    """Lo que habría sumado (confirmado y por revisar) **antes** del instante desde el que cuenta
    la zona (A-152): del ensayo, no suma y sale aparte, como en Proceso. 0 sin ensayo; ``None`` sin
    cifras."""

    @property
    def has_figures(self) -> bool:
        return self.status in _WITH_FIGURES

    @property
    def counted_ms(self) -> int | None:
        """Lo que suma en la exposición: confirmado más por revisar (el riesgo controlado,
        aparte)."""
        if self.confirmed_ms is None or self.pending_ms is None:
            return None
        return self.confirmed_ms + self.pending_ms

    @property
    def ratio(self) -> float | None:
        """``counted_ms / observable_ms`` (D8); ``None`` sin cifras, sin nada observable o en una
        zona unipersonal."""
        counted = self.counted_ms
        if self.single_occupancy or counted is None or not self.observable_ms:
            return None
        return counted / self.observable_ms

    def of(self, state: EpisodeState) -> int | None:
        """Los milisegundos de ``state``; ``None`` sin cifras."""
        if not self.has_figures:
            return None
        if state is EpisodeState.CONFIRMED:
            return self.confirmed_ms
        if state is EpisodeState.PENDING:
            return self.pending_ms
        if state is EpisodeState.CONTROLLED:
            return self.controlled_ms
        return 0

    def states(self) -> StateTotals | None:
        """Las cifras como ``StateTotals``; ``None`` sin cifras."""
        if not self.has_figures:
            return None
        return StateTotals(
            confirmed_ms=self.confirmed_ms or 0,
            pending_ms=self.pending_ms or 0,
            controlled_ms=self.controlled_ms or 0,
        )


def _status(observable_ms: int, threshold_percent: int, period_ms: int) -> InZoneStatus:
    """La regla del indicador mensual (``compute_exposure``), con la comparación entera."""
    if observable_ms * 100 < threshold_percent * period_ms:
        return InZoneStatus.PARTIAL
    return InZoneStatus.COMPUTED


def _without_figures(
    status: InZoneStatus,
    *,
    period_ms: int,
    threshold_percent: int,
    in_progress: bool,
    single_occupancy: bool = False,
) -> InZoneFigures:
    return InZoneFigures(
        status=status,
        in_progress=in_progress,
        period_ms=period_ms,
        threshold_percent=threshold_percent,
        confirmed_ms=None,
        pending_ms=None,
        controlled_ms=None,
        observable_ms=None,
        single_occupancy=single_occupancy,
    )


def _clip(spans: Iterable[tuple[int, int]], low: int, high: int) -> list[tuple[int, int]]:
    return [(max(low, start), min(high, end)) for start, end in spans if end > low and start < high]


def _covering(zone: ZoneInZone, low: int, high: int) -> list[InZoneMonth] | None:
    """Los meses leídos que tocan ``[low, high)``, en orden, si lo cubren **entero**; si falta
    alguno, ``None`` (nunca se suma una parte como si fuera el todo)."""
    touched = sorted(
        (month for month in zone.months if month.part.touches(low, high)),
        key=lambda month: to_ms(month.part.span.start),
    )
    if not touched:
        return None
    cursor = low
    for month in touched:
        start, end = to_ms(month.part.span.start), to_ms(month.part.span.end)
        if start > cursor:
            return None
        cursor = max(cursor, end)
    return touched if cursor >= high else None


def _pieces(
    months: Sequence[InZoneMonth],
    start: datetime,
    end: datetime,
    cut: datetime | None = None,
    *,
    trial: bool = False,
) -> list[MinuteSlice]:
    """Las porciones de ``[start, end)``: las que cuentan (desde ``cut``) o, con ``trial``, las del
    ensayo (antes de ``cut``)."""
    low, high = to_ms(start), to_ms(end)
    edge = low if cut is None else to_ms(cut)
    return [
        piece
        for month in months
        for piece in month.part.series
        if low <= to_ms(piece.minute_utc) < high
        and (to_ms(piece.minute_utc) < edge if trial else to_ms(piece.minute_utc) >= edge)
    ]


def _since(zone: ZoneInZone, low: int, high: int) -> int:
    """Desde dónde cuenta ``[low, high)``: su inicio o el corte del ensayo si cae dentro."""
    if zone.trial_before is None:
        return low
    return min(high, max(low, to_ms(zone.trial_before)))


def period_figures(
    zone: ZoneInZone, start: datetime, end: datetime, now: datetime
) -> InZoneFigures:
    """Las cifras de ``[start, end)`` (bordes en minuto: medianoche local o ventana de la
    cuadrícula), plegando la serie de los meses que lo cubren."""
    low, high = to_ms(start), to_ms(end)
    if high <= low:
        raise ValueError("el periodo no puede estar vacío")
    period_ms = high - low
    in_progress = end > now
    months = None if zone.missing is not None else _covering(zone, low, high)
    if months is None:
        return _without_figures(
            InZoneStatus.UNAVAILABLE,
            period_ms=period_ms,
            threshold_percent=0,
            in_progress=in_progress,
        )
    threshold = months[0].threshold_percent
    if not all(month.part.computable for month in months):
        return _without_figures(
            InZoneStatus.NOT_COMPUTABLE,
            period_ms=period_ms,
            threshold_percent=threshold,
            in_progress=in_progress,
        )
    cut = zone.trial_before
    found = totals(_pieces(months, start, end, cut), start=start, end=end)
    trial = totals(_pieces(months, start, end, cut, trial=True), start=start, end=end)
    # Lo observable y el periodo del umbral empiezan en el corte del ensayo (D8; como Proceso).
    since = _since(zone, low, high)
    observable = sum(measure_ms(_clip(month.observable, since, high)) for month in months)
    return InZoneFigures(
        status=_status(observable, threshold, high - since),
        in_progress=in_progress,
        period_ms=high - since,
        threshold_percent=threshold,
        confirmed_ms=found.confirmed_ms,
        pending_ms=found.pending_ms,
        controlled_ms=found.controlled_ms,
        observable_ms=observable,
        trial_ms=trial.confirmed_ms + trial.pending_ms,
    )


def combine(parts: Sequence[InZoneFigures]) -> InZoneFigures:
    """Las cifras de periodos **disjuntos** juntos (los días de una semana): las sumas, el estado
    más grave y, con cifras, el estado recalculado sobre la suma (``p_particion_aditiva``)."""
    if not parts:
        raise ValueError("no hay periodos que juntar")
    worst = _worst(part.status for part in parts)
    period_ms = sum(part.period_ms for part in parts)
    threshold = parts[0].threshold_percent
    in_progress = any(part.in_progress for part in parts)
    single = any(part.single_occupancy for part in parts)
    if worst not in _WITH_FIGURES:
        return _without_figures(
            worst,
            period_ms=period_ms,
            threshold_percent=threshold,
            in_progress=in_progress,
            single_occupancy=single,
        )
    observable = sum(part.observable_ms or 0 for part in parts)
    return InZoneFigures(
        status=_status(observable, threshold, period_ms),
        in_progress=in_progress,
        period_ms=period_ms,
        threshold_percent=threshold,
        confirmed_ms=sum(part.confirmed_ms or 0 for part in parts),
        pending_ms=sum(part.pending_ms or 0 for part in parts),
        controlled_ms=sum(part.controlled_ms or 0 for part in parts),
        observable_ms=observable,
        single_occupancy=single,
        trial_ms=sum(part.trial_ms or 0 for part in parts),
    )


# --- el día ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InZoneHour:
    """Una hora de pared de la planta (0 a 23): el día del atraso, la repetida va junta."""

    hour: int
    totals: StateTotals


@dataclass(frozen=True, slots=True)
class InZoneBand:
    """Una franja del día: ``[desde, hasta)`` en minutos desde el inicio del día local."""

    span: tuple[int, int]
    totals: StateTotals


@dataclass(frozen=True, slots=True)
class InZoneWindow:
    """Una ventana cerrada de una zona unipersonal, en minutos desde el inicio del día en que
    empieza (``hasta`` puede pasar del fin del día)."""

    span: tuple[int, int]
    totals: StateTotals


@dataclass(frozen=True, slots=True, kw_only=True)
class InZoneDay:
    figures: InZoneFigures
    hours: tuple[InZoneHour, ...] = ()
    """Solo las horas con algo; vacía en una zona unipersonal o sin cifras."""
    bands: tuple[InZoneBand, ...] = ()
    """Todas las franjas del día; vacía en una zona unipersonal o sin cifras."""
    windows: tuple[InZoneWindow, ...] = ()
    """Solo en una zona unipersonal: sus ventanas cerradas que empiezan ese día."""


def hours_of(pieces: Iterable[MinuteSlice], timezone: tzinfo) -> tuple[InZoneHour, ...]:
    """Lo de cada hora de pared de la planta, sumando todos los días de ``pieces`` (la regla de
    la hora repetida está en el módulo)."""
    found: dict[int, StateTotals] = {}
    for (_, minute_of_day), amount in by_local_slot(pieces, timezone, HOUR_MINUTES).items():
        hour = minute_of_day // HOUR_MINUTES
        found[hour] = found.get(hour, StateTotals()) + amount
    return tuple(InZoneHour(hour, found[hour]) for hour in sorted(found))


def day_in_zone(
    zone: ZoneInZone,
    *,
    start: datetime,
    end: datetime,
    timezone: tzinfo,
    band_spans: Sequence[tuple[int, int]],
    now: datetime,
) -> InZoneDay:
    """El día ``[start, end)`` de una zona que no es unipersonal, con sus horas y sus franjas
    (``band_spans``: ``compute.band_spans``, seguidas desde 0)."""
    figures = period_figures(zone, start, end, now)
    if not figures.has_figures:
        return InZoneDay(figures=figures)
    months = _covering(zone, to_ms(start), to_ms(end)) or []
    pieces = _pieces(months, start, end, zone.trial_before)
    lows = [low for low, _ in band_spans]
    banded = [StateTotals() for _ in band_spans]
    low = to_ms(start)
    for piece in pieces:
        at = (to_ms(piece.minute_utc) - low) // MINUTE_MS
        index = bisect_right(lows, at) - 1
        if index >= 0 and at < band_spans[index][1]:
            banded[index] += totals((piece,))
    return InZoneDay(
        figures=figures,
        hours=hours_of(pieces, timezone),
        bands=tuple(
            InZoneBand(span, amount) for span, amount in zip(band_spans, banded, strict=True)
        ),
    )


def single_day_in_zone(
    zone: ZoneInZone,
    *,
    start: datetime,
    end: datetime,
    window_minutes: int,
    closed_before: datetime,
    now: datetime,
) -> InZoneDay:
    """El día ``[start, end)`` de una zona unipersonal: la suma de sus ventanas de la cuadrícula
    única que empiezan ese día y ya cerraron (antes de ``closed_before``). El estado y lo
    observable son los del día; sin porcentaje."""
    day = period_figures(zone, start, end, now)
    step = timedelta(minutes=window_minutes)
    first = bucket_start(start, window_minutes)
    if first < start:
        first += step
    windows: list[InZoneWindow] = []
    trial = 0
    worst = day.status
    open_window = False
    moment = first
    # Cada ventana es del ensayo o no por su inicio (A-152, como Proceso): sin corte dentro.
    whole = replace(zone, trial_before=None)
    cut = zone.trial_before
    while moment < end:
        if moment + step <= closed_before:
            found = period_figures(whole, moment, moment + step, now)
            states = found.states()
            if states is not None and cut is not None and moment < cut:
                trial += states.confirmed_ms + states.pending_ms
            elif states is not None:
                windows.append(
                    InZoneWindow(
                        ((moment - start) // _MINUTE, (moment + step - start) // _MINUTE), states
                    )
                )
            worst = _worst((worst, found.status))
        else:
            open_window = True
        moment += step
    in_progress = day.in_progress or open_window
    if worst not in _WITH_FIGURES:
        return InZoneDay(
            figures=_without_figures(
                worst,
                period_ms=day.period_ms,
                threshold_percent=day.threshold_percent,
                in_progress=in_progress,
                single_occupancy=True,
            )
        )
    summed = sum((window.totals for window in windows), StateTotals())
    return InZoneDay(
        figures=InZoneFigures(
            status=day.status,
            in_progress=in_progress,
            period_ms=day.period_ms,
            threshold_percent=day.threshold_percent,
            confirmed_ms=summed.confirmed_ms,
            pending_ms=summed.pending_ms,
            controlled_ms=summed.controlled_ms,
            observable_ms=day.observable_ms,
            single_occupancy=True,
            trial_ms=trial,
        ),
        windows=tuple(windows),
    )


# --- el resumen de la Semana y el Mes --------------------------------------------------------


def band_index(minute_of_day: int, cuts: Sequence[int]) -> int:
    """La franja de un minuto del día; antes del primer corte, la última (cruza la medianoche).
    Es ``width_bucket(minuto, cuts) - 1`` de PostgreSQL, con el 0 llevado a la última."""
    return (bisect_right(cuts, minute_of_day) - 1) % len(cuts)


def summary_in_zone(
    zone: ZoneInZone,
    *,
    days: Sequence[tuple[datetime, datetime]],
    timezone: tzinfo,
    cuts: Sequence[int],
    now: datetime,
) -> tuple[tuple[InZoneHour, ...], tuple[StateTotals, ...]] | None:
    """Las horas de pared y las franjas (``cuts``, el minuto del día local en que empieza cada una)
    sumadas en todos los ``days`` (``[inicio, fin)`` de cada día local). ``None`` si algún día no
    tiene cifras: el periodo entero tampoco las tiene (D11)."""
    pieces: list[MinuteSlice] = []
    for start, end in days:
        if not period_figures(zone, start, end, now).has_figures:
            return None
        pieces.extend(
            _pieces(_covering(zone, to_ms(start), to_ms(end)) or [], start, end, zone.trial_before)
        )
    banded = [StateTotals() for _ in cuts]
    for piece in pieces:
        local = piece.minute_utc.astimezone(timezone)
        banded[band_index(local.hour * 60 + local.minute, cuts)] += totals((piece,))
    return hours_of(pieces, timezone), tuple(banded)


# --- varias zonas ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeInZone:
    """Las zonas de un nodo, sumadas (R-EXP-10): ``figures.observable_ms`` es el de la zona que
    más tuvo (nunca la suma) y el porcentaje se lee «hasta»."""

    figures: InZoneFigures
    ratio: float | None


def node_in_zone(zones: Sequence[InZoneFigures], *, same_machine: bool = True) -> NodeInZone:
    """El total de las zonas de un nodo. Las zonas **sin** nodo no son la misma máquina: con más
    de una, no hay porcentaje conjunto; con una unipersonal, tampoco."""
    if not zones:
        raise ValueError("un nodo sin zonas")
    worst = _worst(zone.status for zone in zones)
    in_progress = any(zone.in_progress for zone in zones)
    single = any(zone.single_occupancy for zone in zones)
    period_ms = max(zone.period_ms for zone in zones)
    threshold = zones[0].threshold_percent
    if worst not in _WITH_FIGURES:
        return NodeInZone(
            figures=_without_figures(
                worst,
                period_ms=period_ms,
                threshold_percent=threshold,
                in_progress=in_progress,
                single_occupancy=single,
            ),
            ratio=None,
        )
    observable = max(zone.observable_ms or 0 for zone in zones)
    figures = InZoneFigures(
        status=worst,
        in_progress=in_progress,
        period_ms=period_ms,
        threshold_percent=threshold,
        confirmed_ms=sum(zone.confirmed_ms or 0 for zone in zones),
        pending_ms=sum(zone.pending_ms or 0 for zone in zones),
        controlled_ms=sum(zone.controlled_ms or 0 for zone in zones),
        observable_ms=observable,
        single_occupancy=single,
        trial_ms=sum(zone.trial_ms or 0 for zone in zones),
    )
    counted = figures.counted_ms or 0
    joint = same_machine or len(zones) < 2
    ratio = None if single or not joint or observable <= 0 else min(1.0, counted / observable)
    return NodeInZone(figures=figures, ratio=ratio)


# --- cada observación ------------------------------------------------------------------------


def listed_of(figure: EpisodeFigures) -> ListedTimeInZone:
    """La cifra de una observación (R-EXP-8) con los mismos campos que las listas del lazo."""
    tiz = figure.time_in_zone_ms
    own, counted, controlled = figure.own_counted_ms, figure.counted_ms, figure.controlled_ms
    return ListedTimeInZone(
        time_in_zone_ms=tiz,
        approximate=figure.approximate,
        counted_ms=counted,
        controlled_ms=controlled,
        status=figure.status,
        uncovered_ms=None if own is None else tiz - own,
        shared_ms=(
            own - counted - controlled
            if own is not None
            and counted is not None
            and controlled is not None
            and figure.status in (CountedStatus.COUNTS, CountedStatus.CONTROLLED)
            else None
        ),
    )


def observation_figures(
    zone: ZoneInZone, facts: Sequence[EpisodeFacts]
) -> Mapping[uuid.UUID, ListedTimeInZone]:
    """La cifra de cada episodio de ``facts`` cuyos meses están **todos** leídos, con la misma
    función que la fila de ``loop.episode_time_in_zone`` (``episode_figures``): lo que aporta un
    episodio a caballo de dos meses es la suma de los dos. Los demás no salen (por calcular)."""
    if zone.missing is not None:
        return {}
    complete = [
        each
        for each in facts
        if _covering(zone, to_ms(each.started_at), to_ms(each.ended_at)) is not None
    ]
    if not complete:
        return {}
    figures = episode_figures(complete, tuple(month.part for month in zone.months))
    return {figure.episode_id: listed_of(figure) for figure in figures}


# --- el historial ----------------------------------------------------------------------------


def controlled_by_day(
    zone: ZoneInZone, days: Sequence[tuple[date, datetime, datetime]], now: datetime
) -> Mapping[date, int | None]:
    """El riesgo controlado de cada día local ``(día, inicio, fin)`` (D3): lo que la serie da en
    ese estado, cortado por instante; ``None`` si el día no tiene cifras."""
    return {day: period_figures(zone, start, end, now).controlled_ms for day, start, end in days}
