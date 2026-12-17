"""Configuración de la raíz de composición (A-52; LC-NUC-19; §5.3 de U-02 y §6 de U-03).

``RuntimeConfig`` es el modelo estricto e inmutable que los tres constructores leen **una vez**
del entorno (``RuntimeConfig.from_environ``). Las variables solo llevan nombres, ARN, tamaños y
tiempos: ninguna contraseña ni clave llega por el entorno (§5.3). La credencial de ``vigia_app``
se lee del secreto que nombra ``VIGIA_DB_APP_SECRET`` (``shared.runtime.db_credentials``).

Variables (``infra/stacks/compute.py``; las de tamaño, pendiente nº 17 de U-03):

- obligatorias en los tres procesos: ``VIGIA_ENVIRONMENT``, ``AWS_REGION``,
  ``VIGIA_DB_APP_SECRET``, ``VIGIA_SIGNING_SECRET_PREFIX`` (``vigia/<entorno>/signing/``) y
  ``VIGIA_SECRETS_KEY_ARN``;
- obligatorias según el proceso (``RuntimeConfig.require``): ``VIGIA_PROVIDER_ORGANIZATION_ID``
  y ``VIGIA_EVIDENCE_BUCKET`` en ``vigia-api`` y ``vigia-worker``; ``VIGIA_ARCHIVE_BUCKET`` en
  ``vigia-worker``; ``VIGIA_NODE_CA_KEY_ARN`` en ``vigia-api`` y ``vigia-worker`` (su
  comprobación de arranque, NFR-GOB-20; TASK-227), opcional en ``vigia-admin``;
- opcionales: ``VIGIA_EDGE_BUCKET``, ``VIGIA_CRL_KEY``,
  ``VIGIA_NODE_TRUST_STORE_ARN``; ``PGSSLMODE`` y ``PGSSLROOTCERT`` (TLS de la base, como en
  ``vigia-migrate``; por defecto ``verify-full``, el único que vale fuera de local, y la autoridad
  de la imagen); ``VIGIA_BREACH_LIST_PATH`` (respaldo local de contraseñas filtradas de
  ``vigia-api``; por defecto ``resources/pwned-top100k.txt``);
- tamaños, con el valor del diseño por defecto: ``VIGIA_DB_POOL_NODE`` (10),
  ``VIGIA_DB_POOL_PERSON`` (5), ``VIGIA_DB_MAX_OVERFLOW`` (0: el único admitido),
  ``VIGIA_DB_POOL_TIMEOUT_SECONDS`` (5), ``VIGIA_DB_STATEMENT_TIMEOUT_MS`` (por defecto el del
  proceso: 10 000 en la API y 30 000 en el worker), ``VIGIA_THREADPOOL_SIZE`` (4),
  ``VIGIA_BULKHEAD_NODE`` (35), ``VIGIA_BULKHEAD_PERSON`` (15) y ``VIGIA_UVICORN_WORKERS`` (2);
  ``VIGIA_BULKHEAD_PERSON`` por debajo del 30 % de la suma de los dos mamparos impide arrancar
  (NFR-GOB-19, ``shared.bulkheads``);
- documentos firmados (LC-GOB-05, §6 de U-03): ``VIGIA_DOCUMENTS_PREFIX`` (``documents/``, el
  único que admite la restricción ``document_upload_grant_storage_key_format`` de ``gob_0017``:
  otro prefijo exige una migración) y ``VIGIA_DOCUMENTS_MAX_BYTES`` (de 1 a 20 971 520);
- alta del nodo (TASK-219): ``VIGIA_NODES_BASE_URL`` (``https://nodes.<dominio>/api/nodes``, la
  que se entrega al nodo) y ``VIGIA_ENROLLMENT_SOURCE_KEY_SECRET`` (el secreto de la clave estable
  del hash de origen de los intentos), opcionales: sin ellas el alta responde transitorio;
- U-04 (TASK-349): ``VIGIA_ASSISTANT_API_HOST`` y ``VIGIA_EMAIL_API_HOST``, los **dos** únicos
  destinos de salida del worker (LC-LAZ-39; por defecto ``api.anthropic.com`` y
  ``email.<AWS_REGION>.amazonaws.com``), y ``VIGIA_LOOP_BULKHEADS``
  (``consumidor=concurrencia,…``), que cambia las concurrencias del diseño de los mamparos
  (LC-LAZ-40); ``VIGIA_EMAIL_EVENTS_QUEUE_URL`` (TASK-325, LC-LAZ-34), la URL de la cola
  gestionada de rebotes y quejas que Infrastructure Design de U-04 declara (``vigia-email-events-
  <entorno>``): sin ella, el consumidor ``email_delivery_events`` no arranca; y
  ``VIGIA_EMAIL_SENDER_DOMAIN`` (TASK-325, LC-LAZ-33), el dominio verificado del remitente
  (``no-responder@mail.<dominio>``): sin él, ``SesEmailSender`` no se registra;
  ``VIGIA_ASSISTANT_MODEL`` (TASK-344), el modelo del asistente (``claude-opus-5`` por defecto o
  ``claude-sonnet-5``, sin sufijo de fecha). La clave del proveedor no es de esta lista: la
  inyecta Secrets Manager solo en ``vigia-worker`` (NFR-LAZ-26) y la lee ``loop.registration``;
- foto del episodio de la sombra (TASK-572, A-112): ``VIGIA_EPISODE_PHOTO_RETENTION_DAYS`` (30
  por defecto, de 1 a 90 días; con 0 o con 91 el proceso no arranca);
- foto del hallazgo (TASK-588, A-128): ``VIGIA_FINDING_PHOTO_RETENTION_DAYS`` (0 por defecto = sin
  vencimiento automático, como el clip del hallazgo; de 0 a 1 825 días; con 1 826 el proceso no
  arranca);
- ``VIGIA_AWS_ENDPOINT_URL``: punto de conexión único de S3, KMS y Secrets Manager. **Solo** en
  ``local``, ``test`` e ``integration`` (LocalStack); en cualquier otro entorno detiene el arranque;
- ``VIGIA_NODE_CA_BACKEND`` (``kms`` por defecto, o ``file``) y ``VIGIA_NODE_CA_KEY_FILE``: firmante
  de ``vigia-node-ca`` (TASK-543). ``file`` **solo** en ``local`` e ``integration``; en cualquier
  otro entorno el arranque termina con ``node_ca_backend_forbidden`` (fallo cerrado; U-02 §7.1 sigue
  valiendo en producción: la clave privada nunca existe fuera de KMS);
- ``VIGIA_STORE_RELAY`` (``0`` por omisión, o ``1``) y ``VIGIA_STORE_RELAY_SECRET`` (el nombre del
  secreto con la clave HMAC del relevo, nunca su valor): el relevo firmado del mismo origen del
  depósito de evidencias (TASK-607, A-130). ``1`` **solo** en ``local`` e ``integration``; en
  cualquier otro entorno el arranque termina con ``store_relay_forbidden``; sin el secreto, tampoco
  arranca. Con el relevo **no hay almacén de clips del nodo** (``stores_node_clips``, A-108): el
  relevo nunca firma su subida, así que ``POST clip-uploads`` los rechaza de forma permanente.

Un valor ausente o no válido produce ``RuntimeConfigInvalid``: el mensaje, en español, nombra la
variable y **nunca** su valor (ERR-019). Por eso cada variable se valida aquí antes de llegar a
Pydantic, cuyos mensajes sí repetirían el valor recibido.
"""

