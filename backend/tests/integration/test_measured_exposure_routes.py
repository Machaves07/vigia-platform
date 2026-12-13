"""La exposición medida por zona y día contra PostgreSQL 16 (A-139; BR-LAZ-06, BR-NUC-09).

La aplicación real (``create_app`` con la cadena fija y ``ContextAuthorizer``) con
``MeasuredExposure`` como ``vigia_app`` y ``PostgresCatalogQuery``. Las filas del minuto, de los
episodios, de las compuertas y del horario se siembran directamente (como superusuario).

- **Cifras**: lo medido coincide con ``GET /zones/{zone_id}/minutes`` del mismo día, y las falsas
  alarmas salen aparte;
- **Permisos y aislamiento**: zona de otra organización o fuera de alcance, ``not_found``; sin
  ``zone_id``, solo las zonas de la sesión; ``finding_state_id`` es ``null`` sin ``findings.read``;
- **Unipersonal**: en sus ventanas, sin bajadas, señales ni vínculos;
- **Tope**: 31 días, y ``to`` anterior a ``from`` es ``invalid_request``.

Solo datos generados.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.authz_support import Site
from tests.fleet_http_support import FleetStack, fleet_stack
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.accreditation.adapters.http.services import (
    ACCREDITATION_STATE_KEY,
    AccreditationHttp,
)
from vigia_platform.accreditation.measured import service as measured_service
from vigia_platform.accreditation.measured.service import MeasuredExposure
from vigia_platform.catalog.adapters.postgres.catalog_query import PostgresCatalogQuery
from vigia_platform.fleet.adapters.http.zone_minutes import ZONE_INDICATORS_STATE_KEY
from vigia_platform.fleet.application.zone_indicators import ZoneIndicators
from vigia_platform.identity.authz.authorize import decide
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.shared.context import Role, ScopeLevel

pytestmark = pytest.mark.integration

PATH: Final = "/accreditation/measured-exposure"
BOGOTA: Final = ZoneInfo("America/Bogota")
RUN: Final = uuid.UUID(int=0x601)
GUARD: Final = uuid.UUID(int=0x602)
STANDARD: Final = uuid.UUID(int=0x603)
CATALOG: Final = {
    "signals": [
        {
            "code": "RUN",
            "role": "energy",
            "source": {"channel": 0},
            "analog_threshold": {"asserted_above": 50.0, "unit": "m_per_min"},
        },
        {"code": "GUARDA-1", "role": "guard", "description_es": "Resguardo sintético"},
    ],
    "standards": [{"declared_text": "Nadie dentro con la máquina en marcha (sintético)."}],
    "process_context": {
        "variables": [
            {"code": "METROS", "kind": "analog", "source": {"channel": 1}},
            {
                "code": "VEL",
                "kind": "analog",
                "unit": "m_per_min",
                "source": {"channel": 0},
                "scale": {"at_20_ma": 200.0},
            },
        ]
    },
}
Who = Any


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[FleetStack]:
    with fleet_stack(postgres_endpoint, "measured") as built:
        catalog = PostgresCatalogQuery(built.database)
        clock = built.authz.sessions.clock
        measured = MeasuredExposure(
            database=built.database,
            authorizer=built.authz.authorizer,
            catalog=catalog,
            clock=clock,
        )
        setattr(built.app.state, ACCREDITATION_STATE_KEY, AccreditationHttp(measured=measured))
        setattr(
            built.app.state,
            ZONE_INDICATORS_STATE_KEY,
            ZoneIndicators(
                database=built.database,
                authorizer=built.authz.authorizer,
                catalog=catalog,
                clock=clock,
            ),
        )
        yield built


@dataclass(frozen=True)
class Place:
    site: Site
    plant: uuid.UUID
    zones: tuple[uuid.UUID, ...]
    node: uuid.UUID
    day: dt.date
    """Un día local ya pasado (hace diez días)."""

    def at(self, minute: float) -> dt.datetime:
        start = dt.datetime.combine(self.day, dt.time(), tzinfo=BOGOTA).astimezone(dt.UTC)
        return start + dt.timedelta(minutes=minute)


def _place(stack: FleetStack, *, single: bool = False, activated: bool = True) -> Place:
    """Una planta con tres zonas: la 0 y la 1 en un nodo, la 2 sin nodo, todas con su catálogo."""
    site = stack.site(plants=1, zones=3)
    plant = next(iter(site.plants))
    zones = site.plants[plant]
    now = stack.authz.now()
    old = now - dt.timedelta(days=400)
    operator = stack.authz.operator_id
    node = uuid.uuid4()
    stack.execute("UPDATE identity.zone SET created_at = $2 WHERE plant_id = $1", plant, old)
    stack.execute(
        "INSERT INTO identity.node_identity (node_id, organization_id, plant_id, code, status,"
        " created_at) VALUES ($1, $2, $3, $4, 'enrolled', $5)",
        node,
        site.organization_id,
        plant,
        f"ND-{node.hex[:12].upper()}",
        old,
    )
    for index, zone in enumerate(zones):
        common = (site.organization_id, plant, zone)
        if index < 2:
            stack.execute(
                "INSERT INTO identity.zone_node_assignment (assignment_id, organization_id,"
                " plant_id, zone_id, node_id, assigned_at, assigned_by)"
                " VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, $6)",
                *common,
                node,
                old,
                operator,
            )
        stack.execute(
            "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
            " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
            " payload, envelope, single_occupancy, aggregation_window_minutes, ledger_record_id)"
            " VALUES ($1, $2, $3, 1, $4, $5, 'administrator', 'Catálogo sintético de la zona',"
            " ARRAY['standards'], $6, '{}', $7, 60, gen_random_uuid())",
            *common,
            old,
            operator,
            json.dumps(CATALOG),
            single and index == 0,
        )
        for gate in ("mounting", "usage") if activated else ("mounting",):
            stack.execute(
                "INSERT INTO catalog.gate_state_history (organization_id, plant_id, zone_id, gate,"
                " status, effective_from, decided_by, ledger_record_id, record_id)"
                " VALUES ($1, $2, $3, $4, 'approved', $5, $6, gen_random_uuid(),"
                " gen_random_uuid())",
                *common,
                gate,
                old,
                operator,
            )
    day = (now.astimezone(BOGOTA) - dt.timedelta(days=10)).date()
    return Place(site, plant, zones, node, day)


def _minute(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    offset: int,
    presence: int = 0,
    *,
    running: int = 60_000,
    stopped: int = 0,
    speed: float = 120.0,
    guard: int = 0,
) -> None:
    moment = place.at(offset)
    common = (place.site.organization_id, place.plant, zone, place.node, moment)
    stack.execute(
        "INSERT INTO fleet.zone_minute (organization_id, plant_id, zone_id, node_id, minute,"
        " row_id, received_at, catalog_version, running_ms, presence_ms, presence_running_ms,"
        ' entries, "values", heartbeat_id) VALUES ($1, $2, $3, $4, $5, gen_random_uuid(), $5, 1,'
        " $6, $7, $7, $8, $9, gen_random_uuid())",
        *common,
        running,
        presence,
        1 if presence else 0,
        json.dumps({"METROS": 9_000.0, "VEL": speed}),
    )
    signals = ((RUN, "RUN", 60_000 - stopped, 2 if stopped else 0), (GUARD, "GUARDA-1", guard, 0))
    for signal_id, code, asserted, changes in signals:
        stack.execute(
            "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, zone_id, node_id,"
            " minute, row_id, received_at, signal_id, signal_code, value_at_close, asserted_ms,"
            " invalid_ms, changes, asserted_running_ms, deasserts_while_running)"
            " VALUES ($1, $2, $3, $4, $5, gen_random_uuid(), $5, $6, $7, 'asserted', $8, 0, $9,"
            " 0, 0)",
            *common,
            signal_id,
            code,
            asserted,
            changes,
        )


def _observation(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    start: float,
    end: float,
    outcome: str | None = None,
    lifecycle: str = "received",
) -> uuid.UUID:
    """Un episodio con su fila de estado; devuelve ``finding_state_id``."""
    episode, state = uuid.uuid4(), uuid.uuid4()
    common = (place.site.organization_id, place.plant, zone)
    stack.execute(
        "INSERT INTO loop.episode (episode_id, organization_id, plant_id, zone_id, family, tier,"
        " standard_id, standard_version, segment_record_ids, segment_count,"
        " expected_segment_count, missing_segment_indexes, started_at, ended_at,"
        " total_episode_duration_ms, total_condition_duration_ms, max_confidence,"
        " clip_references, observability_state_at_start, continues_open,"
        " last_segment_received_at, last_event_id, projection_updated_at)"
        " VALUES ($1, $2, $3, $4, 'coexistence', 'tier_1', $5, 1, ARRAY[gen_random_uuid()], 1, 1,"
        " '{}', $6, $7, 1000, 900, 0.9, '[]', 'observable', false, $7, gen_random_uuid(), $7)",
        episode,
        *common,
        STANDARD,
        place.at(start),
        place.at(end),
    )
    stack.execute(
        "INSERT INTO loop.finding_state (finding_state_id, organization_id, plant_id, zone_id,"
        " subject_kind, subject_id, anchor_record_id, family, tier, standard_id,"
        " standard_version, lifecycle_state, current_classification_outcome,"
        " classification_count, observability_state_at_event, zone_gate_status_at_event,"
        " single_occupancy_zone, occurred_at_exact, occurred_at_bucket, last_event_id,"
        " last_record_id, projection_updated_at, projection_digest)"
        " VALUES ($1, $2, $3, $4, 'finding', $5, gen_random_uuid(), 'coexistence', 'tier_1', $6,"
        " 1, $7, $8, $9, 'observable', 'approved', false, $10, $10, gen_random_uuid(),"
        " gen_random_uuid(), $10, repeat('a', 64))",
        state,
        *common,
        episode,
        STANDARD,
        lifecycle,
        outcome,
        0 if outcome is None else 1,
        place.at(start),
    )
    return state


def _get(
    stack: FleetStack,
    who: Who,
    first: dt.date,
    last: dt.date | None = None,
    zone: uuid.UUID | None = None,
) -> httpx.Response:
    params = {"from": first.isoformat(), "to": (last or first).isoformat()}
    if zone is not None:
        params["zone_id"] = str(zone)
    return stack.send(who, "GET", PATH, params=params)


def _coordinator(stack: FleetStack, place: Place, zone: uuid.UUID | None = None) -> Who:
    if zone is None:
        return stack.member(place.site, Role.COORDINATOR_SST)
    return stack.member(place.site, Role.COORDINATOR_SST, ScopeLevel.ZONE, zone)


def _seeded(stack: FleetStack, place: Place, zone: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Cinco minutos seguidos, dos observaciones y un minuto que nadie registró."""
    _minute(stack, place, zone, 600, 10_000)
    _minute(stack, place, zone, 601, 5_000, guard=60_000)
    _minute(stack, place, zone, 602, guard=60_000)
    _minute(stack, place, zone, 603, 2_000)
    _minute(stack, place, zone, 604, stopped=12_000, running=48_000, speed=80.0)
    pending = _observation(stack, place, zone, 600.2, 600.9)
    false_alarm = _observation(stack, place, zone, 601.1, 601.9, "false_positive", "discarded")
    return pending, false_alarm


