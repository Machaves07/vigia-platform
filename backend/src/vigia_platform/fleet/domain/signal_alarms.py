"""Alarmas de una señal: «señal sin cambios» y salud de la señal (TASK-629; V3.3; BR-BOR-12).

El diseño «1 = estado seguro» tiene una trampa: un cable cortado lee 0, igual que una puerta
abierta, y un puente lee 1 siempre. Si una señal vigilada no cambia en N horas mientras la máquina
para y arranca, se avisa (posible sensor o cable en falla). Y si una señal pasa demasiado tiempo
sin dato válido en un turno, se avisa de su salud. Módulo puro: decide con lo que ya se agregó
de los minutos (``fleet.zone_minute`` y ``fleet.zone_minute_signal``); sin base y sin leer la hora
del sistema.

**Señales vigiladas** (``watched``): las de rol ``guard`` y ``auxiliary`` del catálogo vigente de la
zona (P1, el jumbo, P2 a P4 y la grúa en el de salida), nunca las de ``energy`` ni
``start_command``. Una señal declarada **sin dato** (``no_data``) no se vigila: el nodo no la lee y
la sabe inválida a propósito (BR-BOR-12); avisar de ella sería ruido permanente.

**Sin cambios** (``stuck_verdict``, ventana de ``signal_stuck_hours`` hacia atrás desde ahora):

- con algún cambio (``changes > 0``) en la ventana: ``CHANGING``, la alarma abierta se cierra (el
  primer minuto con un cambio basta);
- sin cobertura del 80 % de la ventana (minutos recibidos de la señal): ``UNDETERMINED``. Las
  horas sin minutos no cuentan como «sin cambios»;
- sin al menos un **arranque** y una **parada** de la máquina (``running_ms`` de 0 a más de 0 y al
  revés entre minutos recibidos consecutivos): ``UNDETERMINED``, no hay con qué comparar (la
  máquina parada o andando todo el tiempo no dice nada del sensor);
- con el último valor ``unknown``: ``UNDETERMINED`` (eso es salud, no una señal pegada);
- si no: ``STUCK``, pegada en el último valor (``asserted`` o ``deasserted``).

**Salud** (``health_verdict``, el último turno **cerrado** del horario de la planta):
``invalid_ms`` de la señal sobre el tiempo recibido (minutos recibidos de la señal por 60 000 ms):
más de ``signal_invalid_percent`` → ``UNHEALTHY``; igual o menos → ``HEALTHY`` (la alarma abierta
se cierra con un turno sano); sin minutos en el turno → ``UNDETERMINED`` (el silencio del nodo es
de ``node_mute``).

``decide`` cruza el veredicto con la alarma abierta: abre solo si no hay una abierta, cierra solo
si la hay; ``UNDETERMINED`` no cambia nada. Sin datos de personas: la alarma es de una señal de una
zona.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.fleet.domain.shifts import (
    DEFAULT_SIGNAL_INVALID_PERCENT,
    DEFAULT_SIGNAL_STUCK_HOURS,
    ShiftInstance,
    ShiftScheduleVersion,
    shift_instances,
    version_at,
)

__all__ = [
    "LAST_SHIFT_LOOKBACK",
    "MINUTE_MS",
    "MIN_COVERAGE_PERCENT",
    "WATCHED_ROLES",
    "HealthVerdict",
    "ShiftHealth",
    "SignalAction",
    "StuckVerdict",
    "StuckWindow",
    "decide",
    "health_verdict",
    "invalid_percent_at",
    "last_closed_shift",
    "stuck_hours_at",
    "stuck_verdict",
    "watched",
]

WATCHED_ROLES: Final = frozenset({"guard", "auxiliary"})
"""Roles vigilados por defecto: las puertas y las auxiliares (nunca ``energy``)."""
MIN_COVERAGE_PERCENT: Final = 80
"""Cobertura mínima de la ventana para evaluar «sin cambios» (criterio de TASK-629)."""
MINUTE_MS: Final = 60_000
LAST_SHIFT_LOOKBACK: Final = timedelta(hours=48)
"""Hasta dónde se busca el último turno cerrado: un turno dura como mucho 16 h."""
_STUCK_VALUES: Final = frozenset({"asserted", "deasserted"})


def watched(role: object, *, no_data: object = None) -> bool:
    """¿Se vigila una señal del catálogo? Rol ``guard`` o ``auxiliary`` y con dato."""
    return role in WATCHED_ROLES and no_data is not True


class StuckVerdict(enum.StrEnum):
    STUCK = "stuck"
    CHANGING = "changing"
    UNDETERMINED = "undetermined"


class HealthVerdict(enum.StrEnum):
    UNHEALTHY = "unhealthy"
    HEALTHY = "healthy"
    UNDETERMINED = "undetermined"


class SignalAction(enum.StrEnum):
    RAISE = "raise"
    CLEAR = "clear"


@dataclass(frozen=True, slots=True, kw_only=True)
class StuckWindow:
    """Lo agregado de una señal de una zona en la ventana ``[start, end)``."""

    plant_id: uuid.UUID
    zone_id: uuid.UUID
    signal_code: str
    node_id: uuid.UUID
    """El nodo del último minuto recibido de la señal."""
    start: datetime
    end: datetime
    minutes_received: int
    changes: int
    machine_starts: int
    """Minutos con ``running_ms > 0`` tras uno recibido con ``running_ms = 0``."""
    machine_stops: int
    """Minutos con ``running_ms = 0`` tras uno recibido con ``running_ms > 0``."""
    last_value: str
    first_minute: datetime
    """El primer minuto recibido de la señal en la ventana: «pegada al menos desde»."""
    first_change: datetime | None
    """El primer minuto con un cambio en la ventana (``since`` del cierre)."""

    @property
    def minutes_expected(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def stuck_verdict(window: StuckWindow) -> StuckVerdict:
    """¿La señal está pegada en la ventana? (ver el docstring del módulo)."""
    if window.changes > 0:
        return StuckVerdict.CHANGING
    if window.minutes_received * 100 < MIN_COVERAGE_PERCENT * window.minutes_expected:
        return StuckVerdict.UNDETERMINED
    if window.machine_starts < 1 or window.machine_stops < 1:
        return StuckVerdict.UNDETERMINED
    if window.last_value not in _STUCK_VALUES:
        return StuckVerdict.UNDETERMINED
    return StuckVerdict.STUCK


@dataclass(frozen=True, slots=True, kw_only=True)
class ShiftHealth:
    """Lo agregado de una señal de una zona en un turno cerrado."""

    plant_id: uuid.UUID
    zone_id: uuid.UUID
    signal_code: str
    node_id: uuid.UUID
    shift_start: datetime
    shift_end: datetime
    minutes_received: int
    invalid_ms: int

    @property
    def received_ms(self) -> int:
        return self.minutes_received * MINUTE_MS


def health_verdict(health: ShiftHealth, invalid_percent: int) -> HealthVerdict:
    """¿Pasa ``invalid_ms`` de ``invalid_percent`` del tiempo recibido en el turno?"""
    if health.received_ms <= 0:
        return HealthVerdict.UNDETERMINED
    if health.invalid_ms * 100 > invalid_percent * health.received_ms:
        return HealthVerdict.UNHEALTHY
    return HealthVerdict.HEALTHY


def decide(*, alarm_open: bool, bad: bool, good: bool) -> SignalAction | None:
    """Abre con la condición y sin alarma abierta; cierra sin la condición y con alarma abierta.
    Ni ``bad`` ni ``good`` (sin determinar): nada."""
    if bad and good:
        raise ValueError("un veredicto no es malo y bueno a la vez")
    if bad and not alarm_open:
        return SignalAction.RAISE
    if good and alarm_open:
        return SignalAction.CLEAR
    return None


def stuck_hours_at(versions: Sequence[ShiftScheduleVersion], instant: datetime) -> int:
    """``signal_stuck_hours`` del horario vigente; sin horario, 24 h por defecto."""
    version = version_at(versions, instant)
    return DEFAULT_SIGNAL_STUCK_HOURS if version is None else version.schedule.signal_stuck_hours


def invalid_percent_at(versions: Sequence[ShiftScheduleVersion], instant: datetime) -> int:
    """``signal_invalid_percent`` del horario vigente en ``instant``; sin horario, 5 %."""
    version = version_at(versions, instant)
    return (
        DEFAULT_SIGNAL_INVALID_PERCENT
        if version is None
        else version.schedule.signal_invalid_percent
    )


def last_closed_shift(
    versions: Sequence[ShiftScheduleVersion], zone: ZoneInfo, now: datetime
) -> ShiftInstance | None:
    """El último turno que ya terminó en ``now`` (``end ≤ now``); sin horario, ninguno."""
    if not versions:
        return None
    closed = [
        instance
        for instance in shift_instances(versions, zone, now - LAST_SHIFT_LOOKBACK, now)
        if instance.end <= now
    ]
    return max(closed, key=lambda instance: instance.end, default=None)
