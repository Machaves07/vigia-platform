"""Poner a una zona su «cuenta desde» en las pruebas (A-152; ``shared.trial``)."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from vigia_contracts.canonical import canonicalize

__all__ = ["any_day_counts", "arrived", "count_everything", "count_from_tomorrow", "reads"]

_NO_HASH = "0" * 64


def reads(plan: Any, table: str) -> list[int]:
    """Cuántas veces leyó ``table`` (``esquema.tabla``; con sus particiones) cada nodo del plan
    ejecutado de ``EXPLAIN (ANALYZE, VERBOSE, FORMAT JSON)``; 0 el que no se ejecutó."""
    schema, name = table.split(".")
    relations = re.compile(rf"{re.escape(name)}(_\d{{4}}_\d{{2}}|_default)?")
    found: list[int] = []

    def walk(node: dict[str, Any]) -> None:
        relation = str(node.get("Relation Name", ""))
        if node.get("Schema") == schema and relations.fullmatch(relation):
            found.append(int(node.get("Actual Loops", 0)))
        for child in node.get("Plans", ()):
            walk(child)

    for entry in json.loads(plan) if isinstance(plan, str) else plan:
        walk(entry["Plan"])
    return found


def any_day_counts(execute: Callable[..., Any]) -> None:
    """La base de esta prueba admite una fecha que no sea día 1.

    El criterio vale para cualquier día; que solo se pueda poner un día 1 es una regla de la columna
    y de la orden, y se prueba con ellas. Sin esto, cada prueba tendría que esperar al mes
    siguiente, cuando ya vencieron los plazos y los certificados que mira."""
    execute("ALTER TABLE identity.zone DROP CONSTRAINT IF EXISTS zone_counts_from_first_day")


def count_from_tomorrow(execute: Callable[..., Any], zone_id: uuid.UUID, now: datetime) -> None:
    """La zona cuenta desde mañana, en la hora de su planta: lo de hoy será del ensayo."""
    any_day_counts(execute)
    execute(
        "UPDATE identity.zone AS z SET counts_from = ($2 AT TIME ZONE p.timezone)::date + 1"
        " FROM identity.plant AS p WHERE p.plant_id = z.plant_id AND z.zone_id = $1",
        zone_id,
        now,
    )


def count_everything(execute: Callable[..., Any], zone_id: uuid.UUID) -> None:
    execute("UPDATE identity.zone SET counts_from = NULL WHERE zone_id = $1", zone_id)


def arrived(
    execute: Callable[..., Any],
    organization_id: uuid.UUID,
    records: Sequence[tuple[uuid.UUID, datetime]],
) -> None:
    """El registro ancla de cada caso sembrado a mano, recibido a esa hora: es la que mira el
    criterio. Sin encadenar (el disparador pondría la hora real): solo prestan su hora."""
    execute(
        "INSERT INTO ledger.record_type (record_type, writer_unit, chain_level, schema_version,"
        " content_schema) VALUES ('finding_received', 'U-03', 'plant', 1, '{}')"
        " ON CONFLICT (record_type) DO NOTHING"
    )
    chain = "TRIGGER ledger_record_chain_link"
    execute(f"ALTER TABLE ledger.ledger_record DISABLE {chain}")
    try:
        execute(
            "INSERT INTO ledger.ledger_record (record_id, organization_id, record_type,"
            " schema_version, actor_kind, actor_id, actor_display_name_snapshot, actor_unit,"
            " correlation_id, received_at, content, chain_sequence, content_hash, previous_hash,"
            " record_hash) SELECT r.record_id, $1, 'finding_received', 1, 'system', $1,"
            " 'Nodo sintético', 'U-03', $1, r.received_at, $2, 1000000 + r.position, $3, $3, $3"
            " FROM unnest($4::uuid[], $5::timestamptz[]) WITH ORDINALITY"
            " AS r(record_id, received_at, position)",
            organization_id,
            canonicalize({"synthetic": True}),
            _NO_HASH,
            [record_id for record_id, _ in records],
            [received_at for _, received_at in records],
        )
    finally:
        execute(f"ALTER TABLE ledger.ledger_record ENABLE ALWAYS {chain}")
