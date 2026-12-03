"""Lecturas de la ingesta del minuto del latido sobre PostgreSQL (TASK-631; V3.9; BR-CTR-27).

La inserción la hace ``zone_minute_store`` de TASK-617, sin editarlo; aquí está lo que le falta a la
ingesta para decidir, minuto a minuto, si se guarda, todo en la transacción del latido y con la
fila del nodo ya bloqueada:

- ``assignments``: las asignaciones (vigentes o pasadas) de las zonas del bloque al nodo
  (``identity.zone_node_assignment``, índice ``zone_node_assignment_node``); la decisión en el
  instante del minuto es ``fleet.domain.ingest_order.assigned_at``, la misma que la ingesta de
  registros (BR-GOB-88);
- ``catalog_codes``: de cada ``(zona, versión)`` citada, los códigos de esa versión del catálogo
  (``signals``, ``process_context.variables`` y ``standards`` del ``ZoneCatalog`` guardado en
  ``catalog.zone_catalog_version``): ``signal_id`` → ``code``, ``variable_id`` → ``code`` y los
  pares ``(standard_id, version)``;
- ``zone_areas``: el ``area_id`` de cada zona **ahora** (``identity.zone``), el que se guarda en el
  minuto (V3.10);
- ``stored``: el contenido ya guardado de los minutos ``(zona, minuto)`` del nodo, para distinguir
  un reenvío idéntico (no cambia nada) de uno con otro contenido (``conflicting_resend``: gana el
  primero).

Toda sentencia nombra la organización del contexto (la seguridad a nivel de fila filtra además) y
el nodo; solo ``SELECT``. Sin valores en trazas ni registros (NFR-GOB-57).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.fleet.adapters.postgres.zone_minute_store import ZoneMinute
from vigia_platform.fleet.domain.ingest_order import AssignmentSpan
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction

__all__ = [
    "CatalogCodes",
    "MinuteContent",
    "PostgresZoneMinuteIngestStore",
    "content_of",
]

_ASSIGNMENTS: Final = text(
    "SELECT a.zone_id, a.assigned_at, a.unassigned_at FROM identity.zone_node_assignment AS a"
    " WHERE a.organization_id = :organization_id AND a.node_id = :node_id"
    " AND a.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
)
_CATALOGS: Final = text(
    "SELECT v.zone_id, v.catalog_version,"
    " jsonb_build_object('signals', v.payload -> 'signals',"
    " 'variables', v.payload -> 'process_context' -> 'variables',"
    " 'standards', v.payload -> 'standards')::text AS codes"
    " FROM catalog.zone_catalog_version AS v"
    " WHERE v.organization_id = :organization_id AND v.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND v.catalog_version = ANY(CAST(:versions AS integer[]))"
)
_AREAS: Final = text(
    "SELECT z.zone_id, z.area_id FROM identity.zone AS z"
    " WHERE z.organization_id = :organization_id AND z.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
)
_STORED_MINUTES: Final = text(
    "SELECT m.zone_id, m.minute, m.catalog_version, m.running_ms, m.presence_ms,"
    ' m.presence_running_ms, m.entries, m."values"::text AS minute_values'
    " FROM fleet.zone_minute AS m"
    " WHERE m.organization_id = :organization_id AND m.node_id = :node_id"
    " AND m.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND m.minute = ANY(CAST(:minutes AS timestamptz[]))"
)
_STORED_SIGNALS: Final = text(
    "SELECT s.zone_id, s.minute, s.signal_id, s.signal_code, s.value_at_close, s.asserted_ms,"
    " s.invalid_ms, s.changes, s.asserted_running_ms, s.deasserts_while_running"
    " FROM fleet.zone_minute_signal AS s"
    " WHERE s.organization_id = :organization_id AND s.node_id = :node_id"
    " AND s.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND s.minute = ANY(CAST(:minutes AS timestamptz[]))"
)
_STORED_CONDITIONS: Final = text(
    "SELECT c.zone_id, c.minute, c.standard_id, c.standard_version, c.true_ms, c.entries"
    " FROM fleet.zone_minute_condition AS c"
    " WHERE c.organization_id = :organization_id AND c.node_id = :node_id"
    " AND c.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND c.minute = ANY(CAST(:minutes AS timestamptz[]))"
)

MinuteKey = tuple[uuid.UUID, datetime]
"""``(zone_id, minute)`` de un nodo."""
SignalRow = tuple[uuid.UUID, str, str, int, int, int, int, int]
ConditionRow = tuple[uuid.UUID, int, int, int]


@dataclass(frozen=True, slots=True)
class CatalogCodes:
    """Los identificadores de una versión del catálogo de la zona y sus códigos."""

    signals: Mapping[uuid.UUID, str]
    """``signal_id`` → ``code`` de ``signals``."""
    variables: Mapping[uuid.UUID, str]
    """``variable_id`` → ``code`` de ``process_context.variables`` (vacío si no lo hay)."""
    standards: frozenset[tuple[uuid.UUID, int]]
    """``(standard_id, version)`` de ``standards``."""

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> CatalogCodes:
        """De ``{signals, variables, standards}`` tal como los guarda el ``ZoneCatalog``."""
        return cls(
            signals={
                _uuid(signal["signal_id"]): str(signal["code"])
                for signal in document.get("signals") or ()
            },
            variables={
                _uuid(variable["variable_id"]): str(variable["code"])
                for variable in document.get("variables") or ()
            },
            standards=frozenset(
                (_uuid(standard["standard_id"]), int(standard["version"]))
                for standard in document.get("standards") or ()
            ),
        )


@dataclass(frozen=True, slots=True)
class MinuteContent:
    """Lo que el nodo informó de un minuto, sin lo que pone la plataforma (fila, latido, llegada,
    área): dos envíos del mismo minuto son el mismo reenvío si y solo si coincide."""

    catalog_version: int
    running_ms: int
    presence_ms: int
    presence_running_ms: int
    entries: int
    values: frozenset[tuple[str, float]]
    signals: frozenset[SignalRow]
    conditions: frozenset[ConditionRow]


def content_of(minute: ZoneMinute) -> MinuteContent:
    """El contenido de ``minute`` tal como se compara con el guardado."""
    return MinuteContent(
        catalog_version=minute.catalog_version,
        running_ms=minute.running_ms,
        presence_ms=minute.presence_ms,
        presence_running_ms=minute.presence_running_ms,
        entries=minute.entries,
        values=frozenset((code, float(value)) for code, value in minute.values.items()),
        signals=frozenset(
            (
                signal.signal_id,
                signal.signal_code,
                signal.value_at_close,
                signal.asserted_ms,
                signal.invalid_ms,
                signal.changes,
                signal.asserted_running_ms,
                signal.deasserts_while_running,
            )
            for signal in minute.signals
        ),
        conditions=frozenset(
            (
                condition.standard_id,
                condition.standard_version,
                condition.true_ms,
                condition.entries,
            )
            for condition in minute.conditions
        ),
    )


def _uuid(value: object) -> uuid.UUID:
    """asyncpg devuelve su propio tipo de UUID; el JSON, texto."""
    return value if type(value) is uuid.UUID else uuid.UUID(str(value))


def _json(value: object) -> Any:
    if isinstance(value, memoryview):
        value = value.tobytes()
    return json.loads(value) if isinstance(value, str | bytes) else value


def _zones(zone_ids: Iterable[uuid.UUID]) -> list[str]:
    return sorted({str(zone_id) for zone_id in zone_ids})


@repository
class PostgresZoneMinuteIngestStore:
    """Asignaciones, códigos del catálogo, áreas y minutos guardados del nodo (solo lectura)."""

    async def assignments(
        self, transaction: Transaction, *, node_id: uuid.UUID, zone_ids: Collection[uuid.UUID]
    ) -> tuple[AssignmentSpan, ...]:
        """Las asignaciones de ``zone_ids`` al nodo, vigentes o pasadas."""
        if not zone_ids:
            return ()
        result = await transaction.execute(
            _ASSIGNMENTS,
            {
                "organization_id": transaction.context.organization_id,
                "node_id": node_id,
                "zone_ids": _zones(zone_ids),
            },
        )
        return tuple(
            AssignmentSpan(_uuid(row.zone_id), row.assigned_at, row.unassigned_at) for row in result
        )

    async def catalog_codes(
        self, transaction: Transaction, versions: Collection[tuple[uuid.UUID, int]]
    ) -> dict[tuple[uuid.UUID, int], CatalogCodes]:
        """Los códigos de cada ``(zona, versión)`` de ``versions`` que existe."""
        if not versions:
            return {}
        result = await transaction.execute(
            _CATALOGS,
            {
                "organization_id": transaction.context.organization_id,
                "zone_ids": _zones(zone for zone, _ in versions),
                "versions": sorted({version for _, version in versions}),
            },
        )
        wanted = set(versions)
        found: dict[tuple[uuid.UUID, int], CatalogCodes] = {}
        for row in result:
            key = (_uuid(row.zone_id), int(row.catalog_version))
            if key in wanted:
                found[key] = CatalogCodes.from_document(_json(row.codes))
        return found

    async def zone_areas(
        self, transaction: Transaction, zone_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """El ``area_id`` de cada zona ahora (nulo si no tiene área)."""
        if not zone_ids:
            return {}
        result = await transaction.execute(
            _AREAS,
            {"organization_id": transaction.context.organization_id, "zone_ids": _zones(zone_ids)},
        )
        return {
            _uuid(row.zone_id): None if row.area_id is None else _uuid(row.area_id)
            for row in result
        }

    async def stored(
        self, transaction: Transaction, *, node_id: uuid.UUID, keys: Collection[MinuteKey]
    ) -> dict[MinuteKey, MinuteContent]:
        """El contenido guardado de los minutos ``keys`` del nodo que ya existen."""
        if not keys:
            return {}
        parameters = {
            "organization_id": transaction.context.organization_id,
            "node_id": node_id,
            "zone_ids": _zones(zone for zone, _ in keys),
            "minutes": sorted({minute for _, minute in keys}),
        }
        wanted = set(keys)
        minutes = {
            key: row
            for row in await transaction.execute(_STORED_MINUTES, parameters)
            if (key := (_uuid(row.zone_id), row.minute)) in wanted
        }
        if not minutes:
            return {}
        signals: dict[MinuteKey, set[SignalRow]] = {}
        for row in await transaction.execute(_STORED_SIGNALS, parameters):
            signals.setdefault((_uuid(row.zone_id), row.minute), set()).add(
                (
                    _uuid(row.signal_id),
                    row.signal_code,
                    row.value_at_close,
                    row.asserted_ms,
                    row.invalid_ms,
                    row.changes,
                    row.asserted_running_ms,
                    row.deasserts_while_running,
                )
            )
        conditions: dict[MinuteKey, set[ConditionRow]] = {}
        for row in await transaction.execute(_STORED_CONDITIONS, parameters):
            conditions.setdefault((_uuid(row.zone_id), row.minute), set()).add(
                (_uuid(row.standard_id), row.standard_version, row.true_ms, row.entries)
            )
        return {
            key: MinuteContent(
                catalog_version=row.catalog_version,
                running_ms=row.running_ms,
                presence_ms=row.presence_ms,
                presence_running_ms=row.presence_running_ms,
                entries=row.entries,
                values=frozenset(
                    (str(code), float(value)) for code, value in _json(row.minute_values).items()
                ),
                signals=frozenset(signals.get(key, ())),
                conditions=frozenset(conditions.get(key, ())),
            )
            for key, row in minutes.items()
        }
