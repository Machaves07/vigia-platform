"""Cálculo puro de la lectura del minuto y de los indicadores por turno, día y mes (TASK-630; V3.3,
V3.9 y V3.10 del plan de salida a productivo; BR-LAZ-06 y 122).

Módulo **puro**: sin FastAPI, sin SQLAlchemy, sin reloj y sin E/S. Las consultas
(``fleet.adapters.postgres.zone_minute_queries``) traen las filas ya acotadas al alcance de la
sesión y el servicio (``fleet.application.zone_indicators``) decide qué se lee; aquí solo se suma,
se agrupa y se divide.

**Filas de periodo** (``PeriodRow``): una por zona y periodo, con el área **guardada** en la fila
(V3.10: un informe histórico no cambia si la zona pasa a otra área):

- con turnos configurados, una por fila de ``fleet.zone_shift_summary`` (el turno; su
  ``shift_date`` es el día en que **empieza**, así que el turno de noche cuenta para ese día);
- sin turnos, una por zona y **día natural** (de 00:00 a 00:00 en la hora de la planta), sumada
  desde los minutos.

**Agregación** (``aggregate``): organización → planta → área → zona. El total de un nivel es la
suma de sus filas: el de un área, el de las filas con ese ``area_id``; el de una planta, sus áreas
más sus zonas sin área; el de la organización, sus plantas. ``day`` agrupa por ``shift_date`` (la
suma de los turnos de ese día), ``month`` por el mes de ``shift_date`` (la suma de sus días) y
``shift`` por ``shift_date`` y la **franja horaria** del turno («06:00-14:00»), nunca por un
nombre de turno, cuadrilla o grupo (BR-LAZ-122; Q3 del dueño, 02-12).

**Indicadores** de cada grupo (``Totals``):

- ``in_zone``: la **exposición** (A-154, E7; R-EXP-6): la serie única del tiempo en zona
  (``loop.domain.zone_exposure``), la misma que pliega el indicador mensual, cortada **por
  instante** en el rato de cada fila (``row_in_zone``) y sumada estado por estado: confirmado, por
  revisar y, aparte, riesgo controlado (D3). Sigue las reglas del mensual porque sale de sus mismos
  insumos (``SeriesMonth``, de ``MonthInputs``): lo no observable y la compuerta revocada fuera
  (R-EXP-5), la falsa alarma y el trabajo autorizado no se
  quedan ningún instante (R-EXP-4) y, en una zona unipersonal, solo ventanas enteras y cerradas
  de la cuadrícula única (R-EXP-9). Sin señal dura en algún mes que toca, «no calculable» y sin
  cifras, nunca 0 (D11). **El ensayo** (A-152), con **una sola regla**, la misma pida el rango que
  pida y haya llegado o no ``counts_from``: lo que pasa antes del instante desde el que cuenta la
  zona (la medianoche de ``counts_from`` en la hora de la planta), cortado por instante, no entra
  ni en lo que suma ni en lo observable del porcentaje; sale aparte, en ``trial_ms``. Ver
  ``InZone``;
- ``seen_running_ms``: Σ ``presence_running_ms``, lo **visto por la cámara con la máquina en
  marcha** (A-139; R-EXP-11): otra magnitud, con su nombre, que incluye las falsas alarmas y el
  trabajo autorizado. ``exposure_ms`` es la misma cifra con el nombre de antes: obsoleto, se
  retira cuando la consola deje de leerlo (E8);
- ``controlled_exposure_ms`` (obsoleto, como ``exposure_ms``): Σ ``true_ms`` de las condiciones
  cuyo estándar está en ``controlled_risk`` **durante todo** el periodo de la fila
  (``Treatments.controlled``). Es la duración de la condición, no el riesgo controlado de la serie
  (``in_zone.controlled_ms``);
- por señal (por su código, ``P1``, ``JUMBO``…), ``availability = Σ asserted_running_ms /
  Σ running_ms`` de las filas que traen la señal; con ``running_ms = 0``, ``None`` (nunca 0 ni
  100 %), y ``deasserts_while_running``;
- por condición (estándar), ``true_ms``, lo controlado y ``entries``;
- ``minutes_received`` frente a ``minutes_expected``.

**Serie por minuto** (``bucketed``): en una zona unipersonal (BR-LAZ-06) los minutos se suman en
ventanas del ancho de la zona (15 a 480 minutos), con la cuadrícula de
``loop.domain.time_aggregation`` (la de ``occurred_at_bucket``): ninguna marca más fina que la
ventana sale de la plataforma.
"""

