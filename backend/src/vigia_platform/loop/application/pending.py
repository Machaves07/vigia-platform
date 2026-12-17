"""``loop.pending`` (A-141, BR-APP-04): lo que espera algo del coordinador, de todos los días.

``PendingService.read(context)`` cuenta las observaciones vivas del alcance en los grupos con que
la consola las enseña, y da la más antigua por revisar y la más antigua sin acción, que son por
donde se empieza. Es otra lectura de la proyección de la bandeja (SUP-U05-01): misma clave
(``findings.read``), mismo alcance, mismas filas y **sin auditoría de consulta** (BR-LAZ-09).

Cada estado activo cae en **un solo** grupo, así que ``total`` es su suma y ninguna observación
viva queda sin contar:

- ``to_review``: recibida, sin responder;
- ``doubtful``: la que el nodo no vio con claridad y espera en la cola de revisión;
- ``without_action``: confirmada sin acción;
- ``in_progress``: con acción, en pausa por un cambio de respuesta o sin alternativa segura;
- ``overdue``: pasó su plazo.

``due_soon`` es la parte de ``in_progress`` cuyo plazo vence en los próximos siete días.
``late_reviews`` son las que tienen un control temporal que no se revisó el día que tocaba (A-143):
están **dentro** de ``in_progress`` o de ``overdue``, nunca se suman aparte. Una planta
con la proyección en reconstrucción o divergente no se cuenta y se declara en ``partitions``: los
números son entonces un mínimo, y la consola lo dice.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

from vigia_platform.identity.authz.authorize import Authorizer, Resource, narrowed
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.loop.adapters.postgres.pending_query import PendingQuery
from vigia_platform.loop.application.inbox import (
    PARTITION_NOTICES,
    PartitionDeclaration,
    session_scope,
)
from vigia_platform.loop.domain.enums import FindingLifecycleState
from vigia_platform.loop.domain.time_aggregation import presented
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction

__all__ = [
    "DUE_SOON",
    "PENDING_GROUPS",
    "PendingFinding",
    "PendingService",
    "PendingWork",
    "PendingZone",
]

DUE_SOON: Final = timedelta(days=7)
"""Una acción «por vencer»: su plazo cae en los próximos siete días."""

_S: Final = FindingLifecycleState
PENDING_GROUPS: Final[Mapping[str, tuple[FindingLifecycleState, ...]]] = {
    "to_review": (_S.RECEIVED,),
    "doubtful": (_S.IN_REVIEW,),
    "without_action": (_S.OPEN,),
    "in_progress": (_S.ACTION_ASSIGNED, _S.UNCLOSABLE, _S.SUSPENDED_BY_RECLASSIFICATION),
    "overdue": (_S.OVERDUE,),
}
"""Los grupos y sus estados: entre todos, los siete estados activos, cada uno una vez."""

_READ: Final = PermissionKey.FINDINGS_READ


class _Database(Protocol):
    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]: ...


@dataclass(frozen=True, slots=True)
class PendingFinding:
    finding_state_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    subject_kind: str
    """Una detección no está en el día medido de su zona: se sigue desde su detalle."""
    occurred_at: datetime
    """Agregada en una zona unipersonal (BR-LAZ-06)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingZone:
    """Los cinco grupos de una zona (R-16: la reunión del mes habla de las zonas en uso)."""

    zone_id: uuid.UUID
    to_review: int
    doubtful: int
    without_action: int
    in_progress: int
    overdue: int


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingWork:
    to_review: int
    doubtful: int
    without_action: int
    in_progress: int
    overdue: int
    due_soon: int
    late_reviews: int
    zones: tuple[PendingZone, ...]
    """Solo las zonas que tienen alguna; entre todas suman cada grupo."""
    first_to_review: PendingFinding | None
    first_without_action: PendingFinding | None
    partitions: tuple[PartitionDeclaration, ...]
    first_doubtful: PendingFinding | None = None

    @property
    def total(self) -> int:
        return (
            self.to_review + self.doubtful + self.without_action + self.in_progress + self.overdue
        )


def _moment(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def _grouped(counts: Mapping[str, int]) -> dict[str, int]:
    return {
        group: sum(counts.get(state.value, 0) for state in states)
        for group, states in PENDING_GROUPS.items()
    }


def _zones(rows: Iterable[Mapping[str, Any]]) -> tuple[PendingZone, ...]:
    counted: dict[uuid.UUID, dict[str, int]] = {}
    for row in rows:
        zone = counted.setdefault(uuid.UUID(str(row["zone_id"])), {})
        zone[str(row["lifecycle_state"])] = int(row["total"])
    return tuple(
        PendingZone(zone_id=zone_id, **_grouped(counts)) for zone_id, counts in counted.items()
    )


def _finding(row: Mapping[str, Any] | None) -> PendingFinding | None:
    if row is None:
        return None
    return PendingFinding(
        finding_state_id=uuid.UUID(str(row["finding_state_id"])),
        plant_id=uuid.UUID(str(row["plant_id"])),
        zone_id=uuid.UUID(str(row["zone_id"])),
        subject_kind=str(row["subject_kind"]),
        occurred_at=presented(
            _moment(row["occurred_at_exact"]),
            single_occupancy=bool(row["single_occupancy_zone"]),
            window_minutes=int(row["aggregation_window_minutes"]),
        ),
    )


@repository
class PendingService:
    """Otra lectura de ``listar_bandeja`` (SUP-U05-01): los recuentos y por dónde empezar."""

    def __init__(
        self,
        *,
        database: _Database,
        authorizer: Authorizer,
        clock: Clock,
        query: PendingQuery | None = None,
    ) -> None:
        self._database = database
        self._authorizer = authorizer
        self._clock = clock
        self._query = query if query is not None else PendingQuery()

    async def read(self, context: ScopeContext) -> PendingWork:
        reduced = narrowed(
            context, _READ, provider_organization_id=self._authorizer.provider_organization_id
        )
        if reduced is None:
            await self._authorizer.deny(
                context, _READ, Resource.organization(context.organization_id)
            )
        now = self._clock.now()
        async with self._database.transaction(reduced) as transaction:
            rows = await self._query.read(
                transaction,
                organization_id=context.organization_id,
                scope=session_scope(reduced),
                due_before=now + DUE_SOON,
                now=now,
            )
        return PendingWork(
            **_grouped(rows.counts),
            due_soon=rows.due_soon,
            late_reviews=rows.late_reviews,
            zones=_zones(rows.zones),
            first_to_review=_finding(rows.first.get(_S.RECEIVED.value)),
            first_without_action=_finding(rows.first.get(_S.OPEN.value)),
            partitions=tuple(
                PartitionDeclaration(
                    uuid.UUID(str(row["plant_id"])), PARTITION_NOTICES[str(row["state"])]
                )
                for row in rows.partitions
            ),
            first_doubtful=_finding(rows.first.get(_S.IN_REVIEW.value)),
        )
