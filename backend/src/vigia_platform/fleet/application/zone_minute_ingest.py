"""``process_minutes`` del latido a las tres tablas del minuto (TASK-631; V3.9; BR-CTR-27, 52, 54).

``fleet.heartbeat`` llama a ``ZoneMinuteIngest.ingest`` **dentro** de la transacción del latido,
después del anexo a ``heartbeat_history`` y con la fila del nodo bloqueada (los latidos del mismo
nodo llegan aquí de uno en uno). Por cada ``ProcessMinute`` del bloque:

0. el minuto ya terminó según la plataforma: su fin (``minute + 60 s``) no pasa de
   ``received_at`` más la tolerancia de reloj de la ingesta de registros
   (``fleet.domain.clock_tolerance``, ``min(|offset_ms|, 5 min)``, BR-GOB-90); si no, se descarta
   con ``clock_ahead`` (un nodo con el reloj adelantado no fija minutos futuros, que ganarían por
   ser los primeros);
1. la zona estaba asignada al nodo **en ese minuto** (``identity.zone_node_assignment``,
   ``[assigned_at, unassigned_at)``, la regla de la ingesta de registros, BR-GOB-88); si no, el
   minuto se descarta con ``zone_not_assigned``;
2. la versión del catálogo citada existe para la zona y cada ``signal_id``, ``variable_id`` y
   ``(standard_id, standard_version)`` está en **esa** versión: las señales llevan su ``code`` de
   esa versión (``signal_code``) y los valores se guardan como ``{code: número}`` (un valor sin
   lectura válida no se guarda); si algo no está, se descarta con ``catalog_mismatch``;
3. ``area_id`` es el de la zona en este momento (V3.10);
4. si el nodo ya entregó ese ``(zona, minuto)`` con **otro** contenido, se descarta con
   ``conflicting_resend`` (gana el primero, nada se mezcla); si no, la inserción idempotente de
   ``zone_minute_store`` (``ON CONFLICT DO NOTHING``): un reenvío idéntico no añade nada;
5. ``heartbeat_id`` y ``received_at`` son los del latido que lo trae.

Un nodo revocado o dado de baja no llega aquí: ``fleet.heartbeat`` cuenta sus minutos como
``node_revoked`` sin guardarlos (BR-GOB-66, G-1).

Un minuto descartado **nunca** rechaza el latido (BR-CTR-52: el latido describe la salud del
nodo); queda contado en ``zone_minutes_dropped_total{reason}`` (lista cerrada ``MinuteDropReason``)
y el nodo lo da por entregado con el 2xx. Los contadores se publican tras confirmar
(``fleet.heartbeat._measure``), sin nodo, zona ni valores (NFR-GOB-13, 25). Un fallo de escritura
de un minuto revierte la transacción entera del latido (todo o nada).
"""

from __future__ import annotations

import enum
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Protocol, cast

from vigia_contracts.models.heartbeat import ProcessMinute

from vigia_platform.fleet.adapters.postgres.zone_minute_ingest_store import (
    CatalogCodes,
    PostgresZoneMinuteIngestStore,
    content_of,
)
from vigia_platform.fleet.adapters.postgres.zone_minute_store import (
    MinuteCondition,
    MinuteSignal,
    SignalValue,
    ZoneMinute,
)
from vigia_platform.fleet.domain.heartbeat import parse_instant
from vigia_platform.fleet.domain.ingest_order import assigned_at
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability import redaction

__all__ = [
    "MINUTE_LENGTH",
    "MinuteDropReason",
    "MinuteTally",
    "ZoneMinuteIngest",
    "ZoneMinuteWriter",
]


class MinuteDropReason(enum.StrEnum):
    """Atributo ``reason`` de ``zone_minutes_dropped_total``: lista cerrada."""

    NODE_REVOKED = "node_revoked"
    CLOCK_AHEAD = "clock_ahead"
    ZONE_NOT_ASSIGNED = "zone_not_assigned"
    CATALOG_MISMATCH = "catalog_mismatch"
    CONFLICTING_RESEND = "conflicting_resend"


MINUTE_LENGTH: Final = timedelta(minutes=1)
"""Duración de un minuto del bloque: termina en ``minute + 60 s``."""

redaction.DEFAULT_POLICY.register("reason", [reason.value for reason in MinuteDropReason])


class ZoneMinuteWriter(Protocol):
    """``PostgresZoneMinuteStore.insert`` de TASK-617 (``True`` si el minuto era nuevo)."""

    async def insert(self, transaction: Transaction, minute: ZoneMinute) -> bool: ...


@dataclass(frozen=True, slots=True)
class MinuteTally:
    """Lo que la ingesta hizo con el bloque de un latido: guardados y descartados por motivo."""

    ingested: int = 0
    dropped: Mapping[MinuteDropReason, int] = field(default_factory=dict)

    @classmethod
    def dropped_all(cls, reason: MinuteDropReason, count: int) -> MinuteTally:
        """Los ``count`` minutos del bloque descartados por ``reason`` (ninguno si es 0)."""
        return cls(dropped={reason: count} if count else {})


@dataclass(frozen=True, slots=True)
class _Origin:
    """Lo que la plataforma pone en cada fila: lugar, latido y llegada."""

    plant_id: uuid.UUID
    node_id: uuid.UUID
    heartbeat_id: uuid.UUID
    received_at: datetime


def _uuid(value: Any) -> uuid.UUID:
    return value if type(value) is uuid.UUID else uuid.UUID(str(value))


