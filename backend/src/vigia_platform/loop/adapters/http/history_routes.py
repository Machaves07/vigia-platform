"""El histórico de lo cerrado (TASK-586; O-11; ``loop.application.history``).

``GET /loop/closed-findings`` (``findings.read``, zona): los hallazgos ``closed``, ``discarded``
y ``controlled_risk`` (TASK-619) del alcance, aparte de la bandeja, desde la proyección y **sin
auditoría de consulta** (BR-LAZ-09). Los **únicos** filtros son los de BR-LAZ-02: ``zone_id``
(repetible, hasta 50), ``family``, ``tier``, ``lifecycle_state`` (repetible, ``closed``,
``discarded`` o ``controlled_risk``), ``from`` y
``to`` (periodo ``[from, to)`` sobre la marca que se muestra), más ``cursor`` y ``limit`` (1 a
200, 50 por defecto). La más reciente primero. Responde ``{items, partitions, next_cursor}``:

- ``items``: por fila, zona, familia, tier, estado, hora del hecho (agregada en zona unipersonal,
  BR-LAZ-06), el resultado y la categoría de la clasificación vigente, si tuvo acción y si tiene
  causa raíz firmada. Cada fila abre la ficha de vida
  (``GET /loop/findings/{finding_state_id}/timeline``), que sí se audita;
- ``partitions``: las plantas cuya proyección se está reconstruyendo o difiere del expediente,
  cuyas filas no se sirven (BR-LAZ-156, DR-LAZ-01).

``GET /loop/closed-findings/summary`` (A-141; ``findings.read``, zona; solo ``before``, un día): el
resumen de lo mismo, para no traer cientos de filas: ``zones`` (cuántas hay de cada estado),
``controlled_days`` (las de riesgo controlado por día de la planta y zona, los siete días más
recientes que tienen alguna, o los anteriores a ``before``), ``next_before`` y ``partitions``.

La ruta es ``/loop/closed-findings`` y no ``/loop/findings/closed``, para no chocar con
``/loop/findings/{finding_state_id}``. Una zona inexistente, de otra organización o fuera del
alcance responde ``not_found`` (nunca ``forbidden``); un parámetro desconocido, repetido donde no
se admite o con valor fuera de su lista, ``invalid_request``. ``Cache-Control: no-store``.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from vigia_contracts.models.enumerations import EvidenceTier, PredicateFamily

from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store, parse_instant
from vigia_platform.loop.adapters.http.findings_routes import (
    MAX_CURSOR_CHARS,
    MAX_ZONES,
    ListedActionOut,
    PartitionOut,
    decode_inbox_cursor,
    encode_inbox_cursor,
    in_zone_fields,
    listed_action_out,
)
from vigia_platform.loop.adapters.http.services import LoopHttp, installed, loop_http
from vigia_platform.loop.adapters.postgres.history_query import CLOSED_STATES
from vigia_platform.loop.adapters.postgres.inbox_query import InboxFilters
from vigia_platform.loop.application.history import (
    DEFAULT_HISTORY_PAGE,
    MAX_HISTORY_PAGE,
    ClosedFinding,
    ClosedFindingsPage,
    ClosedSummary,
    HistoryRequestInvalid,
)
from vigia_platform.loop.application.inbox import PartitionDeclaration
from vigia_platform.loop.domain.enums import FindingLifecycleState
from vigia_platform.loop.domain.episode_time_in_zone import CountedStatus
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = [
    "CLOSED_FINDINGS_PATH",
    "CLOSED_SUMMARY_PATH",
    "ClosedFindingOut",
    "ClosedFindingsPageOut",
    "ClosedSummaryOut",
    "closed_findings_router",
    "closed_page_view",
    "closed_summary_view",
]

CLOSED_FINDINGS_PATH: Final = "/loop/closed-findings"
CLOSED_SUMMARY_PATH: Final = "/loop/closed-findings/summary"
_READ: Final = PermissionKey.FINDINGS_READ.value
_TIMESTAMP_CHARS: Final = 40
_DAY_PATTERN: Final = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_MONTH_PATTERN: Final = r"^[0-9]{4}-(0[1-9]|1[0-2])$"

Services = Annotated[LoopHttp, Depends(loop_http)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ClosedFindingOut(_Strict):
    finding_state_id: uuid.UUID
    subject_kind: str
    """``finding`` o ``detection`` (confirmada desde la cola, sin episodio medido)."""
    plant_id: uuid.UUID
    """La planta del hallazgo: su zona horaria para mostrar la hora (UI-25)."""
    zone_id: uuid.UUID
    family: str
    tier: str
    lifecycle_state: FindingLifecycleState
    """``closed`` o ``discarded``."""
    classification_outcome: str | None
    """El resultado de la clasificación vigente; ``null`` si no la hay."""
    reason_category: str | None
    """La categoría del motivo de la clasificación vigente; ``null`` si no la hay."""
    has_action: bool
    """Tuvo una acción correctiva."""
    has_signed_root_cause: bool
    occurred_at: str
    """Exacta, o el inicio de la ventana de agregación si la zona es unipersonal."""
    time_aggregated: bool
    aggregation_window_minutes: int | None
    exposure_ms: int | None
    """Lo visto por la cámara con la máquina en marcha (A-139); ya no es la cifra principal
    (A-154): ``null`` si no se midió o la zona es unipersonal."""
    time_in_zone_ms: int | None
    """Su tiempo en zona (A-153, A-154 R-EXP-8): la cifra principal, la misma del detalle;
    ``null`` en una zona unipersonal (BR-LAZ-06) o si es una detección."""
    time_in_zone_approximate: bool | None
    """No se pudo restar la espera de cierre con seguridad."""
    counted_ms: int | None
    """Lo que aporta a lo que suma en la exposición (confirmado o por revisar, R-EXP-8); 0 si no
    suma, también el riesgo controlado; ``null`` si no es calculable (sin señal dura, D11) o está
    por calcular."""
    controlled_ms: int | None
    """Lo que aporta como riesgo controlado: sale aparte y nunca suma (D3); 0 si no lo es; ``null``
    si no es calculable o está por calcular."""
    counted_status: CountedStatus | None
    """Si suma y por qué no; ``null``: por calcular."""
    uncovered_ms: int | None
    """Lo de su tiempo en zona sin cobertura (no observable o con la compuerta revocada)."""
    shared_ms: int | None
    """Lo contado que se queda otra observación del mismo rato («compartido»)."""
    closed_at: Annotated[str, Field(json_schema_extra={"format": "date-time"})] | None
    """Cuándo se firmó el cierre (una marca con zona horaria); ``null`` si no se cerró."""
    action: ListedActionOut | None
    trial: bool = False
    """Es del ensayo: pasó antes del día desde el que cuenta su zona (A-152)."""


class ClosedFindingsPageOut(_Strict):
    items: tuple[ClosedFindingOut, ...]
    partitions: tuple[PartitionOut, ...]
    next_cursor: str | None
    """Pásalo como ``cursor`` para la página siguiente; ``null`` si no hay más."""


def _item_view(item: ClosedFinding) -> ClosedFindingOut:
    return ClosedFindingOut(
        finding_state_id=item.finding_state_id,
        subject_kind=item.subject_kind,
        plant_id=item.plant_id,
        zone_id=item.zone_id,
        family=item.family,
        tier=item.tier,
        lifecycle_state=item.lifecycle_state,
        classification_outcome=item.classification_outcome,
        reason_category=item.reason_category,
        has_action=item.has_action,
        has_signed_root_cause=item.has_signed_root_cause,
        occurred_at=format_timestamp(item.occurred_at),
        time_aggregated=item.time_aggregated,
        aggregation_window_minutes=item.aggregation_window_minutes,
        exposure_ms=item.exposure_ms,
        **in_zone_fields(item.in_zone),
        closed_at=None if item.closed_at is None else format_timestamp(item.closed_at),
        action=listed_action_out(item.action),
        trial=item.trial,
    )


def _partition_views(partitions: tuple[PartitionDeclaration, ...]) -> tuple[PartitionOut, ...]:
    return tuple(PartitionOut(plant_id=each.plant_id, notice=each.notice) for each in partitions)


def closed_page_view(page: ClosedFindingsPage) -> ClosedFindingsPageOut:
    return ClosedFindingsPageOut(
        items=tuple(_item_view(item) for item in page.items),
        partitions=_partition_views(page.partitions),
        next_cursor=None if page.next_cursor is None else encode_inbox_cursor(page.next_cursor),
    )


class ZoneTotalsOut(_Strict):
    zone_id: uuid.UUID
    closed: int
    discarded: int
    controlled_risk: int
    trial: int = 0
    """Los casos del ensayo, en cualquier estado; aparte de los otros tres (A-152)."""


class ZoneClosedOut(_Strict):
    zone_id: uuid.UUID
    closed: int
    """Las que se cerraron en el mes pedido y siguen cerradas."""


class ControlledDayOut(_Strict):
    day: date
    """El día de la planta."""
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    count: int
    exposure_ms: int | None
    """Lo visto por la cámara con la máquina en marcha (A-139), no la exposición; ``null`` si no
    se midió o la zona es unipersonal."""
    controlled_ms: int | None = None
    """Su riesgo controlado desde la serie del tiempo en zona (A-154, E5; D3: aparte, nunca suma),
    cortado por instante en la hora de la planta; ``null`` en una zona unipersonal (BR-LAZ-06) o si
    no se pudo calcular."""


class ClosedSummaryOut(_Strict):
    zones: tuple[ZoneTotalsOut, ...]
    """Solo las zonas que tienen alguna. Con ``before`` va vacía: los totales son de la primera."""
    closed_in_month: tuple[ZoneClosedOut, ...]
    """Con ``closed_in``, las que se cerraron ese mes, por zona; vacía sin él."""
    controlled_days: tuple[ControlledDayOut, ...]
    next_before: date | None
    """Pásalo como ``before`` para los días anteriores; ``null`` si no hay más."""
    partitions: tuple[PartitionOut, ...]
    """Las plantas que no se pudieron contar: con alguna, los números son un mínimo."""


def closed_summary_view(summary: ClosedSummary) -> ClosedSummaryOut:
    return ClosedSummaryOut(
        zones=tuple(
            ZoneTotalsOut(
                zone_id=zone.zone_id,
                closed=zone.closed,
                discarded=zone.discarded,
                controlled_risk=zone.controlled_risk,
                trial=zone.trial,
            )
            for zone in summary.zones
        ),
        closed_in_month=tuple(
            ZoneClosedOut(zone_id=zone.zone_id, closed=zone.closed)
            for zone in summary.closed_in_month
        ),
        controlled_days=tuple(
            ControlledDayOut(
                day=day.day,
                plant_id=day.plant_id,
                zone_id=day.zone_id,
                count=day.count,
                exposure_ms=day.exposure_ms,
                controlled_ms=day.controlled_ms,
            )
            for day in summary.controlled_days
        ),
        next_before=summary.next_before,
        partitions=_partition_views(summary.partitions),
    )


def _states(values: list[str] | None) -> tuple[FindingLifecycleState, ...] | None:
    if not values:
        return None
    allowed = {state.value: state for state in CLOSED_STATES}
    if any(value not in allowed for value in values):
        raise ApiError(ApiErrorCode.INVALID_REQUEST)
    return tuple(dict.fromkeys(allowed[value] for value in values))


def _zones(values: list[uuid.UUID] | None) -> tuple[uuid.UUID, ...] | None:
    if not values:
        return None
    if len(values) > MAX_ZONES:
        raise ApiError(ApiErrorCode.INVALID_REQUEST)
    return tuple(dict.fromkeys(values))


def closed_findings_router() -> APIRouter:
    router = APIRouter(tags=["lazo"])

    @router.get(
        CLOSED_FINDINGS_PATH,
        dependencies=[
            requires(_READ),
            Depends(
                exact_query(
                    "family",
                    "tier",
                    "from",
                    "to",
                    "cursor",
                    "limit",
                    "closed_in",
                    "trial",
                    repeatable=("zone_id", "lifecycle_state"),
                )
            ),
        ],
        summary="Histórico de lo cerrado: hallazgos cerrados y descartados, desde la proyección",
    )
    async def list_closed_findings(
        request: Request,
        response: Response,
        services: Services,
        zone_id: Annotated[list[uuid.UUID] | None, Query()] = None,
        family: PredicateFamily | None = None,
        tier: EvidenceTier | None = None,
        lifecycle_state: Annotated[list[str] | None, Query()] = None,
        from_: Annotated[str | None, Query(alias="from", max_length=_TIMESTAMP_CHARS)] = None,
        to: Annotated[str | None, Query(max_length=_TIMESTAMP_CHARS)] = None,
        cursor: Annotated[str | None, Query(max_length=MAX_CURSOR_CHARS)] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_HISTORY_PAGE)] = DEFAULT_HISTORY_PAGE,
        closed_in: Annotated[str | None, Query(pattern=_MONTH_PATTERN)] = None,
        trial: bool = False,
    ) -> ClosedFindingsPageOut:
        no_store(response)
        filters = InboxFilters(
            zone_ids=_zones(zone_id),
            family=None if family is None else family.value,
            tier=None if tier is None else tier.value,
            lifecycle_states=_states(lifecycle_state),
            period_from=None if from_ is None else parse_instant(from_),
            period_to=None if to is None else parse_instant(to),
        )
        try:
            page = await installed(services.history).page(
                request_context(request),
                filters=filters,
                after=None if cursor is None else decode_inbox_cursor(cursor),
                limit=limit,
                closed_in=closed_in,
                trial=trial,
            )
        except HistoryRequestInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        return closed_page_view(page)

    @router.get(
        CLOSED_SUMMARY_PATH,
        dependencies=[requires(_READ), Depends(exact_query("before", "closed_in"))],
        summary="Resumen del histórico: totales por zona y riesgo controlado por día",
    )
    async def summarize_closed_findings(
        request: Request,
        response: Response,
        services: Services,
        before: Annotated[str | None, Query(pattern=_DAY_PATTERN)] = None,
        closed_in: Annotated[str | None, Query(pattern=_MONTH_PATTERN)] = None,
    ) -> ClosedSummaryOut:
        no_store(response)
        try:
            day = None if before is None else date.fromisoformat(before)
        except ValueError:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        return closed_summary_view(
            await installed(services.history).summary(
                request_context(request), before=day, closed_in=closed_in
            )
        )

    return router
