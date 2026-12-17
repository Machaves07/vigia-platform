"""Infraestructura común de los tres constructores (A-52; LC-NUC-19, 25, 28, 29 y 30).

``build_core`` arma lo que ``vigia-api``, ``vigia-worker`` y ``vigia-admin`` comparten, sobre la
base que cada uno abre a su manera:

- clientes de AWS con tiempos de espera explícitos (``AwsSettings``, ``StorageSettings``: 5 s
  por llamada, un solo intento; PAT-NUC-RES-03) para Secrets Manager, KMS y S3;
- ``ScopeContexts`` con el actor del sistema de la plataforma, ``AuditWriter``, ``Outbox`` y el
  ``EscritorExpediente`` con los tipos y los validadores del registro por unidad;
- el ``Authorizer`` de identidad sobre ``PostgresAuthorizationAudit``;
- ``SigningService`` sobre ``SqlSigningKeyStore`` **con** ``LedgerRotationRecorder``: cada
  rotación escribe sus registros y su auditoría ``key_rotated`` en la transacción que la confirma
  (nota de VIG-88, revisión de VIG-93). Sin él, ``vigia-admin`` se niega a rotar y el
  recordatorio de rotación fallaría abierto; aquí nunca falta;
- ``CheckpointService`` y el catálogo de la bandeja (``units.outbox_catalog``) con lo que
  registra cada unidad;
- los dos sincronizadores del arranque: tipos de registro (``ledger.record_type``) y catálogo
  (``shared.event_type``, ``consumer`` y ``periodic_task``), cada uno en una transacción con el
  contexto de auditoría de la proveedora. Los sella al terminar (PAT-NUC-RES-02).

También abre la base de ``vigia_app`` con la credencial de ``VIGIA_DB_APP_SECRET``
(``open_database``): un secreto inexistente o sin la forma de RDS detiene la construcción con
``RuntimeConfigInvalid`` sobre esa variable, sin el contenido del secreto.
"""

from __future__ import annotations

import asyncio
import contextlib
import ssl
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from vigia_platform.fleet.adapters.ca.file_signer import FileBackedKms, FileNodeCaSigner
from vigia_platform.identity.adapters.authz_store import (
    PostgresAuthorizationAudit,
    PostgresContextStore,
)
from vigia_platform.identity.authz.authorize import Authorizer
from vigia_platform.identity.authz.context import ScopeContexts
from vigia_platform.ledger.adapters.checkpoint_store import SqlCheckpointStore
from vigia_platform.ledger.adapters.record_type_store import SqlRecordTypeStore
from vigia_platform.ledger.application.audit_writer import AuditWriter
from vigia_platform.ledger.application.writer import EscritorExpediente
from vigia_platform.ledger.chain.checkpoints import CheckpointService
from vigia_platform.ledger.evidence import EvidenceVerifier
from vigia_platform.ledger.free_text import FreeTextPolicyRegistry
from vigia_platform.ledger.registry import RecordTypeRegistry
from vigia_platform.shared.adapters.http import DEFAULT_VERIFIER_PATH
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.cpu_pool import CpuPool
from vigia_platform.shared.db import Database, DatabaseSettings, ProcessKind
from vigia_platform.shared.key_rotation import LedgerKeyEventWriter, LedgerRotationRecorder
from vigia_platform.shared.node_ca import NodeCaSigner, kms_public_key
from vigia_platform.shared.observability import redaction
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.observability.metrics import PlatformMetrics
from vigia_platform.shared.outbox.publish import Outbox
from vigia_platform.shared.outbox.registries import OutboxCatalog
from vigia_platform.shared.outbox.store import SqlOutboxCatalogStore
from vigia_platform.shared.runtime.config import (
    NODE_CA_BACKEND_FILE,
    NODE_CA_BACKEND_KMS,
    RuntimeConfig,
    RuntimeConfigInvalid,
)
from vigia_platform.shared.runtime.db_credentials import (
    AwsSecretStringReader,
    DatabaseCredentials,
    DatabaseSecretInvalid,
    SecretStringReader,
    database_url,
)
from vigia_platform.shared.runtime.units import (
    PlatformUnit,
    RuntimeDatabase,
    UnitServices,
    free_text_registry,
    outbox_catalog,
    record_type_registry,
    verify_required,
)
from vigia_platform.shared.secrets import (
    AwsSettings,
    KmsAdapter,
    SecretNotFound,
    SecretsManagerAdapter,
)
from vigia_platform.shared.signing.service import SigningService
from vigia_platform.shared.signing_store import SqlSigningKeyStore
from vigia_platform.shared.storage import AddressingStyle, ObjectHead, S3Storage, StorageSettings
from vigia_platform.shared.storage_relay import MIN_KEY_BYTES, StoreRelaySettings, StoreRelayStorage