def test_the_day_of_a_zone_comes_with_its_breakdown_and_its_observations(
    stack: FleetStack,
) -> None:
    place = _place(stack)
    zone = place.zones[0]
    pending, false_alarm = _seeded(stack, place, zone)
    who = _coordinator(stack, place)

    response = _get(stack, who, place.day, zone=zone)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    (served,) = body["zones"]
    (day,) = served["days"]
    totals = day["totals"]
    assert totals == served["totals"]
    assert (totals["measured_ms"], totals["exposure_ms"]) == (17_000, 12_000)
    assert (totals["pending_ms"], totals["unobserved_ms"]) == (10_000, 2_000)
    assert totals["false_alarm_ms"] == 5_000
    assert totals["running_ms"] == 288_000
    assert totals["exposure_ratio"] == pytest.approx(12_000 / 288_000)
    assert (totals["minutes_expected"], totals["minutes_received"]) == (1_440, 5)
    assert day["gaps"] == [{"from": 0, "to": 600}, {"from": 605, "to": 1_440}]
    assert day["stops"] == [{"at": 604, "duration_ms": 12_000}]
    assert day["active"] == [{"from": 0, "to": 1_440}]
    assert day["speed"] == {
        "start": 0,
        "step_minutes": 5,
        "values": [None] * 120 + [112.0],
        "running_mean": 112.0,
    }
    assert "no es una meta ni mide el desempeño de nadie" in body["usage_notice_es"]
    assert served["machine"] == {
        "threshold": 50.0,
        "unit": "m_per_min",
        "speed": {"code": "VEL", "unit": "m_per_min", "maximum": 200.0},
    }
    assert served["standard_es"] == CATALOG["standards"][0]["declared_text"]
    assert day["signals"] == [
        {
            "signal_code": "GUARDA-1",
            "asserted_ms": 120_000,
            "valid_ms": 300_000,
            "changes": 0,
            "active": [{"from": 601, "to": 603}],
        }
    ]
    assert [(o["finding_state_id"], o["state"], o["exposure_ms"]) for o in day["observations"]] == [
        (str(pending), "pending", 10_000),
        (str(false_alarm), "false_alarm", 5_000),
    ]
    assert [(p["at"], p["state"], p["observation"]) for p in day["presence"]] == [
        (600, "pending", 0),
        (601, "false_alarm", 1),
        (603, "unobserved", None),
    ]
    assert day["counts"]["registered"] == 2


