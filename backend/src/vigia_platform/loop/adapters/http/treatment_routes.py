"""Las dos rutas del tratamiento por estándar (TASK-619; V3.2 del plan de salida a productivo).

- ``GET /loop/zones/{zone_id}/standards/{standard_id}/treatment`` (``catalog.read`` sobre la
  zona, como las demás lecturas del catálogo; TASK-623): ``200`` con el tratamiento vigente; sin
  ninguna versión, ``action_plan_required`` con ``version`` 0 y sin autor.
- ``PUT`` (``catalog.manage``): ``treatment`` (``action_plan_required`` o ``controlled_risk``) y
  ``reason`` (10 a 500 caracteres). ``200`` con la versión nueva, vigente desde el instante del
  servidor al guardar y solo para hallazgos **nuevos**; deja ``standard_treatment_set`` en el
  expediente de la planta. Sin motivo o corto, ``loop_configuration_change_reason_required``
  (``invalid_request`` con su ``detail_code``, como la configuración del lazo); un tratamiento
  desconocido o un cuerpo fuera del esquema estricto, ``invalid_request``.

Un estándar que no está declarado en la zona, una zona de otra organización o fuera del alcance
responden ``not_found``; sin la clave de la ruta (``catalog.read`` para leer, ``catalog.manage``
para cambiar), también ``not_found`` (la regla de toda la plataforma: el ``Authorizer`` audita
``authorization_denied`` y responde como inexistente). Bajo concesión de proveedor, las dos se
deniegan igual: el tratamiento es del lazo del cliente, como su configuración.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, StrictStr

from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.loop.adapters.http.services import LoopHttp, installed, loop_http
from vigia_platform.loop.application.treatment import TreatmentView
from vigia_platform.loop.config.parameters import ConfigurationRejected
from vigia_platform.loop.config.service import ConfigurationRequestInvalid
from vigia_platform.loop.detail_codes import HTTP_STATUS_BY_DETAIL_CODE, LoopDetailCode
from vigia_platform.loop.domain.enums import StandardTreatment
from vigia_platform.loop.domain.treatment import REASON_MAX_CHARS, REASON_MIN_CHARS
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = ["TREATMENT_PATH", "TreatmentChangeBody", "TreatmentOut", "treatment_router"]

_MANAGE: Final = PermissionKey.CATALOG_MANAGE.value
_READ: Final = PermissionKey.CATALOG_READ.value
_PUT_DETAIL_CODES: Final = (LoopDetailCode.CONFIGURATION_CHANGE_REASON_REQUIRED.value,)
TREATMENT_PATH: Final = "/loop/zones/{zone_id}/standards/{standard_id}/treatment"

Services = Annotated[LoopHttp, Depends(loop_http)]


def _change_schema(schema: dict[str, Any]) -> None:
    """Publica los valores y los límites para U-05 sin adelantar los rechazos del servicio (sus
    ``detail_code`` de A-68)."""
    properties = schema["properties"]
    properties["treatment"]["enum"] = [value.value for value in StandardTreatment]
    reason = next(item for item in properties["reason"]["anyOf"] if item.get("type") == "string")
    reason.update(minLength=REASON_MIN_CHARS, maxLength=REASON_MAX_CHARS)


class TreatmentChangeBody(BaseModel):
    """El tratamiento nuevo y el motivo."""

    model_config = ConfigDict(strict=True, extra="forbid", json_schema_extra=_change_schema)

    treatment: StrictStr
    """``action_plan_required`` o ``controlled_risk``."""
    reason: StrictStr | None = None
    """Motivo del cambio, de 10 a 500 caracteres (obligatorio)."""


class SetByOut(BaseModel):
    user_id: uuid.UUID
    display_name: str
    role_in_use: str


class TreatmentOut(BaseModel):
    zone_id: uuid.UUID
    standard_id: uuid.UUID
    treatment: StandardTreatment
    version: int
    """0 sin ninguna versión (el tratamiento de por defecto)."""
    effective_from: str | None
    set_by: SetByOut | None
    reason: str | None
    record_id: uuid.UUID | None
    """El registro ``standard_treatment_set`` de la versión vigente."""


def view(found: TreatmentView) -> TreatmentOut:
    set_by = found.set_by
    return TreatmentOut(
        zone_id=found.zone_id,
        standard_id=found.standard_id,
        treatment=found.treatment,
        version=found.version,
        effective_from=(
            None if found.effective_from is None else format_timestamp(found.effective_from)
        ),
        set_by=(
            None
            if set_by is None
            else SetByOut(
                user_id=uuid.UUID(str(set_by["user_id"])),
                display_name=str(set_by["display_name"]),
                role_in_use=str(set_by["role_in_use"]),
            )
        ),
        reason=found.reason,
        record_id=found.record_id,
    )


def treatment_router() -> APIRouter:
    router = APIRouter(tags=["lazo"])

    @router.get(
        TREATMENT_PATH,
        dependencies=[requires(_READ), Depends(exact_query())],
        summary="Tratamiento vigente de un estándar de la zona",
    )
    async def standard_treatment(
        zone_id: uuid.UUID,
        standard_id: uuid.UUID,
        request: Request,
        response: Response,
        services: Services,
    ) -> TreatmentOut:
        no_store(response)
        found = await installed(services.treatment).treatment(
            request_context(request), zone_id, standard_id
        )
        return view(found)

    @router.put(
        TREATMENT_PATH,
        dependencies=[
            requires(_MANAGE, detail_codes=_PUT_DETAIL_CODES),
            Depends(exact_query()),
        ],
        summary="Cambia el tratamiento de un estándar de la zona con motivo (hallazgos nuevos)",
    )
    async def change_standard_treatment(
        zone_id: uuid.UUID,
        standard_id: uuid.UUID,
        body: TreatmentChangeBody,
        request: Request,
        response: Response,
        services: Services,
    ) -> TreatmentOut:
        no_store(response)
        try:
            changed = await installed(services.treatment).change(
                request_context(request),
                zone_id,
                standard_id,
                treatment=body.treatment,
                reason=body.reason,
            )
        except ConfigurationRejected as rejected:
            code, _status = HTTP_STATUS_BY_DETAIL_CODE[rejected.detail_code]
            raise ApiError(code, detail_code=rejected.detail_code.value) from None
        except ConfigurationRequestInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        return view(changed)

    return router
