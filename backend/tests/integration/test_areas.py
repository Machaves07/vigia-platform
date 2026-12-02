# ruff: noqa: F811 - ``api`` es la fixture importada del arnés de administración
"""Nivel área de la jerarquía de extremo a extremo (TASK-620; V3.10 y § 6 del plan).

La aplicación real (``create_app`` con la cadena fija de middleware) contra PostgreSQL 16 real
como ``vigia_app``, con ``HierarchyService``, el ``EscritorExpediente`` real y
``ContextAuthorizer`` (el arnés de ``tests/examples/test_admin_routes.py``). Criterios de
TASK-620:

- **Jerarquía**: el área «Fabricación» con dos zonas aparece en ``GET /hierarchy`` con sus dos
  zonas; una zona de otra planta no se asigna (``400``).
- **Obligatoria en zonas nuevas**: en una planta con un área activa, una zona sin ``area_id``
  responde ``400`` (``area_required`` en ``/area_id``); en una planta sin áreas (o solo con
  áreas retiradas), se crea como antes. Mutación ``m_area_opcional_siempre``.
- **Libro mayor**: cada operación deja su registro en la cadena de la planta y su auditoría; la
  cadena verifica íntegra después.
- **Permisos y aislamiento**: sin ``hierarchy.manage``, las seis rutas responden ``not_found``
  (BR-NUC-09: la plataforma nunca responde ``forbidden`` por permisos; la tarea decía ``403``);
  un área o una zona de otra organización, ``not_found``. Mutación ``m_sin_requires``: la detecta
  ``test_the_six_routes_declare_hierarchy_manage`` y la prueba de aislamiento por ruta.
- **Concurrencia**: dos ``POST`` simultáneos con el mismo código en la misma planta: uno ``201``
  y otro ``conflict``, una sola fila.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Final

import httpx
import pytest

from tests.examples.test_admin_routes import (
    SAME_ORIGIN,
    Api,
    api,  # noqa: F401 - fixture del arnés de administración
)
from tests.hierarchy_support import new_code
from tests.verify_support import CHECKPOINT_KEY, StaticKeys, system_context
from vigia_platform.identity.application.common import IdentityRejected, IdentityRejection
from vigia_platform.identity.application.hierarchy import AreaChange, AreaSpec, ZoneSpec
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME, SessionCookie
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.integrity_store import SqlIntegrityStore
from vigia_platform.ledger.chain.verify import IntegrityService, VerificationMode
from vigia_platform.shared.api.declarations import iter_declared_routes
from vigia_platform.shared.context import Role, ScopeContext, ScopeLevel

pytestmark = pytest.mark.integration

AREA_ROUTES: Final = frozenset(
    {
        ("POST", "/plants/{plant_id}/areas"),
        ("PATCH", "/areas/{area_id}"),
        ("PUT", "/zones/{zone_id}/area"),
        ("PATCH", "/plants/{plant_id}"),
        ("PATCH", "/zones/{zone_id}"),
        ("POST", "/plants/{plant_id}/zones"),
    }
)
"""Las seis rutas de TASK-620 (cinco nuevas y el alta de zona con ``area_id``)."""


# --- Datos --------------------------------------------------------------------------------------


class Client:
    """Una organización cliente con su administrador de organización y su sesión."""

    def __init__(self, api: Api) -> None:
        authz = api.env.authz
        self.api = api
        self.site = authz.add_site(plants=1, zones_per_plant=1)
        self.organization_id: uuid.UUID = self.site.organization_id
        self.admin_id = authz.add_user(self.organization_id)
        authz.assign(self.organization_id, self.admin_id, Role.ADMINISTRATOR)
        self.admin: SessionCookie = authz.open_session(self.organization_id, self.admin_id)

    def member(
        self,
        role: Role,
        level: ScopeLevel = ScopeLevel.ORGANIZATION,
        scope: uuid.UUID | None = None,
    ) -> SessionCookie:
        authz = self.api.env.authz
        user = authz.add_user(self.organization_id)
        authz.assign(self.organization_id, user, role, level, scope)
        cookie: SessionCookie = authz.open_session(self.organization_id, user)
        return cookie

    def context(self) -> ScopeContext:
        return self.api.env.session_context(self.organization_id, self.admin_id)

    def call(
        self, method: str, path: str, body: Any = None, cookie: SessionCookie | None = None
    ) -> httpx.Response:
        return self.api.request(method, path, cookie=cookie or self.admin, json=body)

    def plant(self) -> str:
        """Una planta nueva por la ruta: su cadena empieza en ``plant_created``."""
        response = self.call(
            "POST",
            "/plants",
            {
                "code": new_code("PL"),
                "name": "Planta Gachancipá sintética",
                "country": "CO",
                "data_region": "us-east-1",
                "timezone": "America/Bogota",
            },
        )
        assert response.status_code == 201, response.text
        plant_id: str = response.json()["plant_id"]
        return plant_id

    def zone(self, plant_id: str, area_id: str | None = None) -> httpx.Response:
        body: dict[str, Any] = {"code": new_code("ZN"), "name": "Zona sintética"}
        if area_id is not None:
            body["area_id"] = area_id
        return self.call("POST", f"/plants/{plant_id}/zones", body)

    def area(self, plant_id: str, name: str = "Fabricación") -> dict[str, Any]:
        response = self.call(
            "POST", f"/plants/{plant_id}/areas", {"code": new_code("AR"), "name": name}
        )
        assert response.status_code == 201, response.text
        area: dict[str, Any] = response.json()
        return area


def _code(response: httpx.Response) -> str:
    code: str = response.json()["code"]
    return code


def records(api: Api, organization_id: uuid.UUID, plant_id: str) -> list[tuple[str, Any]]:
    """``(tipo, contenido)`` de la cadena de la planta, en orden."""
    return [
        (row["record_type"], json.loads(row["content_json"]))
        for row in api.fetch(
            "SELECT record_type, content_json FROM ledger.ledger_record"
            " WHERE organization_id = $1 AND plant_id = $2 ORDER BY chain_sequence",
            organization_id,
            uuid.UUID(plant_id),
        )
    ]


def audited(api: Api, organization_id: uuid.UUID, operation: str) -> list[Any]:
    return api.fetch(
        "SELECT resource_kind, resource_id, scope_plant_id, scope_zone_id, filters"
        " FROM shared.audit_entry WHERE organization_id = $1 AND operation = $2"
        " ORDER BY chain_sequence",
        organization_id,
        operation,
    )


def verify_intact(api: Api, organization_id: uuid.UUID) -> None:
    """Todas las cadenas de la organización (planta, organización, auditoría) verifican."""
    sessions = api.env.authz.sessions
    service = IntegrityService(
        store=SqlIntegrityStore(
            database=sessions.database, audit=sessions.audit, outbox=sessions.outbox
        ),
        keys=StaticKeys(CHECKPOINT_KEY),
        clock=sessions.clock,
    )
    results = api.env.run(
        service.verify_all(system_context(organization_id), VerificationMode.FULL)
    )
    assert results
    assert all(result.intact for result in results), results


def _plant_view(api: Api, client: Client, plant_id: str) -> dict[str, Any]:
    view = client.call("GET", "/hierarchy")
    assert view.status_code == 200, view.text
    (plant,) = [p for p in view.json()["plants"] if p["plant_id"] == plant_id]
    found: dict[str, Any] = plant
    return found


def _rejection(api: Api, awaitable: Any) -> IdentityRejected:
    with pytest.raises(IdentityRejected) as raised:
        api.env.run(awaitable)
    return raised.value


# --- Jerarquía ----------------------------------------------------------------------------------


def test_an_area_with_two_zones_shows_in_the_hierarchy(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    zones = [client.zone(plant_id).json()["zone_id"] for _ in range(2)]
    other_plant = client.plant()
    foreign_zone = client.zone(other_plant).json()["zone_id"]
    area = client.area(plant_id)
    assert (area["plant_id"], area["name"], area["status"]) == (plant_id, "Fabricación", "active")
    for zone_id in zones:
        assigned = client.call("PUT", f"/zones/{zone_id}/area", {"area_id": area["area_id"]})
        assert assigned.status_code == 200, assigned.text
        assert assigned.json()["area_id"] == area["area_id"]
    # Una zona de otra planta no pasa a esta área: invalid_request, nada escrito.
    before = records(api, client.organization_id, other_plant)
    foreign = client.call("PUT", f"/zones/{foreign_zone}/area", {"area_id": area["area_id"]})
    assert foreign.status_code == 400 and _code(foreign) == "invalid_request", foreign.text
    assert records(api, client.organization_id, other_plant) == before
    rejected = _rejection(
        api,
        api.env.hierarchy().assign_zone_area(
            client.context(), uuid.UUID(foreign_zone), uuid.UUID(area["area_id"])
        ),
    )
    assert (rejected.code, rejected.field) == (IdentityRejection.AREA_PLANT_MISMATCH, "/area_id")
    # La jerarquía: el área con sus dos zonas; la otra planta, sin áreas y con su zona sin área.
    plant = _plant_view(api, client, plant_id)
    assert [a["area_id"] for a in plant["areas"]] == [area["area_id"]]
    assert {z["zone_id"]: z["area_id"] for z in plant["zones"]} == {
        zone_id: area["area_id"] for zone_id in zones
    }
    other = _plant_view(api, client, other_plant)
    assert other["areas"] == [] and [z["area_id"] for z in other["zones"]] == [None]
    # El expediente de la planta: alta del área y dos asignaciones desde «sin área».
    chain = records(api, client.organization_id, plant_id)
    assert [kind for kind, _ in chain] == [
        "plant_created",
        "zone_created",
        "zone_created",
        "area_created",
        "zone_area_assigned",
        "zone_area_assigned",
    ]
    assert chain[3][1]["name"] == "Fabricación" and chain[3][1]["area_id"] == area["area_id"]
    assigned_zones = [content["zone_id"] for kind, content in chain[4:]]
    assert assigned_zones == zones
    assert all(content["previous_area_id"] is None for _, content in chain[4:])
    assert len(audited(api, client.organization_id, "area_created")) == 1
    entries = audited(api, client.organization_id, "zone_area_assigned")
    assert [str(e["scope_zone_id"]) for e in entries] == zones
    assert all(e["filters"] is None for e in entries)
    # Reasignar al área que ya tiene no escribe nada.
    again = client.call("PUT", f"/zones/{zones[0]}/area", {"area_id": area["area_id"]})
    assert again.status_code == 200 and again.json()["area_id"] == area["area_id"]
    assert len(records(api, client.organization_id, plant_id)) == len(chain)
    verify_intact(api, client.organization_id)


def test_a_zone_moves_between_areas_of_its_plant_with_the_previous_one(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    first, second = client.area(plant_id, "Fabricación"), client.area(plant_id, "Conversión")
    zone = client.zone(plant_id, first["area_id"])
    assert zone.status_code == 201, zone.text
    zone_id = zone.json()["zone_id"]
    moved = client.call("PUT", f"/zones/{zone_id}/area", {"area_id": second["area_id"]})
    assert moved.status_code == 200 and moved.json()["area_id"] == second["area_id"]
    (_, content) = records(api, client.organization_id, plant_id)[-1]
    assert (content["previous_area_id"], content["area_id"]) == (
        first["area_id"],
        second["area_id"],
    )
    verify_intact(api, client.organization_id)


def test_a_zone_scoped_session_sees_only_the_area_of_its_zone(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    mine, other = client.area(plant_id, "Fabricación"), client.area(plant_id, "Conversión")
    zone_id = client.zone(plant_id, mine["area_id"]).json()["zone_id"]
    assert client.zone(plant_id, other["area_id"]).status_code == 201
    line_manager = client.member(Role.LINE_MANAGER, ScopeLevel.ZONE, uuid.UUID(zone_id))
    view = client.call("GET", "/hierarchy", cookie=line_manager).json()
    (plant,) = view["plants"]
    assert [a["area_id"] for a in plant["areas"]] == [mine["area_id"]]
    assert [z["zone_id"] for z in plant["zones"]] == [zone_id]
    # Con la planta al alcance se ven las dos.
    manager = client.member(Role.PLANT_MANAGER, ScopeLevel.PLANT, uuid.UUID(plant_id))
    (whole,) = client.call("GET", "/hierarchy", cookie=manager).json()["plants"]
    assert {a["area_id"] for a in whole["areas"]} == {mine["area_id"], other["area_id"]}


# --- Obligatoria en las zonas nuevas -------------------------------------------------------------


def test_an_active_area_makes_the_area_of_new_zones_mandatory(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    # Sin áreas, como hoy.
    plain = client.zone(plant_id)
    assert plain.status_code == 201 and plain.json()["area_id"] is None, plain.text
    area = client.area(plant_id)
    before = api.fetch(
        "SELECT count(*) AS n FROM identity.zone WHERE plant_id = $1", uuid.UUID(plant_id)
    )
    missing = client.zone(plant_id)
    assert missing.status_code == 400 and _code(missing) == "invalid_request", missing.text
    rejected = _rejection(
        api,
        api.env.hierarchy().create_zone(
            client.context(), uuid.UUID(plant_id), ZoneSpec(new_code("ZN"), "Zona sin área")
        ),
    )
    assert (rejected.code, rejected.field) == (IdentityRejection.AREA_REQUIRED, "/area_id")
    after = api.fetch(
        "SELECT count(*) AS n FROM identity.zone WHERE plant_id = $1", uuid.UUID(plant_id)
    )
    assert after == before
    # Con su área: la zona nace en ella, con zone_created y zone_area_assigned.
    made = client.zone(plant_id, area["area_id"])
    assert made.status_code == 201 and made.json()["area_id"] == area["area_id"], made.text
    chain = records(api, client.organization_id, plant_id)
    assert [kind for kind, _ in chain[-2:]] == ["zone_created", "zone_area_assigned"]
    assert chain[-1][1]["zone_id"] == made.json()["zone_id"]
    assert chain[-1][1]["previous_area_id"] is None
    verify_intact(api, client.organization_id)


def test_a_plant_with_only_retired_areas_creates_zones_as_before(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    area = client.area(plant_id)
    retired = client.call("PATCH", f"/areas/{area['area_id']}", {"status": "retired"})
    assert retired.status_code == 200 and retired.json()["status"] == "retired", retired.text
    made = client.zone(plant_id)
    assert made.status_code == 201 and made.json()["area_id"] is None, made.text


def test_the_area_of_a_new_zone_must_be_active_and_of_its_plant(api: Api) -> None:
    client = Client(api)
    plant_id, other_plant = client.plant(), client.plant()
    client.area(plant_id)
    elsewhere = client.area(other_plant)
    mismatch = client.zone(plant_id, elsewhere["area_id"])
    assert mismatch.status_code == 400 and _code(mismatch) == "invalid_request", mismatch.text
    spare = client.area(plant_id, "Bodega")
    assert client.call("PATCH", f"/areas/{spare['area_id']}", {"status": "retired"}).is_success
    retired = client.zone(plant_id, spare["area_id"])
    assert retired.status_code == 409 and _code(retired) == "conflict", retired.text
    unknown = client.zone(plant_id, str(uuid.uuid4()))
    assert unknown.status_code == 404 and _code(unknown) == "not_found", unknown.text


# --- Cambios y retiro del área --------------------------------------------------------------------


def test_an_area_with_zones_is_not_retired_and_a_retired_one_stays_retired(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    area = client.area(plant_id)
    zone_id = client.zone(plant_id, area["area_id"]).json()["zone_id"]
    path = f"/areas/{area['area_id']}"
    busy = client.call("PATCH", path, {"status": "retired", "name": "No se aplica"})
    assert busy.status_code == 409 and _code(busy) == "conflict", busy.text
    rejected = _rejection(
        api,
        api.env.hierarchy().update_area(
            client.context(), uuid.UUID(area["area_id"]), AreaChange(status="retired")
        ),
    )
    assert (rejected.code, rejected.field) == (IdentityRejection.AREA_HAS_ZONES, "/status")
    # Nada cambió: ni el nombre que venía en la misma petición.
    assert _plant_view(api, client, plant_id)["areas"][0]["name"] == "Fabricación"
    empty = client.area(plant_id, "Bodega")
    target = f"/areas/{empty['area_id']}"
    assert client.call("PATCH", target, {"status": "active"}).json()["status"] == "active"
    done = client.call("PATCH", target, {"status": "retired"})
    assert done.status_code == 200 and done.json()["status"] == "retired", done.text
    back = client.call("PATCH", target, {"status": "active"})
    assert back.status_code == 409 and _code(back) == "conflict", back.text
    to_retired = client.call("PUT", f"/zones/{zone_id}/area", {"area_id": empty["area_id"]})
    assert to_retired.status_code == 409 and _code(to_retired) == "conflict", to_retired.text
    again = client.call("PATCH", target, {"status": "retired"})
    assert again.status_code == 200 and again.json()["status"] == "retired"
    for body in ({}, {"status": "closed"}, {"name": ""}, {"name": "x" * 121}, {"code": "OTRO"}):
        bad = client.call("PATCH", target, body)
        assert bad.status_code == 400 and _code(bad) == "invalid_request", (body, bad.text)
    chain = [kind for kind, _ in records(api, client.organization_id, plant_id)]
    assert chain.count("area_retired") == 1
    (entry,) = audited(api, client.organization_id, "area_retired")
    assert (entry["resource_kind"], str(entry["resource_id"])) == ("area", empty["area_id"])
    retired = {a["area_id"]: a["status"] for a in _plant_view(api, client, plant_id)["areas"]}
    assert retired == {area["area_id"]: "active", empty["area_id"]: "retired"}
    verify_intact(api, client.organization_id)


def test_two_simultaneous_areas_with_the_same_code_leave_one_row(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    body = {"code": new_code("AR"), "name": "Fabricación"}
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={client.admin.value}"}

    async def both() -> list[httpx.Response]:
        return list(
            await asyncio.gather(
                *(
                    api.client.request(
                        "POST", f"/plants/{plant_id}/areas", headers=headers, json=body
                    )
                    for _ in range(2)
                )
            )
        )

    responses = api.env.run(both())
    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    assert _code(next(r for r in responses if r.status_code == 409)) == "conflict"
    rows = api.fetch(
        "SELECT count(*) AS n FROM identity.area WHERE plant_id = $1 AND code = $2",
        uuid.UUID(plant_id),
        body["code"],
    )
    assert rows[0]["n"] == 1
    created = [kind for kind, _ in records(api, client.organization_id, plant_id)]
    assert created.count("area_created") == 1
    # Y en el servicio, el mismo rechazo para el repetido.
    rejected = _rejection(
        api,
        api.env.hierarchy().create_area(
            client.context(), uuid.UUID(plant_id), AreaSpec(body["code"], "Otra")
        ),
    )
    assert (rejected.code, rejected.field) == (IdentityRejection.CODE_TAKEN, "/code")


def test_a_code_taken_while_the_insert_waits_is_a_conflict_not_an_error(api: Api) -> None:
    """La carrera sin azar: otra transacción ya insertó el código y no ha confirmado, así que la
    comprobación previa no la ve y el alta espera en el índice único; al confirmar la otra, el
    alta cae con la restricción ``area_code_unique`` y responde ``code_taken``, no un error."""
    client = Client(api)
    plant_id = uuid.UUID(client.plant())
    code = new_code("AR")
    admin = api.env.authz.sessions.admin
    context = client.context()

    async def race() -> IdentityRejected | None:
        transaction = admin.transaction()
        await transaction.start()
        try:
            await admin.execute(
                "INSERT INTO identity.area (area_id, organization_id, plant_id, code, name,"
                " created_at, created_by, updated_at, updated_by)"
                " VALUES ($1, $2, $3, $4, 'Primera', now(), $5, now(), $5)",
                uuid.uuid4(),
                client.organization_id,
                plant_id,
                code,
                client.admin_id,
            )
            second = asyncio.ensure_future(
                api.env.hierarchy().create_area(context, plant_id, AreaSpec(code, "Segunda"))
            )
            # Espera a que el alta esté bloqueada en el índice único (no antes).
            # pg_locks es en vivo (pg_stat_activity se congela dentro de la transacción).
            waiting = 0
            for _ in range(200):
                waiting = await admin.fetchval(
                    "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'transactionid'"
                )
                if waiting:
                    break
                await asyncio.sleep(0.05)
            assert waiting, "el alta no llegó a esperar en el índice único"
        finally:
            await transaction.commit()
        try:
            await second
        except IdentityRejected as error:
            return error
        return None

    error = api.env.run(race())
    assert isinstance(error, IdentityRejected), error
    assert (error.code, error.field) == (IdentityRejection.CODE_TAKEN, "/code")
    rows = api.fetch(
        "SELECT name FROM identity.area WHERE plant_id = $1 AND code = $2", plant_id, code
    )
    assert [row["name"] for row in rows] == ["Primera"]


def test_retiring_and_assigning_at_once_never_leave_a_zone_in_a_retired_area(api: Api) -> None:
    """Retirar el área y asignarle una zona a la vez: gana uno y el otro ve su efecto (el retiro
    bloquea la fila del área; la asignación la comparte). Nunca una zona en un área retirada."""
    client = Client(api)
    plant_id = client.plant()
    keeper = client.area(plant_id, "Fabricación")
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={client.admin.value}"}
    for _ in range(4):
        area = client.area(plant_id, "Bodega")
        zone_id = client.zone(plant_id, keeper["area_id"]).json()["zone_id"]

        async def race(area_id: str = area["area_id"], zone: str = zone_id) -> list[httpx.Response]:
            return list(
                await asyncio.gather(
                    api.client.request(
                        "PUT", f"/zones/{zone}/area", headers=headers, json={"area_id": area_id}
                    ),
                    api.client.request(
                        "PATCH", f"/areas/{area_id}", headers=headers, json={"status": "retired"}
                    ),
                )
            )

        assigned, retired = api.env.run(race())
        (row,) = api.fetch(
            "SELECT z.area_id, a.status FROM identity.zone AS z, identity.area AS a"
            " WHERE z.zone_id = $1 AND a.area_id = $2",
            uuid.UUID(zone_id),
            uuid.UUID(area["area_id"]),
        )
        in_area = str(row["area_id"]) == area["area_id"]
        assert not (in_area and row["status"] == "retired"), (assigned.text, retired.text)
        # Exactamente uno de los dos gana; el otro responde conflict.
        assert sorted((assigned.status_code, retired.status_code)) == [200, 409], (
            assigned.text,
            retired.text,
        )
    verify_intact(api, client.organization_id)


def test_the_service_rejects_a_status_outside_the_list(api: Api) -> None:
    client = Client(api)
    area = client.area(client.plant())
    rejected = _rejection(
        api,
        api.env.hierarchy().update_area(
            client.context(), uuid.UUID(area["area_id"]), AreaChange(status="closed")
        ),
    )
    assert (rejected.code, rejected.field) == (IdentityRejection.INVALID_VALUE, "/status")
    nothing = _rejection(
        api,
        api.env.hierarchy().update_area(client.context(), uuid.UUID(area["area_id"]), AreaChange()),
    )
    assert (nothing.code, nothing.field) == (IdentityRejection.INVALID_VALUE, "/name")


# --- Permisos y aislamiento -----------------------------------------------------------------------


def test_the_six_routes_declare_hierarchy_manage(api: Api) -> None:
    found = {
        (method, route.path): route.declarations[0].permission
        for route in iter_declared_routes(api.app.routes)
        for method in route.methods
        if (method, route.path) in AREA_ROUTES
    }
    assert found == dict.fromkeys(AREA_ROUTES, PermissionKey.HIERARCHY_MANAGE.value)


def _six_calls(plant_id: str, zone_id: str, area_id: str) -> list[tuple[str, str, Any]]:
    return [
        ("POST", f"/plants/{plant_id}/areas", {"code": new_code("AR"), "name": "Otra"}),
        ("PATCH", f"/areas/{area_id}", {"name": "Otro nombre"}),
        ("PUT", f"/zones/{zone_id}/area", {"area_id": area_id}),
        ("PATCH", f"/plants/{plant_id}", {"name": "Otro nombre"}),
        ("PATCH", f"/zones/{zone_id}", {"name": "Otro nombre"}),
        ("POST", f"/plants/{plant_id}/zones", {"code": new_code("ZN"), "name": "Otra"}),
    ]


def test_without_hierarchy_manage_the_six_routes_answer_not_found(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    area = client.area(plant_id)
    zone_id = client.zone(plant_id, area["area_id"]).json()["zone_id"]
    before = records(api, client.organization_id, plant_id)
    other_plant = client.plant()
    denied = [
        client.member(Role.COORDINATOR_SST),
        client.member(Role.PLANT_MANAGER, ScopeLevel.PLANT, uuid.UUID(plant_id)),
        # Administración, pero de otra planta: tampoco alcanza esta.
        client.member(Role.ADMINISTRATOR, ScopeLevel.PLANT, uuid.UUID(other_plant)),
    ]
    for cookie in denied:
        for method, path, body in _six_calls(plant_id, zone_id, area["area_id"]):
            response = client.call(method, path, body, cookie=cookie)
            assert response.status_code == 404 and _code(response) == "not_found", (
                method,
                path,
                response.text,
            )
    assert records(api, client.organization_id, plant_id) == before
    # Un administrador de la planta sí (hierarchy.manage sobre la planta).
    plant_admin = client.member(Role.ADMINISTRATOR, ScopeLevel.PLANT, uuid.UUID(plant_id))
    renamed = client.call("PATCH", f"/zones/{zone_id}", {"name": "Zona Azul Pope"}, plant_admin)
    assert renamed.status_code == 200, renamed.text


def test_a_plant_session_does_not_learn_of_an_area_of_another_plant(api: Api) -> None:
    """BR-NUC-09: para un administrador de una planta, el área de otra planta de su organización
    es como inexistente (``not_found``), no ``area_plant_mismatch``; para el de la organización,
    ``invalid_request``."""
    client = Client(api)
    plant_id, other_plant = client.plant(), client.plant()
    zone_id = client.zone(plant_id).json()["zone_id"]
    elsewhere = client.area(other_plant)
    plant_admin = client.member(Role.ADMINISTRATOR, ScopeLevel.PLANT, uuid.UUID(plant_id))
    before = records(api, client.organization_id, plant_id)
    for method, path, body in (
        ("PUT", f"/zones/{zone_id}/area", {"area_id": elsewhere["area_id"]}),
        ("POST", f"/plants/{plant_id}/zones", area_b_body(elsewhere) | {"code": new_code("ZN")}),
    ):
        hidden = client.call(method, path, body, cookie=plant_admin)
        assert hidden.status_code == 404 and _code(hidden) == "not_found", (path, hidden.text)
        known = client.call(
            method, path, body | {"code": new_code("ZN")} if "code" in body else body
        )
        assert known.status_code == 400 and _code(known) == "invalid_request", (path, known.text)
    assert records(api, client.organization_id, plant_id) == before


def test_an_area_or_zone_of_another_organization_is_not_found(api: Api) -> None:
    a, b = Client(api), Client(api)
    plant_a, plant_b = a.plant(), b.plant()
    area_a, area_b = a.area(plant_a), b.area(plant_b)
    zone_a = a.zone(plant_a, area_a["area_id"]).json()["zone_id"]
    zone_b = b.zone(plant_b, area_b["area_id"]).json()["zone_id"]
    before = records(api, b.organization_id, plant_b)
    for method, path, body in [
        *_six_calls(plant_b, zone_b, area_b["area_id"]),
        # La zona propia con el área de B: el área no existe para A.
        ("PUT", f"/zones/{zone_a}/area", {"area_id": area_b["area_id"]}),
        ("POST", f"/plants/{plant_a}/zones", {"code": new_code("ZN"), **area_b_body(area_b)}),
    ]:
        response = a.call(method, path, body)
        assert response.status_code == 404 and _code(response) == "not_found", (
            method,
            path,
            response.text,
        )
        assert area_b["area_id"] not in response.text and zone_b not in response.text
    assert records(api, b.organization_id, plant_b) == before
    names = api.fetch(
        "SELECT name FROM identity.area WHERE area_id = $1", uuid.UUID(area_b["area_id"])
    )
    assert names[0]["name"] == "Fabricación"
    hierarchy = a.call("GET", "/hierarchy").json()
    shown = {area["area_id"] for plant in hierarchy["plants"] for area in plant["areas"]}
    assert area_b["area_id"] not in shown and area_a["area_id"] in shown


def area_b_body(area: dict[str, Any]) -> dict[str, Any]:
    return {"name": "Zona sintética", "area_id": area["area_id"]}
