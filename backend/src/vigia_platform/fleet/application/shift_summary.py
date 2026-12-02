"""Horario de turnos por planta y resumen por turno (TASK-618; V3.3, V3.9; BR-LAZ-06, 122).

**Horario** (``ShiftScheduleService``, rutas ``GET`` y ``PUT /plants/{plant_id}/shift-schedule``):

- ``schedule``: la versión vigente ahora y, si la hay, la siguiente ya guardada que aún no rige;
  sin versiones, ``configured = false`` (la lectura dice «turnos sin configurar»; nunca se inventa
  un turno). ``hierarchy.read`` sobre la planta.
- ``set_schedule``: versión nueva con los turnos validados (``fleet.domain.shifts``), los umbrales
  de las alarmas de señales, ``effective_from`` (un límite entre el horario vigente y el nuevo,
  ``check_transition``; por omisión, el próximo; nunca antes de ahora ni de la
  versión anterior) y ``reason_es`` de 10 a 500 que pasa la política de texto libre; en la misma
  transacción, ``plant_shift_schedule_set`` en la cadena de la planta. ``organization.settings``
  sobre la planta, como la configuración del lazo.
- Planta inexistente, de otra organización o fuera del alcance: ``ResourceNotFound``. Bajo
  concesión del proveedor, denegado como la configuración del lazo (``authorization_denied`` y
  ``ResourceNotFound``): el horario es de la operación de la planta, no de la puesta en marcha.

**Tarea ``summarize_zone_shifts``** (``ShiftSummarizer``; cada 15 min, por organización): por
planta con horario, recalcula el turno en curso y los cerrados de las últimas 48 h
(``shift_instances``, cada uno con el horario vigente **en su inicio**) desde los minutos, con la
escritura idempotente de ``PostgresZoneShiftStore.summarize``. Un solo reloj inyectado.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import text

from vigia_platform.fleet.adapters.postgres.zone_shift_store import (
    PostgresZoneShiftStore,
    shifts_document,
)
from vigia_platform.fleet.domain.shifts import (
    ShiftSchedule,
    ShiftScheduleInvalid,
    ShiftScheduleVersion,
    check_transition,
    checked_shifts,
    next_transition,
    shift_instances,
    version_at,
)
from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import (
    EscritorExpediente,
    LedgerDatabase,
    Receipt,
)
from vigia_platform.ledger.free_text import FreeTextField, FreeTextPolicyRegistry, FreeTextRejected
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.outbox.registries import PeriodicTask, PeriodicTaskRegistry, Schedule
from vigia_platform.shared.signing.keys import format_timestamp, to_millisecond

__all__ = [
    "SUMMARIZE_ZONE_SHIFTS",
    "SUMMARIZE_ZONE_SHIFTS_SCHEDULE",
    "SUMMARY_WINDOW",
    "PlantShiftView",
    "ScheduleRequest",
    "ShiftScheduleService",
    "ShiftSummarizer",
    "register_summarize_zone_shifts",
]

SUMMARIZE_ZONE_SHIFTS: Final = "summarize_zone_shifts"
SUMMARIZE_ZONE_SHIFTS_SCHEDULE: Final = Schedule.every(900)
"""Cada 15 min (TASK-618): el turno en curso se ve en la consola con un cuarto de hora de
retraso como máximo."""
SUMMARY_WINDOW: Final = timedelta(hours=48)
"""Turnos cerrados que se recalculan: los de las últimas 48 h (minutos que llegan tarde)."""
REASON: Final = FreeTextField("plant_shift_schedule_set", "/reason_es", 10, 500)
"""``reason_es`` del registro: los límites de su esquema."""
_TICK: Final = timedelta(milliseconds=1)
"""La resolución de ``effective_from`` (al milisegundo)."""

_PLANT_TIMEZONE: Final = text(
    "SELECT timezone FROM identity.plant"
    " WHERE organization_id = :organization_id AND plant_id = :plant_id"
)


@dataclass(frozen=True, slots=True)
class ScheduleRequest:
    """Lo que pide ``PUT /plants/{plant_id}/shift-schedule``."""

    shifts: tuple[tuple[object, object, object], ...]
    reason_es: object
    signal_stuck_hours: int = 24
    signal_invalid_percent: int = 5
    effective_from: datetime | None = None


@dataclass(frozen=True, slots=True)
class PlantShiftView:
    """El horario de la planta: la versión vigente y la siguiente que aún no rige."""

    plant_id: uuid.UUID
    timezone: str
    current: ShiftScheduleVersion | None
    pending: ShiftScheduleVersion | None

    @property
    def configured(self) -> bool:
        return self.current is not None or self.pending is not None


@repository
class ShiftScheduleService:
    """``GET`` y ``PUT /plants/{plant_id}/shift-schedule``."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        writer: EscritorExpediente,
        authorizer: Authorizer,
        free_text: FreeTextPolicyRegistry,
        clock: Clock,
        store: PostgresZoneShiftStore | None = None,
    ) -> None:
        self._database = database
        self._writer = writer
        self._authorizer = authorizer
        self._free_text = free_text
        self._clock = clock
        self._store = store or PostgresZoneShiftStore()

    def __repr__(self) -> str:
        return "ShiftScheduleService()"

    async def _plant(
        self, context: ScopeContext, plant_id: uuid.UUID, key: PermissionKey
    ) -> tuple[ScopeContext, str]:
        """El contexto autorizado sobre la planta y su zona horaria; bajo concesión, denegado."""
        rows = await self._database.read(
            context,
            _PLANT_TIMEZONE,
            {"organization_id": context.organization_id, "plant_id": plant_id},
        )
        if not rows:
            raise ResourceNotFound()
        resource = Resource.plant(context.organization_id, plant_id)
        authorized = await self._authorizer.authorize(context, key, resource)
        if authorized.concession_id is not None:
            await self._authorizer.deny(authorized, key, resource)
        return authorized, str(rows[0].timezone)

    def _view(
        self, plant_id: uuid.UUID, timezone: str, versions: Sequence[ShiftScheduleVersion]
    ) -> PlantShiftView:
        now = self._clock.now()
        current = version_at(versions, now)
        later = [version for version in versions if version.effective_from > now]
        pending = max(later, key=lambda version: version.version, default=None)
        return PlantShiftView(plant_id, timezone, current, pending)

    async def schedule(self, context: ScopeContext, plant_id: uuid.UUID) -> PlantShiftView:
        authorized, timezone = await self._plant(context, plant_id, PermissionKey.HIERARCHY_READ)
        async with self._database.transaction(authorized) as transaction:
            versions = await self._store.versions(transaction, plant_id)
        return self._view(plant_id, timezone, versions)

    async def set_schedule(
        self, context: ScopeContext, plant_id: uuid.UUID, request: ScheduleRequest
    ) -> PlantShiftView:
        authorized, timezone = await self._plant(
            context, plant_id, PermissionKey.ORGANIZATION_SETTINGS
        )
        shifts = checked_shifts(request.shifts)
        reason = self._reason(request.reason_es)
        now = to_millisecond(self._clock.now())
        requested = request.effective_from
        if requested is not None and (requested.tzinfo is None or requested < now):
            raise ShiftScheduleInvalid("/effective_from")
        schedule = ShiftSchedule(shifts, request.signal_stuck_hours, request.signal_invalid_percent)
        zone = ZoneInfo(timezone)
        writer_context = with_unit(authorized, ActorUnit.U03)
        async with self._database.transaction(writer_context) as transaction:
            await self._store.lock_plant(transaction, plant_id)
            versions = await self._store.versions(transaction, plant_id)
            last = versions[-1] if versions else None
            if requested is None:
                # Por omisión, el próximo límite después de la última versión (nunca «ahora» en
                # mitad de un turno).
                start = now if last is None else max(now, last.effective_from + _TICK)
                previous = None if last is None else last.schedule
                effective_from = next_transition(previous, schedule, start, zone)
            else:
                effective_from = to_millisecond(requested)
                if last is not None and effective_from < last.effective_from:
                    raise ShiftScheduleInvalid("/effective_from")
                # El límite es con el horario que rige justo antes; si la nueva sustituye a una
                # versión futura con la misma vigencia, con el anterior a esa.
                before = version_at(versions, effective_from - _TICK)
                previous = None if before is None else before.schedule
                check_transition(previous, schedule, effective_from, zone)
            version = ShiftScheduleVersion(
                plant_id=plant_id,
                version=1 if last is None else last.version + 1,
                schedule=schedule,
                effective_from=effective_from,
                set_by=writer_context.actor.id,
                reason_es=reason,
                created_at=now,
            )
            await self._store.append(transaction, version)
            await self._record(writer_context, transaction, version)
            versions = (*versions, version)
        return self._view(plant_id, timezone, versions)

    def _reason(self, value: object) -> str:
        if not isinstance(value, str):
            raise ShiftScheduleInvalid("/reason_es")
        try:
            return self._free_text.apply(value, REASON)
        except FreeTextRejected:
            raise ShiftScheduleInvalid("/reason_es") from None

    async def _record(
        self, context: ScopeContext, transaction: Transaction, version: ShiftScheduleVersion
    ) -> None:
        schedule = version.schedule
        result = await self._writer.write(
            context,
            "plant_shift_schedule_set",
            {
                "plant_id": str(version.plant_id),
                "version": version.version,
                "shifts": shifts_document(schedule.shifts),
                "signal_stuck_hours": schedule.signal_stuck_hours,
                "signal_invalid_percent": schedule.signal_invalid_percent,
                "effective_from": format_timestamp(version.effective_from),
                "set_by": str(version.set_by),
                "reason_es": version.reason_es,
            },
            transaction=transaction,
        )
        if not isinstance(result, Receipt):
            # El contenido lo compone el servicio: un rechazo es un defecto y revierte todo.
            raise RuntimeError(f"plant_shift_schedule_set rechazado: {result!r}")


