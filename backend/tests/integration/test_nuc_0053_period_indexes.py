"""``nuc_0053``: los índices parciales de la cobertura y las métricas por periodo (O-83).

El expediente ya tiene datos, así que la migración crea cada índice partición a partición con
``CONCURRENTLY``. Sobre una base en ``gob_0052`` se comprueba:

- la ingesta **no espera**: con la creación de un índice parada a la espera de un escritor, otro
  entra sin esperar (con un ``CREATE INDEX`` corriente se quedaría en la cola detrás de él), y un
  escritor que no suelta la tabla hace fallar la migración a los 5 s en vez de parar a los demás;
- un intento cortado a medias se **retoma**: conserva el índice terminado, rehace el que quedó
  inválido y acaba con los dos índices válidos y adjuntos en cada partición;
- una partición creada después nace con ellos.

Que el planificador los usa, con la seguridad a nivel de fila y en filas leídas, lo comprueban
``test_coverage_zone_starter.py`` y ``test_metrics_routes.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import subprocess
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Final

import asyncpg  # type: ignore[import-untyped]
import pytest

from tests.identity_db import MigratedDatabase, _admin
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_roles import (
    APP_PASSWORD_VARIABLE,
    MIGRATE_PASSWORD_VARIABLE,
    run_alembic,
)
from tests.volumetry.scale_data import create_partitions

pytestmark = pytest.mark.integration

SUFFIXES: Final = ("zone_observability", "zone_facts")
_COPIES: Final = (
    "SELECT c.relname AS partition, x.relname AS name, i.indisvalid AS valid, i.indexrelid AS oid"
    " FROM pg_inherits AS h JOIN pg_class AS c ON c.oid = h.inhrelid"
    " LEFT JOIN (pg_index AS i JOIN pg_class AS x ON x.oid = i.indexrelid"
    " JOIN pg_inherits AS a ON a.inhrelid = i.indexrelid"
    " AND a.inhparent = to_regclass('ledger.ledger_record_' || $1)) ON i.indrelid = c.oid"
    " WHERE h.inhparent = 'ledger.ledger_record'::regclass"
)
"""La copia adjunta del índice en cada partición (nula si le falta)."""


@contextlib.contextmanager
def _database_at(endpoint: PostgresEndpoint, revision: str) -> Iterator[MigratedDatabase]:
    name = f"nuc_0053_{secrets.token_hex(4)}"
    asyncio.run(_admin(endpoint, f"CREATE DATABASE {name}"))
    database = MigratedDatabase(
        endpoint, name, secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    )
    try:
        _upgrade(database, revision)
        yield database
    finally:
        asyncio.run(_admin(endpoint, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


def _upgrade(database: MigratedDatabase, revision: str) -> None:
    result = _alembic(database, revision)
    assert result.returncode == 0, result.stderr


def _alembic(database: MigratedDatabase, revision: str) -> subprocess.CompletedProcess[str]:
    return run_alembic(
        database.endpoint,
        database.database,
        {
            APP_PASSWORD_VARIABLE: database.app_password,
            MIGRATE_PASSWORD_VARIABLE: database.migrate_password,
        },
        "upgrade",
        revision,
    )


async def _assert_complete(connection: Any) -> dict[str, dict[str, Any]]:
    found = {}
    for suffix in SUFFIXES:
        copies = {row["partition"]: row for row in await connection.fetch(_COPIES, suffix)}
        assert copies
        assert all(row["valid"] for row in copies.values()), copies
        parent = f"ledger.ledger_record_{suffix}"
        assert await connection.fetchval(
            "SELECT indisvalid FROM pg_index WHERE indexrelid = $1::text::regclass", parent
        )
        found[suffix] = copies
    return found


def test_an_interrupted_upgrade_resumes_and_new_partitions_have_both_indexes(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    async def interrupted(dsn: str) -> tuple[str, int]:
        connection = await asyncpg.connect(dsn)
        try:
            partitions = [row["partition"] for row in await connection.fetch(_COPIES, "nada")]
            finished, broken = sorted(partitions)[:2]
            columns = "(organization_id, scope_zone_id, record_type)"
            where = "WHERE record_type <> 'observability_event_received'"
            await connection.execute("SET ROLE vigia_migrate")
            await connection.execute(
                f"CREATE INDEX ledger_record_zone_facts ON ONLY ledger.ledger_record"
                f" {columns} {where}"
            )
            for partition in (finished, broken):
                await connection.execute(
                    f"CREATE INDEX {partition}_zone_facts ON ledger.{partition} {columns} {where}"
                )
            await connection.execute("RESET ROLE")
            # Lo que deja un ``CREATE INDEX CONCURRENTLY`` cortado.
            await connection.execute(
                "UPDATE pg_index SET indisvalid = false WHERE indexrelid = $1::text::regclass",
                f"ledger.{broken}_zone_facts",
            )
            oid = await connection.fetchval(
                "SELECT $1::text::regclass::oid", f"ledger.{finished}_zone_facts"
            )
            return finished, oid
        finally:
            await connection.close()

    async def completed(dsn: str, finished: str, oid: int) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            before = await _assert_complete(connection)
            assert before["zone_facts"][finished]["oid"] == oid  # el terminado no se rehace
            later = datetime(2031, 5, 1, tzinfo=UTC)
            await create_partitions(connection, later, later)
            after = await _assert_complete(connection)
            assert set(after["zone_facts"]) - set(before["zone_facts"]) == {"ledger_record_2031_05"}
            assert await connection.fetchval("SELECT shared.vigia_schema_version()") >= 53
        finally:
            await connection.close()

    with _database_at(postgres_endpoint, "gob_0052") as database:
        dsn = database.as_role().dsn
        finished, oid = asyncio.run(interrupted(dsn))
        _upgrade(database, "head")
        asyncio.run(completed(dsn, finished, oid))


def test_the_ingest_does_not_wait_for_the_indexes(postgres_endpoint: PostgresEndpoint) -> None:
    async def scenario(database: MigratedDatabase) -> None:
        dsn = database.as_role().dsn
        writer, ingest = await asyncpg.connect(dsn), await asyncpg.connect(dsn)
        failures: list[BaseException] = []

        def upgrade() -> None:
            try:
                _upgrade(database, "head")
            except BaseException as error:
                failures.append(error)

        migration = threading.Thread(target=upgrade)
        try:
            # Un escritor a medias en una partición: CONCURRENTLY lo espera.
            async with writer.transaction():
                await writer.execute(
                    "LOCK TABLE ledger.ledger_record_default IN ROW EXCLUSIVE MODE"
                )
                migration.start()
                async with asyncio.timeout(60):
                    while not await ingest.fetchval(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                        " AND wait_event_type = 'Lock' AND query LIKE 'CREATE INDEX%'"
                    ):
                        assert migration.is_alive(), failures
                        await asyncio.sleep(0.05)
                # El candado de cualquier INSERT, en la tabla y en todas sus particiones.
                async with ingest.transaction():
                    await ingest.execute(
                        "LOCK TABLE ledger.ledger_record IN ROW EXCLUSIVE MODE NOWAIT"
                    )
            await asyncio.to_thread(migration.join)
            assert not failures
            await _assert_complete(ingest)
        finally:
            await writer.close()
            await ingest.close()

    with _database_at(postgres_endpoint, "gob_0052") as database:
        asyncio.run(scenario(database))


def test_a_writer_that_holds_the_table_makes_the_upgrade_fail_and_it_can_be_repeated(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    async def blocked(database: MigratedDatabase) -> subprocess.CompletedProcess[str]:
        writer = await asyncpg.connect(database.as_role().dsn)
        try:
            async with writer.transaction():
                await writer.execute("LOCK TABLE ledger.ledger_record IN ROW EXCLUSIVE MODE")
                async with asyncio.timeout(60):
                    return await asyncio.to_thread(_alembic, database, "head")
        finally:
            await writer.close()

    async def version(database: MigratedDatabase) -> Any:
        connection = await asyncpg.connect(database.as_role().dsn)
        try:
            return await connection.fetchval("SELECT version_num FROM public.alembic_version")
        finally:
            await connection.close()

    with _database_at(postgres_endpoint, "gob_0052") as database:
        result = asyncio.run(blocked(database))
        assert result.returncode != 0
        assert "lock timeout" in result.stderr
        assert asyncio.run(version(database)) == "gob_0052"
        _upgrade(database, "nuc_0053")
        assert asyncio.run(version(database)) == "nuc_0053"
