"""``laz_0054`` con un escritor a medias (A-143 y A-144).

La instalación para antes la ingesta, la consola y el trabajador, pero puede quedar una transacción
sin cerrar. La migración pide un candado en las tablas que citan sus claves foráneas: si no lo
consigue en 5 s falla **entera**, no deja nada y se puede repetir.
"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest

from tests.identity_db import MigratedDatabase
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_nuc_0053_period_indexes import _alembic, _database_at, _upgrade

pytestmark = pytest.mark.integration


async def _left(database: MigratedDatabase) -> tuple[Any, ...]:
    """La versión, y lo que la migración crea: las dos tablas y las dos columnas."""
    connection = await asyncpg.connect(database.as_role().dsn)
    try:
        row = await connection.fetchrow(
            "SELECT (SELECT version_num FROM public.alembic_version) AS version,"
            " to_regclass('loop.interim_control') IS NOT NULL AS control,"
            " to_regclass('catalog.usage_approval_without_agreement') IS NOT NULL AS approval,"
            " (SELECT count(*) FROM information_schema.columns WHERE table_schema = 'loop'"
            " AND table_name = 'plant_loop_configuration'"
            " AND column_name LIKE 'interim_control_review_%') AS parameters"
        )
        return tuple(row)
    finally:
        await connection.close()


@pytest.mark.parametrize(
    "table",
    # La última que toca: lo creado antes tampoco puede quedar.
    ["loop.corrective_action", "loop.plant_loop_configuration"],
)
def test_m_migracion_a_medias_a_half_done_writer_leaves_nothing_and_it_can_be_repeated(
    postgres_endpoint: PostgresEndpoint, table: str
) -> None:
    async def blocked(database: MigratedDatabase) -> int:
        writer = await asyncpg.connect(database.as_role().dsn)
        try:
            async with writer.transaction():
                await writer.execute(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE")
                async with asyncio.timeout(60):
                    done = await asyncio.to_thread(_alembic, database, "laz_0054")
                return done.returncode
        finally:
            await writer.close()

    with _database_at(postgres_endpoint, "nuc_0053") as database:
        # Dentro del minuto que se le da: se rinde, no espera al escritor.
        assert asyncio.run(blocked(database)) != 0
        assert asyncio.run(_left(database)) == ("nuc_0053", False, False, 0)
        _upgrade(database, "laz_0054")
        assert asyncio.run(_left(database)) == ("laz_0054", True, True, 2)
