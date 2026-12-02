"""Esquema del minuto y del resumen por turno contra PostgreSQL 16 real (TASK-617, gob_0049).

Una base migrada con la proveedora y los clientes A y B de ``tests/identity_db.py`` (cada planta
con su área, su zona del área y su nodo), escrita como ``vigia_app`` con ``shared.db`` y con el
almacén real (``PostgresZoneMinuteStore``). Criterios de TASK-617:

- **Idempotencia por clave**: el mismo minuto dos veces deja una fila en las tres tablas; dos
  transacciones a la vez (la segunda esperando en el índice único) también, sin otro error.
- **Coherencia en la base**: ``presence_running_ms`` mayor que ``presence_ms``, un tiempo fuera de
  0-60 000 o un minuto no alineado violan su ``CHECK``.
- **Particiones**: una fila fuera de los meses creados cae en la partición por defecto y aparece en
  ``default_partition_rows``; la tarea ``create_partitions`` crea los meses de las seis (también en
  ``tests/properties/test_partitions.py``).
- **Área histórica**: una fila guardada con el área A la conserva aunque la zona pase a B.
- El minuto es de solo anexar; el turno se actualiza pero no se borra; el archivado reconoce las
  tablas del minuto.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
import pytest_asyncio
from sqlalchemy import exc as sa_exc
from sqlalchemy import text

from tests.identity_db import IdentitySeed, MigratedDatabase, PlantRows, seeded_identity
from tests.integration.conftest import PostgresEndpoint
from tests.outbox_support import app_database
from tests.writer_support import unit_context
from vigia_platform.fleet.adapters.postgres.zone_minute_store import (
    MinuteCondition,
    MinuteSignal,
    PostgresZoneMinuteStore,
    ZoneMinute,
)
from vigia_platform.ledger.application.writer import violated_constraint
from vigia_platform.shared.archive.partitions import PartitionedTable, PartitionMaintenance
from vigia_platform.shared.clock import SimulatedClock
from vigia_platform.shared.context import ActorKind, ActorUnit, ScopeContext
from vigia_platform.shared.db import Database

pytestmark = pytest.mark.integration

CHECK_VIOLATION = "23514"
FOREIGN_KEY_VIOLATION = "23503"
MINUTE_TABLES = ("zone_minute", "zone_minute_signal", "zone_minute_condition")


@dataclass(frozen=True)
class World:
    database: MigratedDatabase
    seed: IdentitySeed
    month: dt.datetime
    """Primer instante del mes en curso de la base (UTC): cae en una partición creada."""

    @property
    def plant(self) -> PlantRows:
        return self.seed.a.plants[0]


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[World]:
    with seeded_identity(postgres_endpoint, "vigia_zone_minute") as (database, seed):

        async def month() -> dt.datetime:
            connection = await database.connect()
            try:
                value: dt.datetime = await connection.fetchval(
                    "SELECT date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
                )
                return value
            finally:
                await connection.close()

        yield World(database, seed, asyncio.run(month()))


@pytest_asyncio.fixture
async def app(world: World) -> AsyncIterator[Database]:
    database = app_database(world.database)
    try:
        yield database
    finally:
        await database.dispose()


@pytest_asyncio.fixture
async def superuser(world: World) -> AsyncIterator[Any]:
    connection = await world.database.connect()
    try:
        yield connection
    finally:
        await connection.close()


_MINUTES = iter(range(1, 40_000))
"""Minutos distintos del mes para cada prueba (la base es del módulo)."""


def _minute(world: World, plant: PlantRows | None = None, **changes: Any) -> ZoneMinute:
    place = plant or world.plant
    at = world.month + dt.timedelta(minutes=next(_MINUTES))
    minute = ZoneMinute(
        plant_id=place.plant_id,
        area_id=place.area_id,
        zone_id=place.zone_id,
        node_id=place.node_id,
        minute=at,
        catalog_version=3,
        running_ms=45_000,
        presence_ms=30_000,
        presence_running_ms=20_000,
        entries=2,
        values={"TEMP-1": 61.5, "PRES-2": 4.25},
        heartbeat_id=uuid.uuid4(),
        received_at=at + dt.timedelta(seconds=75),
        signals=(
            MinuteSignal(uuid.uuid4(), "ENERGIA", "asserted", 40_000, 0, 2, 30_000, 1),
            MinuteSignal(uuid.uuid4(), "GUARDA-1", "unknown", 0, 60_000, 0, 0, 0),
        ),
        conditions=(MinuteCondition(uuid.uuid4(), 1, 12_000, 1),),
    )
    return replace(minute, **changes)


def _store() -> PostgresZoneMinuteStore:
    return PostgresZoneMinuteStore(clock=SimulatedClock(dt.datetime(2026, 12, 2, tzinfo=dt.UTC)))


async def _insert(app: Database, world: World, minute: ZoneMinute) -> bool:
    context = unit_context(world.seed.a.organization_id, ActorUnit.U03, kind=ActorKind.SYSTEM)
    async with app.transaction(context) as transaction:
        return await _store().insert(transaction, minute)


async def _counts(superuser: Any, minute: ZoneMinute) -> dict[str, int]:
    return {
        table: int(
            await superuser.fetchval(
                f"SELECT count(*) FROM fleet.{table}"  # noqa: S608 - nombre fijo
                " WHERE zone_id = $1 AND node_id = $2 AND minute = $3",
                minute.zone_id,
                minute.node_id,
                minute.minute,
            )
        )
        for table in MINUTE_TABLES
    }


# --- Idempotencia por clave ----------


@pytest.mark.asyncio
async def test_the_same_minute_twice_leaves_one_row_in_each_table(
    world: World, app: Database, superuser: Any
) -> None:
    minute = _minute(world)
    assert await _insert(app, world, minute) is True
    assert await _counts(superuser, minute) == {
        "zone_minute": 1,
        "zone_minute_signal": 2,
        "zone_minute_condition": 1,
    }
    # Otra entrega del mismo minuto (otro latido, otros valores y otras señales y condiciones):
    # nada nuevo ni cambiado; el minuto guardado no mezcla dos entregas (revisión de #362, B1).
    again = replace(
        minute,
        running_ms=60_000,
        heartbeat_id=uuid.uuid4(),
        signals=(
            *minute.signals,
            MinuteSignal(uuid.uuid4(), "GUARDA-2", "asserted", 60_000, 0, 0, 60_000, 0),
        ),
        conditions=(*minute.conditions, MinuteCondition(uuid.uuid4(), 1, 60_000, 1)),
    )
    assert await _insert(app, world, again) is False
    assert await _counts(superuser, minute) == {
        "zone_minute": 1,
        "zone_minute_signal": 2,
        "zone_minute_condition": 1,
    }
    (row,) = await superuser.fetch(
        'SELECT running_ms, heartbeat_id, "values", area_id, organization_id'
        " FROM fleet.zone_minute WHERE zone_id = $1 AND minute = $2",
        minute.zone_id,
        minute.minute,
    )
    assert (row["running_ms"], row["heartbeat_id"]) == (45_000, minute.heartbeat_id)
    assert row["organization_id"] == world.seed.a.organization_id
    assert row["area_id"] == world.plant.area_id


@pytest.mark.asyncio
async def test_two_transactions_with_the_same_minute_leave_one_row(
    world: World, app: Database, superuser: Any
) -> None:
    """La segunda espera en el índice único mientras la primera no confirma; al confirmar, no
    inserta nada y no falla."""
    minute = _minute(world)
    context = unit_context(world.seed.a.organization_id, ActorUnit.U03, kind=ActorKind.SYSTEM)
    first_written, release = asyncio.Event(), asyncio.Event()

    async def first() -> bool:
        async with app.transaction(context) as transaction:
            inserted = await _store().insert(transaction, minute)
            first_written.set()
            await release.wait()
        return inserted

    async def second() -> bool:
        await first_written.wait()
        async with app.transaction(context) as transaction:
            return await _store().insert(transaction, replace(minute, heartbeat_id=uuid.uuid4()))

    async def referee() -> None:
        await first_written.wait()
        for _ in range(400):
            waiting = await superuser.fetchval(
                "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'transactionid'"
            )
            if waiting:
                break
            await asyncio.sleep(0.05)
        assert waiting, "la segunda transacción no llegó a esperar en el índice único"
        release.set()

    results = await asyncio.gather(first(), second(), referee())
    assert list(results[:2]) == [True, False]
    assert await _counts(superuser, minute) == {
        "zone_minute": 1,
        "zone_minute_signal": 2,
        "zone_minute_condition": 1,
    }


# --- Coherencia en la base ----------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        (
            {"presence_ms": 10_000, "presence_running_ms": 20_000},
            "zone_minute_presence_running_coherent",
        ),
        ({"running_ms": 60_001}, "zone_minute_running_ms"),
        ({"presence_ms": -1, "presence_running_ms": 0}, "zone_minute_presence_ms"),
        ({"minute_offset": dt.timedelta(seconds=30)}, "zone_minute_minute_aligned"),
    ],
    ids=["presencia-en-marcha", "fuera-de-rango", "negativo", "minuto-no-alineado"],
)
async def test_an_incoherent_minute_violates_its_check(
    world: World, app: Database, changes: dict[str, Any], constraint: str
) -> None:
    offset = changes.pop("minute_offset", None)
    minute = _minute(world, **changes)
    if offset is not None:
        minute = replace(minute, minute=minute.minute + offset)
    with pytest.raises(sa_exc.IntegrityError) as raised:
        await _insert(app, world, minute)
    assert violated_constraint(raised.value, CHECK_VIOLATION) == constraint


@pytest.mark.asyncio
async def test_a_signal_time_outside_the_minute_violates_its_check(
    world: World, app: Database
) -> None:
    signal = MinuteSignal(uuid.uuid4(), "ENERGIA", "asserted", 60_001, 0, 0, 0, 0)
    with pytest.raises(sa_exc.IntegrityError) as raised:
        await _insert(app, world, _minute(world, signals=(signal,)))
    assert violated_constraint(raised.value, CHECK_VIOLATION) == "zone_minute_signal_asserted_ms"


# --- Área histórica ----------


@pytest.mark.asyncio
async def test_a_stored_minute_keeps_its_area_when_the_zone_moves(
    world: World, app: Database, superuser: Any
) -> None:
    plant = world.seed.a.plants[1]
    minute = _minute(world, plant)
    assert await _insert(app, world, minute)
    other_area = uuid.uuid4()
    await superuser.execute(
        "INSERT INTO identity.area (area_id, organization_id, plant_id, code, name, created_at,"
        " created_by, updated_at, updated_by) VALUES ($1, $2, $3, 'AR-OTRA', 'Otra área', now(),"
        " $4, now(), $4)",
        other_area,
        world.seed.a.organization_id,
        plant.plant_id,
        world.seed.a.user_id,
    )
    await superuser.execute(
        "UPDATE identity.zone SET area_id = $1 WHERE zone_id = $2", other_area, plant.zone_id
    )
    later = _minute(world, plant, area_id=other_area)
    assert await _insert(app, world, later)
    rows = await superuser.fetch(
        "SELECT minute, area_id FROM fleet.zone_minute WHERE zone_id = $1 ORDER BY minute",
        plant.zone_id,
    )
    assert [(row["minute"], row["area_id"]) for row in rows] == [
        (minute.minute, plant.area_id),
        (later.minute, other_area),
    ]
    signals = await superuser.fetch(
        "SELECT DISTINCT area_id FROM fleet.zone_minute_signal WHERE minute = $1", minute.minute
    )
    assert [row["area_id"] for row in signals] == [plant.area_id]


@pytest.mark.asyncio
async def test_the_area_must_be_of_the_zone_plant(world: World, app: Database) -> None:
    foreign = world.seed.a.plants[1].area_id
    with pytest.raises(sa_exc.IntegrityError) as raised:
        await _insert(app, world, _minute(world, area_id=foreign))
    assert violated_constraint(raised.value, FOREIGN_KEY_VIOLATION) == "zone_minute_area_fkey"


# --- Solo anexar, turno y archivado ----------


@pytest.mark.asyncio
@pytest.mark.parametrize("table", MINUTE_TABLES)
async def test_the_minute_is_append_only(world: World, app: Database, table: str) -> None:
    minute = _minute(world)
    assert await _insert(app, world, minute)
    context = unit_context(world.seed.a.organization_id, ActorUnit.U03, kind=ActorKind.SYSTEM)
    for statement in (
        f"UPDATE fleet.{table} SET received_at = received_at",  # noqa: S608 - nombre fijo
        f"DELETE FROM fleet.{table}",  # noqa: S608 - nombre fijo
    ):
        with pytest.raises(sa_exc.DBAPIError):
            async with app.transaction(context) as transaction:
                await transaction.execute(text(statement))


_SUMMARY = (
    "INSERT INTO fleet.zone_shift_summary (organization_id, plant_id, area_id, zone_id,"
    " shift_date, shift_code, shift_start, shift_end, schedule_version, minutes_expected,"
    " minutes_received, running_ms, presence_ms, presence_running_ms, entries, computed_at)"
    " VALUES (:organization_id, :plant_id, :area_id, :zone_id, :shift_date, 'T1', :start,"
    " :end, 1, 480, :received, 1000, 500, 400, 3, :start)"
    " ON CONFLICT (zone_id, shift_date, shift_code) DO UPDATE SET"
    " minutes_received = excluded.minutes_received, computed_at = excluded.computed_at"
)


@pytest.mark.asyncio
async def test_the_shift_summary_is_recomputed_in_place_and_never_deleted(
    world: World, app: Database, superuser: Any
) -> None:
    plant = world.plant
    context = unit_context(world.seed.a.organization_id, ActorUnit.U03, kind=ActorKind.SYSTEM)
    start = world.month + dt.timedelta(days=3, hours=11)
    parameters = {
        "organization_id": world.seed.a.organization_id,
        "plant_id": plant.plant_id,
        "area_id": plant.area_id,
        "zone_id": plant.zone_id,
        "shift_date": start.date(),
        "start": start,
        "end": start + dt.timedelta(hours=8),
    }
    for received in (120, 480):
        async with app.transaction(context) as transaction:
            await transaction.execute(text(_SUMMARY), {**parameters, "received": received})
    rows = await superuser.fetch(
        "SELECT minutes_received FROM fleet.zone_shift_summary WHERE zone_id = $1",
        plant.zone_id,
    )
    assert [row["minutes_received"] for row in rows] == [480]
    with pytest.raises(sa_exc.DBAPIError):
        async with app.transaction(context) as transaction:
            await transaction.execute(text("DELETE FROM fleet.zone_shift_summary"))


@pytest.mark.asyncio
async def test_a_minute_outside_the_created_months_lands_in_the_default_partition(
    world: World, app: Database
) -> None:
    old = world.month - dt.timedelta(days=200)
    minute = _minute(world, minute=old.replace(second=0, microsecond=0))
    assert await _insert(app, world, minute)
    context = _provider(world)
    async with app.transaction(context) as transaction:
        rows = await PartitionMaintenance(clock=SimulatedClock(world.month)).report_default_rows(
            transaction
        )
    assert rows[PartitionedTable.ZONE_MINUTE] >= 1
    assert rows[PartitionedTable.ZONE_MINUTE_SIGNAL] >= 2
    assert rows[PartitionedTable.ZONE_SHIFT_SUMMARY] == 0


@pytest.mark.asyncio
async def test_the_archive_functions_know_the_minute_tables(
    world: World, app: Database, superuser: Any
) -> None:
    month = world.month
    context = _provider(world)
    for table in MINUTE_TABLES:
        partition = f"{table}_{month.year:04d}_{month.month:02d}"
        async with app.transaction(context) as transaction:
            (row,) = (
                await transaction.execute(
                    text(
                        "SELECT row_count, open_rows"
                        " FROM shared.vigia_table_partition_summary(:table, :partition)"
                    ),
                    {"table": f"fleet.{table}", "partition": partition},
                )
            ).all()
        expected = await superuser.fetchval(
            f"SELECT count(*) FROM fleet.{partition}"  # noqa: S608 - nombre fijo
        )
        assert (row.row_count, row.open_rows) == (expected, 0), table
    keys = await superuser.fetch(
        "SELECT (shared.vigia_table_partition_keys($1)).*", "fleet.zone_minute"
    )
    assert [tuple(key) for key in keys] == [("row_id", "minute", "false")]
    # El turno no vence en el piloto: no es archivable.
    with pytest.raises(asyncpg.exceptions.InvalidParameterValueError):
        await superuser.fetchval(
            "SELECT shared.vigia_attached_table_partition($1, $2)",
            "fleet.zone_shift_summary",
            f"zone_shift_summary_{month.year:04d}_{month.month:02d}",
        )


def _provider(world: World) -> ScopeContext:
    """El contexto del sistema de la proveedora: el de create_partitions y el archivado."""
    return unit_context(world.seed.provider_organization_id, ActorUnit.U02, kind=ActorKind.SYSTEM)
