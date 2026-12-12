"""TASK-621: la secuencia de fotos de un registro del hallazgo en una sola petición auditada (A-128
§5 y §6; BR-LAZ-06; para el reproductor de TASK-624).

Sobre PostgreSQL 16 real como ``vigia_app`` y la aplicación real (``detail_stack``), con hallazgos
ingresados por la ruta del nodo y las filas de ``fleet.episode_photo`` sembradas como superusuario
(JPEG **sintético**, ``episode_photo_read_support.photo_bytes``):

- **Ordenada**: 21 fotos guardadas en desorden con la misma hora salen por ``photo_index`` 0-20,
  cada una con sus bytes exactos en base64 y su ``sha256``; con horas distintas, en orden
  cronológico (O-77), con huecos y con una foto sin cuadro al final.
- **Una entrada**: exactamente una ``finding_photo_read`` (``finding_photo_sequence``, el
  ``platform_record_id``) con los 21 ``photo_id`` servidos y ninguna por foto
  (``m_una_entrada_por_foto``: una entrada por foto deja 21).
- **Integridad foto a foto**: una imagen alterada en la base sale sin imagen y con
  ``integrity_failed``; las demás salen (``m_sin_recalcular_sha``: la alterada saldría).
- **Hora agregada** en zona unipersonal (BR-LAZ-06).
- **Denegaciones**: otra organización o un hallazgo inexistente, un registro que no es del hallazgo,
  uno sin fotos o un rol sin ``findings.read`` → ``not_found`` y una entrada ``denied``.

Solo datos generados.
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Any, Final

import httpx
import pytest

from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_finding_photo_read import (
    _WINDOW,
    Photo,
    _episode,
    _node_record,
    _not_found,
    _ok,
    _seed,
    _shown,
    _stamp,
)
from tests.laz_support import IngestedSubject
from tests.loop_classification_support import Who
from tests.loop_detail_support import DetailStack, detail_stack
from vigia_platform.shared.context import Role

pytestmark = pytest.mark.integration

SEQUENCE: Final = "/loop/findings/{finding_state_id}/photos/sequence?record_id={record_id}"
_ORDER: Final = (13, 0, 20, 7, 2, 19, 5, 11, 1, 16, 9, 4, 18, 14, 3, 10, 6, 17, 8, 15, 12)
"""Los 21 índices en el orden en que se guardan (un desorden fijo)."""


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[DetailStack]:
    with detail_stack(postgres_endpoint, "finding_photo_sequence") as built:
        built.declare_standard(built.world.a)
        yield built


@pytest.fixture(autouse=True)
def _healthy(stack: DetailStack) -> Iterator[None]:
    stack.ports.reset()
    stack.evidence_store.down = False
    yield
    stack.ports.reset()


@pytest.fixture(scope="module")
def coordinator(stack: DetailStack) -> Who:
    return stack.member(stack.world.a)


def _sequence(
    stack: DetailStack, who: Who, finding_state_id: uuid.UUID, record_id: uuid.UUID
) -> Any:
    return stack.get(who, SEQUENCE.format(finding_state_id=finding_state_id, record_id=record_id))


def _audit(stack: DetailStack, resource_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        {**dict(row), "filters": json.loads(row["filters"]) if row["filters"] else None}
        for row in stack.fetch(
            "SELECT organization_id, outcome, scope_zone_id, resource_kind, resource_id, filters,"
            " result_count FROM shared.audit_entry WHERE operation = 'finding_photo_read'"
            " AND resource_id = $1 ORDER BY organization_id, chain_sequence",
            resource_id,
        )
    ]


def _per_photo_entries(stack: DetailStack, photos: list[Photo]) -> int:
    (row,) = stack.fetch(
        "SELECT count(*) AS n FROM shared.audit_entry WHERE operation = 'finding_photo_read'"
        " AND resource_id = ANY($1::uuid[])",
        [photo.photo_id for photo in photos],
    )
    return int(row["n"])


def _full_sequence(
    stack: DetailStack, subject: IngestedSubject, order: tuple[int, ...] = _ORDER
) -> dict[int, Photo]:
    record, episode = _node_record(subject), _episode(subject)
    return {
        index: _seed(
            stack, subject.organization, record_id=record, episode_id=episode, photo_index=index
        )
        for index in order
    }


# --- ordenada y con una sola entrada -------------------------------------------------------------


def test_21_photos_stored_out_of_order_come_back_by_index_in_one_audited_request(
    stack: DetailStack, coordinator: Who
) -> None:
    """m_una_entrada_por_foto: con una entrada por foto, la cadena tendría 21 y no una."""
    finding = stack.received()
    finding_state_id = stack.finding_state_id(finding)
    stack.occupancy(finding_state_id, False)
    photos = _full_sequence(stack, finding)
    other = stack.received()
    _seed(stack, other.organization, record_id=_node_record(other), episode_id=_episode(other))
    response = _sequence(stack, coordinator, finding_state_id, finding.record_id)
    body = _ok(response)
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert (body["record_id"], body["time_aggregated"]) == (str(finding.record_id), False)
    assert [p["photo_index"] for p in body["photos"]] == list(range(21))
    assert [p["photo_role"] for p in body["photos"]] == ["peak"] + ["burst"] * 20
    for shown in body["photos"]:
        stored = photos[shown["photo_index"]]
        assert stored.data is not None
        assert shown["photo_id"] == str(stored.photo_id)
        assert base64.b64decode(shown["image_base64"]) == stored.data
        assert shown["sha256"] == hashlib.sha256(stored.data).hexdigest()
        assert (shown["integrity_failed"], shown["image_absent_reason"]) == (False, None)
        assert shown["frame_at"] == (_stamp(stored.frame_at) if stored.frame_at else None)
        assert (shown["width"], shown["height"]) == (320, 240)
    (entry,) = _audit(stack, finding.record_id)
    assert entry == {
        "organization_id": finding.organization.organization_id,
        "outcome": "success",
        "scope_zone_id": finding.organization.zone_id,
        "resource_kind": "finding_photo_sequence",
        "resource_id": finding.record_id,
        "filters": {
            "photo_ids": [str(photos[i].photo_id) for i in range(21)],
            "integrity_failed": [],
        },
        "result_count": 21,
    }
    assert _per_photo_entries(stack, list(photos.values())) == 0


def test_a_sequence_with_gaps_and_a_photo_without_image_goes_by_frame_time(
    stack: DetailStack, coordinator: Who
) -> None:
    finding = stack.received()
    finding_state_id = stack.finding_state_id(finding)
    stack.occupancy(finding_state_id, False)
    record, episode = _node_record(finding), _episode(finding)
    organization = finding.organization
    peak = _seed(
        stack, organization, record_id=record, episode_id=episode, reason="frame_unavailable"
    )
    bursts = [
        _seed(
            stack,
            organization,
            record_id=record,
            episode_id=episode,
            photo_index=index,
            frame_ms=index * 500,
        )
        for index in (7, 1, 3)
    ]
    body = _ok(_sequence(stack, coordinator, finding_state_id, finding.record_id))
    assert [p["photo_index"] for p in body["photos"]] == [1, 3, 7, 0]
    last = body["photos"][-1]
    assert (last["photo_id"], last["image_base64"], last["image_absent_reason"]) == (
        str(peak.photo_id),
        None,
        "frame_unavailable",
    )
    (entry,) = _audit(stack, finding.record_id)
    assert entry["filters"]["photo_ids"] == [str(bursts[i].photo_id) for i in (1, 2, 0)]
    assert entry["result_count"] == 3


# --- integridad ----------------------------------------------------------------------------------


def test_an_altered_image_goes_out_without_image_and_the_rest_are_served(
    stack: DetailStack, coordinator: Who
) -> None:
    """m_sin_recalcular_sha: sin recalcular la suma, la imagen alterada saldría."""
    finding = stack.received()
    finding_state_id = stack.finding_state_id(finding)
    stack.occupancy(finding_state_id, False)
    photos = _full_sequence(stack, finding, order=(0, 1, 2))
    target = photos[1]
    assert target.data is not None
    altered = target.data[:-3] + bytes(b ^ 0xFF for b in target.data[-3:])
    stack.world.stack.execute(
        "UPDATE fleet.episode_photo SET image = $2 WHERE photo_id = $1", target.photo_id, altered
    )
    response = _sequence(stack, coordinator, finding_state_id, finding.record_id)
    body = _ok(response)
    by_index = {p["photo_index"]: p for p in body["photos"]}
    assert (
        by_index[1]["image_base64"],
        by_index[1]["sha256"],
        by_index[1]["integrity_failed"],
    ) == (
        None,
        None,
        True,
    )
    encoded = base64.b64encode(altered).decode("ascii")
    assert encoded not in response.text
    for index in (0, 2):
        assert base64.b64decode(by_index[index]["image_base64"]) == photos[index].data
        assert by_index[index]["integrity_failed"] is False
    (entry,) = _audit(stack, finding.record_id)
    assert entry["outcome"] == "error"
    assert entry["filters"] == {
        "photo_ids": [str(photos[0].photo_id), str(photos[2].photo_id)],
        "integrity_failed": [str(target.photo_id)],
    }


# --- hora agregada -------------------------------------------------------------------------------


def test_in_a_single_occupancy_zone_frame_at_is_aggregated(
    stack: DetailStack, coordinator: Who
) -> None:
    finding = stack.received()
    finding_state_id = stack.finding_state_id(finding)
    stack.occupancy(finding_state_id, True, _WINDOW)
    photos = _full_sequence(stack, finding, order=(0, 1))
    body = _ok(_sequence(stack, coordinator, finding_state_id, finding.record_id))
    assert body["time_aggregated"] is True
    for shown in body["photos"]:
        frame_at = photos[shown["photo_index"]].frame_at
        assert frame_at is not None
        assert shown["frame_at"] == _shown(frame_at) != _stamp(frame_at)


# --- denegaciones --------------------------------------------------------------------------------


def test_a_record_that_is_not_of_the_finding_or_has_no_photos_is_not_found_and_denied(
    stack: DetailStack, coordinator: Who
) -> None:
    finding = stack.received()
    other = stack.received()
    empty = stack.received()
    finding_state_id = stack.finding_state_id(finding)
    _full_sequence(stack, other, order=(0, 1))
    _full_sequence(stack, finding, order=(0,))
    # El registro de otro hallazgo (con fotos), y un registro del hallazgo… sin fotos.
    _not_found(_sequence(stack, coordinator, finding_state_id, other.record_id))
    _not_found(_sequence(stack, coordinator, stack.finding_state_id(empty), empty.record_id))
    for resource in (other.record_id, empty.record_id):
        (entry,) = _audit(stack, resource)
        assert (entry["outcome"], entry["scope_zone_id"], entry["filters"]["photo_ids"]) == (
            "denied",
            finding.organization.zone_id,
            [],
        )


def test_another_organization_or_a_role_without_the_key_is_not_found_and_denied(
    stack: DetailStack, coordinator: Who
) -> None:
    other = stack.world.organization()
    stack.declare_standard(other)
    finding = stack.received(other)
    _full_sequence(stack, finding, order=(0, 1))
    finding_state_id = stack.finding_state_id(finding)
    _not_found(_sequence(stack, coordinator, finding_state_id, finding.record_id))
    _not_found(_sequence(stack, coordinator, uuid.uuid4(), finding.record_id))
    entries = _audit(stack, finding.record_id)
    assert [(e["organization_id"], e["outcome"], e["scope_zone_id"]) for e in entries] == [
        (stack.world.a.organization_id, "denied", None),
        (stack.world.a.organization_id, "denied", None),
    ]
    line_manager = stack.member(other, role=Role.LINE_MANAGER)
    _not_found(_sequence(stack, line_manager, finding_state_id, finding.record_id))
    denied = [
        e for e in _audit(stack, finding.record_id) if e["organization_id"] == other.organization_id
    ]
    assert [(e["outcome"], e["scope_zone_id"]) for e in denied] == [("denied", None)]
    owner = stack.member(other)
    assert len(_ok(_sequence(stack, owner, finding_state_id, finding.record_id))["photos"]) == 2


def test_an_unknown_query_parameter_or_no_record_is_an_invalid_request(
    stack: DetailStack, coordinator: Who
) -> None:
    finding = stack.received()
    finding_state_id = stack.finding_state_id(finding)
    base = f"/loop/findings/{finding_state_id}/photos/sequence"
    for path in (base, f"{base}?record_id={finding.record_id}&extra=1"):
        response: httpx.Response = stack.get(coordinator, path)
        assert response.status_code in (400, 422), response.text
        assert response.json()["code"] == "invalid_request"
