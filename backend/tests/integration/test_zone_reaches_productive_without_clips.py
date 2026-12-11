"""Una zona llega a ``productive`` sin un clip, con la composición del productivo local (A-133).

La raíz de composición de producción (``compose_api_runtime`` con todas las unidades) en las
condiciones del PC servidor: ``VIGIA_ENVIRONMENT=integration``, ``VIGIA_STORE_RELAY=1`` (sin almacén
de clips del nodo, A-108) y un nodo que solo manda fotos de episodio y reporta su reloj **sin
sincronizar** (O-74). Todo va por HTTP, como lo harían la consola y el nodo (con mTLS); el catálogo
es el de POPE-FOSO (una cámara). Solo las personas y la concesión se siembran por SQL, como en el
resto de las pruebas.

1. ``test_a_zone_reaches_productive_with_only_episode_photos``: admisión, catálogo, nodo, compuerta
   de montaje, política de planta con documento, política de firmantes, walk-test (pasos, pases y
   prueba de oclusión **verificada** con los eventos del nodo), cierre del acta, acuerdo con tres
   confirmaciones y aprobación → ``productive``. Antes, las guardas de latencia y de difuminado
   rechazan el cierre mientras no hay fotos bastantes.
2. **Bloqueos conocidos** de esa composición. Cada comprobación marcada BLOQUEO fija lo que pasa
   hoy: cuando se arregle se pondrá en rojo y habrá que retirarla (y, con la primera, el puente de
   ``_document``).

Solo datos sintéticos: el JPEG es el de ``tests.episode_photo_support``, sin imágenes reales.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import secrets
import ssl
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from vigia_contracts.models import api as contract_api
from vigia_contracts.versioning import CONTRACT_VERSION

from tests.conformance.mtls_proxy import mtls_proxy, server_tls
from tests.conformance.platform_target import (
    WALL,
    InProcessApi,
    PlatformStack,
    Provisioner,
    in_process_api,
    platform_stack,
)
from tests.episode_photo_support import image, jpeg, submission
from tests.factories import uuid7
from tests.integration.conftest import LocalStackEndpoint, PostgresEndpoint
from tests.resilience.harness import free_port
from tools import seed_pope
from vigia_platform.catalog.adapters.http import CATALOG_STATE_KEY, CatalogHttp
from vigia_platform.catalog.adapters.s3.documents import DocumentObjectStore
from vigia_platform.catalog.application.documents import DocumentService
from vigia_platform.catalog.domain.commissioning_record import (
    BLUR_PHOTO_SAMPLE,
    MIN_LATENCY_REPETITIONS,
)
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME
from vigia_platform.shared.context import Role
from vigia_platform.shared.runtime.config import RuntimeConfig
from vigia_platform.shared.runtime.core import s3_storage
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

APPROVED_BLUR: Final = "vigia-anonymized-v3"
"""La del nodo ``c562934`` (``capture/blur/frame.py``)."""
OFFSET_MS: Final = -4_200
"""Desfase del nodo sin sincronizar: del orden de los medidos en la sombra (O-74)."""


def node_now() -> dt.datetime:
    """La hora que cree el nodo."""
    return WALL.now() + dt.timedelta(milliseconds=OFFSET_MS)


PNG: Final = "image/png"
SIGNERS: Final = (Role.COORDINATOR_SST, Role.PLANT_MANAGER, Role.COPASST)


# --- La plataforma del productivo local ----------------------------------------------------------


@dataclass
class LocalProductive:
    """La API con el relevo, el balanceador ``nodes.`` con mTLS y la zona que se comisiona."""

    stack: PlatformStack
    api: InProcessApi
    nodes_url: str
    ca: Path
    plant: str
    zone: str
    node: str
    catalog: dict[str, Any]
    administrator: httpx.Client
    installer: httpx.Client
    installer_id: uuid.UUID
    signers: dict[Role, tuple[uuid.UUID, httpx.Client]]
    edge: httpx.Client
    organization: uuid.UUID
    installer_session: Any
    provisioner: Provisioner
    concession: uuid.UUID

    @property
    def camera(self) -> str:
        return str(self.catalog["cameras"][0]["camera_id"])

    def ok(self, response: httpx.Response, status: int = 200) -> dict[str, Any]:
        assert response.status_code == status, response.text
        body: dict[str, Any] = response.json()
        return body

    def rejected(self, response: httpx.Response) -> str:
        assert response.is_error, response.text
        return str(response.json().get("detail_code"))

    def scope(self) -> dict[str, str]:
        return {
            "contract_version": str(CONTRACT_VERSION),
            "organization_id": str(self.organization),
            "plant_id": self.plant,
            "zone_id": self.zone,
            "node_id": self.node,
        }

    # --- El nodo -------------------------------------------------------------------------------

    def send(self, path: str, document: dict[str, Any], key: str) -> None:
        while True:
            headers = {"Idempotency-Key": str(document[key])}
            response = self.edge.post(path, json=document, headers=headers)
            if response.status_code != 429:
                break
            # El límite de peticiones del nodo: se reintenta cuando lo dice, como el nodo real.
            time.sleep(float(response.json()["retry_after_seconds"]))
        assert response.is_success, response.text
        assert response.json()["status"] == "accepted", response.text

    def photo(self, version: str = APPROVED_BLUR) -> None:
        """Un episodio nuevo con su foto, con la marca y la versión que pone el nodo real."""
        standard = self.catalog["standards"][0]
        self.send(
            "/api/nodes/episode-photos",
            submission(
                organization_id=self.organization,
                plant_id=uuid.UUID(self.plant),
                zone_id=uuid.UUID(self.zone),
                node_id=uuid.UUID(self.node),
                standard_id=uuid.UUID(standard["standard_id"]),
                standard_version=standard["version"],
                camera_id=uuid.UUID(self.camera),
                started=node_now() - dt.timedelta(seconds=10),
                photo=image(jpeg(), blur_params_version=version),
                synchronized=False,
                offset_ms=OFFSET_MS,
            ),
            "photo_id",
        )

    def covered(self, subject: dict[str, str], state: str) -> None:
        """El evento que abre el nodo al tapar la cámara (uno de cámara y otro de zona)."""
        now = node_now()
        document = {
            "event_id": str(uuid7()),
            **self.scope(),
            "subject": subject,
            "started_at": format_timestamp(now),
            "node_time": {
                "started_at": format_timestamp(now),
                "ended_at": format_timestamp(now),
                "clock": {"synchronized": False, "offset_ms": OFFSET_MS, "source": "none"},
            },
            "evidence": [],
            "software_version": "1.7.0",
            "phase": "opened",
            "state": state,
            "causes": ["obstruction"],
        }
        contract_api.parse_observability_event_submission(json.dumps(document).encode())
        self.send("/api/nodes/observability-events", document, "event_id")


def _client(base_url: str, cookie: str, **headers: str) -> httpx.Client:
    return httpx.Client(
        base_url=base_url,
        timeout=60.0,
        headers={
            "Cookie": f"{SESSION_COOKIE_NAME}={cookie}",
            "Sec-Fetch-Site": "same-origin",
            **headers,
        },
    )


def _document(local: LocalProductive, kind: str) -> dict[str, Any]:
    """Un documento firmado ya subido, citado como ``document_ref``.

    **Puente de la prueba** (bloqueo conocido, ``test_the_relay_does_not_sign_documents``): con el
    relevo, ``POST /documents`` no puede firmar la subida. Para comprobar el **resto** del camino,
    la concesión la da el mismo ``DocumentService`` de la composición con la firma S3 normal (la de
    AWS). No hay nada parecido en la plataforma.
    """
    catalog: CatalogHttp = local.api.state(CATALOG_STATE_KEY)
    service = catalog.documents
    assert service is not None
    plain = {**local.stack.environ, "VIGIA_STORE_RELAY": "0"}
    config = RuntimeConfig.from_environ(plain)
    bridge = DocumentService(
        database=service._database,
        audit=service._audit,
        authorizer=service._authorizer,
        store=DocumentObjectStore(s3_storage(config, config.evidence_bucket, WALL)),
        clock=WALL,
    )
    content = seed_pope.synthetic_capture()

    async def issue() -> Any:
        context = await local.provisioner._context(local.installer_session, local.concession)
        return await bridge.issue(
            context,
            plant_id=uuid.UUID(local.plant),
            kind=kind,
            content_type=PNG,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
        )

    issued = local.api.call(issue())
    tls = ssl.create_default_context(cafile=str(local.ca))
    with httpx.Client(verify=tls, timeout=60.0) as uploads:
        put = uploads.put(issued.upload.url, headers=dict(issued.upload.headers), content=content)
    assert put.is_success, put.text
    reference: dict[str, Any] = issued.grant.ref.to_json()
    return reference


@pytest.fixture(scope="module")
def local(
    postgres_endpoint: PostgresEndpoint,
    localstack_endpoint: LocalStackEndpoint,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[LocalProductive]:
    directory = tmp_path_factory.mktemp("productivo-local")
    tls = server_tls(directory, WALL.now())
    secret = f"vigia/a133-{secrets.token_hex(4)}/store-relay"
    manager = localstack_endpoint.aws_client("secretsmanager")
    manager.create_secret(Name=secret, SecretBinary=secrets.token_bytes(32))
    with (
        mtls_proxy("aws", [localstack_endpoint.url], tls, preserve_host=True) as aws,
        platform_stack(
            postgres_endpoint,
            localstack_endpoint,
            directory,
            aws_url=aws.url,
            ca_bundle=tls.ca_file,
        ) as stack,
    ):
        stack.environ.update(
            {
                "VIGIA_ENVIRONMENT": "integration",
                "VIGIA_STORE_RELAY": "1",
                "VIGIA_STORE_RELAY_SECRET": secret,
            }
        )
        node_ca = directory / "vigia-node-ca.crt"
        node_ca.write_bytes(stack.node_ca_root())
        with (
            in_process_api(stack.environ, free_port(), log_file=directory / "api.log") as api,
            mtls_proxy("nodes", [api.url], tls, client_ca=node_ca) as nodes,
        ):
            yield from _commissioned(stack, api, nodes.url, tls.ca_file, directory)
    manager.delete_secret(SecretId=secret, ForceDeleteWithoutRecovery=True)


def _commissioned(
    stack: PlatformStack, api: InProcessApi, nodes_url: str, ca: Path, directory: Path
) -> Iterator[LocalProductive]:
    """Planta, zona con el catálogo de POPE-FOSO y nodo dado de alta; las compuertas, pendientes."""
    provisioner = Provisioner(stack, api, api.url, ca, directory)
    site = provisioner._site(())
    (installer_row,) = stack.fetch(
        "SELECT provider_user_id FROM identity.provider_concession WHERE concession_id = $1",
        site.concession_id,
    )
    signers: dict[Role, tuple[uuid.UUID, httpx.Client]] = {}
    for role in SIGNERS:
        user, rows = provisioner._user(site.organization_id, role)
        cookie, row = provisioner._session(site.organization_id, user)
        stack.admin([*rows, row])
        signers[role] = (user, _client(api.url, cookie.value))
    administrator = _client(api.url, site.administrator.value)
    installer = _client(
        api.url, site.installer.value, **{"X-Vigia-Concession": str(site.concession_id)}
    )
    plant = administrator.post(
        "/plants",
        json={
            "code": "A133",
            "name": "Planta sintética del productivo local",
            "country": "CO",
            "data_region": "us-east-1",
            "timezone": "America/Bogota",
        },
    ).json()["plant_id"]
    seeder = seed_pope.PopeSeeder(administrator, installer, administrator, io.StringIO())
    seeder.admissions(plant)
    source = json.loads((seed_pope.CATALOG_DIRECTORY / "zone_catalog.pope_foso.json").read_bytes())
    zone = seeder.required(
        administrator, "POST", f"/plants/{plant}/zones", {"code": "POPE-FOSO", "name": "POPE-FOSO"}
    )["zone_id"]
    seeder.publish(zone, source)
    node = seeder.required(
        installer, "POST", f"/plants/{plant}/nodes", {"code": "NODO-A133", "zone_ids": [zone]}
    )["node_id"]
    site.plant_id, site.node_id = uuid.UUID(plant), uuid.UUID(node)
    certificate, key, _ = provisioner._enroll(site)
    tls = ssl.create_default_context(cafile=str(ca))
    tls.load_cert_chain(str(certificate), str(key))
    edge = httpx.Client(
        base_url=nodes_url,
        verify=tls,
        timeout=60.0,
        headers={"X-Vigia-Contract-Version": str(CONTRACT_VERSION)},
    )
    catalog = administrator.get(f"/zones/{zone}/catalog").json()["catalog"]
    try:
        yield LocalProductive(
            stack=stack,
            api=api,
            nodes_url=nodes_url,
            ca=ca,
            plant=plant,
            zone=zone,
            node=node,
            catalog=catalog,
            administrator=administrator,
            installer=installer,
            installer_id=uuid.UUID(str(installer_row["provider_user_id"])),
            signers=signers,
            edge=edge,
            organization=site.organization_id,
            installer_session=site.installer,
            provisioner=provisioner,
            concession=site.concession_id,
        )
    finally:
        for client in (administrator, installer, edge, *(c for _, c in signers.values())):
            client.close()


# --- Bloqueos conocidos del productivo local -----------------------------------------------------


@pytest.mark.parametrize(
    "kind", ["plant_policy", "blur_check_capture", "scope_record", "use_agreement"]
)
def test_the_relay_does_not_sign_documents(local: LocalProductive, kind: str) -> None:
    """BLOQUEO (A-133): el relevo solo firma subidas de adjuntos de cierre, así que ningún documento
    se puede subir: ni la política de la planta ni la captura que exige la compuerta de montaje."""
    content = seed_pope.synthetic_capture()
    response = local.installer.post(
        "/documents",
        json={
            "plant_id": local.plant,
            "kind": kind,
            "content_type": PNG,
            "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        },
    )
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "storage_unavailable"


# --- El camino entero ----------------------------------------------------------------------------


def _mounting(local: LocalProductive) -> None:
    gates = local.ok(
        local.installer.post(
            f"/zones/{local.zone}/gates/mounting/scope-record",
            json={
                "scope_text_es": "Acta de alcance sintética de la zona del productivo local.",
                "cameras": [
                    {
                        "camera_id": local.camera,
                        "framing_description_es": "Encuadre sintético, sin imágenes de planta.",
                        "reference_marker": True,
                    }
                ],
                "blur_verification": {
                    "declared": True,
                    "capture_document_ref": _document(local, "blur_check_capture"),
                },
            },
        ),
        201,
    )["gates"]
    assert gates["resulting_mode"] == "commissioning"


def _policies(local: LocalProductive) -> None:
    local.ok(
        local.installer.post(
            f"/plants/{local.plant}/policy",
            json={
                "version": 1,
                "signed_at": format_timestamp(WALL.now() - dt.timedelta(days=1)),
                "signed_by_display_name": "Gerencia sintética",
                "legal_opinion_reference": "Concepto sintético 001 de 2026",
                "criteria_summary_es": "Criterios sintéticos de la política de la planta.",
                "document_ref": _document(local, "plant_policy"),
            },
        ),
        201,
    )
    policy = local.ok(
        local.installer.put(
            f"/plants/{local.plant}/signatory-policy",
            json={"required_roles": [role.value for role in SIGNERS], "minimum": 3},
        )
    )
    assert policy["configured"] is True


def _catalog_change(local: LocalProductive) -> None:
    """La configuración de salida cambia el catálogo con la zona ya montada, como en el PC."""
    changed = local.ok(
        local.administrator.put(
            f"/zones/{local.zone}/thresholds",
            json={"review": 0.4, "publication": 0.7, "reason_es": seed_pope.REASON},
        )
    )
    local.catalog = changed["catalog"]


def _walk_test(local: LocalProductive) -> tuple[str, int]:
    """Sesión con un paso, todos los pases de la matriz y la oclusión verificada."""
    session = local.ok(
        local.installer.post(f"/zones/{local.zone}/walk-tests", json={"passes_per_cell": 3}), 201
    )
    path = f"/walk-tests/{session['session_id']}"
    step = local.ok(
        local.installer.post(
            f"{path}/steps",
            json={"step_kind": "framing", "responsible_user_id": str(local.installer_id)},
        ),
        201,
    )
    local.ok(local.installer.post(f"{path}/steps/{step['step_id']}/close", json={}))
    passes = 0
    for row in session["rows"]:
        for _ in range(row["required_passes"]):
            recorded = local.installer.post(
                f"{path}/passes", json={"row_id": row["row_id"], "result": "detected"}
            )
            local.ok(recorded, 201)
            passes += 1
    started = WALL.now()
    local.covered({"kind": "camera", "camera_id": local.camera}, "degraded")
    local.covered({"kind": "zone"}, "not_observable")
    time.sleep(0.05)
    occlusion = local.ok(
        local.installer.post(
            f"{path}/occlusion-tests",
            json={
                "camera_id": local.camera,
                "started_at": format_timestamp(started),
                "ended_at": format_timestamp(WALL.now()),
            },
        ),
        201,
    )
    assert occlusion["verification"] == "verified", occlusion
    return path, passes


def _close(local: LocalProductive, path: str, *signers: uuid.UUID) -> httpx.Response:
    return local.installer.post(
        f"{path}/close",
        json={
            "signatures": [{"user_id": str(user)} for user in signers],
            "installer_measurements": {"beacon_latency_ms_p95": 350, "baselines": []},
        },
    )


def test_a_zone_reaches_productive_with_only_episode_photos(local: LocalProductive) -> None:
    coordinator = local.signers[Role.COORDINATOR_SST][0]
    _mounting(local)
    _policies(local)
    _catalog_change(local)
    path, passes = _walk_test(local)

    # Latencia: faltan repeticiones hasta que los episodios con foto completan las cien.
    needed = MIN_LATENCY_REPETITIONS - passes
    assert needed > BLUR_PHOTO_SAMPLE
    for _ in range(needed - 1):
        local.photo()
    assert local.rejected(_close(local, path, coordinator)) == "catalog_latency_not_measured"
    # Difuminado: con una sola foto de la muestra hecha con una versión no aprobada, no cierra.
    local.photo(version="vigia-anonymized-v2")
    assert local.rejected(_close(local, path, coordinator)) == "catalog_blur_not_verified"
    for _ in range(BLUR_PHOTO_SAMPLE):
        local.photo()

    # BLOQUEO (A-133): SCR-06 firma siempre con la persona de la sesión, que es quien tiene
    # ``commissioning.run``: el instalador de la proveedora. No es firmante admisible del cliente.
    assert _close(local, path, local.installer_id, coordinator).json()["code"] == "invalid_request"

    record = local.ok(_close(local, path, coordinator))
    episodes = needed + BLUR_PHOTO_SAMPLE
    latency = record["latency"]
    assert latency["repetitions_by_source"] == {
        "walk_test_passes": passes,
        "verification_clips": 0,
        "episodes": episodes,
    }
    assert latency["repetitions_counted"] == passes + episodes
    # Las fotos no miden ningún tramo: sin clips, los de la plataforma quedan sin medir.
    assert latency["not_measured"] == ["platform_tranche", "exposure_tranche", "served_tranche"]
    blur = record["blur_verification"]
    assert (blur["source"], blur["samples"]) == ("episode_photo", BLUR_PHOTO_SAMPLE)
    assert blur["blur_params_versions"] == [APPROVED_BLUR]
    stored = f"/commissioning-records/{record['commissioning_record_id']}"
    assert local.ok(local.installer.get(stored)) == record
    document = local.installer.get(f"{stored}/document")
    assert document.status_code == 200 and document.content.startswith(b"%PDF-")

    # Acuerdo de uso: alta, una confirmación por firmante con su sesión y aprobación.
    agreement = local.ok(
        local.installer.post(
            f"/zones/{local.zone}/use-agreements",
            json={
                "signatories": [
                    {"role": role.value, "user_id": str(user)}
                    for role, (user, _) in local.signers.items()
                ]
            },
        ),
        201,
    )["agreement_id"]
    approval = f"/use-agreements/{agreement}/approval"
    assert local.rejected(local.installer.post(approval)) == "catalog_signatures_incomplete"
    for _, client in local.signers.values():
        assert client.post(f"/use-agreements/{agreement}/confirmations").is_success
    approved = local.ok(local.installer.post(approval))
    assert approved["gates"]["resulting_mode"] == "productive"

    gates = local.ok(local.installer.get(f"/zones/{local.zone}/gates"))
    assert (gates["mounting"]["status"], gates["usage"]["status"]) == ("approved", "approved")
    assert gates["resulting_mode"] == "productive"
    (counts,) = local.stack.fetch(
        "SELECT (SELECT count(*) FROM fleet.verification_clip) AS clips,"
        " (SELECT count(*) FROM fleet.clip_upload_grant) AS grants"
    )
    assert (counts["clips"], counts["grants"]) == (0, 0)
