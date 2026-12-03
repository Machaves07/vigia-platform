"""Lecturas de las alarmas de una señal sobre PostgreSQL (TASK-629; gob_0017, gob_0049, gob_0052).

- ``lock_organization``: candado consultivo de transacción por organización: dos ejecuciones
  solapadas de ``evaluate_signal_alarms`` se serializan y la segunda ve las alarmas que abrió la
  primera (la ranura de ``open_fleet_alarm`` lo garantiza además en la base);
- ``catalog_signals``: las señales declaradas en el catálogo **vigente** de cada zona de la
  organización, con su rol y su marca ``no_data`` (la vigilancia la decide
  ``fleet.domain.signal_alarms.watched``);
- ``stuck_windows``: por zona y señal vigilada de una planta, lo agregado de los minutos de la
  ventana: minutos recibidos, cambios, último valor y nodo, primer minuto y primer cambio, y los
  arranques y paradas de la máquina de la zona (``running_ms`` de 0 a más de 0 y al revés entre
  minutos recibidos consecutivos, con ``lag``);
- ``shift_health``: por zona y señal vigilada de una planta, minutos recibidos e ``invalid_ms``
  de un turno.

Toda sentencia nombra la organización de la transacción (defensa en profundidad sobre la RLS) y
trabaja por planta con ``unnest``: un número acotado de sentencias por organización. Solo lee
códigos, roles, tiempos y valores de señal: nunca nombres ni texto libre.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.fleet.domain.signal_alarms import ShiftHealth, StuckWindow
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction

__all__ = ["CatalogSignal", "PostgresSignalAlarmStore"]

_LOCK: Final = text(
    "SELECT pg_advisory_xact_lock(hashtextextended('evaluate_signal_alarms|' || :organization_id,"
    " 0))"
)
_CATALOG_SIGNALS: Final = text(
    "SELECT v.plant_id, v.zone_id, s.signal ->> 'signal_id' AS signal_id,"
    " s.signal ->> 'code' AS code, s.signal ->> 'role' AS role,"
    " COALESCE(s.signal -> 'no_data' = 'true'::jsonb, false) AS no_data"
    " FROM catalog.zone_catalog_version AS v"
    " CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(v.payload -> 'signals')"
    " = 'array' THEN v.payload -> 'signals' ELSE '[]'::jsonb END) AS s(signal)"
    " WHERE v.organization_id = :organization_id AND v.superseded_at IS NULL"
    " ORDER BY v.plant_id, v.zone_id, s.signal ->> 'code'"
)
_STUCK_WINDOWS: Final = text(
    "WITH watched AS (SELECT w.zone_id, w.signal_id"
    " FROM unnest(CAST(:zone_ids AS uuid[]), CAST(:signal_ids AS uuid[]))"
    " AS w(zone_id, signal_id)),"
    " zone_minutes AS (SELECT m.zone_id, m.minute, max(m.running_ms) AS running_ms"
    " FROM fleet.zone_minute AS m"
    " WHERE m.organization_id = :organization_id AND m.plant_id = :plant_id"
    " AND m.minute >= :start AND m.minute < :end"
    " AND m.zone_id IN (SELECT zone_id FROM watched)"
    " GROUP BY m.zone_id, m.minute),"
    " cycles AS (SELECT t.zone_id,"
    " count(*) FILTER (WHERE t.running_ms > 0 AND t.previous = 0) AS starts,"
    " count(*) FILTER (WHERE t.running_ms = 0 AND t.previous > 0) AS stops"
    " FROM (SELECT zone_id, running_ms,"
    " lag(running_ms) OVER (PARTITION BY zone_id ORDER BY minute) AS previous"
    " FROM zone_minutes) AS t GROUP BY t.zone_id),"
    " signals AS (SELECT s.zone_id, s.signal_id, count(DISTINCT s.minute) AS minutes_received,"
    " sum(s.changes) AS changes, min(s.minute) AS first_minute,"
    " min(s.minute) FILTER (WHERE s.changes > 0) AS first_change,"
    " (array_agg(s.value_at_close ORDER BY s.minute DESC, s.node_id))[1] AS last_value,"
    " (array_agg(s.node_id ORDER BY s.minute DESC, s.node_id))[1] AS node_id"
    " FROM fleet.zone_minute_signal AS s"
    " JOIN watched AS w ON w.zone_id = s.zone_id AND w.signal_id = s.signal_id"
    " WHERE s.organization_id = :organization_id AND s.plant_id = :plant_id"
    " AND s.minute >= :start AND s.minute < :end"
    " GROUP BY s.zone_id, s.signal_id)"
    " SELECT g.zone_id, g.signal_id, g.minutes_received, g.changes, g.first_minute,"
    " g.first_change, g.last_value, g.node_id, COALESCE(c.starts, 0) AS starts,"
    " COALESCE(c.stops, 0) AS stops"
    " FROM signals AS g LEFT JOIN cycles AS c ON c.zone_id = g.zone_id"
    " ORDER BY g.zone_id, g.signal_id"
)
_SHIFT_HEALTH: Final = text(
    "SELECT s.zone_id, s.signal_id, count(DISTINCT s.minute) AS minutes_received,"
    " sum(s.invalid_ms) AS invalid_ms,"
    " (array_agg(s.node_id ORDER BY s.minute DESC, s.node_id))[1] AS node_id"
    " FROM fleet.zone_minute_signal AS s"
    " JOIN unnest(CAST(:zone_ids AS uuid[]), CAST(:signal_ids AS uuid[])) AS w(zone_id, signal_id)"
    " ON w.zone_id = s.zone_id AND w.signal_id = s.signal_id"
    " WHERE s.organization_id = :organization_id AND s.plant_id = :plant_id"
    " AND s.minute >= :start AND s.minute < :end"
    " GROUP BY s.zone_id, s.signal_id ORDER BY s.zone_id, s.signal_id"
)


@dataclass(frozen=True, slots=True)
class CatalogSignal:
    """Una señal declarada en el catálogo vigente de una zona."""

    plant_id: uuid.UUID
    zone_id: uuid.UUID
    signal_id: uuid.UUID
    code: str
    role: str
    no_data: bool


def _uuid(value: object) -> uuid.UUID:
    return uuid.UUID(str(value))


def _pairs(signals: Sequence[CatalogSignal]) -> dict[str, list[str]]:
    return {
        "zone_ids": [str(signal.zone_id) for signal in signals],
        "signal_ids": [str(signal.signal_id) for signal in signals],
    }


@repository
class PostgresSignalAlarmStore:
    """Las lecturas de ``evaluate_signal_alarms``, en la transacción de la organización."""

    async def lock_organization(self, transaction: Transaction) -> None:
        await transaction.execute(
            _LOCK, {"organization_id": str(transaction.context.organization_id)}
        )

    async def catalog_signals(self, transaction: Transaction) -> tuple[CatalogSignal, ...]:
        """Las señales del catálogo vigente de las zonas de la organización (una sentencia).
        Una declaración sin identificador o código válidos se omite: no hay de qué avisar."""
        result = await transaction.execute(
            _CATALOG_SIGNALS, {"organization_id": transaction.context.organization_id}
        )
        found: list[CatalogSignal] = []
        for row in result:
            try:
                signal_id = _uuid(row.signal_id)
            except ValueError:
                continue
            if row.code is None or row.role is None:
                continue
            found.append(
                CatalogSignal(
                    plant_id=_uuid(row.plant_id),
                    zone_id=_uuid(row.zone_id),
                    signal_id=signal_id,
                    code=str(row.code),
                    role=str(row.role),
                    no_data=bool(row.no_data),
                )
            )
        return tuple(found)

    async def stuck_windows(
        self,
        transaction: Transaction,
        plant_id: uuid.UUID,
        signals: Sequence[CatalogSignal],
        *,
        start: datetime,
        end: datetime,
    ) -> tuple[StuckWindow, ...]:
        """La ventana ``[start, end)`` de cada señal de ``signals`` con algún minuto recibido."""
        if not signals:
            return ()
        codes = {(signal.zone_id, signal.signal_id): signal.code for signal in signals}
        result = await transaction.execute(
            _STUCK_WINDOWS,
            {
                "organization_id": transaction.context.organization_id,
                "plant_id": plant_id,
                "start": start,
                "end": end,
                **_pairs(signals),
            },
        )
        return tuple(_window(plant_id, codes, row, start, end) for row in result)

    async def shift_health(
        self,
        transaction: Transaction,
        plant_id: uuid.UUID,
        signals: Sequence[CatalogSignal],
        *,
        start: datetime,
        end: datetime,
    ) -> tuple[ShiftHealth, ...]:
        """Minutos recibidos e ``invalid_ms`` de cada señal de ``signals`` en el turno."""
        if not signals:
            return ()
        codes = {(signal.zone_id, signal.signal_id): signal.code for signal in signals}
        result = await transaction.execute(
            _SHIFT_HEALTH,
            {
                "organization_id": transaction.context.organization_id,
                "plant_id": plant_id,
                "start": start,
                "end": end,
                **_pairs(signals),
            },
        )
        return tuple(
            ShiftHealth(
                plant_id=plant_id,
                zone_id=_uuid(row.zone_id),
                signal_code=codes[(_uuid(row.zone_id), _uuid(row.signal_id))],
                node_id=_uuid(row.node_id),
                shift_start=start,
                shift_end=end,
                minutes_received=int(row.minutes_received),
                invalid_ms=int(row.invalid_ms),
            )
            for row in result
        )


def _window(
    plant_id: uuid.UUID,
    codes: dict[tuple[uuid.UUID, uuid.UUID], str],
    row: Any,
    start: datetime,
    end: datetime,
) -> StuckWindow:
    zone_id = _uuid(row.zone_id)
    return StuckWindow(
        plant_id=plant_id,
        zone_id=zone_id,
        signal_code=codes[(zone_id, _uuid(row.signal_id))],
        node_id=_uuid(row.node_id),
        start=start,
        end=end,
        minutes_received=int(row.minutes_received),
        changes=int(row.changes),
        machine_starts=int(row.starts),
        machine_stops=int(row.stops),
        last_value=str(row.last_value),
        first_minute=row.first_minute,
        first_change=row.first_change,
    )
