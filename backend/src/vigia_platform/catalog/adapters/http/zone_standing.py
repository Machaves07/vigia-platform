"""En qué está cada zona (A-141, R-13): ``GET /zones/standing`` (``catalog.read``).

Una fila por zona del alcance, sin parámetros: si está en uso y, si no, por qué (``not_in_use``);
las dos compuertas con su fecha; el último latido de su nodo; y qué registros tiene (acta de
alcance, prueba en el sitio y acuerdo de uso), dichos por sus filas y no por las compuertas.
``Cache-Control: no-store``.

Solo lectura. No decide nada: aprobar o revocar sigue en sus rutas, con sus guardas.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from vigia_contracts.models.enumerations import GateStatus

from vigia_platform.catalog.adapters.http.catalog import Strict
from vigia_platform.catalog.adapters.http.services import CatalogHttp, catalog_http, installed
from vigia_platform.catalog.application.zone_standing import NotInUse, ZoneStanding
from vigia_platform.catalog.domain.gates import UsageBasis
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = [
    "ZONE_STANDING_PATH",
    "ZoneStandingOut",
    "ZonesStandingOut",
    "zone_standing_router",
    "zone_standing_view",
]

ZONE_STANDING_PATH: Final = "/zones/standing"
_READ: Final = PermissionKey.CATALOG_READ.value

Services = Annotated[CatalogHttp, Depends(catalog_http)]


class ZoneStandingOut(Strict):
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    in_use: bool
    """Montaje y uso aprobados hoy y un latido de su nodo en los últimos siete días."""
    not_in_use: NotInUse | None
    """Por qué no está en uso; ``null`` si lo está."""
    mounting_status: GateStatus
    mounting_decided_at: str | None
    usage_status: GateStatus
    usage_decided_at: str | None
    usage_basis: UsageBasis | None
    """Qué respalda el uso aprobado; ``null`` si no lo está. Solo ``agreement`` es un acuerdo
    firmado: con cualquier otro se dice «Sin acuerdo firmado»."""
    node_assigned: bool
    last_heartbeat_at: str | None
    reporting: bool
    """Su nodo envió un latido en los últimos siete días, esté o no en uso."""
    catalog_version: int | None
    scope_record: bool
    """Hay un acta de alcance firmada y su montaje sigue aprobado."""
    site_test_closed_at: str | None
    """Cierre de la última prueba en el sitio, si la hay."""
    site_test_repeat: bool
    """Algo cambió desde la prueba y hay que repetirla (no detiene la zona)."""
    agreement_approved_at: str | None
    """Aprobación del acuerdo de uso vigente, si lo hay."""
    counts_from: date | None = None
    """El día, en la hora de la planta, desde el que cuenta la zona, si ya llegó: lo anterior es del
    ensayo (A-152)."""


class ZonesStandingOut(Strict):
    zones: list[ZoneStandingOut]


def _stamp(moment: datetime | None) -> str | None:
    return None if moment is None else format_timestamp(moment)


def zone_standing_view(standing: ZoneStanding) -> ZoneStandingOut:
    return ZoneStandingOut(
        plant_id=standing.plant_id,
        zone_id=standing.zone_id,
        in_use=standing.not_in_use is None,
        not_in_use=standing.not_in_use,
        mounting_status=standing.mounting_status,
        mounting_decided_at=_stamp(standing.mounting_decided_at),
        usage_status=standing.usage_status,
        usage_decided_at=_stamp(standing.usage_decided_at),
        usage_basis=standing.usage_basis,
        node_assigned=standing.node_assigned,
        last_heartbeat_at=_stamp(standing.last_heartbeat_at),
        reporting=standing.reporting,
        catalog_version=standing.catalog_version,
        scope_record=standing.scope_record,
        site_test_closed_at=_stamp(standing.site_test_closed_at),
        site_test_repeat=standing.site_test_repeat,
        agreement_approved_at=_stamp(standing.agreement_approved_at),
        counts_from=standing.counts_from,
    )


def zone_standing_router() -> APIRouter:
    router = APIRouter(tags=["catálogo"])

    @router.get(
        ZONE_STANDING_PATH,
        dependencies=[requires(_READ), Depends(exact_query())],
        summary="Las zonas del alcance: si están en uso y qué registros tienen",
    )
    async def zones_standing(
        request: Request, response: Response, services: Services
    ) -> ZonesStandingOut:
        no_store(response)
        standings = await installed(services.zone_standing).read(request_context(request))
        return ZonesStandingOut(zones=[zone_standing_view(each) for each in standings])

    return router
