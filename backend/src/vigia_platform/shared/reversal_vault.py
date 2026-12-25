"""Puerto de la bóveda de llaves de la reversión (difuminado reversible; contrato v1.8.0).

El nodo cierra cada trozo original de la foto con una clave AES-256 al azar, y esa clave con la
llave **pública** RSA-4096 del mes (``reversion-AAAA-MM``). La llave privada **nunca sale** de la
bóveda (OpenBao, motor Transit, en el mismo despliegue): la plataforma le pide que abra la clave de
un trozo (``unwrap_key``) y recibe solo esa clave. Con ella, ``fleet.application.reversal_opening``
descifra el trozo en memoria.

- ``ReversalVault``: el puerto. ``unwrap_key`` (``transit/decrypt/reversion-*``) y
  ``public_key_pem`` (``transit/keys/reversion-*``, lo único que lee además el token de la
  plataforma, política ``plataforma-reversion`` de ``local/integration/boveda``).
- ``OpenBaoTransitVault``: el adaptador HTTP. El token se lee de un archivo en cada petición (lo
  deja ``inicializar.sh`` fuera de git, 0600) y nunca va a un registro, una traza ni un ``repr``.
  En productivo la bóveda va con TLS y solo la alcanza esa herramienta.
  Una bóveda **sellada** responde 503: ``VaultSealed``, que no es un fallo de la plataforma (la
  ingesta y la consola siguen; solo esperan las aperturas).

**Dónde vive el token.** Solo en una **herramienta aparte** que abre trozos (el lote de
entrenamiento o la orden de administración que se construyan después), montado solo en ella.
**Nunca** en ``vigia-api`` ni en ``vigia-worker``: así una petición o una tarea comprometida no
puede abrir nada, y la bóveda solo ve peticiones de esa herramienta.

**Todavía no se cablea a ninguna pantalla ni orden.** Las pruebas usan un adaptador falso
(``tests/reversal_support.py``) que guarda la privada en memoria, y una bóveda OpenBao real con la
política de verdad (``tests/integration/test_reversal_vault_openbao.py``).
"""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any, Final, Protocol

import httpx

__all__ = [
    "KEY_NAME",
    "OpenBaoTransitVault",
    "ReversalVault",
    "VaultError",
    "VaultKeyUnknown",
    "VaultRefused",
    "VaultSealed",
    "VaultUnavailable",
    "check_key_name",
]

KEY_NAME: Final = re.compile(r"reversion-[0-9]{4}-(0[1-9]|1[0-2])")
"""Nombre de la llave del mes en Transit (``vigia_contracts.reversal.key_id_for``)."""
MAX_KEY_VERSION: Final = 65_535
"""``ReversalKey.key_version`` del contrato."""
WRAPPED_KEY_BYTES: Final = 512
"""Clave AES cerrada con RSA-OAEP y una llave RSA-4096."""
UNWRAPPED_KEY_BYTES: Final = 32
"""La clave AES-256 de un trozo."""
DEFAULT_TIMEOUT_S: Final = 5.0


class VaultError(Exception):
    """La bóveda no abrió la clave. ``code`` es una lista cerrada; nunca lleva el token."""

    code: str = "vault_error"


class VaultSealed(VaultError):
    """La bóveda está sellada: el administrador tiene que abrirla con la llave maestra."""

    code = "vault_sealed"


class VaultUnavailable(VaultError):
    """No responde, o responde algo que no es su API."""

    code = "vault_unavailable"


class VaultKeyUnknown(VaultError):
    """No hay llave con ese nombre o esa versión (por ejemplo, la de un mes ya destruido)."""

    code = "vault_key_unknown"


class VaultRefused(VaultError):
    """La bóveda se niega: token sin permiso o un cifrado que no abre con esa llave."""

    code = "vault_refused"


def check_key_name(key_id: object, key_version: object) -> tuple[str, int]:
    """``(key_id, key_version)`` si son una llave del mes válida; ``ValueError`` si no. Así nunca
    se pide a la bóveda otra ruta que ``reversion-AAAA-MM``."""
    if not isinstance(key_id, str) or KEY_NAME.fullmatch(key_id) is None:
        raise ValueError("llave fuera de reversion-AAAA-MM")
    if type(key_version) is not int or not 1 <= key_version <= MAX_KEY_VERSION:
        raise ValueError("versión de llave fuera de 1 a 65 535")
    return key_id, key_version