@dataclass(frozen=True, slots=True)
class SummaryReport:
    """Cuántos turnos recalculó una ejecución en una organización."""

    shifts: int = 0


@repository
class ShiftSummarizer:
    """El manejador de ``summarize_zone_shifts`` para la transacción de una organización."""

    def __init__(
        self,
        *,
        clock: Clock,
        store: PostgresZoneShiftStore | None = None,
        window: timedelta = SUMMARY_WINDOW,
    ) -> None:
        self._clock = clock
        self._store = store or PostgresZoneShiftStore()
        self._window = window

    def __repr__(self) -> str:
        return "ShiftSummarizer()"

    async def summarize(self, transaction: Transaction) -> SummaryReport:
        """Una pasada sobre la organización de ``transaction``."""
        now = self._clock.now()
        report = SummaryReport()
        for plant in await self._store.organization_schedules(transaction):
            zone = ZoneInfo(plant.timezone)
            for instance in shift_instances(plant.versions, zone, now - self._window, now):
                await self._store.summarize(transaction, plant.plant_id, instance, now)
                report = replace(report, shifts=report.shifts + 1)
        return report


def register_summarize_zone_shifts(
    registry: PeriodicTaskRegistry, summarizer: ShiftSummarizer
) -> PeriodicTask:
    """Registra ``summarize_zone_shifts`` cada 15 min, por organización (lo llama la raíz)."""

    async def handler(transaction: Transaction) -> None:
        await summarizer.summarize(transaction)

    return registry.register(
        SUMMARIZE_ZONE_SHIFTS, SUMMARIZE_ZONE_SHIFTS_SCHEDULE, handler, unit=ActorUnit.U03
    )