from __future__ import annotations

import json
import re
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Final, Self, TextIO

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from vigia_platform.shared.bulkheads import (
    PERSON_RESERVE_PERCENT,
    PERSON_VARIABLE,
    BulkheadSettings,
    reserve_problem,
)
from vigia_platform.shared.database_ca import DEFAULT_DATABASE_CA_PATH, UNVERIFIED_TLS_ENVIRONMENTS
from vigia_platform.shared.db import SslMode

__all__ = [
    "EGRESS_HOST",
    "ENDPOINT_ENVIRONMENTS",
    "KNOWN_VARIABLES",
    "NODE_CA_BACKEND_FILE",
    "NODE_CA_BACKEND_KMS",
    "NODE_CA_FILE_ENVIRONMENTS",
    "STORE_RELAY_ENVIRONMENTS",
    "VARIABLES",
    "NodeCaBackendForbidden",
    "RegistrationIncomplete",
    "RuntimeConfig",
    "RuntimeConfigInvalid",
    "StoreRelayForbidden",
    "report_invalid",
]

ENDPOINT_ENVIRONMENTS: Final = frozenset({"local", "test", "integration"})
"""Entornos que admiten ``VIGIA_AWS_ENDPOINT_URL`` (LocalStack)."""
NODE_CA_BACKEND_KMS: Final = "kms"
NODE_CA_BACKEND_FILE: Final = "file"
NODE_CA_FILE_ENVIRONMENTS: Final = frozenset({"local", "integration"})
"""Entornos que admiten ``VIGIA_NODE_CA_BACKEND=file`` (TASK-543, Q6)."""
STORE_RELAY_ENVIRONMENTS: Final = frozenset({"local", "integration"})
"""Entornos que admiten ``VIGIA_STORE_RELAY=1`` (TASK-607, A-130); en AWS sirve S3."""

