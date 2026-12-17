"""Quién lee las entradas de evidencia de una acción, y qué hace con la foto de un control (A-143).

La foto de un control temporal es una entrada ``action_evidence_added``, con su adjunto en
``loop.closure_attachment``, que **no** prueba la solución. Cada lector está aquí con su motivo. Uno
nuevo pone la prueba en rojo: antes de añadirlo, que pregunte a ``loop.domain.solution_evidence`` o
diga por qué no le hace falta.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

SOURCE: Final = Path(__file__).resolve().parents[2] / "src/vigia_platform"
MENTION: Final = re.compile(
    r"action_evidence_(?:added|entry)|ACTION_EVIDENCE_(?:ADDED|ENTRY)|_EVIDENCE_ENTRY|EVIDENCE_TYPE"
    # Sus adjuntos también: sin la entrada no se sabe si uno es la foto de un control.
    r"|\bclosure_attachment\b|\bCLOSURE_ATTACHMENT\b"
)
ASKS: Final = re.compile(r"CONTROL_PHOTO_SQL|control_photo_ids")

ASKING: Final = {
    "loop/domain/solution_evidence.py": "la pregunta",
    "loop/application/closure.py": "ni basta para cerrar ni la cita el cierre",
    "loop/adapters/postgres/list_facts.py": "no cuenta en «ya tiene evidencia» de las listas",
    "loop/application/timeline.py": "su hito es ``interim_control_photo``, no una evidencia",
}
"""Los que preguntan si es evidencia de la solución."""
OTHERS: Final = {
    "loop/adapters/attachments/repository.py": "abre un adjunto por su identificador",
    "loop/application/attachments.py": "nombra el adjunto en la auditoría de su descarga",
    "shared/ratelimit.py": "limita cuántas veces se abre un adjunto",
    "loop/application/evidence.py": "la escribe; la de un control, sin aviso",
    "loop/application/locks.py": "solo nombra la tabla en su explicación",
    "loop/application/unrecoverable.py": "busca a qué entrada pertenece un adjunto perdido",
    "loop/adapters/attachments/verify.py": "solo nombra el registro en su explicación",
    "loop/adapters/http/timeline_routes.py": "solo nombra el registro en su explicación",
    "loop/adapters/postgres/tables.py": "la forma de la tabla",
    "loop/domain/enums.py": "los nombres de los hitos",
    "loop/events.py": "el evento que no se emite por la foto de un control",
    "loop/projection/fold.py": "no cambia el estado de la observación",
    "loop/record_types.py": "la forma del registro",
    "loop/registration.py": "el manifiesto de tipos y eventos",
    "accreditation/adoption/counter.py": "registrar un control también es usar la plataforma",
    "accreditation/export/contents.py": "lleva al expediente todos los adjuntos, también ese",
    "accreditation/export_verifier.py": "exige que cada adjunto viaje o conste perdido",
    "accreditation/metrics/compute.py": "cuenta cierres por la evidencia que citan: nunca esa",
    "notifications/catalog.py": "a quién se avisa del evento, que por ella no sale",
}
"""Los que no lo necesitan, y por qué."""


def _readers() -> dict[str, str]:
    return {
        str(path.relative_to(SOURCE)): source
        for path in sorted(SOURCE.rglob("*.py"))
        if MENTION.search(source := path.read_text(encoding="utf-8"))
    }


def test_every_reader_of_action_evidence_is_known() -> None:
    assert not set(ASKING) & set(OTHERS)
    assert set(_readers()) | {"loop/domain/solution_evidence.py"} == set(ASKING) | set(OTHERS)


def test_m_lector_por_su_cuenta_those_that_show_or_count_it_ask_the_same_question() -> None:
    for path in ASKING:
        assert ASKS.search((SOURCE / path).read_text(encoding="utf-8")), path
    # La condición está escrita en un solo sitio.
    condition = re.compile(r"\b\w+\.evidence_entry_id\s*=\s*\w+\.evidence_entry_id")
    written = [
        str(path.relative_to(SOURCE))
        for path in SOURCE.rglob("*.py")
        if condition.search(path.read_text(encoding="utf-8"))
    ]
    assert written == ["loop/domain/solution_evidence.py"]
