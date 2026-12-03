"""Propiedad ``p_agregado_suma`` de los indicadores por turno, día y mes (TASK-630; V3.10).

Para filas generadas (plantas, áreas guardadas en cada fila o ninguna, zonas, turnos de varios
días, señales, condiciones y tratamientos):

- en cada nivel, el total de cada grupo es la suma de sus componentes: un área, la de sus zonas;
  una planta, la de sus áreas más sus zonas sin área; la organización, la de sus plantas;
- cada componente es exactamente lo que da pedir su propio nivel (las cifras de un área no
  cambian según desde dónde se miren);
- el día es la suma de sus turnos (por ``shift_date``) y el mes la suma de sus días;
- la disponibilidad de cada señal es el cociente de sus sumas, ``None`` sin marcha.

Solo datos generados; sin semillas ni ``max_examples`` propios (perfiles de ``conftest``).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Final

from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.fleet.application.indicators import (
    ConditionTotals,
    GroupBy,
    IndicatorGroup,
    IndicatorLevel,
    PeriodRow,
    SignalTotals,
    Totals,
    TreatmentChange,
    Treatments,
    aggregate,
)

ORGANIZATION: Final = uuid.UUID(int=1000)
PLANTS: Final = (uuid.UUID(int=1), uuid.UUID(int=2))
AREAS: Final = {PLANTS[0]: (uuid.UUID(int=11), uuid.UUID(int=12)), PLANTS[1]: (uuid.UUID(int=21),)}
ZONES: Final = {
    PLANTS[0]: (uuid.UUID(int=101), uuid.UUID(int=102), uuid.UUID(int=103)),
    PLANTS[1]: (uuid.UUID(int=201), uuid.UUID(int=202)),
}
STANDARDS: Final = (uuid.UUID(int=901), uuid.UUID(int=904))
SIGNALS: Final = ("P1", "JUMBO", "CRANE")
FIRST_DAY: Final = date(2026, 12, 30)
SHIFT_STARTS: Final = (11, 19, 27)
"""Horas UTC de inicio de T1, T2 y T3 (06:00, 14:00 y 22:00 en Colombia)."""
SHIFT_LABELS: Final = ("06:00-14:00", "14:00-22:00", "22:00-06:00")

Additive = tuple[int, int, int, int, int, Counter[tuple[str, str]]]


@st.composite
def _row(draw: st.DrawFn) -> PeriodRow:
    plant = draw(st.sampled_from(PLANTS))
    zone = draw(st.sampled_from(ZONES[plant]))
    # El área guardada puede no ser la «de siempre»: la zona pudo cambiar de área.
    area = draw(st.one_of(st.none(), st.sampled_from(AREAS[plant])))
    day = FIRST_DAY + timedelta(days=draw(st.integers(0, 3)))
    shift = draw(st.integers(0, 2))
    start = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(
        hours=SHIFT_STARTS[shift]
    )
    running = draw(st.sampled_from((0, 1_000, 28_800_000)))
    signals = tuple(
        SignalTotals(code, draw(st.integers(0, running)), draw(st.integers(0, 5)))
        for code in draw(st.lists(st.sampled_from(SIGNALS), unique=True, max_size=3))
    )
    conditions = tuple(
        ConditionTotals(standard, draw(st.integers(0, 10_000)), draw(st.integers(0, 4)))
        for standard in draw(st.lists(st.sampled_from(STANDARDS), unique=True, max_size=2))
    )
    return PeriodRow(
        plant_id=plant,
        area_id=area,
        zone_id=zone,
        shift_date=day,
        shift_label=SHIFT_LABELS[shift],
        start=start,
        end=start + timedelta(hours=8),
        minutes_expected=480,
        minutes_received=draw(st.integers(0, 480)),
        running_ms=running,
        presence_running_ms=draw(st.integers(0, running)),
        signals=signals,
        conditions=conditions,
    )


@st.composite
def _treatments(draw: st.DrawFn) -> Treatments:
    zones = [zone for plant in PLANTS for zone in ZONES[plant]]
    changes = [
        TreatmentChange(
            zone_id=draw(st.sampled_from(zones)),
            standard_id=draw(st.sampled_from(STANDARDS)),
            version=version,
            effective_from=datetime(2026, 12, 29, tzinfo=UTC)
            + timedelta(hours=draw(st.integers(0, 6 * 24))),
            controlled=draw(st.booleans()),
        )
        for version in range(1, draw(st.integers(0, 6)) + 1)
    ]
    return Treatments(changes)


def _additive(totals: Totals) -> Additive:
    detail: Counter[tuple[str, str]] = Counter()
    for signal in totals.signals:
        detail[("signal_running", signal.signal_code)] += signal.running_ms
        detail[("signal_asserted", signal.signal_code)] += signal.asserted_running_ms
        detail[("signal_deasserts", signal.signal_code)] += signal.deasserts_while_running
    for condition in totals.conditions:
        key = str(condition.standard_id)
        detail[("true", key)] += condition.true_ms
        detail[("controlled", key)] += condition.controlled_true_ms
        detail[("entries", key)] += condition.entries
    return (
        totals.minutes_expected,
        totals.minutes_received,
        totals.running_ms,
        totals.exposure_ms,
        totals.controlled_exposure_ms,
        +detail,
    )


def _sum(parts: Iterable[Additive]) -> Additive:
    expected = received = running = exposure = controlled = 0
    detail: Counter[tuple[str, str]] = Counter()
    for part in parts:
        expected += part[0]
        received += part[1]
        running += part[2]
        exposure += part[3]
        controlled += part[4]
        detail.update(part[5])
    return expected, received, running, exposure, controlled, +detail


def _groups(
    rows: list[PeriodRow],
    treatments: Treatments,
    level: IndicatorLevel,
    target: uuid.UUID,
    group_by: GroupBy,
) -> dict[tuple[str, str | None], IndicatorGroup]:
    return {
        (group.period, group.shift_label): group
        for group in aggregate(
            rows, level=level, target_id=target, group_by=group_by, treatments=treatments
        )
    }


def _targets() -> list[tuple[IndicatorLevel, uuid.UUID]]:
    return [
        (IndicatorLevel.ORGANIZATION, ORGANIZATION),
        *((IndicatorLevel.PLANT, plant) for plant in PLANTS),
        *((IndicatorLevel.AREA, area) for plant in PLANTS for area in AREAS[plant]),
    ]


@given(st.lists(_row(), max_size=40), _treatments(), st.sampled_from(tuple(GroupBy)))
def test_p_agregado_suma_each_level_is_the_sum_of_its_parts(
    rows: list[PeriodRow], treatments: Treatments, group_by: GroupBy
) -> None:
    for level, target in _targets():
        for key, group in _groups(rows, treatments, level, target, group_by).items():
            parts = [_additive(part.totals) for part in group.parts]
            assert _additive(group.totals) == _sum(parts), (level, key)
            for part in group.parts:
                if part.level is IndicatorLevel.ZONE:
                    # Una zona dentro de un área (o sin área) es solo su parte guardada ahí: si la
                    # zona cambió de área, el nivel zona suma también lo de la otra área.
                    continue
                # Una planta o un área es lo que da pedir su nivel directamente.
                own = _groups(rows, treatments, part.level, part.id, group_by)[key]
                assert _additive(own.totals) == _additive(part.totals), (part.level, key)


@given(st.lists(_row(), max_size=40), _treatments())
def test_p_agregado_suma_the_day_is_its_shifts_and_the_month_its_days(
    rows: list[PeriodRow], treatments: Treatments
) -> None:
    for level, target in _targets():
        shifts = _groups(rows, treatments, level, target, GroupBy.SHIFT)
        days = _groups(rows, treatments, level, target, GroupBy.DAY)
        months = _groups(rows, treatments, level, target, GroupBy.MONTH)
        for (day, _), group in days.items():
            same_day = [_additive(g.totals) for (d, _), g in shifts.items() if d == day]
            assert _additive(group.totals) == _sum(same_day)
        for (month, _), group in months.items():
            in_month = [_additive(g.totals) for (d, _), g in days.items() if d.startswith(month)]
            assert _additive(group.totals) == _sum(in_month)


@given(st.lists(_row(), max_size=40))
def test_availability_is_the_ratio_of_the_sums_and_none_without_running(
    rows: list[PeriodRow],
) -> None:
    for group in aggregate(
        rows,
        level=IndicatorLevel.ORGANIZATION,
        target_id=ORGANIZATION,
        group_by=GroupBy.MONTH,
        treatments=Treatments(),
    ):
        for signal in group.totals.signals:
            if signal.running_ms == 0:
                assert signal.availability is None
            else:
                assert signal.availability == signal.asserted_running_ms / signal.running_ms
                assert 0.0 <= signal.availability <= 1.0