from __future__ import annotations

import enum
import uuid
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.fleet.domain.enums import GroupBy, IndicatorLevel
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import MinuteSlice, StateTotals, to_ms
from vigia_platform.loop.domain.zone_exposure import totals as zone_totals

__all__ = [
    "MINUTE",
    "ConditionIndicator",
    "ConditionTotals",
    "GroupBy",
    "InZone",
    "InZoneStatus",
    "IndicatorGroup",
    "IndicatorLevel",
    "MinuteCondition",
    "MinutePoint",
    "MinuteSignal",
    "PartTotals",
    "PeriodRow",
    "SeriesMonth",
    "SignalIndicator",
    "SignalTotals",
    "Totals",
    "TreatmentChange",
    "Treatments",
    "aggregate",
    "aligned",
    "availability",
    "bucketed",
    "calendar_day_bounds",
    "closed_rows",
    "combine_in_zone",
    "expected_minutes",
    "row_in_zone",
    "select",
    "shift_label",
    "totals",
    "with_in_zone",
]

MINUTE: Final = timedelta(minutes=1)
_TICK: Final = timedelta(microseconds=1)
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


# --- La exposición desde la serie única (A-154, E7) -------------------------------------------


class InZoneStatus(enum.StrEnum):
    """El estado de la exposición de un periodo (R-EXP-7), el mismo de Métricas (E5)."""

    COMPUTED = "computed"
    PARTIAL = "partial"
    """Lo observable queda bajo el umbral de cobertura del periodo entero."""
    NOT_COMPUTABLE = "not_computable"
    """Sin señal dura en algún mes que toca (D11): ninguna cifra, nunca 0."""
    UNAVAILABLE = "unavailable"
    """No se pudo leer un insumo (cobertura o compuerta): ninguna cifra."""


_SEVERITY: Final = {
    InZoneStatus.COMPUTED: 0,
    InZoneStatus.PARTIAL: 1,
    InZoneStatus.NOT_COMPUTABLE: 2,
    InZoneStatus.UNAVAILABLE: 3,
}
_WITH_FIGURES: Final = frozenset({InZoneStatus.COMPUTED, InZoneStatus.PARTIAL})


def _worst(statuses: Iterable[InZoneStatus]) -> InZoneStatus:
    return max(statuses, key=_SEVERITY.__getitem__, default=InZoneStatus.UNAVAILABLE)


@dataclass(frozen=True, slots=True, kw_only=True)
class SeriesMonth:
    """Un mes de la zona tal como lo lee el indicador mensual (``ExposureService.month_inputs``):
    su serie, lo observable desde ``counts_from`` (D8) y su marca unipersonal."""

    start: datetime
    end: datetime
    status: InZoneStatus
    """``computed`` (con señal dura), ``not_computable`` o ``unavailable``."""
    series: tuple[MinuteSlice, ...] = ()
    observable: tuple[tuple[int, int], ...] = ()
    """Lo observable del mes desde ``counts_from``, en ms y normalizado."""
    threshold_percent: int = 0
    window_minutes: int | None = None
    """La ventana si el mes se agrega (zona unipersonal, R-EXP-9); ``None`` si no."""

    def touches(self, low: int, high: int) -> bool:
        return to_ms(self.start) < high and to_ms(self.end) > low


