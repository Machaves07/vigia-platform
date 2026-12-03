"""Inserción idempotente del minuto de la zona (TASK-617; gob_0049; V3.9 y V3.10).

Las tres tablas del minuto (``fleet.zone_minute``, ``zone_minute_signal`` y
``zone_minute_condition``) son de solo anexar y tienen clave única ``(zone_id, node_id, minute)``
(más la señal o la condición). ``insert`` escribe las tres con ``ON CONFLICT DO NOTHING`` en la
transacción del llamador (la ingesta del latido de TASK-631, que lo usa sin editarlo): un minuto
repetido, también desde dos transacciones a la vez (la segunda espera en el índice único y no
inserta nada), deja una sola fila en cada tabla y nunca falla por el conflicto.

``area_id`` es el área de la zona **en ese momento** (V3.10): la pone el llamador y no cambia
aunque la zona pase después a otra área. ``row_id`` es la clave de paginación del archivado
(13 meses en línea); lo genera el almacén con el reloj y el generador inyectados. La organización
es la del contexto de la transacción: la seguridad a nivel de fila rechaza cualquier otra.

Las consultas de lectura y del turno viven en archivos propios (``zone_shift_store.py`` de
TASK-618 y ``zone_minute_queries.py`` de TASK-630): este archivo solo inserta.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy import text

from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.ids import uuid7

__all__ = ["MinuteCondition", "MinuteSignal", "PostgresZoneMinuteStore", "ZoneMinute"]

SignalValue = Literal["asserted", "deasserted", "unknown"]


@dataclass(frozen=True, slots=True)
class MinuteSignal:
    """Una señal del minuto: su código en el catálogo de ese minuto, el valor al cierre y sus
    tiempos (ms) y cambios."""

    signal_id: uuid.UUID
    signal_code: str
    value_at_close: SignalValue
    asserted_ms: int
    invalid_ms: int
    changes: int
    asserted_running_ms: int
    deasserts_while_running: int


@dataclass(frozen=True, slots=True)
class MinuteCondition:
    """Una condición (estándar y versión) del minuto: tiempo verdadera (ms) y entradas."""

    standard_id: uuid.UUID
    standard_version: int
    true_ms: int
    entries: int


@dataclass(frozen=True, slots=True)
class ZoneMinute:
    """El minuto de una zona según un nodo, con sus señales y condiciones."""

    plant_id: uuid.UUID
    area_id: uuid.UUID | None
    zone_id: uuid.UUID
    node_id: uuid.UUID
    minute: datetime
    """Inicio del minuto, con zona horaria y múltiplo de 60 s (la base lo exige)."""
    catalog_version: int
    running_ms: int
    presence_ms: int
    presence_running_ms: int
    entries: int
    values: Mapping[str, float]
    """Valores analógicos ``{código: número}``: dato numérico, no texto libre."""
    heartbeat_id: uuid.UUID
    received_at: datetime
    signals: tuple[MinuteSignal, ...] = ()
    conditions: tuple[MinuteCondition, ...] = ()


_INSERT_MINUTE: Final = text(
    "INSERT INTO fleet.zone_minute (organization_id, plant_id, area_id, zone_id, node_id,"
    " minute, row_id, received_at, catalog_version, running_ms, presence_ms,"
    ' presence_running_ms, entries, "values", heartbeat_id)'
    " VALUES (:organization_id, :plant_id, :area_id, :zone_id, :node_id, :minute, :row_id,"
    " :received_at, :catalog_version, :running_ms, :presence_ms, :presence_running_ms,"
    " :entries, CAST(:values AS jsonb), :heartbeat_id)"
    " ON CONFLICT (zone_id, node_id, minute) DO NOTHING RETURNING row_id"
)
_INSERT_SIGNAL: Final = text(
    "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, area_id, zone_id, node_id,"
    " minute, row_id, received_at, signal_id, signal_code, value_at_close, asserted_ms,"
    " invalid_ms, changes, asserted_running_ms, deasserts_while_running)"
    " VALUES (:organization_id, :plant_id, :area_id, :zone_id, :node_id, :minute, :row_id,"
    " :received_at, :signal_id, :signal_code, :value_at_close, :asserted_ms, :invalid_ms,"
    " :changes, :asserted_running_ms, :deasserts_while_running)"
    " ON CONFLICT (zone_id, node_id, minute, signal_id) DO NOTHING"
)
_INSERT_CONDITION: Final = text(
    "INSERT INTO fleet.zone_minute_condition (organization_id, plant_id, area_id, zone_id,"
    " node_id, minute, row_id, received_at, standard_id, standard_version, true_ms, entries)"
    " VALUES (:organization_id, :plant_id, :area_id, :zone_id, :node_id, :minute, :row_id,"
    " :received_at, :standard_id, :standard_version, :true_ms, :entries)"
    " ON CONFLICT (zone_id, node_id, minute, standard_id, standard_version) DO NOTHING"
)


@repository
class PostgresZoneMinuteStore:
    """Las tres tablas del minuto: solo ``INSERT ... ON CONFLICT DO NOTHING``."""

    def __init__(
        self,
        *,
        clock: Clock,
        random_bytes: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self._clock = clock
        self._random_bytes = random_bytes

    def __repr__(self) -> str:
        return "PostgresZoneMinuteStore()"

    async def insert(self, transaction: Transaction, minute: ZoneMinute) -> bool:
        """Escribe el minuto, sus señales y sus condiciones en ``transaction``.

        ``True`` si el minuto era nuevo; ``False`` si ya estaba (no escribe nada nuevo: las
        señales y condiciones que ya existían se quedan como estaban).
        """
        place = {
            "organization_id": transaction.context.organization_id,
            "plant_id": minute.plant_id,
            "area_id": minute.area_id,
            "zone_id": minute.zone_id,
            "node_id": minute.node_id,
            "minute": minute.minute,
            "received_at": minute.received_at,
        }
        inserted = (
            await transaction.execute(
                _INSERT_MINUTE,
                {
                    **place,
                    "row_id": self._row_id(),
                    "catalog_version": minute.catalog_version,
                    "running_ms": minute.running_ms,
                    "presence_ms": minute.presence_ms,
                    "presence_running_ms": minute.presence_running_ms,
                    "entries": minute.entries,
                    "values": json.dumps(dict(minute.values), allow_nan=False, sort_keys=True),
                    "heartbeat_id": minute.heartbeat_id,
                },
            )
        ).first()
        if inserted is None:
            # Segunda entrega del mismo (zona, nodo, minuto): no se mezcla con la primera.
            return False
        for signal in minute.signals:
            await transaction.execute(_INSERT_SIGNAL, self._row(place, signal))
        for condition in minute.conditions:
            await transaction.execute(_INSERT_CONDITION, self._row(place, condition))
        return True

    def _row_id(self) -> uuid.UUID:
        return uuid7(self._clock, self._random_bytes)

    def _row(
        self, place: Mapping[str, Any], item: MinuteSignal | MinuteCondition
    ) -> dict[str, Any]:
        values = asdict(item)
        return {**place, "row_id": self._row_id(), **values}