__all__ = [
    "DB_SECRET_VARIABLE",
    "NODE_CA_CHECK_TIMEOUT_SECONDS",
    "SYSTEM_ACTOR_ID",
    "Core",
    "aws_settings",
    "build_core",
    "load_credentials",
    "node_ca_check",
    "open_database",
    "s3_storage",
    "store_relay_settings",
]

SYSTEM_ACTOR_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000001")
"""El actor ``system`` de los contextos de la plataforma (eventos, tareas, arranque): el mismo en
los tres procesos, para que el rastro de auditoría muestre un solo actor del sistema. No es una
persona (P3) ni una organización: es un identificador fijo de la plataforma."""

DB_SECRET_VARIABLE: Final = "VIGIA_DB_APP_SECRET"  # noqa: S105 - nombre de la variable

NODE_CA_CHECK_TIMEOUT_SECONDS: Final = 5.0
"""Tope de la comprobación de ``vigia-node-ca`` en el arranque (PAT-GOB-RES-03; el de KMS)."""

type Synchronizer = Callable[[], Awaitable[None]]


_log = get_logger("shared.runtime.core")

# El backend va al registro como ``code``: solo valores de esta lista cerrada (NFR-NUC-41).
with contextlib.suppress(ValueError):
    redaction.DEFAULT_POLICY.register("code", [NODE_CA_BACKEND_KMS, NODE_CA_BACKEND_FILE])


def aws_settings(config: RuntimeConfig) -> AwsSettings:
    """Secrets Manager y KMS de la región, con los tiempos de espera de PAT-NUC-RES-03.

    Sin ``VIGIA_AWS_ENDPOINT_URL``, el punto privado de la VPC por DNS y las credenciales del rol
    de la tarea; con él (solo ``local`` y ``test``), LocalStack.
    """
    return AwsSettings(region=config.aws_region, endpoint_url=config.aws_endpoint_url)


def s3_storage(
    config: RuntimeConfig,
    bucket: str,
    clock: Clock,
    *,
    relay: StoreRelaySettings | None = None,
) -> S3Storage:
    """El depósito ``bucket`` con el punto regional de S3 (o LocalStack, por ruta).

    Con ``relay`` (solo ``vigia-api`` con ``VIGIA_STORE_RELAY=1``, TASK-607), y **solo** para
    ``VIGIA_EVIDENCE_BUCKET``, el ``StoreRelayStorage`` que firma contra el relevo del mismo origen.
    ``vigia-archive`` y ``vigia-edge`` nunca lo usan.
    """
    endpoint = config.aws_endpoint_url
    settings = StorageSettings(
        bucket=bucket,
        endpoint_url=endpoint
        if endpoint is not None
        else f"https://s3.{config.aws_region}.amazonaws.com",
        region=config.aws_region,
        addressing_style=AddressingStyle.VIRTUAL if endpoint is None else AddressingStyle.PATH,
    )
    refused = frozenset(b for b in (config.edge_bucket, config.archive_bucket) if b is not None)
    if relay is not None and config.store_relay and bucket == config.evidence_bucket:
        return StoreRelayStorage(settings, clock, relay=relay, refused_buckets=refused)
    return S3Storage(settings, clock)


class BinarySecretReader(Protocol):
    """``SecretsPort.get``: el valor binario de un secreto por nombre o ARN."""

    async def get(self, arn: str) -> bytes: ...


async def store_relay_settings(
    config: RuntimeConfig,
    secrets: BinarySecretReader,
    public_origin: str,
    metrics: PlatformMetrics | None = None,
) -> StoreRelaySettings | None:
    """La clave del relevo (``VIGIA_STORE_RELAY_SECRET``) y su origen; ``None`` sin relevo.

    Un secreto inexistente, sin valor binario o de menos de 32 bytes detiene el arranque con
    ``RuntimeConfigInvalid`` sobre esa variable, sin el valor; un Secrets Manager que no responde
    sale como ``SecretsUnavailable`` (transitorio).
    """
    if not config.store_relay:
        return None
    secret: str = config.require("store_relay_secret")
    try:
        key = await secrets.get(secret)
    except SecretNotFound:
        raise RuntimeConfigInvalid(
            "VIGIA_STORE_RELAY_SECRET", "nombra un secreto que no existe"
        ) from None
    except ValueError:
        raise RuntimeConfigInvalid(
            "VIGIA_STORE_RELAY_SECRET", "nombra un secreto sin valor binario"
        ) from None
    if len(key) < MIN_KEY_BYTES:
        raise RuntimeConfigInvalid(
            "VIGIA_STORE_RELAY_SECRET", f"nombra una clave de menos de {MIN_KEY_BYTES} bytes"
        )
    return StoreRelaySettings(key=key, public_origin=public_origin, metrics=metrics)