@dataclass(frozen=True, slots=True, kw_only=True)
class InZone:
    """La exposición de una fila o de un grupo de filas, en milisegundos enteros.

    Las cifras son ``None`` si ``status`` es ``not_computable`` o ``unavailable`` (nunca 0, D11).
    Lo que **suma** es ``counted_ms`` (confirmado más por revisar); ``controlled_ms`` va aparte y
    nunca suma (D3). ``observable_ms`` es lo observable desde ``counts_from`` (D8): en una sola
    zona, la suma de sus filas; entre varias, la de la zona que más tuvo («hasta», R-EXP-10)."""

    status: InZoneStatus
    in_progress: bool = False
    """El periodo aún no termina: «en curso, hasta ahora» (D9)."""
    confirmed_ms: int | None = None
    pending_ms: int | None = None
    controlled_ms: int | None = None
    observable_ms: int | None = None
    period_ms: int = 0
    """La duración de las filas (el denominador del umbral de cobertura)."""
    threshold_percent: int = 0
    zones: int = 1
    """De cuántas zonas es la cifra (R-EXP-10: más de una es «suma de las zonas»)."""
    single_occupancy: bool = False
    """Alguna zona sale por ventanas (R-EXP-9): sin porcentaje."""
    trial_ms: int | None = None
    """Lo que habría sumado (confirmado y por revisar) **antes** del instante desde el que cuenta
    la zona (A-152): del ensayo, no cuenta y sale aparte. 0 sin ensayo; ``None`` sin cifras."""

    @property
    def counted_ms(self) -> int | None:
        if self.confirmed_ms is None or self.pending_ms is None:
            return None
        return self.confirmed_ms + self.pending_ms

    @property
    def ratio(self) -> float | None:
        """``counted_ms / observable_ms`` (D8). Entre varias zonas (R-EXP-10, la misma regla de
        Métricas, A-154 E5) se lee «hasta»: sobre lo observable de la zona que más tuvo y nunca más
        de 1, porque con personas en dos zonas a la vez cuenta en cada una. ``None`` sin cifras, sin
        nada observable o con alguna zona unipersonal."""
        counted = self.counted_ms
        if counted is None or not self.observable_ms or self.single_occupancy:
            return None
        share = counted / self.observable_ms
        return share if self.zones == 1 else min(1.0, share)


UNREAD: Final = InZone(status=InZoneStatus.UNAVAILABLE)
"""La exposición de una fila que no se pudo leer (o que aún no se leyó)."""


def _clipped_ms(spans: Iterable[tuple[int, int]], low: int, high: int) -> int:
    return sum(max(0, min(high, end) - max(low, start)) for start, end in spans)


def row_in_zone(
    start: datetime,
    end: datetime,
    months: Sequence[SeriesMonth],
    *,
    now: datetime,
    closed_before: datetime,
    trial_before: datetime | None = None,
) -> InZone:
    """La exposición del rato ``[start, end)`` de una zona (una fila de periodo), cortada **por
    instante**: cada porción de la serie es del minuto UTC en que pasó y la fila se queda las de
    sus minutos (los bordes de los turnos y de los días caen en minuto entero). En una zona
    unipersonal (``SeriesMonth.window_minutes``), solo ventanas enteras de la cuadrícula única: la
    fila se queda las que **empiezan** en ella y ya cerraron antes de ``closed_before`` (la regla
    de Métricas, R-EXP-9); nunca un minuto suelto.

    ``trial_before``: el instante desde el que cuenta la zona (A-152). Lo anterior, por el minuto
    de cada porción (o por el inicio de su ventana), va a ``trial_ms`` y no suma; lo observable y el
    periodo del umbral empiezan en él."""
    low, high = to_ms(start), to_ms(end)
    cut = None if trial_before is None else to_ms(trial_before)
    since = low if cut is None else min(high, max(low, cut))
    windows = [month.window_minutes for month in months if month.window_minutes is not None]
    window = max(windows, default=None)
    reach = high if window is None else high + window * 60_000
    touched = [month for month in months if month.touches(low, reach)]
    status = _worst(month.status for month in touched)
    progress = end > now
    base = InZone(
        status=status,
        in_progress=progress,
        period_ms=high - since,
        single_occupancy=window is not None,
    )
    if status not in _WITH_FIGURES:
        return base
    figures = trial = StateTotals()
    for month in touched:
        for piece in month.series:
            if window is None:
                moment = to_ms(piece.minute_utc)
                keep = low <= moment < high
            else:
                opens = bucket_start(piece.minute_utc, window)
                moment = to_ms(opens)
                keep = low <= moment < high and opens + timedelta(minutes=window) <= closed_before
            if keep and cut is not None and moment < cut:
                trial += zone_totals((piece,))
            elif keep:
                figures += zone_totals((piece,))
    observable = sum(
        _clipped_ms(month.observable, since, high) for month in touched if month.touches(low, high)
    )
    threshold = max((month.threshold_percent for month in touched), default=0)
    return InZone(
        status=_partial(observable, high - since, threshold, in_progress=progress),
        in_progress=progress,
        confirmed_ms=figures.confirmed_ms,
        pending_ms=figures.pending_ms,
        controlled_ms=figures.controlled_ms,
        observable_ms=observable,
        period_ms=high - since,
        threshold_percent=threshold,
        single_occupancy=window is not None,
        trial_ms=trial.confirmed_ms + trial.pending_ms,
    )


