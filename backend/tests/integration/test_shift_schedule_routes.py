# ruff: noqa: F811 - ``api`` es la fixture importada del arnés de administración
"""``GET`` y ``PUT /plants/{plant_id}/shift-schedule`` de extremo a extremo (TASK-618).

La aplicación real con el arnés de administración (``tests/examples/test_admin_routes.py``) y el
servicio del horario en ``app.state`` con un escritor que conoce los tipos de U-02 y de la flota.
Criterios de TASK-618:

- un ``PUT`` válido deja la versión 1 con sus franjas y ``plant_shift_schedule_set`` (usuario,
  motivo y versión) en la cadena de la planta; el ``GET`` la devuelve; sin horario,
  ``configured = false`` (nunca un turno inventado);
- **validación**: huecos, solapes, más de 16 h o un ``effective_from`` pasado: ``400`` y ninguna
  versión nueva; un ``effective_from`` que no es un límite del horario vigente (las 15:00, o un
  ``T1`` de 08:00 a 16:00 desde las 07:00), ``400`` con ``fleet_shift_schedule_boundary``; por
  omisión, el próximo límite (nunca «ahora»);
- **permisos**: sin ``organization.settings``, ``not_found`` (BR-NUC-09: la plataforma nunca
  responde ``forbidden`` por permisos; la tarea decía ``403``); otra organización, ``not_found``.
  Mutación ``m_sin_permiso``: la detectan ``test_the_routes_declare_their_keys`` y la prueba de
  aislamiento por ruta;
- dos cambios a la vez dejan las versiones 1 y 2 (candado de la planta): dos transacciones
  del servicio que, sin el candado, leerían las versiones a la vez (la primera se detiene
  tras leer hasta que lee la otra).
  Mutación ``m_sin_candado`` (quitar ``lock_plant``): la detecta
  ``test_two_simultaneous_changes_leave_versions_one_and_two``.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.examples.test_admin_routes import (
    Api,
    api,  # noqa: F401 - fixture del arnés de administración
)
from tests.factories import make_context
from tests.hierarchy_support import NoStorage
from tests.integration.test_areas import Client, records
from tests.outbox_support import app_database
from tests.writer_support import save_record_types
from vigia_platform.fleet.adapters.http.shift_schedule import SHIFT_SCHEDULE_STATE_KEY
from vigia_platform.fleet.adapters.postgres.zone_shift_store import PostgresZoneShiftStore
from vigia_platform.fleet.application.shift_summary import ScheduleRequest, ShiftScheduleService
from vigia_platform.fleet.domain.shifts import ShiftScheduleVersion
from vigia_platform.fleet.record_types import register_fleet_record_types
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import EscritorExpediente
from vigia_platform.ledger.evidence import EvidenceVerifier
from vigia_platform.ledger.record_types.u02 import U02_RECORD_TYPES
from vigia_platform.ledger.registry import RecordTypeRegistry
from vigia_platform.shared.api.declarations import iter_declared_routes
from vigia_platform.shared.context import ActorKind, Role, ScopeLevel
from vigia_platform.shared.db import Database, Transaction
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

GACHANCIPA: Final = [
    {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
    {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
    {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
]
TWELVE: Final = [
    {"code": "T1", "start_local": "06:00", "end_local": "18:00"},
    {"code": "T2", "start_local": "18:00", "end_local": "06:00"},
]
REASON: Final = "Turnos de la planta acordados con producción"
BOGOTA: Final = ZoneInfo("America/Bogota")
BOUNDARY: Final = "fleet_shift_schedule_boundary"
SERVICE_FACTORY: Final = "test_shift_schedule_service_factory"
"""En ``app.state``: crea el servicio con otro almacén (la prueba de concurrencia)."""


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

    def service(
        store: PostgresZoneShiftStore | None = None, database: Database | None = None
    ) -> ShiftScheduleService:
        database = database or sessions.database
        writer = EscritorExpediente(
            database=database,
            registry=registry,
            free_text=env.deps.free_text,
            evidence=EvidenceVerifier(NoStorage(), sessions.clock),
            outbox=sessions.outbox,
            clock=sessions.clock,
        )
        return ShiftScheduleService(
            database=database,
            writer=writer,
            authorizer=env.authz.authorizer,
            free_text=env.deps.free_text,
            clock=sessions.clock,
            store=store,
        )

    setattr(api.app.state, SHIFT_SCHEDULE_STATE_KEY, service())
    setattr(api.app.state, SERVICE_FACTORY, service)
    yield api


def _body(**changes: Any) -> dict[str, Any]:
    return {"shifts": GACHANCIPA, "reason_es": REASON, **changes}


def _code(response: httpx.Response) -> str:
    code: str = response.json()["code"]
    return code


def _now(api: Api) -> datetime:
    now: datetime = api.env.authz.sessions.clock.now()
    return now


def _next_local(api: Api, starts: tuple[int, ...], after: datetime | None = None) -> datetime:
    """El primer inicio (hora local de Bogotá en ``starts``) en ``after`` o después, en UTC."""
    after = after or _now(api)
    local = after.astimezone(BOGOTA)
    candidates = sorted(
        datetime.combine(local.date() + timedelta(days=offset), time(hour), tzinfo=BOGOTA)
        for offset in range(3)
        for hour in starts
    )
    return next(c for c in candidates if c >= after).astimezone(UTC)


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
    # Sin effective_from, la versión 1 rige desde el próximo inicio de un turno, nunca «ahora».
    assert put.json()["current"] is None and put.json()["configured"] is True
    current = put.json()["pending"]
    assert current["version"] == 1
    assert current["effective_from"] == format_timestamp(_next_local(shifts, (6, 14, 22)))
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
        # Un límite (las 06:00 de Bogotá), pero pasado: lo rechaza la guarda, no el límite.
        {"effective_from": "2020-01-01T11:00:00Z"},
        {"signal_stuck_hours": 0},
        {"signal_invalid_percent": 101},
        {"reason_es": "corto"},
        # Pasa el esquema (10 a 500) pero no la política del texto libre (marcado).
        {"reason_es": "Turnos <b>acordados</b> con producción"},
    ],
    ids=[
        "hueco",
        "solape",
        "mas-de-16-h",
        "pasado",
        "horas-0",
        "porcentaje-101",
        "motivo-corto",
        "motivo-con-marcado",
    ],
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
    # 2x12 desde las 06:00 de dentro de dos días: un límite común de los dos horarios.
    later = _next_local(shifts, (6,), _now(shifts) + timedelta(days=2))
    second = client.call(
        "PUT",
        f"/plants/{plant_id}/shift-schedule",
        _body(shifts=TWELVE, effective_from=format_timestamp(later)),
    )
    assert second.status_code == 200, second.text
    view = second.json()
    assert view["pending"]["version"] == 2
    assert view["pending"]["effective_from"] == format_timestamp(later)
    # Una versión no puede regir antes que la anterior.
    earlier = client.call(
        "PUT",
        f"/plants/{plant_id}/shift-schedule",
        _body(effective_from=format_timestamp(later - timedelta(days=1))),
    )
    assert earlier.status_code == 400 and _code(earlier) == "invalid_request", earlier.text
    assert "detail_code" not in earlier.json() or earlier.json()["detail_code"] != BOUNDARY
    assert _versions(shifts, plant_id) == [1, 2]


@pytest.mark.parametrize(
    ("new_shifts", "hour"),
    [
        (TWELVE, 15),
        (
            [
                {"code": "T1", "start_local": "08:00", "end_local": "16:00"},
                {"code": "T2", "start_local": "16:00", "end_local": "00:00"},
                {"code": "T3", "start_local": "00:00", "end_local": "08:00"},
            ],
            7,
        ),
    ],
    ids=["vigencia-15-00", "mismo-codigo-t1-08-16-desde-07-00"],
)
def test_a_change_off_a_boundary_is_rejected_with_its_detail_code(
    shifts: Api, new_shifts: list[dict[str, str]], hour: int
) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    assert client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body()).status_code == 200
    before = records(shifts, client.organization_id, plant_id)
    at = _next_local(shifts, (hour,), _now(shifts) + timedelta(days=1))
    response = client.call(
        "PUT",
        f"/plants/{plant_id}/shift-schedule",
        _body(shifts=new_shifts, effective_from=format_timestamp(at)),
    )
    assert response.status_code == 400 and _code(response) == "invalid_request", response.text
    assert response.json()["detail_code"] == BOUNDARY
    assert _versions(shifts, plant_id) == [1]
    assert records(shifts, client.organization_id, plant_id) == before


def test_by_default_the_change_starts_at_the_next_boundary(shifts: Api) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    first = client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body())
    assert first.status_code == 200, first.text
    from_first = datetime.fromisoformat(first.json()["pending"]["effective_from"])
    second = client.call("PUT", f"/plants/{plant_id}/shift-schedule", _body(shifts=TWELVE))
    assert second.status_code == 200, second.text
    # El próximo límite común (06:00) después de la versión 1, no «ahora».
    expected = _next_local(shifts, (6,), from_first + timedelta(milliseconds=1))
    assert second.json()["pending"]["version"] == 2
    assert second.json()["pending"]["effective_from"] == format_timestamp(expected)


FIRST_READ_PAUSE: Final = 1.0
"""Lo que la primera transacción espera, después de leer las versiones, a que la segunda lea."""
CONCURRENT_LOCK_TIMEOUT_MS: Final = 60_000
"""El ``lock_timeout`` de la base propia de la prueba: la segunda espera en ``lock_plant`` sin
cortarse mientras la primera hace su pausa, escribe y confirma."""


class _PausedStore(PostgresZoneShiftStore):
    """La primera lectura de las versiones se detiene (hasta ``FIRST_READ_PAUSE``) hasta que la
    segunda transacción lee también. Sin ``lock_plant`` la segunda lee enseguida la misma lista
    vacía y las dos escriben la versión 1; con él, la segunda no llega a leer hasta que la
    primera confirma, así que la pausa acaba por tiempo y la segunda ve la versión 1."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[int] = []
        self._second_read = asyncio.Event()

    async def versions(
        self, transaction: Transaction, plant_id: uuid.UUID
    ) -> tuple[ShiftScheduleVersion, ...]:
        found = await super().versions(transaction, plant_id)
        self.seen.append(len(found))
        if len(self.seen) == 1:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._second_read.wait(), timeout=FIRST_READ_PAUSE)
        else:
            self._second_read.set()
        return found


