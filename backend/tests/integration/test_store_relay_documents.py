"""Los documentos de ``POST /documents`` por el relevo del almacén (A-130; LC-GOB-05).

El productivo en un PC corre con ``VIGIA_STORE_RELAY=1``: sin esto no se puede subir la política de
la planta, la captura del montaje, el acta de alcance ni el acuerdo escaneado. Aquí la ruta real
(sesión, concesión del proveedor, RLS y auditoría sobre PostgreSQL) emite la concesión con el
``StoreRelayStorage`` sobre LocalStack y la ruta del relevo recibe el ``PUT``. El entorno es el de
``test_catalog_documents_localstack``. Solo bytes sintéticos.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

import httpx
import pytest

from tests.api_support import World
from tests.integration.conftest import LocalStackEndpoint
from tests.integration.test_catalog_documents_localstack import (
    PDF,
    PNG,
    Documents,
    _body,
    _code,
    _real_store,
    documents,
)
from tests.store_relay_support import ORIGIN, relay_app, relay_storage, same_origin, send
from vigia_platform.catalog.domain.documents import DocumentRequestInvalid
from vigia_platform.catalog.domain.enums import DocumentKind
from vigia_platform.shared.storage import sha256_b64
from vigia_platform.shared.storage_relay import RELAY_PATH, StoreRelayStorage

__all__ = ["_real_store", "documents"]

pytestmark = pytest.mark.integration

PDF_TYPE: Final = "application/pdf"
KINDS: Final = [
    (DocumentKind.PLANT_POLICY, PDF_TYPE, PDF),
    (DocumentKind.BLUR_CHECK_CAPTURE, "image/png", PNG),
    (DocumentKind.SCOPE_RECORD, PDF_TYPE, PDF),
    (DocumentKind.USE_AGREEMENT, "image/jpeg", b"\xff\xd8\xff acuerdo escaneado sintetico"),
]


class Relayed:
    """El entorno de documentos con el relevo en lugar de la firma de S3."""

    def __init__(self, world: Documents, endpoint: LocalStackEndpoint) -> None:
        self.world = world
        clock = world.authz.sessions.clock
        self.relay: StoreRelayStorage = relay_storage(
            None, clock, settings=endpoint.storage_settings(world.bucket)
        )
        world.storage.target = self.relay
        self.app = relay_app(World(clock=clock), self.relay, environment="integration")

    def granted(self, plant: uuid.UUID, data: bytes = PDF, **changes: Any) -> tuple[Any, Any]:
        """``POST /documents`` de una instaladora de ``a``: la respuesta 201 y su contexto."""
        cookie, concession, context = self.world.installer(self.world.a)
        response = self.world.post(cookie, concession, _body(plant, data, **changes))
        assert response.status_code == 201, response.text
        return response.json(), context

    def put(self, upload: dict[str, Any], data: bytes, **headers: str) -> httpx.Response:
        signed = {**upload["required_headers"], **same_origin(), **headers}
        response: httpx.Response = self.world.run(
            send(self.app, "PUT", upload["url"], content=data, headers=signed)
        )
        return response

    def versions(self, key: str) -> list[Any]:
        listed = self.world.s3.list_object_versions(Bucket=self.world.bucket, Prefix=key)
        found: list[Any] = listed.get("Versions", [])
        return found


@pytest.fixture
def relayed(
    documents: Documents,
    localstack_endpoint: LocalStackEndpoint,
) -> Relayed:
    return Relayed(documents, localstack_endpoint)


@pytest.mark.parametrize(("kind", "content_type", "data"), KINDS, ids=[k[0].value for k in KINDS])
def test_each_document_of_the_setup_uploads_through_the_relay_and_is_used_once(
    relayed: Relayed, kind: DocumentKind, content_type: str, data: bytes
) -> None:
    world = relayed.world
    plant = world.plants(world.a)[0]
    body, context = relayed.granted(plant, data, kind=kind.value, content_type=content_type)
    upload, ref = body["upload"], body["document_ref"]
    url = httpx.URL(upload["url"])
    assert (f"{url.scheme}://{url.host}:{url.port}", url.path) == (ORIGIN, RELAY_PATH)
    assert upload["required_headers"] == {
        "content-type": content_type,
        "x-amz-checksum-sha256": sha256_b64(data),
    }
    assert relayed.put(upload, data).status_code == 200
    verified = world.verify(context, [ref], plant, (kind,))
    world.register(context, verified)
    assert world.status(uuid.UUID(body["document_id"])) == "used"
    # Repetida: la URL solo admite los mismos bytes y la concesión ya no se puede citar otra vez.
    assert relayed.put(upload, data + b"!").status_code == 400
    relayed.put(upload, data)
    stored = world.s3.get_object(Bucket=world.bucket, Key=ref["storage_key"])
    assert (stored["Body"].read(), stored["ContentType"]) == (data, content_type)
    with pytest.raises(DocumentRequestInvalid):
        world.verify(context, [ref], plant, (kind,))
    with pytest.raises(DocumentRequestInvalid):
        world.register(context, verified)


@pytest.mark.parametrize(
    ("variant", "status"),
    [("bytes", 400), ("size", 400), ("type", 403), ("sum", 403), ("expired", 403)],
)
def test_an_upload_outside_the_grant_stores_nothing(
    relayed: Relayed, variant: str, status: int
) -> None:
    world = relayed.world
    plant = world.plants(world.a)[0]
    body, context = relayed.granted(plant)
    upload, ref = body["upload"], body["document_ref"]
    other = PDF[:-1] + b"X"
    if variant == "bytes":
        response = relayed.put(upload, other)
    elif variant == "size":
        response = relayed.put(upload, PDF + b"!")
    elif variant == "type":
        response = relayed.put(upload, PDF, **{"content-type": "image/png"})
    elif variant == "sum":
        response = relayed.put(upload, other, **{"x-amz-checksum-sha256": sha256_b64(other)})
    else:
        world.authz.sessions.clock.advance(15 * 60)
        response = relayed.put(upload, PDF)
    assert response.status_code == status, response.text
    assert relayed.versions(ref["storage_key"]) == []
    with pytest.raises(DocumentRequestInvalid):
        world.verify(context, [ref], plant)


@pytest.mark.parametrize("content_type", ["text/html", "video/mp4", "image/svg+xml"])
def test_a_type_outside_the_list_gets_no_grant_and_no_url(
    relayed: Relayed, content_type: str
) -> None:
    world = relayed.world
    cookie, concession, _ = world.installer(world.a)
    before = len(world.grants(world.a.organization_id))
    response = world.post(
        cookie, concession, _body(world.plants(world.a)[0], content_type=content_type)
    )
    assert (response.status_code, _code(response)) == (400, "invalid_request")
    assert len(world.grants(world.a.organization_id)) == before


def test_another_organization_neither_gets_a_url_nor_uses_the_document(relayed: Relayed) -> None:
    world = relayed.world
    mine, theirs = world.plants(world.a)[0], world.plants(world.b)[0]
    cookie, concession, _ = world.installer(world.a)
    response = world.post(cookie, concession, _body(theirs))
    assert (response.status_code, _code(response)) == (404, "not_found")
    # La clave firmada es de la organización que la pidió, y la otra no puede citar el documento.
    body, _ = relayed.granted(mine)
    ref = body["document_ref"]
    assert ref["storage_key"].startswith(f"org/{world.a.organization_id}/plant/{mine}/documents/")
    assert relayed.put(body["upload"], PDF).status_code == 200
    _, _, other = world.installer(world.b)
    for plant in (mine, theirs):
        with pytest.raises(DocumentRequestInvalid):
            world.verify(other, [ref], plant)
    assert world.status(uuid.UUID(body["document_id"])) == "issued"
