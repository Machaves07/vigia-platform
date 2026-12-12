"""La imagen de la foto del hallazgo (TASK-589; A-128 §6; A-112 «Precisiones del 13-11»; A-88).

``FindingPhotoReader.image(context, finding_state_id, photo_id)``, en este orden, con **una**
entrada ``finding_photo_read`` por petición (en la cadena de la organización del contexto):

1. **El hallazgo** (``FindingDetailService.visible_subject``, los pasos del detalle):
   ``findings.read`` sobre su zona y compuerta de uso aprobada en el instante del hecho.
   Invisible → ``denied`` sin zona y ``ResourceNotFound``; sin compuerta legible → ``error`` y
   ``FindingGateUnavailable`` (503, fallo cerrado).
2. **La imagen**: ``evidence.read`` sobre la zona del hallazgo, como ``POST
   /evidence/{evidence_id}/read-url``. Sin ella → ``denied`` y ``ResourceNotFound`` (nunca
   ``forbidden``, BR-NUC-09).
3. **La foto** (una transacción con el contexto autorizado): los registros del hallazgo (los
   tramos del episodio o el anclaje) y, por ``FindingPhotoPort.finding_image``, la foto solo si es
   ``productive``, está viva, es de la planta y la zona del hallazgo y es de uno de sus registros
   (mismo ``record_id`` del nodo, episodio y tramo). Una foto ajena, de otra zona,
   ``commissioning``, vencida o sin imagen → ``denied`` y ``ResourceNotFound``.
4. **Integridad**: con los bytes, la ``sha256`` y el tamaño se recalculan **antes** de servir; si
   no coinciden → ``error`` y ``FindingPhotoIntegrityFailed`` (nada se sirve).
5. **Auditoría en la misma transacción** que la lectura de los bytes: se confirma con ella antes de
   devolverlos; si la entrada falla, la transacción se revierte y no sale ningún byte.

Las denegaciones de los pasos 1 y 2 van en su propia transacción y no dependen de la base (como
``authorization_denied``): si su entrada no se escribe, la respuesta sigue siendo ``not_found``.
La petición que la cadena deniega antes de la ruta (sin ``findings.read``) deja su
``finding_photo_read`` ``denied`` por ``gate_denied``. Nunca bytes, suma ni tamaño en registros,
métricas o trazas (NFR-GOB-25). Ningún paso lee la hora del sistema: el reloj es el del puerto.

**La secuencia de un registro** (TASK-621, A-128 §5 y §6; para el reproductor de TASK-624):
``sequence(context, finding_state_id, record_id)`` sigue los mismos pasos 1 y 2 con el
recurso ``finding_photo_sequence`` (el ``platform_record_id`` del registro) y, en una
transacción, lee las fotos del registro (si es uno de los del hallazgo) con sus bytes, por
``photo_index`` y como mucho 21, y las da en el orden de ``photo_order`` (por la hora presentada
del cuadro, O-77). La integridad se recalcula **foto a foto**: una que no tiene
su ``sha256`` o su tamaño sale sin imagen y con su aviso (``integrity_failed``); las demás sí.
**Una sola** entrada ``finding_photo_read`` por petición, en la transacción de la lectura,
con la lista de ``photo_id`` servidos (``filters.photo_ids``) y los retenidos por integridad
(``filters.integrity_failed``): ``success``, ``error`` si alguna no coincide, ``denied`` si el
registro no es del hallazgo o no tiene fotos (``not_found``). En zona unipersonal ``frame_at``
sale agregada a la ventana de la zona (BR-LAZ-06).
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Protocol

from pydantic import JsonValue

from vigia_platform.fleet.application.episode_photo_read import image_outcome
from vigia_platform.fleet.application.finding_photos import FindingPhotoPort, SequencePhoto
from vigia_platform.identity.authz.authorize import Resource, ResourceNotFound
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.audit_writer import (
    AuditOperation,
    AuditOutcome,
    AuditWriter,
    ResourceRef,
)
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.loop.application.detail import (
    FindingDetailService,
    FindingGateUnavailable,
    photo_order,
)
from vigia_platform.loop.domain.time_aggregation import presented
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.observability.logging import get_logger, log_context

__all__ = [
    "RESOURCE_KIND",
    "SEQUENCE_RESOURCE_KIND",
    "FindingPhotoIntegrityFailed",
    "FindingPhotoReader",
    "PhotoAuthorizer",
    "SequenceItem",
    "ServedFindingPhoto",
    "ServedSequence",
]

RESOURCE_KIND: Final = "finding_photo"
"""``resource_ref.kind`` de la auditoría y de la autorización."""
SEQUENCE_RESOURCE_KIND: Final = "finding_photo_sequence"
"""``resource_ref.kind`` de la lectura de la secuencia: el ``platform_record_id`` del registro."""

_EVIDENCE: Final = PermissionKey.EVIDENCE_READ

_log = get_logger("loop.finding_photo")


class FindingPhotoIntegrityFailed(Exception):
    """Los bytes guardados no tienen la suma o el tamaño de la fila: no se sirve nada."""

    def __init__(self) -> None:
        super().__init__("la foto del hallazgo no coincide con su suma")


class PhotoAuthorizer(Protocol):
    """``AuthorizationPort.authorize`` (``identity.authz.authorize.Authorizer``)."""

    async def authorize(
        self, context: ScopeContext, key: PermissionKey | str, resource: Resource
    ) -> ScopeContext: ...


@dataclass(frozen=True, slots=True)
class ServedFindingPhoto:
    """Los bytes que se sirven, ya verificados contra la fila."""

    data: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class SequenceItem:
    """Una foto de la secuencia, ya verificada: ``data`` solo si su suma y su tamaño coinciden."""

    photo_id: uuid.UUID
    photo_index: int
    photo_role: str
    camera_id: uuid.UUID | None
    frame_at: datetime | None
    """Presentada: agregada a la ventana en zona unipersonal (BR-LAZ-06)."""
    width: int | None
    height: int | None
    sha256: str | None
    data: bytes | None = field(repr=False)
    image_absent_reason: str | None
    integrity_failed: bool


@dataclass(frozen=True, slots=True)
class ServedSequence:
    """La secuencia de un registro, en el orden de ``photo_order``, con su entrada ya confirmada."""

    record_id: uuid.UUID
    time_aggregated: bool
    photos: tuple[SequenceItem, ...]


@dataclass(frozen=True, slots=True)
class _Place:
    plant_id: uuid.UUID
    zone_id: uuid.UUID


@repository
class FindingPhotoReader:
    """``GET /loop/findings/{finding_state_id}/photos/{photo_id}/image``."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        subjects: FindingDetailService,
        authorizer: PhotoAuthorizer,
        audit: AuditWriter,
        photos: FindingPhotoPort,
    ) -> None:
        self._database = database
        self._subjects = subjects
        self._authorizer = authorizer
        self._audit = audit
        self._photos = photos

    def __repr__(self) -> str:
        return "FindingPhotoReader()"

    async def image(
        self, context: ScopeContext, finding_state_id: uuid.UUID, photo_id: uuid.UUID
    ) -> ServedFindingPhoto:
        """Los bytes de la foto, con su entrada ``finding_photo_read`` ya confirmada."""
        if type(finding_state_id) is not uuid.UUID or type(photo_id) is not uuid.UUID:
            raise ResourceNotFound()
        try:
            _seen, subject = await self._subjects.visible_subject(context, finding_state_id)
        except ResourceNotFound:
            await self._rejected(context, photo_id, None, AuditOutcome.DENIED)
            raise
        except FindingGateUnavailable:
            await self._rejected(context, photo_id, None, AuditOutcome.ERROR)
            raise
        place = _Place(_uuid(subject["plant_id"]), _uuid(subject["zone_id"]))
        resource = Resource(
            _uuid(subject["organization_id"]),
            RESOURCE_KIND,
            photo_id,
            plant_id=place.plant_id,
            zone_id=place.zone_id,
        )
        try:
            authorized = await self._authorizer.authorize(context, _EVIDENCE, resource)
        except ResourceNotFound:
            await self._rejected(context, photo_id, place, AuditOutcome.DENIED)
            raise
        async with self._database.transaction(authorized) as transaction:
            record_ids = await self._subjects.segment_record_ids(transaction, subject)
            stored = await self._photos.finding_image(
                transaction,
                photo_id,
                plant_id=place.plant_id,
                zone_id=place.zone_id,
                record_ids=record_ids,
            )
            outcome = image_outcome(stored)
            # La entrada se escribe en la transacción de la lectura y se confirma con ella: si
            # falla, la transacción se revierte y la excepción sale antes de servir un byte.
            await self._audit.append(
                authorized,
                AuditOperation.FINDING_PHOTO_READ,
                outcome=outcome,
                plant_id=place.plant_id,
                zone_id=place.zone_id,
                resource=ResourceRef(RESOURCE_KIND, photo_id),
                transaction=transaction,
            )
        if outcome is AuditOutcome.DENIED or stored is None or stored.data is None:
            raise ResourceNotFound()
        if outcome is not AuditOutcome.SUCCESS:
            with log_context(zone_id=place.zone_id):
                _log.error("la foto del hallazgo no coincide con su suma: no se sirve")
            raise FindingPhotoIntegrityFailed()
        return ServedFindingPhoto(data=stored.data)

    async def sequence(
        self, context: ScopeContext, finding_state_id: uuid.UUID, record_id: uuid.UUID
    ) -> ServedSequence:
        """Las fotos del registro ``record_id`` del hallazgo, en el orden de ``photo_order``, con
        **una** entrada ``finding_photo_read`` ya confirmada."""
        if type(finding_state_id) is not uuid.UUID or type(record_id) is not uuid.UUID:
            raise ResourceNotFound()
        try:
            _seen, subject = await self._subjects.visible_subject(context, finding_state_id)
        except ResourceNotFound:
            await self._sequence_rejected(context, record_id, None, AuditOutcome.DENIED)
            raise
        except FindingGateUnavailable:
            await self._sequence_rejected(context, record_id, None, AuditOutcome.ERROR)
            raise
        place = _Place(_uuid(subject["plant_id"]), _uuid(subject["zone_id"]))
        resource = Resource(
            _uuid(subject["organization_id"]),
            SEQUENCE_RESOURCE_KIND,
            record_id,
            plant_id=place.plant_id,
            zone_id=place.zone_id,
        )
        try:
            authorized = await self._authorizer.authorize(context, _EVIDENCE, resource)
        except ResourceNotFound:
            await self._sequence_rejected(context, record_id, place, AuditOutcome.DENIED)
            raise
        single = bool(subject["single_occupancy_zone"])
        window = int(subject["aggregation_window_minutes"])
        async with self._database.transaction(authorized) as transaction:
            record_ids = await self._subjects.segment_record_ids(transaction, subject)
            stored = await self._photos.record_sequence(
                transaction,
                record_id,
                plant_id=place.plant_id,
                zone_id=place.zone_id,
                record_ids=record_ids,
            )
            presented_items = (_sequence_item(p, single=single, window=window) for p in stored)
            items = tuple(sorted(presented_items, key=photo_order))
            served: list[JsonValue] = [str(i.photo_id) for i in items if i.data is not None]
            withheld: list[JsonValue] = [str(i.photo_id) for i in items if i.integrity_failed]
            if not items:
                outcome = AuditOutcome.DENIED
            else:
                outcome = AuditOutcome.ERROR if withheld else AuditOutcome.SUCCESS
            # Una sola entrada, en la transacción de la lectura y confirmada con ella: si falla,
            # se revierte y no sale ningún byte.
            await self._audit.append(
                authorized,
                AuditOperation.FINDING_PHOTO_READ,
                outcome=outcome,
                plant_id=place.plant_id,
                zone_id=place.zone_id,
                resource=ResourceRef(SEQUENCE_RESOURCE_KIND, record_id),
                filters={"photo_ids": served, "integrity_failed": withheld},
                result_count=len(served),
                transaction=transaction,
            )
        if not items:
            raise ResourceNotFound()
        if withheld:
            with log_context(zone_id=place.zone_id):
                _log.error("fotos de la secuencia que no coinciden con su suma: no se sirven")
        return ServedSequence(record_id=record_id, time_aggregated=single, photos=items)

    async def sequence_gate_denied(self, context: ScopeContext, record_id: uuid.UUID) -> None:
        """La entrada ``denied`` de una secuencia que la cadena denegó antes de la ruta."""
        await self._sequence_rejected(context, record_id, None, AuditOutcome.DENIED)

    async def _sequence_rejected(
        self,
        context: ScopeContext,
        record_id: uuid.UUID,
        place: _Place | None,
        outcome: AuditOutcome,
    ) -> None:
        """``finding_photo_read`` de una secuencia sin servir, en su propia transacción."""
        try:
            await self._audit.append(
                context,
                AuditOperation.FINDING_PHOTO_READ,
                outcome=outcome,
                plant_id=None if place is None else place.plant_id,
                zone_id=None if place is None else place.zone_id,
                resource=ResourceRef(SEQUENCE_RESOURCE_KIND, record_id),
                filters={"photo_ids": [], "integrity_failed": []},
                result_count=0,
            )
        except Exception:
            _log.exception("no se pudo auditar finding_photo_read de una secuencia sin servir")

    async def gate_denied(self, context: ScopeContext, photo_id: uuid.UUID) -> None:
        """La entrada ``denied`` de una petición que la cadena denegó antes de la ruta (sin
        ``findings.read``). Sin zona: la petición no llegó a ver el hallazgo."""
        await self._rejected(context, photo_id, None, AuditOutcome.DENIED)

    async def _rejected(
        self,
        context: ScopeContext,
        photo_id: uuid.UUID,
        place: _Place | None,
        outcome: AuditOutcome,
    ) -> None:
        """``finding_photo_read`` sin servir, en su propia transacción; sin base, no cambia nada."""
        try:
            await self._audit.append(
                context,
                AuditOperation.FINDING_PHOTO_READ,
                outcome=outcome,
                plant_id=None if place is None else place.plant_id,
                zone_id=None if place is None else place.zone_id,
                resource=ResourceRef(RESOURCE_KIND, photo_id),
            )
        except Exception:
            # Como ``authorization_denied``: la denegación no depende de la base.
            _log.exception("no se pudo auditar finding_photo_read sin servir")


def _intact(photo: SequencePhoto) -> bool:
    """La suma y el tamaño de la fila coinciden con los bytes, recalculados aquí."""
    data = photo.data
    return (
        data is not None
        and photo.size_bytes == len(data)
        and photo.sha256 == hashlib.sha256(data).hexdigest()
    )


def _sequence_item(photo: SequencePhoto, *, single: bool, window: int) -> SequenceItem:
    intact = photo.data is not None and _intact(photo)
    frame_at = photo.frame_at
    return SequenceItem(
        photo_id=photo.photo_id,
        photo_index=photo.photo_index,
        photo_role=photo.photo_role,
        camera_id=photo.camera_id,
        frame_at=None
        if frame_at is None
        else presented(frame_at, single_occupancy=single, window_minutes=window),
        width=photo.width,
        height=photo.height,
        sha256=photo.sha256 if intact else None,
        data=photo.data if intact else None,
        image_absent_reason=photo.image_absent_reason,
        integrity_failed=photo.data is not None and not intact,
    )


def _uuid(value: Any) -> uuid.UUID:
    return value if type(value) is uuid.UUID else uuid.UUID(str(value))
