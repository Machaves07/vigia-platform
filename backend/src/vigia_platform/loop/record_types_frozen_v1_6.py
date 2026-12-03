"""Listas cerradas del lazo **congeladas** tal como las persistió ``main`` antes de TASK-619.

TASK-619 añade ``controlled_risk`` a ``FindingLifecycleState`` y a ``ClassificationOutcome``
(``loop.domain.enums``). Los esquemas que la tabla ``ledger.record_type`` y la de tipos de evento ya
guardan citan esas dos listas: ``classification`` (``outcome`` y ``previous_outcome``),
``late_segment_attached`` versión 1 (``episode_state_at_arrival``) y los eventos
``finding_confirmed``, ``finding_discarded`` y ``finding_reclassified``. Si cambiaran, la plataforma
no arrancaría sobre una base existente (``RegistryStartupError``, BR-NUC-52, como en VIG-457).

Por eso esos esquemas siguen con estas copias **exactas** (mismo nombre, misma documentación, mismos
valores): su esquema JSON es idéntico al persistido. Una persona nunca clasifica como
``controlled_risk`` (la escribe el sistema, ``controlled_risk_classification``) y
``late_segment_attached`` sube a la versión 2 con la lista vigente, porque un tramo tardío sí puede
llegar a un hallazgo ``controlled_risk``.
"""

from __future__ import annotations

import enum
from typing import Annotated, Literal

from pydantic import Field, StrictInt
from vigia_contracts.models.common import UUID, Timestamp

from vigia_platform.ledger.registry import ContentModel

__all__ = ["ClassificationOutcome", "FindingLifecycleState", "LateSegmentAttachedV1"]

MAX_DELAY_MS = 366 * 24 * 3600 * 1000
"""El tope de ``delay_ms`` de la versión 1 (el mismo de ``loop.record_types``)."""


class FindingLifecycleState(enum.StrEnum):
    """``finding_lifecycle_state``: el estado del hallazgo en el lazo (RF-PLA-02, respuesta 6).

    No existe un estado «sin hallazgos» ni «seguro» (P2)."""

    RECEIVED = "received"
    IN_REVIEW = "in_review"
    DISCARDED = "discarded"
    OPEN = "open"
    ACTION_ASSIGNED = "action_assigned"
    OVERDUE = "overdue"
    CLOSED = "closed"
    UNCLOSABLE = "unclosable"
    SUSPENDED_BY_RECLASSIFICATION = "suspended_by_reclassification"


class ClassificationOutcome(enum.StrEnum):
    """``classification_outcome`` (RF-PLA-01, H-21)."""

    CONFIRMED = "confirmed"
    AUTHORIZED_OPERATION = "authorized_operation"
    FALSE_POSITIVE = "false_positive"


class LateSegmentAttachedV1(ContentModel):
    """Un tramo que llega tarde se adjunta al episodio; nunca reabre el lazo (§5.2)."""

    segment_record_id: UUID
    episode_id: UUID
    segment_index: Annotated[StrictInt, Field(ge=0, le=2**31 - 1)]
    previous_segment_record_id: UUID | None = None
    received_at: Timestamp
    episode_state_at_arrival: FindingLifecycleState
    reopened_loop: Literal[False]
    delay_ms: Annotated[StrictInt, Field(ge=0, le=MAX_DELAY_MS)]
