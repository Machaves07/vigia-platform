"""Nivel área de la jerarquía: organización → planta → **área** → zona (TASK-620; V3.10, § 6).

Módulo puro, sin dependencias. El área es **solo agrupación**, no alcance de seguridad: los
permisos, las concesiones y el aislamiento siguen por organización, planta y zona (§ 6 del plan),
así que ni la matriz de permisos ni la seguridad a nivel de fila conocen el área.

- ``AreaStatus``: ``active`` o ``retired``. Un área retirada no recibe zonas ni vuelve a
  ``active`` (la reactivación queda fuera del corte); un área con zonas no se retira.
- Una planta con al menos un área ``active`` exige ``area_id`` en cada zona nueva; una planta sin
  áreas crea zonas como antes (compatibilidad hasta la consola de TASK-622).
- El código de un área (como el de planta y zona) no cambia; el nombre sí, con su registro.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass

__all__ = ["AreaSpec", "AreaStatus", "AreaView"]


class AreaStatus(enum.StrEnum):
    """Estado de un área (``identity.area.status``)."""

    ACTIVE = "active"
    RETIRED = "retired"


@dataclass(frozen=True, slots=True)
class AreaSpec:
    """Un área nueva de una planta: código (único en la planta) y nombre."""

    code: str
    name: str


@dataclass(frozen=True, slots=True)
class AreaView:
    area_id: uuid.UUID
    plant_id: uuid.UUID
    code: str
    name: str
    status: AreaStatus