async def load_credentials(
    config: RuntimeConfig, reader: SecretStringReader | None = None
) -> DatabaseCredentials:
    """La credencial de ``vigia_app`` del secreto de ``VIGIA_DB_APP_SECRET``.

    Un secreto inexistente o sin la forma de RDS es un error de configuración que nombra la
    variable; un servicio que no responde sale como ``SecretsUnavailable`` (transitorio).
    """
    source = reader if reader is not None else AwsSecretStringReader(aws_settings(config))
    try:
        return await DatabaseCredentials.load(source, config.db_app_secret)
    except SecretNotFound:
        raise RuntimeConfigInvalid(DB_SECRET_VARIABLE, "nombra un secreto que no existe") from None
    except DatabaseSecretInvalid:
        raise RuntimeConfigInvalid(
            DB_SECRET_VARIABLE,
            "nombra un secreto sin la forma de RDS (host, port, dbname, username, password)",
        ) from None


def node_ca_check(kms: NodeCaSigner, key_id: str) -> Callable[[], Awaitable[None]]:
    """La comprobación de arranque de ``vigia-node-ca`` (NFR-GOB-20, PAT-GOB-RES-03; TASK-227).

    ``kms:GetPublicKey`` de ``key_id`` con tope de ``NODE_CA_CHECK_TIMEOUT_SECONDS``: la clave
    debe existir, ser accesible con el rol del proceso y ser ECC P-256 (``kms_public_key``). Sin
    ella el proceso no queda ``ready`` (alta y rotación en ``vigia-api``, lista de revocación en
    ``vigia-worker``). Solo corre en el arranque: una caída posterior de KMS la declaran las rutas
    (FS-GOB-05), nunca ``/health/ready``.
    """

    async def check() -> None:
        async with asyncio.timeout(NODE_CA_CHECK_TIMEOUT_SECONDS):
            await kms_public_key(kms, key_id)

    return check


def open_database(
    config: RuntimeConfig,
    process: ProcessKind,
    credentials: DatabaseCredentials,
    metrics: PlatformMetrics,
    *,
    worker_pool_size: int | None = None,
) -> Database:
    """``shared.db.Database`` de ``vigia_app`` con la credencial rotable (runbook 6.6).

    En ``vigia-api``, los pools ``node`` y ``person`` de ``VIGIA_DB_POOL_NODE`` y
    ``VIGIA_DB_POOL_PERSON`` sin desbordamiento; en ``vigia-worker`` (y ``vigia-admin``), un
    pool; ``statement_timeout`` de ``VIGIA_DB_STATEMENT_TIMEOUT_MS`` o el del proceso.
    """
    secret = credentials.secret
    settings = DatabaseSettings(
        url=database_url(secret),
        process=process,
        sslmode=config.db_sslmode,
        ssl_root_cert=config.database_ca,
        statement_timeout_ms=config.db_statement_timeout_ms,
        pool_timeout_seconds=float(config.db_pool_timeout_seconds),
        node_pool_size=config.db_pool_node,
        person_pool_size=config.db_pool_person,
        **({} if worker_pool_size is None else {"worker_pool_size": worker_pool_size}),
    )
    try:
        return Database.create(settings, metrics=metrics, credentials=credentials)
    except (OSError, ssl.SSLError):
        raise RuntimeConfigInvalid(
            "PGSSLROOTCERT", "no permite leer la autoridad del certificado de la base"
        ) from None


class _NoEvidence:
    """``ObjectHeadReader`` de un proceso sin depósito de evidencias (``vigia-admin``): los tipos
    que escribe no llevan evidencias, y si alguno la llevara la escritura falla cerrada."""

    async def head_object(self, key: str) -> ObjectHead | None:
        raise RuntimeConfigInvalid("VIGIA_EVIDENCE_BUCKET", "ausente: este proceso la exige")


@dataclass(frozen=True, slots=True, kw_only=True)
class Core:
    """La infraestructura común y los registros ya compuestos de un proceso."""

    services: UnitServices
    record_types: RecordTypeRegistry
    free_text: FreeTextPolicyRegistry
    catalog: OutboxCatalog
    secrets: SecretsManagerAdapter
    kms: KmsAdapter
    """``FileBackedKms`` con ``VIGIA_NODE_CA_BACKEND=file`` (TASK-543): el mismo puerto."""
    authorization_audit: PostgresAuthorizationAudit
    synchronizers: tuple[Synchronizer, ...]