def _partial(observable: int, period: int, threshold: int, *, in_progress: bool) -> InZoneStatus:
    """``partial`` si lo observable queda bajo el umbral del periodo entero (la regla del
    indicador mensual: ``observable·100 < umbral·periodo``). Un periodo **en curso** no es parcial:
    lo que aún no pasó no es observable y ya se dice «en curso, hasta ahora» (D9)."""
    if not in_progress and observable * 100 < threshold * period:
        return InZoneStatus.PARTIAL
    return InZoneStatus.COMPUTED


def _of_zone(rows: Sequence[PeriodRow]) -> InZone:
    """Las filas de **una** zona: la suma, con el estado del periodo entero."""
    status = _worst(row.in_zone.status for row in rows)
    single = any(row.in_zone.single_occupancy for row in rows)
    progress = any(row.in_zone.in_progress for row in rows)
    period = sum(row.in_zone.period_ms for row in rows)
    if status not in _WITH_FIGURES:
        return InZone(
            status=status, in_progress=progress, period_ms=period, single_occupancy=single
        )
    observable = sum(row.in_zone.observable_ms or 0 for row in rows)
    threshold = max(row.in_zone.threshold_percent for row in rows)
    return InZone(
        status=_partial(observable, period, threshold, in_progress=progress),
        in_progress=progress,
        confirmed_ms=sum(row.in_zone.confirmed_ms or 0 for row in rows),
        pending_ms=sum(row.in_zone.pending_ms or 0 for row in rows),
        controlled_ms=sum(row.in_zone.controlled_ms or 0 for row in rows),
        observable_ms=observable,
        period_ms=period,
        threshold_percent=threshold,
        single_occupancy=single,
        trial_ms=sum(row.in_zone.trial_ms or 0 for row in rows),
    )


def combine_in_zone(rows: Iterable[PeriodRow]) -> InZone:
    """La exposición de un grupo de filas: la **suma de sus zonas** (R-EXP-10, D12), cada zona
    con su estado; el del grupo, el peor. Sin filas, ``unavailable``."""
    by_zone: dict[uuid.UUID, list[PeriodRow]] = {}
    for row in rows:
        by_zone.setdefault(row.zone_id, []).append(row)
    if not by_zone:
        return UNREAD
    zones = [_of_zone(found) for _, found in sorted(by_zone.items(), key=lambda i: str(i[0]))]
    status = _worst(zone.status for zone in zones)
    progress = any(zone.in_progress for zone in zones)
    single = any(zone.single_occupancy for zone in zones)
    period = max(zone.period_ms for zone in zones)
    if status not in _WITH_FIGURES:
        return InZone(
            status=status,
            in_progress=progress,
            period_ms=period,
            zones=len(zones),
            single_occupancy=single,
        )
    return InZone(
        status=status,
        in_progress=progress,
        confirmed_ms=sum(zone.confirmed_ms or 0 for zone in zones),
        pending_ms=sum(zone.pending_ms or 0 for zone in zones),
        controlled_ms=sum(zone.controlled_ms or 0 for zone in zones),
        observable_ms=max(zone.observable_ms or 0 for zone in zones),
        period_ms=period,
        threshold_percent=max(zone.threshold_percent for zone in zones),
        zones=len(zones),
        single_occupancy=single,
        trial_ms=sum(zone.trial_ms or 0 for zone in zones),
    )


def with_in_zone(
    rows: Iterable[PeriodRow],
    months: Mapping[uuid.UUID, Sequence[SeriesMonth]],
    *,
    now: datetime,
    closed_before: datetime,
    trial_before: Mapping[uuid.UUID, datetime] | None = None,
) -> tuple[PeriodRow, ...]:
    """Las filas con su exposición (``row_in_zone``) desde los meses de su zona; una zona sin meses
    leídos queda ``unavailable``. ``trial_before``: el instante desde el que cuenta cada zona que
    tiene fecha (A-152), haya llegado o no."""
    cuts = trial_before or {}
    return tuple(
        replace(
            row,
            in_zone=(
                row_in_zone(
                    row.start,
                    row.end,
                    months[row.zone_id],
                    now=now,
                    closed_before=closed_before,
                    trial_before=cuts.get(row.zone_id),
                )
                if row.zone_id in months
                else UNREAD
            ),
        )
        for row in rows
    )


