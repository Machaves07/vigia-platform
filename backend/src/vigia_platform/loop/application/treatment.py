"""Tratamiento por estándar (TASK-619; V3.1 y V3.2 del plan de salida a productivo; BR-LAZ-13 a 17).

``treatment`` (``GET /loop/zones/{zone_id}/standards/{standard_id}/treatment``, con
``catalog.read`` sobre la zona como las demás lecturas del catálogo; TASK-623) y ``change``
(``PUT``, con ``catalog.manage``: el administrador, como los demás parámetros de la zona):

1. **Antes de la transacción**: el estándar declarado en la zona y visible para el contexto
   (``CatalogQueryPort.standard_at``; si no, ``ResourceNotFound``: un estándar de otra zona o de
   otra organización responde ``not_found``); el permiso sobre la zona (sin él, ``not_found`` con
   ``authorization_denied`` auditado); bajo
   concesión de proveedor, denegado como la configuración del lazo (escribe en el expediente del
   cliente). En ``change``, el tratamiento (``invalid_request`` si no es uno de los dos) y el motivo
   de 10 a 500 caracteres que pasa la política de texto libre (sin motivo o corto,
   ``loop_configuration_change_reason_required``, el mismo código de la configuración del lazo).
2. **En una sola transacción** (``change``): el candado **exclusivo** del tratamiento
   (``PostgresStandardTreatmentRepository.lock``); la versión vigente; ``effective_from`` = el
   reloj **de la base** **después** del candado (nunca antes de la cabeza de la cadena de la
   planta), un milisegundo por delante y nunca antes de la versión anterior
   (``next_effective_from``); **exactamente un** ``standard_treatment_set`` con
   usuario, motivo, versión anterior y nueva; la fila nueva. Si algo falla, no queda ni registro ni
   fila. Cada ``PUT`` deja su registro, también si repite el tratamiento vigente (es una decisión
   auditada con su motivo).

**Vale para hallazgos nuevos**: este módulo solo anexa versiones; la clasificación «Riesgo
controlado» la decide el consumidor de la proyección con la versión vigente en el ``received_at``
del hallazgo (``loop.domain.treatment.treatment_at``) y nunca toca un hallazgo ya recibido.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from vigia_contracts.models.enumerations import AcceptanceStatus

from vigia_platform.catalog.domain.ports import CatalogQueryPort
from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import (
    EscritorExpediente,
    LedgerDatabase,
    LedgerRejection,
    LedgerRejectionCode,
    Receipt,
    RecordScope,
)
from vigia_platform.ledger.free_text import (
    FreeTextField,
    FreeTextPolicyRegistry,
    FreeTextRejected,
    FreeTextRejection,
)
from vigia_platform.loop.adapters.postgres.treatment_repository import (
    PostgresStandardTreatmentRepository,
    StoredTreatment,
)
from vigia_platform.loop.config.parameters import ConfigurationRejected
from vigia_platform.loop.config.service import (
    ConfigurationRequestInvalid,
    ConfigurationUnavailable,
)
from vigia_platform.loop.detail_codes import LoopDetailCode
from vigia_platform.loop.domain.enums import StandardTreatment
from vigia_platform.loop.domain.treatment import (
    DEFAULT_TREATMENT,
    REASON_MAX_CHARS,
    REASON_MIN_CHARS,
    TreatmentVersion,
)
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext
from vigia_platform.shared.ids import uuid7
from vigia_platform.shared.signing.keys import format_timestamp, to_millisecond

__all__ = [
    "STANDARD_TREATMENT_SET",
    "StandardTreatmentService",
    "TreatmentView",
]

STANDARD_TREATMENT_SET: Final = "standard_treatment_set"
_REASON: Final = FreeTextField(
    STANDARD_TREATMENT_SET, "/reason", REASON_MIN_CHARS, REASON_MAX_CHARS
)


@dataclass(frozen=True, slots=True)
class TreatmentView:
    """El tratamiento vigente de un estándar de una zona; sin versiones, el de por defecto
    (``action_plan_required``, ``version`` 0 y sin autor)."""

    zone_id: uuid.UUID
    standard_id: uuid.UUID
    treatment: StandardTreatment
    version: int
    effective_from: datetime | None
    set_by: Mapping[str, Any] | None
    reason: str | None
    record_id: uuid.UUID | None


def _view(
    zone_id: uuid.UUID, standard_id: uuid.UUID, stored: StoredTreatment | None
) -> TreatmentView:
    if stored is None:
        return TreatmentView(
            zone_id=zone_id,
            standard_id=standard_id,
            treatment=DEFAULT_TREATMENT,
            version=0,
            effective_from=None,
            set_by=None,
            reason=None,
            record_id=None,
        )
    current = stored.current
    return TreatmentView(
        zone_id=current.zone_id,
        standard_id=current.standard_id,
        treatment=current.treatment,
        version=current.version,
        effective_from=current.effective_from,
        set_by=dict(stored.set_by),
        reason=stored.reason_es,
        record_id=current.record_id,
    )


def checked_treatment(value: object) -> StandardTreatment:
    """El tratamiento pedido; otro valor (o un tipo que no es cadena), ``invalid_request``."""
    if not isinstance(value, str):
        raise ConfigurationRequestInvalid("el tratamiento es una cadena")
    try:
        return StandardTreatment(value)
    except ValueError:
        raise ConfigurationRequestInvalid("tratamiento desconocido") from None


def checked_reason(free_text: FreeTextPolicyRegistry, reason: object) -> str:
    """El motivo NFC de 10 a 500 caracteres que pasa la política de texto libre."""
    if reason is None or (isinstance(reason, str) and not reason.strip()):
        raise ConfigurationRejected(LoopDetailCode.CONFIGURATION_CHANGE_REASON_REQUIRED)
    if not isinstance(reason, str):
        raise ConfigurationRequestInvalid("el motivo es una cadena")
    if len(reason.strip()) < REASON_MIN_CHARS:
        raise ConfigurationRejected(LoopDetailCode.CONFIGURATION_CHANGE_REASON_REQUIRED)
    try:
        return free_text.apply(reason, _REASON)
    except FreeTextRejected as rejected:
        if rejected.reason == FreeTextRejection.TOO_SHORT:
            raise ConfigurationRejected(
                LoopDetailCode.CONFIGURATION_CHANGE_REASON_REQUIRED
            ) from None
        raise ConfigurationRequestInvalid("motivo rechazado por la política") from None


def _written(written: Receipt | LedgerRejection) -> None:
    """Un rechazo o un duplicado revierten la transacción del llamador."""
    if isinstance(written, LedgerRejection):
        if written.code is LedgerRejectionCode.FREE_TEXT_REJECTED:
            raise ConfigurationRequestInvalid("texto libre rechazado por el expediente")
        if written.code is LedgerRejectionCode.IDEMPOTENCY_CONFLICT:
            raise ConfigurationUnavailable("standard_treatment_race")
        raise RuntimeError(f"standard_treatment_set rechazado: {written.code.value}")
    if written.status is not AcceptanceStatus.ACCEPTED:
        raise ConfigurationUnavailable("standard_treatment_race")


def _snapshot(context: ScopeContext) -> dict[str, Any]:
    """``UserSnapshot`` del actor: usuario, nombre en el instante y rol con el que actúa."""
    actor = context.actor
    if actor.role_in_use is None:
        raise ResourceNotFound()
    return {
        "user_id": str(actor.id),
        "display_name": actor.display_name_snapshot,
        "role_in_use": actor.role_in_use.value,
    }


class StandardTreatmentService:
    """Consultar y cambiar el tratamiento de un estándar de una zona."""

    def __init__(
        self,
        *,
        repository: PostgresStandardTreatmentRepository,
        database: LedgerDatabase,
        writer: EscritorExpediente,
        authorizer: Authorizer,
        catalog: CatalogQueryPort,
        free_text: FreeTextPolicyRegistry,
        clock: Clock,
        random_bytes: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self._repository = repository
        self._database = database
        self._writer = writer
        self._authorizer = authorizer
        self._catalog = catalog
        self._free_text = free_text
        self._clock = clock
        self._random_bytes = random_bytes

    def __repr__(self) -> str:
        return "StandardTreatmentService()"

    async def _authorized(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        standard_id: uuid.UUID,
        key: PermissionKey,
    ) -> tuple[ScopeContext, uuid.UUID]:
        """El contexto autorizado sobre la zona y su planta. Un estándar que no está declarado en
        la zona (o una zona fuera de alcance) responde como inexistente; sin ``key``
        (``catalog.read`` para leer, ``catalog.manage`` para cambiar), denegado; bajo concesión,
        denegado (``authorization_denied``)."""
        if (
            not isinstance(context, ScopeContext)
            or type(zone_id) is not uuid.UUID
            or type(standard_id) is not uuid.UUID
        ):
            raise ResourceNotFound()
        standard = await self._catalog.standard_at(context, zone_id, standard_id, self._now())
        resource = Resource.zone(context.organization_id, standard.plant_id, zone_id)
        authorized = await self._authorizer.authorize(context, key, resource)
        if authorized.concession_id is not None:
            await self._authorizer.deny(authorized, key, resource)
        return authorized, standard.plant_id

    def _now(self) -> datetime:
        return to_millisecond(self._clock.now())

    # --- consultar -------------------------------------------------------------------------------

    async def treatment(
        self, context: ScopeContext, zone_id: uuid.UUID, standard_id: uuid.UUID
    ) -> TreatmentView:
        """El tratamiento vigente (el de por defecto si el estándar no tiene ninguna versión)."""
        authorized, _plant_id = await self._authorized(
            context, zone_id, standard_id, PermissionKey.CATALOG_READ
        )
        async with self._database.transaction(authorized) as transaction:
            versions = await self._repository.versions(transaction, zone_id, standard_id)
        return _view(zone_id, standard_id, versions[-1] if versions else None)

    # --- cambiar ---------------------------------------------------------------------------------

    async def change(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        standard_id: uuid.UUID,
        *,
        treatment: object,
        reason: object,
    ) -> TreatmentView:
        """Anexa la versión siguiente con su registro; devuelve la que queda vigente."""
        authorized, plant_id = await self._authorized(
            context, zone_id, standard_id, PermissionKey.CATALOG_MANAGE
        )
        requested = checked_treatment(treatment)
        reason_text = checked_reason(self._free_text, reason)
        writer_context = with_unit(authorized, ActorUnit.U04)
        async with self._database.transaction(writer_context) as transaction:
            await self._repository.lock(transaction, zone_id, standard_id, exclusive=True)
            versions = await self._repository.versions(transaction, zone_id, standard_id)
            last = versions[-1] if versions else None
            previous = DEFAULT_TREATMENT if last is None else last.current.treatment
            # El reloj de la base **después** del candado y sin retroceder (TASK-619, B5): el
            # mismo reloj que fija el ``received_at`` de los hallazgos con los que se compara.
            effective_from = await self._repository.next_effective_from(
                transaction, plant_id, None if last is None else last.current.effective_from
            )
            record_id = uuid7(self._clock, self._random_bytes)
            set_by = _snapshot(writer_context)
            stored = StoredTreatment(
                organization_id=writer_context.organization_id,
                plant_id=plant_id,
                current=TreatmentVersion(
                    zone_id=zone_id,
                    standard_id=standard_id,
                    version=1 if last is None else last.current.version + 1,
                    treatment=requested,
                    effective_from=effective_from,
                    record_id=record_id,
                ),
                set_by=set_by,
                reason_es=reason_text,
            )
            content = {
                "change_id": str(uuid7(self._clock, self._random_bytes)),
                "zone_id": str(zone_id),
                "standard_id": str(standard_id),
                "version": stored.current.version,
                "treatment": requested.value,
                "previous_treatment": previous.value,
                "reason": reason_text,
                "set_by": set_by,
                "effective_from": format_timestamp(effective_from),
                "applies_to_new_findings_only": True,
            }
            written = await self._writer.write(
                writer_context,
                STANDARD_TREATMENT_SET,
                content,
                scope=RecordScope(plant_id=plant_id, zone_id=zone_id),
                occurred_at=effective_from,
                transaction=transaction,
                record_id=record_id,
            )
            _written(written)
            await self._repository.insert(transaction, stored)
        return _view(zone_id, standard_id, stored)
