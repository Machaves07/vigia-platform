"""¿Esa entrada es evidencia de la solución? (A-143).

La foto de un control temporal se guarda como una entrada de evidencia de la acción
(``action_evidence_added``), pero prueba qué protege hoy, no que el riesgo se resolvió. Quien lea
entradas lo pregunta **aquí**, en SQL o sobre los registros:
``tests/unit/test_solution_evidence_readers.py`` nombra a todos los lectores y falla si aparece
otro.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

__all__ = ["CONTROL_PHOTO_SQL", "control_photo_ids"]

CONTROL_PHOTO_SQL: Final = """EXISTS (
    SELECT 1 FROM loop.interim_control w
    WHERE w.organization_id = v.organization_id AND w.plant_id = v.plant_id
      AND w.action_id = v.action_id AND w.evidence_entry_id = v.evidence_entry_id)"""
"""¿La entrada ``v`` (``loop.action_evidence_entry``) es la foto de un control temporal?"""


def control_photo_ids(records: Iterable[tuple[str, Mapping[str, Any]]]) -> frozenset[str]:
    """Las entradas que son la foto de un control, entre los registros ``(tipo, contenido)``."""
    return frozenset(
        str(content["evidence_entry_id"])
        for record_type, content in records
        if record_type == "interim_control_recorded" and content.get("evidence_entry_id")
    )
