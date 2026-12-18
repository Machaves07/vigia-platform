"""Las rutas del control temporal y de las soluciones en curso (A-143; entrega 7, 7D).

- ``POST /loop/actions/{action_id}/interim-controls`` (``actions.manage`` sobre la zona de la
  acción): ``works_on_site`` (quien registra lo comprobó en el sitio), ``protection`` y ``missing``
  de sus listas, con su texto solo en ``other``, ``review_days`` (opcional: 15 por defecto y 30 como
  máximo), ``photo`` (opcional: su foto, ya subida, que se registra **con** el control o no se
  registra) y, para **revisar**, ``previous_control_id`` con el último control. ``201`` con el
  control, el estado del hallazgo y la fecha de la acción, que **no cambian**.
- ``GET /loop/zones/{zone_id}/solutions`` (``findings.read`` sobre la zona): lo que tiene una
  acción sin cerrar, primero lo vencido, con qué protege hoy y cuándo se revisa.

Rechazos con ``detail_code`` (400 ``invalid_request`` salvo que se diga):
``loop_interim_control_not_working`` (no funciona, o no se comprobó: no hay control que registrar),
``loop_interim_control_review_out_of_range``, ``loop_blocked_vocabulary_term``,
``loop_person_attribution_detected``, los de su foto (``loop_attachment_*`` y
``loop_evidence_entries_limit_reached``) y ``loop_transition_not_allowed`` (409 ``conflict``: la
acción ya no es la vigente, u otra persona registró un control entre medias). Una acción o una zona
inexistente, de otra organización o fuera del alcance responde ``not_found``.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.loop.adapters.attachments.rules import (
    AttachmentRejected,
    AttachmentSchemaInvalid,
)
from vigia_platform.loop.adapters.http.actions_routes import (
    EvidenceAttachmentBody,
    attachment_claim,
    attachment_verifier,
)
from vigia_platform.loop.adapters.http.attachment_routes import rejection_error, unavailable_error
from vigia_platform.loop.adapters.http.services import LoopHttp, installed, loop_http
from vigia_platform.loop.application.actions import ActionRejected, ActionRequestInvalid
from vigia_platform.loop.application.evidence import (
    DESCRIPTION_MAX_CHARS,
    DESCRIPTION_MIN_CHARS,
    ROLE_MAX_CHARS,
)
from vigia_platform.loop.application.interim_control import (
    DETAIL_MAX_CHARS,
    DETAIL_MIN_CHARS,
    ControlPhoto,
    InterimControlResult,
)
from vigia_platform.loop.application.solutions import Solution, SolutionControl, ZoneSolutions
from vigia_platform.loop.detail_codes import HTTP_STATUS_BY_DETAIL_CODE, LoopDetailCode
from vigia_platform.loop.domain.enums import (
    DefinitiveSolutionMissing,
    FindingLifecycleState,
    InterimProtection,
)
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.signing.keys import format_timestamp
from vigia_platform.shared.storage import StorageUnavailable

__all__ = [
    "INTERIM_CONTROLS_PATH",
    "SOLUTIONS_PATH",
    "ControlPhotoBody",
    "InterimControlBody",
    "InterimControlOut",
    "SolutionOut",
    "ZoneSolutionsOut",
    "interim_control_router",
]

INTERIM_CONTROLS_PATH: Final = "/loop/actions/{action_id}/interim-controls"
SOLUTIONS_PATH: Final = "/loop/zones/{zone_id}/solutions"
_MANAGE: Final = PermissionKey.ACTIONS_MANAGE.value
_READ: Final = PermissionKey.FINDINGS_READ.value
_CODES: Final = (
    LoopDetailCode.INTERIM_CONTROL_NOT_WORKING.value,
    LoopDetailCode.INTERIM_CONTROL_REVIEW_OUT_OF_RANGE.value,
    LoopDetailCode.BLOCKED_VOCABULARY_TERM.value,
    LoopDetailCode.PERSON_ATTRIBUTION_DETECTED.value,
    LoopDetailCode.TRANSITION_NOT_ALLOWED.value,
    LoopDetailCode.ATTACHMENT_TYPE_NOT_ALLOWED.value,
    LoopDetailCode.ATTACHMENT_METADATA_NOT_ALLOWED.value,
    LoopDetailCode.ATTACHMENT_TOO_LARGE.value,
    LoopDetailCode.ATTACHMENT_HASH_MISMATCH.value,
    LoopDetailCode.ATTACHMENT_DECLARATION_MISSING.value,
    LoopDetailCode.EVIDENCE_ENTRIES_LIMIT_REACHED.value,
)

Services = Annotated[LoopHttp, Depends(loop_http)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ControlPhotoBody(_Strict):
    """La foto del control, ya subida con la concesión de la acción."""

    attachment: EvidenceAttachmentBody
    description: StrictStr = Field(
        min_length=DESCRIPTION_MIN_CHARS, max_length=DESCRIPTION_MAX_CHARS
    )
    """Qué muestra."""
    performed_by_role: StrictStr = Field(min_length=1, max_length=ROLE_MAX_CHARS)
    """Con qué cargo se tomó (un cargo, jamás un nombre). La hora la pone el servidor."""


class InterimControlBody(_Strict):
    """Qué protege mientras tanto, qué falta y cuándo se revisa."""

    works_on_site: StrictBool
    """Quien lo registra comprobó en el sitio que funciona; con ``false`` no se registra nada."""
    protection: InterimProtection
    protection_detail: StrictStr | None = Field(
        default=None, min_length=DETAIL_MIN_CHARS, max_length=DETAIL_MAX_CHARS
    )
    """Solo con ``other``, y entonces obligatorio. Nunca nombra a la persona observada."""
    missing: DefinitiveSolutionMissing
    missing_detail: StrictStr | None = Field(
        default=None, min_length=DETAIL_MIN_CHARS, max_length=DETAIL_MAX_CHARS
    )
    """Solo con ``other``, y entonces obligatorio."""
    review_days: StrictInt | None = None
    """En cuántos días naturales se revisa; sin él, los de por defecto de la planta."""
    photo: ControlPhotoBody | None = None
    """Su foto, si la lleva. Enseña qué protege hoy: no es evidencia de la solución definitiva."""
    previous_control_id: uuid.UUID | None = None
    """El control que esta revisión sustituye: el último de la acción. Nulo en el primero."""


class InterimControlOut(_Strict):
    finding_state_id: uuid.UUID
    action_id: uuid.UUID
    control_id: uuid.UUID
    previous_control_id: uuid.UUID | None
    record_id: uuid.UUID
    lifecycle_state: FindingLifecycleState
    """El de antes: el control no lo cambia."""
    due_at: str | None
    """La fecha de la acción, la de antes."""
    review_due_at: str
    """El inicio, en la planta, del día en que se revisa."""
    verified_at: str
    """Exacta, o el inicio de la ventana de agregación si la zona es unipersonal."""
    time_aggregated: bool


class SolutionControlOut(_Strict):
    control_id: uuid.UUID
    protection: InterimProtection
    protection_detail: str | None
    missing: DefinitiveSolutionMissing
    missing_detail: str | None
    verified_day: date
    review_day: date
    review_late: bool
    """Pasó el día de la revisión y nadie la hizo; ese mismo día todavía está a tiempo."""


class SolutionOut(_Strict):
    finding_state_id: uuid.UUID
    subject_kind: str
    lifecycle_state: FindingLifecycleState
    occurred_at: str
    time_aggregated: bool
    action_id: uuid.UUID
    action_type: str
    summary: str
    """El principio de lo que se hará; el texto entero, en el detalle."""
    assignee_display_name: str | None
    """El responsable de la acción: un usuario de la plataforma, nunca una persona observada."""
    due_day: date
    overdue: bool
    """También con un control temporal."""
    control: SolutionControlOut | None
    """El último control de la acción vigente; ``null`` si no tiene."""
    replaced_action_control: bool
    """Lo tenía la acción que esta sustituyó: hay que volver a comprobarlo."""


class ZoneSolutionsOut(_Strict):
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    items: tuple[SolutionOut, ...]
    truncated: bool


def control_view(result: InterimControlResult) -> InterimControlOut:
    return InterimControlOut(
        finding_state_id=result.finding_state_id,
        action_id=result.action_id,
        control_id=result.control_id,
        previous_control_id=result.previous_control_id,
        record_id=result.record_id,
        lifecycle_state=result.lifecycle_state,
        due_at=None if result.due_at is None else format_timestamp(result.due_at),
        review_due_at=format_timestamp(result.review_due_at),
        verified_at=format_timestamp(result.presented_at),
        time_aggregated=result.time_aggregated,
    )


def _control_out(control: SolutionControl | None) -> SolutionControlOut | None:
    if control is None:
        return None
    return SolutionControlOut(
        control_id=control.control_id,
        protection=control.protection,
        protection_detail=control.protection_detail,
        missing=control.missing,
        missing_detail=control.missing_detail,
        verified_day=control.verified_day,
        review_day=control.review_day,
        review_late=control.review_late,
    )


def _solution_out(item: Solution) -> SolutionOut:
    return SolutionOut(
        finding_state_id=item.finding_state_id,
        subject_kind=item.subject_kind,
        lifecycle_state=item.lifecycle_state,
        occurred_at=format_timestamp(item.occurred_at),
        time_aggregated=item.time_aggregated,
        action_id=item.action_id,
        action_type=item.action_type,
        summary=item.summary,
        assignee_display_name=item.assignee_display_name,
        due_day=item.due_day,
        overdue=item.overdue,
        control=_control_out(item.control),
        replaced_action_control=item.replaced_action_control,
    )


def solutions_view(found: ZoneSolutions) -> ZoneSolutionsOut:
    return ZoneSolutionsOut(
        zone_id=found.zone_id,
        plant_id=found.plant_id,
        items=tuple(_solution_out(item) for item in found.items),
        truncated=found.truncated,
    )


def interim_control_router() -> APIRouter:
    router = APIRouter(tags=["lazo"])

    @router.post(
        INTERIM_CONTROLS_PATH,
        status_code=201,
        dependencies=[requires(_MANAGE, detail_codes=_CODES), Depends(exact_query())],
        summary="Registra el control temporal de una acción, o su revisión",
    )
    async def record_interim_control(
        action_id: uuid.UUID,
        body: InterimControlBody,
        request: Request,
        response: Response,
        services: Services,
    ) -> InterimControlOut:
        no_store(response)
        try:
            result = await installed(services.interim_controls).record(
                request_context(request),
                action_id,
                works_on_site=body.works_on_site,
                protection=body.protection,
                protection_detail=body.protection_detail,
                missing=body.missing,
                missing_detail=body.missing_detail,
                review_days=body.review_days,
                photo=None
                if body.photo is None
                else ControlPhoto(
                    attachment=attachment_claim(body.photo.attachment),
                    description=body.photo.description,
                    performed_by_role=body.photo.performed_by_role,
                ),
                verifier=None
                if body.photo is None
                else attachment_verifier(request, (body.photo.attachment,)),
                previous_control_id=body.previous_control_id,
            )
        except ActionRejected as rejected:
            code, _status = HTTP_STATUS_BY_DETAIL_CODE[rejected.detail_code]
            raise ApiError(
                code, detail_code=rejected.detail_code.value, rejection=rejected.hint
            ) from None
        except AttachmentRejected as error:
            raise rejection_error(error) from None
        except (ActionRequestInvalid, AttachmentSchemaInvalid):
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        except StorageUnavailable as error:
            raise unavailable_error(error) from None
        return control_view(result)

    @router.get(
        SOLUTIONS_PATH,
        dependencies=[requires(_READ), Depends(exact_query())],
        summary="Las soluciones en curso de una zona: qué protege hoy y cuándo vence",
    )
    async def read_solutions(
        zone_id: uuid.UUID, request: Request, response: Response, services: Services
    ) -> ZoneSolutionsOut:
        no_store(response)
        return solutions_view(
            await installed(services.solutions).of_zone(request_context(request), zone_id)
        )

    return router