_ENVIRONMENT: Final = re.compile(r"(local|test|integration|pilot|staging-[1-9][0-9]{0,2})")
_NODE_CA_BACKEND: Final = re.compile(rf"{NODE_CA_BACKEND_KMS}|{NODE_CA_BACKEND_FILE}")
_REGION: Final = re.compile(r"[a-z]{2}(-[a-z]+)+-[1-9]")
_SECRET_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9/_+=.@-]{0,511}")
_SIGNING_PREFIX: Final = re.compile(r"vigia/([a-z0-9][a-z0-9-]{0,62})/signing/")
_KMS_KEY_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9:/_-]{0,2047}")
_BUCKET: Final = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_OBJECT_KEY: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9!_.*'()/=-]{0,511}")
_ARN: Final = re.compile(r"arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9]{12}:[A-Za-z0-9:/_.-]{1,1024}")
_ENDPOINT: Final = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")
_PATH: Final = re.compile(r"/[A-Za-z0-9/_.-]{1,1023}")
_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_DIGITS: Final = re.compile(r"[0-9]{1,9}")
_DOCUMENTS_PREFIX: Final = re.compile(r"documents/")
_FLAG: Final = re.compile(r"[01]")
_NODES_BASE_URL: Final = re.compile(
    r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?(/[A-Za-z0-9._~-]+){0,16}/?"
)
"""``Endpoints.ingest_base_url`` del contrato: ``https``, sin consulta ni fragmento."""
_SECRET_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9:/_+=.@-]{0,2047}")
EGRESS_HOST: Final = re.compile(
    r"(?=.{4,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?"
)
"""Destino de salida de U-04 (LC-LAZ-39): un nombre DNS en minúsculas, sin esquema, puerto, ruta,
comodín ni dirección IP (la última etiqueta empieza por letra)."""
_BULKHEAD_ENTRY: Final = re.compile(r"([a-z][a-z0-9_]{0,63})=([1-9][0-9]?)")
"""Una entrada de ``VIGIA_LOOP_BULKHEADS``: ``consumidor=concurrencia`` (de 1 a 99)."""
_QUEUE_URL: Final = re.compile(
    r"https://sqs\.[a-z0-9-]{1,50}\.amazonaws\.com/[0-9]{12}/[A-Za-z0-9_-]{1,80}"
)
"""URL de una cola de SQS (``notifications.adapters.ses.delivery_events``, LC-LAZ-34)."""
_ASSISTANT_MODEL: Final = re.compile(r"claude-opus-5|claude-sonnet-5")
"""Modelo del asistente (tech-stack U-04 §2.2): lista cerrada, sin sufijo de fecha."""


