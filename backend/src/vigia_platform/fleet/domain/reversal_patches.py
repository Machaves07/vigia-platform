"""Trozos originales cifrados de la foto del episodio (contrato v1.8.0; difuminado reversible).

Desde v1.8.0 la foto puede traer ``reversal_patches``: el recorte original de cada zona difuminada,
cifrado en el nodo con la llave **pública** del mes de la bóveda (``reversion-AAAA-MM``). El modelo
estricto ya aplicó las reglas r3 a r9 (``schema_invalid``). Aquí, en el paso 6 de la ingesta y
**después** de la idempotencia, las dos reglas de la plataforma
(``vigia_contracts.reversal.reversal_patches_to_drop``): la suma de cada cifrado
(``hash_mismatch``) y el mes de cada llave, que es el de ``received_at`` o el anterior
(``key_month``). Con un motivo, la foto se acepta **sin ninguno** de sus trozos y queda constancia
``reversal_patches_dropped``: la foto visible es evidencia y nunca se pierde por sus trozos.

Los trozos válidos se guardan como **dato opaco** (``fleet.episode_photo_reversal``, ``gob_0058``):
el JSON canónico (RFC 8785) de la lista tal como llegó y su suma. La plataforma no tiene la llave
privada, no los abre y no los sirve en ninguna lectura. El borrado diario quita la fila con la foto
o a los ``RETENTION_MONTHS`` meses de ``frame_at``, el mes de su llave (regla r6).

**Lo que eso no hace.** Quitar la fila no borra las copias de la base, que conservan el cifrado
hasta su propia retención. Lo que deja ilegibles esas copias es **destruir en la bóveda la llave
del mes** (``local/integration/boveda/destruir_mes.sh``, procedimiento mensual del README), y solo
si ninguna copia del almacén de la bóveda que aún tenga esa llave vive más de 30 días.

Dominio puro: sin base ni reloj.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from vigia_contracts.canonical import canonicalize
from vigia_contracts.reversal import DROP_NOTICE, DropReason, reversal_patches_to_drop

__all__ = [
    "DROP_NOTICE",
    "RETENTION_MONTHS",
    "DropReason",
    "ReversalDecision",
    "ReversalRow",
    "reversal_decision",
]

RETENTION_MONTHS: Final = 12
"""Meses que la plataforma guarda los trozos, contados desde ``frame_at`` (el mes de su llave). La
destrucción de la llave del mes en la bóveda es una orden aparte (``destruir_mes.sh``)."""


@dataclass(frozen=True, slots=True)
class ReversalRow:
    """Una fila de ``fleet.episode_photo_reversal`` (``gob_0058``)."""

    organization_id: uuid.UUID
    photo_id: uuid.UUID
    plant_id: uuid.UUID
    frame_at: datetime
    received_at: datetime
    patch_count: int
    patches: bytes
    """JSON canónico (RFC 8785) de ``reversal_patches`` tal como llegó."""
    patches_sha256: str

    def __repr__(self) -> str:
        # Nunca los trozos (NFR-GOB-25).
        return f"ReversalRow(photo_id={self.photo_id}, patch_count={self.patch_count})"


@dataclass(frozen=True, slots=True)
class ReversalDecision:
    """Qué hace la ingesta con los trozos de una foto: guardarlos (``row``), descartarlos con su
    motivo (``dropped``) o nada (la foto no los trae)."""

    row: ReversalRow | None = None
    dropped: DropReason | None = None


def reversal_decision(submission: Mapping[str, Any], received_at: datetime) -> ReversalDecision:
    """La decisión del paso 6 sobre los trozos de ``submission`` (ya validada por el modelo
    estricto, así que trae ``image`` y ``frame_at`` si trae trozos), recibida en ``received_at``.

    ``ValueError`` si ``received_at`` no lleva zona horaria (lo exige el contrato)."""
    patches = submission.get("reversal_patches")
    if not patches:
        return ReversalDecision()
    reason = reversal_patches_to_drop(submission, received_at)
    if reason is not None:
        return ReversalDecision(dropped=reason)
    canonical = canonicalize(list(patches))
    return ReversalDecision(
        row=ReversalRow(
            organization_id=uuid.UUID(str(submission["organization_id"])),
            photo_id=uuid.UUID(str(submission["photo_id"])),
            plant_id=uuid.UUID(str(submission["plant_id"])),
            frame_at=datetime.fromisoformat(str(submission["frame_at"])),
            received_at=received_at,
            patch_count=len(patches),
            patches=canonical,
            patches_sha256=hashlib.sha256(canonical).hexdigest(),
        )
    )
