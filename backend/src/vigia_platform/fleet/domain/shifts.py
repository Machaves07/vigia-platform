"""Horario de turnos de una planta (TASK-618; V3.3, V3.9; BR-LAZ-06 y 122).

Módulo puro: el horario, su validación y a qué turno pertenece un instante. Los turnos son
**franjas horarias** de la planta («06:00-14:00», «14:00-22:00», «22:00-06:00»); el código
(``T1``…) es interno y nunca nombra una cuadrilla ni un grupo de trabajo (BR-LAZ-122).

- Un horario tiene de 1 a 6 turnos ``{code, start_local, end_local}`` en hora local de la planta,
  al minuto. Juntos cubren las 24 h sin huecos ni solapes; cada uno dura de 1 a 16 h; los códigos
  son únicos y de patrón técnico (``^[A-Z0-9-]{1,16}$``, el de ``fleet.zone_shift_*``).
- Un turno que cruza la medianoche cuenta para la **fecha local en que empieza**: con el de
  Gachancipá (22:00-06:00), las 05:59 del 16-12 son del turno del 15-12.
- ``shift_of`` da el turno de un instante con la zona horaria de la planta (``zoneinfo``); los
  límites del turno en UTC salen de la hora local con ``fold = 0`` (en un cambio de hora, la
  primera ocurrencia).
- ``signal_stuck_hours`` (1 a 168, 24 por omisión) y ``signal_invalid_percent`` (1 a 100, 5 por
  omisión) viajan con el horario para las alarmas de TASK-629.

Los rechazos llevan el puntero del campo (``ShiftScheduleInvalid.field``).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

__all__ = [
    "DEFAULT_SIGNAL_INVALID_PERCENT",
    "DEFAULT_SIGNAL_STUCK_HOURS",
    "MAX_SHIFTS",
    "Shift",
    "ShiftInstance",
    "ShiftSchedule",
    "ShiftScheduleInvalid",
    "ShiftScheduleVersion",
    "checked_shifts",
    "parse_local_time",
    "shift_instances",
    "shift_of",
    "version_at",
]

MAX_SHIFTS: Final = 6
MIN_SHIFT: Final = timedelta(hours=1)
MAX_SHIFT: Final = timedelta(hours=16)
DAY: Final = timedelta(hours=24)
DEFAULT_SIGNAL_STUCK_HOURS: Final = 24
DEFAULT_SIGNAL_INVALID_PERCENT: Final = 5
_CODE: Final = re.compile(r"[A-Z0-9-]{1,16}")
_LOCAL_TIME: Final = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")


class ShiftScheduleInvalid(ValueError):
    """El horario no se acepta; ``field`` es el puntero del campo que falla."""

    def __init__(self, field: str) -> None:
        super().__init__(f"horario de turnos no válido en {field}")
        self.field = field


def parse_local_time(value: object, field: str) -> time:
    """``HH:MM`` (00:00 a 23:59) como hora local al minuto."""
    match = _LOCAL_TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ShiftScheduleInvalid(field)
    return time(int(match.group(1)), int(match.group(2)))


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


@dataclass(frozen=True, slots=True)
class Shift:
    """Una franja horaria de la planta: desde ``start_local`` hasta ``end_local`` (hora local)."""

    code: str
    start_local: time
    end_local: time

    @property
    def duration(self) -> timedelta:
        """Duración en el reloj de pared; un turno que cruza la medianoche suma un día."""
        minutes = (_minutes(self.end_local) - _minutes(self.start_local)) % (24 * 60)
        return timedelta(minutes=minutes)

    @property
    def crosses_midnight(self) -> bool:
        return self.end_local <= self.start_local

    @property
    def label(self) -> str:
        """La franja que muestra la consola («22:00-06:00»), nunca el código."""
        return f"{self.start_local:%H:%M}-{self.end_local:%H:%M}"

    def bounds(self, shift_date: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
        """Inicio y fin del turno de ``shift_date`` (fecha local en que empieza), en UTC."""
        start = datetime.combine(shift_date, self.start_local, tzinfo=zone)
        end_date = shift_date + timedelta(days=1) if self.crosses_midnight else shift_date
        end = datetime.combine(end_date, self.end_local, tzinfo=zone)
        return start.astimezone(UTC), end.astimezone(UTC)


def checked_shifts(items: Sequence[tuple[object, object, object]]) -> tuple[Shift, ...]:
    """Los turnos ``(code, start_local, end_local)`` si forman un horario válido, en su orden.

    Rechazos: de 1 a 6 turnos (``/shifts``); código inválido o repetido
    (``/shifts/{i}/code``); hora mal formada (``/shifts/{i}/start_local`` o ``end_local``); un
    turno de menos de 1 h o de más de 16 h (``/shifts/{i}/end_local``); huecos o solapes, es
    decir, turnos que no cubren las 24 h encadenados (``/shifts``).
    """
    if not 1 <= len(items) <= MAX_SHIFTS:
        raise ShiftScheduleInvalid("/shifts")
    shifts: list[Shift] = []
    for index, (code, start, end) in enumerate(items):
        if not isinstance(code, str) or _CODE.fullmatch(code) is None:
            raise ShiftScheduleInvalid(f"/shifts/{index}/code")
        shift = Shift(
            code,
            parse_local_time(start, f"/shifts/{index}/start_local"),
            parse_local_time(end, f"/shifts/{index}/end_local"),
        )
        if not MIN_SHIFT <= shift.duration <= MAX_SHIFT:
            raise ShiftScheduleInvalid(f"/shifts/{index}/end_local")
        shifts.append(shift)
    if len({shift.code for shift in shifts}) != len(shifts):
        raise ShiftScheduleInvalid("/shifts")
    _require_full_day(shifts)
    return tuple(shifts)


def _require_full_day(shifts: Sequence[Shift]) -> None:
    """Encadenados por hora de inicio, cada turno empieza donde acaba el anterior y juntos suman
    24 h: ni huecos ni solapes."""
    ordered = sorted(shifts, key=lambda shift: _minutes(shift.start_local))
    total = sum((shift.duration for shift in ordered), timedelta())
    chained = all(
        ordered[index].end_local == ordered[(index + 1) % len(ordered)].start_local
        for index in range(len(ordered))
    )
    if total != DAY or not chained:
        raise ShiftScheduleInvalid("/shifts")


@dataclass(frozen=True, slots=True)
class ShiftSchedule:
    """Los turnos de un horario y los dos umbrales de las alarmas de señales (TASK-629)."""

    shifts: tuple[Shift, ...]
    signal_stuck_hours: int = DEFAULT_SIGNAL_STUCK_HOURS
    signal_invalid_percent: int = DEFAULT_SIGNAL_INVALID_PERCENT


@dataclass(frozen=True, slots=True)
class ShiftScheduleVersion:
    """Una versión guardada del horario de una planta."""

    plant_id: uuid.UUID
    version: int
    schedule: ShiftSchedule
    effective_from: datetime
    set_by: uuid.UUID
    reason_es: str
    created_at: datetime


def version_at(
    versions: Iterable[ShiftScheduleVersion], instant: datetime
) -> ShiftScheduleVersion | None:
    """La versión vigente en ``instant``: la última con ``effective_from ≤ instant``."""
    vigentes = [version for version in versions if version.effective_from <= instant]
    return max(vigentes, key=lambda version: version.version, default=None)


@dataclass(frozen=True, slots=True)
class ShiftInstance:
    """Un turno concreto: fecha local en que empieza, código, límites en UTC y la versión del
    horario vigente en su inicio."""

    shift_date: date
    shift: Shift
    start: datetime
    end: datetime
    schedule_version: int

    @property
    def minutes_expected(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def shift_of(schedule: ShiftSchedule, instant: datetime, zone: ZoneInfo) -> tuple[Shift, date]:
    """El turno al que pertenece ``instant`` y la fecha local en que empieza ese turno."""
    if instant.tzinfo is None:
        raise ValueError("instant debe llevar zona horaria")
    local = instant.astimezone(zone)
    for shift_date in (local.date(), local.date() - timedelta(days=1)):
        for shift in schedule.shifts:
            start, end = shift.bounds(shift_date, zone)
            if start <= instant < end:
                return shift, shift_date
    raise ValueError("el horario no cubre el instante")  # checked_shifts cubre las 24 h


def shift_instances(
    versions: Sequence[ShiftScheduleVersion], zone: ZoneInfo, since: datetime, until: datetime
) -> tuple[ShiftInstance, ...]:
    """Los turnos que empiezan antes de ``until`` y acaban después de ``since``, cada uno con la
    versión del horario vigente **en su inicio** (un cambio solo afecta a los que empiezan
    después)."""
    first = since.astimezone(zone).date() - timedelta(days=1)
    last = until.astimezone(zone).date()
    found: dict[tuple[date, str], ShiftInstance] = {}
    day = first
    while day <= last:
        for version in versions:
            for shift in version.schedule.shifts:
                start, end = shift.bounds(day, zone)
                if version_at(versions, start) is not version:
                    continue
                if start < until and end > since:
                    found[(day, shift.code)] = ShiftInstance(
                        day, shift, start, end, version.version
                    )
        day += timedelta(days=1)
    return tuple(sorted(found.values(), key=lambda instance: instance.start))
