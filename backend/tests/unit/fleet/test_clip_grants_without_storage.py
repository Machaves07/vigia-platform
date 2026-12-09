"""Sin almacén de clips, la concesión de subida se rechaza de forma definitiva (A-108).

La plataforma de integración (y el productivo local, con la misma composición) sirve
``vigia-evidence`` por el relevo firmado (``VIGIA_STORE_RELAY=1``), que nunca firma la subida de
un clip del nodo. ``POST clip-uploads`` respondía ``storage_unavailable`` (503, transitorio): el
nodo reintentaba sin fin, cada 503 sumaba al cortacircuitos y su cola FIFO quedaba trabada detrás
de los registros con clip. Ahora:

- ``RuntimeConfig.stores_node_clips`` es ``False`` solo con el relevo (``local`` e
  ``integration``); sin relevo (``pilot`` y AWS, S3 real) todo sigue igual;
- ``ClipGrantService`` sin almacén: tras la zona, ``ClipStorageAbsent`` sin tocar el almacén, la
  base ni la métrica de concesiones;
- la ruta responde ``schema_invalid`` 422 **permanente** con ``field = clip_id``;
- **contrato**: el cliente de ``vigia_contracts`` v1.7.0 que usa el nodo (lector estricto del
  rechazo, ``classify``, ``SendPlanner.on_result``, ``CircuitBreaker`` y ``TRANSIENT_CODES``) lo
  lee como permanente, con ``dead_letter_code``, sin reintento y sin abrir el circuito; el 503 de
  antes, como transitorio que lo abre.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import random
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from vigia_contracts.client.core import (
    CircuitBreaker,
    FailureCause,
    Feedback,
    OutcomeKind,
    RequestGrant,
    Response,
    SendPlanner,
)
from vigia_contracts.models import api
from vigia_contracts.models.api import parse_response_clip_upload_grant, parse_response_rejection
from vigia_contracts.models.enumerations import CircuitState, RejectionCode
from vigia_contracts.outbox import TRANSIENT_CODES

from tests.factories import uuid7
from tests.node_api_support import (
    NodeWorld,
    Probe,
    node_app,
    node_gate,
    node_world,
    scope_contexts,
    zone_of,
)
from tests.runtime_support import runtime_environ
from tests.writer_support import unit_context
from vigia_platform.fleet.adapters.s3.clip_storage import ClipObjectStore
from vigia_platform.fleet.application.clip_grants import (
    ClipGrantService,
    ClipStorageAbsent,
    ZoneNotAssigned,
)
from vigia_platform.fleet.domain.clip_upload_grant import ClipUploadGrant
from vigia_platform.identity.authz.context import NodeScope
from vigia_platform.node_api.routes.clip_uploads import (
    NO_CLIP_STORAGE_MESSAGE,
    clip_upload_operation,
)
from vigia_platform.shared.api.declarations import NodeRoute
from vigia_platform.shared.context import ActorKind, ActorUnit
from vigia_platform.shared.runtime.config import RuntimeConfig
from vigia_platform.shared.runtime.units import (
    UnitServices,
    clip_grant_service,
    stores_node_clips,
)
from vigia_platform.shared.storage import ObjectHead, PresignedRequest, StorageUnavailable

DATA = b"clip sintetico difuminado" * 40
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


# --- Dobles ---------------------------------------------------------------------------------------


class Untouchable:
    """Almacén, base, repositorio o métricas que no se deben tocar: cualquier uso falla."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        raise AssertionError(f"doble intocable: se usó {name}")


class RelayLikeStorage:
    """El relevo de ``integration``: consulta metadatos, pero nunca firma un ``PUT`` de clip."""

    async def head_object(self, key: str) -> ObjectHead | None:
        return None

    async def presign_put(self, *_: Any, **__: Any) -> PresignedRequest:
        raise StorageUnavailable("presign_put")


class HttpsStorage:
    """Un S3 real (``pilot``): firma la URL de un solo ``PUT`` con las cabeceras exactas."""

    async def head_object(self, key: str) -> ObjectHead | None:
        return None

    async def presign_put(
        self,
        key: str,
        content_type: str,
        checksum_sha256: str,
        required_headers: Mapping[str, str],
        ttl: timedelta = timedelta(minutes=15),
    ) -> PresignedRequest:
        url = f"https://almacen.vigia.test/{key}?firma=sintetica"
        headers = {
            "content-type": content_type,
            "x-amz-checksum-sha256": base64.b64encode(bytes.fromhex(checksum_sha256)).decode(),
            **dict(required_headers),
        }
        return PresignedRequest("PUT", url, headers, NOW + ttl)


