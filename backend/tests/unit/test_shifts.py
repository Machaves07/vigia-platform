"""Horario de turnos: validación, turno de un instante y turnos de una ventana (TASK-618).

Los turnos de Gachancipá (02-12, hora de Colombia): 06:00-14:00, 14:00-22:00 y 22:00-06:00; el de
la noche cuenta para el día en que empieza. Mutación ``m_turno_noche_al_dia_siguiente``: la
detecta ``test_the_night_shift_counts_for_the_day_it_starts``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from vigia_platform.fleet.domain.shifts import (
    ShiftSchedule,
    ShiftScheduleBoundaryInvalid,
    ShiftScheduleInvalid,
    ShiftScheduleVersion,
    ShiftsOverlap,
    check_transition,
    checked_shifts,
    next_transition,
    shift_instances,
    shift_of,
    version_at,
)

BOGOTA = ZoneInfo("America/Bogota")
GACHANCIPA = (("T1", "06:00", "14:00"), ("T2", "14:00", "22:00"), ("T3", "22:00", "06:00"))
TWELVE = (("T1", "06:00", "18:00"), ("T2", "18:00", "06:00"))
"""Dos turnos de 12 h: comparte con el de Gachancipá solo el límite de las 06:00."""


def _local(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=BOGOTA)


def _version(
    version: int, shifts: tuple[tuple[str, str, str], ...], effective_from: datetime
) -> ShiftScheduleVersion:
    return ShiftScheduleVersion(
        plant_id=uuid.UUID(int=1),
        version=version,
        schedule=ShiftSchedule(checked_shifts(shifts)),
        effective_from=effective_from,
        set_by=uuid.UUID(int=2),
        reason_es="Horario sintético de la planta",
        created_at=effective_from,
    )


@pytest.mark.parametrize(
    ("instant", "code", "shift_date"),
    [
        (_local(15, 23, 30), "T3", date(2026, 12, 15)),
        (_local(16, 5, 59), "T3", date(2026, 12, 15)),
        (_local(16, 6, 0), "T1", date(2026, 12, 16)),
        (_local(16, 0, 0), "T3", date(2026, 12, 15)),
        (_local(15, 22, 0), "T3", date(2026, 12, 15)),
        (_local(15, 21, 59), "T2", date(2026, 12, 15)),
        (_local(15, 14, 0), "T2", date(2026, 12, 15)),
        (_local(15, 13, 59), "T1", date(2026, 12, 15)),
        # Fin de mes y de año: el de la noche del 31-12 es del 31-12.
        (_local(31, 23, 0), "T3", date(2026, 12, 31)),
        (datetime(2027, 1, 1, 5, 0, tzinfo=BOGOTA), "T3", date(2026, 12, 31)),
    ],
    ids=[
        "23-30-del-15",
        "05-59-del-16",
        "06-00-del-16",
        "medianoche",
        "22-00",
        "21-59",
        "14-00",
        "13-59",
        "noche-del-31",
        "madrugada-del-1-de-enero",
    ],
)
def test_the_night_shift_counts_for_the_day_it_starts(
    instant: datetime, code: str, shift_date: date
) -> None:
    schedule = ShiftSchedule(checked_shifts(GACHANCIPA))
    shift, found = shift_of(schedule, instant.astimezone(UTC), BOGOTA)
    assert (shift.code, found) == (code, shift_date)
    start, end = shift.bounds(found, BOGOTA)
    assert start <= instant < end


def test_the_labels_are_time_bands_not_crews() -> None:
    shifts = checked_shifts(GACHANCIPA)
    assert [shift.label for shift in shifts] == ["06:00-14:00", "14:00-22:00", "22:00-06:00"]
    assert [shift.duration for shift in shifts] == [timedelta(hours=8)] * 3


def test_the_bounds_are_in_utc_with_the_plant_timezone() -> None:
    (_, _, night) = checked_shifts(GACHANCIPA)
    start, end = night.bounds(date(2026, 12, 15), BOGOTA)
    # Bogotá es UTC-5 todo el año.
    assert (start, end) == (
        datetime(2026, 12, 16, 3, 0, tzinfo=UTC),
        datetime(2026, 12, 16, 11, 0, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("shifts", "field"),
    [
        ((("T1", "06:00", "14:00"), ("T2", "14:00", "22:00"), ("T3", "23:00", "06:00")), "/shifts"),
        ((("T1", "06:00", "14:00"), ("T2", "13:00", "22:00"), ("T3", "22:00", "06:00")), "/shifts"),
        ((("T1", "06:00", "23:00"), ("T2", "23:00", "06:00")), "/shifts/0/end_local"),
        (
            (("T1", "06:00", "06:30"), ("T2", "06:30", "18:00"), ("T3", "18:00", "06:00")),
            "/shifts/0/end_local",
        ),
        ((("T1", "06:00", "18:00"), ("T1", "18:00", "06:00")), "/shifts"),
        ((("cuadrilla a", "06:00", "18:00"), ("T2", "18:00", "06:00")), "/shifts/0/code"),
        # Solo T1 a T6 (BR-LAZ-122): nada de nombres de grupo ni de equipo.
        ((("A", "06:00", "18:00"), ("T2", "18:00", "06:00")), "/shifts/0/code"),
        ((("T7", "06:00", "18:00"), ("T2", "18:00", "06:00")), "/shifts/0/code"),
        ((("T1", "6:00", "18:00"), ("T2", "18:00", "06:00")), "/shifts/0/start_local"),
        ((("T1", "06:00", "24:00"), ("T2", "18:00", "06:00")), "/shifts/0/end_local"),
        ((), "/shifts"),
        (
            (
                *tuple(
                    (f"T{n}", f"{4 * n:02d}:00", f"{(4 * n + 4) % 24:02d}:00") for n in range(6)
                ),
                ("T9", "00:00", "01:00"),
            ),
            "/shifts",
        ),
    ],
    ids=[
        "hueco",
        "solape",
        "mas-de-16-h",
        "menos-de-1-h",
        "codigo-repetido",
        "codigo-no-tecnico",
        "codigo-a",
        "codigo-t7",
        "hora-sin-cero",
        "hora-24",
        "vacio",
        "siete",
    ],
)
def test_an_invalid_schedule_names_its_field(
    shifts: tuple[tuple[str, str, str], ...], field: str
) -> None:
    with pytest.raises(ShiftScheduleInvalid) as raised:
        checked_shifts(shifts)
    assert raised.value.field == field


def test_a_whole_day_shift_is_not_valid_and_two_of_twelve_hours_are() -> None:
    with pytest.raises(ShiftScheduleInvalid):
        checked_shifts((("T1", "06:00", "06:00"),))
    assert len(checked_shifts(TWELVE)) == 2


def test_the_version_in_force_is_the_last_one_already_effective() -> None:
    first = _version(1, GACHANCIPA, _local(1, 0))
    second = _version(2, GACHANCIPA, _local(10, 0))
    versions = (first, second)
    assert version_at(versions, _local(1, 0) - timedelta(seconds=1)) is None
    assert version_at(versions, _local(5, 0)) is first
    assert version_at(versions, _local(10, 0)) is second


def test_a_change_at_a_boundary_only_affects_the_next_shifts() -> None:
    first = _version(1, GACHANCIPA, _local(1, 0))
    # 3x8 → 2x12 desde las 06:00 del 17-12: el límite común de los dos horarios.
    second = _version(2, TWELVE, _local(17, 6))
    instances = shift_instances(
        (first, second), BOGOTA, _local(16, 5).astimezone(UTC), _local(17, 19).astimezone(UTC)
    )
    found = [(i.shift_date, i.shift.code, i.schedule_version) for i in instances]
    assert found == [
        (date(2026, 12, 15), "T3", 1),
        (date(2026, 12, 16), "T1", 1),
        (date(2026, 12, 16), "T2", 1),
        (date(2026, 12, 16), "T3", 1),  # acaba justo cuando empieza el nuevo horario
        (date(2026, 12, 17), "T1", 2),
        (date(2026, 12, 17), "T2", 2),
    ]
    assert instances[3].end == instances[4].start == _local(17, 6).astimezone(UTC)
    assert instances[4].minutes_expected == 720


@pytest.mark.parametrize(
    ("previous", "new", "at"),
    [
        # Vigencia a las 15:00 (en mitad del T2 de 14:00-22:00): no es un límite.
        (GACHANCIPA, TWELVE, _local(16, 15)),
        # 14:00 es un límite del vigente pero el nuevo no empieza ningún turno a esa hora.
        (GACHANCIPA, TWELVE, _local(16, 14)),
        # Mismo código: un T1 08:00-16:00 desde las 07:00 (en mitad del T1 de 06:00-14:00).
        (
            GACHANCIPA,
            (("T1", "08:00", "16:00"), ("T2", "16:00", "00:00"), ("T3", "00:00", "08:00")),
            _local(16, 7),
        ),
        # Límite común (22:00) pero el nuevo empieza ese día un T1 que el vigente ya empezó.
        (GACHANCIPA, (("T1", "22:00", "10:00"), ("T2", "10:00", "22:00")), _local(16, 22)),
        # Fuera del minuto.
        (GACHANCIPA, GACHANCIPA, _local(16, 6) + timedelta(seconds=1)),
    ],
    ids=[
        "15-00",
        "limite-solo-del-vigente",
        "mismo-codigo-07-00",
        "codigo-ya-empezado",
        "segundos",
    ],
)
def test_a_change_off_a_boundary_is_rejected(
    previous: tuple[tuple[str, str, str], ...],
    new: tuple[tuple[str, str, str], ...],
    at: datetime,
) -> None:
    with pytest.raises(ShiftScheduleBoundaryInvalid) as raised:
        check_transition(
            ShiftSchedule(checked_shifts(previous)), ShiftSchedule(checked_shifts(new)), at, BOGOTA
        )
    assert raised.value.field == "/effective_from"


def test_the_default_start_is_the_next_boundary_never_now() -> None:
    old, new = ShiftSchedule(checked_shifts(GACHANCIPA)), ShiftSchedule(checked_shifts(TWELVE))
    # A las 15:00 del 16-12, el próximo límite común es las 06:00 del 17-12.
    assert next_transition(old, new, _local(16, 15).astimezone(UTC), BOGOTA) == _local(
        17, 6
    ).astimezone(UTC)
    # Un límite exacto vale tal cual.
    assert next_transition(old, new, _local(17, 6).astimezone(UTC), BOGOTA) == _local(
        17, 6
    ).astimezone(UTC)
    # Sin horario vigente, el próximo inicio de un turno del nuevo.
    assert next_transition(None, new, _local(16, 15).astimezone(UTC), BOGOTA) == _local(
        16, 18
    ).astimezone(UTC)
    # Sin límite común en los días siguientes: rechazado.
    odd = ShiftSchedule(checked_shifts((("T1", "07:00", "19:00"), ("T2", "19:00", "07:00"))))
    with pytest.raises(ShiftScheduleBoundaryInvalid):
        next_transition(old, odd, _local(16, 15).astimezone(UTC), BOGOTA)
    check_transition(None, odd, _local(16, 7).astimezone(UTC), BOGOTA)


def test_shift_instances_refuses_overlapping_or_repeated_shifts() -> None:
    first = _version(1, GACHANCIPA, _local(1, 0))
    window = (_local(16, 0).astimezone(UTC), _local(17, 12).astimezone(UTC))
    # Guardado sin pasar por check_transition: 2x12 desde las 15:00 solapa el T2 (18-22).
    overlapping = _version(2, TWELVE, _local(16, 15))
    with pytest.raises(ShiftsOverlap):
        shift_instances((first, overlapping), BOGOTA, *window)
    # Solape sin repetir clave: T4/T5 desde las 15:00; el T5 de las 18:00 pisa el T2 (14-22).
    disjoint_codes = _version(
        2, (("T4", "06:00", "18:00"), ("T5", "18:00", "06:00")), _local(16, 15)
    )
    with pytest.raises(ShiftsOverlap):
        shift_instances((first, disjoint_codes), BOGOTA, *window)
    # Mismo código: un T1 08:00-16:00 desde las 07:00 repetiría (16-12, T1).
    repeated = _version(
        2,
        (("T1", "08:00", "16:00"), ("T2", "16:00", "00:00"), ("T3", "00:00", "08:00")),
        _local(16, 7),
    )
    with pytest.raises(ShiftsOverlap):
        shift_instances((first, repeated), BOGOTA, *window)


def test_without_a_schedule_in_force_there_are_no_shifts() -> None:
    later = _version(1, GACHANCIPA, _local(20, 0))
    assert shift_instances((later,), BOGOTA, _local(15, 0), _local(16, 0)) == ()


def test_shift_of_needs_an_aware_instant() -> None:
    schedule = ShiftSchedule(checked_shifts(GACHANCIPA))
    with pytest.raises(ValueError, match="zona horaria"):
        shift_of(schedule, datetime(2026, 12, 15, 10, 0), BOGOTA)  # noqa: DTZ001 - a propósito


def test_the_default_alarm_thresholds_are_24_hours_and_5_percent() -> None:
    schedule = ShiftSchedule(checked_shifts(GACHANCIPA))
    assert (schedule.signal_stuck_hours, schedule.signal_invalid_percent) == (24, 5)
    assert schedule.shifts[0].start_local == time(6, 0)