class RuntimeConfigInvalid(ValueError):
    """Variable de entorno ausente o no válida. Nombra la variable, nunca su valor (ERR-019)."""

    code: ClassVar[str] = "config_invalid"

    def __init__(self, variable: str, reason: str = "ausente o no válida") -> None:
        super().__init__(f"configuración no válida: {variable} {reason}")
        self.variable = variable


class NodeCaBackendForbidden(RuntimeConfigInvalid):
    """``VIGIA_NODE_CA_BACKEND=file`` fuera de ``local`` e ``integration``: no arranca."""

    code: ClassVar[str] = "node_ca_backend_forbidden"

    def __init__(self) -> None:
        super().__init__("VIGIA_NODE_CA_BACKEND", "file solo se admite en local e integration")


class StoreRelayForbidden(RuntimeConfigInvalid):
    """``VIGIA_STORE_RELAY=1`` fuera de ``local`` e ``integration``: no arranca (A-130)."""

    code: ClassVar[str] = "store_relay_forbidden"

    def __init__(self) -> None:
        super().__init__("VIGIA_STORE_RELAY", "1 solo se admite en local e integration")


class RegistrationIncomplete(Exception):
    """A la composición le falta algo que una unidad declara obligatorio (NFR-GOB-20, BR-NUC-52):
    un tipo de registro, un evento, una tarea periódica, un consumidor, un puerto o un validador
    de texto libre (``loop.registration.missing_u04_registrations``, NFR-LAZ-14;
    TASK-317 registra el primer consumidor). ``missing`` son pares (clase, nombre), constantes
    del código; el proceso no arranca."""

    KINDS: ClassVar[frozenset[str]] = frozenset(
        {"record_type", "event_type", "periodic_task", "consumer", "free_text_validator", "port"}
    )

    def __init__(self, missing: Sequence[tuple[str, str]]) -> None:
        if not missing or any(kind not in self.KINDS for kind, _ in missing):
            raise ValueError("RegistrationIncomplete necesita pares (clase, nombre) conocidos")
        self.missing = tuple(sorted(missing))
        names = ", ".join(f"{kind} «{name}»" for kind, name in self.missing)
        super().__init__(f"faltan registros obligatorios de la composición: {names}")


def report_invalid(error: BaseException, stream: TextIO | None = None) -> bool:
    """Escribe en la salida de errores la línea ``{"error": "config_invalid", "variable": …}``.

    Los registros estructurados solo llevan mensajes constantes y valores de listas cerradas
    cortas (``shared.observability``), así que no pueden nombrar una variable larga: esta línea
    es la que la nombra, como ``vigia-admin`` con su ``config_invalid``. Solo sale el nombre de una
    variable conocida y el motivo fijo del código; nunca un valor. Con ``RegistrationIncomplete``,
    la línea ``{"error": "registration_missing", "missing": [{"kind", "name"}…]}`` nombra lo que
    falta (nombres del código, nunca datos). ``False`` si ``error`` no es ninguna de las dos.
    """
    target = stream if stream is not None else sys.stderr
    if isinstance(error, RegistrationIncomplete):
        missing = [{"kind": kind, "name": name} for kind, name in error.missing]
        line: dict[str, object] = {"error": "registration_missing", "missing": missing}
        target.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
        target.flush()
        return True
    if not isinstance(error, RuntimeConfigInvalid):
        return False
    variable = error.variable if error.variable in KNOWN_VARIABLES else "?"
    line = {"error": error.code, "variable": variable, "mensaje": str(error)}
    target.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
    target.flush()
    return True


# --- Lectores ------------------------------------------------------------------------------------


def _text(pattern: re.Pattern[str]) -> Callable[[str], object]:
    def parse(value: str) -> object:
        if pattern.fullmatch(value) is None:
            raise ValueError
        return value

    return parse


def _integer(minimum: int, maximum: int) -> Callable[[str], object]:
    def parse(value: str) -> object:
        if _DIGITS.fullmatch(value) is None:
            raise ValueError
        number = int(value)
        if not minimum <= number <= maximum:
            raise ValueError
        return number

    return parse


