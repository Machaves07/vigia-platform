"""``catalog.usage_approval_without_agreement`` sobre PostgreSQL (A-144, punto 3; ``laz_0054``).

Solo anexa y lee. Todas las sentencias nombran la organización de la transacción (defensa en
profundidad sobre la RLS).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import text

from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction

__all__ = ["PostgresUsageApprovalRepository", "UsageApproval"]

_INSERT: Final = text(
    "INSERT INTO catalog.usage_approval_without_agreement (approval_id, organization_id, plant_id,"
    " zone_id, reason_es, commissioning_record_id, approved_by, approved_at, ledger_record_id)"
    " VALUES (:approval_id, :organization_id, :plant_id, :zone_id, :reason_es,"
    " :commissioning_record_id, :approved_by, :approved_at, :ledger_record_id)"
)
_APPROVAL: Final = text(
    "SELECT approval_id, organization_id, plant_id, zone_id, reason_es, commissioning_record_id,"
    " approved_by, approved_at, ledger_record_id FROM catalog.usage_approval_without_agreement"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id"
    " AND approval_id = :approval_id"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageApproval:
    """Quién aprobó el uso sin acuerdo, por qué y cuándo."""

    approval_id: uuid.UUID
    organization_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    reason_es: str
    commissioning_record_id: uuid.UUID
    approved_by: uuid.UUID
    approved_at: datetime
    ledger_record_id: uuid.UUID


def _uuid(value: object) -> uuid.UUID:
    return uuid.UUID(str(value))


@repository
class PostgresUsageApprovalRepository:
    async def insert(self, transaction: Transaction, approval: UsageApproval) -> None:
        if approval.organization_id != transaction.context.organization_id:
            raise ValueError("la aprobación es de otra organización que la transacción")
        await transaction.execute(
            _INSERT,
            {
                "approval_id": approval.approval_id,
                "organization_id": approval.organization_id,
                "plant_id": approval.plant_id,
                "zone_id": approval.zone_id,
                "reason_es": approval.reason_es,
                "commissioning_record_id": approval.commissioning_record_id,
                "approved_by": approval.approved_by,
                "approved_at": approval.approved_at,
                "ledger_record_id": approval.ledger_record_id,
            },
        )

    async def approval(
        self, transaction: Transaction, zone_id: uuid.UUID, approval_id: uuid.UUID
    ) -> UsageApproval | None:
        """La aprobación ``approval_id`` **de esa zona**, o ``None``."""
        row = (
            await transaction.execute(
                _APPROVAL,
                {
                    "organization_id": transaction.context.organization_id,
                    "zone_id": zone_id,
                    "approval_id": approval_id,
                },
            )
        ).first()
        if row is None:
            return None
        return UsageApproval(
            approval_id=_uuid(row.approval_id),
            organization_id=_uuid(row.organization_id),
            plant_id=_uuid(row.plant_id),
            zone_id=_uuid(row.zone_id),
            reason_es=str(row.reason_es),
            commissioning_record_id=_uuid(row.commissioning_record_id),
            approved_by=_uuid(row.approved_by),
            approved_at=row.approved_at,
            ledger_record_id=_uuid(row.ledger_record_id),
        )
