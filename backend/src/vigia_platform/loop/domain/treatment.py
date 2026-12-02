"""Tratamiento de un estándar: «Requiere plan de acción» o «Riesgo controlado» (TASK-619; V3.1 y
V3.2 del plan de salida a productivo de Pope; BR-LAZ-13 a 17).

Módulo **puro** (PAT-LAZ-SEG-09): sin FastAPI, sin SQLAlchemy, sin reloj y sin E/S.

El administrador elige, por estándar de una zona, qué hace la organización con sus hallazgos
**nuevos**:

- ``action_plan_required`` (lo de siempre, y el valor sin ninguna fila): el hallazgo entra
  ``received`` y sigue el lazo (clasificación humana, plan, cierre);
- ``controlled_risk``: un peligro aceptado por la planta (la condición 4 de V3.1, el cambio de
  jumbo). El sistema clasifica el hallazgo al proyectarlo, con resultado y estado terminal propios
  (``controlled_risk``, nunca ``discarded``: observación O-61), sin lazo, sin plan, sin plazo y sin
  aviso; solo cuenta en los conteos y los indicadores y se ve en las listas.

Cada cambio es una **versión** nueva (solo anexar): ``effective_from`` es el instante del servidor
al guardar. Un hallazgo usa la versión vigente en su ``received_at`` (el mismo reloj del servidor),
así que un cambio **no altera** lo ya recibido (``treatment_at``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from vigia_platform.loop.domain.enums import StandardTreatment

__all__ = [
    "DEFAULT_TREATMENT",
    "REASON_MAX_CHARS",
    "REASON_MIN_CHARS",
    "StandardTreatment",
    "TreatmentVersion",
    "applies_controlled_risk",
    "treatment_at",
]

REASON_MIN_CHARS: Final = 10
REASON_MAX_CHARS: Final = 500
"""Límites del motivo de un cambio de tratamiento (como los de la configuración del lazo)."""


DEFAULT_TREATMENT: Final = StandardTreatment.ACTION_PLAN_REQUIRED
"""Sin ninguna versión: el hallazgo sigue el lazo, como antes de TASK-619."""


@dataclass(frozen=True, slots=True)
class TreatmentVersion:
    """Una fila de ``loop.standard_treatment``: una versión del tratamiento de un estándar."""

    zone_id: uuid.UUID
    standard_id: uuid.UUID
    version: int
    treatment: StandardTreatment
    effective_from: datetime
    record_id: uuid.UUID
    """El registro ``standard_treatment_set`` que la creó."""

    def __post_init__(self) -> None:
        if self.effective_from.utcoffset() is None:
            raise ValueError("effective_from debe llevar zona horaria")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("version debe ser un entero de al menos 1")


def treatment_at(
    versions: Iterable[TreatmentVersion], received_at: datetime
) -> TreatmentVersion | None:
    """La versión vigente en ``received_at``: la de mayor ``effective_from`` que no lo supera (a
    igualdad, la de mayor versión). ``None`` si ninguna regía todavía (``DEFAULT_TREATMENT``).

    Una versión que entra en vigor **después** de ``received_at`` nunca cuenta: un cambio de
    tratamiento vale para hallazgos nuevos y no cambia los ya recibidos."""
    if received_at.utcoffset() is None:
        raise ValueError("received_at debe llevar zona horaria")
    vigentes = [version for version in versions if version.effective_from <= received_at]
    if not vigentes:
        return None
    return max(vigentes, key=lambda version: (version.effective_from, version.version))


def applies_controlled_risk(version: TreatmentVersion | None) -> bool:
    """``True`` si la versión vigente clasifica el hallazgo como «Riesgo controlado»."""
    return version is not None and version.treatment is StandardTreatment.CONTROLLED_RISK