# --- Indicadores por periodo -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SignalTotals:
    """Los totales de una señal en una fila de periodo."""

    signal_code: str
    asserted_running_ms: int
    deasserts_while_running: int


@dataclass(frozen=True, slots=True)
class ConditionTotals:
    """Los totales de una condición (estándar) en una fila de periodo."""

    standard_id: uuid.UUID
    true_ms: int
    entries: int


@dataclass(frozen=True, slots=True)
class PeriodRow:
    """Una zona en un periodo: un turno del resumen o un día natural sumado desde los minutos."""

    plant_id: uuid.UUID
    area_id: uuid.UUID | None
    """El área **guardada** en la fila (la de la zona cuando se guardó, V3.10)."""
    zone_id: uuid.UUID
    shift_date: date
    """El día del periodo: el día en que empieza el turno, o el día natural sin turnos."""
    shift_label: str | None
    """La franja horaria del turno («06:00-14:00»); ``None`` en un día natural."""
    start: datetime
    end: datetime
    minutes_expected: int
    minutes_received: int
    running_ms: int
    presence_running_ms: int
    signals: tuple[SignalTotals, ...] = ()
    conditions: tuple[ConditionTotals, ...] = ()
    in_zone: InZone = UNREAD
    """La exposición de la fila desde la serie única (A-154, E7; ``with_in_zone``)."""


@dataclass(frozen=True, slots=True)
class TreatmentChange:
    """Una versión de ``loop.standard_treatment``: ¿``controlled_risk`` desde ``effective_from``?"""

    zone_id: uuid.UUID
    standard_id: uuid.UUID
    version: int
    effective_from: datetime
    controlled: bool


class Treatments:
    """El tratamiento de cada estándar de cada zona, por versiones (TASK-619)."""

    __slots__ = ("_by_standard",)

    def __init__(self, changes: Iterable[TreatmentChange] = ()) -> None:
        by_standard: dict[tuple[uuid.UUID, uuid.UUID], list[TreatmentChange]] = defaultdict(list)
        for change in changes:
            by_standard[(change.zone_id, change.standard_id)].append(change)
        self._by_standard = {
            key: tuple(sorted(found, key=lambda c: (c.effective_from, c.version)))
            for key, found in by_standard.items()
        }

    def controlled(
        self, zone_id: uuid.UUID, standard_id: uuid.UUID, start: datetime, end: datetime
    ) -> bool:
        """``True`` si el estándar está en ``controlled_risk`` durante **todo** ``[start, end)``.

        Sin ninguna versión, ``action_plan_required`` (lo de antes de TASK-619). La versión vigente
        al empezar tiene que ser ``controlled_risk`` y ninguna que entre antes de ``end`` puede
        dejar de serlo.
        """
        in_force = False
        for change in self._by_standard.get((zone_id, standard_id), ()):
            if change.effective_from <= start:
                in_force = change.controlled
            elif change.effective_from < end and not change.controlled:
                return False
        return in_force


@dataclass(frozen=True, slots=True)
class SignalIndicator:
    signal_code: str
    running_ms: int
    """Σ ``running_ms`` de las filas que traen la señal (el denominador)."""
    asserted_running_ms: int
    availability: float | None
    """``asserted_running_ms / running_ms``; ``None`` si ``running_ms = 0``."""
    deasserts_while_running: int


@dataclass(frozen=True, slots=True)
class ConditionIndicator:
    standard_id: uuid.UUID
    true_ms: int
    controlled_true_ms: int
    """La parte de ``true_ms`` con el estándar en ``controlled_risk`` todo el periodo."""
    entries: int


@dataclass(frozen=True, slots=True)
class Totals:
    minutes_expected: int
    minutes_received: int
    running_ms: int
    exposure_ms: int
    """Obsoleto (A-139): lo mismo que ``seen_running_ms``; la exposición es ``in_zone``."""
    controlled_exposure_ms: int
    """Obsoleto: la duración de las condiciones en riesgo controlado, no la de la serie."""
    signals: tuple[SignalIndicator, ...]
    conditions: tuple[ConditionIndicator, ...]
    seen_running_ms: int = 0
    """Σ ``presence_running_ms``: «visto por la cámara con la máquina en marcha» (R-EXP-11)."""
    in_zone: InZone = UNREAD
    """La exposición: la serie única del tiempo en zona (A-154, E7)."""