def test_two_simultaneous_changes_leave_versions_one_and_two(shifts: Api) -> None:
    client = Client(shifts)
    plant_id = client.plant()
    store = _PausedStore()
    factory: Callable[[PostgresZoneShiftStore, Database], ShiftScheduleService] = getattr(
        shifts.app.state, SERVICE_FACTORY
    )
    # Base propia con pool holgado: el escritor lee fuera de la transacción mientras la otra
    # ocupa su conexión esperando el candado.
    database = app_database(
        shifts.env.authz.sessions.migrated,
        worker_pool_size=8,
        lock_timeout_ms=CONCURRENT_LOCK_TIMEOUT_MS,
    )
    service = factory(store, database)
    request = ScheduleRequest(
        shifts=tuple((s["code"], s["start_local"], s["end_local"]) for s in GACHANCIPA),
        reason_es=REASON,
    )
    contexts = [client.context() for _ in range(2)]

    async def both() -> list[object]:
        return list(
            await asyncio.gather(
                *(
                    service.set_schedule(context, uuid.UUID(plant_id), request)
                    for context in contexts
                ),
                return_exceptions=True,
            )
        )

    try:
        results = shifts.env.run(both())
    finally:
        shifts.env.run(database.dispose())
    assert not [r for r in results if isinstance(r, BaseException)], results
    # La segunda leyó después de que la primera confirmara: vio la versión 1.
    assert store.seen == [0, 1]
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
