"""Tarea ``summarize_zone_shifts`` contra PostgreSQL 16 real (TASK-618; V3.9).

Base migrada con los clientes A y B de ``tests/identity_db.py`` (dos plantas cada uno, con zona,
nodo y área, zona horaria ``America/Bogota``); los minutos los escribe el almacén de TASK-617 y el
resumen la tarea, como ``vigia_app``, con un reloj simulado. Criterios de TASK-618:

- **Turno de noche**: 23:30 del 15-12 y 05:59 del 16-12 caen en ``T3`` del 15-12; 06:00 del 16-12,
  en ``T1`` del 16-12.
- **Suma exacta** contra la referencia en Python (``p_turno_suma_minutos`` sobre la base), también
  por señal y por condición.
- **Idempotencia y concurrencia**: dos ejecuciones seguidas o a la vez dejan las mismas filas que
  una. Mutación ``m_suma_sobre_lo_guardado`` (sumar a lo guardado): la detecta.
- **Cambio de horario**: una versión que rige en mitad de un turno no lo cambia; el siguiente usa
  la nueva (``schedule_version``).
- **Datos faltantes**: 400 de 480 minutos dan ``minutes_received = 400``, nunca se rellena.
- Sin horario, ningún resumen. **RLS** del horario con dos organizaciones.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg  # type: ignore[import-untyped]
import pytest
import pytest_asyncio

from tests.identity_db import (
    IdentitySeed,
    MigratedDatabase,
    PlantRows,
    insert_plant,
    seeded_identity,
    set_scope,
)
from tests.integration.conftest import PostgresEndpoint
from tests.outbox_support import app_database
from tests.writer_support import unit_context
from vigia_platform.fleet.adapters.postgres.zone_minute_store import (
    MinuteCondition,
    MinuteSignal,
    PostgresZoneMinuteStore,
    ZoneMinute,
)
from vigia_platform.fleet.application.shift_summary import ShiftSummarizer
from vigia_platform.shared.clock import SimulatedClock
from vigia_platform.shared.context import ActorKind, ActorUnit, ScopeContext
from vigia_platform.shared.db import Database

pytestmark = pytest.mark.integration

BOGOTA = ZoneInfo("America/Bogota")
GACHANCIPA = [
    {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
    {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
    {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
]
SIGNAL = uuid.UUID("00000000-0000-4000-8000-000000000618")
STANDARD = uuid.UUID("00000000-0000-4000-8000-000000000619")


def local(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=BOGOTA).astimezone(dt.UTC)


@dataclass(frozen=True)
class World:
    database: MigratedDatabase
    seed: IdentitySeed


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[World]:
    with seeded_identity(postgres_endpoint, "vigia_shift_summary") as (database, seed):
        yield World(database, seed)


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


def _system(organization_id: uuid.UUID) -> ScopeContext:
    return unit_context(organization_id, ActorUnit.U03, kind=ActorKind.SYSTEM)


async def _schedule(
    superuser: Any,
    seed: IdentitySeed,
    plant: PlantRows,
    version: int,
    effective_from: dt.datetime,
    shifts: list[dict[str, str]] = GACHANCIPA,
) -> None:
    await superuser.execute(
        "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
        " effective_from, set_by, reason_es, created_at)"
        " VALUES ($1, $2, $3, $4::jsonb, $5, $6, 'Horario sintético de la planta', $5)"
        " ON CONFLICT DO NOTHING",
        seed.a.organization_id,
        plant.plant_id,
        version,
        json.dumps(shifts),
        effective_from,
        seed.a.user_id,
    )


def _minute(plant: PlantRows, at: dt.datetime, index: int, *, detail: bool = True) -> ZoneMinute:
    """Un minuto con valores que dependen de ``index`` (para que las sumas distingan filas)."""
    running = 30_000 + 37 * index % 30_000
    presence = 10_000 + 53 * index % 20_000
    return ZoneMinute(
        plant_id=plant.plant_id,
        area_id=plant.area_id,
        zone_id=plant.zone_id,
        node_id=plant.node_id,
        minute=at,
        catalog_version=1,
        running_ms=running,
        presence_ms=presence,
        presence_running_ms=min(running, presence) // 2,
        entries=index % 3,
        values={},
        heartbeat_id=uuid.uuid4(),
        received_at=at + dt.timedelta(seconds=70),
        signals=(
            (MinuteSignal(SIGNAL, "ENERGIA", "asserted", 40_000, index % 100, 1, 20_000, 0),)
            if detail
            else ()
        ),
        conditions=((MinuteCondition(STANDARD, 1, 1_000 + index, 1),) if detail else ()),
    )


async def _insert(app: Database, seed: IdentitySeed, minutes: list[ZoneMinute]) -> None:
    store = PostgresZoneMinuteStore(clock=SimulatedClock(local(1, 0)))
    async with app.transaction(_system(seed.a.organization_id)) as transaction:
        for minute in minutes:
            await store.insert(transaction, minute)


async def _summarize(app: Database, seed: IdentitySeed, now: dt.datetime) -> None:
    async with app.transaction(_system(seed.a.organization_id)) as transaction:
        await ShiftSummarizer(clock=SimulatedClock(now)).summarize(transaction)


async def _rows(superuser: Any, table: str, zone_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = await superuser.fetch(
        f"SELECT * FROM fleet.{table} WHERE zone_id = $1"  # noqa: S608 - nombre fijo
        " ORDER BY shift_date, shift_code",
        zone_id,
    )
    return [dict(row) for row in rows]


def _oracle(minutes: list[ZoneMinute]) -> dict[tuple[dt.date, str], tuple[int, ...]]:
    """La suma por turno, calculada en Python con el horario de Gachancipá."""
    totals: dict[tuple[dt.date, str], list[int]] = defaultdict(lambda: [0] * 6)
    for minute in minutes:
        local_time = minute.minute.astimezone(BOGOTA)
        hour = local_time.hour
        if 6 <= hour < 14:
            key = (local_time.date(), "T1")
        elif 14 <= hour < 22:
            key = (local_time.date(), "T2")
        else:
            day = local_time.date() if hour >= 22 else local_time.date() - dt.timedelta(days=1)
            key = (day, "T3")
        row = totals[key]
        row[0] += 1
        row[1] += minute.running_ms
        row[2] += minute.presence_ms
        row[3] += minute.presence_running_ms
        row[4] += minute.entries
        row[5] += sum(signal.invalid_ms for signal in minute.signals)
    return {key: tuple(value) for key, value in totals.items()}


def _summary(
    rows: list[dict[str, Any]], signals: list[dict[str, Any]]
) -> dict[Any, tuple[int, ...]]:
    invalid = {(row["shift_date"], row["shift_code"]): row["invalid_ms"] for row in signals}
    return {
        (row["shift_date"], row["shift_code"]): (
            row["minutes_received"],
            row["running_ms"],
            row["presence_ms"],
            row["presence_running_ms"],
            row["entries"],
            invalid[(row["shift_date"], row["shift_code"])],
        )
        for row in rows
    }


@pytest.mark.asyncio
async def test_night_shift_exact_sums_idempotence_and_concurrency(
    world: World, app: Database, superuser: Any
) -> None:
    seed, plant = world.seed, world.seed.a.plants[0]
    await _schedule(superuser, seed, plant, 1, local(1, 0))
    instants = [local(15, 23, 30), local(16, 5, 59), local(16, 6, 0), local(16, 13, 59)]
    instants += [local(16, 14) + dt.timedelta(minutes=7 * n) for n in range(20)]
    minutes = [_minute(plant, at, index) for index, at in enumerate(instants)]
    await _insert(app, seed, minutes)
    now = local(17, 8)
    await _summarize(app, seed, now)
    first = await _rows(superuser, "zone_shift_summary", plant.zone_id)
    signals = await _rows(superuser, "zone_shift_signal", plant.zone_id)
    conditions = await _rows(superuser, "zone_shift_condition", plant.zone_id)
    # Turno de noche: 23:30 del 15 y 05:59 del 16, en T3 del 15; 06:00 del 16, en T1 del 16.
    assert {(row["shift_date"], row["shift_code"]) for row in first} == {
        (dt.date(2026, 12, 15), "T3"),
        (dt.date(2026, 12, 16), "T1"),
        (dt.date(2026, 12, 16), "T2"),
    }
    assert _summary(first, signals) == _oracle(minutes)
    night = next(row for row in first if row["shift_code"] == "T3")
    assert (night["shift_start"], night["shift_end"]) == (local(15, 22), local(16, 6))
    assert (night["minutes_expected"], night["minutes_received"], night["schedule_version"]) == (
        480,
        2,
        1,
    )
    assert night["area_id"] == plant.area_id and night["computed_at"] == now
    by_condition = {(row["shift_date"], row["shift_code"]): row["true_ms"] for row in conditions}
    assert by_condition[(dt.date(2026, 12, 15), "T3")] == 1_000 + 1_001
    assert all(row["signal_code"] == "ENERGIA" for row in signals)
    # Otra vez, y dos a la vez: las mismas filas, sin duplicados ni totales dobles.
    await _summarize(app, seed, now)
    await asyncio.gather(_summarize(app, seed, now), _summarize(app, seed, now))
    for table, before in (
        ("zone_shift_summary", first),
        ("zone_shift_signal", signals),
        ("zone_shift_condition", conditions),
    ):
        assert await _rows(superuser, table, plant.zone_id) == before, table
    # Un minuto tardío del T3: el recálculo lo suma una vez, sin sumar lo ya guardado.
    late = _minute(plant, local(16, 3), 99)
    await _insert(app, seed, [late])
    await _summarize(app, seed, local(17, 9))
    after = await _rows(superuser, "zone_shift_summary", plant.zone_id)
    signals_after = await _rows(superuser, "zone_shift_signal", plant.zone_id)
    assert _summary(after, signals_after) == _oracle([*minutes, late])


@pytest.mark.asyncio
async def test_a_schedule_change_at_a_boundary_only_affects_the_next_shifts(
    world: World, app: Database, superuser: Any
) -> None:
    seed, plant = world.seed, world.seed.a.plants[1]
    await _schedule(superuser, seed, plant, 1, local(1, 0))
    # 3x8 → 2x12 desde las 06:00 del 17-12: el fin del T3 del 16-12 y el inicio del T1 nuevo.
    await _schedule(
        superuser,
        seed,
        plant,
        2,
        local(17, 6),
        [
            {"code": "T1", "start_local": "06:00", "end_local": "18:00"},
            {"code": "T2", "start_local": "18:00", "end_local": "06:00"},
        ],
    )
    minutes = [
        _minute(plant, local(16, 7), 1),
        _minute(plant, local(17, 5), 2),
        _minute(plant, local(17, 19), 3),
    ]
    await _insert(app, seed, minutes)
    await _summarize(app, seed, local(18, 8))
    rows = await _rows(superuser, "zone_shift_summary", plant.zone_id)
    found = {(row["shift_date"], row["shift_code"]): row["schedule_version"] for row in rows}
    assert found == {
        (dt.date(2026, 12, 16), "T1"): 1,
        (dt.date(2026, 12, 16), "T3"): 1,
        (dt.date(2026, 12, 17), "T2"): 2,
    }
    by_key = {(row["shift_date"], row["shift_code"]): row for row in rows}
    night, new = by_key[(dt.date(2026, 12, 16), "T3")], by_key[(dt.date(2026, 12, 17), "T2")]
    assert (night["shift_start"], night["shift_end"]) == (local(16, 22), local(17, 6))
    assert new["minutes_expected"] == 720
    assert (new["shift_start"], new["shift_end"]) == (local(17, 18), local(18, 6))


@pytest.mark.asyncio
async def test_missing_minutes_are_never_filled(
    world: World, app: Database, superuser: Any
) -> None:
    seed, plant = world.seed, world.seed.a.plants[0]
    await _schedule(superuser, seed, plant, 1, local(1, 0))
    minutes = [
        _minute(plant, local(18, 6) + dt.timedelta(minutes=n), n, detail=False) for n in range(400)
    ]
    await _insert(app, seed, minutes)
    await _summarize(app, seed, local(18, 15))
    rows = await _rows(superuser, "zone_shift_summary", plant.zone_id)
    (morning,) = [row for row in rows if row["shift_date"] == dt.date(2026, 12, 18)]
    assert (morning["minutes_expected"], morning["minutes_received"]) == (480, 400)
    assert morning["running_ms"] == sum(minute.running_ms for minute in minutes)


@pytest.mark.asyncio
async def test_without_a_schedule_no_summary_is_written(
    world: World, app: Database, superuser: Any
) -> None:
    seed = world.seed
    b_plant = seed.b.plants[0]
    store = PostgresZoneMinuteStore(clock=SimulatedClock(local(1, 0)))
    minute = replace(_minute(b_plant, local(16, 7), 5), area_id=b_plant.area_id)
    async with app.transaction(_system(seed.b.organization_id)) as transaction:
        await store.insert(transaction, minute)
        await ShiftSummarizer(clock=SimulatedClock(local(17, 8))).summarize(transaction)
    assert await _rows(superuser, "zone_shift_summary", b_plant.zone_id) == []


@pytest.mark.asyncio
async def test_no_organization_reads_or_writes_the_schedule_of_the_other(
    world: World, superuser: Any
) -> None:
    seed = world.seed
    # Una planta propia: no depende del orden de las otras pruebas del módulo.
    plant = await insert_plant(superuser, seed.a.organization_id, seed.a.user_id, seed.a.user_id)
    await _schedule(superuser, seed, plant, 1, local(20, 0))
    connection = await world.database.connect("vigia_app")
    try:
        async with connection.transaction():
            await set_scope(connection, seed.b.organization_id)
            seen = await connection.fetch("SELECT plant_id FROM fleet.plant_shift_schedule")
            assert seen == []
        async with connection.transaction():
            await set_scope(connection, seed.a.organization_id)
            own = await connection.fetch("SELECT plant_id FROM fleet.plant_shift_schedule")
            assert own
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError, match="row-level"):
            async with connection.transaction():
                await set_scope(connection, seed.b.organization_id)
                await connection.execute(
                    "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version,"
                    " shifts, effective_from, set_by, reason_es, created_at)"
                    " VALUES ($1, $2, 99, $4::jsonb, now(), $3, 'Intrusión sintética', now())",
                    seed.a.organization_id,
                    plant.plant_id,
                    seed.a.user_id,
                    json.dumps(GACHANCIPA),
                )
        # Solo anexar: ni la propia organización cambia ni borra una versión.
        for statement in (
            "UPDATE fleet.plant_shift_schedule SET reason_es = reason_es",
            "DELETE FROM fleet.plant_shift_schedule",
        ):
            with pytest.raises(asyncpg.exceptions.PostgresError):
                async with connection.transaction():
                    await set_scope(connection, seed.a.organization_id)
                    await connection.execute(statement)
    finally:
        await connection.close()
