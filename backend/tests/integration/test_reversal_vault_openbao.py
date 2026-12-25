"""La bóveda OpenBao de verdad con la política de verdad (difuminado reversible; contrato v1.8.0).

Un contenedor de la **misma imagen por digest** que ``compose.integration.yml`` (servicio
``boveda``), con la **misma configuración** (``local/integration/boveda/bao.hcl``, montada de solo
lectura) y la **misma política** (``plataforma-reversion.hcl``) que deja ``inicializar.sh``:

- arranca sellada y sin inicializar; se inicializa con una llave maestra y se abre;
- la auditoría declarada en la configuración está activa (``sys/audit``);
- con el token del rol ``plataforma`` (huérfano, sin la política por omisión, periódico), el
  adaptador real ``OpenBaoTransitVault`` lee la pública del mes y abre la clave de un trozo cerrado
  fuera con ella; ``open_reversal_patch`` devuelve el JPEG original de la caja;
- **todo lo demás da 403**: cifrar, recifrar, rotar, respaldar, exportar, configurar o borrar la
  llave, crear otra, abrir con una llave que no es del mes, crear tokens, leer ``sys/``, sellar.

Sin Docker en la máquina la prueba se salta con su motivo (como ``test_compose_integration``); con
Docker y un fallo al arrancar, falla. Todo sintético: las llaves nacen y mueren con el contenedor.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import shutil
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from vigia_contracts.reversal import key_id_for

from tests.episode_photo_support import jpeg, submission
from tests.reversal_support import OAEP, reversal_patch, with_patches
from vigia_platform.fleet.application.reversal_opening import open_reversal_patch
from vigia_platform.shared.reversal_vault import OpenBaoTransitVault
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

REPOSITORY: Final = Path(__file__).resolve().parents[3]
BOVEDA: Final = REPOSITORY / "local" / "integration" / "boveda"
IMAGE: Final = yaml.safe_load((REPOSITORY / "compose.integration.yml").read_text("utf-8"))[
    "services"
]["boveda"]["image"]
PORT: Final = 8200
STARTUP_ATTEMPTS: Final = 120
"""Intentos de 0,5 s (un minuto) hasta que la bóveda responde."""
STARTED: Final = dt.datetime(2026, 12, 21, 14, 3, 9, 458000, tzinfo=dt.UTC)
"""El tramo de la foto de prueba (fijo: la bóveda no mira la fecha); su llave, la de su mes."""
TIMEOUT: Final = httpx.Timeout(10.0)


@dataclass(frozen=True)
class Vault:
    url: str
    root: str
    token: str
    key_id: str


def _wait(url: str) -> None:
    for _ in range(STARTUP_ATTEMPTS):
        try:
            response = httpx.get(f"{url}/v1/sys/health", timeout=TIMEOUT)
        except httpx.HTTPError:
            time.sleep(0.5)
            continue
        if response.status_code in (200, 501, 503):
            return
        time.sleep(0.5)
    pytest.fail("la bóveda no respondió a tiempo", pytrace=False)


def _wait_active(url: str) -> None:
    """Abierta no es lista: el almacén integrado elige a su líder unos segundos después (hasta
    entonces responde 500). ``sys/health`` da 200 cuando ya es el nodo activo."""
    for _ in range(STARTUP_ATTEMPTS):
        try:
            if httpx.get(f"{url}/v1/sys/health", timeout=TIMEOUT).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    pytest.fail("la bóveda abierta no llegó a ser el nodo activo", pytrace=False)


def _mapped_port(container: Any) -> int:
    """El puerto publicado de la bóveda. Docker puede tardar en publicarlo con la máquina cargada
    (``Port mapping … is not available``): se reintenta medio minuto antes de fallar."""
    for _ in range(STARTUP_ATTEMPTS // 2):
        try:
            return int(container.get_exposed_port(PORT))
        except ConnectionError:
            time.sleep(0.5)
    pytest.fail("Docker no publicó el puerto de la bóveda", pytrace=False)


def _call(url: str, token: str | None, method: str, path: str, body: Any = None) -> httpx.Response:
    headers = {} if token is None else {"X-Vault-Token": token}
    return httpx.request(method, f"{url}/v1/{path}", headers=headers, json=body, timeout=TIMEOUT)


def _ok(response: httpx.Response) -> Any:
    assert response.status_code in (200, 204), (response.status_code, response.text)
    return response.json() if response.status_code == 200 else None


@pytest.fixture(scope="module")
def vault() -> Iterator[Vault]:
    if shutil.which("docker") is None and not os.environ.get("DOCKER_HOST"):
        pytest.skip("sin Docker: la prueba de la bóveda OpenBao de verdad no se puede correr")
    from testcontainers.core.container import DockerContainer

    container = (
        DockerContainer(IMAGE)
        .with_exposed_ports(PORT)
        .with_volume_mapping(str(BOVEDA), "/openbao/config", "ro")
        .with_kwargs(entrypoint=["bao"], hostname="boveda")
        .with_command(["server", "-config=/openbao/config/bao.hcl"])
    )
    try:
        container.start()
    except Exception as error:  # docker.errors.DockerException y fallos de arranque
        pytest.fail(f"no arrancó la bóveda: {type(error).__name__}: {error}", pytrace=False)
    try:
        url = f"http://{container.get_container_host_ip()}:{_mapped_port(container)}"
        _wait(url)
        health = _call(url, None, "GET", "sys/seal-status").json()
        assert (health["initialized"], health["sealed"]) == (False, True)
        started = _ok(
            _call(url, None, "PUT", "sys/init", {"secret_shares": 1, "secret_threshold": 1})
        )
        root = started["root_token"]
        unsealed = _ok(_call(url, None, "PUT", "sys/unseal", {"key": started["keys_base64"][0]}))
        assert unsealed["sealed"] is False
        _wait_active(url)
        key_id = key_id_for(format_timestamp(STARTED + dt.timedelta(seconds=1)))
        _ok(_call(url, root, "POST", "sys/mounts/transit", {"type": "transit"}))
        _ok(_call(url, root, "POST", f"transit/keys/{key_id}", {"type": "rsa-4096"}))
        _ok(_call(url, root, "POST", "transit/keys/otra-llave", {"type": "rsa-4096"}))
        policy = (BOVEDA / "plataforma-reversion.hcl").read_text("utf-8")
        _ok(_call(url, root, "PUT", "sys/policies/acl/plataforma-reversion", {"policy": policy}))
        _ok(
            _call(
                url,
                root,
                "POST",
                "auth/token/roles/plataforma",
                {
                    "allowed_policies": "plataforma-reversion",
                    "orphan": True,
                    "token_no_default_policy": True,
                    "token_period": "720h",
                    "renewable": True,
                },
            )
        )
        created = _ok(_call(url, root, "POST", "auth/token/create/plataforma", {}))
        yield Vault(url, root, created["auth"]["client_token"], key_id)
    finally:
        container.stop()


def test_the_declared_audit_is_active(vault: Vault) -> None:
    devices = _ok(_call(vault.url, vault.root, "GET", "sys/audit"))["data"]
    assert any(device["type"] == "file" for device in devices.values()), devices


def test_the_platform_token_has_only_the_platform_policy(vault: Vault) -> None:
    looked = _ok(_call(vault.url, vault.token, "POST", "auth/token/renew-self", {}))
    assert looked["auth"]["policies"] == ["plataforma-reversion"]
    assert looked["auth"]["orphan"] is True


def test_the_adapter_opens_a_patch_closed_outside_with_the_public_key(
    vault: Vault, tmp_path: Path
) -> None:
    token_file = tmp_path / "plataforma.token"
    token_file.write_text(vault.token, encoding="utf-8")
    adapter = OpenBaoTransitVault(base_url=vault.url, token_file=token_file)

    async def run() -> tuple[bytes, bytes, dict[str, Any]]:
        try:
            pem = await adapter.public_key_pem(vault.key_id, 1)
            public = serialization.load_pem_public_key(pem)
            assert isinstance(public, rsa.RSAPublicKey)
            aes_key = os.urandom(32)
            unwrapped = await adapter.unwrap_key(vault.key_id, 1, public.encrypt(aes_key, OAEP))
            assert unwrapped == aes_key
            started = STARTED
            photo = submission(
                organization_id=uuid.uuid4(),
                plant_id=uuid.uuid4(),
                zone_id=uuid.uuid4(),
                node_id=uuid.uuid4(),
                standard_id=uuid.uuid4(),
                camera_id=uuid.uuid4(),
                started=started,
            )
            region = {"x": 10, "y": 20, "width": 48, "height": 64}
            original = jpeg(48, 64, marked=False, scan=b"original-de-la-caja")
            document = with_patches(
                photo,
                [
                    reversal_patch(
                        photo, region, key_id=vault.key_id, original=original, public_key=public
                    )
                ],
            )
            opened = await open_reversal_patch(adapter, document, document["reversal_patches"][0])
            return opened, original, document
        finally:
            await adapter.aclose()

    opened, original, _ = asyncio.run(run())
    assert opened == original


FORBIDDEN: Final = (
    ("POST", "transit/encrypt/{key}", {"plaintext": "AAAA"}),
    ("POST", "transit/rewrap/{key}", {"ciphertext": "vault:v1:AAAA"}),
    ("POST", "transit/keys/{key}/rotate", {}),
    ("GET", "transit/backup/{key}", None),
    ("GET", "transit/export/encryption-key/{key}", None),
    ("POST", "transit/keys/{key}/config", {"deletion_allowed": True}),
    ("DELETE", "transit/keys/{key}", None),
    ("POST", "transit/keys/reversion-2099-01", {"type": "rsa-4096"}),
    ("POST", "transit/decrypt/otra-llave", {"ciphertext": "vault:v1:AAAA"}),
    ("GET", "transit/keys/otra-llave", None),
    ("POST", "auth/token/create", {}),
    ("POST", "auth/token/create/plataforma", {}),
    ("GET", "sys/audit", None),
    ("GET", "sys/policies/acl/plataforma-reversion", None),
    ("PUT", "sys/policies/acl/plataforma-reversion", {"policy": 'path "*" {}'}),
    ("GET", "sys/mounts", None),
    ("PUT", "sys/seal", None),
)


@pytest.mark.parametrize(("method", "path", "body"), FORBIDDEN, ids=[f[1] for f in FORBIDDEN])
def test_everything_else_is_permission_denied(
    vault: Vault, method: str, path: str, body: Any
) -> None:
    response = _call(vault.url, vault.token, method, path.format(key=vault.key_id), body)
    assert response.status_code == 403, (response.status_code, response.text)
    assert "permission denied" in response.text


def test_the_network_listener_refuses_unauthenticated_root_generation(vault: Vault) -> None:
    """Solo el socket de administración (dentro del contenedor) admite generar un token raíz con
    la llave maestra; por la red, no (CVE-2026-5807)."""
    response = _call(vault.url, None, "PUT", "sys/generate-root/attempt", {})
    assert response.status_code in (403, 405), (response.status_code, response.text)
    assert "nonce" not in response.text


def test_asking_to_open_garbage_is_refused_by_content_not_by_permission(vault: Vault) -> None:
    response = _call(
        vault.url,
        vault.token,
        "POST",
        f"transit/decrypt/{vault.key_id}",
        {"ciphertext": "vault:v1:AAAA"},
    )
    # OpenBao 2.7.4 responde 500 «failed to RSA decrypt»: lo rechaza el contenido, no el permiso.
    assert response.status_code in (400, 500), (response.status_code, response.text)
    assert "permission denied" not in response.text and "decrypt" in response.text
    # Y la bóveda sigue abierta: el token no pudo sellarla.
    assert _call(vault.url, None, "GET", "sys/seal-status").json()["sealed"] is False
