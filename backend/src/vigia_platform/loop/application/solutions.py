"""``loop.solutions`` (A-143; entrega 7, 7D): las soluciones en curso de una zona.

Los riesgos confirmados con una acción que todavía no se cierra: qué se va a hacer, quién responde,
cuándo vence y **qué protege hoy**. Es otra lectura de la proyección de la bandeja (mismas filas,
``findings.read`` sobre la zona, sin auditoría de consulta, BR-LAZ-09): primero lo vencido, y dentro
de cada parte lo que vence antes.

``control`` es el último control temporal de la **acción vigente**. Si la acción se sustituyó por
otra, el control de la anterior no la sigue: ``control`` es ``None`` y ``replaced_action_control``
lo dice, para volver a comprobarlo. Que haya un control no cambia el estado ni la fecha: una acción
con control también vence.

El nombre del responsable es el de un usuario de la plataforma, como en el panel de vencidos (O-16);
nunca una persona observada. Lo del ensayo no sale (``shared.trial``, A-152).
"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import text

from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.loop.adapters.postgres.list_facts import MAX_SUMMARY_CHARS
from vigia_platform.loop.calendar import last_day
from vigia_platform.loop.domain.enums import (
    DefinitiveSolutionMissing,
    FindingLifecycleState,
    InterimProtection,
)
from vigia_platform.loop.domain.time_aggregation import presented
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import trial_sql

__all__ = ["MAX_SOLUTIONS", "Solution", "SolutionControl", "SolutionService", "ZoneSolutions"]

MAX_SOLUTIONS: Final = 100
"""Soluciones por respuesta ``[estimación propia]``; con más, ``truncated`` lo dice."""

_ZONE: Final = text(
    "SELECT z.zone_id, z.plant_id, p.timezone FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id"
)
_SOLUTIONS: Final = text(
    "SELECT f.finding_state_id, f.subject_kind, f.lifecycle_state, f.occurred_at_exact,"
    " f.single_occupancy_zone, f.aggregation_window_minutes, f.due_at, f.overdue_days,"
    " a.action_id, a.action_type, left(a.action_description, :chars) AS summary,"
    " u.display_name AS assignee_display_name,"
    " (SELECT to_jsonb(c) FROM loop.interim_control AS c"
    " WHERE c.organization_id = a.organization_id AND c.plant_id = a.plant_id"
    " AND c.action_id = a.action_id AND NOT EXISTS (SELECT 1 FROM loop.interim_control AS n"
    " WHERE n.organization_id = c.organization_id AND n.previous_control_id = c.control_id))"
    " AS control,"
    " EXISTS (SELECT 1 FROM loop.interim_control AS o"
    " WHERE o.organization_id = f.organization_id AND o.plant_id = f.plant_id"
    " AND o.subject_id = f.subject_id AND o.action_id <> a.action_id) AS replaced"
    " FROM loop.finding_state AS f JOIN loop.corrective_action AS a"
    " ON a.organization_id = f.organization_id AND a.plant_id = f.plant_id"
    " AND a.action_id = f.current_action_id"
    " LEFT JOIN identity.user_account AS u"
    " ON u.organization_id = a.organization_id AND u.user_id = a.assignee_user_id"
    " WHERE f.organization_id = :organization_id AND f.plant_id = :plant_id"
    " AND f.zone_id = :zone_id AND f.zone_gate_status_at_event = 'approved'"
    " AND f.lifecycle_state IN ('action_assigned', 'overdue') AND NOT @TRIAL@"
    " ORDER BY (f.lifecycle_state = 'overdue' OR f.due_at <= :now) DESC, f.due_at,"
    " f.finding_state_id LIMIT :limit".replace("@TRIAL@", trial_sql("f"))
)
_READ: Final = PermissionKey.FINDINGS_READ


class _Database(Protocol):
    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class SolutionControl:
    """Qué protege hoy, y qué falta para la solución definitiva."""

    control_id: uuid.UUID
    protection: InterimProtection
    protection_detail: str | None
    missing: DefinitiveSolutionMissing
    missing_detail: str | None
    verified_day: date
    review_day: date
    review_late: bool
    """Pasó el día de la revisión y nadie la hizo; ese mismo día todavía está a tiempo."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Solution:
    finding_state_id: uuid.UUID
    subject_kind: str
    lifecycle_state: FindingLifecycleState
    occurred_at: datetime
    """Agregada en una zona unipersonal (BR-LAZ-06)."""
    time_aggregated: bool
    action_id: uuid.UUID
    action_type: str
    summary: str
    """El principio de lo que se hará, en una línea; cortado, termina en «…»."""
    assignee_display_name: str | None
    due_day: date
    overdue: bool
    control: SolutionControl | None
    replaced_action_control: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneSolutions:
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    items: tuple[Solution, ...]
    truncated: bool


