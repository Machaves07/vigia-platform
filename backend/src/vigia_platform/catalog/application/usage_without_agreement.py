"""``catalog.usage_without_agreement``: aprobar el uso de una zona sin acuerdo firmado (A-144, 3).

Es una operación **propia**, separada de aprobar un acuerdo: nunca crea un acuerdo ni firmas que no
existen. Deja quién aprobó, por qué y cuándo en el expediente (``usage_approved_without_agreement``)
y en ``catalog.usage_approval_without_agreement``, y la compuerta de uso cita esa aprobación. El
riesgo lo asume la planta: el motivo es obligatorio, el coordinador y el gerente reciben un aviso
inmediato y «Sin acuerdo firmado» se ve hasta que se firme.

``approve(context, zone_id, reason_es)``, en una transacción y bajo la exclusión de la proyección de
la zona (la misma de la aprobación del acuerdo, antes de leer nada):

1. **Permiso** sobre la zona: ``APPROVAL_PERMISSION``, el de aprobar un acuerdo (decisión del dueño
   del 2026-12-16: lo aprueba el instalador). Cambiarlo es esa línea y sus pruebas.
2. **Motivo** de 10 a 500 caracteres por la política de texto libre.
3. Con el uso ya aprobado: si lo respalda un acuerdo, ``UsageApprovalConflict`` (no se cambia un
   acuerdo firmado por una aprobación sin él); si lo respalda otra aprobación sin acuerdo, la
   devuelve sin escribir nada. Si no consta **ningún** respaldo (``unrecorded``), se registra ahora:
   abre un intervalo contiguo y la zona no se interrumpe.
4. **Guardas** de BR-GOB-29 que siguen en pie: montaje aprobado y acta de comisionamiento cerrada.
5. El registro, la fila y la transición de la compuerta de uso, con su sobre firmado **sin**
   ``agreement_id``. ``zone_activated`` solo si la zona pasa a ``productive``.

Firmar después el acuerdo sigue su camino de siempre (``catalog.agreements``): abre otro intervalo
contiguo, la zona no se detiene y la marca desaparece. Ningún paso lee la hora del sistema.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from vigia_contracts.models.enumerations import GateStatus, ZoneMode

from vigia_platform.catalog.adapters.postgres.agreement_repository import (
    PostgresAgreementRepository,
)
from vigia_platform.catalog.adapters.postgres.usage_approval_repository import (
    PostgresUsageApprovalRepository,
    UsageApproval,
)
from vigia_platform.catalog.application.admission import CatalogRejected
from vigia_platform.catalog.application.gates import GateService, GateTransition, record_id_of
from vigia_platform.catalog.detail_codes import CatalogDetailCode
from vigia_platform.catalog.domain.enums import GateKind
from vigia_platform.catalog.domain.gates import UsageBasis, ZoneGateState
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import EscritorExpediente, RecordScope
from vigia_platform.shared.api.errors import ApiErrorCode
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.ids import uuid7
from vigia_platform.shared.outbox.publish import NewEvent
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = [
    "APPROVAL_PERMISSION",
    "USAGE_APPROVED_WITHOUT_AGREEMENT",
    "UsageApprovalConflict",
    "UsageApprovalResult",
    "UsageWithoutAgreementService",
]

APPROVAL_PERMISSION: Final = PermissionKey.COMMISSIONING_RUN
"""Quién puede aprobar sin acuerdo: el instalador, como el acuerdo (dueño, 2026-12-16)."""
USAGE_APPROVED_WITHOUT_AGREEMENT: Final = "usage_approved_without_agreement"


class UsageApprovalConflict(Exception):
    """El uso ya está aprobado con un acuerdo firmado: ``conflict`` sin ``detail_code``."""

    api_code: Final = ApiErrorCode.CONFLICT

    def __init__(self) -> None:
        super().__init__("el uso ya está aprobado con un acuerdo firmado")


@dataclass(frozen=True, slots=True)
class UsageApprovalResult:
    approval: UsageApproval
    state: ZoneGateState
    transition: GateTransition | None
    """``None`` si ya estaba aprobada así: no se escribió nada."""


@repository
class UsageWithoutAgreementService:
    """``POST /zones/{zone_id}/gates/usage/approval-without-agreement``."""

    def __init__(
        self,
        *,
        repository: PostgresUsageApprovalRepository,
        agreements: PostgresAgreementRepository,
        gates: GateService,
        writer: EscritorExpediente,
        clock: Clock,
        random_bytes: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self._repository = repository
        self._agreements = agreements
        self._gates = gates
        self._writer = writer
        self._clock = clock
        self._random_bytes = random_bytes

    def __repr__(self) -> str:
        return "UsageWithoutAgreementService()"

    async def approve(
        self, context: ScopeContext, zone_id: uuid.UUID, reason_es: object
    ) -> UsageApprovalResult:
        zone, authorized = await self._gates.zone(context, zone_id, APPROVAL_PERMISSION)
        if authorized.actor.role_in_use is None:  # ``authorize`` siempre lo fija.
            raise ResourceNotFound()
        reason = self._gates.reason(reason_es)
        writer_context = with_unit(authorized, ActorUnit.U03)
        approved_by = uuid.UUID(str(authorized.actor.id))

        async def approve(transaction: Transaction) -> UsageApprovalResult:
            state = await self._gates.locked_state(transaction, zone)
            backing = await self._gates.usage_backing(transaction, state)
            if state.usage.status is GateStatus.APPROVED and backing is not None:
                if backing.basis is UsageBasis.AGREEMENT:
                    raise UsageApprovalConflict
                if backing.basis is UsageBasis.WITHOUT_AGREEMENT:
                    existing = await self._repository.approval(
                        transaction, zone.zone_id, _record_id(state)
                    )
                    if existing is not None:
                        return UsageApprovalResult(existing, state, None)
            if state.mounting.status is not GateStatus.APPROVED:
                raise CatalogRejected(CatalogDetailCode.MOUNTING_GATE_PENDING)
            commissioning = await self._agreements.closed_commissioning_record(
                transaction, zone.zone_id
            )
            if commissioning is None:
                raise CatalogRejected(CatalogDetailCode.COMMISSIONING_RECORD_MISSING)
            approval_id = uuid7(self._clock, self._random_bytes)
            prepared = await self._gates.prepare_transition(
                transaction,
                writer_context,
                zone.zone_id,
                GateKind.USAGE,
                GateStatus.APPROVED,
                approval_id,
                agreement_backed=False,
            )
            at = prepared.at
            activates = (
                prepared.previous.resulting_mode is not ZoneMode.PRODUCTIVE
                and prepared.state.resulting_mode is ZoneMode.PRODUCTIVE
            )
            event = NewEvent(
                event_name="zone_activated",
                payload={
                    "zone_id": str(zone.zone_id),
                    "activated_at": format_timestamp(at),
                    "approval_id": str(approval_id),
                    "commissioning_record_id": str(commissioning),
                },
            )
            content: dict[str, Any] = {
                "approval_id": str(approval_id),
                "zone_id": str(zone.zone_id),
                "reason_es": reason,
                "commissioning_record_id": str(commissioning),
                "approved_by": str(approved_by),
                "approved_at": format_timestamp(at),
            }
            written = await self._writer.write(
                writer_context,
                USAGE_APPROVED_WITHOUT_AGREEMENT,
                content,
                scope=RecordScope(plant_id=zone.plant_id, zone_id=zone.zone_id),
                events=(event,) if activates else (),
                occurred_at=at,
                transaction=transaction,
            )
            approval = UsageApproval(
                approval_id=approval_id,
                organization_id=zone.organization_id,
                plant_id=zone.plant_id,
                zone_id=zone.zone_id,
                reason_es=reason,
                commissioning_record_id=commissioning,
                approved_by=approved_by,
                approved_at=at,
                ledger_record_id=record_id_of(written),
            )
            await self._repository.insert(transaction, approval)
            transition = await self._gates.commit_transition(transaction, writer_context, prepared)
            return UsageApprovalResult(approval, transition.state, transition)

        result: UsageApprovalResult = await self._gates.run(writer_context, approve)
        return result


def _record_id(state: ZoneGateState) -> uuid.UUID:
    record_id = state.usage.record_id
    if record_id is None:  # pragma: no cover - una compuerta aprobada siempre cita algo
        raise ResourceNotFound()
    return record_id
