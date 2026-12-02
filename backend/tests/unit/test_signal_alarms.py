"""Decisión pura de las alarmas de una señal (TASK-629; V3.3; BR-BOR-12).

- **Vigiladas**: ``guard`` y ``auxiliary`` con dato; nunca ``energy`` ni ``start_command`` ni una
  señal ``no_data``.
- **Sin cambios**: pegada con cobertura del 80 % y la máquina en ciclo; un cambio la da por
  ``CHANGING``; sin arranque **o** sin parada, sin determinar. Mutación ``m_sin_exigir_ciclo``
  (abrir sin arranque ni parada): la detectan ``test_without_a_machine_cycle_nothing_is_decided``
  y la prueba de integración con la máquina parada 24 h.
- **Cobertura**: por debajo del 80 % de la ventana, sin determinar (las horas sin minutos no
  cuentan como «sin cambios»); justo en el 80 %, se evalúa.
- **Salud**: 8 % sin dato con umbral del 5 %, ``UNHEALTHY``; 5 % exacto, ``HEALTHY``; sin minutos,
  sin determinar.
- ``decide``: abre solo sin alarma abierta y cierra solo con ella.
- Umbrales del horario vigente (24 h y 5 % sin horario) y el último turno cerrado, con el de noche.

Solo datos generados.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.fleet.domain.enums import FleetAlarmKind
from vigia_platform.fleet.domain.fleet_alarm import (
    FleetAlarm,
    NewAlarm,
    cleared_payload,
    raised_payload,
)
from vigia_platform.fleet.domain.shifts import Shift, ShiftSchedule, ShiftScheduleVersion
from vigia_platform.fleet.domain.signal_alarms import (
    MIN_COVERAGE_PERCENT,
    HealthVerdict,
    ShiftHealth,
    SignalAction,
    StuckVerdict,
    StuckWindow,
    decide,
    health_verdict,
    invalid_percent_at,
    last_closed_shift,
    stuck_hours_at,
    stuck_verdict,
    watched,
)
from vigia_platform.fleet.events import FleetAlarmCleared, FleetAlarmRaised

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
BOGOTA = ZoneInfo("America/Bogota")
PLANT = uuid.UUID("00000000-0000-4000-8000-000000000629")
ZONE = uuid.UUID("00000000-0000-4000-8000-000000000630")
NODE = uuid.UUID("00000000-0000-4000-8000-000000000631")


def _window(**changes: object) -> StuckWindow:
    """24 h de P1 pegada en 0 (``deasserted``), con cobertura completa y la máquina en ciclo."""
    base = StuckWindow(
        plant_id=PLANT,
        zone_id=ZONE,
        signal_code="P1",
        node_id=NODE,
        start=NOW - timedelta(hours=24),
        end=NOW,
        minutes_received=1440,
        changes=0,
        machine_starts=3,
        machine_stops=3,
        last_value="deasserted",
        first_minute=NOW - timedelta(hours=24),
        first_change=None,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _health(minutes: int, invalid_ms: int) -> ShiftHealth:
    return ShiftHealth(
        plant_id=PLANT,
        zone_id=ZONE,
        signal_code="JUMBO",
        node_id=NODE,
        shift_start=NOW - timedelta(hours=8),
        shift_end=NOW,
        minutes_received=minutes,
        invalid_ms=invalid_ms,
    )


def _version(
    version: int, effective_from: datetime, hours: int, percent: int
) -> ShiftScheduleVersion:
    return ShiftScheduleVersion(
        plant_id=PLANT,
        version=version,
        schedule=ShiftSchedule(
            (
                Shift("T1", time(6), time(14)),
                Shift("T2", time(14), time(22)),
                Shift("T3", time(22), time(6)),
            ),
            hours,
            percent,
        ),
        effective_from=effective_from,
        set_by=uuid.uuid4(),
        reason_es="Horario sintético de la planta",
        created_at=effective_from,
    )


# --- Vigiladas ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "no_data", "expected"),
    [
        ("guard", None, True),
        ("auxiliary", None, True),
        ("energy", None, False),
        ("start_command", None, False),
        ("guard", True, False),
        ("auxiliary", True, False),
        ("guard", False, True),
        (None, None, False),
    ],
)
def test_only_guard_and_auxiliary_signals_with_data_are_watched(
    role: object, no_data: object, expected: bool
) -> None:
    assert watched(role, no_data=no_data) is expected


# --- Sin cambios ---------------------------------------------------------------------------------


def test_stuck_with_the_machine_cycling() -> None:
    assert stuck_verdict(_window()) is StuckVerdict.STUCK
    assert stuck_verdict(_window(last_value="asserted")) is StuckVerdict.STUCK


@pytest.mark.parametrize(
    ("starts", "stops"), [(0, 0), (1, 0), (0, 1)], ids=["parada", "solo-arranca", "solo-para"]
)
def test_without_a_machine_cycle_nothing_is_decided(starts: int, stops: int) -> None:
    """Mutación ``m_sin_exigir_ciclo``: sin arranque y parada no hay con qué comparar."""
    window = _window(machine_starts=starts, machine_stops=stops)
    assert stuck_verdict(window) is StuckVerdict.UNDETERMINED


def test_any_change_clears_even_without_coverage_or_cycle() -> None:
    window = _window(
        changes=1,
        first_change=NOW - timedelta(minutes=1),
        minutes_received=1,
        machine_starts=0,
        machine_stops=0,
    )
    assert stuck_verdict(window) is StuckVerdict.CHANGING


def test_coverage_below_80_percent_is_not_evaluated() -> None:
    needed = MIN_COVERAGE_PERCENT * 1440 // 100  # 1 152 de 1 440 minutos
    assert stuck_verdict(_window(minutes_received=needed)) is StuckVerdict.STUCK
    assert stuck_verdict(_window(minutes_received=needed - 1)) is StuckVerdict.UNDETERMINED
    assert stuck_verdict(_window(minutes_received=0)) is StuckVerdict.UNDETERMINED


def test_a_signal_without_valid_value_is_not_stuck() -> None:
    assert stuck_verdict(_window(last_value="unknown")) is StuckVerdict.UNDETERMINED


@given(
    minutes=st.integers(0, 1440),
    changes=st.integers(0, 5),
    starts=st.integers(0, 3),
    stops=st.integers(0, 3),
    value=st.sampled_from(["asserted", "deasserted", "unknown"]),
)
def test_property_stuck_only_with_coverage_cycle_no_change_and_valid_value(
    minutes: int, changes: int, starts: int, stops: int, value: str
) -> None:
    window = _window(
        minutes_received=minutes,
        changes=changes,
        machine_starts=starts,
        machine_stops=stops,
        last_value=value,
    )
    expected_stuck = (
        changes == 0
        and minutes * 100 >= MIN_COVERAGE_PERCENT * 1440
        and starts >= 1
        and stops >= 1
        and value != "unknown"
    )
    verdict = stuck_verdict(window)
    assert (verdict is StuckVerdict.STUCK) is expected_stuck
    assert (verdict is StuckVerdict.CHANGING) is (changes > 0)


# --- Salud ---------------------------------------------------------------------------------------


def test_health_over_the_threshold_is_unhealthy() -> None:
    minutes = 480
    eight_percent = minutes * 60_000 * 8 // 100
    five_percent = minutes * 60_000 * 5 // 100
    assert health_verdict(_health(minutes, eight_percent), 5) is HealthVerdict.UNHEALTHY
    assert health_verdict(_health(minutes, five_percent), 5) is HealthVerdict.HEALTHY
    assert health_verdict(_health(minutes, five_percent + 1), 5) is HealthVerdict.UNHEALTHY
    assert health_verdict(_health(minutes, 0), 5) is HealthVerdict.HEALTHY
    assert health_verdict(_health(0, 0), 5) is HealthVerdict.UNDETERMINED


def test_health_is_measured_on_received_time_not_on_the_shift() -> None:
    # 100 minutos recibidos de 480, 8 de ellos sin dato: 8 % del tiempo recibido.
    assert health_verdict(_health(100, 8 * 60_000), 5) is HealthVerdict.UNHEALTHY


# --- Decisión ------------------------------------------------------------------------------------


def test_decide_raises_once_and_clears_once() -> None:
    assert decide(alarm_open=False, bad=True, good=False) is SignalAction.RAISE
    assert decide(alarm_open=True, bad=True, good=False) is None
    assert decide(alarm_open=True, bad=False, good=True) is SignalAction.CLEAR
    assert decide(alarm_open=False, bad=False, good=True) is None
    assert decide(alarm_open=True, bad=False, good=False) is None
    assert decide(alarm_open=False, bad=False, good=False) is None
    with pytest.raises(ValueError, match="a la vez"):
        decide(alarm_open=False, bad=True, good=True)


# --- Horario -------------------------------------------------------------------------------------


def test_thresholds_come_from_the_schedule_in_force_or_the_defaults() -> None:
    assert stuck_hours_at((), NOW) == 24
    assert invalid_percent_at((), NOW) == 5
    versions = (
        _version(1, NOW - timedelta(days=10), 24, 5),
        _version(2, NOW - timedelta(days=1), 36, 8),
    )
    assert stuck_hours_at(versions, NOW) == 36
    assert invalid_percent_at(versions, NOW) == 8
    assert invalid_percent_at(versions, NOW - timedelta(days=2)) == 5


def test_the_last_closed_shift_includes_the_night_one() -> None:
    versions = (_version(1, NOW - timedelta(days=10), 24, 5),)
    # 07:00 de Bogotá: el último cerrado es el de noche (22:00-06:00).
    at = datetime(2026, 12, 16, 7, 0, tzinfo=BOGOTA)
    shift = last_closed_shift(versions, BOGOTA, at)
    assert shift is not None
    assert shift.shift.code == "T3"
    assert shift.start == datetime(2026, 12, 15, 22, 0, tzinfo=BOGOTA)
    assert shift.end == datetime(2026, 12, 16, 6, 0, tzinfo=BOGOTA)
    # Justo al terminar T1, T1 ya está cerrado.
    closing = datetime(2026, 12, 16, 14, 0, tzinfo=BOGOTA)
    shift = last_closed_shift(versions, BOGOTA, closing)
    assert shift is not None and shift.shift.code == "T1"
    assert last_closed_shift((), BOGOTA, at) is None


# --- La alarma y sus cargas ----------------------------------------------------------------------


def _alarm(kind: FleetAlarmKind, **changes: object) -> FleetAlarm:
    fields: dict[str, object] = {
        "alarm_id": uuid.uuid4(),
        "organization_id": uuid.uuid4(),
        "plant_id": PLANT,
        "alarm_kind": kind,
        "node_id": NODE,
        "zone_id": ZONE,
        "raised_at": NOW,
        "cleared_at": None,
        "raised_event_id": uuid.uuid4(),
        "cleared_event_id": None,
        "signal_code": "P1",
        **changes,
    }
    return FleetAlarm(**fields)  # type: ignore[arg-type]


def test_a_signal_alarm_carries_zone_and_signal_and_only_it() -> None:
    for kind in (FleetAlarmKind.SIGNAL_STUCK, FleetAlarmKind.SIGNAL_UNHEALTHY):
        assert _alarm(kind).signal_code == "P1"
        with pytest.raises(ValueError, match="zona y código"):
            _alarm(kind, zone_id=None)
        with pytest.raises(ValueError, match="zona y código"):
            _alarm(kind, signal_code=None)
    with pytest.raises(ValueError, match="código de señal"):
        _alarm(FleetAlarmKind.NODE_MUTE, zone_id=None)
    with pytest.raises(ValueError, match="signal_value"):
        NewAlarm(
            alarm_kind=FleetAlarmKind.SIGNAL_UNHEALTHY,
            plant_id=PLANT,
            node_id=NODE,
            since=NOW,
            zone_id=ZONE,
            signal_code="P1",
            signal_value="deasserted",
        )
    with pytest.raises(ValueError, match="signal_value"):
        NewAlarm(
            alarm_kind=FleetAlarmKind.SIGNAL_STUCK,
            plant_id=PLANT,
            node_id=NODE,
            since=NOW,
            zone_id=ZONE,
            signal_code="P1",
        )


def test_the_payloads_of_a_stuck_signal_validate_and_carry_no_free_text() -> None:
    alarm = _alarm(FleetAlarmKind.SIGNAL_STUCK)
    raised = raised_payload(
        alarm_id=alarm.alarm_id,
        kind=alarm.alarm_kind,
        node_id=alarm.node_id,
        zone_id=alarm.zone_id,
        since=NOW - timedelta(hours=24),
        signal_code="P1",
        signal_value="deasserted",
    )
    assert set(raised) == {
        "alarm_id",
        "alarm_kind",
        "node_id",
        "zone_id",
        "since",
        "signal_code",
        "signal_value",
    }
    FleetAlarmRaised.model_validate_json(json.dumps(raised), strict=True)
    cleared = cleared_payload(alarm, since=NOW, cleared_at=NOW + timedelta(minutes=15))
    assert cleared["signal_code"] == "P1" and "signal_value" not in cleared
    FleetAlarmCleared.model_validate_json(json.dumps(cleared), strict=True)