def test_the_measured_time_matches_the_minute_by_minute(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _seeded(stack, place, zone)
    who = _coordinator(stack, place)
    params = {"from": place.at(0).isoformat(), "to": place.at(1_440).isoformat()}
    minutes = stack.send(who, "GET", f"/zones/{zone}/minutes", params=params).json()

    totals = _get(stack, who, place.day, zone=zone).json()["zones"][0]["totals"]

    assert totals["measured_ms"] == sum(p["presence_running_ms"] for p in minutes["points"])
    assert totals["running_ms"] == sum(p["running_ms"] for p in minutes["points"])
    assert totals["minutes_received"] == minutes["minutes_received"]


def test_the_zones_come_grouped_by_node_and_an_empty_one_is_not_hidden(stack: FleetStack) -> None:
    place = _place(stack)
    _minute(stack, place, place.zones[0], 10, 30_000)
    _minute(stack, place, place.zones[1], 10, 10_000, running=30_000)

    body = _get(stack, _coordinator(stack, place), place.day).json()

    assert {zone["zone_id"] for zone in body["zones"]} == {str(zone) for zone in place.zones}
    by_node = {node["node_id"]: node for node in body["nodes"]}
    assert set(by_node) == {str(place.node), None}
    node = by_node[str(place.node)]
    assert set(node["zone_ids"]) == {str(place.zones[0]), str(place.zones[1])}
    assert (node["totals"]["exposure_ms"], node["totals"]["running_ms"]) == (40_000, 60_000)
    assert node["totals"]["exposure_ratio"] == pytest.approx(2 / 3)
    assert (node["top_zone_id"], node["top_zone_share"]) == (str(place.zones[0]), 0.75)
    lonely = by_node[None]
    assert lonely["zone_ids"] == [str(place.zones[2])]
    assert lonely["totals"]["minutes_received"] == 0
    assert lonely["totals"]["exposure_ratio"] is None


def test_a_session_of_one_zone_sees_only_that_zone(stack: FleetStack) -> None:
    place = _place(stack)
    who = _coordinator(stack, place, place.zones[1])

    body = _get(stack, who, place.day).json()
    outside = _get(stack, who, place.day, zone=place.zones[0])

    assert [zone["zone_id"] for zone in body["zones"]] == [str(place.zones[1])]
    assert (outside.status_code, outside.json()["code"]) == (404, "not_found")


def test_a_zone_of_another_organization_and_a_missing_one_answer_the_same(
    stack: FleetStack,
) -> None:
    mine, theirs = _place(stack), _place(stack)
    who = _coordinator(stack, mine)

    foreign = _get(stack, who, mine.day, zone=theirs.zones[0])
    missing = _get(stack, who, mine.day, zone=uuid.uuid4())

    assert (foreign.status_code, foreign.json()["code"]) == (404, "not_found")
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    assert len(stack.audit(mine.site.organization_id, "authorization_denied")) == 2


def test_without_metrics_read_the_answer_is_not_found(stack: FleetStack) -> None:
    place = _place(stack)
    who = stack.member(place.site, Role.LINE_MANAGER)
    response = _get(stack, who, place.day)
    assert (response.status_code, response.json()["code"]) == (404, "not_found")


def test_the_observation_ids_need_findings_read(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``m_id_sin_permiso``: hoy los mismos roles tienen las dos claves; se prueba sola."""
    place = _place(stack)
    zone = place.zones[0]
    _seeded(stack, place, zone)

    def without_findings(context: Any, key: Any, resource: Any, **more: Any) -> Any:
        if key is PermissionKey.FINDINGS_READ:
            key = PermissionKey.AUDIT_READ
        return decide(context, key, resource, **more)

    monkeypatch.setattr(measured_service, "decide", without_findings)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert [o["finding_state_id"] for o in day["observations"]] == [None, None]
    assert [o["state"] for o in day["observations"]] == ["pending", "false_alarm"]


def test_a_single_occupancy_zone_comes_out_in_windows(stack: FleetStack) -> None:
    place = _place(stack, single=True)
    zone = place.zones[0]
    _seeded(stack, place, zone)

    (served,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"]
    (day,) = served["days"]

    assert (served["single_occupancy"], served["aggregation_minutes"]) == (True, 60)
    assert {(p["at"], p["observation"]) for p in day["presence"]} == {(600, None)}
    assert day["totals"]["measured_ms"] == 17_000
    assert (day["stops"], day["signals"], day["bands"], served["signals"]) == ([], [], [], [])
    assert {o["at"] for o in day["observations"]} == {600}
    assert all(o["started_at"].endswith(":00:00.000Z") for o in day["observations"])
    assert all(o["exposure_ms"] is None for o in day["observations"])


def test_a_zone_that_was_never_activated_says_so(stack: FleetStack) -> None:
    place = _place(stack, activated=False)
    zone = place.zones[0]
    _minute(stack, place, zone, 10, 4_000)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert day["active"] == []
    assert day["totals"]["unobserved_ms"] == 4_000


def test_the_range_goes_up_to_31_days_and_without_signals_after_a_week(stack: FleetStack) -> None:
    place = _place(stack)
    who = _coordinator(stack, place)
    zone = place.zones[0]
    _seeded(stack, place, zone)

    def ask(days: int) -> httpx.Response:
        return _get(stack, who, place.day - dt.timedelta(days=days - 1), place.day, zone)

    week, longer, month, too_long = ask(7), ask(8), ask(31), ask(32)
    assert [len(r.json()["zones"][0]["days"]) for r in (week, longer, month)] == [7, 8, 31]
    assert week.json()["zones"][0]["days"][-1]["signals"] != []
    assert longer.json()["zones"][0]["days"][-1]["signals"] is None
    assert month.json()["zones"][0]["totals"]["measured_ms"] == 17_000
    assert (too_long.status_code, too_long.json()["code"]) == (400, "period_too_long")


def test_too_many_zones_for_a_long_period_is_period_too_long(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = _place(stack)
    monkeypatch.setattr(measured_service, "MAX_ZONE_DAYS", 5)
    who = _coordinator(stack, place)
    assert _get(stack, who, place.day).status_code == 200
    two_days = _get(stack, who, place.day - dt.timedelta(days=1), place.day)
    assert (two_days.status_code, two_days.json()["code"]) == (400, "period_too_long")


@pytest.mark.parametrize(
    ("first", "last"),
    [
        ("2026-03-02", "2026-03-01"),
        ("2026-02-30", "2026-03-01"),
        ("9999-12-31", "9999-12-31"),
        ("0001-01-01", "0001-01-01"),
    ],
)
def test_an_impossible_period_is_invalid(stack: FleetStack, first: str, last: str) -> None:
    place = _place(stack)
    params = {"from": first, "to": last}
    response = stack.send(_coordinator(stack, place), "GET", PATH, params=params)
    assert (response.status_code, response.json()["code"]) == (400, "invalid_request")


def test_the_bands_come_from_the_shift_schedule_without_its_codes(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 400, 9_000)
    stack.execute(
        "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
        " effective_from, set_by, reason_es, created_at) VALUES ($1, $2, 1, $3, $4, $5,"
        " 'Horario de turnos sintético de la planta', $4)",
        place.site.organization_id,
        place.plant,
        json.dumps(
            [
                {"code": "TURNO-A", "start_local": "06:00", "end_local": "18:00"},
                {"code": "TURNO-B", "start_local": "18:00", "end_local": "06:00"},
            ]
        ),
        place.at(-10_000),
        stack.authz.operator_id,
    )
    response = _get(stack, _coordinator(stack, place), place.day, zone=zone)
    (day,) = response.json()["zones"][0]["days"]
    assert day["bands"] == [
        {"from": 0, "to": 360, "exposure_ms": 0},
        {"from": 360, "to": 1_080, "exposure_ms": 9_000},
        {"from": 1_080, "to": 1_440, "exposure_ms": 0},
    ]
    assert "TURNO" not in response.text
