"""Cálculo puro de los indicadores por turno, día y mes y de la serie por minuto (TASK-630).

- **Exposición controlada**: con el estándar en ``controlled_risk`` desde el inicio del turno 2,
  su ``true_ms`` cuenta en T2 y T3 y no en T1; un cambio a mitad de turno no cuenta ese turno.
- **Disponibilidad**: ``asserted_running_ms / running_ms``; sin marcha, ``None``
  (``m_disponibilidad_cero_sin_marcha``).
- **Área guardada**: el área de un informe es la de cada fila, no la actual de la zona
  (``m_area_actual_en_historico``).
- **Día y mes**: el día es la suma de los turnos con el mismo ``shift_date`` (el de noche cuenta
  para el día en que empieza) y el mes la de sus días; sin turnos, el día natural de la planta.
- **Ventanas** de la zona unipersonal (BR-LAZ-06) y minutos esperados.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from vigia_platform.fleet.application.indicators import (
    MINUTE,
    ConditionTotals,
    GroupBy,
    IndicatorLevel,
    MinuteCondition,
    MinutePoint,
    MinuteSignal,
    PeriodRow,
    SignalTotals,
    TreatmentChange,
    Treatments,
    aggregate,
    aligned,
    availability,
    bucketed,
    calendar_day_bounds,
    closed_rows,
    expected_minutes,
    select,
    shift_label,
    totals,
)

BOGOTA: Final = "America/Bogota"
PLANT: Final = uuid.UUID(int=1)
AREA_A: Final = uuid.UUID(int=2)
AREA_B: Final = uuid.UUID(int=3)
ZONE: Final = uuid.UUID(int=4)
LONE_ZONE: Final = uuid.UUID(int=5)
STANDARD_4: Final = uuid.UUID(int=44)
STANDARD_1: Final = uuid.UUID(int=11)
DAY: Final = date(2026, 12, 7)
# Gachancipá (hora de Colombia, UTC-5): T1 06-14, T2 14-22, T3 22-06 (del día en que empieza).
T1_START: Final = datetime(2026, 12, 7, 11, tzinfo=UTC)
T2_START: Final = datetime(2026, 12, 7, 19, tzinfo=UTC)
T3_START: Final = datetime(2026, 12, 8, 3, tzinfo=UTC)
T3_END: Final = datetime(2026, 12, 8, 11, tzinfo=UTC)
SHIFT: Final = timedelta(hours=8)


def _row(
    start: datetime,
    *,
    zone: uuid.UUID = ZONE,
    area: uuid.UUID | None = AREA_A,
    day: date = DAY,
    running: int = 1_000,
    exposure: int = 100,
    received: int = 480,
    signals: tuple[SignalTotals, ...] = (),
    conditions: tuple[ConditionTotals, ...] = (),
) -> PeriodRow:
    return PeriodRow(
        plant_id=PLANT,
        area_id=area,
        zone_id=zone,
        shift_date=day,
        shift_label=shift_label(start, start + SHIFT, BOGOTA),
        start=start,
        end=start + SHIFT,
        minutes_expected=480,
        minutes_received=received,
        running_ms=running,
        presence_running_ms=exposure,
        signals=signals,
        conditions=conditions,
    )


def _change(at: datetime, *, controlled: bool, version: int = 1) -> TreatmentChange:
    return TreatmentChange(ZONE, STANDARD_4, version, at, controlled)


# --- Exposición controlada ---------------------------------------------------------------------


def test_controlled_from_the_second_shift_counts_in_t2_and_t3_and_not_in_t1() -> None:
    condition = (ConditionTotals(STANDARD_4, 7_000, 2), ConditionTotals(STANDARD_1, 500, 1))
    rows = [_row(start, conditions=condition) for start in (T1_START, T2_START, T3_START)]
    treatments = Treatments([_change(T2_START, controlled=True)])

    groups = aggregate(
        rows,
        level=IndicatorLevel.ZONE,
        target_id=ZONE,
        group_by=GroupBy.SHIFT,
        treatments=treatments,
    )

    assert [(g.shift_label, g.totals.controlled_exposure_ms) for g in groups] == [
        ("06:00-14:00", 0),
        ("14:00-22:00", 7_000),
        ("22:00-06:00", 7_000),
    ]
    t2 = groups[1].totals.conditions
    assert [(c.standard_id, c.true_ms, c.controlled_true_ms) for c in t2] == [
        (STANDARD_1, 500, 0),
        (STANDARD_4, 7_000, 7_000),
    ]


def test_a_change_in_the_middle_of_a_shift_does_not_count_that_shift() -> None:
    mid_t1 = T1_START + timedelta(hours=2)
    treatments = Treatments([_change(mid_t1, controlled=True)])
    assert not treatments.controlled(ZONE, STANDARD_4, T1_START, T1_START + SHIFT)
    assert treatments.controlled(ZONE, STANDARD_4, T2_START, T2_START + SHIFT)


def test_going_back_to_action_plan_in_the_middle_of_a_shift_does_not_count_it() -> None:
    treatments = Treatments(
        [
            _change(T1_START - SHIFT, controlled=True),
            _change(T2_START + timedelta(hours=1), controlled=False, version=2),
        ]
    )
    assert treatments.controlled(ZONE, STANDARD_4, T1_START, T1_START + SHIFT)
    assert not treatments.controlled(ZONE, STANDARD_4, T2_START, T2_START + SHIFT)
    assert not treatments.controlled(ZONE, STANDARD_4, T3_START, T3_END)


def test_without_any_version_nothing_is_controlled() -> None:
    assert not Treatments().controlled(ZONE, STANDARD_4, T1_START, T1_START + SHIFT)
    other_zone = Treatments([TreatmentChange(LONE_ZONE, STANDARD_4, 1, T1_START, True)])
    assert not other_zone.controlled(ZONE, STANDARD_4, T2_START, T2_START + SHIFT)


# --- Disponibilidad ----------------------------------------------------------------------------


def test_availability_is_the_ratio_and_none_without_running() -> None:
    assert availability(450, 900) == 0.5
    assert availability(0, 900) == 0.0
    # m_disponibilidad_cero_sin_marcha: sin marcha no es 0 ni 100 %.
    assert availability(0, 0) is None


def test_signal_availability_counts_only_the_rows_that_carry_the_signal() -> None:
    with_p1 = _row(T1_START, running=60_000, signals=(SignalTotals("P1", 45_000, 3),))
    stopped = _row(T2_START, running=0, signals=(SignalTotals("P1", 0, 0),))
    without_p1 = _row(T3_START, running=30_000)

    found = totals([with_p1, stopped, without_p1], Treatments())

    (p1,) = found.signals
    assert (p1.signal_code, p1.running_ms, p1.asserted_running_ms) == ("P1", 60_000, 45_000)
    assert p1.availability == 0.75
    assert p1.deasserts_while_running == 3
    assert found.running_ms == 90_000
    only_stopped = totals([stopped], Treatments()).signals[0]
    assert only_stopped.availability is None


# --- Área guardada y niveles -------------------------------------------------------------------


def test_an_area_report_uses_the_area_stored_in_each_row() -> None:
    # La zona estaba en A el turno 1 y pasó a B: el informe de A no cambia
    # (m_area_actual_en_historico agruparía por el área actual, B).
    before = _row(T1_START, area=AREA_A, exposure=300)
    after = _row(T2_START, area=AREA_B, exposure=50)

    in_a = select([before, after], IndicatorLevel.AREA, AREA_A)
    in_b = select([before, after], IndicatorLevel.AREA, AREA_B)

    assert in_a == (before,)
    assert in_b == (after,)
    zone = aggregate(
        [before, after],
        level=IndicatorLevel.ZONE,
        target_id=ZONE,
        group_by=GroupBy.DAY,
        treatments=Treatments(),
    )
    assert zone[0].totals.exposure_ms == 350


def test_a_plant_is_its_areas_plus_its_zones_without_area() -> None:
    rows = [
        _row(T1_START, area=AREA_A, exposure=10),
        _row(T1_START, area=None, zone=LONE_ZONE, exposure=20),
    ]
    (group,) = aggregate(
        rows,
        level=IndicatorLevel.PLANT,
        target_id=PLANT,
        group_by=GroupBy.DAY,
        treatments=Treatments(),
    )
    assert group.totals.exposure_ms == 30
    assert [(p.level, p.id, p.totals.exposure_ms) for p in group.parts] == [
        (IndicatorLevel.AREA, AREA_A, 10),
        (IndicatorLevel.ZONE, LONE_ZONE, 20),
    ]
    (organization,) = aggregate(
        rows,
        level=IndicatorLevel.ORGANIZATION,
        target_id=uuid.UUID(int=99),
        group_by=GroupBy.DAY,
        treatments=Treatments(),
    )
    assert [(p.level, p.id, p.totals.exposure_ms) for p in organization.parts] == [
        (IndicatorLevel.PLANT, PLANT, 30)
    ]
    (zone,) = aggregate(
        rows,
        level=IndicatorLevel.ZONE,
        target_id=LONE_ZONE,
        group_by=GroupBy.DAY,
        treatments=Treatments(),
    )
    assert zone.parts == ()


# --- Día y mes ----------------------------------------------------------------------------------


def test_the_day_is_the_sum_of_its_shifts_and_the_night_shift_counts_for_its_start_day() -> None:
    rows = [
        _row(T1_START, exposure=1),
        _row(T2_START, exposure=2),
        _row(T3_START, exposure=4),
        _row(T1_START + timedelta(days=1), day=DAY + timedelta(days=1), exposure=8),
    ]
    days = aggregate(
        rows,
        level=IndicatorLevel.ZONE,
        target_id=ZONE,
        group_by=GroupBy.DAY,
        treatments=Treatments(),
    )
    assert [(g.period, g.shift_label, g.totals.exposure_ms) for g in days] == [
        ("2026-12-07", None, 7),
        ("2026-12-08", None, 8),
    ]
    months = aggregate(
        rows,
        level=IndicatorLevel.ZONE,
        target_id=ZONE,
        group_by=GroupBy.MONTH,
        treatments=Treatments(),
    )
    assert [(g.period, g.totals.exposure_ms, g.totals.minutes_received) for g in months] == [
        ("2026-12", 15, 4 * 480)
    ]


def test_shift_labels_are_time_ranges_in_the_plant_time() -> None:
    assert shift_label(T3_START, T3_END, BOGOTA) == "22:00-06:00"
    assert shift_label(T1_START, T2_START, BOGOTA) == "06:00-14:00"


def test_a_calendar_day_runs_from_local_midnight_to_local_midnight() -> None:
    start, end = calendar_day_bounds(DAY, BOGOTA)
    assert start == datetime(2026, 12, 7, 5, tzinfo=UTC)
    assert end == datetime(2026, 12, 8, 5, tzinfo=UTC)
    last_minute = datetime(2026, 12, 8, 4, 59, tzinfo=UTC)  # 23:59 local del 7
    first_minute = datetime(2026, 12, 8, 5, 1, tzinfo=UTC)  # 00:01 local del 8
    assert start <= last_minute < end
    assert not start <= first_minute < end


def test_expected_minutes_are_the_minute_starts_until_now() -> None:
    start, end = calendar_day_bounds(DAY, BOGOTA)
    assert expected_minutes(start, end, end + timedelta(days=3)) == 1_440
    assert expected_minutes(start, end, start + timedelta(minutes=90, seconds=30)) == 91
    assert expected_minutes(start, end, start) == 0
    assert expected_minutes(start + timedelta(seconds=10), start + timedelta(minutes=3), end) == 2


# --- Serie por minuto en ventanas ---------------------------------------------------------------


def _point(at: datetime, **changes: Any) -> MinutePoint:
    point = MinutePoint(
        minute=at,
        width_minutes=1,
        minutes_received=1,
        node_id=uuid.UUID(int=7),
        running_ms=60_000,
        presence_ms=30_000,
        presence_running_ms=20_000,
        entries=1,
        values={"VEL": 100.0},
        signals=(MinuteSignal("P1", "asserted", 60_000, 0, 1, 60_000, 0),),
        conditions=(MinuteCondition(STANDARD_4, 2, 5_000, 1),),
    )
    return replace(point, **changes)


def test_a_single_occupancy_series_is_summed_in_windows_of_the_zone() -> None:
    hour = datetime(2026, 12, 7, 15, tzinfo=UTC)
    points = [
        _point(hour + timedelta(minutes=3)),
        _point(hour + timedelta(minutes=59), values={"VEL": 50.0, "MTS": 2.0}),
        _point(hour + timedelta(minutes=61), presence_running_ms=0),
    ]

    windows = bucketed(points, 60, hour + timedelta(hours=2))

    assert [(w.minute, w.width_minutes, w.minutes_received) for w in windows] == [
        (hour, 60, 2),
        (hour + timedelta(hours=1), 60, 1),
    ]
    first = windows[0]
    assert first.node_id is None
    assert (first.running_ms, first.presence_running_ms, first.entries) == (120_000, 40_000, 2)
    assert first.values == {"MTS": 2.0, "VEL": 75.0}
    assert [(s.signal_code, s.value_at_close, s.asserted_ms, s.changes) for s in first.signals] == [
        ("P1", None, 120_000, 2)
    ]
    assert [(c.standard_version, c.true_ms, c.entries) for c in first.conditions] == [
        (None, 10_000, 2)
    ]
    # Ninguna marca más fina que la ventana.
    grid = datetime(1970, 1, 1, tzinfo=UTC)
    assert all((w.minute - grid) % (60 * MINUTE) == timedelta(0) for w in windows)


def test_a_window_that_has_not_ended_is_not_returned() -> None:
    # Pedirla mientras crece y restar daría los minutos sueltos (BR-LAZ-06).
    hour = datetime(2026, 12, 7, 15, tzinfo=UTC)
    points = [_point(hour + timedelta(minutes=3)), _point(hour + timedelta(minutes=63))]

    windows = bucketed(points, 60, hour + timedelta(minutes=119))

    assert [w.minute for w in windows] == [hour]


def test_a_window_start_is_aligned_to_the_grid_of_the_window() -> None:
    assert aligned(datetime(2026, 12, 7, 4, tzinfo=UTC), 120)
    assert not aligned(datetime(2026, 12, 7, 5, tzinfo=UTC), 120)
    assert not aligned(datetime(2026, 12, 7, 4, 7, tzinfo=UTC), 15)
    assert aligned(datetime(2026, 12, 7, 4, 15, tzinfo=UTC), 15)


# --- Periodos cerrados de una zona unipersonal (BR-LAZ-06) ---------------------------------------


def _calendar_row(day: date) -> PeriodRow:
    start, end = calendar_day_bounds(day, BOGOTA)
    return PeriodRow(
        plant_id=PLANT,
        area_id=AREA_A,
        zone_id=ZONE,
        shift_date=day,
        shift_label=None,
        start=start,
        end=end,
        minutes_expected=1_440,
        minutes_received=1_440,
        running_ms=1_000,
        presence_running_ms=100,
    )


GRACE: Final = timedelta(hours=1)


def test_a_day_is_served_only_once_closed_more_than_the_grace_before() -> None:
    rows = [_calendar_row(DAY), _calendar_row(DAY + timedelta(days=1))]
    _, end = calendar_day_bounds(DAY, BOGOTA)  # 00:00 local del día siguiente
    timezones = {PLANT: BOGOTA}

    # m_sin_margen_de_gracia: cerrado hace 59 min no sale; hace 61 min, sí.
    early = closed_rows(rows, GroupBy.DAY, timezones, end + timedelta(minutes=59) - GRACE)
    late = closed_rows(rows, GroupBy.DAY, timezones, end + timedelta(minutes=61) - GRACE)

    assert early == ()
    # m_dia_en_curso_unipersonal: el día en curso (el siguiente) nunca sale.
    assert late == (rows[0],)


def test_a_month_is_served_only_once_its_last_day_is_closed() -> None:
    november = [_calendar_row(date(2026, 11, 30))]
    december = [_calendar_row(DAY)]
    timezones = {PLANT: BOGOTA}
    _, end_of_november = calendar_day_bounds(date(2026, 11, 30), BOGOTA)

    served = closed_rows(
        [*november, *december], GroupBy.MONTH, timezones, end_of_november + timedelta(days=9)
    )
    assert served == tuple(november)
    assert closed_rows(november, GroupBy.MONTH, timezones, end_of_november - SHIFT) == ()


def test_a_shift_day_without_its_first_shift_waits_a_full_day_from_its_first_row() -> None:
    # Sin la fila de T1 (sin minutos), el día no se da por cerrado al acabar T3 de lo que hay.
    t2 = _row(T2_START)
    timezones = {PLANT: BOGOTA}
    assert closed_rows([t2], GroupBy.DAY, timezones, T3_END) == ()
    assert closed_rows([t2], GroupBy.DAY, timezones, T2_START + timedelta(days=1)) == (t2,)
    full = [_row(T1_START), t2, _row(T3_START)]
    assert closed_rows(full, GroupBy.DAY, timezones, T3_END) == tuple(full)