def availability(asserted_running_ms: int, running_ms: int) -> float | None:
    """La disponibilidad de una señal en marcha; ``None`` sin marcha (nunca 0 ni 100 %)."""
    if running_ms <= 0:
        return None
    return asserted_running_ms / running_ms


def totals(rows: Iterable[PeriodRow], treatments: Treatments) -> Totals:
    """Los indicadores de un conjunto de filas (sumas y cocientes)."""
    rows = tuple(rows)
    expected = received = running = exposure = controlled_exposure = 0
    signals: dict[str, list[int]] = {}
    conditions: dict[uuid.UUID, list[int]] = {}
    for row in rows:
        expected += row.minutes_expected
        received += row.minutes_received
        running += row.running_ms
        exposure += row.presence_running_ms
        for signal in row.signals:
            sums = signals.setdefault(signal.signal_code, [0, 0, 0])
            sums[0] += row.running_ms
            sums[1] += signal.asserted_running_ms
            sums[2] += signal.deasserts_while_running
        for condition in row.conditions:
            controlled = treatments.controlled(
                row.zone_id, condition.standard_id, row.start, row.end
            )
            share = condition.true_ms if controlled else 0
            controlled_exposure += share
            found = conditions.setdefault(condition.standard_id, [0, 0, 0])
            found[0] += condition.true_ms
            found[1] += share
            found[2] += condition.entries
    return Totals(
        minutes_expected=expected,
        minutes_received=received,
        running_ms=running,
        exposure_ms=exposure,
        seen_running_ms=exposure,
        in_zone=combine_in_zone(rows),
        controlled_exposure_ms=controlled_exposure,
        signals=tuple(
            SignalIndicator(
                signal_code=code,
                running_ms=sums[0],
                asserted_running_ms=sums[1],
                availability=availability(sums[1], sums[0]),
                deasserts_while_running=sums[2],
            )
            for code, sums in sorted(signals.items())
        ),
        conditions=tuple(
            ConditionIndicator(
                standard_id=standard_id,
                true_ms=sums[0],
                controlled_true_ms=sums[1],
                entries=sums[2],
            )
            for standard_id, sums in sorted(conditions.items(), key=lambda item: str(item[0]))
        ),
    )


def select(
    rows: Iterable[PeriodRow], level: IndicatorLevel, target_id: uuid.UUID
) -> tuple[PeriodRow, ...]:
    """Las filas de ``target_id`` en ``level``; el área es la **guardada** en cada fila."""
    return tuple(row for row in rows if _in_level(row, level, target_id))


def _in_level(row: PeriodRow, level: IndicatorLevel, target_id: uuid.UUID) -> bool:
    if level is IndicatorLevel.ORGANIZATION:
        return True
    if level is IndicatorLevel.PLANT:
        return row.plant_id == target_id
    if level is IndicatorLevel.AREA:
        return row.area_id == target_id
    return row.zone_id == target_id


@dataclass(frozen=True, slots=True)
class PartTotals:
    """Un componente del nivel pedido: plantas de la organización, áreas y zonas sin área de una
    planta, zonas de un área."""

    level: IndicatorLevel
    id: uuid.UUID
    totals: Totals


@dataclass(frozen=True, slots=True)
class IndicatorGroup:
    period: str
    """``YYYY-MM-DD`` (turno y día) o ``YYYY-MM`` (mes)."""
    shift_label: str | None
    """La franja del turno con ``group_by = shift``; ``None`` en día y mes."""
    totals: Totals
    parts: tuple[PartTotals, ...]


def _part(level: IndicatorLevel, row: PeriodRow) -> tuple[IndicatorLevel, uuid.UUID] | None:
    if level is IndicatorLevel.ORGANIZATION:
        return IndicatorLevel.PLANT, row.plant_id
    if level is IndicatorLevel.PLANT:
        if row.area_id is not None:
            return IndicatorLevel.AREA, row.area_id
        return IndicatorLevel.ZONE, row.zone_id
    if level is IndicatorLevel.AREA:
        return IndicatorLevel.ZONE, row.zone_id
    return None


def _group_key(row: PeriodRow, group_by: GroupBy) -> tuple[str, str | None]:
    if group_by is GroupBy.MONTH:
        return f"{row.shift_date:%Y-%m}", None
    if group_by is GroupBy.DAY:
        return row.shift_date.isoformat(), None
    return row.shift_date.isoformat(), row.shift_label


