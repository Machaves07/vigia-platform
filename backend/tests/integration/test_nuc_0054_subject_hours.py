"""``nuc_0054``: las horas con eventos de cada sujeto de la zona (O-90).

- lo anterior a la migración se rellena, también el de una organización suspendida, y lo posterior
  lo añade el disparador; un intento cortado tras crear la tabla se retoma;
- un escritor que no suelta el expediente hace fallar la migración a los 5 s, sin dejar nada, y se
  puede repetir;
- ``vigia_app`` solo la lee, y solo lo de su organización.

Que la cobertura da lo mismo con ella y no relee la historia lo comprueba
``test_coverage_zone_starter.py``; la política de proveedor, ``test_provider_policy_app.py``.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest

from tests.identity_db import set_scope
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_coverage_zone_starter import HOUR, MONTHS, T0, Event
from tests.integration.test_nuc_0053_period_indexes import _alembic, _database_at, _upgrade
from tests.volumetry.scale_data import (
    OBSERVABILITY_TYPE,
    OrganizationRef,
    ScaleWriter,
    create_partitions,
    historical_stamps,
    seed_organization,
)

pytestmark = pytest.mark.integration

_ROWS = "SELECT zone_id, subject, hour FROM ledger.observability_subject_hour"


async def _write(
    connection: Any, rng: random.Random, organization: OrganizationRef, events: Sequence[Event]
) -> None:
    plant = organization.plants[0]
    async with historical_stamps(connection):
        rows = [event.row(organization, plant) for event in events]
        await ScaleWriter(findings=[], seed=90)._insert(connection, organization, rows, rng)


async def _found(connection: Any) -> set[tuple[Any, ...]]:
    return {tuple(row) for row in await connection.fetch(_ROWS)}


def test_the_history_is_filled_and_the_trigger_adds_the_rest(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    rng = random.Random(90)  # noqa: S311 - sintético

    def story(organization: OrganizationRef, start: datetime) -> list[Event]:
        zone, sibling = organization.plants[0].zones
        return [
            Event(zone, "zone", start),
            Event(zone, "zone", start + timedelta(minutes=59, seconds=59)),  # la misma hora
            Event(zone, "camera", start, device=1),
            Event(zone, "signal_reader", start + HOUR),
            Event(sibling, "zone", start + 2 * HOUR),
        ]

    def expected(organization: OrganizationRef, start: datetime) -> set[tuple[Any, ...]]:
        zone, sibling = organization.plants[0].zones
        camera = story(organization, start)[2].row(organization, organization.plants[0]).content
        camera_id = camera.decode().split('"camera_id":"')[1][:36]
        return {
            (zone.zone_id, '{"kind": "zone"}', start),
            (zone.zone_id, f'{{"kind": "camera", "camera_id": "{camera_id}"}}', start),
            (zone.zone_id, '{"kind": "signal_reader"}', start + HOUR),
            (sibling.zone_id, '{"kind": "zone"}', start + 2 * HOUR),
        }

    async def before(dsn: str) -> tuple[OrganizationRef, OrganizationRef]:
        connection = await asyncpg.connect(dsn)
        try:
            await create_partitions(connection, MONTHS[0], MONTHS[-1])
            await connection.execute(
                "INSERT INTO ledger.record_type (record_type, writer_unit, chain_level,"
                " schema_version, content_schema, source_key_path)"
                " VALUES ($1, 'U-03', 'plant', 1, '{}', '/event_id')",
                OBSERVABILITY_TYPE,
            )
            since = datetime(2026, 1, 1, tzinfo=UTC)
            organizations = [
                await seed_organization(connection, rng, plants=1, zones_per_plant=2, since=since)
                for _ in range(2)
            ]
            for organization in organizations:
                await _write(connection, rng, organization, story(organization, T0))
            await connection.execute(
                "UPDATE identity.organization SET status = 'suspended' WHERE organization_id = $1",
                organizations[1].organization_id,
            )
            return organizations[0], organizations[1]
        finally:
            await connection.close()

    async def filled(dsn: str, *organizations: OrganizationRef) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            old = set().union(*(expected(o, T0) for o in organizations))
            assert await _found(connection) == old
            later = T0 + 30 * HOUR
            await _write(connection, rng, organizations[0], story(organizations[0], later))
            assert await _found(connection) == old | expected(organizations[0], later)
            # Un intento cortado antes de rellenar: la tabla está, la versión es la anterior.
            table = "ledger.observability_subject_hour"
            await connection.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
            await connection.execute(f'DELETE FROM {table} WHERE subject <> \'{{"kind": "zone"}}\'')  # noqa: S608
            await connection.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
            await connection.execute("UPDATE public.alembic_version SET version_num = 'nuc_0053'")
        finally:
            await connection.close()

    async def resumed(dsn: str, *organizations: OrganizationRef) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            assert await _found(connection) == set().union(
                *(expected(o, T0) for o in organizations),
                expected(organizations[0], T0 + 30 * HOUR),
            )
            assert await connection.fetchval("SELECT shared.vigia_schema_version()") >= 54
        finally:
            await connection.close()

    async def isolated(app: Any, own: OrganizationRef) -> None:
        try:
            zones = {zone.zone_id for zone in own.zones}
            assert await _found(app) == set()  # sin contexto no se ve nada
            async with app.transaction():
                await set_scope(app, own.organization_id)
                assert {row[0] for row in await _found(app)} == zones
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    async with app.transaction():
                        await app.execute(
                            "INSERT INTO ledger.observability_subject_hour"
                            " VALUES ($1, $2, $3, 'x', now())",
                            own.organization_id,
                            own.plants[0].plant_id,
                            own.zones[0].zone_id,
                        )
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await app.execute("DELETE FROM ledger.observability_subject_hour")
        finally:
            await app.close()

    with _database_at(postgres_endpoint, "nuc_0053") as database:
        dsn = database.as_role().dsn
        organizations = asyncio.run(before(dsn))
        _upgrade(database, "head")
        asyncio.run(filled(dsn, *organizations))
        _upgrade(database, "head")
        asyncio.run(resumed(dsn, *organizations))

        async def as_app() -> None:
            await isolated(await database.connect("vigia_app"), organizations[0])

        asyncio.run(as_app())


def test_a_writer_that_holds_the_ledger_makes_the_upgrade_fail_and_it_can_be_repeated(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    async def scenario(dsn: str, upgrade: Any) -> None:
        writer = await asyncpg.connect(dsn)
        try:
            async with writer.transaction():
                await writer.execute("LOCK TABLE ledger.ledger_record IN ROW EXCLUSIVE MODE")
                async with asyncio.timeout(60):
                    result = await asyncio.to_thread(upgrade)
            assert result.returncode != 0
            assert "lock timeout" in result.stderr
            state = await writer.fetchrow(
                "SELECT version_num, to_regclass('ledger.observability_subject_hour') AS made"
                " FROM public.alembic_version"
            )
            assert tuple(state) == ("nuc_0053", None)
            assert (await asyncio.to_thread(upgrade)).returncode == 0
        finally:
            await writer.close()

    with _database_at(postgres_endpoint, "nuc_0053") as database:
        asyncio.run(scenario(database.as_role().dsn, lambda: _alembic(database, "head")))