@dataclass
class MemoryGrants:
    rows: dict[uuid.UUID, ClipUploadGrant] = field(default_factory=dict)

    async def grant(self, context: Any, clip_id: uuid.UUID) -> ClipUploadGrant | None:
        return self.rows.get(clip_id)

    async def insert(self, transaction: Any, grant: ClipUploadGrant) -> bool:
        self.rows[grant.clip_id] = grant
        return True

    async def reissue(self, transaction: Any, grant: ClipUploadGrant, previous: datetime) -> bool:
        raise AssertionError("ninguna prueba reemite")


class MemoryDatabase:
    @contextlib.asynccontextmanager
    async def transaction(self, context: Any) -> AsyncIterator[object]:
        yield object()


def _service(
    clock: Any, *, storage: Any, stores_clips: bool | None = None, grants: Any = None
) -> ClipGrantService:
    extra: dict[str, Any] = {} if stores_clips is None else {"stores_clips": stores_clips}
    return ClipGrantService(
        database=cast(Any, MemoryDatabase() if grants is not None else Untouchable()),
        store=ClipObjectStore(storage),
        clock=clock,
        metrics=cast(Any, Untouchable()) if grants is None else None,
        grants=grants if grants is not None else cast(Any, Untouchable()),
        **extra,
    )


def _body(zone_id: uuid.UUID, purpose: str = "evidence") -> dict[str, Any]:
    return {
        "clip_id": str(uuid7()),
        "camera_id": str(uuid.uuid4()),
        "zone_id": str(zone_id),
        "media_kind": "video",
        "content_type": "video/mp4",
        "sha256": hashlib.sha256(DATA).hexdigest(),
        "size_bytes": len(DATA),
        "duration_ms": 10_000,
        "purpose": purpose,
    }


def _scope(zone_id: uuid.UUID) -> NodeScope:
    return NodeScope(
        context=unit_context(uuid.uuid4(), ActorUnit.U03, kind=ActorKind.SYSTEM, role=None),
        node_id=uuid.uuid4(),
        plant_id=uuid.uuid4(),
        zone_ids=frozenset({zone_id}),
        certificate_serial="ab",
        credential_status="active",
    )


def _post(nodes: NodeWorld, service: ClipGrantService, body: Mapping[str, Any]) -> Any:
    clock = nodes.world.clock
    gate = node_gate(
        contexts=scope_contexts(clock),
        store=nodes.store,
        clock=clock,
        probe=Probe(),
        operations={NodeRoute.CLIP_UPLOAD: clip_upload_operation(service)},
    )
    app = node_app(nodes.world, gate, routes=(NodeRoute.CLIP_UPLOAD,))
    with TestClient(app) as client:
        return client.post(NodeRoute.CLIP_UPLOAD.path, json=body, headers=nodes.headers(nodes.a))


def _node_reads(response: Any) -> Feedback:
    """Lo que hace el nodo con la respuesta: el planificador del cliente de ``vigia_contracts``
    (``EmissionControl.observe`` → ``SendPlanner.on_result``) con un cortacircuitos de umbral 1,
    para que un solo fallo que cuente lo abra."""
    planner = SendPlanner(random.Random(7), breaker=CircuitBreaker(threshold=1))  # noqa: S311
    action = RequestGrant("registro-sintetico", "clip-sintetico")
    return planner.on_result(action, Response(response.status_code, response.content), NOW)


@pytest.fixture
def nodes() -> NodeWorld:
    return node_world(routes=(NodeRoute.CLIP_UPLOAD,))


# --- Configuración --------------------------------------------------------------------------------


def _pilot() -> RuntimeConfig:
    return RuntimeConfig.from_environ(runtime_environ())


def _relay() -> RuntimeConfig:
    return RuntimeConfig.from_environ(
        runtime_environ(
            VIGIA_ENVIRONMENT="integration",
            VIGIA_STORE_RELAY="1",
            VIGIA_STORE_RELAY_SECRET="vigia/integration/store-relay/key",  # noqa: S106 - nombre
        )
    )


def test_only_the_store_relay_means_there_is_no_clip_storage() -> None:
    pilot, relay = _pilot(), _relay()
    assert pilot.store_relay is False and pilot.stores_node_clips is True
    assert relay.stores_node_clips is False
    # La raíz de composición: sin configuración (pruebas), el diseño de siempre.
    assert stores_node_clips(None) is True
    assert stores_node_clips(pilot) is True
    assert stores_node_clips(relay) is False


def test_the_composition_root_wires_the_refusal_only_with_the_store_relay(
    nodes: NodeWorld,
) -> None:
    zone = uuid.uuid4()
    request = api.parse_clip_upload_request(json.dumps(_body(zone)).encode())

    def service(config: RuntimeConfig) -> ClipGrantService:
        services = SimpleNamespace(
            database=Untouchable(), clock=nodes.world.clock, metrics=Untouchable(), config=config
        )
        return clip_grant_service(cast(UnitServices, services), ClipObjectStore(Untouchable()))

    with pytest.raises(ClipStorageAbsent):
        asyncio.run(service(_relay()).issue(_scope(zone), request))
    # Con almacén (pilot), la concesión de siempre: va a la base (aquí, el doble intocable).
    with pytest.raises(AssertionError, match="doble intocable"):
        asyncio.run(service(_pilot()).issue(_scope(zone), request))