def _by[K: Hashable](
    rows: Iterable[PeriodRow], key: Callable[[PeriodRow], K]
) -> dict[K, list[PeriodRow]]:
    grouped: dict[K, list[PeriodRow]] = {}
    for row in rows:
        grouped.setdefault(key(row), []).append(row)
    return grouped


def aggregate(
    rows: Iterable[PeriodRow],
    *,
    level: IndicatorLevel,
    target_id: uuid.UUID,
    group_by: GroupBy,
    treatments: Treatments,
) -> tuple[IndicatorGroup, ...]:
    """Los grupos de ``target_id`` en ``level``, en orden de periodo (y de inicio del turno)."""
    selected = select(rows, level, target_id)
    groups = _by(selected, lambda row: _group_key(row, group_by))
    ordered = sorted(
        groups.items(), key=lambda item: (item[0][0], min(row.start for row in item[1]))
    )
    result = []
    for (period, label), members in ordered:
        parts: dict[tuple[IndicatorLevel, uuid.UUID], list[PeriodRow]] = {}
        for row in members:
            part = _part(level, row)
            if part is not None:
                parts.setdefault(part, []).append(row)
        result.append(
            IndicatorGroup(
                period=period,
                shift_label=label,
                totals=totals(members, treatments),
                parts=tuple(
                    PartTotals(part_level, part_id, totals(found, treatments))
                    for (part_level, part_id), found in sorted(
                        parts.items(), key=lambda item: (item[0][0].value, str(item[0][1]))
                    )
                ),
            )
        )
    return tuple(result)


