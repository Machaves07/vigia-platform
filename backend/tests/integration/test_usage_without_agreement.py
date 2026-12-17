"""El uso de una zona aprobado sin acuerdo firmado (A-144, punto 3; entrega 7, 7D).

Sobre PostgreSQL real, con el expediente, la firma y la autorización reales. Cada garantía lleva el
nombre de su mutación (``m_…``):

- exige motivo, montaje aprobado y acta de comisionamiento cerrada; la política de planta, no;
- deja quién, por qué y cuándo; nunca crea un acuerdo ni firmas;
- el sobre que recibe el nodo **omite** ``agreement_id`` y lo lee el contrato, también el tolerante;
- una aprobación con un identificador que no está en ninguna fila es ``unrecorded``: nunca se lee
  como aprobada por una persona;
- «sin acuerdo» sigue a la vista hasta que se firma, y firmarlo no interrumpe la zona.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from vigia_contracts.models.enumerations import GateStatus, ZoneMode
from vigia_contracts.models.gate_state import GateState
from vigia_contracts.models.tolerant import gate_state as tolerant

from tests.agreements_support import AgreementsWorld, Ready, agreements_world
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.catalog.domain.enums import GateKind
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.shared.context import ActorUnit

pytestmark = pytest.mark.integration

REASON = "La planta asume el riesgo mientras se programa la firma del acuerdo."


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[AgreementsWorld]:
    with agreements_world(postgres_endpoint, "usage_without") as world:
        yield world


def _ready(world: AgreementsWorld, **changes: Any) -> Ready:
    """Todo menos el acuerdo y la política de planta, que ya no se exige (A-143, punto 5)."""
    return world.ready(**{"create": False, "plant_policy": False, **changes})


def _approve(world: AgreementsWorld, ready: Ready, reason: Any = REASON) -> Any:
    world.g.advance()
    return world.run(world.usage_without.approve(ready.installer, ready.zone, reason))


def _post(world: AgreementsWorld, ready: Ready, body: Any) -> httpx.Response:
    _, cookie, concession = world.installer_session(ready.site)
    path = f"/zones/{ready.zone}/gates/usage/approval-without-agreement"
    return world.request("POST", path, cookie, body, concession)


def _read(world: AgreementsWorld, ready: Ready, path: str) -> dict[str, Any]:
    response = world.request("GET", path, ready.signers[0].cookie)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _usage(world: AgreementsWorld, ready: Ready) -> dict[str, Any]:
    found: dict[str, Any] = _read(world, ready, f"/zones/{ready.zone}/gates")["usage"]
    return found


def _standing(world: AgreementsWorld, ready: Ready) -> dict[str, Any]:
    zones = _read(world, ready, "/zones/standing")["zones"]
    (found,) = [zone for zone in zones if zone["zone_id"] == str(ready.zone)]
    return dict(found)


def test_the_approval_says_who_why_and_when_and_creates_no_agreement(
    world: AgreementsWorld,
) -> None:
    ready = _ready(world)
    result = _approve(world, ready)
    assert result.state.resulting_mode is ZoneMode.PRODUCTIVE
    approval = result.approval
    (record,) = world.records(ready.zone, "usage_approved_without_agreement")
    assert record["content"] == {
        "approval_id": str(approval.approval_id),
        "zone_id": str(ready.zone),
        "reason_es": REASON,
        "commissioning_record_id": str(ready.commissioning_record_id),
        "approved_by": str(ready.installer.actor.id),
        "approved_at": record["content"]["approved_at"],
    }
    assert record["record_id"] == approval.ledger_record_id
    assert world.records(ready.zone, "use_agreement_signed") == []
    assert world.fetch("SELECT 1 FROM catalog.use_agreement WHERE zone_id = $1", ready.zone) == []
    (usage,) = world.usage_history(ready.zone)
    assert (usage["status"], usage["record_id"]) == ("approved", approval.approval_id)
    # m_acuerdo_inventado: ni el registro, ni la proyección ni el aviso lo llaman acuerdo.
    changed = world.records(ready.zone, "gate_state_changed")[-1]["content"]
    assert changed["record_id"] == str(approval.approval_id) and "agreement_id" not in changed
    projection = world.g.projection(ready.zone)
    assert projection is not None and "agreement_id" not in projection["usage"]
    (activated,) = world.events(ready.plant, ready.zone, "zone_activated")
    assert activated["payload"]["approval_id"] == str(approval.approval_id)
    assert activated["payload"]["agreement_id"] is None
    told = world.events(ready.plant, ready.zone, "gate_state_changed")[-1]["payload"]
    assert told["usage_basis"] == "without_agreement"


def test_m_acuerdo_inventado_the_node_gets_an_envelope_without_an_agreement(
    world: AgreementsWorld,
) -> None:
    ready = _ready(world)
    _approve(world, ready)
    row = world.g.projection(ready.zone)
    assert row is not None
    payload = row["envelope"]["payload"]
    assert set(payload["usage_gate"]) == {"status", "decided_at"}
    strict = GateState.model_validate_json(json.dumps(payload))
    read = tolerant.GateState.model_validate_json(json.dumps(payload))
    for model in (strict, read):
        assert model.usage_gate.status is GateStatus.APPROVED
        assert model.usage_gate.agreement_id is None
        assert model.resulting_mode is ZoneMode.PRODUCTIVE


@pytest.mark.parametrize(
    ("missing", "code"),
    [
        ({"mounted": False}, "catalog_mounting_gate_pending"),
        ({"record": False}, "catalog_commissioning_record_missing"),
        ({"mounted": False, "record": False}, "catalog_mounting_gate_pending"),
    ],
)
def test_m_sin_acta_mounting_and_the_closed_record_still_block(
    world: AgreementsWorld, missing: dict[str, bool], code: str
) -> None:
    ready = _ready(world, **missing)
    before = world.written(ready.plant, ready.zone)
    response = _post(world, ready, {"reason_es": REASON})
    assert (response.status_code, response.json()["detail_code"]) == (409, code), response.text
    assert world.written(ready.plant, ready.zone) == before


@pytest.mark.parametrize("reason", ["", "corto", "          .         ", "x" * 501])
def test_m_sin_motivo_a_reason_is_required(world: AgreementsWorld, reason: str) -> None:
    ready = _ready(world)
    before = world.written(ready.plant, ready.zone)
    response = _post(world, ready, {"reason_es": reason})
    assert response.status_code == 400, response.text
    assert response.json()["detail_code"] == "catalog_free_text_rejected"
    assert _post(world, ready, {}).status_code == 400
    assert world.written(ready.plant, ready.zone) == before


def test_only_who_runs_commissioning_may_and_out_of_scope_does_not_exist(
    world: AgreementsWorld,
) -> None:
    ready = _ready(world)
    path = f"/zones/{ready.zone}/gates/usage/approval-without-agreement"
    for signer in ready.signers:
        assert world.request("POST", path, signer.cookie, {"reason_es": REASON}).status_code == 404
    other = _ready(world)
    _, cookie, concession = world.installer_session(other.site)
    foreign = world.request("POST", path, cookie, {"reason_es": REASON}, concession)
    assert foreign.status_code == 404
    assert world.usage_history(ready.zone) == []


def test_m_sin_marca_it_shows_until_the_agreement_is_signed_without_a_gap(
    world: AgreementsWorld,
) -> None:
    ready = _ready(world)
    assert _usage(world, ready)["basis"] is None
    response = _post(world, ready, {"reason_es": REASON})
    assert response.status_code == 201, response.text
    usage = response.json()["gates"]["usage"]
    assert usage["agreement_id"] is None and usage["basis"] == "without_agreement"
    assert usage["without_agreement_reason_es"] == REASON
    shown = _read(world, ready, f"/zones/{ready.zone}/transparency")
    assert shown["current_agreement"] is None
    assert shown["gates"]["usage"]["basis"] == "without_agreement"
    assert _standing(world, ready)["usage_basis"] == "without_agreement"

    # Firmarlo después: otro intervalo contiguo, ningún instante sin uso, y la marca se va.
    ready.agreement = world.create(ready)
    assert _usage(world, ready)["basis"] == "without_agreement"
    for signer in ready.signers:
        world.confirm(signer.context, ready.agreement.agreement_id)
    world.approve(ready.installer, ready.agreement.agreement_id)
    first, second = world.usage_history(ready.zone)
    assert first["effective_until"] == second["effective_from"]
    assert second["effective_until"] is None and second["status"] == "approved"
    assert len(world.events(ready.plant, ready.zone, "zone_activated")) == 1
    usage = _usage(world, ready)
    assert usage["basis"] == "agreement" and usage["without_agreement_reason_es"] is None
    assert usage["agreement_id"] == str(ready.agreement.agreement_id)
    assert _standing(world, ready)["usage_basis"] == "agreement"
    # Con un acuerdo firmado ya no se cambia por una aprobación sin él.
    again = _post(world, ready, {"reason_es": REASON})
    assert (again.status_code, again.json()["code"]) == (409, "conflict")
    assert len(world.usage_history(ready.zone)) == 2


def test_approving_twice_writes_once(world: AgreementsWorld) -> None:
    ready = _ready(world)
    first = _approve(world, ready)
    before = world.written(ready.plant, ready.zone)
    second = _approve(world, ready, "Otro motivo que no cambia el primero.")
    assert second.transition is None
    assert second.approval == first.approval
    assert world.written(ready.plant, ready.zone) == before


def _unrecorded(world: AgreementsWorld, ready: Ready) -> uuid.UUID:
    """Una aprobación con un identificador sintético, sin fila que la respalde: la de un ensayo."""
    synthetic, writer = uuid.uuid4(), with_unit(ready.installer, ActorUnit.U03)
    world.g.advance()

    async def transition(transaction: Any) -> Any:
        return await world.g.gates.transition_gate(
            transaction, writer, ready.zone, GateKind.USAGE, GateStatus.APPROVED, synthetic
        )

    world.run(world.g.gates.run(writer, transition))
    return synthetic


def test_m_ensayo_como_aprobada_nobody_is_said_to_have_approved_it(
    world: AgreementsWorld,
) -> None:
    ready = _ready(world, record=False)
    synthetic = _unrecorded(world, ready)
    usage = _usage(world, ready)
    assert usage["status"] == "approved"
    assert (usage["basis"], usage["agreement_id"]) == ("unrecorded", None)
    assert usage["without_agreement_reason_es"] is None
    assert str(synthetic) not in str(_read(world, ready, f"/zones/{ready.zone}/transparency"))
    assert _standing(world, ready)["usage_basis"] == "unrecorded"
    # Sin acta no se puede registrar ahora; con ella, sí, y la zona no se interrumpe.
    refused = _post(world, ready, {"reason_es": REASON})
    assert refused.json()["detail_code"] == "catalog_commissioning_record_missing"
    world.commissioning_record(ready.site, ready.plant, ready.zone)
    result = _approve(world, ready)
    assert result.transition is not None
    first, second = world.usage_history(ready.zone)
    assert first["effective_until"] == second["effective_from"]
    assert _usage(world, ready)["basis"] == "without_agreement"


def test_an_agreement_of_another_zone_backs_nothing(world: AgreementsWorld) -> None:
    """El identificador existe, pero es de otra zona: ``unrecorded``."""
    other = world.ready()
    assert other.agreement is not None
    ready = _ready(world, site=other.site) if len(other.site.zones()) > 1 else _ready(world)
    world.execute(
        "UPDATE catalog.zone_gate_state SET usage = jsonb_build_object('status', 'approved',"
        " 'decided_at', '2026-01-01T00:00:00.000Z', 'decided_by', $2::text, 'agreement_id',"
        " $3::text), resulting_mode = 'productive' WHERE zone_id = $1",
        ready.zone,
        str(ready.installer.actor.id),
        str(other.agreement.agreement_id),
    )
    assert _usage(world, ready)["basis"] == "unrecorded"


def test_revoking_it_says_so_without_an_agreement(world: AgreementsWorld) -> None:
    ready = _ready(world)
    _approve(world, ready)
    world.g.advance()
    world.run(
        world.g.gates.revoke(ready.installer, ready.zone, GateKind.USAGE, "Se detiene la zona hoy.")
    )
    told = world.events(ready.plant, ready.zone, "gate_state_changed")[-1]["payload"]
    assert (told["status"], told["usage_basis"]) == ("revoked", "without_agreement")
    assert _standing(world, ready)["usage_basis"] is None