# --- Servicio -------------------------------------------------------------------------------------


def test_without_storage_the_service_refuses_without_touching_store_database_or_metrics(
    nodes: NodeWorld,
) -> None:
    zone = uuid.uuid4()
    request = api.parse_clip_upload_request(json.dumps(_body(zone)).encode())
    service = _service(nodes.world.clock, storage=Untouchable(), stores_clips=False)
    with pytest.raises(ClipStorageAbsent):
        asyncio.run(service.issue(_scope(zone), request))


def test_the_zone_scope_still_wins_over_the_missing_storage(nodes: NodeWorld) -> None:
    zone = uuid.uuid4()
    request = api.parse_clip_upload_request(json.dumps(_body(zone)).encode())
    service = _service(nodes.world.clock, storage=Untouchable(), stores_clips=False)
    with pytest.raises(ZoneNotAssigned):
        asyncio.run(service.issue(_scope(uuid.uuid4()), request))


def test_by_default_the_service_has_storage_and_issues_the_grant(nodes: NodeWorld) -> None:
    zone = uuid.uuid4()
    request = api.parse_clip_upload_request(json.dumps(_body(zone)).encode())
    grants = MemoryGrants()
    service = _service(nodes.world.clock, storage=HttpsStorage(), grants=grants)
    issued = asyncio.run(service.issue(_scope(zone), request))
    assert issued.grant.status.value == "issued"
    assert list(grants.rows) == [issued.grant.clip_id]


# --- Ruta y lectura del nodo (contrato) -----------------------------------------------------------


@pytest.mark.parametrize("purpose", ["evidence", "verification"])
def test_without_storage_the_route_answers_a_permanent_schema_invalid_on_clip_id(
    nodes: NodeWorld, purpose: str
) -> None:
    service = _service(nodes.world.clock, storage=Untouchable(), stores_clips=False)
    response = _post(nodes, service, _body(zone_of(nodes.a), purpose))
    assert response.status_code == 422
    # El lector estricto que usa ``ClassEmitter._failure`` del nodo.
    rejection = parse_response_rejection(response.content)
    assert rejection.code is RejectionCode.SCHEMA_INVALID
    assert rejection.retryable is False and rejection.retry_after_seconds is None
    assert rejection.field == "clip_id"
    assert rejection.message_es == NO_CLIP_STORAGE_MESSAGE
    assert rejection.code not in TRANSIENT_CODES


def test_the_node_client_reads_it_as_permanent_dead_letter_without_retry_or_breaker(
    nodes: NodeWorld,
) -> None:
    service = _service(nodes.world.clock, storage=Untouchable(), stores_clips=False)
    feedback = _node_reads(_post(nodes, service, _body(zone_of(nodes.a))))
    assert feedback.outcome.kind is OutcomeKind.PERMANENT
    assert feedback.outcome.code is RejectionCode.SCHEMA_INVALID
    assert feedback.outcome.counts_for_breaker is False
    assert feedback.dead_letter_code is RejectionCode.SCHEMA_INVALID
    assert feedback.retry_at is None
    assert feedback.circuit_state is CircuitState.CLOSED


def test_with_storage_the_relay_refusal_stays_the_transient_503_that_opens_the_breaker(
    nodes: NodeWorld,
) -> None:
    # Lo de antes, y lo de pilot si su almacén falla: transitorio, el nodo reintenta.
    service = _service(nodes.world.clock, storage=RelayLikeStorage(), grants=MemoryGrants())
    response = _post(nodes, service, _body(zone_of(nodes.a)))
    assert response.status_code == 503
    rejection = parse_response_rejection(response.content)
    assert rejection.code is RejectionCode.STORAGE_UNAVAILABLE and rejection.retryable is True
    feedback = _node_reads(response)
    assert feedback.outcome.kind is OutcomeKind.TRANSIENT
    assert feedback.outcome.cause is FailureCause.UNAVAILABLE
    assert feedback.dead_letter_code is None and feedback.retry_at is not None
    assert feedback.circuit_state is CircuitState.OPEN


def test_with_storage_the_route_still_issues_the_grant(nodes: NodeWorld) -> None:
    service = _service(nodes.world.clock, storage=HttpsStorage(), grants=MemoryGrants())
    body = _body(zone_of(nodes.a))
    response = _post(nodes, service, body)
    assert response.status_code == 200, response.content
    grant = parse_response_clip_upload_grant(response.content).to_json_value()
    assert grant["clip_id"] == body["clip_id"] and grant["method"] == "PUT"
    assert _node_reads(response).outcome.kind is OutcomeKind.SUCCESS