def _period_end(
    rows: Sequence[PeriodRow], group_by: GroupBy, period: date, timezone: str
) -> datetime:
    """Cuándo termina **del todo** el periodo de ``rows`` (filas de una planta y un periodo).

    Nunca antes que el fin real: un turno termina en su ``end``; un día, como pronto 24 h después
    del inicio de su primera fila (el horario cubre 24 h desde su primer turno, y si falta la fila
    del primero la cuenta se alarga, nunca se acorta); un mes, al terminar su último día (con
    turnos, el último turno acaba el día siguiente: se toma el fin de ese día).
    """
    ends = max(row.end for row in rows)
    if group_by is GroupBy.SHIFT:
        return ends
    if group_by is GroupBy.DAY:
        return max(ends, min(row.start for row in rows) + timedelta(days=1))
    next_month = date(period.year + period.month // 12, period.month % 12 + 1, 1)
    with_shifts = any(row.shift_label is not None for row in rows)
    last = next_month if with_shifts else next_month - timedelta(days=1)
    return max(ends, calendar_day_bounds(last, timezone)[1])


def closed_rows(
    rows: Iterable[PeriodRow],
    group_by: GroupBy,
    timezones: Mapping[uuid.UUID, str],
    closed_before: datetime,
) -> tuple[PeriodRow, ...]:
    """Solo las filas de los periodos (por planta) que terminaron antes de ``closed_before``.

    En una zona unipersonal, un periodo en curso pedido una y otra vez daría por diferencia lo
    ocurrido minuto a minuto (BR-LAZ-06): ese periodo no se sirve hasta que termina, con margen.
    """
    by_period: dict[tuple[uuid.UUID, str, str | None], list[PeriodRow]] = {}
    for row in rows:
        by_period.setdefault((row.plant_id, *_group_key(row, group_by)), []).append(row)
    kept: list[PeriodRow] = []
    for (plant_id, _, _), members in by_period.items():
        period = members[0].shift_date
        if _period_end(members, group_by, period, timezones[plant_id]) <= closed_before:
            kept.extend(members)
    return tuple(kept)


def shift_label(start: datetime, end: datetime, timezone: str) -> str:
    """La franja horaria del turno en la hora de la planta: «22:00-06:00» (BR-LAZ-122)."""
    zone = ZoneInfo(timezone)
    return f"{start.astimezone(zone):%H:%M}-{end.astimezone(zone):%H:%M}"


def calendar_day_bounds(day: date, timezone: str) -> tuple[datetime, datetime]:
    """El día natural ``day`` en la hora de la planta: de 00:00 a 00:00 del día siguiente."""
    zone = ZoneInfo(timezone)
    start = datetime.combine(day, time(), tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=zone)
    return start, end


def expected_minutes(start: datetime, end: datetime, now: datetime) -> int:
    """Los minutos (alineados a 60 s) que empiezan en ``[start, min(end, now))``: lo que se
    espera recibir. Lo que aún no ha pasado no se espera."""
    until = min(end, now)
    first = start + (-(start - _EPOCH) % MINUTE)
    if first >= until:
        return 0
    return (until - first - _TICK) // MINUTE + 1


# --- Serie por minuto ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MinuteSignal:
    signal_code: str
    value_at_close: str | None
    """El valor al cerrar el minuto; ``None`` en una ventana agregada."""
    asserted_ms: int
    invalid_ms: int
    changes: int
    asserted_running_ms: int
    deasserts_while_running: int


@dataclass(frozen=True, slots=True)
class MinuteCondition:
    standard_id: uuid.UUID
    standard_version: int | None
    """La versión del estándar; ``None`` en una ventana agregada (suma de versiones)."""
    true_ms: int
    entries: int


@dataclass(frozen=True, slots=True)
class MinutePoint:
    """Un minuto recibido de la zona (o una ventana de minutos en una zona unipersonal)."""

    minute: datetime
    """El inicio del minuto o de la ventana."""
    width_minutes: int
    minutes_received: int
    node_id: uuid.UUID | None
    """El nodo que lo envió; ``None`` en una ventana agregada."""
    running_ms: int
    presence_ms: int
    presence_running_ms: int
    entries: int
    values: Mapping[str, float]
    """Los valores analógicos; en una ventana, la media de los minutos que traen cada código."""
    signals: tuple[MinuteSignal, ...]
    conditions: tuple[MinuteCondition, ...]


def _mean_values(points: Sequence[MinutePoint]) -> dict[str, float]:
    sums: dict[str, list[float]] = {}
    for point in points:
        for code, value in point.values.items():
            found = sums.setdefault(code, [0.0, 0.0])
            found[0] += value
            found[1] += 1
    return {code: total / count for code, (total, count) in sorted(sums.items())}


def _bucket(start: datetime, width: int, points: Sequence[MinutePoint]) -> MinutePoint:
    signals: dict[str, list[int]] = {}
    for point in points:
        for signal in point.signals:
            found = signals.setdefault(signal.signal_code, [0, 0, 0, 0, 0])
            found[0] += signal.asserted_ms
            found[1] += signal.invalid_ms
            found[2] += signal.changes
            found[3] += signal.asserted_running_ms
            found[4] += signal.deasserts_while_running
    conditions: dict[uuid.UUID, list[int]] = {}
    for point in points:
        for condition in point.conditions:
            found = conditions.setdefault(condition.standard_id, [0, 0])
            found[0] += condition.true_ms
            found[1] += condition.entries
    return MinutePoint(
        minute=start,
        width_minutes=width,
        minutes_received=len({point.minute for point in points}),
        node_id=None,
        running_ms=sum(point.running_ms for point in points),
        presence_ms=sum(point.presence_ms for point in points),
        presence_running_ms=sum(point.presence_running_ms for point in points),
        entries=sum(point.entries for point in points),
        values=_mean_values(points),
        signals=tuple(
            MinuteSignal(code, None, s[0], s[1], s[2], s[3], s[4])
            for code, s in sorted(signals.items())
        ),
        conditions=tuple(
            MinuteCondition(standard_id, None, c[0], c[1])
            for standard_id, c in sorted(conditions.items(), key=lambda item: str(item[0]))
        ),
    )


def aligned(moment: datetime, window_minutes: int) -> bool:
    """¿Es ``moment`` el inicio de una ventana de ``window_minutes`` de la cuadrícula?"""
    return bucket_start(moment, window_minutes) == moment


def bucketed(
    points: Iterable[MinutePoint], window_minutes: int, now: datetime
) -> tuple[MinutePoint, ...]:
    """Los minutos sumados en ventanas de ``window_minutes`` (zona unipersonal, BR-LAZ-06).

    La marca de cada ventana es su inicio en la cuadrícula de ``occurred_at_bucket``
    (``loop.domain.time_aggregation.bucket_start``); una ventana sin ningún minuto no aparece, y
    una que aún no ha terminado en ``now`` tampoco: pedirla dos veces mientras crece daría por
    diferencia los minutos sueltos.
    """
    width = timedelta(minutes=window_minutes)
    buckets: dict[datetime, list[MinutePoint]] = {}
    for point in points:
        buckets.setdefault(bucket_start(point.minute, window_minutes), []).append(point)
    return tuple(
        _bucket(start, window_minutes, found)
        for start, found in sorted(buckets.items())
        if start + width <= now
    )
