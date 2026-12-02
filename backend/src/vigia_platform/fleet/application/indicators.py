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

- ``exposure_ms``: Σ ``presence_running_ms`` (exposición medida);
- ``controlled_exposure_ms``: Σ ``true_ms`` de las condiciones cuyo estándar está en
  ``controlled_risk`` **durante todo** el periodo de la fila (``Treatments.controlled``: la versión
  vigente al empezar y todas las que entran antes de terminar). Un cambio a mitad de turno no
  cuenta ese turno como controlado: se queda corto, nunca de más;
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
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.loop.domain.time_aggregation import bucket_start

__all__ = [
    "MINUTE",
    "ConditionIndicator",
    "ConditionTotals",
    "GroupBy",
    "IndicatorGroup",
    "IndicatorLevel",
    "MinuteCondition",
    "MinutePoint",
    "MinuteSignal",
    "PartTotals",
    "PeriodRow",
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
    "expected_minutes",
    "select",
    "shift_label",
    "totals",
]

MINUTE: Final = timedelta(minutes=1)
_TICK: Final = timedelta(microseconds=1)
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


class IndicatorLevel(enum.StrEnum):
    """Nivel de la agregación (V3.10)."""

    ORGANIZATION = "organization"
    PLANT = "plant"
    AREA = "area"
    ZONE = "zone"


class GroupBy(enum.StrEnum):
    """Agrupación en el tiempo: turno (franja horaria), día (``shift_date``) o mes."""

    SHIFT = "shift"
    DAY = "day"
    MONTH = "month"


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
    controlled_exposure_ms: int
    signals: tuple[SignalIndicator, ...]
    conditions: tuple[ConditionIndicator, ...]


def availability(asserted_running_ms: int, running_ms: int) -> float | None:
    """La disponibilidad de una señal en marcha; ``None`` sin marcha (nunca 0 ni 100 %)."""
    if running_ms <= 0:
        return None
    return asserted_running_ms / running_ms


def totals(rows: Iterable[PeriodRow], treatments: Treatments) -> Totals:
    """Los indicadores de un conjunto de filas (sumas y cocientes)."""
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
