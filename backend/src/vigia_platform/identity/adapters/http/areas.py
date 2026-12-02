"""Rutas del nivel área y del cambio de nombre de planta y zona (TASK-620; V3.10 y § 6 del plan).

Todas con ``hierarchy.manage`` (la clave que ya crea plantas y zonas), sobre la planta del
recurso; sin ella, o con un recurso de otra organización o inexistente, ``not_found`` (nunca
``forbidden``, BR-NUC-09). Cada operación deja su registro en la cadena de la planta y su
auditoría en la misma transacción. El área es solo agrupación: no cambia permisos, concesiones ni
aislamiento.

- ``POST /plants/{plant_id}/areas`` (``code``, ``name``): área ``active``; ``201``; un código
  repetido en la planta, ``conflict`` (``area_created``).
- ``PATCH /areas/{area_id}`` (``name`` y/o ``status``): ``area_renamed`` o ``area_retired``; un
  área con zonas no se retira y una retirada no vuelve a ``active`` (``conflict``).
- ``PUT /zones/{zone_id}/area`` (``area_id``): la zona pasa a un área activa de su planta
  (``zone_area_assigned`` con la anterior); un área de otra planta, ``invalid_request``; retirada,
  ``conflict``; de otra organización, ``not_found``.
- ``PATCH /plants/{plant_id}`` y ``PATCH /zones/{zone_id}`` (``name``; el código no cambia):
  ``plant_renamed`` y ``zone_renamed`` con el nombre anterior y el nuevo. La planta responde sin
  sus listas (``PlantSummaryView``); la zona, como en ``GET /hierarchy``.

Un nombre vacío, de más de 120 o que no pasa la política de texto libre, ``invalid_request``.
Pedir el mismo valor que ya tiene responde igual y no escribe nada.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from vigia_platform.identity.adapters.http.hierarchy import (
    AreaView,
    ZoneView,
    area_view,
    zone_view,
)
from vigia_platform.identity.adapters.http.services import (
    IdentityHttp,
    identity_error,
    identity_http,
    installed,
    no_store,
)
from vigia_platform.identity.application import hierarchy as model
from vigia_platform.identity.application.common import IdentityRejected
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.identity.domain.area import AreaStatus
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.middleware import request_context

__all__ = ["areas_router"]

Services = Annotated[IdentityHttp, Depends(identity_http)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AreaBody(_Strict):
    code: StrictStr = Field(min_length=2, max_length=32)
    name: StrictStr = Field(min_length=1, max_length=120)


class AreaPatch(_Strict):
    """Al menos uno de los dos (si no, ``invalid_request``)."""

    name: StrictStr | None = Field(default=None, min_length=1, max_length=120)
    status: AreaStatus | None = None


class ZoneAreaBody(_Strict):
    area_id: uuid.UUID


class PlantSummaryView(_Strict):
    """La planta sin sus listas (respuesta de ``PATCH /plants/{plant_id}``): las zonas y las
    áreas al alcance de la sesión están en ``GET /hierarchy``."""

    plant_id: uuid.UUID
    code: str
    name: str
    country: str
    data_region: str
    timezone: str
    status: str


class NameBody(_Strict):
    name: StrictStr = Field(min_length=1, max_length=120)


_MANAGE: Final = PermissionKey.HIERARCHY_MANAGE.value


def areas_router() -> APIRouter:
    router = APIRouter(tags=["jerarquía"])

    @router.post(
        "/plants/{plant_id}/areas",
        status_code=201,
        dependencies=[requires(_MANAGE)],
        summary="Crear un área de la planta",
    )
    async def create_area(
        plant_id: uuid.UUID,
        body: AreaBody,
        request: Request,
        response: Response,
        services: Services,
    ) -> AreaView:
        no_store(response)
        try:
            area = await installed(services.hierarchy).create_area(
                request_context(request), plant_id, model.AreaSpec(code=body.code, name=body.name)
            )
        except IdentityRejected as error:
            raise identity_error(error) from None
        return area_view(area)

    @router.patch(
        "/areas/{area_id}",
        dependencies=[requires(_MANAGE)],
        summary="Cambiar el nombre de un área o retirarla",
    )
    async def update_area(
        area_id: uuid.UUID,
        body: AreaPatch,
        request: Request,
        response: Response,
        services: Services,
    ) -> AreaView:
        no_store(response)
        try:
            area = await installed(services.hierarchy).update_area(
                request_context(request),
                area_id,
                model.AreaChange(name=body.name, status=body.status),
            )
        except IdentityRejected as error:
            raise identity_error(error) from None
        return area_view(area)

    @router.put(
        "/zones/{zone_id}/area",
        dependencies=[requires(_MANAGE)],
        summary="Asignar la zona a un área de su planta",
    )
    async def assign_zone_area(
        zone_id: uuid.UUID,
        body: ZoneAreaBody,
        request: Request,
        response: Response,
        services: Services,
    ) -> ZoneView:
        no_store(response)
        try:
            zone = await installed(services.hierarchy).assign_zone_area(
                request_context(request), zone_id, body.area_id
            )
        except IdentityRejected as error:
            raise identity_error(error) from None
        return zone_view(zone)

    @router.patch(
        "/plants/{plant_id}",
        dependencies=[requires(_MANAGE)],
        summary="Cambiar el nombre de una planta",
    )
    async def rename_plant(
        plant_id: uuid.UUID,
        body: NameBody,
        request: Request,
        response: Response,
        services: Services,
    ) -> PlantSummaryView:
        no_store(response)
        try:
            plant = await installed(services.hierarchy).rename_plant(
                request_context(request), plant_id, body.name
            )
        except IdentityRejected as error:
            raise identity_error(error) from None
        return PlantSummaryView(
            plant_id=plant.plant_id,
            code=plant.code,
            name=plant.name,
            country=plant.country,
            data_region=plant.data_region,
            timezone=plant.timezone,
            status=plant.status,
        )

    @router.patch(
        "/zones/{zone_id}",
        dependencies=[requires(_MANAGE)],
        summary="Cambiar el nombre de una zona",
    )
    async def rename_zone(
        zone_id: uuid.UUID,
        body: NameBody,
        request: Request,
        response: Response,
        services: Services,
    ) -> ZoneView:
        no_store(response)
        try:
            zone = await installed(services.hierarchy).rename_zone(
                request_context(request), zone_id, body.name
            )
        except IdentityRejected as error:
            raise identity_error(error) from None
        return zone_view(zone)

    return router
