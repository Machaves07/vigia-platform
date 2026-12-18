"""La acción de una observación tal como la dicen las listas (A-141): puro, sin base.

Lo comparten la bandeja y el histórico. El principio de lo que se hará, el cargo de quien responde y
si ya hay evidencia; el texto entero y el nombre están en el detalle, que se audita (BR-LAZ-09).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from vigia_platform.loop.adapters.postgres.list_facts import MAX_SUMMARY_CHARS

__all__ = ["ListedAction", "listed_action"]


@dataclass(frozen=True, slots=True)
class ListedAction:
    summary: str
    """El principio de lo que se hará, en una línea; cortado, termina en «…»."""
    assignee_role: str | None
    """El rol con que su responsable cubre hoy la zona; ``None`` si ya no la cubre."""
    has_evidence: bool
    """Ya se registró lo que se hizo: solo falta la firma."""
    control_review_due_at: datetime | None
    """Cuándo se revisa su control temporal (A-143); ``None`` si no tiene. No cambia su fecha."""


def listed_action(value: Any) -> ListedAction | None:
    """La acción de una fila (``ACTION_SQL``); ``None`` si no tiene."""
    if value is None:
        return None
    document: Mapping[str, Any] = json.loads(value) if isinstance(value, str | bytes) else value
    written = str(document["summary"])
    summary = " ".join(written.split())
    if len(written) > MAX_SUMMARY_CHARS:
        summary = summary[: MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    role = document["assignee_role"]
    review = document.get("control_review_due_at")
    return ListedAction(
        summary=summary,
        assignee_role=None if role is None else str(role),
        has_evidence=bool(document["has_evidence"]),
        control_review_due_at=None if review is None else datetime.fromisoformat(str(review)),
    )
