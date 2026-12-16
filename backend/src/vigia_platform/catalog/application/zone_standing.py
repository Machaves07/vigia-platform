"""En qué está cada zona: si está en uso y qué registros tiene (A-141, R-13 y A-144).

``ZoneStandingService.read`` (``GET /zones/standing``, ``catalog.read``): una fila por zona del
alcance de la sesión, de solo lectura. La consola la usa para abrir en las zonas en uso y para
decir qué falta para el productivo real.

**En uso** es la compuerta de uso ``approved`` hoy y un latido del nodo asignado en los últimos
``RECENT_HEARTBEAT``. Nunca se deduce del nombre ni del código de la zona. El plazo es de días, no
de minutos: una zona en uso que se queda sin conexión sigue a la vista, que es cuando más importa
verla. Si no está en uso, se dice por qué.

**Los registros** (acta de alcance, prueba en el sitio y acuerdo) se dicen por sus filas: una
compuerta aprobada no prueba que existan.

Bajo concesión la lectura queda auditada en la misma transacción (A-56, ``catalog_read``).
"""

from __future__ import annotations

import contextlib
import enum
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

from vigia_contracts.models.enumerations import GateStatus

from vigia_platform.catalog.adapters.postgres.zone_standing_query import ZoneStandingQuery
from vigia_platform.identity.authz.authorize import Authorizer, Resource, narrowed
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.audit_writer import AuditOperation, AuditWriter
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, ScopeLevel, repository
from vigia_platform.shared.db import Transaction

__all__ = [
    "RECENT_HEARTBEAT",
    "NotInUse",
    "ZoneStanding",
    "ZoneStandingService",
    "not_in_use",
]

RECENT_HEARTBEAT: Final = timedelta(days=7)
"""Cuánto puede callar el nodo de una zona con el uso aprobado sin que deje de estar «en uso»."""

_READ: Final = PermissionKey.CATALOG_READ


class NotInUse(enum.StrEnum):
    """Por qué una zona no está en uso; uno solo, el primero que aplica."""

    USAGE_NOT_APPROVED = "usage_not_approved"
    NODE_NOT_ASSIGNED = "node_not_assigned"
    NEVER_REPORTED = "never_reported"
    SILENT = "silent"


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneStanding:
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    not_in_use: NotInUse | None
    """``None`` si está en uso."""
    mounting_status: GateStatus
    mounting_decided_at: datetime | None
    usage_status: GateStatus
    usage_decided_at: datetime | None
    node_assigned: bool
    last_heartbeat_at: datetime | None
    catalog_version: int | None
    scope_record: bool
    """La compuerta de montaje cita un acta de alcance que existe."""
    site_test_closed_at: datetime | None
    """Cierre de la última prueba en el sitio; su acta solo existe sin fallos (H-51)."""
    site_test_repeat: bool
    """Algo cambió desde la prueba: hay que repetirla (no detiene la zona, BR-GOB-53)."""
    agreement_approved_at: datetime | None


class _Database(Protocol):
    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]: ...


def not_in_use(
    *, usage: GateStatus, node_assigned: bool, last_heartbeat_at: datetime | None, now: datetime
) -> NotInUse | None:
    """El motivo por el que la zona no está en uso, o ``None`` si lo está."""
    if usage is not GateStatus.APPROVED:
        return NotInUse.USAGE_NOT_APPROVED
    if not node_assigned:
        return NotInUse.NODE_NOT_ASSIGNED
    if last_heartbeat_at is None:
        return NotInUse.NEVER_REPORTED
    return NotInUse.SILENT if now - last_heartbeat_at > RECENT_HEARTBEAT else None


def _standing(row: Mapping[str, Any], now: datetime) -> ZoneStanding:
    # Una zona sin fila de compuertas nunca cambió: las dos están pendientes.
    usage = GateStatus(row["usage_status"] or GateStatus.PENDING)
    assigned = row["node_id"] is not None
    heard = row["last_heartbeat_at"]
    version = row["catalog_version"]
    return ZoneStanding(
        plant_id=uuid.UUID(str(row["plant_id"])),
        zone_id=uuid.UUID(str(row["zone_id"])),
        not_in_use=not_in_use(
            usage=usage, node_assigned=assigned, last_heartbeat_at=heard, now=now
        ),
        mounting_status=GateStatus(row["mounting_status"] or GateStatus.PENDING),
        mounting_decided_at=row["mounting_decided_at"],
        usage_status=usage,
        usage_decided_at=row["usage_decided_at"],
        node_assigned=assigned,
        last_heartbeat_at=heard,
        catalog_version=None if version is None else int(version),
        scope_record=bool(row["scope_record"]),
        site_test_closed_at=row["site_test_closed_at"],
        site_test_repeat=bool(row["site_test_repeat"]),
        agreement_approved_at=row["agreement_approved_at"],
    )


@repository
class ZoneStandingService:
    """``catalog.zone_standing``: solo lectura, sin efectos."""

    def __init__(
        self,
        *,
        database: _Database,
        authorizer: Authorizer,
        audit: AuditWriter,
        clock: Clock,
        query: ZoneStandingQuery | None = None,
    ) -> None:
        self._database = database
        self._authorizer = authorizer
        self._audit = audit
        self._clock = clock
        self._query = query if query is not None else ZoneStandingQuery()

    def __repr__(self) -> str:
        return "ZoneStandingService()"

    async def read(self, context: ScopeContext) -> tuple[ZoneStanding, ...]:
        """Las zonas del alcance con ``catalog.read``; las demás no aparecen."""
        reduced = narrowed(
            context, _READ, provider_organization_id=self._authorizer.provider_organization_id
        )
        if reduced is None:
            await self._authorizer.deny(
                context, _READ, Resource.organization(context.organization_id)
            )
        scopes = reduced.allowed_scopes
        async with self._database.transaction(reduced) as transaction:
            rows = await self._query.read(
                transaction,
                organization_id=reduced.organization_id,
                organization_wide=any(
                    scope.scope_level is ScopeLevel.ORGANIZATION
                    and scope.scope_id == reduced.organization_id
                    for scope in scopes
                ),
                plant_ids=sorted({s.scope_id for s in scopes if s.scope_level is ScopeLevel.PLANT}),
                zone_ids=sorted({s.scope_id for s in scopes if s.scope_level is ScopeLevel.ZONE}),
            )
            if reduced.concession_id is not None:
                # BR-NUC-38 y A-56: la lectura del proveedor, auditada (fallo cerrado).
                await self._audit.append(
                    reduced,
                    AuditOperation.CATALOG_READ,
                    result_count=len(rows),
                    transaction=transaction,
                )
        now = self._clock.now()
        return tuple(_standing(row, now) for row in rows)
