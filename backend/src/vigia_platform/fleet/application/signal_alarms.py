"""``evaluate_signal_alarms``: «señal sin cambios» y salud de la señal (TASK-629; V3.3; BR-BOR-12).

Cada 15 min, por organización (``register_evaluate_signal_alarms``; la entrada está en
``fleet/registration.py``). Con ``now`` del ``Clock`` inyectado y en la transacción de la
organización:

1. el candado consultivo de la organización (``PostgresSignalAlarmStore.lock_organization``): dos
   ejecuciones a la vez se serializan y la segunda ve lo que abrió la primera;
2. las señales vigiladas del catálogo vigente de cada zona (``guard`` y ``auxiliary`` con dato,
   ``fleet.domain.signal_alarms.watched``), el horario de cada planta (TASK-618:
   ``signal_stuck_hours``, 24 h por defecto, y ``signal_invalid_percent``, 5 % por defecto) y las
   alarmas de señal abiertas, leídas **después** del candado;
3. por planta: la ventana de ``signal_stuck_hours`` hasta ``now`` de cada señal decide
   ``signal_stuck`` (``stuck_verdict``) y el último turno cerrado, ``signal_unhealthy``
   (``health_verdict``, con el umbral del horario vigente al inicio del turno; sin horario no hay
   turnos y no se evalúa la salud);
4. una alarma abierta de una señal que ya no se vigila (salió del catálogo, cambió de rol o se
   declaró sin dato) se cierra;
5. cierres y aperturas con el mecanismo de alarmas de flota (``fleet_alarms.clear_in`` y
   ``raise_in``): mismos eventos (``fleet_alarm_raised`` y ``fleet_alarm_cleared``), misma tabla
   particionada, misma vista en ``GET /fleet/alarms`` y mismas notificaciones (al proveedor, D-10).

``since`` de cada transición: el primer minuto recibido de la ventana al abrir ``signal_stuck``
(«pegada al menos desde») y el primer minuto con un cambio al cerrarla; el inicio del turno en
``signal_unhealthy``. Sin datos de personas ni texto libre: una alarma es de una señal de una zona.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, cast
from zoneinfo import ZoneInfo

from vigia_platform.fleet.adapters.postgres.signal_alarm_store import (
    CatalogSignal,
    PostgresSignalAlarmStore,
)
from vigia_platform.fleet.adapters.postgres.zone_shift_store import (
    PlantSchedules,
    PostgresZoneShiftStore,
)
from vigia_platform.fleet.application.fleet_alarms import (
    AlarmDependencies,
    AlarmReport,
    clear_in,
    now_of,
    raise_in,
)
from vigia_platform.fleet.domain.enums import FleetAlarmKind
from vigia_platform.fleet.domain.fleet_alarm import FleetAlarm, NewAlarm, SignalValue
from vigia_platform.fleet.domain.signal_alarms import (
    HealthVerdict,
    SignalAction,
    StuckVerdict,
    decide,
    health_verdict,
    invalid_percent_at,
    last_closed_shift,
    stuck_hours_at,
    stuck_verdict,
    watched,
)
from vigia_platform.shared.context import ActorUnit, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.outbox.registries import PeriodicTask, PeriodicTaskRegistry, Schedule

__all__ = [
    "EVALUATE_SIGNAL_ALARMS",
    "EVALUATE_SIGNAL_ALARMS_SCHEDULE",
    "SignalAlarmEvaluator",
    "register_evaluate_signal_alarms",
]

EVALUATE_SIGNAL_ALARMS: Final = "evaluate_signal_alarms"
EVALUATE_SIGNAL_ALARMS_SCHEDULE: Final = Schedule.every(900)
"""Cada 15 min (TASK-629): la ventana es de horas y el turno se resume cada 15 min (TASK-618)."""

_Key = tuple[FleetAlarmKind, uuid.UUID, str]
"""(clase, zona, código de señal): la ranura de una alarma de señal."""


@dataclass(slots=True)
class _Decisions:
    raise_: list[NewAlarm] = field(default_factory=list)
    clear: list[tuple[FleetAlarm, datetime]] = field(default_factory=list)


@repository
class SignalAlarmEvaluator:
    """El manejador de ``evaluate_signal_alarms`` para la transacción de una organización."""

    def __init__(
        self,
        deps: AlarmDependencies,
        *,
        store: PostgresSignalAlarmStore | None = None,
        schedules: PostgresZoneShiftStore | None = None,
    ) -> None:
        self._deps = deps
        self._store = store or PostgresSignalAlarmStore()
        self._schedules = schedules or PostgresZoneShiftStore()

    def __repr__(self) -> str:
        return "SignalAlarmEvaluator()"

    async def evaluate(self, transaction: Transaction) -> AlarmReport:
        """Una pasada sobre las zonas de la organización de ``transaction``."""
        deps = self._deps
        now = now_of(deps.clock)
        await self._store.lock_organization(transaction)
        signals = [
            signal
            for signal in await self._store.catalog_signals(transaction)
            if watched(signal.role, no_data=signal.no_data)
        ]
        plants = {
            plant.plant_id: plant
            for plant in await self._schedules.organization_schedules(transaction)
        }
        open_alarms: dict[_Key, FleetAlarm] = {
            (alarm.alarm_kind, cast(uuid.UUID, alarm.zone_id), cast(str, alarm.signal_code)): alarm
            for alarm in await deps.store.open_signal_alarms(transaction)
        }
        decisions = _Decisions()
        by_plant: dict[uuid.UUID, list[CatalogSignal]] = defaultdict(list)
        for signal in signals:
            by_plant[signal.plant_id].append(signal)
        for plant_id in sorted(by_plant, key=str):
            await self._plant(
                transaction,
                plant_id,
                by_plant[plant_id],
                plants.get(plant_id),
                now,
                open_alarms,
                decisions,
            )
        vigilant = {(signal.zone_id, signal.code) for signal in signals}
        for (_, zone_id, code), alarm in sorted(open_alarms.items(), key=_by_key):
            if (zone_id, code) not in vigilant:
                decisions.clear.append((alarm, now))  # ya no se vigila: se cierra una vez
        report = AlarmReport()
        report.cleared += await clear_in(deps, transaction, decisions.clear, now)
        report.raised += await raise_in(deps, transaction, decisions.raise_, now)
        return report

    async def _plant(
        self,
        transaction: Transaction,
        plant_id: uuid.UUID,
        signals: Sequence[CatalogSignal],
        plant: PlantSchedules | None,
        now: datetime,
        open_alarms: dict[_Key, FleetAlarm],
        decisions: _Decisions,
    ) -> None:
        versions = () if plant is None else plant.versions
        hours = stuck_hours_at(versions, now)
        for window in await self._store.stuck_windows(
            transaction, plant_id, signals, start=now - timedelta(hours=hours), end=now
        ):
            key = (FleetAlarmKind.SIGNAL_STUCK, window.zone_id, window.signal_code)
            verdict = stuck_verdict(window)
            current = open_alarms.get(key)
            action = decide(
                alarm_open=current is not None,
                bad=verdict is StuckVerdict.STUCK,
                good=verdict is StuckVerdict.CHANGING,
            )
            if action is SignalAction.RAISE:
                decisions.raise_.append(
                    NewAlarm(
                        alarm_kind=FleetAlarmKind.SIGNAL_STUCK,
                        plant_id=plant_id,
                        node_id=window.node_id,
                        since=window.first_minute,
                        zone_id=window.zone_id,
                        signal_code=window.signal_code,
                        signal_value=cast(SignalValue, window.last_value),
                    )
                )
            elif action is SignalAction.CLEAR and current is not None:
                decisions.clear.append((current, window.first_change or now))
        if plant is None:
            return  # sin horario no hay turnos: la salud no se evalúa
        shift = last_closed_shift(versions, ZoneInfo(plant.timezone), now)
        if shift is None:
            return
        percent = invalid_percent_at(versions, shift.start)
        for health in await self._store.shift_health(
            transaction, plant_id, signals, start=shift.start, end=shift.end
        ):
            key = (FleetAlarmKind.SIGNAL_UNHEALTHY, health.zone_id, health.signal_code)
            health_state = health_verdict(health, percent)
            current = open_alarms.get(key)
            action = decide(
                alarm_open=current is not None,
                bad=health_state is HealthVerdict.UNHEALTHY,
                good=health_state is HealthVerdict.HEALTHY,
            )
            if action is SignalAction.RAISE:
                decisions.raise_.append(
                    NewAlarm(
                        alarm_kind=FleetAlarmKind.SIGNAL_UNHEALTHY,
                        plant_id=plant_id,
                        node_id=health.node_id,
                        since=shift.start,
                        zone_id=health.zone_id,
                        signal_code=health.signal_code,
                    )
                )
            elif action is SignalAction.CLEAR and current is not None:
                decisions.clear.append((current, shift.start))


def _by_key(item: tuple[_Key, FleetAlarm]) -> tuple[str, str, str]:
    (kind, zone_id, code), _ = item
    return str(zone_id), code, kind.value


def register_evaluate_signal_alarms(
    registry: PeriodicTaskRegistry, evaluator: SignalAlarmEvaluator
) -> PeriodicTask:
    """Registra ``evaluate_signal_alarms`` cada 15 min, por organización (TASK-629)."""

    async def handler(transaction: Transaction) -> None:
        await evaluator.evaluate(transaction)

    return registry.register(
        EVALUATE_SIGNAL_ALARMS, EVALUATE_SIGNAL_ALARMS_SCHEDULE, handler, unit=ActorUnit.U03
    )
