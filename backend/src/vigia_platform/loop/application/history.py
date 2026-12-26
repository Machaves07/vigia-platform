"""El histórico de lo cerrado (TASK-586; O-11; LC-LAZ-05; BR-LAZ-01, 02, 06, 09 y 12).

``ClosedFindingsService.page(context, filters=..., after=..., limit=...)`` lista los hallazgos
``closed`` y ``discarded``, aparte de la bandeja (que es la cola de trabajo de los siete estados
activos), **solo desde la proyección** y con **una sola sentencia** (``ClosedFindingsQuery``):

1. **Alcance** (BR-LAZ-01), igual que la bandeja: el contexto reducido a las asignaciones con
   ``findings.read``; sin ninguna, denegación auditada y ``ResourceNotFound``. Una zona pedida que
   no existe, es de otra organización o está fuera del alcance responde ``not_found`` (también
   auditado como denegación), exactamente igual: nunca ``forbidden``.
2. **Filtros** (BR-LAZ-02): zona, familia, tier, estado (solo ``closed`` o ``discarded``) y
   periodo ``[from, to)`` sobre la marca que se muestra. Ningún parámetro de persona.
3. **Paginación por clave** sobre ``(occurred_at_bucket, finding_state_id)``, la más reciente
   primero, de 1 a 200 (``MAX_HISTORY_PAGE``) y 50 por defecto (BR-APP-53).
4. **Sin auditoría de consulta** (BR-LAZ-09): listar no escribe nada en la auditoría; la ficha de
   vida que abre cada fila sí (``loop.application.timeline``).
5. **Agregación temporal** (BR-LAZ-06): en una zona unipersonal la hora del hecho es el inicio de
   su ventana; la marca exacta nunca sale de este módulo.

Por fila: zona, familia, tier, estado, hora del hecho, resultado y categoría de la clasificación
vigente, si tiene causa raíz firmada y, desde A-141, la exposición medida, cuándo se cerró y la
acción en corto con el cargo de su responsable. Ningún dato de persona.

``ClosedFindingsService.summary(context, before=...)`` (A-141) es el resumen: cuántas hay de cada
estado por zona y, por día de la planta, las de riesgo controlado. Con ``closed_in`` (``AAAA-MM``)
dice además cuántas se **cerraron** ese mes, y la lista, con el mismo mes, da esas filas (R-16).
Mismo alcance, mismas filas y sin auditoría de consulta.

Lo del ensayo (``shared.trial``, A-152) no está con lo terminado: ``trial`` lo pide aparte, en
cualquier estado, y el resumen dice cuántos casos hay por zona.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Protocol

from vigia_platform.identity.authz.authorize import Authorizer, Resource, narrowed
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.loop.adapters.postgres.history_query import CLOSED_STATES, ClosedFindingsQuery
from vigia_platform.loop.adapters.postgres.inbox_query import InboxCursor, InboxFilters
from vigia_platform.loop.adapters.postgres.list_facts import listed_in_zone
from vigia_platform.loop.application.inbox import (
    PARTITION_NOTICES,
    PartitionDeclaration,
    session_scope,
)
from vigia_platform.loop.application.listed import ListedAction, listed_action
from vigia_platform.loop.domain.enums import FindingLifecycleState
from vigia_platform.loop.domain.episode_time_in_zone import ListedTimeInZone
from vigia_platform.loop.domain.time_aggregation import presented
from vigia_platform.shared.clock import Clock, SystemClock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction

__all__ = [
    "DEFAULT_HISTORY_PAGE",
    "MAX_HISTORY_PAGE",
    "ClosedFinding",
    "ClosedFindingsPage",
    "ClosedFindingsService",
    "ClosedSummary",
    "ControlledDay",
    "HistoryRequestInvalid",
    "ZoneClosed",
    "ZoneTotals",
    "closed_finding",
]

MAX_HISTORY_PAGE: Final = 200
"""Página máxima del histórico (BR-APP-53)."""
DEFAULT_HISTORY_PAGE: Final = 50
"""Página por defecto del histórico (BR-APP-53)."""

_READ: Final = PermissionKey.FINDINGS_READ


class HistoryRequestInvalid(Exception):
    """Un filtro con valor imposible: estado fuera del histórico, periodo vacío o límite."""


class ControlledExposure(Protocol):
    """El riesgo controlado de cada día de una zona desde la serie única (A-154, E5): lo da
    ``accreditation.measured.controlled_days`` con el mismo cálculo que el indicador mensual."""

    async def controlled_by_day(
        self,
        context: ScopeContext,
        *,
        zone_id: uuid.UUID,
        timezone: str,
        days: Sequence[date],
        now: datetime,
        trial_until: date | None = None,
    ) -> Mapping[date, int | None]: ...


class _Database(Protocol):
    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ClosedFinding:
    """Una fila del histórico: identificadores de zona, enumeraciones y marcas; **ningún** dato de
    persona (BR-LAZ-02 y 03)."""

    finding_state_id: uuid.UUID
    subject_kind: str
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    family: str
    tier: str
    lifecycle_state: FindingLifecycleState
    classification_outcome: str | None
    """El resultado de la clasificación vigente (para etiquetar su categoría)."""
    reason_category: str | None
    """La categoría del motivo de la clasificación vigente."""
    has_action: bool
    has_signed_root_cause: bool
    occurred_at: datetime
    time_aggregated: bool
    aggregation_window_minutes: int | None
    exposure_ms: int | None
    """Lo visto por la cámara con la máquina en marcha (A-139): ya no es la cifra principal;
    ``None`` si no se midió o la zona es unipersonal."""
    in_zone: ListedTimeInZone
    """El tiempo en zona y lo que aporta a la exposición (A-154, R-EXP-8): la cifra principal,
    la misma del detalle; sin cifra en una zona unipersonal o si es una detección."""
    closed_at: datetime | None
    """Cuándo se firmó el cierre, agregada en zona unipersonal; ``None`` si no se cerró."""
    action: ListedAction | None
    trial: bool
    """Es del ensayo: pasó antes del día desde el que cuenta su zona."""
    cursor: InboxCursor


@dataclass(frozen=True, slots=True)
class ClosedFindingsPage:
    items: tuple[ClosedFinding, ...]
    partitions: tuple[PartitionDeclaration, ...]
    next_cursor: InboxCursor | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneTotals:
    zone_id: uuid.UUID
    closed: int
    discarded: int
    controlled_risk: int
    trial: int
    """Los del ensayo, en cualquier estado: no están en los otros tres."""


@dataclass(frozen=True, slots=True)
class ZoneClosed:
    """Las de una zona que se cerraron en el mes pedido, en la hora de su planta."""

    zone_id: uuid.UUID
    closed: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ControlledDay:
    """Las de riesgo controlado de una zona en un día de la planta."""

    day: date
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    count: int
    exposure_ms: int | None
    """Lo visto en marcha (A-139); ``None`` si no se midió o la zona es unipersonal."""
    controlled_ms: int | None = None
    """El riesgo controlado del día desde la serie única del tiempo en zona (A-154, E5; D3),
    cortado por instante en la hora de la planta; ``None`` en una zona unipersonal (BR-LAZ-06) o
    si no se pudo calcular (sin señal dura o sin un insumo)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClosedSummary:
    zones: tuple[ZoneTotals, ...]
    closed_in_month: tuple[ZoneClosed, ...]
    """Solo las zonas con alguna; vacía si no se pide un mes."""
    controlled_days: tuple[ControlledDay, ...]
    next_before: date | None
    """Con días anteriores, el ``before`` con que se piden."""
    partitions: tuple[PartitionDeclaration, ...]


