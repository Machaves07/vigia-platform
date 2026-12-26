"""Aislamiento de ``fleet.episode_photo_reversal`` en la base (contrato v1.8.0; BR-NUC-01; A-69).

Con dos organizaciones de ``tests/identity_db.py`` (dos plantas cada una), una foto por planta y
sus trozos cifrados, como ``vigia_app``:

- el contexto de una organización no ve ni escribe ni borra los trozos de la otra
  (``organization_isolation``);
- la proveedora con una concesión de **una sola planta** de A ve solo los trozos de esa planta
  (``provider_concession_scope``);
- **sonda negativa**: sin ``organization_isolation`` una organización ve los de la otra (en una
  transacción que se revierte), así que la prueba de arriba mide la política y no otra cosa.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any, Final

import asyncpg  # type: ignore[import-untyped]
import pytest
import pytest_asyncio

from tests.fleet_db import FleetScope, fleet_scopes
from tests.identity_db import (
    BASE_TIME,
    IdentitySeed,
    MigratedDatabase,
    insert_concession,
    seeded_identity,
    set_scope,
)
from tests.integration.conftest import PostgresEndpoint
from tests.isolation.test_episode_photo_rls import _INSERT as _PHOTO
from tests.isolation.test_episode_photo_rls import _row as _photo_row

pytestmark = pytest.mark.integration

PROVIDER: Final = "provider_user"
INSUFFICIENT_PRIVILEGE: Final = "42501"
PATCHES: Final = b'[{"region":{"x":0}}]'
_REVERSAL: Final = (
    "INSERT INTO fleet.episode_photo_reversal (organization_id, photo_id, plant_id, frame_at,"
    " received_at, patch_count, patches, patches_sha256) VALUES ($1, $2, $3, $4, $4, 1, $5, $6)"
)


@dataclass(frozen=True)
class World:
    database: MigratedDatabase
    identity: IdentitySeed
    photos: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID]]]
    """Por organización, ``(plant_id, photo_id)`` de cada foto con trozos."""
    spare: dict[uuid.UUID, FleetScope]
    """Una planta por organización, para intentar escribir en ella."""
    concession_id: uuid.UUID


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[World]:
    with seeded_identity(postgres_endpoint, "vigia_episode_photo_reversal_rls") as (
        database,
        identity,
    ):

        async def prepare() -> World:
            connection = await database.connect()
            photos: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID]]] = {}
            spare: dict[uuid.UUID, FleetScope] = {}
            try:
                for tenant in (identity.a, identity.b):
                    for scope in fleet_scopes(tenant):
                        row = _photo_row(scope)
                        await connection.execute(_PHOTO, *row)
                        await connection.execute(
                            _REVERSAL,
                            scope.organization_id,
                            row[1],
                            scope.plant_id,
                            BASE_TIME,
                            PATCHES,
                            hashlib.sha256(PATCHES).hexdigest(),
                        )
                        photos.setdefault(scope.organization_id, []).append(
                            (scope.plant_id, row[1])
                        )
                        spare.setdefault(scope.organization_id, scope)
                concession = await insert_concession(
                    connection,
                    identity,
                    identity.a.organization_id,
                    scope_level="plant",
                    scope_id=identity.a.plants[0].plant_id,
                    status="active",
                )
            finally:
                await connection.close()
            return World(database, identity, photos, spare, concession)

        yield asyncio.run(prepare())


@pytest_asyncio.fixture
async def app(world: World) -> AsyncIterator[Any]:
    connection = await world.database.connect("vigia_app")
    try:
        yield connection
    finally:
        await connection.close()


@pytest_asyncio.fixture
async def superuser(world: World) -> AsyncIterator[Any]:
    connection = await world.database.connect()
    try:
        yield connection
    finally:
        await connection.close()


class _Rollback(Exception):
    """Revierte la transacción de la sonda."""


async def _seen(
    connection: Any,
    organization_id: uuid.UUID,
    *,
    actor_kind: str = "user",
    concession_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    async with connection.transaction():
        await set_scope(
            connection, organization_id, actor_kind=actor_kind, concession_id=concession_id
        )
        rows = await connection.fetch("SELECT photo_id FROM fleet.episode_photo_reversal")
    return {row["photo_id"] for row in rows}


async def _attempt(connection: Any, organization_id: uuid.UUID, sql: str, *args: Any) -> str:
    """``ok``, ``none`` (no tocó ninguna fila) o el SQLSTATE, siempre revertido."""
    try:
        async with connection.transaction():
            await set_scope(connection, organization_id)
            status = await connection.execute(sql, *args)
            outcome = "none" if status.endswith(" 0") else "ok"
            raise _Rollback(outcome)
    except asyncpg.PostgresError as error:
        return str(error.sqlstate)
    except _Rollback as rolled:
        return str(rolled)


def _ids(world: World, organization_id: uuid.UUID) -> set[uuid.UUID]:
    return {photo for _, photo in world.photos[organization_id]}


@pytest.mark.asyncio
async def test_an_organization_neither_sees_nor_writes_nor_deletes_the_patches_of_the_other(
    app: Any, world: World
) -> None:
    a, b = world.identity.a.organization_id, world.identity.b.organization_id
    assert await _seen(app, a) == _ids(world, a)
    assert await _seen(app, b) == _ids(world, b)
    # Con el contexto de B, ni escribe trozos de una foto de A ni los borra.
    _, photo_of_a = world.photos[a][0]
    scope = world.spare[a]
    assert (
        await _attempt(
            app,
            b,
            _REVERSAL,
            a,
            photo_of_a,
            scope.plant_id,
            BASE_TIME,
            PATCHES,
            hashlib.sha256(PATCHES).hexdigest(),
        )
        == INSUFFICIENT_PRIVILEGE
    )
    deleted = await _attempt(
        app, b, "DELETE FROM fleet.episode_photo_reversal WHERE photo_id = $1", photo_of_a
    )
    assert deleted == "none"
    # Con el suyo, sí borra (y se revierte).
    assert (
        await _attempt(
            app, a, "DELETE FROM fleet.episode_photo_reversal WHERE photo_id = $1", photo_of_a
        )
        == "ok"
    )


@pytest.mark.asyncio
async def test_the_provider_reads_only_the_conceded_plant(app: Any, world: World) -> None:
    a = world.identity.a.organization_id
    conceded = world.identity.a.plants[0].plant_id
    seen = await _seen(app, a, actor_kind=PROVIDER, concession_id=world.concession_id)
    assert seen == {photo for plant, photo in world.photos[a] if plant == conceded}
    assert seen


@pytest.mark.asyncio
async def test_without_the_organization_policy_one_organization_sees_the_other(
    superuser: Any, app: Any, world: World
) -> None:
    a, b = world.identity.a.organization_id, world.identity.b.organization_id
    seen: set[uuid.UUID] = set()
    try:
        async with superuser.transaction():
            await superuser.execute(
                "DROP POLICY organization_isolation ON fleet.episode_photo_reversal"
            )
            # Sin la permisiva, nada pasaría: una que lo deja todo hace visible la otra.
            await superuser.execute(
                "CREATE POLICY open_probe ON fleet.episode_photo_reversal AS PERMISSIVE FOR ALL"
                " TO PUBLIC USING (true) WITH CHECK (true)"
            )
            await superuser.execute("SET LOCAL ROLE vigia_app")
            seen = await _seen(superuser, b)
            raise _Rollback("sonda")
    except _Rollback:
        pass
    assert _ids(world, a) <= seen
    # Revertida la sonda, la política vuelve a aislar.
    assert await _seen(app, b) == _ids(world, b)
