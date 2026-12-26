"""La exposición medida por zona y día contra PostgreSQL 16 (A-139; BR-LAZ-06, BR-NUC-09).

La aplicación real (``create_app`` con la cadena fija y ``ContextAuthorizer``) con
``MeasuredExposure`` como ``vigia_app`` y ``PostgresCatalogQuery``. Las filas del minuto, de los
episodios, de las compuertas y del horario se siembran directamente (como superusuario).

- **Cifras**: lo medido coincide con ``GET /zones/{zone_id}/minutes`` del mismo día, y las falsas
  alarmas salen aparte;
- **Permisos y aislamiento**: zona de otra organización o fuera de alcance, ``not_found``; sin
  ``zone_id``, solo las zonas de la sesión; ``finding_state_id`` es ``null`` sin ``findings.read``;
- **Unipersonal**: en sus ventanas, sin bajadas, señales ni vínculos, también por la marca de un
  hallazgo del periodo aunque la zona ya no la tenga;
- **Tope**: 31 días, y ``to`` anterior a ``from`` es ``invalid_request``.

Solo datos generados.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import threading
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
from vigia_platform.accreditation.adapters.http import measured_routes
from vigia_platform.accreditation.adapters.http.services import (
    ACCREDITATION_STATE_KEY,
    AccreditationHttp,
)
from vigia_platform.accreditation.exposure.service import ExposureService
from vigia_platform.accreditation.measured import service as measured_service
from vigia_platform.accreditation.measured.service import MeasuredExposure
from vigia_platform.catalog.adapters.postgres.catalog_query import PostgresCatalogQuery
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.fleet.adapters.http.zone_minutes import ZONE_INDICATORS_STATE_KEY
from vigia_platform.fleet.application.zone_indicators import ZoneIndicators
from vigia_platform.identity.authz.authorize import decide
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.loop.adapters.http.services import LOOP_STATE_KEY, LoopHttp
from vigia_platform.loop.application.history import ClosedFindingsService
from vigia_platform.loop.application.inbox import InboxService
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.shared.context import Role, ScopeLevel
from vigia_platform.shared.cpu_pool import CpuPool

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
        pool = CpuPool(clock, max_workers=2)
        ports = catalog_query_ports(built.database)
        measured = MeasuredExposure(
            database=built.database,
            authorizer=built.authz.authorizer,
            catalog=catalog,
            # A-154, E5: la exposición pliega la serie del indicador mensual, con la cobertura real.
            exposure=ExposureService(
                database=built.database,
                authorizer=built.authz.authorizer,
                catalog=ports.catalog,
                gates=ports.gates,
                coverage=CoverageService(
                    database=built.database, audit=built.authz.sessions.audit, clock=clock
                ),
                settings=PostgresLoopConfigurationRepository(built.database),
                clock=clock,
            ),
            clock=clock,
            pool=pool,
        )
        setattr(built.app.state, ACCREDITATION_STATE_KEY, AccreditationHttp(measured=measured))
        # Las listas del lazo dicen la misma exposición que el día de la zona (A-141).
        loop = LoopHttp(
            inbox=InboxService(database=built.database, authorizer=built.authz.authorizer),
            history=ClosedFindingsService(
                database=built.database, authorizer=built.authz.authorizer
            ),
        )
        setattr(built.app.state, LOOP_STATE_KEY, loop)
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
        try:
            yield built
        finally:
            pool.shutdown()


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


def _place(
    stack: FleetStack,
    *,
    single: bool = False,
    gates: tuple[str, ...] = ("mounting", "usage"),
    window: int = 60,
) -> Place:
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
            " ARRAY['standards'], $6, '{}', $7, $8, gen_random_uuid())",
            *common,
            old,
            operator,
            json.dumps(CATALOG),
            single and index == 0,
            window,
        )
        for gate in gates:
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


def _crossing(place: Place, marked: int) -> Place:
    """El día del sitio, o uno de los anteriores, en que la ventana de ``marked`` minutos que
    contiene las 00:05 empieza la víspera. La rejilla es fija y 1 440 no es múltiplo de 47: según la
    fecha, la ventana de 47 minutos de las 00:05 empieza justo después de medianoche (6 de cada 47
    días), y la prueba no probaría lo que dice. Cada día atrás corre la rejilla 30 minutos."""
    for back in range(4):
        day = dataclasses.replace(place, day=place.day - dt.timedelta(days=back))
        if bucket_start(day.at(5), marked) < day.at(0):
            return day
    raise AssertionError(f"ninguna ventana de {marked} minutos cruza la medianoche")


def _minute(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    offset: int,
    presence: int = 0,
    *,
    running: int = 60_000,
    stopped: int = 0,
    missing: int = 0,
    speed: float = 120.0,
    guard: int = 0,
    guard_changes: int = 0,
    invalid: int = 0,
    changes: int | None = None,
    close: str | None = None,
    node: uuid.UUID | None = None,
) -> None:
    """``missing``: lo que no llegó de un minuto a medias, que el nodo no dice en ningún campo.
    ``invalid``, ``changes`` y ``close`` fijan lo mismo en las dos señales."""
    moment = place.at(offset)
    common = (place.site.organization_id, place.plant, zone, node or place.node, moment)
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
    signals = (
        (RUN, "RUN", 60_000 - stopped - missing, 2 if stopped else 0),
        (GUARD, "GUARDA-1", guard, guard_changes),
    )
    for signal_id, code, asserted, moved in signals:
        stack.execute(
            "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, zone_id, node_id,"
            " minute, row_id, received_at, signal_id, signal_code, value_at_close, asserted_ms,"
            " invalid_ms, changes, asserted_running_ms, deasserts_while_running)"
            " VALUES ($1, $2, $3, $4, $5, gen_random_uuid(), $5, $6, $7, $10, $8, $11, $9,"
            " 0, 0)",
            *common,
            signal_id,
            code,
            asserted,
            moved if changes is None else changes,
            close or ("asserted" if asserted else "deasserted"),
            invalid,
        )


def _observation(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    start: float,
    end: float,
    outcome: str | None = None,
    lifecycle: str = "received",
    *,
    marked: int | None = None,
) -> uuid.UUID:
    """Un episodio con su fila de estado; devuelve ``finding_state_id``. ``marked``: la ventana con
    que la zona era unipersonal al ocurrir."""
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
        " single_occupancy_zone, aggregation_window_minutes, occurred_at_exact,"
        " occurred_at_bucket, last_event_id, last_record_id, projection_updated_at,"
        " projection_digest)"
        " VALUES ($1, $2, $3, $4, 'finding', $5, gen_random_uuid(), 'coexistence', 'tier_1', $6,"
        " 1, $7, $8, $9, 'observable', 'approved', $11, $12, $10, $10, gen_random_uuid(),"
        " gen_random_uuid(), $10, repeat('a', 64))",
        state,
        *common,
        episode,
        STANDARD,
        lifecycle,
        outcome,
        0 if outcome is None else 1,
        place.at(start),
        marked is not None,
        marked or 60,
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


def test_zones_without_a_node_come_without_a_joint_ratio(stack: FleetStack) -> None:
    """``m_sin_nodo_junto``: no son la misma máquina."""
    place = _place(stack)
    stack.execute(
        "UPDATE identity.zone_node_assignment SET unassigned_at = $2 WHERE plant_id = $1",
        place.plant,
        place.at(0),
    )
    _minute(stack, place, place.zones[0], 10, 30_000)
    _minute(stack, place, place.zones[1], 10, 12_000)
    (loose,) = _get(stack, _coordinator(stack, place), place.day).json()["nodes"]
    assert (loose["node_id"], len(loose["zone_ids"])) == (None, 3)
    assert loose["totals"]["exposure_ratio"] is None
    assert loose["totals"]["exposure_ms"] == 42_000
    # Los minutos, de las que mandaron alguno: la muda no los deja en cero.
    assert loose["totals"]["minutes_received"] == 1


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


@pytest.mark.parametrize(("marked", "window"), [(60, 600), (120, 540)])
def test_a_finding_marked_as_single_occupancy_never_comes_out_with_its_time(
    stack: FleetStack, marked: int, window: int
) -> None:
    """``m_marca_del_hallazgo``: la zona ya no es unipersonal, pero lo era cuando ocurrió
    (BR-LAZ-06). Toda la zona sale en ventanas en esa respuesta, no solo su observación."""
    place = _place(stack)
    zone, other = place.zones[:2]
    _seeded(stack, place, zone)
    _seeded(stack, place, other)
    _observation(stack, place, zone, 603.2, 603.8, marked=marked)
    who = _coordinator(stack, place)

    for response in (_get(stack, who, place.day, zone=zone), _get(stack, who, place.day)):
        served = next(z for z in response.json()["zones"] if z["zone_id"] == str(zone))
        (day,) = served["days"]
        assert (served["single_occupancy"], served["aggregation_minutes"]) == (True, marked)
        assert {p["at"] for p in day["presence"]} == {window}
        assert {o["at"] for o in day["observations"]} == {window}
        assert len(day["observations"]) == 3
        assert all(o["started_at"].endswith(":00:00.000Z") for o in day["observations"])
        assert (day["stops"], day["signals"], day["bands"], served["signals"]) == ([], [], [], [])
        assert day["totals"]["measured_ms"] == 17_000
    # La otra zona no lleva la marca, y otro día de la misma tampoco.
    both = _get(stack, who, place.day).json()["zones"]
    assert [z["single_occupancy"] for z in both if z["zone_id"] != str(zone)] == [False, False]
    before = _get(stack, who, place.day - dt.timedelta(days=1), zone=zone).json()["zones"][0]
    assert before["single_occupancy"] is False


def test_the_minute_by_minute_follows_the_mark_of_its_findings_too(stack: FleetStack) -> None:
    """``m_marca_en_los_minutos``: la misma regla en ``GET /zones/{zone_id}/minutes``. Cuenta el día
    local entero: los minutos de al lado, al detalle, dirían por diferencia el del hallazgo."""
    place = _place(stack)
    zone, other = place.zones[:2]
    for each in (zone, other):
        _seeded(stack, place, each)
    _observation(stack, place, zone, 603.2, 603.8, marked=60)
    who = _coordinator(stack, place)

    def ask(where: uuid.UUID, first: float, last: float) -> httpx.Response:
        params = {"from": place.at(first).isoformat(), "to": place.at(last).isoformat()}
        return stack.send(who, "GET", f"/zones/{where}/minutes", params=params)

    served = ask(zone, 0, 1_440).json()
    assert (served["single_occupancy"], served["aggregation_minutes"]) == (True, 60)
    assert [point["minute"][-14:] for point in served["points"]] == ["T15:00:00.000Z"]
    beside = ask(zone, 0, 603)
    assert (beside.status_code, beside.json()["detail_code"]) == (
        400,
        "fleet_minutes_window_not_aligned",
    )
    # Tampoco un rato del mismo día que la ventana del hallazgo no toca.
    assert ask(zone, 0, 63).status_code == 400
    assert ask(zone, 0, 300).json()["aggregation_minutes"] == 60
    # Ni la otra zona ni otro día de la misma llevan la marca.
    assert ask(other, 0, 603).json()["aggregation_minutes"] == 1
    assert ask(zone, -1_440, -700).json()["single_occupancy"] is False


def test_the_minute_by_minute_uses_the_widest_window(stack: FleetStack) -> None:
    place = _place(stack, single=True)
    zone = place.zones[0]
    _seeded(stack, place, zone)
    _observation(stack, place, zone, 603.2, 603.8, marked=480)
    params = {"from": place.at(180).isoformat(), "to": place.at(1_140).isoformat()}
    served = stack.send(
        _coordinator(stack, place), "GET", f"/zones/{zone}/minutes", params=params
    ).json()
    assert served["aggregation_minutes"] == 480


def test_a_marked_finding_of_the_next_day_does_not_group_the_day_before(stack: FleetStack) -> None:
    """``m_marca_de_otro_dia``: de madrugada se lee algo más allá del día, por si hay ventanas."""
    place = _place(stack)
    zone = place.zones[0]
    _observation(stack, place, zone, 100.0, 101.0, marked=60)
    who = _coordinator(stack, place)
    served = [
        _get(stack, who, place.day + dt.timedelta(days=days), zone=zone).json()["zones"][0]
        for days in (-1, 0, 1)
    ]
    assert [each["single_occupancy"] for each in served] == [False, True, False]


@pytest.mark.parametrize("marked", [120, 480, 47])
def test_the_window_of_a_marked_finding_that_crosses_midnight_groups_both_days(
    stack: FleetStack, marked: int
) -> None:
    """``m_marca_por_la_hora``: a las 00:05, con una ventana que empieza el día anterior. La
    observación sale en el día de su ventana, y los dos días, agregados: comparar el uno con el otro
    no dice de qué lado de la medianoche ocurrió."""
    place = _crossing(_place(stack), marked)
    zone = place.zones[0]
    _minute(stack, place, zone, 5, 7_000)
    _observation(stack, place, zone, 5.0, 5.5, marked=marked)
    who = _coordinator(stack, place)
    before = place.day - dt.timedelta(days=1)
    (eve,) = _get(stack, who, before, zone=zone).json()["zones"]
    (same,) = _get(stack, who, place.day, zone=zone).json()["zones"]
    (both,) = _get(stack, who, before, place.day, zone=zone).json()["zones"]

    assert [each["single_occupancy"] for each in (eve, same, both)] == [True, True, True]
    assert [len(each["days"][0]["observations"]) for each in (eve, same)] == [1, 0]
    assert [each["totals"]["measured_ms"] for each in (eve, same, both)] == [7_000, 0, 7_000]
    assert both["days"] == [eve["days"][0], same["days"][0]]


@pytest.mark.parametrize("marked", [120, 480, 47])
def test_the_minute_by_minute_groups_the_eve_of_a_window_that_crosses_midnight(
    stack: FleetStack, marked: int
) -> None:
    """``m_minutos_por_la_hora``: la misma regla en ``GET /zones/{zone_id}/minutes``. Con la hora
    del hallazgo (00:05) y no su ventana, la víspera salía al minuto y, restada de la ventana, decía
    de qué lado de la medianoche ocurrió."""
    place = _crossing(_place(stack), marked)
    zone = place.zones[0]
    _minute(stack, place, zone, 5, 7_000)
    _minute(stack, place, zone, -3, 4_000)
    _observation(stack, place, zone, 5.0, 5.5, marked=marked)
    who = _coordinator(stack, place)

    def ask(first: dt.datetime, last: dt.datetime) -> httpx.Response:
        params = {"from": first.isoformat(), "to": last.isoformat()}
        return stack.send(who, "GET", f"/zones/{zone}/minutes", params=params)

    crossing = bucket_start(place.at(5), marked)
    assert crossing < place.at(0)
    # Un minuto suelto de la víspera, o la víspera hasta medianoche: no se sirven.
    for first in (-3, -1_440):
        refused = ask(place.at(first), place.at(0))
        assert (refused.status_code, refused.json().get("detail_code")) == (
            400,
            "fleet_minutes_window_not_aligned",
        )
    width = dt.timedelta(minutes=marked)
    for first, received in ((crossing - width, 0), (crossing, 2)):
        served = ask(first, first + width).json()
        assert (served["single_occupancy"], served["aggregation_minutes"]) == (True, marked)
        assert served["minutes_received"] == received
    # La ventana no toca el día siguiente ni el anterior a la víspera.
    for day in (1, -2):
        free = ask(place.at(1_440 * day + 3), place.at(1_440 * day + 4)).json()
        assert (free["single_occupancy"], free["aggregation_minutes"]) == (False, 1)


def test_the_widest_window_applies_when_the_zone_and_the_finding_differ(stack: FleetStack) -> None:
    """``m_ventana_de_la_zona``: con la ventana menor se sabría más de lo que el hallazgo admite."""
    place = _place(stack, single=True)
    zone = place.zones[0]
    _seeded(stack, place, zone)
    _observation(stack, place, zone, 603.2, 603.8, marked=480)
    who = _coordinator(stack, place)
    (served,) = _get(stack, who, place.day, zone=zone).json()["zones"]
    assert served["aggregation_minutes"] == 480
    # Las ventanas de 480 minutos empiezan a las 03:00, 11:00 y 19:00 de Bogotá.
    assert {o["at"] for o in served["days"][0]["observations"]} == {180}


def test_a_window_that_crosses_midnight_comes_out_whole_in_its_day(stack: FleetStack) -> None:
    """``m_ventana_cortada``: la de las 19:00 a las 03:00 es del día en que empieza, con los minutos
    de después de medianoche, y del siguiente no sale."""
    place = _place(stack, single=True, window=480)
    zone = place.zones[0]
    _minute(stack, place, zone, 1_200, 1_000)
    _minute(stack, place, zone, 1_500, 2_000)
    who = _coordinator(stack, place)
    (day,) = _get(stack, who, place.day, zone=zone).json()["zones"][0]["days"]
    assert [(p["at"], p["measured_ms"]) for p in day["presence"]] == [(1_140, 3_000)]
    after = _get(stack, who, place.day + dt.timedelta(days=1), zone=zone)
    assert after.json()["zones"][0]["totals"]["measured_ms"] == 0


def test_a_window_is_served_an_hour_after_it_closes(stack: FleetStack) -> None:
    """``m_sin_margen``: con la ventana recién cerrada, dos peticiones seguidas se restan y dan el
    minuto que llegó tarde (``CLOSED_GRACE``)."""
    place = _place(stack, single=True)
    zone = place.zones[0]
    now = stack.authz.now()
    recent = now.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=1)
    today = dataclasses.replace(place, day=recent.astimezone(BOGOTA).date())
    offset = (recent - today.at(0)) // dt.timedelta(minutes=1)
    _minute(stack, today, zone, offset + 5, 7_000)
    _minute(stack, today, zone, offset - 120 + 5, 4_000)
    who = _coordinator(stack, place)

    def served() -> dict[int, int]:
        (found,) = _get(stack, who, today.day, zone=zone).json()["zones"][0]["days"]
        return {p["at"]: p["measured_ms"] for p in found["presence"]}

    assert offset not in served()
    # La de dos horas antes ya pasó su margen (si todavía es del mismo día local).
    assert served() == ({offset - 120: 4_000} if offset >= 120 else {})


def test_an_episode_that_crosses_midnight_owns_its_minutes_on_both_days(stack: FleetStack) -> None:
    """``m_solo_los_que_empiezan``: la consulta trae también el que empezó el día anterior."""
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, -1, 3_000)
    _minute(stack, place, zone, 1, 5_000)
    _observation(stack, place, zone, -2.0, 3.0, "confirmed")
    who = _coordinator(stack, place)
    for day, measured in ((place.day, 5_000), (place.day - dt.timedelta(days=1), 3_000)):
        totals = _get(stack, who, day, zone=zone).json()["zones"][0]["totals"]
        assert (totals["confirmed_ms"], totals["unobserved_ms"]) == (measured, 0)


def test_the_same_minute_from_two_nodes_is_added(stack: FleetStack) -> None:
    """``m_dos_nodos_el_mayor``: al cambiar de nodo, cada uno vio una parte del minuto."""
    place = _place(stack)
    zone = place.zones[0]
    second = uuid.uuid4()
    stack.execute(
        "INSERT INTO identity.node_identity (node_id, organization_id, plant_id, code, status,"
        " created_at) VALUES ($1, $2, $3, $4, 'enrolled', $5)",
        second,
        place.site.organization_id,
        place.plant,
        f"ND-{second.hex[:12].upper()}",
        place.at(0),
    )
    _minute(stack, place, zone, 600, 10_000, running=20_000)
    _minute(stack, place, zone, 600, 4_000, running=30_000, node=second)
    totals = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "totals"
    ]
    assert (totals["measured_ms"], totals["running_ms"]) == (14_000, 50_000)
    assert totals["minutes_received"] == 1


def test_the_hours_are_those_of_the_plant(stack: FleetStack) -> None:
    """``m_hora_corrida``: lo medido a las 10:00 es de la hora 10."""
    place = _place(stack)
    zone = place.zones[0]
    _seeded(stack, place, zone)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert [hour["hour"] for hour in day["hours"]] == list(range(24))
    assert {h["hour"]: h["exposure_ms"] for h in day["hours"] if h["minutes_received"]} == {
        10: 12_000
    }
    assert {hour["minutes_expected"] for hour in day["hours"]} == {60}


def test_the_catalog_is_the_one_in_force_on_that_day(stack: FleetStack) -> None:
    """``m_catalogo_de_ahora``: un umbral cambiado después no reescribe lo que ya pasó."""
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 600, 1_000)
    newer = json.loads(json.dumps(CATALOG))
    newer["signals"][0]["analog_threshold"]["asserted_above"] = 80.0
    newer["standards"][0]["declared_text"] = "Estándar sintético posterior."
    stack.execute(
        "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
        " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
        " payload, envelope, single_occupancy, aggregation_window_minutes, ledger_record_id)"
        " VALUES ($1, $2, $3, 2, $4, $5, 'administrator', 'Otro catálogo sintético de la zona',"
        " ARRAY['standards'], $6, '{}', false, 60, gen_random_uuid())",
        place.site.organization_id,
        place.plant,
        zone,
        place.at(3 * 1_440),
        stack.authz.operator_id,
        json.dumps(newer),
    )
    who = _coordinator(stack, place)
    (then,) = _get(stack, who, place.day, zone=zone).json()["zones"]
    (later,) = _get(stack, who, place.day + dt.timedelta(days=5), zone=zone).json()["zones"]
    assert (then["machine"]["threshold"], later["machine"]["threshold"]) == (50.0, 80.0)
    assert then["standard_es"] == CATALOG["standards"][0]["declared_text"]


def test_a_zone_is_active_only_with_its_mounting_and_its_usage(stack: FleetStack) -> None:
    """``m_activa_sin_montaje``: con el uso aprobado y el montaje desde las 08:00, desde ahí."""
    place = _place(stack, gates=("usage",))
    zone = place.zones[0]
    _minute(stack, place, zone, 10, 4_000)
    stack.execute(
        "INSERT INTO catalog.gate_state_history (organization_id, plant_id, zone_id, gate,"
        " status, effective_from, decided_by, ledger_record_id, record_id)"
        " VALUES ($1, $2, $3, 'mounting', 'approved', $4, $5, gen_random_uuid(),"
        " gen_random_uuid())",
        place.site.organization_id,
        place.plant,
        zone,
        place.at(480),
        stack.authz.operator_id,
    )
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert day["active"] == [{"from": 480, "to": 1_440}]


def test_only_the_energy_signal_stops_the_machine(stack: FleetStack) -> None:
    """``m_bajada_de_otra_señal``: un resguardo que se abre y se cierra no es una bajada."""
    place = _place(stack)
    zone = place.zones[0]
    for offset in (600, 601, 602):
        _minute(stack, place, zone, offset, guard=30_000, guard_changes=2)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert day["stops"] == []
    assert day["signals"][0]["changes"] == 6


def test_a_minute_that_came_in_part_is_not_a_stop_nor_a_move(stack: FleetStack) -> None:
    """``m_minuto_a_medias``: el nodo cortó y volvió. Del minuto llegaron 46 s con la máquina en
    marcha y el resguardo puesto: no es una bajada, y el resguardo no se movió."""
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 600, guard=60_000)
    _minute(stack, place, zone, 601, missing=14_000, running=46_000, guard=46_000)
    _minute(stack, place, zone, 603, missing=41_000, running=19_000, guard=19_000)
    _minute(stack, place, zone, 604, guard=60_000)
    _minute(stack, place, zone, 605, stopped=27_000, running=33_000, guard=60_000)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert day["stops"] == [{"at": 605, "duration_ms": 27_000}]
    (guard,) = day["signals"]
    assert (guard["asserted_ms"], guard["valid_ms"], guard["changes"]) == (245_000, 245_000, 0)


def test_a_stop_hidden_by_a_lost_reading_is_still_a_stop(stack: FleetStack) -> None:
    """``m_cierre_en_parada``: 20 s en marcha, 1 s sin lectura y 39 s parada, sin cambio contado. El
    cierre lo prueba, y el resguardo, con la misma lectura, se movió."""
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 600, guard=60_000)
    lost: dict[str, Any] = {"invalid": 1_000, "changes": 0, "close": "deasserted"}
    _minute(stack, place, zone, 601, stopped=40_000, running=20_000, guard=20_000, **lost)
    _minute(stack, place, zone, 602, guard=60_000)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert day["stops"] == [{"at": 601, "duration_ms": 39_000}]
    (guard,) = day["signals"]
    assert (guard["asserted_ms"], guard["valid_ms"]) == (140_000, 179_000)


def test_the_end_of_a_cut_without_reading_is_not_a_stop(stack: FleetStack) -> None:
    """``m_parada_sin_prueba``: el nodo volvió al final del minuto, todavía sin lectura."""
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 600)
    back: dict[str, Any] = {"invalid": 1_500, "changes": 0, "close": "unknown"}
    _minute(stack, place, zone, 601, stopped=60_000, running=0, **back)
    _minute(stack, place, zone, 602)
    # Dentro de una parada larga, un minuto así no la parte en dos.
    for offset in (603, 604, 606):
        _minute(stack, place, zone, offset, stopped=60_000, running=0, changes=0)
    _minute(stack, place, zone, 605, stopped=60_000, running=0, **back)
    _minute(stack, place, zone, 607)
    (day,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"][0][
        "days"
    ]
    assert day["stops"] == [{"at": 603, "duration_ms": 238_500}]


def test_a_zone_that_was_never_activated_says_so(stack: FleetStack) -> None:
    place = _place(stack, gates=("mounting",))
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


def test_the_minutes_at_the_edge_of_each_read_are_not_lost(stack: FleetStack) -> None:
    """``m_tramo_con_hueco``: un mes se lee por tramos de dos días de una zona; el primer y el
    último minuto de cada uno también cuentan, una vez."""
    place = _place(stack)
    zone = place.zones[0]
    for offset in (-1, 0, 1_439, 1_440, 2 * 1_440 - 1, 2 * 1_440, 4 * 1_440):
        _minute(stack, place, zone, offset, 1_000)
    last = place.day + dt.timedelta(days=4)
    response = _get(stack, _coordinator(stack, place), place.day, last, zone)
    totals = response.json()["zones"][0]["totals"]
    assert (totals["minutes_received"], totals["measured_ms"]) == (6, 6_000)


def test_the_calculation_never_runs_in_the_event_loop(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``m_calculo_en_el_bucle``: la misma API atiende a los nodos, y un mes la pararía casi un
    segundo. El cálculo de cada zona y la respuesta van al pool de CPU."""
    place = _place(stack)
    threads: list[str] = []

    def noted(function: Any) -> Any:
        def call(*args: Any, **more: Any) -> Any:
            threads.append(threading.current_thread().name)
            return function(*args, **more)

        return call

    monkeypatch.setattr(measured_service, "day_report", noted(measured_service.day_report))
    monkeypatch.setattr(measured_routes, "measured_view", noted(measured_routes.measured_view))
    assert _get(stack, _coordinator(stack, place), place.day).status_code == 200
    assert len(threads) == 4
    assert all(name.startswith("vigia-cpu") for name in threads)


