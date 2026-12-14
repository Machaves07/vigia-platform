"""La acción de una observación tal como la dicen las listas (A-141): puro, sin base.

Lo comparten la bandeja y el histórico. El principio de lo que se hará, quién responde y si ya hay
evidencia; el texto entero está en el detalle, que se audita (BR-LAZ-09).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from vigia_platform.loop.adapters.postgres.list_facts import MAX_SUMMARY_CHARS

__all__ = ["ListedAction", "listed_action"]


@dataclass(frozen=True, slots=True)
class ListedAction:
    summary: str
    """El principio de lo que se hará, en una línea; cortado, termina en «…»."""
    assignee_display_name: str | None
    """El nombre visible de su responsable; ``None`` si su cuenta no es visible (O-16)."""
    has_evidence: bool
    """Ya se registró lo que se hizo: solo falta la firma."""


def listed_action(value: Any) -> ListedAction | None:
    """La acción de una fila (``ACTION_SQL``); ``None`` si no tiene."""
    if value is None:
        return None
    document: Mapping[str, Any] = json.loads(value) if isinstance(value, str | bytes) else value
    written = str(document["summary"])
    summary = " ".join(written.split())
    if len(written) > MAX_SUMMARY_CHARS:
        summary = summary[: MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    name = document["assignee_display_name"]
    return ListedAction(
        summary=summary,
        assignee_display_name=None if name is None else str(name),
        has_evidence=bool(document["has_evidence"]),
    )
