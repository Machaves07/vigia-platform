"""Ninguna conexión a la base sin comprobar su certificado fuera de local (A-147).

Con una autoridad sintética: el contexto solo confía en ella, comprueba el nombre del servidor y
falla si falta. La migración, que entra con el usuario maestro, no puede quedarse en el modo por
defecto de asyncpg, que cifra sin comprobar.
"""

from __future__ import annotations

import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from tests.runtime_support import breach_list, runtime_environ
from tests.unit.test_migration_credentials import FIRST_DEPLOY as LOCAL_FIRST_DEPLOY
from tests.unit.test_migration_credentials import SECRETS, RecordingFetcher
from vigia_platform.identity.adapters.hibp import MINIMUM_DEPLOYED_ENTRIES
from vigia_platform.shared import database_ca
from vigia_platform.shared.database_ca import (
    DEFAULT_DATABASE_CA_PATH,
    DatabaseCaUnreadable,
    verified_tls_context,
)
from vigia_platform.shared.db import SslMode
from vigia_platform.shared.migration_credentials import (
    MigrationCredentialsError,
    resolve_migration_credentials,
)
from vigia_platform.shared.runtime.api import _breach_list
from vigia_platform.shared.runtime.config import RuntimeConfig, RuntimeConfigInvalid

DEPLOYED = ("pilot", "staging-3")
FIRST_DEPLOY = {k: v for k, v in LOCAL_FIRST_DEPLOY.items() if k != "VIGIA_ENVIRONMENT"}


@pytest.fixture
def authority(tmp_path: Path) -> Path:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Autoridad sintética")])
    start = datetime(2026, 1, 1, tzinfo=UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(start)
        .not_valid_after(start + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path / "ca.pem"
    path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return path


def _assert_verifies(context: ssl.SSLContext) -> None:
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert len(context.get_ca_certs()) == 1  # solo la indicada: ninguna del sistema


def test_the_context_trusts_only_the_given_authority(
    authority: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def system(*_: Any) -> None:
        raise AssertionError("las autoridades del sistema no firman la base")

    # ``get_ca_certs`` no enseña las del sistema, que se leen al conectar: se vigila que no entren.
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", system)
    monkeypatch.setattr(ssl.SSLContext, "set_default_verify_paths", system)
    _assert_verifies(verified_tls_context(str(authority)))


@pytest.mark.parametrize("content", [None, b"", b"no es un certificado"])
def test_without_a_readable_authority_there_is_no_context(
    tmp_path: Path, content: bytes | None
) -> None:
    path = tmp_path / "ca.pem"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(DatabaseCaUnreadable):
        verified_tls_context(str(path))


def test_the_default_is_the_bundle_of_the_image(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DEFAULT_DATABASE_CA_PATH.parts[-3:] == ("resources", "rds", "us-east-1-bundle.pem")
    monkeypatch.setattr(database_ca, "DEFAULT_DATABASE_CA_PATH", Path("/no/existe.pem"))
    with pytest.raises(DatabaseCaUnreadable):
        verified_tls_context()


# --- Migración ------------------------------------------------------------------------------------


@pytest.mark.parametrize("environment", [*DEPLOYED, None, ""])
@pytest.mark.parametrize("mode", [None, "disable", "prefer", "require"])
def test_the_migration_always_verifies_outside_local(
    authority: Path, environment: str | None, mode: str | None
) -> None:
    """Sin ``VIGIA_ENVIRONMENT`` también: un nombre que falta no relaja nada."""
    environ = {**FIRST_DEPLOY, "PGSSLROOTCERT": str(authority)}
    environ |= {} if environment is None else {"VIGIA_ENVIRONMENT": environment}
    environ |= {} if mode is None else {"PGSSLMODE": mode}
    credentials = resolve_migration_credentials(environ, RecordingFetcher(SECRETS))
    _assert_verifies(credentials.connect_args["ssl"])


def test_the_migration_stops_before_reading_any_secret(tmp_path: Path) -> None:
    fetch = RecordingFetcher(SECRETS)
    environ = {**FIRST_DEPLOY, "PGSSLROOTCERT": str(tmp_path / "falta.pem")}
    with pytest.raises(MigrationCredentialsError, match="autoridad"):
        resolve_migration_credentials(environ, fetch)
    assert fetch.calls == []


def test_local_keeps_the_libpq_mode() -> None:
    environ = {**FIRST_DEPLOY, "VIGIA_ENVIRONMENT": "test"}
    assert resolve_migration_credentials(environ, RecordingFetcher(SECRETS)).connect_args == {}


# --- Aplicación -----------------------------------------------------------------------------------


def _config(**changes: Any) -> RuntimeConfig:
    environ = runtime_environ()
    for name, value in changes.items():
        if value is None:
            environ.pop(name, None)
        else:
            environ[name] = value
    return RuntimeConfig.from_environ(environ)


@pytest.mark.parametrize("environment", DEPLOYED)
@pytest.mark.parametrize("mode", ["disable", "require", "verify-ca"])
def test_a_deployment_refuses_to_start_without_verify_full(environment: str, mode: str) -> None:
    with pytest.raises(RuntimeConfigInvalid) as raised:
        _config(VIGIA_ENVIRONMENT=environment, PGSSLMODE=mode)
    assert raised.value.variable == "PGSSLMODE"


def test_a_deployment_uses_the_authority_of_the_image_by_default() -> None:
    config = _config(VIGIA_ENVIRONMENT="pilot", PGSSLMODE=None)
    assert config.db_sslmode is SslMode.VERIFY_FULL
    assert config.database_ca == str(DEFAULT_DATABASE_CA_PATH)
    other = _config(VIGIA_ENVIRONMENT="pilot", PGSSLMODE=None, PGSSLROOTCERT="/otra/ca.pem")
    assert other.database_ca == "/otra/ca.pem"


def test_local_without_tls_reads_no_authority() -> None:
    assert _config(PGSSLMODE="disable").database_ca is None


# --- Contraseñas filtradas ----------------------------------------------------------------


def test_a_deployment_refuses_a_list_that_protects_nobody(tmp_path: Path) -> None:
    """La lista sintética de tres entradas vale para pruebas, no para personas reales."""
    path = str(breach_list(tmp_path))
    assert len(_breach_list(_config(VIGIA_BREACH_LIST_PATH=path))) == 3
    deployed = _config(VIGIA_ENVIRONMENT="pilot", PGSSLMODE=None, VIGIA_BREACH_LIST_PATH=path)
    with pytest.raises(RuntimeConfigInvalid) as raised:
        _breach_list(deployed)
    assert raised.value.variable == "VIGIA_BREACH_LIST_PATH"


def test_a_deployment_accepts_a_complete_list(tmp_path: Path) -> None:
    path = tmp_path / "completa.txt"
    path.write_text("".join(f"{n:040X}\n" for n in range(MINIMUM_DEPLOYED_ENTRIES)), "ascii")
    deployed = _config(VIGIA_ENVIRONMENT="pilot", PGSSLMODE=None, VIGIA_BREACH_LIST_PATH=str(path))
    assert len(_breach_list(deployed)) == MINIMUM_DEPLOYED_ENTRIES
