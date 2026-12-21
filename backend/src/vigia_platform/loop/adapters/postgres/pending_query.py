"""La lectura de lo pendiente del lazo: cuántas observaciones esperan algo y cuál es la más antigua
(A-141, BR-APP-04).

Una sola sentencia sobre la proyección, con las mismas reglas que la bandeja (``inbox_query``): el
alcance de la sesión con ``findings.read`` (BR-LAZ-01), los siete estados activos del índice
parcial ``finding_state_inbox``, la compuerta de uso aprobada en el instante del hecho (BR-LAZ-12)
y ninguna fila de una planta con la proyección en reconstrucción o divergente (BR-LAZ-156).

Además, **cuenta lo mismo que las listas enseñan**: la consola no muestra los hallazgos de una zona
que hoy no es productiva, salvo si su acuerdo se revocó (P9, BR-GOB-53). Un número que la lista no
enseña no tendría salida. «Productiva» es montaje **y** uso aprobados, en vigor. Tampoco cuenta lo
«del ensayo» (``shared.trial``, A-152).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.loop.adapters.postgres.inbox_query import INBOX_STATES, SessionScope
from vigia_platform.loop.adapters.postgres.list_facts import LATE_REVIEW_SQL, PRODUCTIVE_SQL
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import trial_before_sql, trial_sql

__all__ = ["PendingQuery", "PendingRows", "pending_statement"]

_STATES_SQL: Final = ", ".join(f"'{state.value}'" for state in INBOX_STATES)

_TEMPLATE: Final = """
WITH zones AS (
    SELECT z.organization_id, z.plant_id, z.zone_id, @TRIAL_BEFORE@ AS trial_before
    FROM identity.zone z
    WHERE z.organization_id = :organization_id
      AND (CAST(:organization_wide AS boolean)
           OR z.plant_id = ANY(CAST(:scope_plant_ids AS uuid[]))
           OR z.zone_id = ANY(CAST(:scope_zone_ids AS uuid[])))
),
partition_health AS MATERIALIZED (
    SELECT p.plant_id,
           CASE WHEN c.state IN ('rebuilding', 'diverged') THEN c.state
                WHEN COALESCE((
                    SELECT e.ledger_sequence FROM shared.outbox_event e
                    WHERE e.organization_id = :organization_id AND e.plant_id = p.plant_id
                      AND e.event_name IN ('finding_received', 'detection_for_review_received')
                      AND e.ledger_sequence IS NOT NULL
                    ORDER BY e.ledger_sequence DESC LIMIT 1
                ), 0) > COALESCE(c.ingestion_frontier, 0) THEN 'diverged'
                ELSE 'healthy' END AS state
    FROM (SELECT DISTINCT plant_id FROM zones) p
    LEFT JOIN loop.loop_projection_checkpoint c
      ON c.organization_id = :organization_id AND c.plant_id = p.plant_id
),
@PRODUCTIVE@,
shown AS MATERIALIZED (
    SELECT f.finding_state_id, f.plant_id, f.zone_id, f.subject_kind, f.lifecycle_state, f.due_at,
           f.single_occupancy_zone, f.aggregation_window_minutes,
           f.occurred_at_exact, f.occurred_at_bucket, f.current_action_id
    FROM loop.finding_state f
    JOIN zones z
      ON f.organization_id = z.organization_id AND f.plant_id = z.plant_id
     AND f.zone_id = z.zone_id
    WHERE f.organization_id = :organization_id
      AND f.lifecycle_state IN (@STATES@)
      AND f.zone_gate_status_at_event = 'approved'
      AND NOT @TRIAL@
      AND NOT EXISTS (SELECT 1 FROM partition_health h
                      WHERE h.plant_id = f.plant_id AND h.state <> 'healthy')
      AND (f.zone_agreement_revoked
           OR EXISTS (SELECT 1 FROM productive p WHERE p.zone_id = f.zone_id))
),
first_rows AS (
    SELECT DISTINCT ON (s.lifecycle_state) s.*
    FROM shown s
    WHERE s.lifecycle_state IN ('received', 'open', 'in_review')
    ORDER BY s.lifecycle_state, s.occurred_at_bucket, s.finding_state_id
)
SELECT
    (SELECT COALESCE(jsonb_object_agg(c.lifecycle_state, c.total), '{}'::jsonb)
       FROM (SELECT lifecycle_state, count(*) AS total FROM shown GROUP BY 1) c) AS counts,
    (SELECT COALESCE(jsonb_agg(to_jsonb(c) ORDER BY c.zone_id, c.lifecycle_state), '[]'::jsonb)
       FROM (SELECT zone_id, lifecycle_state, count(*) AS total
               FROM shown GROUP BY 1, 2) c) AS zones,
    (SELECT count(*) FROM shown s
      WHERE s.lifecycle_state = 'action_assigned'
        AND s.due_at <= CAST(:due_before AS timestamptz)) AS due_soon,
    (SELECT count(*) FROM shown s JOIN loop.interim_control c
        ON c.organization_id = :organization_id AND c.plant_id = s.plant_id
       AND c.action_id = s.current_action_id
      WHERE s.lifecycle_state IN ('action_assigned', 'overdue')
        AND @LATE@
        AND NOT EXISTS (SELECT 1 FROM loop.interim_control n
                        WHERE n.organization_id = c.organization_id
                          AND n.previous_control_id = c.control_id)) AS late_reviews,
    (SELECT COALESCE(jsonb_object_agg(r.lifecycle_state, to_jsonb(r)), '{}'::jsonb)
       FROM first_rows r) AS first,
    (SELECT COALESCE(jsonb_agg(jsonb_build_object('plant_id', h.plant_id, 'state', h.state)
                               ORDER BY h.plant_id), '[]'::jsonb)
       FROM partition_health h WHERE h.state <> 'healthy') AS partitions
