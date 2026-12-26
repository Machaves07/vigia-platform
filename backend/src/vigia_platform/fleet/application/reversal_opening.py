"""Abrir un trozo original cifrado de la foto con la bóveda (difuminado reversible; v1.8.0).

``open_reversal_patch(vault, photo, patch)`` hace, en memoria y sin escribir nada:

1. comprueba la suma del cifrado (``vigia_contracts.reversal.reversal_patch_problem``);
2. pide a la bóveda la clave AES-256 del trozo (``ReversalVault.unwrap_key``, que abre
   ``wrapped_key_base64`` con la privada del mes sin sacarla de la bóveda);
3. descifra con AES-256-GCM y los datos asociados del contrato (``reversal_patch_aad``: la foto, su
   índice, la caja y la llave). Un trozo copiado a otra foto u otra caja no se descifra. La clave
   tiene que medir 32 bytes, el nonce 12 y la clave cerrada 512; si no, ``envelope_invalid``;
4. comprueba que lo descifrado es un JPEG de exactamente la caja, sin metadatos ocultos
   (``patch_plaintext_problem``).

**De dónde salen los datos asociados.** ``photo_id`` y ``photo_index`` son los del **registro de la
foto** (``fleet.episode_photo``: ``photo_id`` y ``photo_index``; 0 si la fila o el registro no lo
traen o lo traen nulo, como hace el nodo, que cifra con ``photo_index`` 0 cuando falta); la caja y
la llave, las del propio trozo.

Devuelve los bytes del JPEG original de la caja; lanza ``PatchNotOpened`` con un motivo de una
lista cerrada. Un sobre mal formado (falta un campo, un tipo inesperado, base64 inválido, tamaños
que no son los del algoritmo) es siempre ``envelope_invalid``, nunca otra excepción.

**No se cablea a ninguna pantalla ni orden todavía** (lo usarán el lote de entrenamiento y la
apertura del administrador, como herramienta aparte): lo prueban el adaptador falso y una bóveda
OpenBao de verdad.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import Any, Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from vigia_contracts.reversal import (
    REVERSAL_ALGORITHM,
    patch_plaintext_problem,
    reversal_patch_aad,
    reversal_patch_problem,
)

from vigia_platform.shared.reversal_vault import ReversalVault, VaultError

__all__ = ["OPEN_PROBLEMS", "PatchNotOpened", "open_reversal_patch"]

AES_KEY_BYTES: Final = 32
NONCE_BYTES: Final = 12
WRAPPED_KEY_BYTES: Final = 512

OPEN_PROBLEMS: Final = frozenset(
    {
        "algorithm_unknown",
        "ciphertext_mismatch",
        "envelope_invalid",
        "vault_error",
        "vault_key_unknown",
        "vault_refused",
        "vault_sealed",
        "vault_unavailable",
        "tag_invalid",
        "not_jpeg",
        "hidden_data",
        "wrong_size",
    }
)
"""Motivos de ``PatchNotOpened``."""


class PatchNotOpened(Exception):
    """El trozo no se abrió. ``reason`` es de ``OPEN_PROBLEMS``; nunca lleva bytes."""

    def __init__(self, reason: str) -> None:
        if reason not in OPEN_PROBLEMS:  # pragma: no cover - solo los de este módulo
            raise ValueError(f"motivo desconocido: {reason}")
        super().__init__(reason)
        self.reason = reason


def _decoded(value: object) -> bytes:
    try:
        return base64.b64decode(str(value), validate=True)
    except (binascii.Error, ValueError):
        raise PatchNotOpened("envelope_invalid") from None


async def open_reversal_patch(
    vault: ReversalVault, photo: Mapping[str, Any], patch: Mapping[str, Any]
) -> bytes:
    """El JPEG original de la caja de ``patch``, un trozo de ``photo`` (el registro de la foto
    con al menos ``photo_id`` y, si lo tiene, ``photo_index``)."""
    try:
        if patch.get("algorithm") != REVERSAL_ALGORITHM:
            raise PatchNotOpened("algorithm_unknown")
        if reversal_patch_problem(patch) is not None:
            raise PatchNotOpened("ciphertext_mismatch")
        key = patch["key"]
        key_id, key_version = str(key["key_id"]), int(key["key_version"])
        wrapped = _decoded(patch["wrapped_key_base64"])
        nonce = _decoded(patch["nonce_base64"])
        ciphertext = _decoded(patch["ciphertext_base64"])
        region = patch["region"]
        index = photo.get("photo_index")
        aad = reversal_patch_aad(
            {"photo_id": str(photo["photo_id"]), "photo_index": 0 if index is None else int(index)},
            patch,
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise PatchNotOpened("envelope_invalid") from None
    if len(nonce) != NONCE_BYTES or len(wrapped) != WRAPPED_KEY_BYTES:
        raise PatchNotOpened("envelope_invalid")
    try:
        aes_key = await vault.unwrap_key(key_id, key_version, wrapped)
    except VaultError as error:
        raise PatchNotOpened(error.code) from None
    except ValueError:
        raise PatchNotOpened("envelope_invalid") from None
    if len(aes_key) != AES_KEY_BYTES:
        raise PatchNotOpened("envelope_invalid")
    try:
        plaintext = AESGCM(aes_key).decrypt(nonce, ciphertext, aad)
    except InvalidTag:
        raise PatchNotOpened("tag_invalid") from None
    try:
        problem = patch_plaintext_problem(plaintext, region)
    except (KeyError, TypeError, ValueError):
        raise PatchNotOpened("envelope_invalid") from None
    if problem is not None:
        raise PatchNotOpened(problem.value)
    return plaintext
