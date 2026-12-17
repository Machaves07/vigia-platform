"""Lo pendiente del lazo (A-141; ``loop.application.pending``).

``GET /loop/pending`` (``findings.read``, zona; sin parámetros): cuántas observaciones del alcance
esperan algo, de todos los días, por grupos que se suman (``to_review``, ``doubtful``,
``without_action``, ``in_progress`` y ``overdue``; ``due_soon`` es parte de ``in_progress``), y por
dónde empezar: la más antigua por revisar y la más antigua sin acción. ``zones`` reparte los cinco
grupos por zona, con las mismas filas. Son las mismas filas que
``GET /loop/findings`` enseña, desde la proyección y **sin auditoría de consulta** (BR-LAZ-09).

``partitions``: las plantas cuya proyección se está reconstruyendo o difiere del expediente; no se
cuentan (BR-LAZ-156). ``Cache-Control: no-store``. La ruta no es ``/loop/findings/pending`` para no
chocar con ``/loop/findings/{finding_state_id}``.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.loop.adapters.http.findings_routes import PartitionOut
from vigia_platform.loop.adapters.http.services import LoopHttp, installed, loop_http
from vigia_platform.loop.application.pending import PendingFinding, PendingWork
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = [
    "PENDING_PATH",
    "PendingFindingOut",
    "PendingWorkOut",
    "PendingZoneOut",
    "pending_router",
    "pending_view",
]

PENDING_PATH: Final = "/loop/pending"
_READ: Final = PermissionKey.FINDINGS_READ.value

Services = Annotated[LoopHttp, Depends(loop_http)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PendingFindingOut(_Strict):
    finding_state_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    subject_kind: str
    """``finding`` o ``detection`` (confirmada desde la cola, sin episodio medido)."""
    occurred_at: str
    """Exacta, o el inicio de la ventana de agregación si la zona es unipersonal."""


class PendingZoneOut(_Strict):
    zone_id: uuid.UUID
    to_review: int
    doubtful: int
    without_action: int
    in_progress: int
    overdue: int


class PendingWorkOut(_Strict):
    total: int
    """La suma de los cinco grupos."""
    to_review: int
    doubtful: int
    without_action: int
    in_progress: int
    overdue: int
    due_soon: int
    """De ``in_progress``, las que vencen en los próximos siete días."""
    late_reviews: int
    """De ``in_progress`` y ``overdue``, las que no revisaron a tiempo su control temporal."""
    zones: tuple[PendingZoneOut, ...]
    """Los cinco grupos por zona, solo las que tienen alguna: entre todas suman cada grupo."""
    first_to_review: PendingFindingOut | None
    first_without_action: PendingFindingOut | None
    partitions: tuple[PartitionOut, ...]
    """Las plantas que no se pudieron contar: con alguna, los números son un mínimo."""
    first_doubtful: PendingFindingOut | None = None
    """La dudosa más antigua que espera en la cola de revisión (7E)."""


def _finding_view(found: PendingFinding | None) -> PendingFindingOut | None:
    if found is None:
        return None
    return PendingFindingOut(
        finding_state_id=found.finding_state_id,
        plant_id=found.plant_id,
        zone_id=found.zone_id,
        subject_kind=found.subject_kind,
        occurred_at=format_timestamp(found.occurred_at),
    )


def pending_view(work: PendingWork) -> PendingWorkOut:
    return PendingWorkOut(
        total=work.total,
        to_review=work.to_review,
        doubtful=work.doubtful,
        without_action=work.without_action,
        in_progress=work.in_progress,
        overdue=work.overdue,
        due_soon=work.due_soon,
        late_reviews=work.late_reviews,
        zones=tuple(
            PendingZoneOut(
                zone_id=zone.zone_id,
                to_review=zone.to_review,
                doubtful=zone.doubtful,
                without_action=zone.without_action,
                in_progress=zone.in_progress,
                overdue=zone.overdue,
            )
            for zone in work.zones
        ),
        first_to_review=_finding_view(work.first_to_review),
        first_without_action=_finding_view(work.first_without_action),
        partitions=tuple(
            PartitionOut(plant_id=partition.plant_id, notice=partition.notice)
            for partition in work.partitions
        ),
        first_doubtful=_finding_view(work.first_doubtful),
    )


def pending_router() -> APIRouter:
    router = APIRouter(tags=["lazo"])

    @router.get(
        PENDING_PATH,
        dependencies=[requires(_READ), Depends(exact_query())],
        summary="Lo pendiente del lazo: cuántas observaciones esperan algo y por dónde empezar",
    )
    async def read_pending(
        request: Request, response: Response, services: Services
    ) -> PendingWorkOut:
        no_store(response)
        return pending_view(await installed(services.pending).read(request_context(request)))

    return router