"""


def pending_statement() -> str:
    """La sentencia de lo pendiente (solo constantes)."""
    return (
        _TEMPLATE.replace("@STATES@", _STATES_SQL)
        .replace("@PRODUCTIVE@", PRODUCTIVE_SQL)
        .replace("@LATE@", LATE_REVIEW_SQL)
        .replace("@TRIAL_BEFORE@", trial_before_sql("z"))
        .replace("@TRIAL@", trial_sql("f", before="z.trial_before"))
    )


_STATEMENT: Final = text(pending_statement())


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingRows:
    """La fila única de la sentencia, ya decodificada."""

    counts: dict[str, int]
    zones: tuple[dict[str, Any], ...]
    """Los mismos recuentos por zona y estado: cuentan las filas de ``counts``, ni una más."""
    due_soon: int
    late_reviews: int
    first: dict[str, dict[str, Any]]
    """Por estado (``received``, ``open`` e ``in_review``), la fila más antigua."""
    partitions: tuple[dict[str, Any], ...]


def _loaded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str | bytes) else value


@repository
class PendingQuery:
    """La lectura de lo pendiente dentro de la transacción (con contexto) del llamador."""

    async def read(
        self,
        transaction: Transaction,
        *,
        organization_id: uuid.UUID,
        scope: SessionScope,
        due_before: datetime,
        now: datetime,
    ) -> PendingRows:
        result = await transaction.execute(
            _STATEMENT,
            {
                "organization_id": organization_id,
                "organization_wide": scope.organization_wide,
                "scope_plant_ids": list(scope.plant_ids),
                "scope_zone_ids": list(scope.zone_ids),
                "due_before": due_before,
                "now": now,
            },
        )
        row = result.one()
        return PendingRows(
            counts={str(state): int(total) for state, total in _loaded(row.counts).items()},
            zones=tuple(dict(entry) for entry in _loaded(row.zones)),
            due_soon=int(row.due_soon),
            late_reviews=int(row.late_reviews),
            first={str(state): dict(found) for state, found in _loaded(row.first).items()},
            partitions=tuple(dict(entry) for entry in _loaded(row.partitions)),
        )
