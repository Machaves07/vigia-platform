"""Metapropiedades de ``compose.integration.yml`` y de los guiones de ``local/integration/``
(TASK-545, VIG-393; A-76 D3; A-89). Sin Docker: leen el archivo de composición como YAML.

La que importa es la superficie expuesta. ``AlbCertificateHeaders`` confía en las cabeceras
``X-Amzn-Mtls-*`` sin verificar la cadena: una petición directa a ``vigia-api`` con las cabeceras
públicas de un nodo devolvió 200 en la revisión de VIG-381. Por eso la composición debe cumplir,
siempre, que:

- solo ``vigia-mtls-edge`` publica puertos, y siempre en la IP de ``VIGIA_EDGE_BIND`` (obligatoria:
  sin ella el archivo no se interpreta), nunca en ``0.0.0.0``;
- ``vigia-api``, PostgreSQL y LocalStack viven solo en la red ``interna`` (``internal: true``);
- ningún servicio usa ``network_mode``, que se saltaría las dos reglas anteriores.

Además: las imágenes de PostgreSQL y LocalStack son las de ``docker-compose.yml`` (mismos digests),
ningún secreto va en el archivo, y el entorno de ``vigia-api`` lo acepta ``RuntimeConfig``.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import types
import uuid
from pathlib import Path
from typing import Any, Final

import pytest
import yaml  # type: ignore[import-untyped]

from tests.integration.conftest import LOCALSTACK_IMAGE, POSTGRES_IMAGE
from vigia_platform.shared.runtime.config import (
    NODE_CA_FILE_ENVIRONMENTS,
    STORE_RELAY_ENVIRONMENTS,
    RuntimeConfig,
)

REPOSITORY: Final = Path(__file__).resolve().parents[3]
INTEGRATION: Final = REPOSITORY / "local" / "integration"
COMPOSE: Final = yaml.safe_load((REPOSITORY / "compose.integration.yml").read_text("utf-8"))
SERVICES: Final[dict[str, dict[str, Any]]] = COMPOSE["services"]
EDGE: Final = "vigia-mtls-edge"
INTERNAL_ONLY: Final = (
    "postgres",
    "localstack",
    "vigia-api-1",
    "vigia-api-2",
    "vigia-worker",
    "init",
    "vigia-migrate",
    "vigia-admin",
    "boveda",
)
BIND_REFERENCE: Final = "${VIGIA_EDGE_BIND:?"


def load_module(name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    # Sin bytecode: un `__pycache__` en `local/integration/` rompería `test_no_minio_anywhere`, que
    # lee como texto todo lo que hay bajo `local/`.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


# --- Superficie expuesta ------------------------------------------------------------------------


def test_only_the_edge_publishes_ports() -> None:
    publishing = {name for name, service in SERVICES.items() if service.get("ports")}
    assert publishing == {EDGE}


def test_edge_ports_are_bound_to_the_required_tailnet_address() -> None:
    ports = SERVICES[EDGE]["ports"]
    assert len(ports) == 2
    for port in ports:
        # `${VIGIA_EDGE_BIND:?mensaje}`: sin la variable, `docker compose` no interpreta el archivo.
        assert port.startswith(BIND_REFERENCE), port
        wide = "0." + "0.0.0"  # el comodín, sin escribirlo literal
        assert wide not in port and not port.startswith(("8443", "8444", ":")), port
    environment = SERVICES[EDGE]["environment"]
    assert environment["VIGIA_EDGE_PUBLISH_IP"].startswith(BIND_REFERENCE)


def test_no_service_escapes_the_network_rules() -> None:
    for name, service in SERVICES.items():
        assert "network_mode" not in service, name
        assert "expose" not in service, name
        assert "ports" not in service or name == EDGE, name
        assert not service.get("privileged"), name
    wide = "0." + "0.0.0"
    assert wide not in json.dumps({k: v.get("ports") for k, v in SERVICES.items()})


def test_internal_services_are_only_on_the_internal_network() -> None:
    networks = COMPOSE["networks"]
    assert networks["interna"]["internal"] is True
    assert not networks["publica"].get("internal", False)
    for name in INTERNAL_ONLY:
        assert list(SERVICES[name]["networks"]) == ["interna"], name
    assert set(SERVICES[EDGE]["networks"]) == {"interna", "publica"}


def test_the_public_network_has_no_other_member() -> None:
    members = {name for name, s in SERVICES.items() if "publica" in s.get("networks", [])}
    assert members == {EDGE}


def test_the_edge_reads_the_root_only_from_the_internal_localstack() -> None:
    environment = SERVICES[EDGE]["environment"]
    assert environment["VIGIA_EDGE_CLIENT_CA"] == "http://localstack:4566/vigia-edge/ca/root.pem"
    assert environment["VIGIA_EDGE_BACKENDS"] == "http://vigia-api-1:8000,http://vigia-api-2:8000"


def test_every_application_service_waits_for_the_provider_in_the_app_profile() -> None:
    # La API necesita el identificador de la proveedora, que existe tras el primer bootstrap.
    for name in ("vigia-api-1", "vigia-api-2", "vigia-worker", EDGE):
        assert SERVICES[name]["profiles"] == ["app"], name
    for name in ("vigia-migrate", "vigia-admin"):
        assert SERVICES[name]["profiles"] == ["tools"], name
    for name in ("init", "postgres", "localstack", "boveda"):
        assert "profiles" not in SERVICES[name], name


# --- Imágenes y secretos ------------------------------------------------------------------------


def test_postgres_and_localstack_are_the_pinned_images_of_the_test_environment() -> None:
    reference = yaml.safe_load((REPOSITORY / "docker-compose.yml").read_text("utf-8"))["services"]
    assert SERVICES["postgres"]["image"] == reference["postgres"]["image"] == POSTGRES_IMAGE
    assert SERVICES["localstack"]["image"] == reference["localstack"]["image"] == LOCALSTACK_IMAGE
    for name in ("postgres", "localstack"):
        assert re.fullmatch(r".+@sha256:[0-9a-f]{64}", SERVICES[name]["image"]), name


def test_the_localstack_services_match_the_test_environment() -> None:
    reference = yaml.safe_load((REPOSITORY / "docker-compose.yml").read_text("utf-8"))["services"]
    wanted = reference["localstack"]["environment"]
    mine = SERVICES["localstack"]["environment"]
    for key in ("SERVICES", "S3_SKIP_SIGNATURE_VALIDATION", "SKIP_SSL_CERT_DOWNLOAD"):
        assert mine[key] == wanted[key], key


# --- Bóveda de llaves de la reversión (difuminado reversible; contrato v1.8.0) -----------------

BOVEDA: Final = INTEGRATION / "boveda"


def _hcl_blocks(text: str) -> list[str]:
    """Las líneas de un HCL sin comentarios ni vacías."""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_the_vault_is_openbao_pinned_internal_and_starts_sealed() -> None:
    service = SERVICES["boveda"]
    assert re.fullmatch(r"openbao/openbao@sha256:[0-9a-f]{64}", service["image"])
    assert service["networks"] == ["interna"]
    assert "ports" not in service and "cap_add" not in service
    assert service["volumes"] == [
        "./local/integration/boveda:/openbao/config:ro",
        "boveda:/openbao/file",
        "boveda-auditoria:/openbao/logs",
    ]
    assert service["command"] == ["server", "-config=/openbao/config/bao.hcl"]
    assert {"boveda", "boveda-auditoria"} <= set(COMPOSE["volumes"])
    config = _hcl_blocks((BOVEDA / "bao.hcl").read_text("utf-8"))
    assert 'storage "raft" {' in config
    assert 'audit "file" "auditoria" {' in config  # auditoría declarada en la configuración
    # ... y fuera del almacén raft, en su propio volumen.
    assert 'file_path = "/openbao/logs/auditoria.log"' in config
    assert 'path    = "/openbao/file"' in config
    # Arranca sellada: ningún bloque de apertura automática (`seal "…"`) ni modo de desarrollo.
    assert not any(line.startswith("seal ") for line in config)
    assert "-dev" not in json.dumps(service)
    # Nadie más monta su almacén.
    for name, other in SERVICES.items():
        if name != "boveda":
            assert not any(str(v).startswith("boveda:") for v in other.get("volumes", [])), name


def test_the_platform_token_can_only_open_and_read_monthly_keys() -> None:
    policy = _hcl_blocks((BOVEDA / "plataforma-reversion.hcl").read_text("utf-8"))
    assert policy == [
        'path "transit/decrypt/reversion-*" {',
        'capabilities = ["update"]',
        "}",
        'path "transit/keys/reversion-*" {',
        'capabilities = ["read"]',
        "}",
        'path "auth/token/renew-self" {',
        'capabilities = ["update"]',
        "}",
    ]


def test_no_root_token_is_kept_and_the_master_key_is_asked_for() -> None:
    init = (BOVEDA / "inicializar.sh").read_text("utf-8")
    common = (BOVEDA / "comun.sh").read_text("utf-8")
    opener = (BOVEDA / "abrir.sh").read_text("utf-8")
    # inicio.json solo con la llave maestra; el token raíz se revoca al terminar.
    assert '{"unseal_keys_b64": json.load(sys.stdin)["unseal_keys_b64"]}' in init
    # La respuesta de `operator init` (token raíz y llave maestra) nunca va como argumento: se
    # vería en `ps`. Solo por la entrada estándar.
    assert '"$respuesta" "$INICIO"' not in init and "sys.argv[1])[" not in init
    assert init.count('<<<"$respuesta"') == 2
    assert 'revocar_raiz "$RAIZ"' in init and "token revoke -self" in common
    assert "generate-root" in common
    # Por omisión se pide la llave; el archivo, solo con la opción explícita.
    assert 'DESDE_ARCHIVO="${DESDE_ARCHIVO:-0}"' in common
    assert "--desde-archivo) DESDE_ARCHIVO=1" in opener
    # Sin ampliar el tope global de los tokens: rol propio, periódico, con tope.
    assert "auth tune" not in init
    assert "token_period=720h" in init and "explicit_max_ttl" not in init
    # El token raíz de un solo uso solo por el socket de administración, nunca por la red.
    config = (BOVEDA / "bao.hcl").read_text("utf-8")
    assert 'address                                  = "/tmp/bao-admin.sock"' in config
    assert config.count("disable_unauthed_generate_root_endpoints = false") == 1
    assert 'ADMIN_ADDR="unix:///tmp/bao-admin.sock"' in common
    # La prueba negativa exige 403 «permission denied», no cualquier error.
    assert 'grep -q "Code: 403"' in init and "permission denied" in init
    for attempt in ("transit/rewrap/", "/rotate", "transit/backup/", "auth/token/create"):
        assert attempt in init, attempt


def test_destroying_a_month_needs_its_name_written_and_proves_it_no_longer_opens() -> None:
    script = (BOVEDA / "destruir_mes.sh").read_text("utf-8")
    assert '[ "$CONFIRMACION" = "$LLAVE" ]' in script
    assert "deletion_allowed=true" in script and 'delete "transit/keys/$LLAVE"' in script
    assert "todavía abre" in script and ">= 12" in script
    # Saltar el plazo exige declarar el ensayo.
    assert '[ "${VIGIA_BOVEDA_ENSAYO:-0}" = "1" ] ||' in script


def test_no_vault_secret_is_in_the_repository() -> None:
    script = (BOVEDA / "inicializar.sh").read_text("utf-8")
    common = (BOVEDA / "comun.sh").read_text("utf-8")
    assert 'CLAVES="${VIGIA_BOVEDA_CLAVES:-$HOME/.local/state/vigia-integration/boveda}"' in common
    assert "umask 077" in script
    for path in BOVEDA.iterdir():
        text = path.read_text("utf-8")
        # Ni tokens de OpenBao (`s.`/`hvs.` + 24 o más) ni llaves maestras en base64.
        assert not re.search(r"\b(hvs|s)\.[A-Za-z0-9]{24,}", text), path.name
        assert not re.search(r"[A-Za-z0-9+/]{43}=", text), path.name


def test_no_secret_value_in_the_compose_file() -> None:
    text = (REPOSITORY / "compose.integration.yml").read_text("utf-8")
    assert not re.search(r"(?i)^\s*[A-Z_]*(PASSWORD|SECRET_KEY|TOKEN)\s*:\s*\S", text, re.M), (
        "una contraseña o un token van en el volumen `estado`, nunca en el archivo"
    )
    assert SERVICES["postgres"]["environment"]["POSTGRES_PASSWORD_FILE"] == "/state/postgres.pw"  # noqa: S105
    for name in ("vigia-api-1", "vigia-api-2", "vigia-worker", EDGE):
        mounts = " ".join(SERVICES[name]["volumes"])
        assert "estado:" not in mounts, f"{name} no debe montar los secretos"


def test_only_the_tools_can_write_the_node_authority_key() -> None:
    for name in ("vigia-api-1", "vigia-api-2", "vigia-worker"):
        assert "autoridad:/ca:ro" in SERVICES[name]["volumes"], name
    assert "autoridad:/ca" in SERVICES["vigia-admin"]["volumes"]


# --- Entorno de vigia-api -----------------------------------------------------------------------


def resolve(value: str) -> str:
    return re.sub(r"\$\{[A-Z_]+:-([^}]*)\}", r"\1", value)


def runtime_environment() -> dict[str, str]:
    raw = SERVICES["vigia-api-1"]["environment"]
    environ = {key: resolve(str(value)) for key, value in raw.items()}
    environ["VIGIA_PROVIDER_ORGANIZATION_ID"] = str(uuid.UUID(int=7))
    return environ


def test_the_api_environment_is_accepted_by_runtime_config() -> None:
    config = RuntimeConfig.from_environ(runtime_environment())
    assert config.node_ca_backend == "file"
    assert config.node_ca_key_file == "/ca/node-ca.pem"
    assert config.aws_endpoint_url == "http://localstack:4566"


def test_the_file_authority_is_only_used_where_runtime_config_allows_it() -> None:
    environ = runtime_environment()
    assert environ["VIGIA_ENVIRONMENT"] in NODE_CA_FILE_ENVIRONMENTS
    assert environ["VIGIA_NODE_CA_BACKEND"] == "file"
    assert environ["VIGIA_NODE_CA_KEY_ARN"] == "file:node-ca"


def test_api_and_worker_share_one_environment() -> None:
    api = {
        k: v for k, v in SERVICES["vigia-api-1"]["environment"].items() if k != "OTEL_SERVICE_NAME"
    }
    worker = {
        k: v for k, v in SERVICES["vigia-worker"]["environment"].items() if k != "OTEL_SERVICE_NAME"
    }
    assert api == worker
    assert SERVICES["vigia-api-2"]["environment"] == SERVICES["vigia-api-1"]["environment"]


def test_the_forwarded_addresses_are_the_internal_subnet() -> None:
    subnet = COMPOSE["networks"]["interna"]["ipam"]["config"][0]["subnet"]
    environment = SERVICES["vigia-api-1"]["environment"]
    assert environment["VIGIA_FORWARDED_ALLOW_IPS"] == subnet


def test_the_store_relay_is_on_with_its_secret_and_no_store_origin_in_the_policy() -> None:
    """TASK-607 (A-130): el relevo firmado sirve vigia-evidence por el mismo origen."""
    config = RuntimeConfig.from_environ(runtime_environment())
    assert config.store_relay is True
    assert environment_of("vigia-api-1")["VIGIA_STORE_RELAY"] == "1"
    assert (
        config.store_relay_secret
        == SERVICES["localstack"]["environment"]["VIGIA_STORE_RELAY_SECRET_NAME"]
        == "vigia/integration/store-relay/key"  # noqa: S105 - nombre del secreto
    )
    assert config.environment in STORE_RELAY_ENVIRONMENTS
    # A-108: con el relevo no hay almacén de clips del nodo; la concesión se rechaza para siempre.
    assert config.stores_node_clips is False
    for name in ("vigia-api-1", "vigia-api-2", EDGE, "localstack"):
        assert "VIGIA_CSP_STORE_ORIGINS" not in SERVICES[name].get("environment", {}), name
    assert not any("4566" in str(port) for port in SERVICES["localstack"].get("ports", []))


def environment_of(service: str) -> dict[str, str]:
    return {key: str(value) for key, value in SERVICES[service]["environment"].items()}


def named_mounts(service: str) -> dict[str, list[str]]:
    """Volumen con nombre → ``[destino, *opciones]`` de un servicio."""
    found: dict[str, list[str]] = {}
    for volume in SERVICES[service].get("volumes", []):
        source, *rest = str(volume).split(":")
        if not source.startswith((".", "/")):
            found[source] = rest
    return found


def test_only_localstack_mounts_the_evidence_store_and_it_has_its_limit() -> None:
    """TASK-608: el espejo de vigia-evidence vive en `almacen`, montado solo en LocalStack."""
    assert "almacen" in COMPOSE["volumes"]
    assert [name for name in SERVICES if "almacen" in named_mounts(name)] == ["localstack"]
    assert named_mounts("localstack")["almacen"] == ["/almacen"], "lectura y escritura"
    assert named_mounts("localstack")["estado"] == ["/state"], "un volumen aparte de los secretos"
    environment = environment_of("localstack")
    assert int(environment["VIGIA_ALMACEN_MAX_BYTES"]) == 2 * 1024**3
    assert "VIGIA_ALMACEN_DIR" not in environment, "state.py usa /almacen, el punto de montaje"


def test_the_boot_hook_clears_both_restore_marks(tmp_path: Path) -> None:
    """TASK-608: sin la marca de las evidencias, el espejo no da de baja nada hasta restaurar."""
    marks = {
        "VIGIA_RESTORE_MARKER": tmp_path / "restaurado",
        "VIGIA_EVIDENCE_RESTORE_MARKER": tmp_path / "evidencias-restauradas",
    }
    for path in marks.values():
        path.write_text("restaurado")
    hook = INTEGRATION / "localstack" / "boot.d" / "05-clear-marker.sh"
    environment = {**os.environ, **{name: str(path) for name, path in marks.items()}}
    subprocess.run(["/bin/sh", str(hook)], env=environment, check=True, timeout=30)
    assert [path.exists() for path in marks.values()] == [False, False]


def test_the_boot_hook_and_state_agree_on_the_default_marks(
    state_module: types.ModuleType,
) -> None:
    hook = (INTEGRATION / "localstack" / "boot.d" / "05-clear-marker.sh").read_text("utf-8")
    (command,) = [line for line in hook.splitlines() if line and not line.startswith("#")]
    assert shlex.split(command) == [
        "rm",
        "-f",
        "${VIGIA_RESTORE_MARKER:-" + str(state_module.MARKER) + "}",
        "${VIGIA_EVIDENCE_RESTORE_MARKER:-" + str(state_module.EVIDENCE_MARKER) + "}",
    ]


def test_the_save_loop_sends_its_warnings_to_the_container_log() -> None:
    """TASK-608: la salida de ``save`` se tira; ``almacen_lleno`` llega al registro."""
    hook = (INTEGRATION / "localstack" / "ready.d" / "10-restore.sh").read_text("utf-8")
    commands = [shlex.split(line) for line in hook.splitlines() if line.startswith("nohup")]
    (loop,) = commands
    inner = shlex.split(loop[loop.index("-c") + 1].replace(";", " ; "))
    assert inner[inner.index("python3") - 1] == "VIGIA_EVENT_LOG=/proc/1/fd/2"
    assert inner[inner.index("python3") :][:3] == ["python3", "/opt/vigia/state.py", "save"]


def test_the_secrets_key_is_the_same_in_localstack_and_the_runtime() -> None:
    assert (
        SERVICES["localstack"]["environment"]["VIGIA_KMS_KEY_ALIAS"]
        == SERVICES["vigia-api-1"]["environment"]["VIGIA_SECRETS_KEY_ARN"]
        == "alias/vigia-secrets"
    )


# --- edge_guard ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def guard() -> types.ModuleType:
    return load_module("vigia_edge_guard", INTEGRATION / "edge_guard.py")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.0.0.2",
        "::1",
        "100.64.0.1",
        "100.127.255.254",
        "fd7a:115c:a1e0::1",
        "::ffff:100.64.0.1",
        "::ffff:127.0.0.1",
    ],
)
def test_the_edge_guard_accepts_loopback_and_the_tailnet(
    guard: types.ModuleType, address: str
) -> None:
    assert guard.check_publish_ip({"VIGIA_EDGE_PUBLISH_IP": address}) is None


@pytest.mark.parametrize(
    "address",
    [
        "",
        "   ",
        "0.0.0.0",  # noqa: S104
        "::",
        "0:0:0:0:0:0:0:0",
        "tailscale0",
        "999.1.1.1",
        "224.0.0.1",
        "::ffff:0.0.0.0",
        "::ffff:192.168.20.69",
        "192.168.20.69",  # la LAN de server-casa
        "10.0.0.5",
        "8.8.8.8",
        "100.63.255.255",
        "100.128.0.1",
        "fd7a:115c::1",
        "2001:db8::1",
        "fe80::1%eth0",
    ],
)
def test_the_edge_guard_refuses_anything_but_loopback_and_the_tailnet(
    guard: types.ModuleType, address: str
) -> None:
    assert guard.check_publish_ip({"VIGIA_EDGE_PUBLISH_IP": address}) is not None


def test_the_edge_guard_refuses_a_missing_variable(guard: types.ModuleType) -> None:
    assert guard.check_publish_ip({}) is not None


# --- init_state ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def init_state() -> types.ModuleType:
    return load_module("vigia_init_state", INTEGRATION / "init_state.py")


def test_init_creates_private_secrets_once_and_never_replaces_them(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    state = tmp_path / "state"
    first = init_state.ensure_state(state, owner=None)
    assert set(first) == {
        "postgres.pw",
        "app.pw",
        "migrate.pw",
        "kms-secrets.material",
        "kms-secrets.id",
        "enrollment-source.key",
        "store-relay.key",
    }
    before = {path.name: path.read_bytes() for path in state.iterdir()}
    second = init_state.ensure_state(state, owner=None)
    assert second == []
    assert {path.name: path.read_bytes() for path in state.iterdir()} == before
    for path in state.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600 if path.is_file() else True, path.name
    assert state.stat().st_mode & 0o777 == 0o700


def test_init_gives_the_kms_key_a_random_uuid_that_is_not_in_the_repository(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    init_state.ensure_state(tmp_path / "uno", owner=None)
    init_state.ensure_state(tmp_path / "dos", owner=None)
    ids = [(tmp_path / name / "kms-secrets.id").read_text().strip() for name in ("uno", "dos")]
    assert [str(uuid.UUID(value)) for value in ids] == ids
    assert ids[0] != ids[1]
    assert not any(value in (REPOSITORY / "compose.integration.yml").read_text() for value in ids)


def test_init_secrets_are_distinct_and_the_key_material_is_32_bytes(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    state = tmp_path / "state"
    init_state.ensure_state(state, owner=None)
    passwords = {(state / n).read_text() for n in ("postgres.pw", "app.pw", "migrate.pw")}
    assert len(passwords) == 3
    keys = ("kms-secrets.material", "enrollment-source.key", "store-relay.key")
    for name in keys:
        assert len(base64.b64decode((state / name).read_text().strip(), validate=True)) == 32
    assert len({(state / name).read_text() for name in keys}) == 3


def test_init_pgpass_follows_the_postgres_password(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    state = tmp_path / "state"
    init_state.ensure_state(state, owner=None)
    password = (state / "postgres.pw").read_text().strip()
    assert (state / "pgpass").read_text().strip() == f"postgres:5432:vigia:vigia:{password}"
    assert (state / "pgpass").stat().st_mode & 0o777 == 0o600


def test_init_never_replaces_an_existing_password_even_if_it_is_empty_of_neighbours(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "postgres.pw").write_text("la-de-siempre\n")
    (state / "postgres.pw").chmod(0o600)
    (state / "kms-secrets.material").write_text("m" * 44 + "\n")
    init_state.ensure_state(state, owner=None)
    assert (state / "postgres.pw").read_text() == "la-de-siempre\n"


def test_init_breach_list_falls_back_to_the_three_synthetic_entries(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    kind = init_state.ensure_breach_list(tmp_path, tmp_path / "ausente.txt", owner=None)
    lines = (tmp_path / "breach.txt").read_text().splitlines()
    assert kind == "sintetica"
    expected = sorted(
        hashlib.sha1(word.encode(), usedforsecurity=False).hexdigest().upper()
        for word in ("password", "123456", "qwerty")
    )
    assert lines == expected


def test_init_breach_list_takes_a_valid_real_list(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    digests = sorted(
        hashlib.sha1(w.encode(), usedforsecurity=False).hexdigest().upper() for w in "abc"
    )
    source = tmp_path / "real.txt"
    source.write_text("\n".join(digests) + "\n")
    assert init_state.ensure_breach_list(tmp_path, source, owner=None) == "real"
    assert (tmp_path / "breach.txt").read_text().splitlines() == digests


@pytest.mark.parametrize(
    "content", ["", "no-es-un-hash\n", "ab" * 20 + "\n", ("B" * 40 + "\n" + "A" * 40 + "\n")]
)
def test_init_breach_list_refuses_an_invalid_real_list(
    init_state: types.ModuleType, tmp_path: Path, content: str
) -> None:
    source = tmp_path / "mala.txt"
    source.write_text(content)
    with pytest.raises(SystemExit):
        init_state.ensure_breach_list(tmp_path, source, owner=None)
    assert not (tmp_path / "breach.txt").exists()


# --- state.py de LocalStack ---------------------------------------------------------------------


class FakeManager:
    """Secrets Manager mínimo: guarda lo que recibe y lanza ``ResourceExistsException``."""

    def __init__(self, existing: set[str] | None = None) -> None:
        self.created: list[dict[str, Any]] = []
        self.updated: list[dict[str, Any]] = []
        self.existing = existing or set()

    def create_secret(self, **arguments: Any) -> None:
        from botocore.exceptions import ClientError

        if arguments["Name"] in self.existing:
            raise ClientError({"Error": {"Code": "ResourceExistsException"}}, "CreateSecret")
        self.created.append(arguments)

    def put_secret_value(self, **arguments: Any) -> None:
        self.updated.append(arguments)


@pytest.fixture(scope="module")
def state_module() -> types.ModuleType:
    return load_module("vigia_localstack_state", INTEGRATION / "localstack" / "state.py")


ARN: Final = (
    "arn:aws:secretsmanager:us-east-1:000000000000:secret:"
    "vigia/integration/signing/catalog-1-AbCdEf"
)


def test_a_restored_secret_keeps_its_arn_suffix_and_version(state_module: types.ModuleType) -> None:
    manager = FakeManager()
    version = str(uuid.UUID(int=5))
    state_module._put_secret(
        manager,
        {
            "name": "vigia/integration/signing/catalog-1",
            "arn": ARN,
            "version_id": version,
            "string": "x",
        },
    )
    (call,) = manager.created
    assert call["Tags"] == [{"Key": "_custom_id_", "Value": "AbCdEf"}]
    assert call["ClientRequestToken"] == version
    assert call["SecretString"] == "x"


def test_an_existing_secret_is_updated_not_recreated(state_module: types.ModuleType) -> None:
    manager = FakeManager({"nombre"})
    state_module._put_secret(
        manager, {"name": "nombre", "arn": ARN, "version_id": "v", "string": "nuevo"}
    )
    assert manager.created == []
    assert manager.updated == [{"SecretId": "nombre", "SecretString": "nuevo"}]


def test_a_binary_secret_round_trips(state_module: types.ModuleType) -> None:
    manager = FakeManager()
    payload = bytes(range(32))
    state_module._put_secret(
        manager, {"name": "bin", "binary": base64.b64encode(payload).decode(), "arn": None}
    )
    (call,) = manager.created
    assert call["SecretBinary"] == payload
    assert "Tags" not in call


def test_save_writes_nothing_without_a_finished_restore(
    state_module: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state_module, "MARKER", tmp_path / "no-hay-marcador")
    monkeypatch.setattr(state_module, "SNAPSHOT", tmp_path / "copia.json")
    (tmp_path / "copia.json").write_text("buena")
    assert state_module.save() == 3
    assert (tmp_path / "copia.json").read_text() == "buena"


def test_the_snapshot_is_atomic_private_and_not_rewritten_when_equal(
    state_module: types.ModuleType, tmp_path: Path
) -> None:
    target = tmp_path / "copia.json"
    assert state_module.write_atomically(target, "uno") is True
    assert target.stat().st_mode & 0o777 == 0o600
    mtime = target.stat().st_mtime_ns
    assert state_module.write_atomically(target, "uno") is False
    assert target.stat().st_mtime_ns == mtime
    assert state_module.write_atomically(target, "dos") is True
    assert target.read_text() == "dos"
    assert [p.name for p in tmp_path.iterdir()] == ["copia.json"]


# --- Garantías atómicas, con prueba concurrente -----------------------------------------------


def test_concurrent_inits_create_each_secret_once_and_never_expose_a_partial_file(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    """Dos ``init`` a la vez: gana uno por archivo y nadie lee un secreto a medio escribir."""
    state = tmp_path / "state"
    workers = 8
    barrier = threading.Barrier(workers + 1)
    created: list[list[str]] = []
    problems: list[str] = []
    stop = threading.Event()

    def initialise() -> None:
        barrier.wait()
        created.append(init_state.ensure_state(state, owner=None))

    def watch() -> None:
        barrier.wait()
        while not stop.is_set():
            for name in ("postgres.pw", "app.pw", "migrate.pw", "kms-secrets.material", "pgpass"):
                try:
                    text = (state / name).read_text()
                except FileNotFoundError:
                    continue
                if not text.endswith(chr(10)) or len(text.strip()) < 20:
                    problems.append(f"{name} se vio a medias: {len(text)} bytes")

    threads = [threading.Thread(target=initialise) for _ in range(workers)]
    watcher = threading.Thread(target=watch)
    for thread in (*threads, watcher):
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    stop.set()
    watcher.join(timeout=30)
    assert not problems, problems[:3]
    flat = sorted(name for names in created for name in names)
    assert flat == sorted(
        [
            "postgres.pw",
            "app.pw",
            "migrate.pw",
            "kms-secrets.material",
            "kms-secrets.id",
            "enrollment-source.key",
            "store-relay.key",
        ]
    ), "cada secreto lo crea un único init"
    assert sorted(path.name for path in state.iterdir()) == sorted(
        [
            "postgres.pw",
            "app.pw",
            "migrate.pw",
            "kms-secrets.material",
            "kms-secrets.id",
            "enrollment-source.key",
            "store-relay.key",
            "pgpass",
        ]
    ), "no quedan temporales"
    password = (state / "postgres.pw").read_text().strip()
    assert (state / "pgpass").read_text().strip() == f"postgres:5432:vigia:vigia:{password}"


def test_concurrent_snapshots_are_never_torn(
    state_module: types.ModuleType, tmp_path: Path
) -> None:
    """La copia periódica y la forzada por ``bootstrap.sh`` pueden coincidir: gana una, entera."""
    target = tmp_path / "copia.json"
    contents = [json.dumps({"escritor": index, "relleno": "x" * 4000}) for index in range(6)]
    barrier = threading.Barrier(len(contents) + 1)
    stop = threading.Event()
    seen: list[str] = []

    def write(text: str) -> None:
        barrier.wait()
        for _ in range(40):
            state_module.write_atomically(target, text)

    def read() -> None:
        barrier.wait()
        while not stop.is_set():
            try:
                seen.append(target.read_text())
            except FileNotFoundError:
                continue

    writers = [threading.Thread(target=write, args=(text,)) for text in contents]
    reader = threading.Thread(target=read)
    for thread in (*writers, reader):
        thread.start()
    for thread in writers:
        thread.join(timeout=60)
    stop.set()
    reader.join(timeout=30)
    assert seen, "el lector no vio nunca la copia"
    assert all(text in contents for text in seen), "se leyó una copia a medias"
    assert target.read_text() in contents
    assert [path.name for path in tmp_path.iterdir()] == ["copia.json"], "quedó un temporal"
    assert target.stat().st_mode & 0o777 == 0o600


# --- La composición no tiene vías de escape (lo único que corre en el CI) ----------------------


ESCAPE_KEYS: Final = (
    "extends",
    "pid",
    "ipc",
    "cap_add",
    "devices",
    "privileged",
    "network_mode",
    "expose",
    "userns_mode",
    "uts",
    "cgroup",
    "security_opt",
    "sysctls",
    "group_add",
)


def raw_compose() -> dict[str, Any]:
    return dict(COMPOSE)


def violations(compose: dict[str, Any]) -> list[str]:
    """Todo lo que, en un archivo de composición, abre una vía hacia el anfitrión o a la red."""
    found: list[str] = []
    services: dict[str, dict[str, Any]] = compose.get("services", {})
    for forbidden in ("include", "extends"):
        if forbidden in compose:
            found.append(f"{forbidden} de nivel superior")
    for name, service in services.items():
        for key in ESCAPE_KEYS:
            if service.get(key):
                found.append(f"{name}: {key}")
        for volume in service.get("volumes", []):
            host = str(volume).split(":", 1)[0]
            if "docker.sock" in str(volume) or host.startswith("/") or host.startswith(".."):
                found.append(f"{name}: volumen del anfitrión {volume}")
    for name, network in (compose.get("networks") or {}).items():
        if (network or {}).get("external"):
            found.append(f"red externa {name}")
    for name, volume in (compose.get("volumes") or {}).items():
        if (volume or {}).get("external") or (volume or {}).get("driver_opts"):
            found.append(f"volumen externo {name}")
    return found


def test_the_compose_file_has_no_escape_routes() -> None:
    assert violations(raw_compose()) == []


@pytest.mark.parametrize(
    "mutation",
    [
        lambda c: c["services"]["postgres"].update(
            extends={"file": "docker-compose.yml", "service": "postgres"}
        ),
        lambda c: c.update(include=["docker-compose.yml"]),
        lambda c: c["services"]["vigia-api-1"].update(
            volumes=["/var/run/docker.sock:/var/run/docker.sock"]
        ),
        lambda c: c["services"]["vigia-api-1"].update(pid="host"),
        lambda c: c["services"]["vigia-api-1"].update(ipc="host"),
        lambda c: c["services"]["vigia-api-1"].update(cap_add=["NET_ADMIN"]),
        lambda c: c["services"]["vigia-api-1"].update(privileged=True),
        lambda c: c["services"]["localstack"].update(network_mode="host"),
        lambda c: c["services"]["localstack"].update(devices=["/dev/sda"]),
        lambda c: c["networks"]["interna"].update(external=True),
        lambda c: c["networks"]["publica"].update(external=True),
        lambda c: (
            c["volumes"]["autoridad"].update(external=True)
            if c["volumes"]["autoridad"]
            else c["volumes"].update(autoridad={"external": True})
        ),
        lambda c: c["services"]["postgres"]["volumes"].append("/etc:/host-etc:ro"),
    ],
)
def test_every_escape_route_is_detected(mutation: Any) -> None:
    """La detección tiene que caer con cada vía, no solo con la que ya usó alguien."""
    import copy

    mutated = copy.deepcopy(raw_compose())
    mutation(mutated)
    assert violations(mutated) != []


def test_the_edge_entrypoint_is_the_guard_and_cannot_be_dropped() -> None:
    edge = SERVICES[EDGE]
    assert edge["entrypoint"] == ["python", "/integration/edge_guard.py"]
    assert "./local/integration:/integration:ro" in edge["volumes"]
    # Nada más arranca el balanceador: sin el guarda, `VIGIA_EDGE_BIND` ya no se valida dentro.
    assert "command" not in edge


def test_the_internal_network_gives_the_host_no_address() -> None:
    """Sin `inhibit_ipv4` el puente tiene IP en el anfitrión y cualquier proceso local llega a los
    servicios (latido forjado, escritura en `ca/` de LocalStack, PostgreSQL)."""
    interna = COMPOSE["networks"]["interna"]
    assert interna["internal"] is True
    assert interna["driver_opts"]["com.docker.network.bridge.inhibit_ipv4"] == "true"
    assert COMPOSE["networks"]["publica"].get("driver_opts") is None


def test_the_urls_given_to_people_and_nodes_carry_the_published_ports() -> None:
    """La alta entrega `VIGIA_NODES_BASE_URL` al nodo y el origen de las personas se compara exacto
    (CSRF): sin el puerto de publicación, el nodo no late y el navegador recibe 403."""
    environment = SERVICES["vigia-api-1"]["environment"]
    edge_ports = SERVICES[EDGE]["ports"]
    app_default, nodes_default = (resolve(port).rsplit(":", 2)[-2] for port in edge_ports)
    assert resolve(environment["VIGIA_PUBLIC_ORIGIN"]) == f"https://app.vigia.test:{app_default}"
    assert (
        resolve(environment["VIGIA_NODES_BASE_URL"])
        == f"https://nodes.vigia.test:{nodes_default}/api/nodes"
    )
    assert "${VIGIA_EDGE_APP_PORT" in environment["VIGIA_PUBLIC_ORIGIN"]
    assert "${VIGIA_EDGE_NODES_PORT" in environment["VIGIA_NODES_BASE_URL"]
    config = RuntimeConfig.from_environ(runtime_environment())
    assert config.nodes_base_url is not None and config.nodes_base_url.endswith(":8444/api/nodes")


# --- init_state: pérdida del material de la clave, permisos y lista ------------------------------


def test_init_stops_if_the_kms_material_is_lost_and_never_makes_another(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    state = tmp_path / "state"
    init_state.ensure_state(state, owner=None)
    lost = (state / "kms-secrets.material").read_bytes()
    (state / "kms-secrets.material").unlink()
    with pytest.raises(SystemExit, match="kms_material_missing"):
        init_state.ensure_state(state, owner=None)
    assert not (state / "kms-secrets.material").exists(), "no se crea otro material"
    (state / "kms-secrets.material").write_bytes(lost)
    assert init_state.ensure_state(state, owner=None) == []


def test_init_with_only_a_snapshot_left_also_stops(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "localstack-snapshot.json").write_text("{}")
    with pytest.raises(SystemExit, match="kms_material_missing"):
        init_state.ensure_state(state, owner=None)


def test_init_creates_the_kms_material_first_on_a_first_install(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    created = init_state.ensure_state(tmp_path / "fresco", owner=None)
    assert created[:2] == ["kms-secrets.material", "kms-secrets.id"]


def test_init_prepares_the_volumes_with_private_modes(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    init_state.prepare_directories(tmp_path, owner=None)
    modes = {name: (tmp_path / name).stat().st_mode & 0o777 for name in ("ca", "edge", "shared")}
    assert modes == {"ca": 0o700, "edge": 0o700, "shared": 0o755}


def test_init_records_whether_the_breach_list_is_synthetic(
    init_state: types.ModuleType, tmp_path: Path
) -> None:
    init_state.ensure_breach_list(tmp_path, tmp_path / "ausente.txt", owner=None)
    assert (tmp_path / "breach_kind").read_text().strip() == "sintetica"
    digests = sorted(
        hashlib.sha1(w.encode(), usedforsecurity=False).hexdigest().upper() for w in "xyz"
    )
    source = tmp_path / "real.txt"
    source.write_text(chr(10).join(digests) + chr(10))
    init_state.ensure_breach_list(tmp_path, source, owner=None)
    assert (tmp_path / "breach_kind").read_text().strip() == "real"