def test_too_many_zones_for_a_long_period_is_period_too_long(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert measured_service.MAX_ZONE_DAYS == 62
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


# --- las listas del lazo (A-141) -----------------------------------------------------------------


def _listed(stack: FleetStack, who: Who) -> dict[str, int | None]:
    """La exposición que dicen la bandeja y el histórico, por observación."""
    found: dict[str, int | None] = {}
    for path in ("/loop/findings", "/loop/closed-findings"):
        response = stack.send(who, "GET", path, params={"limit": "200"})
        assert response.status_code == 200, response.text
        assert response.json()["next_cursor"] is None
        found |= {
            item["finding_state_id"]: item["exposure_ms"] for item in response.json()["items"]
        }
    return found


def test_the_lists_say_the_exposure_of_the_day(stack: FleetStack) -> None:
    """El oráculo es el día de la zona: también con dos observaciones en el mismo minuto, con una de
    riesgo controlado encima y con una que dura varios minutos."""
    place = _place(stack)
    zone, other = place.zones[0], place.zones[1]
    for offset, presence in (
        (600, 10_000),
        (601, 5_000),
        (603, 2_000),
        (610, 7_000),
        (620, 9_000),
        (630, 4_000),
        (631, 60_000),
        (632, 30_000),
        (640, 1_000),
    ):
        _minute(stack, place, zone, offset, presence)
        _minute(stack, place, other, offset, 800)
    _observation(stack, place, zone, 600.2, 600.9)
    _observation(stack, place, zone, 601.0, 601.0, "confirmed", "open")
    # Dos en el mismo minuto: es de la más cercana a su centro.
    _observation(stack, place, zone, 610.05, 610.1)
    _observation(stack, place, zone, 610.45, 610.6, "false_positive", "discarded")
    # La de riesgo controlado cede el minuto, aunque esté más cerca del centro.
    _observation(stack, place, zone, 620.4, 620.6, "controlled_risk", "controlled_risk")
    _observation(stack, place, zone, 620.7, 620.9, "confirmed", "closed")
    _observation(stack, place, zone, 630.5, 632.7, "confirmed", "action_assigned")
    # Esta empezó más cerca del centro del minuto, pero la larga lo cubre: es de la larga.
    _observation(stack, place, zone, 632.9, 632.95)
    _observation(stack, place, zone, 640.1, 640.2, "controlled_risk", "controlled_risk")
    unmeasured = _observation(stack, place, zone, 700.1, 700.2)
    who = _coordinator(stack, place)

    (served,) = _get(stack, who, place.day, zone=zone).json()["zones"]
    (day,) = served["days"]
    expected = {o["finding_state_id"]: o["exposure_ms"] or None for o in day["observations"]}
    assert len(expected) == 10 and len({*expected.values()}) >= 7
    assert expected[str(unmeasured)] is None
    assert _listed(stack, who) == expected

    summary = stack.send(who, "GET", "/loop/closed-findings/summary").json()
    assert summary["controlled_days"] == [
        {
            "day": place.day.isoformat(),
            "plant_id": str(place.plant),
            "zone_id": str(zone),
            "count": 2,
            "exposure_ms": day["totals"]["controlled_ms"],
            # Esta pila no conecta la serie al historial (A-154, E5): «sin dato», nunca 0.
            "controlled_ms": None,
        }
    ]
    assert day["totals"]["controlled_ms"] == 1_000


def test_the_lists_never_say_the_exposure_of_a_single_occupancy_zone(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[0]
    for offset in (600, 660):
        _minute(stack, place, zone, offset, 10_000)
    _observation(stack, place, zone, 600.2, 600.9, marked=60)
    _observation(stack, place, zone, 660.2, 660.9, "controlled_risk", "controlled_risk", marked=60)
    who = _coordinator(stack, place)
    assert list(_listed(stack, who).values()) == [None, None]
    (day,) = stack.send(who, "GET", "/loop/closed-findings/summary").json()["controlled_days"]
    assert (day["count"], day["exposure_ms"]) == (1, None)
