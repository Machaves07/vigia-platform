"""Trozos originales cifrados sintéticos y bóveda falsa (difuminado reversible; contrato v1.8.0).

- ``FakeReversalVault``: el adaptador falso del puerto ``ReversalVault``. Guarda en memoria una
  llave RSA-4096 por mes (``reversion-AAAA-MM``) y abre la clave de un trozo con RSA-OAEP SHA-256,
  como Transit. Se puede **sellar** (``VaultSealed``) y se le puede **destruir** una llave
  (``VaultKeyUnknown``), como a la bóveda de verdad.
- ``reversal_patch``: un trozo cerrado como lo cierra el nodo: un JPEG **sintético** de la caja
  (``episode_photo_support.jpeg``, sin la marca de difuminado: es el «original»), una clave AES-256
  y un nonce al azar, AES-256-GCM con los datos asociados del contrato y la clave cerrada con la
  pública del mes.
- ``with_patches``: la presentación con sus trozos, validada con el lector estricto.

Ninguna imagen real ni ninguna llave de un despliegue: todo se genera aquí (NFR-CTR-43).
"""

from __future__ import annotations

import base64
import functools
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from typing import Any, Final

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from vigia_contracts.models import api
from vigia_contracts.reversal import REVERSAL_ALGORITHM, key_id_for, reversal_patch_aad

from tests.episode_photo_support import jpeg
from vigia_platform.shared.reversal_vault import (
    VaultKeyUnknown,
    VaultRefused,
    VaultSealed,
    check_key_name,
)

__all__ = [
    "OAEP",
    "FakeReversalVault",
    "monthly_key",
    "reversal_patch",
    "with_patches",
]

OAEP: Final = padding.OAEP(
    mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
)


@functools.cache
def monthly_key(key_id: str) -> rsa.RSAPrivateKey:
    """Una llave RSA-4096 sintética por nombre (generarla cuesta; se guarda para toda la sesión)."""
    return rsa.generate_private_key(public_exponent=65537, key_size=4096)


class FakeReversalVault:
    """``ReversalVault`` en memoria: la «privada» del mes nunca sale de aquí."""

    def __init__(self, key_ids: Sequence[str] = ()) -> None:
        self._keys: dict[str, rsa.RSAPrivateKey] = {k: monthly_key(k) for k in key_ids}
        self.sealed = False
        self.calls: list[tuple[str, int]] = []

    def add(self, key_id: str) -> None:
        self._keys[key_id] = monthly_key(key_id)

    def destroy(self, key_id: str) -> None:
        self._keys.pop(key_id, None)

    async def unwrap_key(self, key_id: str, key_version: int, wrapped_key: bytes) -> bytes:
        name, version = check_key_name(key_id, key_version)
        self.calls.append((name, version))
        if self.sealed:
            raise VaultSealed("la bóveda está sellada")
        if name not in self._keys or version != 1:
            raise VaultKeyUnknown("no existe esa llave")
        try:
            return self._keys[name].decrypt(wrapped_key, OAEP)
        except ValueError:
            raise VaultRefused("la bóveda no abre ese cifrado") from None

    async def public_key_pem(self, key_id: str, key_version: int) -> bytes:
        name, version = check_key_name(key_id, key_version)
        if self.sealed:
            raise VaultSealed("la bóveda está sellada")
        if name not in self._keys or version != 1:
            raise VaultKeyUnknown("no existe esa llave")
        return (
            self._keys[name]
            .public_key()
            .public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def reversal_patch(
    photo: Mapping[str, Any],
    region: Mapping[str, int],
    *,
    key_id: str | None = None,
    key_version: int = 1,
    original: bytes | None = None,
    scan: bytes = b"\x12\x34\x56\x78",
    public_key: rsa.RSAPublicKey | None = None,
) -> dict[str, Any]:
    """Un ``ReversalPatch`` de ``photo`` (la presentación, con ``photo_id`` y ``frame_at``) para la
    caja ``region``, cerrado con la pública de ``key_id`` (por defecto, la del mes del cuadro) o
    con ``public_key`` (la de una bóveda de verdad)."""
    key_name = key_id if key_id is not None else key_id_for(str(photo["frame_at"]))
    box = {k: int(region[k]) for k in ("x", "y", "width", "height")}
    plaintext = (
        original
        if original is not None
        else jpeg(box["width"], box["height"], marked=False, scan=scan)
    )
    aes_key, nonce = os.urandom(32), os.urandom(12)
    patch: dict[str, Any] = {
        "region": box,
        "key": {"key_id": key_name, "key_version": key_version},
        "algorithm": REVERSAL_ALGORITHM,
    }
    ciphertext = AESGCM(aes_key).encrypt(nonce, plaintext, reversal_patch_aad(photo, patch))
    lock = public_key if public_key is not None else monthly_key(key_name).public_key()
    wrapped = lock.encrypt(aes_key, OAEP)
    patch.update(
        {
            "wrapped_key_base64": _b64(wrapped),
            "nonce_base64": _b64(nonce).rstrip("="),
            "ciphertext_base64": _b64(ciphertext),
            "ciphertext_sha256": hashlib.sha256(ciphertext).hexdigest(),
        }
    )
    return patch


def with_patches(
    document: Mapping[str, Any], patches: Sequence[Mapping[str, Any]], *, validate: bool = True
) -> dict[str, Any]:
    """``document`` con ``reversal_patches``; con ``validate``, pasa el lector estricto."""
    changed = {**document, "reversal_patches": [dict(p) for p in patches]}
    if validate:
        api.parse_episode_photo_submission(json.dumps(changed).encode())
    return changed
