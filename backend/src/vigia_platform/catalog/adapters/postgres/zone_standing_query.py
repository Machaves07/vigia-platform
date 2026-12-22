"""En qué está cada zona del alcance, en una sola sentencia (A-141, R-13; ``GET /zones/standing``).

Lo que dice de cada zona sale de su registro, nunca de que una compuerta esté aprobada:

- el acta de alcance existe si la compuerta de montaje, aprobada hoy, cita una fila de
  ``mounting_gate_record`` de **esa** zona. Al revocar el montaje la compuerta sigue citando el acta
  anterior: por eso se exige su estado;
- la prueba en el sitio existe si hay un ``commissioning_record`` cerrado de la zona, y está
  pendiente de repetir si ``walk_test_regression`` lo dice;
- el acuerdo de uso existe si hay un ``use_agreement`` ``approved`` de la zona;
- qué respalda el uso aprobado (``usage_basis``) sale de la fila que su compuerta cita, si existe y
  es de **esa** zona: un acuerdo, una aprobación sin acuerdo o nada que conste.

Con ellos van las dos compuertas vigentes, la versión del catálogo y el último latido del nodo
asignado hoy (``identity.zone_node_assignment`` y ``fleet.node_inventory``).

**Alcance** (BR-NUC-12): la RLS acota la organización y, bajo concesión, la planta; las zonas que
entran son las del alcance de la sesión (organización entera, plantas o zonas). Sin motivos,
identificadores de personas ni textos del acta.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import counts_from_sql

__all__ = ["ZoneStandingQuery"]

_STANDING: Final = text(
    """
    SELECT z.plant_id, z.zone_id,
           g.mounting ->> 'status' AS mounting_status,
           CAST(g.mounting ->> 'decided_at' AS timestamptz) AS mounting_decided_at,
           g.usage ->> 'status' AS usage_status,
           CAST(g.usage ->> 'decided_at' AS timestamptz) AS usage_decided_at,
           a.node_id, i.last_heartbeat_at, @COUNTS_FROM@ AS counts_from,
           (SELECT v.catalog_version FROM catalog.zone_catalog_version v
             WHERE v.organization_id = z.organization_id AND v.zone_id = z.zone_id
               AND v.superseded_at IS NULL
             ORDER BY v.catalog_version DESC LIMIT 1) AS catalog_version,
           g.mounting ->> 'status' = 'approved'
           AND EXISTS (SELECT 1 FROM catalog.mounting_gate_record m
                    WHERE m.organization_id = z.organization_id AND m.plant_id = z.plant_id
                      AND m.zone_id = z.zone_id
                      AND CAST(m.record_id AS text) = g.mounting ->> 'record_id') AS scope_record,
           (SELECT c.closed_at FROM catalog.commissioning_record c
             WHERE c.organization_id = z.organization_id AND c.plant_id = z.plant_id
               AND c.zone_id = z.zone_id
             ORDER BY c.closed_at DESC LIMIT 1) AS site_test_closed_at,
           COALESCE((SELECT r.state = 'pending' FROM catalog.walk_test_regression r
                      WHERE r.organization_id = z.organization_id AND r.zone_id = z.zone_id),
                    false) AS site_test_repeat,
           CASE WHEN COALESCE(g.usage ->> 'status', 'pending') <> 'approved' THEN NULL
                WHEN EXISTS (SELECT 1 FROM catalog.use_agreement b
                              WHERE b.organization_id = z.organization_id
                                AND b.zone_id = z.zone_id AND b.status <> 'pending_signatures'
                                AND CAST(b.agreement_id AS text) = g.usage ->> 'agreement_id')
                THEN 'agreement'
                WHEN EXISTS (SELECT 1 FROM catalog.usage_approval_without_agreement b
                              WHERE b.organization_id = z.organization_id
                                AND b.zone_id = z.zone_id
                                AND CAST(b.approval_id AS text) = g.usage ->> 'record_id')
                THEN 'without_agreement'
                ELSE 'unrecorded' END AS usage_basis,
           (SELECT u.approved_at FROM catalog.use_agreement u
             WHERE u.organization_id = z.organization_id AND u.plant_id = z.plant_id
               AND u.zone_id = z.zone_id AND u.status = 'approved'
             ORDER BY u.approved_at DESC LIMIT 1) AS agreement_approved_at
    FROM identity.zone z
    LEFT JOIN catalog.zone_gate_state g
      ON g.organization_id = z.organization_id AND g.plant_id = z.plant_id
     AND g.zone_id = z.zone_id
    LEFT JOIN identity.zone_node_assignment a
      ON a.organization_id = z.organization_id AND a.plant_id = z.plant_id
     AND a.zone_id = z.zone_id AND a.unassigned_at IS NULL
    LEFT JOIN fleet.node_inventory i
      ON i.organization_id = a.organization_id AND i.node_id = a.node_id
    WHERE z.organization_id = :organization_id
      AND (CAST(:organization_wide AS boolean)
           OR z.plant_id = ANY(CAST(:plant_ids AS uuid[]))
           OR z.zone_id = ANY(CAST(:zone_ids AS uuid[])))
    ORDER BY z.plant_id, z.zone_id
    """.replace("@COUNTS_FROM@", counts_from_sql("z"))
)


@repository
class ZoneStandingQuery:
    """La lectura, dentro de la transacción (con contexto) del llamador."""

    async def read(
        self,
        transaction: Transaction,
        *,
        organization_id: uuid.UUID,
        organization_wide: bool,
        plant_ids: Sequence[uuid.UUID],
        zone_ids: Sequence[uuid.UUID],
        now: datetime,
    ) -> tuple[Mapping[str, Any], ...]:
        result = await transaction.execute(
            _STANDING,
            {
                "organization_id": organization_id,
                "organization_wide": organization_wide,
                "plant_ids": list(plant_ids),
                "zone_ids": list(zone_ids),
                "now": now,
            },
        )
        return tuple(dict(row._mapping) for row in result)