def _node_ca_kms(
    config: RuntimeConfig, aws: AwsSettings, *, creatable: frozenset[str]
) -> KmsAdapter:
    """El adaptador de KMS del proceso, con la firma de ``vigia-node-ca`` en su backend."""
    if config.node_ca_backend == NODE_CA_BACKEND_FILE:
        _log.info("firmante de la autoridad de nodos", code=NODE_CA_BACKEND_FILE)
        signer = FileNodeCaSigner(Path(config.require("node_ca_key_file")), creatable=creatable)
        return FileBackedKms(aws, signer)
    _log.info("firmante de la autoridad de nodos", code=NODE_CA_BACKEND_KMS)
    return KmsAdapter(aws)


def build_core(
    config: RuntimeConfig,
    *,
    database: RuntimeDatabase,
    clock: Clock,
    metrics: PlatformMetrics,
    provider_organization_id: uuid.UUID,
    units: Sequence[PlatformUnit],
    evidence: S3Storage | None = None,
    archive: S3Storage | None = None,
    cpu_pool: CpuPool | None = None,
    verifier_path: Path = DEFAULT_VERIFIER_PATH,
    node_ca_creatable_keys: frozenset[str] = frozenset(),
) -> Core:
    """Compone la infraestructura común sin abrir conexiones (solo construye clientes).

    ``node_ca_creatable_keys``: las claves de la autoridad por archivo que este proceso puede
    crear (A-89). Solo ``vigia-admin`` nombra alguna, y solo si la orden lo pide.
    """
    provider = provider_organization_id
    aws = aws_settings(config)
    kms = _node_ca_kms(config, aws, creatable=node_ca_creatable_keys)
    secrets = SecretsManagerAdapter(aws, clock, kms_key_id=config.secrets_key_arn, metrics=metrics)
    contexts = ScopeContexts(
        store=PostgresContextStore(database),
        clock=clock,
        provider_organization_id=provider,
        system_actor_id=SYSTEM_ACTOR_ID,
    )
    audit = AuditWriter(database=database, clock=clock, provider_organization_id=provider)
    catalog = OutboxCatalog()
    outbox = Outbox(catalog, clock)
    record_types = record_type_registry(units)
    free_text = free_text_registry(units)
    writer = EscritorExpediente(
        database=database,
        registry=record_types,
        free_text=free_text,
        evidence=EvidenceVerifier(evidence if evidence is not None else _NoEvidence(), clock),
        outbox=outbox,
        clock=clock,
        cpu_pool=cpu_pool,
        metrics=metrics,
    )
    authorization_audit = PostgresAuthorizationAudit(
        database=database, audit=audit, outbox=outbox, clock=clock
    )
    authorizer = Authorizer(audit=authorization_audit, provider_organization_id=provider)
    signing = SigningService(
        provider_organization_id=provider,
        store=SqlSigningKeyStore(
            database=database,
            context=contexts.provider_audit_context,
            recorder=LedgerRotationRecorder(database=database, writer=writer, audit=audit),
        ),
        secrets=secrets,
        events=LedgerKeyEventWriter(writer),
        clock=clock,
        environment=config.signing_environment,
        metrics=metrics,
    )
    checkpoints = CheckpointService(
        store=SqlCheckpointStore(database=database, writer=writer, audit=audit, outbox=outbox),
        signer=signing,
        clock=clock,
    )
    services = UnitServices(
        clock=clock,
        metrics=metrics,
        provider_organization_id=provider,
        database=database,
        contexts=contexts,
        authorizer=authorizer,
        audit=audit,
        outbox=outbox,
        writer=writer,
        free_text=free_text,
        signing=signing,
        checkpoints=checkpoints,
        kms=kms,
        evidence=evidence,
        archive=archive,
        verifier_path=verifier_path,
        config=config,
        secrets=secrets,
        cpu_pool=cpu_pool,
    )
    outbox_catalog(units, services, into=catalog)
    # NFR-GOB-20, BR-NUC-52: sin un tipo, un evento o una tarea que una unidad exige, el proceso
    # no arranca (``RegistrationIncomplete`` nombra lo que falta).
    verify_required(units, record_types, catalog)

    async def synchronize_record_types() -> None:
        async with database.transaction(contexts.provider_audit_context()) as transaction:
            await record_types.synchronize(SqlRecordTypeStore(transaction))

    async def synchronize_catalog() -> None:
        async with database.transaction(contexts.provider_audit_context()) as transaction:
            await catalog.synchronize(SqlOutboxCatalogStore(transaction), clock)

    return Core(
        services=services,
        record_types=record_types,
        free_text=free_text,
        catalog=catalog,
        secrets=secrets,
        kms=kms,
        authorization_audit=authorization_audit,
        synchronizers=(synchronize_record_types, synchronize_catalog),
    )