class ReversalVault(Protocol):
    """La bóveda de llaves de la reversión."""

    async def unwrap_key(self, key_id: str, key_version: int, wrapped_key: bytes) -> bytes:
        """La clave AES-256 de un trozo (``wrapped_key``, 512 bytes de RSA-OAEP SHA-256)."""
        ...

    async def public_key_pem(self, key_id: str, key_version: int) -> bytes:
        """La pública de la llave del mes, en PEM (el candado que recibe el nodo)."""
        ...


class OpenBaoTransitVault:
    """``ReversalVault`` sobre la API HTTP de OpenBao (motor Transit montado en ``transit/``)."""

    def __init__(
        self,
        *,
        base_url: str,
        token_file: Path,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("la dirección de la bóveda es http(s)://")
        if timeout_seconds <= 0:
            raise ValueError("el tiempo de espera debe ser positivo")
        self._base_url = base_url.rstrip("/")
        self._token_file = token_file
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds), follow_redirects=False)
        )

    def __repr__(self) -> str:
        # Nunca el token ni su archivo.
        return "OpenBaoTransitVault()"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        try:
            token = self._token_file.read_text(encoding="utf-8").strip()
        except OSError:
            raise VaultUnavailable("sin el token de la plataforma") from None
        if not token:
            raise VaultUnavailable("token vacío")
        return {"X-Vault-Token": token}

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            response = await self._client.request(
                method, f"{self._base_url}/v1/{path}", headers=self._headers(), json=body
            )
        except httpx.HTTPError:
            raise VaultUnavailable("la bóveda no responde") from None
        if response.status_code == 503:
            raise VaultSealed("la bóveda está sellada")
        if response.status_code in (401, 403):
            raise VaultRefused("token sin permiso para esta llave")
        if response.status_code == 404:
            raise VaultKeyUnknown("no existe esa llave")
        if response.status_code == 400 or (
            response.status_code == 500 and "decrypt" in response.text
        ):
            # Transit responde 400 a una versión que ya no existe y, con RSA, 500 («failed to RSA
            # decrypt») a un cifrado que no abre con esa llave (probado con OpenBao 2.7.4).
            raise VaultRefused("la bóveda no abre ese cifrado")
        if response.status_code != 200:
            raise VaultUnavailable(f"respuesta {response.status_code}")
        try:
            return response.json()["data"]
        except (ValueError, KeyError, TypeError):
            raise VaultUnavailable("respuesta sin datos") from None

    async def unwrap_key(self, key_id: str, key_version: int, wrapped_key: bytes) -> bytes:
        name, version = check_key_name(key_id, key_version)
        if len(wrapped_key) != WRAPPED_KEY_BYTES:
            raise ValueError("la clave cerrada mide 512 bytes")
        # Transit acepta lo cerrado fuera con su prefijo de versión (prueba del 20-12: 50 de 50).
        ciphertext = f"vault:v{version}:{base64.b64encode(wrapped_key).decode('ascii')}"
        data = await self._call("POST", f"transit/decrypt/{name}", {"ciphertext": ciphertext})
        try:
            key = base64.b64decode(str(data["plaintext"]), validate=True)
        except (KeyError, TypeError, ValueError):
            raise VaultUnavailable("respuesta sin la clave") from None
        if len(key) != UNWRAPPED_KEY_BYTES:
            raise VaultRefused("lo abierto no es una clave AES-256")
        return key

    async def public_key_pem(self, key_id: str, key_version: int) -> bytes:
        name, version = check_key_name(key_id, key_version)
        data = await self._call("GET", f"transit/keys/{name}")
        try:
            pem = str(data["keys"][str(version)]["public_key"])
        except (KeyError, TypeError):
            raise VaultKeyUnknown("no existe esa versión de la llave") from None
        if not pem.startswith("-----BEGIN PUBLIC KEY-----"):
            raise VaultUnavailable("la pública no es PEM")
        return pem.encode("ascii")