def _moment(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def _summary(written: str) -> str:
    line = " ".join(written.split())
    if len(written) <= MAX_SUMMARY_CHARS:
        return line
    return line[: MAX_SUMMARY_CHARS - 1].rstrip() + "…"


def _control(value: Any, now: datetime, timezone: ZoneInfo) -> SolutionControl | None:
    if value is None:
        return None
    row: Mapping[str, Any] = json.loads(value) if isinstance(value, str | bytes) else value
    review = _moment(row["review_due_at"])
    return SolutionControl(
        control_id=uuid.UUID(str(row["control_id"])),
        protection=InterimProtection(row["protection"]),
        protection_detail=row["protection_detail"],
        missing=DefinitiveSolutionMissing(row["missing"]),
        missing_detail=row["missing_detail"],
        verified_day=_moment(row["verified_at"]).astimezone(timezone).date(),
        review_day=review.astimezone(timezone).date(),
        review_late=review.astimezone(timezone).date() < now.astimezone(timezone).date(),
    )


def _solution(row: Mapping[str, Any], now: datetime, timezone: ZoneInfo) -> Solution:
    state = FindingLifecycleState(row["lifecycle_state"])
    single = bool(row["single_occupancy_zone"])
    due_at = _moment(row["due_at"])
    control = _control(row["control"], now, timezone)
    return Solution(
        finding_state_id=uuid.UUID(str(row["finding_state_id"])),
        subject_kind=str(row["subject_kind"]),
        lifecycle_state=state,
        occurred_at=presented(
            _moment(row["occurred_at_exact"]),
            single_occupancy=single,
            window_minutes=int(row["aggregation_window_minutes"]),
        ),
        time_aggregated=single,
        action_id=uuid.UUID(str(row["action_id"])),
        action_type=str(row["action_type"]),
        summary=_summary(str(row["summary"])),
        assignee_display_name=row["assignee_display_name"],
        due_day=last_day(due_at, timezone),
        overdue=state is FindingLifecycleState.OVERDUE or due_at <= now,
        control=control,
        replaced_action_control=control is None and bool(row["replaced"]),
    )


@repository
class SolutionService:
    """``GET /loop/zones/{zone_id}/solutions``."""

    def __init__(self, *, database: _Database, authorizer: Authorizer, clock: Clock) -> None:
        self._database = database
        self._authorizer = authorizer
        self._clock = clock

    def __repr__(self) -> str:
        return "SolutionService()"

    async def of_zone(self, context: ScopeContext, zone_id: uuid.UUID) -> ZoneSolutions:
        """Las de la zona; inexistente, de otra organización o fuera de alcance, igual."""
        if not isinstance(context, ScopeContext) or type(zone_id) is not uuid.UUID:
            raise ResourceNotFound()
        organization_id = context.organization_id
        async with self._database.transaction(context) as transaction:
            zone = (
                await transaction.execute(
                    _ZONE, {"organization_id": organization_id, "zone_id": zone_id}
                )
            ).first()
        if zone is None:
            await self._authorizer.deny(context, _READ, Resource(organization_id, "zone", zone_id))
        plant_id = uuid.UUID(str(zone.plant_id))
        authorized = await self._authorizer.authorize(
            context, _READ, Resource.zone(organization_id, plant_id, zone_id)
        )
        now = self._clock.now()
        async with self._database.transaction(authorized) as transaction:
            rows = (
                await transaction.execute(
                    _SOLUTIONS,
                    {
                        "organization_id": organization_id,
                        "plant_id": plant_id,
                        "zone_id": zone_id,
                        "chars": MAX_SUMMARY_CHARS + 1,
                        "now": now,
                        "limit": MAX_SOLUTIONS + 1,
                    },
                )
            ).all()
        timezone = ZoneInfo(str(zone.timezone))
        return ZoneSolutions(
            zone_id=zone_id,
            plant_id=plant_id,
            items=tuple(
                _solution(dict(row._mapping), now, timezone) for row in rows[:MAX_SOLUTIONS]
            ),
            truncated=len(rows) > MAX_SOLUTIONS,
        )