def _instant(value: Any) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.utcoffset() is None:
        raise ValueError("marca sin zona horaria en la proyección")
    return moment


def closed_finding(row: Mapping[str, Any]) -> ClosedFinding:
    """La fila del histórico, con la hora del hecho presentada (agregada si es unipersonal)."""
    single = bool(row["single_occupancy_zone"])
    window = int(row["aggregation_window_minutes"])
    finding_state_id = uuid.UUID(str(row["finding_state_id"]))
    exposure = row["exposure_ms"]
    closed_at = None if row["closed_at"] is None else _instant(row["closed_at"])
    return ClosedFinding(
        finding_state_id=finding_state_id,
        subject_kind=str(row["subject_kind"]),
        plant_id=uuid.UUID(str(row["plant_id"])),
        zone_id=uuid.UUID(str(row["zone_id"])),
        family=str(row["family"]),
        tier=str(row["tier"]),
        lifecycle_state=FindingLifecycleState(row["lifecycle_state"]),
        classification_outcome=row["current_classification_outcome"],
        reason_category=row["current_reason_category"],
        has_action=bool(row["has_action"]),
        has_signed_root_cause=bool(row["has_signed_root_cause"]),
        occurred_at=presented(
            _instant(row["occurred_at_exact"]), single_occupancy=single, window_minutes=window
        ),
        time_aggregated=single,
        aggregation_window_minutes=window if single else None,
        exposure_ms=None if single or exposure is None else int(exposure),
        in_zone=listed_in_zone(row),
        closed_at=(
            None
            if closed_at is None or row["lifecycle_state"] != FindingLifecycleState.CLOSED
            else presented(closed_at, single_occupancy=single, window_minutes=window)
        ),
        action=listed_action(row["action"]),
        trial=bool(row.get("trial")),
        cursor=InboxCursor(_instant(row["occurred_at_bucket"]), finding_state_id),
    )


