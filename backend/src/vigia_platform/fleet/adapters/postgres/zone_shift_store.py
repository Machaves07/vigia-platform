"""Horario de turnos y resumen por turno sobre PostgreSQL (TASK-618; gob_0049 y gob_0051).

- **Horario** (``fleet.plant_shift_schedule``, solo anexar): ``versions`` lee las versiones de
  una planta (o de toda la organización del contexto, con su zona horaria) y ``append`` guarda la
  siguiente con el candado consultivo de la planta tomado (``lock_plant``): dos ``PUT`` a la vez
  dejan las versiones 1 y 2, nunca dos 1.
- **Resumen** (``fleet.zone_shift_summary``, ``zone_shift_signal`` y ``zone_shift_condition``):
  ``summarize`` **recalcula** un turno desde los minutos de TASK-617 (``fleet.zone_minute`` y sus
  señales y condiciones entre ``start`` y ``end``) con tres sentencias ``INSERT … SELECT … GROUP
  BY … ON CONFLICT DO UPDATE``: cada total es la suma de los minutos del turno, **nunca** lo
  guardado más lo nuevo, así que repetirla (o dos ejecuciones a la vez) deja las mismas filas.
  ``minutes_received`` es el número de minutos distintos recibidos (nunca se rellena);
  ``area_id`` es la del último minuto del turno (la de la zona cuando se guardó, V3.10).

No edita ``zone_minute_store.py`` (TASK-617) ni lee nombres de personas o equipos: el resumen es
de la zona y del horario (BR-LAZ-122).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.fleet.domain.shifts import (
    Shift,
    ShiftInstance,
    ShiftSchedule,
    ShiftScheduleVersion,
    parse_local_time,
)
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction

__all__ = ["PlantSchedules", "PostgresZoneShiftStore"]

_LOCK_PLANT: Final = text(
    "SELECT pg_advisory_xact_lock(hashtextextended('plant_shift_schedule|' || :plant_id, 0))"
)
_VERSIONS: Final = text(
    "SELECT plant_id, version, shifts, signal_stuck_hours, signal_invalid_percent,"
    " effective_from, set_by, reason_es, created_at FROM fleet.plant_shift_schedule"
    " WHERE organization_id = :organization_id AND plant_id = :plant_id ORDER BY version"
)
_ALL_VERSIONS: Final = text(
    "SELECT s.plant_id, s.version, s.shifts, s.signal_stuck_hours, s.signal_invalid_percent,"
    " s.effective_from, s.set_by, s.reason_es, s.created_at, p.timezone"
    " FROM fleet.plant_shift_schedule AS s JOIN identity.plant AS p"
    " ON p.organization_id = s.organization_id AND p.plant_id = s.plant_id"
    " ORDER BY s.plant_id, s.version"
)
_APPEND: Final = text(
    "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
    " signal_stuck_hours, signal_invalid_percent, effective_from, set_by, reason_es, created_at)"
    " VALUES (:organization_id, :plant_id, :version, CAST(:shifts AS jsonb), :signal_stuck_hours,"
    " :signal_invalid_percent, :effective_from, :set_by, :reason_es, :created_at)"
)
_SUMMARY: Final = text(
    "INSERT INTO fleet.zone_shift_summary (organization_id, plant_id, area_id, zone_id,"
    " shift_date, shift_code, shift_start, shift_end, schedule_version, minutes_expected,"
    " minutes_received, running_ms, presence_ms, presence_running_ms, entries, computed_at)"
    " SELECT m.organization_id, m.plant_id, (array_agg(m.area_id ORDER BY m.minute DESC))[1],"
    " m.zone_id, :shift_date, :shift_code, :shift_start, :shift_end, :schedule_version,"
    " :minutes_expected, count(DISTINCT m.minute), sum(m.running_ms), sum(m.presence_ms),"
    " sum(m.presence_running_ms), sum(m.entries), :computed_at"
    " FROM fleet.zone_minute AS m"
    " WHERE m.plant_id = :plant_id AND m.minute >= :shift_start AND m.minute < :shift_end"
    " GROUP BY m.organization_id, m.plant_id, m.zone_id"
    " ON CONFLICT (zone_id, shift_date, shift_code) DO UPDATE SET"
    " area_id = excluded.area_id, shift_start = excluded.shift_start,"
    " shift_end = excluded.shift_end, schedule_version = excluded.schedule_version,"
    " minutes_expected = excluded.minutes_expected,"
    " minutes_received = excluded.minutes_received, running_ms = excluded.running_ms,"
    " presence_ms = excluded.presence_ms, presence_running_ms = excluded.presence_running_ms,"
    " entries = excluded.entries, computed_at = excluded.computed_at"
)
_SIGNALS: Final = text(
    "INSERT INTO fleet.zone_shift_signal (organization_id, plant_id, area_id, zone_id,"
    " shift_date, shift_code, signal_id, signal_code, asserted_ms, invalid_ms, changes,"
    " asserted_running_ms, deasserts_while_running, computed_at)"
    " SELECT s.organization_id, s.plant_id, (array_agg(s.area_id ORDER BY s.minute DESC))[1],"
    " s.zone_id, :shift_date, :shift_code, s.signal_id,"
    " (array_agg(s.signal_code ORDER BY s.minute DESC))[1], sum(s.asserted_ms),"
    " sum(s.invalid_ms), sum(s.changes), sum(s.asserted_running_ms),"
    " sum(s.deasserts_while_running), :computed_at"
    " FROM fleet.zone_minute_signal AS s"
    " WHERE s.plant_id = :plant_id AND s.minute >= :shift_start AND s.minute < :shift_end"
    " GROUP BY s.organization_id, s.plant_id, s.zone_id, s.signal_id"
    " ON CONFLICT (zone_id, shift_date, shift_code, signal_id) DO UPDATE SET"
    " area_id = excluded.area_id, signal_code = excluded.signal_code,"
    " asserted_ms = excluded.asserted_ms, invalid_ms = excluded.invalid_ms,"
    " changes = excluded.changes, asserted_running_ms = excluded.asserted_running_ms,"
    " deasserts_while_running = excluded.deasserts_while_running,"
    " computed_at = excluded.computed_at"
)
_CONDITIONS: Final = text(
    "INSERT INTO fleet.zone_shift_condition (organization_id, plant_id, area_id, zone_id,"
    " shift_date, shift_code, standard_id, standard_version, true_ms, entries, computed_at)"
    " SELECT c.organization_id, c.plant_id, (array_agg(c.area_id ORDER BY c.minute DESC))[1],"
    " c.zone_id, :shift_date, :shift_code, c.standard_id, c.standard_version, sum(c.true_ms),"
    " sum(c.entries), :computed_at"
    " FROM fleet.zone_minute_condition AS c"
    " WHERE c.plant_id = :plant_id AND c.minute >= :shift_start AND c.minute < :shift_end"
    " GROUP BY c.organization_id, c.plant_id, c.zone_id, c.standard_id, c.standard_version"
    " ON CONFLICT (zone_id, shift_date, shift_code, standard_id, standard_version)"
    " DO UPDATE SET area_id = excluded.area_id, true_ms = excluded.true_ms,"
    " entries = excluded.entries, computed_at = excluded.computed_at"
)


@dataclass(frozen=True, slots=True)
class PlantSchedules:
    """Las versiones del horario de una planta y su zona horaria IANA."""

    plant_id: uuid.UUID
    timezone: str
    versions: tuple[ShiftScheduleVersion, ...]


def _version(row: Any) -> ShiftScheduleVersion:
    shifts = row.shifts if isinstance(row.shifts, list) else json.loads(row.shifts)
    return ShiftScheduleVersion(
        plant_id=uuid.UUID(str(row.plant_id)),
        version=int(row.version),
        schedule=ShiftSchedule(
            shifts=tuple(
                Shift(
                    str(item["code"]),
                    parse_local_time(item["start_local"], "/shifts"),
                    parse_local_time(item["end_local"], "/shifts"),
                )
                for item in shifts
            ),
            signal_stuck_hours=int(row.signal_stuck_hours),
            signal_invalid_percent=int(row.signal_invalid_percent),
        ),
        effective_from=row.effective_from,
        set_by=uuid.UUID(str(row.set_by)),
        reason_es=str(row.reason_es),
        created_at=row.created_at,
    )


def shifts_document(shifts: Sequence[Shift]) -> list[dict[str, str]]:
    """Los turnos como se guardan y como van al registro: ``{code, start_local, end_local}``."""
    return [
        {
            "code": shift.code,
            "start_local": f"{shift.start_local:%H:%M}",
            "end_local": f"{shift.end_local:%H:%M}",
        }
        for shift in shifts
    ]


@repository
class PostgresZoneShiftStore:
    """El horario de turnos (versiones) y el resumen por turno, en la transacción dada."""

    async def lock_plant(self, transaction: Transaction, plant_id: uuid.UUID) -> None:
        """Exclusión entre cambios del horario de la planta hasta el fin de la transacción."""
        await transaction.execute(_LOCK_PLANT, {"plant_id": str(plant_id)})

    async def versions(
        self, transaction: Transaction, plant_id: uuid.UUID
    ) -> tuple[ShiftScheduleVersion, ...]:
        rows = (
            await transaction.execute(
                _VERSIONS,
                {"organization_id": transaction.context.organization_id, "plant_id": plant_id},
            )
        ).all()
        return tuple(_version(row) for row in rows)

    async def organization_schedules(self, transaction: Transaction) -> tuple[PlantSchedules, ...]:
        """Las plantas de la organización del contexto que tienen horario, con sus versiones."""
        by_plant: dict[uuid.UUID, tuple[str, list[ShiftScheduleVersion]]] = {}
        for row in (await transaction.execute(_ALL_VERSIONS)).all():
            version = _version(row)
            entry = by_plant.setdefault(version.plant_id, (str(row.timezone), []))
            entry[1].append(version)
        return tuple(
            PlantSchedules(plant_id, timezone, tuple(versions))
            for plant_id, (timezone, versions) in by_plant.items()
        )

    async def append(self, transaction: Transaction, version: ShiftScheduleVersion) -> None:
        schedule = version.schedule
        await transaction.execute(
            _APPEND,
            {
                "organization_id": transaction.context.organization_id,
                "plant_id": version.plant_id,
                "version": version.version,
                "shifts": json.dumps(shifts_document(schedule.shifts)),
                "signal_stuck_hours": schedule.signal_stuck_hours,
                "signal_invalid_percent": schedule.signal_invalid_percent,
                "effective_from": version.effective_from,
                "set_by": version.set_by,
                "reason_es": version.reason_es,
                "created_at": version.created_at,
            },
        )

    async def summarize(
        self,
        transaction: Transaction,
        plant_id: uuid.UUID,
        instance: ShiftInstance,
        computed_at: datetime,
    ) -> None:
        """Recalcula el resumen del turno ``instance`` de cada zona de la planta con minutos."""
        parameters = {
            "plant_id": plant_id,
            "shift_date": instance.shift_date,
            "shift_code": instance.shift.code,
            "shift_start": instance.start,
            "shift_end": instance.end,
            "schedule_version": instance.schedule_version,
            "minutes_expected": instance.minutes_expected,
            "computed_at": computed_at,
        }
        await transaction.execute(_SUMMARY, parameters)
        await transaction.execute(_SIGNALS, parameters)
        await transaction.execute(_CONDITIONS, parameters)
