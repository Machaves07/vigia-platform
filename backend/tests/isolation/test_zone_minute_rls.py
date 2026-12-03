"""Aislamiento de las seis tablas del minuto y del turno con dos organizaciones (TASK-617).

La base de ``tests/identity_db.py`` (proveedora y clientes A y B, dos plantas cada uno con área,
zona y nodo) con una fila de cada tabla en cada planta, sembrada como superusuario en el mes en
curso. Como ``vigia_app`` y como ``vigia_migrate`` (``FORCE`` también le aplica):

- con la organización de A, solo filas de A en las seis; sin la variable, ninguna;
- A no inserta filas con la organización de B ni actualiza las de B;
- un contexto de proveedor con concesión de una planta solo ve esa planta;
- cada tabla tiene ``FORCE ROW LEVEL SECURITY`` y exactamente las dos políticas de
  ``fleet.heartbeat_history``. Mutación ``m_sin_politica_rls`` (quitar la de organización de una
  tabla): la sonda de lectura deja de ver las filas propias y falla.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

import asyncpg  # type: ignore[import-untyped]
import pytest

from tests.identity_db import (
    IdentitySeed,
    MigratedDatabase,
    PlantRows,
    insert_concession,
    seeded_identity,
    set_scope,
)
from tests.integration.conftest import PostgresEndpoint

pytestmark = pytest.mark.integration

ROLES: Final = ("vigia_app", "vigia_migrate")
TABLES: Final = (
    "zone_minute",
    "zone_minute_signal",
    "zone_minute_condition",
    "zone_shift_summary",
    "zone_shift_signal",
    "zone_shift_condition",
)
SHIFT_TABLES: Final = TABLES[3:]


def _rows(organization_id: uuid.UUID, plant: PlantRows, at: dt.datetime) -> dict[str, Any]:
    """Una fila de cada tabla en ``plant``: ``(sentencia, argumentos)``."""
    place = (organization_id, plant.plant_id, plant.area_id, plant.zone_id)
    minute = (*place, plant.node_id, at, uuid.uuid4(), at)
    shift = (*place, at.date(), "T1")
    return {
        "zone_minute": (
            "INSERT INTO fleet.zone_minute (organization_id, plant_id, area_id, zone_id, node_id,"
            " minute, row_id, received_at, catalog_version, running_ms, presence_ms,"
            ' presence_running_ms, entries, "values", heartbeat_id)'
            " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 1, 1000, 1000, 500, 1, '{}', $9)",
            (*minute, uuid.uuid4()),
        ),
        "zone_minute_signal": (
            "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, area_id, zone_id,"
            " node_id, minute, row_id, received_at, signal_id, signal_code, value_at_close,"
            " asserted_ms, invalid_ms, changes, asserted_running_ms, deasserts_while_running)"
            " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'ENERGIA', 'asserted', 1, 0, 0, 0, 0)",
            (*minute, uuid.uuid4()),
        ),
        "zone_minute_condition": (
            "INSERT INTO fleet.zone_minute_condition (organization_id, plant_id, area_id,"
            " zone_id, node_id, minute, row_id, received_at, standard_id, standard_version,"
            " true_ms, entries) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 1, 0, 0)",
            (*minute, uuid.uuid4()),
        ),
        "zone_shift_summary": (
            "INSERT INTO fleet.zone_shift_summary (organization_id, plant_id, area_id, zone_id,"
            " shift_date, shift_code, shift_start, shift_end, schedule_version,"
            " minutes_expected, minutes_received, running_ms, presence_ms, presence_running_ms,"
            " entries, computed_at) VALUES ($1, $2, $3, $4, $5, $6, $7,"
            " $7::timestamptz + interval '8 hours', 1, 480, 0, 0, 0, 0, 0, $7)",
            (*shift, at),
        ),
        "zone_shift_signal": (
            "INSERT INTO fleet.zone_shift_signal (organization_id, plant_id, area_id, zone_id,"
            " shift_date, shift_code, signal_id, signal_code, asserted_ms, invalid_ms, changes,"
            " asserted_running_ms, deasserts_while_running, computed_at)"
            " VALUES ($1, $2, $3, $4, $5, $6, $7, 'ENERGIA', 0, 0, 0, 0, 0, $8)",
            (*shift, uuid.uuid4(), at),
        ),
        "zone_shift_condition": (
            "INSERT INTO fleet.zone_shift_condition (organization_id, plant_id, area_id, zone_id,"
            " shift_date, shift_code, standard_id, standard_version, true_ms, entries,"
            " computed_at) VALUES ($1, $2, $3, $4, $5, $6, $7, 1, 0, 0, $8)",
            (*shift, uuid.uuid4(), at),
        ),
    }


@dataclass(frozen=True)
class World:
    database: MigratedDatabase
    seed: IdentitySeed
    at: dt.datetime
    plant_concession: uuid.UUID
    """Concesión vigente de la planta 0 de A."""

    def zones(self, organization_id: uuid.UUID) -> set[uuid.UUID]:
        tenant = self.seed.a if organization_id == self.seed.a.organization_id else self.seed.b
        return {plant.zone_id for plant in tenant.plants}


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[World]:
    with seeded_identity(postgres_endpoint, "vigia_zone_minute_rls") as (database, seed):

        async def prepare() -> World:
            connection = await database.connect()
            try:
                at: dt.datetime = await connection.fetchval(
                    "SELECT (date_trunc('month', now() AT TIME ZONE 'UTC')"
                    " + interval '1 day 10 hours') AT TIME ZONE 'UTC'"
                )
                async with connection.transaction():
                    for tenant in (seed.a, seed.b):
                        for plant in tenant.plants:
                            for sql, arguments in _rows(tenant.organization_id, plant, at).values():
                                await connection.execute(sql, *arguments)
                concession = await insert_concession(
                    connection,
                    seed,
                    seed.a.organization_id,
                    scope_level="plant",
                    scope_id=seed.a.plants[0].plant_id,
                )
            finally:
                await connection.close()
            return World(database, seed, at, concession)

        yield asyncio.run(prepare())


async def _visible(
    connection: Any, table: str, organization_id: uuid.UUID | None, **scope: Any
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    async with connection.transaction():
        await set_scope(connection, organization_id, **scope)
        rows = await connection.fetch(
            f"SELECT organization_id, zone_id FROM fleet.{table}"  # noqa: S608 - nombre fijo
        )
    return [(row["organization_id"], row["zone_id"]) for row in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("table", TABLES)
async def test_each_organization_sees_only_its_own_rows(
    world: World, table: str, role: str
) -> None:
    connection = await world.database.connect(role)
    try:
        for tenant in (world.seed.a, world.seed.b):
            rows = await _visible(connection, table, tenant.organization_id)
            assert rows, f"{table}: la organización debe ver sus filas"
            assert {organization for organization, _ in rows} == {tenant.organization_id}
            assert {zone for _, zone in rows} == world.zones(tenant.organization_id)
        assert await _visible(connection, table, None) == []
    finally:
        await connection.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("table", TABLES)
async def test_a_cannot_write_rows_of_b(world: World, table: str) -> None:
    a, b = world.seed.a, world.seed.b
    later = world.at + dt.timedelta(days=1)
    sql, arguments = _rows(b.organization_id, b.plants[0], later)[table]
    connection = await world.database.connect("vigia_app")
    try:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError, match="row-level"):
            async with connection.transaction():
                await set_scope(connection, a.organization_id)
                await connection.execute(sql, *arguments)
        if table in SHIFT_TABLES:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await set_scope(connection, a.organization_id)
                foreign = await connection.execute(
                    f"UPDATE fleet.{table} SET computed_at = computed_at"  # noqa: S608
                    " WHERE organization_id = $1",
                    b.organization_id,
                )
                assert foreign == "UPDATE 0"
                own = await connection.execute(
                    f"UPDATE fleet.{table} SET computed_at = computed_at"  # noqa: S608
                )
                assert own == "UPDATE 2"
            finally:
                await transaction.rollback()
    finally:
        await connection.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("table", TABLES)
async def test_a_plant_concession_reaches_only_that_plant(world: World, table: str) -> None:
    a = world.seed.a
    connection = await world.database.connect("vigia_app")
    try:
        rows = await _visible(
            connection,
            table,
            a.organization_id,
            actor_kind="provider_user",
            concession_id=world.plant_concession,
        )
        assert {zone for _, zone in rows} == {a.plants[0].zone_id}
        without = await _visible(connection, table, a.organization_id, actor_kind="provider_user")
        assert without == []
    finally:
        await connection.close()


@pytest.mark.asyncio
async def test_every_table_forces_row_security_with_the_two_policies(world: World) -> None:
    connection = await world.database.connect()
    try:
        forced = {
            row["relname"]: (row["relrowsecurity"], row["relforcerowsecurity"])
            for row in await connection.fetch(
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE n.nspname = 'fleet' AND c.relname = ANY($1::text[])",
                list(TABLES),
            )
        }
        assert forced == dict.fromkeys(TABLES, (True, True))
        policies: dict[str, dict[str, tuple[str, str]]] = {}
        for row in await connection.fetch(
            "SELECT tablename, policyname, permissive, cmd, qual FROM pg_policies"
            " WHERE schemaname = 'fleet' AND tablename = ANY($1::text[])",
            list(TABLES),
        ):
            policies.setdefault(row["tablename"], {})[row["policyname"]] = (
                row["permissive"],
                row["cmd"],
            )
        expected = {
            "organization_isolation": ("PERMISSIVE", "ALL"),
            "provider_concession_scope": ("RESTRICTIVE", "ALL"),
        }
        assert policies == {table: expected for table in TABLES}
    finally:
        await connection.close()
