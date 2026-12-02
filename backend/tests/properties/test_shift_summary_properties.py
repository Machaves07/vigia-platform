"""Propiedad ``p_turno_suma_minutos`` del resumen por turno (TASK-618), sin base.

Para minutos generados en varias zonas y días, con el horario de Gachancipá (06:00-14:00,
14:00-22:00 y 22:00-06:00, hora de Colombia):

- cada minuto cae en exactamente un turno, el de ``shift_of``, cuyos límites
  (``Shift.bounds`` de la fecha en que empieza) lo contienen;
- cada total del resumen (agrupado por zona, fecha y turno con ``shift_of``) es la suma exacta de
  los minutos de los límites de su turno (``shift_instances``), y la suma de los turnos de una
  fecha es la del día operativo de esa fecha (de las 06:00 a las 06:00 del día siguiente).

Mutación ``m_turno_noche_al_dia_siguiente`` (el de la noche cuenta para el día en que acaba): la
detecta la primera comprobación. Que la base sume igual que esta referencia lo comprueba
``tests/integration/test_shift_summary_task.py``.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.fleet.domain.shifts import (
    ShiftSchedule,
    ShiftScheduleVersion,
    checked_shifts,
    shift_instances,
    shift_of,
)

BOGOTA = ZoneInfo("America/Bogota")
SCHEDULE = ShiftSchedule(
    checked_shifts((("T1", "06:00", "14:00"), ("T2", "14:00", "22:00"), ("T3", "22:00", "06:00")))
)
START = datetime(2026, 12, 14, 6, 0, tzinfo=BOGOTA).astimezone(UTC)
"""Inicio del T1 del 14-12: las ventanas generadas empiezan aquí."""
VERSION = ShiftScheduleVersion(
    plant_id=uuid.UUID(int=1),
    version=1,
    schedule=SCHEDULE,
    effective_from=START - timedelta(days=30),
    set_by=uuid.UUID(int=2),
    reason_es="Horario sintético de la planta",
    created_at=START - timedelta(days=30),
)

_minutes = st.lists(
    st.tuples(
        st.integers(0, 2),  # zona
        st.integers(0, 4 * 24 * 60 - 1),  # minuto desde START (cuatro días operativos)
        st.integers(0, 60_000),  # running_ms
        st.integers(0, 60_000),  # presence_ms
    ),
    max_size=60,
    unique_by=lambda item: (item[0], item[1]),
)


@given(minutes=_minutes)
def test_p_turno_suma_minutos(minutes: list[tuple[int, int, int, int]]) -> None:
    by_shift: dict[tuple[int, date, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    for zone, offset, running, presence in minutes:
        instant = START + timedelta(minutes=offset)
        shift, shift_date = shift_of(SCHEDULE, instant, BOGOTA)
        start, end = shift.bounds(shift_date, BOGOTA)
        assert start <= instant < end
        assert start.astimezone(BOGOTA).date() == shift_date
        totals = by_shift[(zone, shift_date, shift.code)]
        totals[0] += running
        totals[1] += presence
        totals[2] += 1
    instances = shift_instances((VERSION,), BOGOTA, START, START + timedelta(days=4))
    assert len(instances) == 12
    for instance in instances:
        for zone in range(3):
            inside = [
                (running, presence)
                for z, offset, running, presence in minutes
                if z == zone and instance.start <= START + timedelta(minutes=offset) < instance.end
            ]
            expected = [sum(r for r, _ in inside), sum(p for _, p in inside), len(inside)]
            key = (zone, instance.shift_date, instance.shift.code)
            assert by_shift.get(key, [0, 0, 0]) == expected, key
    # La suma de los turnos de una fecha es la del día operativo (de 06:00 a 06:00).
    for zone in range(3):
        for day in range(4):
            shift_date = START.astimezone(BOGOTA).date() + timedelta(days=day)
            per_shift = sum(
                totals[0]
                for (z, d, _code), totals in by_shift.items()
                if z == zone and d == shift_date
            )
            per_day = sum(
                running
                for z, offset, running, _ in minutes
                if z == zone and day * 24 * 60 <= offset < (day + 1) * 24 * 60
            )
            assert per_shift == per_day, (zone, shift_date)