def _signal_value(value: Any) -> SignalValue:
    # El modelo del contrato ya lo limitó a ``asserted``, ``deasserted`` o ``unknown``.
    return cast("SignalValue", str(getattr(value, "value", value)))


def _resolve(
    minute: ProcessMinute,
    at: datetime,
    codes: CatalogCodes | None,
    area_id: uuid.UUID | None,
    origin: _Origin,
) -> ZoneMinute | None:
    """El minuto con los códigos de su versión del catálogo, o ``None`` si algo no está en ella."""
    if codes is None:
        return None
    values: dict[str, float] = {}
    for entry in minute.values:
        code = codes.variables.get(_uuid(entry.variable_id))
        if code is None:
            return None
        if entry.value is not None:
            values[code] = float(entry.value)
    signals: list[MinuteSignal] = []
    for signal in minute.signals:
        signal_id = _uuid(signal.signal_id)
        signal_code = codes.signals.get(signal_id)
        if signal_code is None:
            return None
        signals.append(
            MinuteSignal(
                signal_id=signal_id,
                signal_code=signal_code,
                value_at_close=_signal_value(signal.value_at_close),
                asserted_ms=signal.asserted_ms,
                invalid_ms=signal.invalid_ms,
                changes=signal.changes,
                asserted_running_ms=signal.asserted_running_ms,
                deasserts_while_running=signal.deasserts_while_running,
            )
        )
    conditions: list[MinuteCondition] = []
    for condition in minute.conditions:
        standard = (_uuid(condition.standard_id), condition.standard_version)
        if standard not in codes.standards:
            return None
        conditions.append(
            MinuteCondition(
                standard_id=standard[0],
                standard_version=standard[1],
                true_ms=condition.true_ms,
                entries=condition.entries,
            )
        )
    return ZoneMinute(
        plant_id=origin.plant_id,
        area_id=area_id,
        zone_id=_uuid(minute.zone_id),
        node_id=origin.node_id,
        minute=at,
        catalog_version=minute.catalog_version,
        running_ms=minute.running_ms,
        presence_ms=minute.presence_ms,
        presence_running_ms=minute.presence_running_ms,
        entries=minute.entries,
        values=values,
        heartbeat_id=origin.heartbeat_id,
        received_at=origin.received_at,
        signals=tuple(signals),
        conditions=tuple(conditions),
    )


@repository
class ZoneMinuteIngest:
    """La separación del bloque ``process_minutes`` en la transacción del latido."""

    def __init__(self, *, writer: ZoneMinuteWriter, reads: PostgresZoneMinuteIngestStore) -> None:
        self._writer = writer
        self._reads = reads

    def __repr__(self) -> str:
        return "ZoneMinuteIngest()"

    async def ingest(
        self,
        transaction: Transaction,
        *,
        plant_id: uuid.UUID,
        node_id: uuid.UUID,
        heartbeat_id: uuid.UUID,
        received_at: datetime,
        tolerance: timedelta,
        minutes: Sequence[ProcessMinute],
    ) -> MinuteTally:
        """Guarda los minutos de ``minutes`` que cuadran y cuenta los descartados."""
        if not minutes:
            return MinuteTally()
        reads = self._reads
        dropped: Counter[MinuteDropReason] = Counter()
        origin = _Origin(plant_id, node_id, heartbeat_id, received_at)
        # (0) Solo minutos ya terminados para la plataforma, con la tolerancia de reloj.
        latest_end = received_at + tolerance
        closed: list[tuple[ProcessMinute, datetime]] = []
        for minute in minutes:
            at = parse_instant(minute.minute)
            if at + MINUTE_LENGTH > latest_end:
                dropped[MinuteDropReason.CLOCK_AHEAD] += 1
            else:
                closed.append((minute, at))
        # (1) La zona asignada al nodo en el minuto.
        spans = await reads.assignments(
            transaction, node_id=node_id, zone_ids={_uuid(m.zone_id) for m, _ in closed}
        )
        assigned: list[tuple[ProcessMinute, datetime]] = []
        for minute, at in closed:
            if assigned_at(spans, _uuid(minute.zone_id), at):
                assigned.append((minute, at))
            else:
                dropped[MinuteDropReason.ZONE_NOT_ASSIGNED] += 1
        # (2) Los códigos de la versión del catálogo citada y (3) el área de la zona ahora.
        catalogs = await reads.catalog_codes(
            transaction, {(_uuid(m.zone_id), m.catalog_version) for m, _ in assigned}
        )
        areas = await reads.zone_areas(transaction, {_uuid(m.zone_id) for m, _ in assigned})
        resolved: list[ZoneMinute] = []
        for minute, at in assigned:
            zone_id = _uuid(minute.zone_id)
            built = _resolve(
                minute,
                at,
                catalogs.get((zone_id, minute.catalog_version)),
                areas.get(zone_id),
                origin,
            )
            if built is None:
                dropped[MinuteDropReason.CATALOG_MISMATCH] += 1
            else:
                resolved.append(built)
        # (4) Reenvío con otro contenido: gana el primero; idéntico o nuevo: inserción idempotente.
        stored = await reads.stored(
            transaction, node_id=node_id, keys=[(m.zone_id, m.minute) for m in resolved]
        )
        ingested = 0
        for built in resolved:
            previous = stored.get((built.zone_id, built.minute))
            if previous is not None and previous != content_of(built):
                dropped[MinuteDropReason.CONFLICTING_RESEND] += 1
                continue
            if await self._writer.insert(transaction, built):
                ingested += 1
        return MinuteTally(ingested=ingested, dropped=dict(dropped))
