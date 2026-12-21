"""``gob_0056`` (A-152): desde ``gob_0055``, sobre una base propia, con una zona de la imagen
anterior.

- La zona que había queda igual, sin fecha: nada cambia al migrar.
- **Vuelta atrás:** la imagen anterior arranca sobre este esquema (su mínimo, 55, no lo supera) y da
  de alta zonas sin conocer la columna.
- Esta imagen exige la columna: no arranca sobre el esquema de antes.
- Repetida, no cambia nada.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import Any, Final

import pytest

from tests.identity_db import IdentitySeed, MigratedDatabase, insert_plant, seed_identity
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_node_api_process_context import _admin, _alembic
from vigia_platform.shared.schema_version import MINIMUM_SCHEMA_VERSION

pytestmark = pytest.mark.integration

PREVIOUS_HEAD: Final = "gob_0055"
PREVIOUS_MINIMUM: Final = 55


def test_gob_0056_changes_no_zone_and_the_previous_image_keeps_working(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    name = f"vigia_gob_0056_{secrets.token_hex(4)}"
    asyncio.run(_admin(postgres_endpoint, f"CREATE DATABASE {name}"))
    migrated = MigratedDatabase(
        postgres_endpoint, name, secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    )

    async def fetch(sql: str) -> list[dict[str, Any]]:
        connection = await migrated.connect()
        try:
            return [dict(row) for row in await connection.fetch(sql)]
        finally:
            await connection.close()

    def zones() -> dict[Any, dict[str, Any]]:
        rows = asyncio.run(fetch("SELECT * FROM identity.zone"))
        return {row["zone_id"]: row for row in rows}

    def version() -> int:
        (row,) = asyncio.run(fetch("SELECT shared.vigia_schema_version() AS version"))
        return int(row["version"])

    try:
        _alembic(migrated, PREVIOUS_HEAD)
        assert version() < MINIMUM_SCHEMA_VERSION

        async def previous_image_seeds() -> IdentitySeed:
            connection = await migrated.connect()
            try:
                return await seed_identity(connection)
            finally:
                await connection.close()

        seed = asyncio.run(previous_image_seeds())
        before = zones()
        assert before
        _alembic(migrated, "head")
        _alembic(migrated, "head")  # repetida, nada
        assert zones() == {zone: {**row, "counts_from": None} for zone, row in before.items()}
        assert PREVIOUS_MINIMUM <= MINIMUM_SCHEMA_VERSION <= version()

        async def previous_image_adds_a_zone() -> Any:
            connection = await migrated.connect()
            try:
                client = seed.a
                plant = await insert_plant(
                    connection, client.organization_id, client.user_id, seed.operator_id
                )
                return plant.zone_id
            finally:
                await connection.close()

        added = asyncio.run(previous_image_adds_a_zone())
        assert zones()[added]["counts_from"] is None
    finally:
        asyncio.run(_admin(postgres_endpoint, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