def _partitions(rows: Iterable[Mapping[str, Any]]) -> tuple[PartitionDeclaration, ...]:
    return tuple(
        PartitionDeclaration(uuid.UUID(str(row["plant_id"])), PARTITION_NOTICES[str(row["state"])])
        for row in rows
    )


def _validated(filters: InboxFilters, limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= MAX_HISTORY_PAGE:
        raise HistoryRequestInvalid("limit")
    if filters.lifecycle_states is not None and (
        not filters.lifecycle_states
        or any(state not in CLOSED_STATES for state in filters.lifecycle_states)
    ):
        raise HistoryRequestInvalid("lifecycle_state")
    if filters.zone_ids is not None and not filters.zone_ids:
        raise HistoryRequestInvalid("zone_id")
    if (
        filters.period_from is not None
        and filters.period_to is not None
        and filters.period_from >= filters.period_to
    ):
        raise HistoryRequestInvalid("period")


@repository
class ClosedFindingsService:
    """El histórico de lo cerrado (O-11, TASK-586)."""

    def __init__(
        self,
        *,
        database: _Database,
        authorizer: Authorizer,
        query: ClosedFindingsQuery | None = None,
        clock: Clock | None = None,
        controlled: ControlledExposure | None = None,
    ) -> None:
        self._database = database
        self._authorizer = authorizer
        self._query = query if query is not None else ClosedFindingsQuery()
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._controlled = controlled
        """Sin él (pruebas de las listas), ``ControlledDay.controlled_ms`` es ``None``: «sin
        dato», nunca 0. La raíz lo da siempre (``build_loop_http``)."""

    async def page(
        self,
        context: ScopeContext,
        *,
        filters: InboxFilters | None = None,
        after: InboxCursor | None = None,
        limit: int = DEFAULT_HISTORY_PAGE,
        closed_in: str | None = None,
        trial: bool = False,
    ) -> ClosedFindingsPage:
        """Lo terminado o, con ``trial``, todos los casos del ensayo."""
        filters = filters if filters is not None else InboxFilters()
        _validated(filters, limit)
        organization_id = context.organization_id
        reduced = narrowed(
            context, _READ, provider_organization_id=self._authorizer.provider_organization_id
        )
        if reduced is None:
            await self._authorizer.deny(context, _READ, Resource.organization(organization_id))
        async with self._database.transaction(reduced) as transaction:
            rows = await self._query.page(
                transaction,
                organization_id=organization_id,
                scope=session_scope(reduced),
                filters=filters,
                after=after,
                limit=limit + 1,
                now=self._clock.now(),
                closed_in=closed_in,
                trial=trial,
            )
        if filters.zone_ids is not None:
            visible = set(rows.zone_ids)
            for zone_id in filters.zone_ids:
                if zone_id not in visible:
                    # Inexistente, de otra organización o fuera del alcance: lo mismo.
                    await self._authorizer.deny(
                        reduced, _READ, Resource(organization_id, "zone", zone_id)
                    )
        items = tuple(closed_finding(row) for row in rows.items[:limit])
        more = len(rows.items) > limit
        return ClosedFindingsPage(
            items=items,
            partitions=_partitions(rows.partitions),
            next_cursor=items[-1].cursor if more and items else None,
        )

    async def summary(
        self, context: ScopeContext, *, before: date | None = None, closed_in: str | None = None
    ) -> ClosedSummary:
        """Cuántas hay de cada estado por zona, y las de riesgo controlado por día (A-141). Con
        ``before``, solo los días anteriores: los totales no cambian y ya se dieron. El riesgo
        controlado de cada día sale de la serie única (A-154, E5), zona por zona y con el mismo
        reloj que la sentencia."""
        reduced = narrowed(
            context, _READ, provider_organization_id=self._authorizer.provider_organization_id
        )
        if reduced is None:
            await self._authorizer.deny(
                context, _READ, Resource.organization(context.organization_id)
            )
        now = self._clock.now()
        async with self._database.transaction(reduced) as transaction:
            rows = await self._query.summary(
                transaction,
                organization_id=context.organization_id,
                scope=session_scope(reduced),
                before=before,
                now=now,
                closed_in=closed_in,
            )
        controlled = await self._controlled_days(reduced, rows.days, now)
        counted: dict[uuid.UUID, dict[str, int]] = {}
        for row in rows.totals:
            zone = counted.setdefault(uuid.UUID(str(row["zone_id"])), {})
            zone[str(row["lifecycle_state"])] = int(row["total"])
        for zone_id in rows.trials:
            counted.setdefault(uuid.UUID(zone_id), {})
        return ClosedSummary(
            zones=tuple(
                ZoneTotals(
                    zone_id=zone_id,
                    closed=totals.get(FindingLifecycleState.CLOSED, 0),
                    discarded=totals.get(FindingLifecycleState.DISCARDED, 0),
                    controlled_risk=totals.get(FindingLifecycleState.CONTROLLED_RISK, 0),
                    trial=rows.trials.get(str(zone_id), 0),
                )
                for zone_id, totals in counted.items()
            ),
            closed_in_month=tuple(
                ZoneClosed(uuid.UUID(str(row["zone_id"])), int(row["total"]))
                for row in rows.closed_in_month
            ),
            controlled_days=tuple(
                ControlledDay(
                    day=date.fromisoformat(str(row["day"])),
                    plant_id=uuid.UUID(str(row["plant_id"])),
                    zone_id=uuid.UUID(str(row["zone_id"])),
                    count=int(row["total"]),
                    exposure_ms=None if row["exposure_ms"] is None else int(row["exposure_ms"]),
                    controlled_ms=controlled.get(
                        (uuid.UUID(str(row["zone_id"])), date.fromisoformat(str(row["day"])))
                    ),
                )
                for row in rows.days
            ),
            next_before=rows.next_before,
            partitions=_partitions(rows.partitions),
        )

    async def _controlled_days(
        self, context: ScopeContext, days: Iterable[Mapping[str, Any]], now: datetime
    ) -> dict[tuple[uuid.UUID, date], int | None]:
        """El riesgo controlado de cada día de cada zona que no es unipersonal (BR-LAZ-06)."""
        if self._controlled is None:
            return {}
        wanted: dict[tuple[uuid.UUID, str, date | None], list[date]] = {}
        for row in days:
            if bool(row.get("single_occupancy")):
                continue
            since = row.get("counts_from")
            key = (
                uuid.UUID(str(row["zone_id"])),
                str(row["timezone"]),
                None if since is None else date.fromisoformat(str(since)),
            )
            wanted.setdefault(key, []).append(date.fromisoformat(str(row["day"])))
        found: dict[tuple[uuid.UUID, date], int | None] = {}
        for (zone_id, timezone, since), dated in wanted.items():
            values = await self._controlled.controlled_by_day(
                context,
                zone_id=zone_id,
                timezone=timezone,
                days=sorted(dated),
                now=now,
                trial_until=since,
            )
            found.update(((zone_id, day), values.get(day)) for day in dated)
        return found