def _flag(value: str) -> object:
    """``0`` o ``1``; cualquier otro texto no vale (ni ``true`` ni ``yes``)."""
    if _FLAG.fullmatch(value) is None:
        raise ValueError
    return value == "1"


def _organization(value: str) -> object:
    if _UUID.fullmatch(value) is None:
        raise ValueError
    return uuid.UUID(value)


def _sslmode(value: str) -> object:
    return SslMode(value)


def _bulkheads(value: str) -> object:
    """``notification_engine=4,export_worker=1``: sin repetidos ni entradas vacías."""
    sizes: dict[str, int] = {}
    for entry in value.split(","):
        match = _BULKHEAD_ENTRY.fullmatch(entry)
        if match is None or match.group(1) in sizes:
            raise ValueError
        sizes[match.group(1)] = int(match.group(2))
    return sizes


@dataclass(frozen=True, slots=True)
class _Variable:
    field: str
    name: str
    parse: Callable[[str], object]
    required: bool = False


VARIABLES: Final[tuple[_Variable, ...]] = (
    _Variable("environment", "VIGIA_ENVIRONMENT", _text(_ENVIRONMENT), required=True),
    _Variable("aws_region", "AWS_REGION", _text(_REGION), required=True),
    _Variable("aws_endpoint_url", "VIGIA_AWS_ENDPOINT_URL", _text(_ENDPOINT)),
    _Variable("provider_organization_id", "VIGIA_PROVIDER_ORGANIZATION_ID", _organization),
    _Variable("db_app_secret", "VIGIA_DB_APP_SECRET", _text(_SECRET_NAME), required=True),
    _Variable("db_sslmode", "PGSSLMODE", _sslmode),
    _Variable("db_ssl_root_cert", "PGSSLROOTCERT", _text(_PATH)),
    _Variable(
        "signing_secret_prefix",
        "VIGIA_SIGNING_SECRET_PREFIX",
        _text(_SIGNING_PREFIX),
        required=True,
    ),
    _Variable("secrets_key_arn", "VIGIA_SECRETS_KEY_ARN", _text(_KMS_KEY_ID), required=True),
    _Variable("node_ca_key_arn", "VIGIA_NODE_CA_KEY_ARN", _text(_KMS_KEY_ID)),
    _Variable("node_ca_backend", "VIGIA_NODE_CA_BACKEND", _text(_NODE_CA_BACKEND)),
    _Variable("node_ca_key_file", "VIGIA_NODE_CA_KEY_FILE", _text(_PATH)),
    _Variable("evidence_bucket", "VIGIA_EVIDENCE_BUCKET", _text(_BUCKET)),
    _Variable("archive_bucket", "VIGIA_ARCHIVE_BUCKET", _text(_BUCKET)),
    _Variable("edge_bucket", "VIGIA_EDGE_BUCKET", _text(_BUCKET)),
    _Variable("crl_key", "VIGIA_CRL_KEY", _text(_OBJECT_KEY)),
    _Variable("node_trust_store_arn", "VIGIA_NODE_TRUST_STORE_ARN", _text(_ARN)),
    _Variable("breach_list_path", "VIGIA_BREACH_LIST_PATH", _text(_PATH)),
    _Variable("db_pool_node", "VIGIA_DB_POOL_NODE", _integer(1, 100)),
    _Variable("db_pool_person", "VIGIA_DB_POOL_PERSON", _integer(1, 100)),
    _Variable("db_max_overflow", "VIGIA_DB_MAX_OVERFLOW", _integer(0, 0)),
    _Variable("db_pool_timeout_seconds", "VIGIA_DB_POOL_TIMEOUT_SECONDS", _integer(1, 60)),
    _Variable("db_statement_timeout_ms", "VIGIA_DB_STATEMENT_TIMEOUT_MS", _integer(100, 600_000)),
    _Variable("threadpool_size", "VIGIA_THREADPOOL_SIZE", _integer(1, 64)),
    _Variable("bulkhead_node", "VIGIA_BULKHEAD_NODE", _integer(1, 1_000)),
    _Variable("bulkhead_person", "VIGIA_BULKHEAD_PERSON", _integer(1, 1_000)),
    _Variable("uvicorn_workers", "VIGIA_UVICORN_WORKERS", _integer(1, 16)),
    _Variable("documents_prefix", "VIGIA_DOCUMENTS_PREFIX", _text(_DOCUMENTS_PREFIX)),
    _Variable("documents_max_bytes", "VIGIA_DOCUMENTS_MAX_BYTES", _integer(1, 20_971_520)),
    _Variable("nodes_base_url", "VIGIA_NODES_BASE_URL", _text(_NODES_BASE_URL)),
    _Variable(
        "enrollment_source_key_secret",
        "VIGIA_ENROLLMENT_SOURCE_KEY_SECRET",
        _text(_SECRET_ID),
    ),
    _Variable("assistant_api_host", "VIGIA_ASSISTANT_API_HOST", _text(EGRESS_HOST)),
    _Variable("email_api_host", "VIGIA_EMAIL_API_HOST", _text(EGRESS_HOST)),
    _Variable("loop_bulkheads", "VIGIA_LOOP_BULKHEADS", _bulkheads),
    _Variable("email_events_queue_url", "VIGIA_EMAIL_EVENTS_QUEUE_URL", _text(_QUEUE_URL)),
    _Variable("email_sender_domain", "VIGIA_EMAIL_SENDER_DOMAIN", _text(EGRESS_HOST)),
    _Variable("assistant_model", "VIGIA_ASSISTANT_MODEL", _text(_ASSISTANT_MODEL)),
    _Variable(
        "episode_photo_retention_days", "VIGIA_EPISODE_PHOTO_RETENTION_DAYS", _integer(1, 90)
    ),
    _Variable(
        "finding_photo_retention_days", "VIGIA_FINDING_PHOTO_RETENTION_DAYS", _integer(0, 1825)
    ),
    _Variable("store_relay", "VIGIA_STORE_RELAY", _flag),
    _Variable("store_relay_secret", "VIGIA_STORE_RELAY_SECRET", _text(_SECRET_ID)),
)
"""Cada campo de ``RuntimeConfig`` con su variable y su lector."""

