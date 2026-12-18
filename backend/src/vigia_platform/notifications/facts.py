"""El hecho de un aviso (entrega 7, 7A): dónde, qué día y a qué hora ocurrió.

Se arma **al leer**, para decirlo en una frase, y vale también para los avisos ya guardados, que no
se reescriben.

- La hora es la del hecho, no la del aviso: la de una observación nueva es cuándo empezó, aunque
  llegara horas después; una acción venció su último día, sin hora; lo demás, cuando se registró.
- En una zona unipersonal (BR-LAZ-06), la ventana y su duración, nunca la hora: tampoco la de
  llegada del aviso (``created_at``), que el nodo manda a los segundos del hecho.
- Si la observación no se puede abrir, el aviso de que llegó no dice cuándo: no se aproxima.
- El nombre de la zona solo sale si sigue en el alcance de la persona.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import text

from vigia_platform.loop.adapters.postgres.inbox_query import SessionScope
from vigia_platform.loop.calendar import last_day
from vigia_platform.loop.domain.time_aggregation import MAX_WINDOW_MINUTES, presented
from vigia_platform.notifications.catalog import OBSERVATION_EVENTS
from vigia_platform.notifications.observations import Observation, ReadRows

__all__ = ["ARRIVALS", "Fact", "GateChange", "Place", "fact_of", "find_places"]

ARRIVALS: Final = frozenset(
    {"finding_received", "detection_for_review_received", "late_segment_attached"}
)
"""Los avisos de algo que el nodo acaba de ver: su hora es la del hecho."""
_OVERDUE: Final = frozenset({"finding_overdue", "finding_escalated"})
"""Lo que ocurrió es que pasó un plazo: se dice por su último día."""

_PLACES: Final = text(
    "SELECT z.zone_id, z.name, p.timezone, v.single_occupancy, v.aggregation_window_minutes"
    " FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " LEFT JOIN catalog.zone_catalog_version AS v ON v.organization_id = z.organization_id"
    " AND v.plant_id = z.plant_id AND v.zone_id = z.zone_id AND v.superseded_at IS NULL"
    " WHERE z.organization_id = :organization_id"
    " AND z.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND (CAST(:organization_wide AS boolean)"
    " OR z.plant_id = ANY(CAST(:scope_plant_ids AS uuid[]))"
    " OR z.zone_id = ANY(CAST(:scope_zone_ids AS uuid[])))"
)


class GateChange(enum.StrEnum):
    """Los dos cambios de una aprobación que se avisan con urgencia, y no se pueden confundir."""

    REVOKED = "revoked"
    WITHOUT_AGREEMENT = "without_agreement"


@dataclass(frozen=True, slots=True)
class Place:
    """Una zona del alcance de quien lee."""

    zone_id: uuid.UUID
    name: str
    timezone: str
    window_minutes: int | None
    """Su ventana si hoy es unipersonal."""


@dataclass(frozen=True, slots=True)
class Fact:
    """Lo que la frase del aviso necesita; lo que no se sabe queda en ``None``."""

    zone_id: uuid.UUID | None
    zone_label: str | None
    timezone: str | None
    day: date | None
    """El día de la planta."""
    at: datetime | None
    """La hora o, con ``window_minutes``, el inicio de la ventana."""
    window_minutes: int | None
    situation_es: str | None
    period: str | None
    """El mes del paquete, ``AAAA-MM``."""
    gate_change: GateChange | None
    """Qué tiene de particular el cambio de una aprobación de la zona (A-144)."""
    received_at: datetime
    """Cuándo llegó el aviso, tan exacto como se puede decir."""


async def find_places(
    read: ReadRows,
    organization_id: uuid.UUID,
    zone_ids: Sequence[uuid.UUID],
    scope: SessionScope,
) -> Mapping[uuid.UUID, Place]:
    """Las zonas pedidas que están en el alcance, en una sentencia."""
    if not zone_ids:
        return {}
    rows = await read(
        _PLACES,
        {
            "organization_id": organization_id,
            "zone_ids": sorted(set(zone_ids)),
            "organization_wide": scope.organization_wide,
            "scope_plant_ids": list(scope.plant_ids),
            "scope_zone_ids": list(scope.zone_ids),
        },
    )
    return {
        uuid.UUID(str(row.zone_id)): Place(
            zone_id=uuid.UUID(str(row.zone_id)),
            name=str(row.name),
            timezone=str(row.timezone),
            # Sin catálogo no se sabe si es unipersonal: como si lo fuera.
            window_minutes=None
            if row.single_occupancy is False
            else int(row.aggregation_window_minutes or MAX_WINDOW_MINUTES),
        )
        for row in rows
    }


def _last_day(payload: Mapping[str, object], timezone: str) -> date | None:
    """El último día del plazo (``loop.calendar.last_day``)."""
    due = payload.get("due_at")
    if not isinstance(due, str):
        return None
    try:
        moment = datetime.fromisoformat(due.replace("Z", "+00:00"))
        if moment.tzinfo is None:  # sin zona horaria no se sabe qué día es en la planta
            return None
        return last_day(moment, timezone)
    except (ValueError, TypeError):  # ilegible o fuera del calendario
        return None


def _gate_change(event_name: str, payload: Mapping[str, object]) -> GateChange | None:
    """Retirada, o uso aprobado sin acuerdo firmado; ``None`` si no es ninguna de las dos."""
    if event_name == "gate_state_changed":
        if payload.get("status") == "revoked":
            return GateChange.REVOKED
        without = payload.get("usage_basis") == "without_agreement"
        return GateChange.WITHOUT_AGREEMENT if without else None
    if event_name == "zone_activated" and payload.get("agreement_id") is None:
        return None if payload.get("approval_id") is None else GateChange.WITHOUT_AGREEMENT
    return None


def fact_of(
    event_name: str,
    payload: Mapping[str, object],
    created_at: datetime,
    place: Place | None,
    observation: Observation | None,
) -> Fact:
    """El hecho del aviso, con lo que quien lee puede saber de él."""
    arrival = event_name in ARRIVALS
    window: int | None = None
    if observation is not None:
        window = observation.window_minutes
    elif event_name in OBSERVATION_EVENTS:
        # Sin la observación manda la zona; sin ninguna de las dos, la ventana más ancha.
        window = (
            place.window_minutes if place is not None else (MAX_WINDOW_MINUTES if arrival else None)
        )
    received_at = presented(
        created_at, single_occupancy=window is not None, window_minutes=window or MAX_WINDOW_MINUTES
    )
    period = payload.get("period")
    timezone = None if place is None else place.timezone
    day: date | None = None
    at: datetime | None = received_at
    if arrival:
        at = None if observation is None else observation.started_at
    elif event_name in _OVERDUE and timezone is not None:
        day = _last_day(payload, timezone)
        at = received_at if day is None else None
    if at is not None and timezone is not None:
        day = at.astimezone(ZoneInfo(timezone)).date()
    return Fact(
        zone_id=None if place is None else place.zone_id,
        zone_label=None if place is None else place.name,
        timezone=timezone,
        day=day,
        at=at,
        window_minutes=None if at is None else window,
        situation_es=None if observation is None else observation.situation_es,
        period=period if isinstance(period, str) else None,
        gate_change=_gate_change(event_name, payload),
        received_at=received_at,
    )
