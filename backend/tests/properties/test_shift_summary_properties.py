"""Propiedad ``p_turno_suma_minutos`` del resumen por turno (TASK-618), sin base.

Para minutos generados en varias zonas y días, con el horario de Gachancipá (06:00-14:00,
14:00-22:00 y 22:00-06:00, hora de Colombia):

- cada minuto cae en exactamente un turno, el de ``shift_of``, cuyos límites
  (``Shift.bounds`` de la fecha en que empieza) lo contienen;
- cada total del resumen (agrupado por zona, fecha y turno con ``shift_of``) es la suma exacta de
  los minutos de los límites de su turno (``shift_instances``), y la suma de los turnos de una
  fecha es la del día operativo de esa fecha (de las 06:00 a las 06:00 del día siguiente).

Y ``p_cambio_en_un_limite`` (revisión del #367): para dos horarios cualesquiera de 2 a 6 turnos
y una vigencia cualquiera de la versión 2, o ``check_transition`` la rechaza o los turnos de la
ventana (``shift_instances``) quedan encadenados sin solaparse ni dejar huecos y sin repetir
``(fecha, código)``; el próximo límite (``next_transition``), si lo hay, siempre se acepta.

Mutación ``m_turno_noche_al_dia_siguiente`` (el de la noche cuenta para el día en que acaba): la
detecta la primera comprobación. Quitar cualquiera de las condiciones de ``check_transition`` la
detecta ``p_cambio_en_un_limite``. Que la base sume igual que esta referencia lo comprueba
``tests/integration/test_shift_summary_task.py``.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.fleet.domain.shifts import (
    ShiftSchedule,
    ShiftScheduleBoundaryInvalid,
    ShiftScheduleVersion,
    check_transition,
    checked_shifts,
    next_transition,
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


_SLOTS = 48
"""Medias horas del día: la rejilla de los cortes."""
_MIN_GAP, _MAX_GAP = 2, 32
"""Un turno dura de 1 a 16 horas (``checked_shifts``)."""


@st.composite
def _schedules(draw: st.DrawFn) -> ShiftSchedule:
    """Un horario válido de 2 a 6 turnos en la rejilla de media hora, con códigos T1 a T6.

    Los turnos se **construyen** válidos: cada duración se elige entre las que aún dejan cerrar
    el día (sumar 48 medias horas) con turnos de 1 a 16 horas, y el primer corte se elige libre.
    Salen los mismos horarios que filtrando cortes al azar, sin descartar casi todos (con 5 o 6
    turnos, unos cortes al azar casi siempre dejan dos a menos de una hora y Hypothesis se rendía
    con ``FailedHealthCheck``: CI del 24-12)."""
    count = draw(st.integers(2, 6))
    gaps: list[int] = []
    for index in range(count - 1):
        left, after = _SLOTS - sum(gaps), count - 1 - index
        low = max(_MIN_GAP, left - _MAX_GAP * after)
        high = min(_MAX_GAP, left - _MIN_GAP * after)
        gaps.append(draw(st.integers(low, high)))
    gaps.append(_SLOTS - sum(gaps))
    first = draw(st.integers(0, _SLOTS - 1))
    cuts = sorted((first + sum(gaps[:index])) % _SLOTS for index in range(count))
    assert all(
        _MIN_GAP <= (cuts[(i + 1) % count] - cuts[i]) % _SLOTS <= _MAX_GAP for i in range(count)
    )
    codes = draw(st.permutations([f"T{n}" for n in range(1, 7)]))[:count]
    clock = [f"{cut // 2:02d}:{cut % 2 * 30:02d}" for cut in cuts]
    return ShiftSchedule(
        checked_shifts(tuple((codes[i], clock[i], clock[(i + 1) % count]) for i in range(count)))
    )


def _version_of(
    version: int, schedule: ShiftSchedule, effective_from: datetime
) -> ShiftScheduleVersion:
    return ShiftScheduleVersion(
        plant_id=uuid.UUID(int=1),
        version=version,
        schedule=schedule,
        effective_from=effective_from,
        set_by=uuid.UUID(int=2),
        reason_es="Horario sintético de la planta",
        created_at=effective_from,
    )


def _assert_chained(first: ShiftSchedule, second: ShiftSchedule, effective_from: datetime) -> None:
    versions = (
        _version_of(1, first, START - timedelta(days=30)),
        _version_of(2, second, effective_from),
    )
    since, until = effective_from - timedelta(days=1), effective_from + timedelta(days=1)
    instances = shift_instances(versions, BOGOTA, since, until)
    keys = [(instance.shift_date, instance.shift.code) for instance in instances]
    assert len(keys) == len(set(keys)), keys
    assert instances[0].start <= since and instances[-1].end >= until
    for previous, following in pairwise(instances):
        assert following.start == previous.end, (previous, following)
    assert {instance.schedule_version for instance in instances} == {1, 2}


@given(
    first=_schedules(),
    second=_schedules(),
    offset=st.integers(0, 2 * 48 - 1),
    seconds=st.sampled_from([0, 0, 0, 1]),
)
def test_p_cambio_en_un_limite(
    first: ShiftSchedule, second: ShiftSchedule, offset: int, seconds: int
) -> None:
    effective_from = START + timedelta(minutes=30 * offset, seconds=seconds)
    try:
        check_transition(first, second, effective_from, BOGOTA)
    except ShiftScheduleBoundaryInvalid:
        pass
    else:
        _assert_chained(first, second, effective_from)
    try:
        boundary = next_transition(first, second, effective_from, BOGOTA)
    except ShiftScheduleBoundaryInvalid:
        return
    assert boundary >= effective_from
    check_transition(first, second, boundary, BOGOTA)
    _assert_chained(first, second, boundary)