_VARIABLE_OF: Final = {variable.field: variable.name for variable in VARIABLES}
KNOWN_VARIABLES: Final = frozenset(
    {*_VARIABLE_OF.values(), "VIGIA_PUBLIC_ORIGIN", "VIGIA_EVIDENCE_BUCKET", "VIGIA_ARCHIVE_BUCKET"}
)
"""Las variables que ``RuntimeConfigInvalid`` puede nombrar (lista cerrada)."""


class RuntimeConfig(BaseModel):
    """Configuración común de ``vigia-api``, ``vigia-worker`` y ``vigia-admin``."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    environment: str
    aws_region: str
    aws_endpoint_url: str | None = None
    provider_organization_id: uuid.UUID | None = None
    db_app_secret: str
    """Nombre del secreto ``vigia/<despliegue>/db/app``; nunca su valor."""
    db_sslmode: SslMode = SslMode.VERIFY_FULL
    db_ssl_root_cert: str | None = None
    signing_secret_prefix: str
    secrets_key_arn: str
    node_ca_key_arn: str | None = None
    node_ca_backend: str = NODE_CA_BACKEND_KMS
    """``file`` solo en integración: ``from_environ`` lo impide en cualquier otro entorno."""
    node_ca_key_file: str | None = None
    """El archivo ``0600`` de la clave con el backend ``file``; sin él, ese backend no arranca."""
    evidence_bucket: str | None = None
    archive_bucket: str | None = None
    edge_bucket: str | None = None
    crl_key: str | None = None
    node_trust_store_arn: str | None = None
    breach_list_path: str | None = None
    """Respaldo local de contraseñas filtradas; por defecto ``resources/pwned-top100k.txt``."""
    db_pool_node: int = 10
    db_pool_person: int = 5
    db_max_overflow: int = 0
    db_pool_timeout_seconds: int = 5
    db_statement_timeout_ms: int | None = None
    threadpool_size: int = 4
    bulkhead_node: int = 35
    bulkhead_person: int = 15
    uvicorn_workers: int = 2
    documents_prefix: str = "documents/"
    documents_max_bytes: int = 20_971_520
    nodes_base_url: str | None = None
    """``initial_configuration.endpoints.ingest_base_url`` del alta (``https://nodes.<dominio>``
    ``/api/nodes``); sin ella, el alta responde transitorio."""
    enrollment_source_key_secret: str | None = None
    """ARN o nombre del secreto con la clave estable del hash de origen del alta (≥ 32 bytes, la
    misma en todas las instancias); sin ella, el alta falla cerrada (TASK-218, TASK-219)."""
    assistant_api_host: str | None = None
    """Destino de la interfaz del proveedor del asistente (U-04, LC-LAZ-39); sin ella,
    ``api.anthropic.com``."""
    email_api_host: str | None = None
    """Destino del servicio de correo (U-04, LC-LAZ-39); sin ella,
    ``email.<AWS_REGION>.amazonaws.com``."""
    loop_bulkheads: dict[str, int] | None = None
    """Concurrencias de los mamparos de U-04 que cambian el valor del diseño (LC-LAZ-40)."""
    email_events_queue_url: str | None = None
    """URL de la cola gestionada de rebotes y quejas (``vigia-email-events-<entorno>``,
    LC-LAZ-34); sin ella, el consumidor ``email_delivery_events`` no arranca."""
    email_sender_domain: str | None = None
    """Dominio verificado del remitente (U-04, LC-LAZ-33): el correo sale de
    ``no-responder@mail.<este dominio>``; sin él, ``SesEmailSender`` no se registra y U-02 sigue
    degradando a mostrar el enlace de invitación una sola vez (BR-NUC-32)."""
    assistant_model: str | None = None
    """Modelo del asistente de causa raíz (U-04, TASK-344): ``claude-opus-5`` o
    ``claude-sonnet-5``; sin ella, ``claude-opus-5``. Bajar de modelo es decisión del dueño."""
    episode_photo_retention_days: int = 30
    """Días que vive la foto del episodio de la sombra en la plataforma (TASK-572, A-112; QF5):
    ``expires_at = received_at + días``, de 1 a 90; fuera de ese rango el proceso no arranca."""
    finding_photo_retention_days: int = 0
    """Días que vive la foto del hallazgo (``productive``; TASK-588, A-128, Q2 de M11): 0 = sin
    vencimiento automático (``expires_at`` nulo, el régimen del clip, BR-NUC-65); de 0 a 1 825;
    fuera de ese rango el proceso no arranca."""
    store_relay: bool = False
    """El relevo firmado del mismo origen de ``vigia-evidence`` (TASK-607, A-130): solo en
    ``local`` e ``integration``; ``from_environ`` lo impide en cualquier otro entorno."""
    store_relay_secret: str | None = None
    """Nombre o ARN del secreto con la clave HMAC del relevo (≥ 32 bytes); nunca su valor."""

    @model_validator(mode="after")
    def _person_reserve(self) -> Self:
        problem = reserve_problem(self.bulkhead_node, self.bulkhead_person)
        if problem is not None:
            raise ValueError(problem)
        return self

    @property
    def bulkheads(self) -> BulkheadSettings:
        """Los tamaños de los semáforos por clase de ruta (LC-GOB-20)."""
        return BulkheadSettings(node=self.bulkhead_node, person=self.bulkhead_person)

    @property
    def database_ca(self) -> str | None:
        """La autoridad del certificado de la base: ``PGSSLROOTCERT`` o la de la imagen. ``None``
        sin comprobación (solo en local), donde no se lee ningún archivo."""
        if self.db_sslmode in (SslMode.DISABLE, SslMode.REQUIRE):
            return self.db_ssl_root_cert
        return self.db_ssl_root_cert or str(DEFAULT_DATABASE_CA_PATH)

    @property
    def stores_node_clips(self) -> bool:
        """Si el despliegue guarda clips del nodo (``POST clip-uploads``; A-108).

        ``False`` con ``VIGIA_STORE_RELAY=1`` (solo ``local`` e ``integration``): LocalStack no se
        publica y el relevo solo firma la subida de adjuntos de cierre, nunca la de un clip del
        nodo, así que ninguna concesión se podría usar. En ``pilot`` y en AWS (S3 real, sin
        relevo), ``True``: el comportamiento de siempre.
        """
        return not self.store_relay

    @property
    def signing_environment(self) -> str:
        """El ``<entorno>`` de ``vigia/<entorno>/signing/`` (nombre de los secretos de firma)."""
        match = _SIGNING_PREFIX.fullmatch(self.signing_secret_prefix)
        if match is None:  # pragma: no cover - ``from_environ`` ya lo validó
            raise RuntimeConfigInvalid("VIGIA_SIGNING_SECRET_PREFIX")
        return match.group(1)

    def require(self, field: str) -> Any:
        """El valor de ``field``; ``RuntimeConfigInvalid`` con su variable si este proceso lo
        exige y no está."""
        value = getattr(self, field)
        if value is None:
            raise RuntimeConfigInvalid(_VARIABLE_OF[field], "ausente: este proceso la exige")
        return value

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> RuntimeConfig:
        """Lee y valida cada variable; la primera que falte o no valga detiene la lectura."""
        values: dict[str, object] = {}
        for variable in VARIABLES:
            raw = environ.get(variable.name)
            if raw is None or raw == "":
                if variable.required:
                    raise RuntimeConfigInvalid(variable.name, "ausente")
                continue
            try:
                values[variable.field] = variable.parse(raw)
            except ValueError:
                raise RuntimeConfigInvalid(variable.name) from None
        environment = values["environment"]
        if "aws_endpoint_url" in values and environment not in ENDPOINT_ENVIRONMENTS:
            raise RuntimeConfigInvalid(
                "VIGIA_AWS_ENDPOINT_URL", "solo se admite en los entornos local, test e integration"
            )
        if (
            environment not in UNVERIFIED_TLS_ENVIRONMENTS
            and values.get("db_sslmode", SslMode.VERIFY_FULL) is not SslMode.VERIFY_FULL
        ):
            raise RuntimeConfigInvalid(
                "PGSSLMODE", "solo verify-full fuera de los entornos local, test e integration"
            )
        if values.get("node_ca_backend") == NODE_CA_BACKEND_FILE:
            if environment not in NODE_CA_FILE_ENVIRONMENTS:
                raise NodeCaBackendForbidden()
            if "node_ca_key_file" not in values:
                raise RuntimeConfigInvalid(
                    "VIGIA_NODE_CA_KEY_FILE", "ausente: el backend file la exige"
                )
        if values.get("store_relay") is True:
            if environment not in STORE_RELAY_ENVIRONMENTS:
                raise StoreRelayForbidden()
            if "store_relay_secret" not in values:
                raise RuntimeConfigInvalid(
                    "VIGIA_STORE_RELAY_SECRET", "ausente: el relevo la exige"
                )
        fields = cls.model_fields
        node = values.get("bulkhead_node", fields["bulkhead_node"].default)
        person = values.get("bulkhead_person", fields["bulkhead_person"].default)
        if isinstance(node, int) and isinstance(person, int) and reserve_problem(node, person):
            raise RuntimeConfigInvalid(
                PERSON_VARIABLE,
                f"deja a las personas menos del {PERSON_RESERVE_PERCENT} % de los puestos del "
                "mamparo (NFR-GOB-19)",
            )
        try:
            return cls.model_validate(values)
        except ValidationError as error:
            # El mensaje de Pydantic repetiría el valor: solo se conserva qué campo falló.
            location = error.errors()[0]["loc"]
            field = str(location[0]) if location else "?"
            raise RuntimeConfigInvalid(_VARIABLE_OF.get(field, field)) from None
