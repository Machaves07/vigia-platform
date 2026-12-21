"""En qué está cada zona: ``GET /zones/standing`` (A-141, R-13 y A-144).

Sobre PostgreSQL 16 real como ``vigia_app`` y los servicios reales de compuertas, actas y acuerdo
(``agreements_support``):

- **En uso**: montaje y uso aprobados hoy y un latido reciente; el motivo si no lo está;
- **los registros** se dicen por sus filas: con las compuertas aprobadas sin acta, prueba ni
  acuerdo, ninguno aparece (fallaría si se dedujeran de la compuerta);
- **alcance**: otra organización, otra planta y otra zona no aparecen; bajo concesión, solo la
  planta concedida y con su entrada de auditoría.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from vigia_contracts.models.enumerations import GateStatus

from tests.agreements_support import AgreementsWorld, agreements_world
from tests.authz_support import Site
from tests.counts_from_support import count_from_tomorrow
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.catalog.adapters.http.zone_standing import ZONE_STANDING_PATH
from vigia_platform.catalog.application.gates import GateTransition
from vigia_platform.catalog.application.zone_standing import RECENT_HEARTBEAT, not_in_use
from vigia_platform.catalog.domain.enums import GateKind
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.shared.context import ActorUnit, Role, ScopeContext, ScopeLevel
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

BOGOTA = ZoneInfo("America/Bogota")


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[AgreementsWorld]:
    with agreements_world(postgres_endpoint, "zone_standing") as world:
        yield world


def _body(
    world: AgreementsWorld,
    site: Site,
    level: ScopeLevel = ScopeLevel.ORGANIZATION,
    scope_id: uuid.UUID | None = None,
) -> dict[str, dict[str, Any]]:
    who = world.signer(site, Role.COORDINATOR_SST, level, scope_id)
    response = world.request("GET", ZONE_STANDING_PATH, who.cookie)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return {zone["zone_id"]: zone for zone in response.json()["zones"]}


def _heard(world: AgreementsWorld, zone: uuid.UUID, at: datetime) -> None:
    """El último latido del nodo asignado a la zona, como lo deja la ingesta de U-03."""
    world.execute(
        "INSERT INTO fleet.node_inventory (node_id, organization_id, plant_id, software_version,"
        " contract_version, model_version, contract_notice, last_heartbeat_at,"
        " communication_state, local_queue, clock, signal_reader, uptime_seconds, updated_at)"
        " SELECT a.node_id, a.organization_id, a.plant_id, '1.0.0', '1.0.0', 'modelo-1',"
        " '{}'::jsonb, $2, 'reachable', '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 1, $2"
        " FROM identity.zone_node_assignment a WHERE a.zone_id = $1 AND a.unassigned_at IS NULL"
        " ON CONFLICT (node_id) DO UPDATE SET last_heartbeat_at = EXCLUDED.last_heartbeat_at",
        zone,
        at,
    )


def _approve(
    world: AgreementsWorld,
    installer: ScopeContext,
    zone: uuid.UUID,
    gate: GateKind,
    record: uuid.UUID | None = None,
) -> None:
    """La compuerta aprobada con un respaldo que no existe: el caso de un ensayo."""
    g = world.g
    g.advance()

    async def approve() -> GateTransition:
        _, authorized = await g.gates.zone(installer, zone, PermissionKey.COMMISSIONING_RUN)
        writer = with_unit(authorized, ActorUnit.U03)

        async def body(transaction: Any) -> GateTransition:
            return await g.gates.transition_gate(
                transaction, writer, zone, gate, GateStatus.APPROVED, record or uuid.uuid4()
            )

        return await g.gates.run(writer, body)

    world.run(approve())


def test_approved_gates_without_their_records_do_not_invent_them(world: AgreementsWorld) -> None:
    site = world.g.site()
    ((plant, zone),) = site.zones()
    installer = world.g.installer(site)
    world.g.equip(site, plant, zone)
    for gate in (GateKind.MOUNTING, GateKind.USAGE):
        _approve(world, installer, zone, gate)
    heard = world.g.authz.now()
    _heard(world, zone, heard)
    found = _body(world, site)[str(zone)]
    assert (found["mounting_status"], found["usage_status"]) == ("approved", "approved")
    assert found["usage_decided_at"] is not None
    assert (found["in_use"], found["not_in_use"]) == (True, None)
    assert found["last_heartbeat_at"] == format_timestamp(heard)
    assert found["reporting"] is True
    assert found["catalog_version"] == 1
    # Aprobadas no prueba nada de esto: no hay acta, prueba ni acuerdo.
    assert found["scope_record"] is False
    assert found["site_test_closed_at"] is None
    assert found["agreement_approved_at"] is None
    assert found["site_test_repeat"] is False


def test_the_scope_record_of_another_zone_does_not_count(world: AgreementsWorld) -> None:
    site = world.g.site(zones=2)
    (plant, first), (_, second) = site.zones()
    installer = world.g.installer(site)
    world.mount(site, plant, first, installer)
    ((record,),) = world.fetch(
        "SELECT record_id FROM catalog.mounting_gate_record WHERE zone_id = $1", first
    )
    world.g.equip(site, plant, second)
    _approve(world, installer, second, GateKind.MOUNTING, uuid.UUID(str(record)))
    found = _body(world, site)
    assert found[str(first)]["scope_record"] is True
    assert found[str(second)]["mounting_status"] == "approved"
    assert found[str(second)]["scope_record"] is False


def test_each_record_shows_when_it_exists_and_stops_when_it_is_revoked(
    world: AgreementsWorld,
) -> None:
    ready = world.ready()
    assert ready.agreement is not None
    before = _body(world, ready.site)[str(ready.zone)]
    assert before["scope_record"] is True
    assert before["site_test_closed_at"] is not None
    # Firmado por todos, pero sin aprobar: todavía no es el acuerdo de la zona.
    assert before["agreement_approved_at"] is None
    assert (before["in_use"], before["not_in_use"]) == (False, "usage_not_approved")
    world.approve(ready.installer, ready.agreement.agreement_id)
    after = _body(world, ready.site)[str(ready.zone)]
    assert after["agreement_approved_at"] is not None
    assert after["usage_status"] == "approved"
    assert after["not_in_use"] == "never_reported"
    world.g.revoke(ready.installer, ready.zone, GateKind.USAGE)
    revoked = _body(world, ready.site)[str(ready.zone)]
    assert revoked["usage_status"] == "revoked"
    assert revoked["agreement_approved_at"] is None
    assert revoked["not_in_use"] == "usage_not_approved"


def test_a_revoked_mounting_is_not_in_use_and_its_scope_record_no_longer_counts(
    world: AgreementsWorld,
) -> None:
    """Revocar el montaje deja el uso aprobado y la compuerta citando el acta anterior."""
    ready = world.ready()
    assert ready.agreement is not None
    world.approve(ready.installer, ready.agreement.agreement_id)
    _heard(world, ready.zone, world.g.authz.now())
    before = _body(world, ready.site)[str(ready.zone)]
    assert (before["in_use"], before["scope_record"]) == (True, True)
    world.g.revoke(ready.installer, ready.zone, GateKind.MOUNTING)
    after = _body(world, ready.site)[str(ready.zone)]
    assert (after["mounting_status"], after["usage_status"]) == ("revoked", "approved")
    assert (after["in_use"], after["not_in_use"]) == (False, "mounting_not_approved")
    assert after["scope_record"] is False
    # El equipo sigue enviando datos: eso no cambió.
    assert after["reporting"] is True


def test_a_pending_regression_says_the_site_test_has_to_be_repeated(
    world: AgreementsWorld,
) -> None:
    ready = world.ready(create=False)
    world.execute(
        "INSERT INTO catalog.walk_test_regression (zone_id, organization_id, plant_id, state,"
        " marked_at, cause, catalog_version, affected_row_ids, ledger_record_id)"
        " VALUES ($1, $2, $3, 'pending', $4, 'catalog_change', 2, '\"all\"', $5)",
        ready.zone,
        ready.site.organization_id,
        ready.plant,
        world.g.authz.now(),
        uuid.uuid4(),
    )
    found = _body(world, ready.site)[str(ready.zone)]
    assert found["site_test_closed_at"] is not None
    assert found["site_test_repeat"] is True


def test_a_zone_never_touched_is_not_in_use_and_has_nothing(world: AgreementsWorld) -> None:
    site = world.g.site()
    ((_, zone),) = site.zones()
    found = _body(world, site)[str(zone)]
    assert (found["mounting_status"], found["usage_status"]) == ("pending", "pending")
    assert found["not_in_use"] == "usage_not_approved"
    assert (found["node_assigned"], found["catalog_version"]) == (False, None)


NOW = datetime.fromisoformat("2026-03-02T12:00:00+00:00")


@pytest.mark.parametrize(
    ("usage", "assigned", "heard", "expected"),
    [
        (GateStatus.APPROVED, True, NOW, None),
        # Sin conexión desde hace horas sigue en uso: es cuando más importa verla.
        (GateStatus.APPROVED, True, NOW - timedelta(hours=30), None),
        (GateStatus.APPROVED, True, NOW - RECENT_HEARTBEAT, None),
        (GateStatus.APPROVED, True, NOW - RECENT_HEARTBEAT - timedelta(seconds=1), "silent"),
        (GateStatus.APPROVED, True, None, "never_reported"),
        (GateStatus.APPROVED, False, None, "node_not_assigned"),
        (GateStatus.PENDING, True, NOW, "usage_not_approved"),
        (GateStatus.REVOKED, True, NOW, "usage_not_approved"),
    ],
)
def test_in_use_is_the_approved_gate_and_a_recent_heartbeat(
    usage: GateStatus, assigned: bool, heard: datetime | None, expected: str | None
) -> None:
    found = not_in_use(
        mounting=GateStatus.APPROVED,
        usage=usage,
        node_assigned=assigned,
        last_heartbeat_at=heard,
        now=NOW,
    )
    assert found == expected


@pytest.mark.parametrize("mounting", [GateStatus.PENDING, GateStatus.REVOKED])
def test_in_use_asks_for_the_mounting_gate_too(mounting: GateStatus) -> None:
    def reason(usage: GateStatus) -> str | None:
        return not_in_use(
            mounting=mounting, usage=usage, node_assigned=True, last_heartbeat_at=NOW, now=NOW
        )

    assert reason(GateStatus.APPROVED) == "mounting_not_approved"
    assert reason(GateStatus.PENDING) == "usage_not_approved"


def test_only_the_zones_of_the_session_scope_appear(world: AgreementsWorld) -> None:
    site = world.g.site(plants=2, zones=2)
    other = world.g.site()
    everything = site.zones()
    assert set(_body(world, site)) == {str(zone) for _, zone in everything}
    plant = everything[0][0]
    assert set(_body(world, site, ScopeLevel.PLANT, plant)) == {
        str(zone) for owner, zone in everything if owner == plant
    }
    one = everything[-1][1]
    assert set(_body(world, site, ScopeLevel.ZONE, one)) == {str(one)}
    assert not set(_body(world, other)) & {str(zone) for _, zone in everything}


def test_under_a_concession_only_its_plant_and_with_its_audit_entry(
    world: AgreementsWorld,
) -> None:
    site = world.g.site(plants=2)
    (plant, zone), _ = site.zones()
    _, cookie, concession = world.installer_session(site, ScopeLevel.PLANT, plant)
    response = world.request("GET", ZONE_STANDING_PATH, cookie, concession=concession)
    assert response.status_code == 200, response.text
    assert [each["zone_id"] for each in response.json()["zones"]] == [str(zone)]
    trail = world.fetch(
        "SELECT operation FROM shared.audit_entry"
        " WHERE organization_id = $1 AND actor_concession_id = $2",
        site.organization_id,
        concession,
    )
    assert [row["operation"] for row in trail].count("catalog_read") == 1


def test_it_takes_no_parameters_and_asks_for_a_session(world: AgreementsWorld) -> None:
    site = world.g.site()
    who = world.signer(site, Role.COORDINATOR_SST)
    asked = world.request("GET", f"{ZONE_STANDING_PATH}?zone_id={uuid.uuid4()}", who.cookie)
    assert (asked.status_code, asked.json()["code"]) == (400, "invalid_request")
    anonymous = world.run(world.client.get(ZONE_STANDING_PATH))
    assert anonymous.status_code == 401


def test_the_day_the_zone_counts_from_shows_only_once_it_comes(world: AgreementsWorld) -> None:
    """«Cuenta desde» (A-152): hasta que llega, la zona se lee como si no tuviera fecha."""
    site = world.g.site(zones=2)
    (_, dated), (_, plain) = site.zones()
    now = world.g.authz.now()
    tomorrow = (now.astimezone(BOGOTA) + timedelta(days=1)).date()
    count_from_tomorrow(world.execute, dated, now)
    assert [zone["counts_from"] for zone in _body(world, site).values()] == [None, None]
    world.g.advance(24 * 3600)
    found = _body(world, site)
    assert found[str(dated)]["counts_from"] == tomorrow.isoformat()
    assert found[str(plain)]["counts_from"] is None
