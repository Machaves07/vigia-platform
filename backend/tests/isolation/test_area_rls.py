"""Seguridad a nivel de fila de ``identity.area`` con dos organizaciones (TASK-620, ``nuc_0048``).

La base migrada con la proveedora y los clientes A y B de ``tests/identity_db.py`` (cada planta
con su área y su zona del área), leída y escrita como ``vigia_app`` y como ``vigia_migrate``
(dueño de la tabla: ``FORCE`` también le aplica):

- con la organización de A, ninguna fila de B; los identificadores conocidos de B no aparecen ni
  se actualizan; sin la variable, cero filas; insertar un área de B desde A viola la política;
- un contexto de proveedor con concesión de una planta ve solo el área de esa planta;
- ``vigia_app`` nunca borra un área ni cambia su código, su planta o su alta;
- la clave foránea compuesta impide que una zona pertenezca a un área de otra planta.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
import pytest_asyncio

from tests.identity_db import (
    BASE_TIME,
    IdentitySeed,
    MigratedDatabase,
    insert_concession,
    seeded_identity,
    set_scope,
)
from tests.integration.conftest import PostgresEndpoint

pytestmark = pytest.mark.integration

ROLES = ("vigia_app", "vigia_migrate")


@dataclass(frozen=True)
class World:
    database: MigratedDatabase
    seed: IdentitySeed
    plant_concession: uuid.UUID
    """Concesión vigente de la planta 0 de A."""


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[World]:
    with seeded_identity(postgres_endpoint, "vigia_area_rls") as (database, seed):

        async def prepare() -> uuid.UUID:
            connection = await database.connect()
            try:
                return await insert_concession(
                    connection,
                    seed,
                    seed.a.organization_id,
                    scope_level="plant",
                    scope_id=seed.a.plants[0].plant_id,
                )
            finally:
                await connection.close()

        yield World(database, seed, asyncio.run(prepare()))


@pytest_asyncio.fixture
async def app(world: World) -> AsyncIterator[Any]:
    connection = await world.database.connect("vigia_app")
    try:
        yield connection
    finally:
        await connection.close()


def _areas(tenant: Any) -> set[uuid.UUID]:
    return {plant.area_id for plant in tenant.plants}


async def _visible(connection: Any, organization_id: Any, **scope: Any) -> set[uuid.UUID]:
    async with connection.transaction():
        await set_scope(connection, organization_id, **scope)
        return {
            row["area_id"] for row in await connection.fetch("SELECT area_id FROM identity.area")
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ROLES)
async def test_each_organization_sees_only_its_own_areas(world: World, role: str) -> None:
    a, b = world.seed.a, world.seed.b
    connection = await world.database.connect(role)
    try:
        assert await _visible(connection, a.organization_id) == _areas(a)
        assert await _visible(connection, b.organization_id) == _areas(b)
        assert await _visible(connection, None) == set()
        async with connection.transaction():
            await set_scope(connection, a.organization_id)
            known_b = await connection.fetch(
                "SELECT 1 FROM identity.area WHERE area_id = ANY($1::uuid[])", list(_areas(b))
            )
            assert known_b == []
    finally:
        await connection.close()


@pytest.mark.asyncio
async def test_a_cannot_write_areas_of_b(world: World, app: Any) -> None:
    a, b = world.seed.a, world.seed.b
    plant_b = b.plants[0].plant_id
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError, match="row-level security"):
        async with app.transaction():
            await set_scope(app, a.organization_id)
            await app.execute(
                "INSERT INTO identity.area (area_id, organization_id, plant_id, code, name,"
                " created_at, created_by, updated_at, updated_by)"
                " VALUES ($1, $2, $3, 'AR-INTRUSA', 'Área intrusa', $4, $5, $4, $5)",
                uuid.uuid4(),
                b.organization_id,
                plant_b,
                BASE_TIME,
                b.user_id,
            )
    transaction = app.transaction()
    await transaction.start()
    try:
        await set_scope(app, a.organization_id)
        renamed = await app.execute(
            "UPDATE identity.area SET name = 'Reescrita' WHERE area_id = ANY($1::uuid[])",
            list(_areas(b)),
        )
        assert renamed == "UPDATE 0"
        assert await app.execute("UPDATE identity.area SET name = 'Propia'") == "UPDATE 2"
    finally:
        await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ROLES)
async def test_a_plant_concession_reaches_only_the_area_of_that_plant(
    world: World, role: str
) -> None:
    a = world.seed.a
    connection = await world.database.connect(role)
    try:
        visible = await _visible(
            connection,
            a.organization_id,
            actor_kind="provider_user",
            concession_id=world.plant_concession,
        )
        assert visible == {a.plants[0].area_id}
        # Actor del proveedor sin concesión: nada (fallo cerrado).
        assert await _visible(connection, a.organization_id, actor_kind="provider_user") == set()
    finally:
        await connection.close()


@pytest.mark.asyncio
async def test_vigia_app_never_deletes_an_area_nor_changes_its_identity(
    world: World, app: Any
) -> None:
    a = world.seed.a
    area_id = a.plants[0].area_id
    for statement in (
        "DELETE FROM identity.area WHERE area_id = $1",
        "UPDATE identity.area SET code = 'AR-OTRO' WHERE area_id = $1",
        "UPDATE identity.area SET plant_id = organization_id WHERE area_id = $1",
        "UPDATE identity.area SET created_by = updated_by WHERE area_id = $1",
    ):
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            async with app.transaction():
                await set_scope(app, a.organization_id)
                await app.execute(statement, area_id)


@pytest.mark.asyncio
async def test_a_zone_only_belongs_to_an_area_of_its_plant(world: World, app: Any) -> None:
    a = world.seed.a
    first, second = a.plants
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError, match="zone_area_fkey"):
        async with app.transaction():
            await set_scope(app, a.organization_id)
            await app.execute(
                "UPDATE identity.zone SET area_id = $1 WHERE zone_id = $2",
                second.area_id,
                first.zone_id,
            )
    # Y un área de otra organización, tampoco (la clave lleva la organización).
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError, match="zone_area_fkey"):
        async with app.transaction():
            await set_scope(app, a.organization_id)
            await app.execute(
                "UPDATE identity.zone SET area_id = $1 WHERE zone_id = $2",
                world.seed.b.plants[0].area_id,
                first.zone_id,
            )
