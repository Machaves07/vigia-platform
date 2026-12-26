"""Trozos originales cifrados en ``POST /api/nodes/episode-photos`` (contrato v1.8.0) contra
PostgreSQL 16 real.

La ruta real con la operación que compone la raíz (``fleet_episode_photo_support``), como
``vigia_app``, con trozos cerrados como los cierra el nodo (``reversal_support``):

- **Trozos válidos**: la foto se acepta y sus trozos quedan en ``fleet.episode_photo_reversal``,
  como el JSON canónico de la lista tal como llegó y su suma, con el ``frame_at`` del cuadro; sin
  constancia. Un reenvío idéntico es ``accepted_duplicate`` con el mismo recibo y no duplica nada.
- **Suma mala** (``hash_mismatch``) o **llave de otro mes** (``key_month``): la foto se acepta igual
  (la visible es evidencia), **sin ningún** trozo, y queda una entrada
  ``reversal_patches_dropped`` en la auditoría con el motivo, el nodo como actor, la planta, la
  zona y la foto, y nada de los trozos.
- **Sin trozos**: como hasta ahora, sin fila de trozos ni constancia.
- **Cuerpo de 512 KB**: una foto de casi 200 KB con cuatro trozos en su tope (más de 300 KB, lo
  que admitía 1.7.x) se acepta; uno de 512 KB + 1 es ``payload_too_large`` (la prueba del límite
  exacto está en ``test_node_api_episode_photos``).
- **Reglas del modelo**: trozos en una presentación de 1.7.0 o sin imagen son ``schema_invalid`` y
  no dejan nada.

Solo datos generados (NFR-CTR-43): JPEG sintéticos y llaves RSA creadas en la prueba.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Any, Final

import httpx
import pytest
from vigia_contracts.canonical import canonicalize
from vigia_contracts.models import api

from tests.episode_photo_support import image, jpeg
from tests.fleet_episode_photo_support import PhotoStack
from tests.fleet_ingest_support import IngestSite, ingest_stack
from tests.integration.conftest import PostgresEndpoint
from tests.reversal_support import reversal_patch, with_patches

pytestmark = pytest.mark.integration

DAY: Final = dt.timedelta(days=1)
DROPPED: Final = "reversal_patches_dropped"
OLD_LIMIT: Final = 307_200
LIMIT: Final = 524_288
BOXES: Final = (
    {"x": 0, "y": 0, "width": 64, "height": 96},
    {"x": 64, "y": 0, "width": 64, "height": 96},
    {"x": 128, "y": 0, "width": 64, "height": 96},
    {"x": 192, "y": 0, "width": 64, "height": 96},
)
"""Cuatro cajas que no se solapan dentro de la imagen de 320 por 240."""
_NO_MARKER: Final = bytes(range(255))
"""Relleno de barrido sin ``0xFF``: ningún byte se lee como un marcador del JPEG."""


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[PhotoStack]:
    with ingest_stack(postgres_endpoint, "episode_photo_reversal") as built:
        photos = PhotoStack(built)
        try:
            yield photos
        finally:
            photos.run(photos.release())


def _rejection(response: httpx.Response) -> tuple[int, str | None, str | None]:
    body = response.json()
    return response.status_code, body.get("code"), body.get("field")


def _with(photo: dict[str, Any], *boxes: dict[str, int], **options: Any) -> dict[str, Any]:
    return with_patches(photo, [reversal_patch(photo, box, **options) for box in boxes])


def _photo_ids(stack: PhotoStack, site: IngestSite) -> set[str]:
    return {str(row["photo_id"]) for row in stack.rows(site.organization_id)}


def test_valid_patches_are_kept_opaque_with_the_photo(stack: PhotoStack) -> None:
    site = stack.site()
    document = _with(stack.photo(site), *BOXES[:2])
    response = stack.post(site, document)
    assert response.status_code == 200, response.text
    receipt = api.parse_receipt(response.content)
    assert receipt.status.value == "accepted"
    (row,) = stack.reversal_rows(site.organization_id)
    assert str(row["photo_id"]) == document["photo_id"]
    assert row["plant_id"] == site.plant_id
    assert row["patch_count"] == 2
    assert bytes(row["patches"]) == canonicalize(document["reversal_patches"])
    assert row["patches_sha256"] == hashlib.sha256(bytes(row["patches"])).hexdigest()
    assert row["frame_at"] == dt.datetime.fromisoformat(document["frame_at"])
    assert stack.audit_of(site.organization_id, DROPPED) == []
    # La foto visible es la misma de siempre: los trozos no tocan su fila.
    (photo,) = stack.rows(site.organization_id)
    assert photo["sha256"] == document["image"]["sha256"]
    # Reenvío idéntico: el mismo recibo y ninguna fila más.
    again = stack.post(site, document)
    assert again.status_code == 200, again.text
    duplicate = api.parse_receipt(again.content)
    assert duplicate.status.value == "accepted_duplicate"
    assert duplicate.platform_record_id == receipt.platform_record_id
    assert len(stack.reversal_rows(site.organization_id)) == 1


def _assert_dropped(
    stack: PhotoStack, site: IngestSite, document: dict[str, Any], reason: str
) -> None:
    response = stack.post(site, document)
    assert response.status_code == 200, response.text
    assert api.parse_receipt(response.content).status.value == "accepted"
    assert _photo_ids(stack, site) == {document["photo_id"]}
    assert stack.reversal_rows(site.organization_id) == []
    (entry,) = stack.audit_of(site.organization_id, DROPPED)
    assert entry == {
        "operation": DROPPED,
        "outcome": "denied",
        "actor_kind": "node",
        "scope_plant_id": site.plant_id,
        "scope_zone_id": site.zone_id,
        "resource_kind": "episode_photo",
        "resource_id": uuid.UUID(document["photo_id"]),
        "filters": {"reason": reason},
    }
    # Un reenvío idéntico es un duplicado y no deja otra constancia.
    again = stack.post(site, document)
    assert api.parse_receipt(again.content).status.value == "accepted_duplicate"
    assert len(stack.audit_of(site.organization_id, DROPPED)) == 1


def test_a_bad_sum_accepts_the_photo_without_any_patch_and_leaves_its_notice(
    stack: PhotoStack,
) -> None:
    site = stack.site()
    document = _with(stack.photo(site), *BOXES[:2])
    document["reversal_patches"][1]["ciphertext_sha256"] = "0" * 64
    api.parse_episode_photo_submission(json.dumps(document).encode())
    _assert_dropped(stack, site, document, "hash_mismatch")


def test_a_key_of_an_old_month_accepts_the_photo_without_patches(stack: PhotoStack) -> None:
    # 70 días atrás siempre es dos meses o más antes del de la recepción; el nodo guarda 90.
    site = stack.site(retention_days=90)
    document = _with(stack.photo(site, started=stack.now() - 70 * DAY), BOXES[0])
    _assert_dropped(stack, site, document, "key_month")


def test_without_patches_nothing_changes(stack: PhotoStack) -> None:
    site = stack.site()
    response = stack.post(site, stack.photo(site))
    assert response.status_code == 200, response.text
    assert stack.reversal_rows(site.organization_id) == []
    assert stack.audit_of(site.organization_id, DROPPED) == []


def test_a_photo_of_almost_200_kb_with_four_patches_at_their_limit_fits(stack: PhotoStack) -> None:
    site = stack.site()
    base = len(jpeg())
    padding = (_NO_MARKER * 1000)[: 204_000 - base]
    data = jpeg(scan=padding)
    document = stack.photo(site, photo=image(data))
    room = 32_768 - 16 - len(jpeg(64, 96, marked=False, scan=b""))
    document = _with(document, *BOXES, scan=(_NO_MARKER * 200)[:room])
    body = json.dumps(document).encode()
    assert OLD_LIMIT < len(body) <= LIMIT
    response = stack.post(site, body, headers=stack.headers(site, document))
    assert response.status_code == 200, response.text
    (row,) = stack.reversal_rows(site.organization_id)
    assert row["patch_count"] == 4
    # Uno de más de 512 KB no pasa del tamaño, y no deja nada.
    other = stack.photo(site)
    oversized = json.dumps(other).encode()
    oversized = oversized[:-1] + b" " * (LIMIT + 1 - len(oversized)) + b"}"
    refused = stack.post(site, oversized, headers=stack.headers(site, other))
    assert _rejection(refused)[:2] == (413, "payload_too_large")
    assert _photo_ids(stack, site) == {document["photo_id"]}


@pytest.mark.parametrize("case", ["contrato 1.7.0", "sin imagen"])
def test_patches_outside_the_model_rules_are_schema_invalid(stack: PhotoStack, case: str) -> None:
    site = stack.site()
    with_image = stack.photo(site)
    patches = [reversal_patch(with_image, BOXES[0])]
    if case == "sin imagen":
        document = with_patches(
            stack.photo(
                site, absent_reason="frame_unavailable", photo_id=uuid.UUID(with_image["photo_id"])
            ),
            patches,
            validate=False,
        )
    else:
        document = with_patches(
            {**with_image, "contract_version": "1.7.0"}, patches, validate=False
        )
    headers = stack.headers(site, document)
    if case == "contrato 1.7.0":
        headers["X-Vigia-Contract-Version"] = "1.7.0"
    response = stack.post(site, document, headers=headers)
    assert _rejection(response)[:3] == (422, "schema_invalid", "reversal_patches"), response.text
    assert stack.rows(site.organization_id) == []
    assert stack.reversal_rows(site.organization_id) == []


# --- Idempotencia: compara el cuerpo tal como llegó, con sus trozos --------------------------


def _snapshot(stack: PhotoStack, site: IngestSite) -> tuple[Any, Any]:
    return stack.rows(site.organization_id), stack.reversal_rows(site.organization_id)


def test_the_same_photo_with_other_patches_is_a_conflict_and_touches_nothing(
    stack: PhotoStack,
) -> None:
    site = stack.site()
    photo = stack.photo(site)
    first = _with(photo, BOXES[0])
    assert stack.post(site, first).status_code == 200
    before = _snapshot(stack, site)
    other = _with(photo, BOXES[1])  # el mismo photo_id, otros trozos
    assert _rejection(stack.post(site, other))[:2] == (409, "idempotency_conflict")
    assert _snapshot(stack, site) == before


def test_first_without_patches_then_with_them_is_a_conflict(stack: PhotoStack) -> None:
    site = stack.site()
    photo = stack.photo(site)
    assert stack.post(site, photo).status_code == 200
    before = _snapshot(stack, site)
    assert before[1] == []
    response = stack.post(site, _with(photo, BOXES[0]))
    assert _rejection(response)[:2] == (409, "idempotency_conflict")
    assert _snapshot(stack, site) == before


def test_a_duplicate_after_a_drop_keeps_no_patch_and_no_second_notice(stack: PhotoStack) -> None:
    site = stack.site()
    document = _with(stack.photo(site), BOXES[0])
    document["reversal_patches"][0]["ciphertext_sha256"] = "f" * 64
    first = stack.post(site, document)
    assert api.parse_receipt(first.content).status.value == "accepted"
    before = _snapshot(stack, site)
    again = stack.post(site, document)
    duplicate = api.parse_receipt(again.content)
    assert duplicate.status.value == "accepted_duplicate"
    assert duplicate.platform_record_id == api.parse_receipt(first.content).platform_record_id
    assert _snapshot(stack, site) == before
    assert before[1] == []
    assert len(stack.audit_of(site.organization_id, DROPPED)) == 1
