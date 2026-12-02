# ruff: noqa: F811 - ``api`` es la fixture importada del arnés de administración
"""``GET`` y ``PUT /plants/{plant_id}/shift-schedule`` de extremo a extremo (TASK-618).

La aplicación real con el arnés de administración (``tests/examples/test_admin_routes.py``) y el
servicio del horario en ``app.state`` con un escritor que conoce los tipos de U-02 y de la flota.
Criterios de TASK-618:

- un ``PUT`` válido deja la versión 1 con sus franjas y ``plant_shift_schedule_set`` (usuario,
  motivo y versión) en la cadena de la planta; el ``GET`` la devuelve; sin horario,
  ``configured = false`` (nunca un turno inventado);
- **validación**: huecos, solapes, más de 16 h o un ``effective_from`` pasado: ``400`` y ninguna
  versión nueva;
- **permisos**: sin ``organization.settings``, ``not_found`` (BR-NUC-09: la plataforma nunca
  responde ``forbidden`` por permisos; la tarea decía ``403``); otra organización, ``not_found``.
  Mutación ``m_sin_permiso``: la detectan ``test_the_routes_declare_their_keys`` y la prueba de
  aislamiento por ruta;
- dos ``PUT`` a la vez dejan las versiones 1 y 2 (candado de la planta).

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, Final

import httpx
import pytest

from tests.examples.test_admin_routes import (
    SAME_ORIGIN,
    Api,
    api,  # noqa: F401 - fixture del arnés de administración
)
from tests.factories import make_context
from tests.hierarchy_support import NoStorage
from tests.integration.test_areas import Client, records
from tests.writer_support import save_record_types
from vigia_platform.fleet.adapters.http.shift_schedule import SHIFT_SCHEDULE_STATE_KEY
from vigia_platform.fleet.application.shift_summary import ShiftScheduleService
from vigia_platform.fleet.record_types import register_fleet_record_types
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import EscritorExpediente
from vigia_platform.ledger.evidence import EvidenceVerifier
from vigia_platform.ledger.record_types.u02 import U02_RECORD_TYPES
from vigia_platform.ledger.registry import RecordTypeRegistry
from vigia_platform.shared.api.declarations import iter_declared_routes
from vigia_platform.shared.context import ActorKind, Role, ScopeLevel
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

GACHANCIPA: Final = [
    {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
    {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
    {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
]
REASON: Final = "Turnos de la planta acordados con producción"


@pytest.fixture(scope="module")
def shifts(api: Api) -> Iterator[Api]:
    """El arnés con el servicio del horario instalado (y los tipos de la flota en la base)."""
    env = api.env
    sessions = env.authz.sessions
    fleet = RecordTypeRegistry()
    register_fleet_record_types(fleet)
    registry = RecordTypeRegistry()
    for definition in U02_RECORD_TYPES:
        registry.register(definition)
    register_fleet_record_types(registry)

    async def synchronize() -> None:
        async with sessions.database.transaction(make_context(kind=ActorKind.SYSTEM)) as tx:
            await save_record_types(tx, fleet)

    env.run(synchronize())
    registry.seal()
    writer = EscritorExpediente(
        database=sessions.database,
        registry=registry,
        free_text=env.deps.free_text,
        evidence=EvidenceVerifier(NoStorage(), sessions.clock),
        outbox=sessions.outbox,
        clock=sessions.clock,
    )
    setattr(
        api.app.state,
        SHIFT_SCHEDULE_STATE_KEY,
        ShiftScheduleService(
            database=sessions.database,
            writer=writer,
            authorizer=env.authz.authorizer,
            free_text=env.deps.free_text,
            clock=sessions.clock,
        ),
    )
    yield api


def _body(**changes: Any) -> dict[str, Any]:
    return {"shifts": GACHANCIPA, "reason_es": REASON, **changes}


def _code(response: httpx.Response) -> str:
    code: str = response.json()["code"]
    return code


def _versions(api: Api, plant_id: str) -> list[int]:
    return [
        row["version"]
        for row in api.fetch(
            "SELECT version FROM fleet.plant_shift_schedule WHERE plant_id = $1 ORDER BY version",
            uuid.UUID(plant_id),
        )
    ]


def test_a_schedule_is_set_with_its_record_and_read_back(shifts: Api) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    empty = client.call("GET", f"/plants/{plant_id}/shift-schedule")
    assert empty.status_code == 200, empty.text
    assert empty.json()["configured"] is False
    assert (empty.json()["current"], empty.json()["pending"]) == (None, None)
    assert empty.json()["timezone"] == "America/Bogota"
    put = client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body())
    assert put.status_code == 200, put.text
    current = put.json()["current"]
    assert current["version"] == 1
    assert [shift["label"] for shift in current["shifts"]] == [
        "06:00-14:00",
        "14:00-22:00",
        "22:00-06:00",
    ]
    assert (current["signal_stuck_hours"], current["signal_invalid_percent"]) == (24, 5)
    assert current["set_by"] == str(client.admin_id) and current["reason_es"] == REASON
    read = client.call("GET", f"/plants/{plant_id}/shift-schedule")
    assert read.json() == put.json()
    chain = [
        content
        for kind, content in records(shifts, client.organization_id, plant_id)
        if kind == "plant_shift_schedule_set"
    ]
    (record,) = chain
    assert (record["version"], record["set_by"], record["reason_es"]) == (
        1,
        str(client.admin_id),
        REASON,
    )
    assert record["shifts"] == GACHANCIPA
    assert record["effective_from"] == current["effective_from"]


@pytest.mark.parametrize(
    "changes",
    [
        {"shifts": [*GACHANCIPA[:2], {"code": "T3", "start_local": "23:00", "end_local": "06:00"}]},
        {
            "shifts": [
                GACHANCIPA[0],
                {"code": "T2", "start_local": "13:00", "end_local": "22:00"},
                GACHANCIPA[2],
            ]
        },
        {
            "shifts": [
                {"code": "T1", "start_local": "06:00", "end_local": "23:00"},
                {"code": "T2", "start_local": "23:00", "end_local": "06:00"},
            ]
        },
        {"effective_from": "2020-01-01T00:00:00Z"},
        {"signal_stuck_hours": 0},
        {"signal_invalid_percent": 101},
        {"reason_es": "corto"},
    ],
    ids=["hueco", "solape", "mas-de-16-h", "pasado", "horas-0", "porcentaje-101", "motivo-corto"],
)
def test_an_invalid_schedule_is_rejected_without_a_new_version(
    shifts: Api, changes: dict[str, Any]
) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    before = records(shifts, client.organization_id, plant_id)
    response = client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body(**changes))
    assert response.status_code == 400 and _code(response) == "invalid_request", response.text
    assert _versions(shifts, plant_id) == []
    assert records(shifts, client.organization_id, plant_id) == before


def test_a_future_version_is_pending_until_it_applies(shifts: Api) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    assert client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body()).status_code == 200
    later = shifts.env.authz.sessions.clock.now() + timedelta(days=2)
    second = client.call(
        "PUT",
        f"/plants/{plant_id}/shift-schedule",
        _body(
            shifts=[
                {"code": "A", "start_local": "06:00", "end_local": "18:00"},
                {"code": "B", "start_local": "18:00", "end_local": "06:00"},
            ],
            effective_from=format_timestamp(later),
        ),
    )
    assert second.status_code == 200, second.text
    view = second.json()
    assert (view["current"]["version"], view["pending"]["version"]) == (1, 2)
    # Una versión no puede regir antes que la anterior.
    earlier = client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body())
    assert earlier.status_code == 400, earlier.text
    assert _versions(shifts, plant_id) == [1, 2]


def test_two_simultaneous_puts_leave_versions_one_and_two(shifts: Api) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={client.admin.value}"}

    async def both() -> list[httpx.Response]:
        return list(
            await asyncio.gather(
                *(
                    shifts.client.request(
                        "PUT", f"/plants/{plant_id}/shift-schedule", headers=headers, json=_body()
                    )
                    for _ in range(2)
                )
            )
        )

    responses = shifts.env.run(both())
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert _versions(shifts, plant_id) == [1, 2]
    kinds = [kind for kind, _ in records(shifts, client.organization_id, plant_id)]
    assert kinds.count("plant_shift_schedule_set") == 2


def test_without_the_key_or_from_another_organization_it_is_not_found(shifts: Api) -> None:
    a, b = Client(shifts), Client(shifts)
    plant_a, plant_b = a.plant(), b.plant()
    coordinator = a.member(Role.COORDINATOR_SST)
    plant_manager = a.member(Role.PLANT_MANAGER, ScopeLevel.PLANT, uuid.UUID(plant_a))
    denied = a.call("PUT", f"/plants/{plant_a}/shift-schedule", _body(), cookie=coordinator)
    assert denied.status_code == 404 and _code(denied) == "not_found", denied.text
    # El gerente de la planta tiene organization.settings sobre ella; el coordinador la lee.
    allowed = a.call("PUT", f"/plants/{plant_a}/shift-schedule", _body(), cookie=plant_manager)
    assert allowed.status_code == 200, allowed.text
    read = a.call("GET", f"/plants/{plant_a}/shift-schedule", cookie=coordinator)
    assert read.status_code == 200 and read.json()["configured"] is True
    for method in ("GET", "PUT"):
        foreign = a.call(method, f"/plants/{plant_b}/shift-schedule", _body())
        assert foreign.status_code == 404 and _code(foreign) == "not_found", foreign.text
        assert plant_b not in foreign.text
    assert _versions(shifts, plant_b) == []


def test_the_routes_declare_their_keys(shifts: Api) -> None:
    found = {
        (method, route.path): route.declarations[0].permission
        for route in iter_declared_routes(shifts.app.routes)
        for method in route.methods
        if route.path == "/plants/{plant_id}/shift-schedule"
    }
    assert found == {
        ("GET", "/plants/{plant_id}/shift-schedule"): PermissionKey.HIERARCHY_READ.value,
        ("PUT", "/plants/{plant_id}/shift-schedule"): PermissionKey.ORGANIZATION_SETTINGS.value,
    }
