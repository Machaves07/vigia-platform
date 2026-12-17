"""Qué hizo dudosa a una detección, en el detalle del lazo (7E, O-99).

Aparte de ``findings_routes``: solo va en ``subject_kind = detection``. Una dudosa no es una
observación medida, así que aquí no hay ninguna duración ni exposición.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict

from vigia_platform.loop.application.detail import DoubtView
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = ["DoubtOut", "DoubtResolutionOut", "doubt_view"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DoubtResolutionOut(_Strict):
    """Cómo se resolvió en la cola (T05 o T06); el historial trae además quién y con qué rol."""

    resolution_id: uuid.UUID
    outcome: str
    """``review_confirmed`` o ``review_discarded``."""
    reason_category: str
    reason_text: str
    resolved_at: str
    """Exacta, o el inicio de su ventana si la zona es unipersonal."""
    resolved_by_user_id: uuid.UUID


class DoubtOut(_Strict):
    """Lo que el nodo midió y no se atrevió a publicar."""

    review_reason: str
    """``low_confidence``, ``ambiguous``, ``no_bounding_box`` u ``other``."""
    max_confidence: float
    """La mayor confianza del nodo, de 0 a 1."""
    review_threshold: float
    """Desde aquí, el nodo la manda a revisar."""
    publication_threshold: float
    """Desde aquí, el nodo la da por una observación."""
    photos_expired: bool
    """No tiene fotos porque ya pasó el plazo para guardarlas (``false``: las tiene, o no
    llegaron)."""
    resolution: DoubtResolutionOut | None


def doubt_view(doubt: DoubtView | None) -> DoubtOut | None:
    if doubt is None:
        return None
    resolution = doubt.resolution
    return DoubtOut(
        review_reason=doubt.review_reason,
        max_confidence=doubt.max_confidence,
        review_threshold=doubt.review_threshold,
        publication_threshold=doubt.publication_threshold,
        photos_expired=doubt.photos_expired,
        resolution=(
            None
            if resolution is None
            else DoubtResolutionOut(
                resolution_id=resolution.resolution_id,
                outcome=resolution.outcome,
                reason_category=resolution.reason_category,
                reason_text=resolution.reason_text,
                resolved_at=format_timestamp(resolution.resolved_at),
                resolved_by_user_id=resolution.resolved_by.user_id,
            )
        ),
    )
