"""El iniciador de zona en un instante, sin releer la historia de la zona (O-79).

``_ZONE_STARTER_AT`` pasó de marcar toda la historia de observabilidad de la zona (217 011 eventos
en la planta real, 8 s por detalle de hallazgo) a recorrer el índice por ``occurred_at`` hacia
atrás. Aquí se comprueba, en PostgreSQL 16 con las particiones reales y como ``vigia_app``:

- **Equivalencia**: la sentencia anterior queda solo en este módulo, como oráculo
  (``ORACLE_SQL``), y las dos dan las mismas filas y el mismo primer reporte en cada milisegundo
  de historias generadas (empates, huérfanos, tramos sin cerrar, cierres dobles, cierres que
  llegan antes que su apertura o meses después, aperturas de otra zona, otros sujetos, varias
  particiones) y de las dirigidas.
- **Coste**: con plan a medida y genérico, las filas y los bloques leídos no dependen de la
  historia de ``signal_reader`` anterior al iniciador ni posterior al instante. Se cuentan filas y
  bloques, no segundos.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from vigia_contracts.canonical import canonicalize

from tests.identity_db import MigratedDatabase, migrated_database, set_scope
from tests.integration.conftest import PostgresEndpoint
from tests.volumetry.scale_data import (
    OBSERVABILITY_TYPE,
    OrganizationRef,
    PlantRef,
    ScaleWriter,
    ZoneRef,
    _Row,
    create_partitions,
    historical_stamps,
    seed_organization,
    stamp,
)
from vigia_platform.ledger.application import coverage

pytestmark = pytest.mark.integration

MS: Final = timedelta(milliseconds=1)
T0: Final = datetime(2026, 9, 10, 12, 0, tzinfo=UTC)
MONTHS: Final = tuple(datetime(2026, month, 20, tzinfo=UTC) for month in (9, 10, 11))
"""Mes en que se **recibe** cada registro: la partición, sin relación con cuándo empezó."""

ORACLE_SQL: Final = """
WITH ev AS MATERIALIZED (
SELECT r.record_id, r.received_at,
r.content_json ->> 'event_id' AS event_key,
r.content_json ->> 'opened_event_id' AS opened_key,
r.content_json ->> 'phase' AS phase,
r.content_json -> 'subject' AS subject,
CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at
FROM ledger.ledger_record AS r
WHERE r.organization_id = :organization_id
AND r.scope_zone_id = :zone_id
AND r.record_type = 'observability_event_received'),
opened AS (SELECT DISTINCT event_key
FROM ev
WHERE phase = 'opened'),
marked AS (SELECT ev.*, (ev.phase = 'opened' OR o.event_key IS NULL) AS starter
FROM ev
LEFT JOIN opened AS o ON o.event_key = ev.opened_key),
chosen AS (SELECT record_id, received_at, event_key, phase
FROM marked
WHERE starter
AND subject ->> 'kind' = 'zone'
AND date_trunc('milliseconds', started_at) <= CAST(:instant AS timestamptz)
ORDER BY date_trunc('milliseconds', started_at) DESC,
CAST(event_key AS uuid) DESC LIMIT 1),
picked AS (
SELECT record_id, received_at
FROM chosen
UNION ALL
SELECT e.record_id, e.received_at
FROM ev AS e
JOIN chosen AS c ON c.phase = 'opened'
AND e.opened_key = c.event_key
WHERE e.phase = 'closed'),
events AS (SELECT r.record_id,
CAST(r.content_json ->> 'event_id' AS uuid) AS event_id,
r.content_json -> 'subject' ->> 'kind' AS subject_kind,
CAST(r.content_json -> 'subject' ->> 'camera_id' AS uuid) AS camera_id,
CAST(r.content_json -> 'subject' ->> 'signal_id' AS uuid) AS signal_id,
r.content_json ->> 'phase' AS phase,
r.content_json ->> 'state' AS state,
ARRAY(SELECT jsonb_array_elements_text(r.content_json -> 'causes')) AS causes,
CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at,
CAST(r.content_json ->> 'ended_at' AS timestamptz) AS ended_at,
CAST(r.content_json ->> 'opened_event_id' AS uuid) AS opened_event_id,
CAST(r.content_json -> 'node_time' -> 'clock' ->> 'offset_ms' AS bigint) AS clock_offset_ms
FROM picked AS p
JOIN ledger.ledger_record AS r ON r.record_id = p.record_id
AND r.received_at = p.received_at
WHERE r.organization_id = :organization_id
AND r.scope_zone_id = :zone_id
AND r.record_type = 'observability_event_received')
SELECT f.first_report_at, e.*
FROM (SELECT min(started_at) AS first_report_at
FROM ev) AS f
LEFT JOIN events AS e ON true
"""
"""La sentencia de antes de O-79, literal: marca toda la historia de la zona."""


# --- Entorno ----------------------------------------------------------------------------------


@dataclass
class Ledger:
    migrated: MigratedDatabase
    loop: asyncio.Runner
    admin: Any
    app: Any
    settings: tuple[str, ...]
    rng: random.Random = field(default_factory=lambda: random.Random(79))  # noqa: S311 - sintético

    def site(self) -> tuple[OrganizationRef, ZoneRef, ZoneRef]:
        """Organización nueva (cadena nueva) con la zona y su vecina de planta."""
        organization: OrganizationRef = self.loop.run(
            seed_organization(
                self.admin,
                self.rng,
                plants=1,
                zones_per_plant=2,
                since=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        zone, sibling = organization.plants[0].zones
        return organization, zone, sibling

    def write(self, organization: OrganizationRef, events: Sequence[Event]) -> None:
        """Por el disparador real, en orden de recepción y con la partición de cada uno."""
        plant = organization.plants[0]
        rows = [event.row(organization, plant) for event in events]
        rows.sort(key=lambda row: row.received_at)

        async def insert() -> None:
            writer = ScaleWriter(findings=[], seed=79)
            async with historical_stamps(self.admin):
                await writer._insert(self.admin, organization, rows, self.rng)

        if rows:
            self.loop.run(insert())

    def starter(
        self, sql: str, organization: OrganizationRef, zone: ZoneRef, instant: datetime
    ) -> tuple[datetime | None, set[tuple[Any, ...]]]:
        """``(first_report_at, filas)`` de ``sql`` como ``vigia_app`` con su alcance."""

        async def read() -> Any:
            async with self.app.transaction():
                await set_scope(self.app, organization.organization_id)
                for setting in self.settings if sql is NEW_SQL else ():
                    await self.app.execute(setting)
                return await self.app.fetch(
                    numbered(sql), organization.organization_id, zone.zone_id, instant
                )

        rows = self.loop.run(read())
        assert rows
        (first,) = {row["first_report_at"] for row in rows}
        found = [
            tuple(tuple(v) if isinstance(v, list) else v for v in tuple(row)[1:])
            for row in rows
            if row["record_id"] is not None
        ]
        assert len(found) == len(set(found))
        return first, set(found)

    def same(
        self, organization: OrganizationRef, zone: ZoneRef, instants: Sequence[datetime]
    ) -> list[set[tuple[Any, ...]]]:
        """Las dos sentencias coinciden en cada instante; devuelve lo que dan."""
        results = []
        for instant in instants:
            expected = self.starter(ORACLE_SQL, organization, zone, instant)
            assert self.starter(NEW_SQL, organization, zone, instant) == expected, instant
            results.append(expected[1])
        return results


class _Recorder:
    """Las sentencias que ``estado_en`` ejecuta, en orden, sin base."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement: Any, _: Any = None) -> _Recorder:
        self.statements.append(str(statement))
        return self

    def all(self) -> list[Any]:
        return []


def _session_before_the_starter() -> tuple[str, ...]:
    """Los ajustes locales con que el servicio ejecuta la sentencia: aquí se usan los mismos."""
    recorder, unused = _Recorder(), cast(Any, None)
    service = coverage.CoverageService(database=unused, audit=unused)
    asyncio.run(service._instant_inputs(cast(Any, recorder), {}, T0))
    position = recorder.statements.index(NEW_SQL)
    return tuple(s for s in recorder.statements[:position] if "set_config" in s)


NEW_SQL: Final = str(coverage._ZONE_STARTER_AT)
_PARAMETERS: Final = ("organization_id", "zone_id", "instant")


def numbered(sql: str) -> str:
    for position, name in enumerate(_PARAMETERS, start=1):
        sql = re.sub(rf":{name}\b", f"${position}", sql)
    return sql


@pytest.fixture(scope="module")
def ledger(postgres_endpoint: PostgresEndpoint) -> Iterator[Ledger]:
    with (
        migrated_database(postgres_endpoint, "coverage_starter") as migrated,
        asyncio.Runner() as loop,
    ):
        admin, app = loop.run(migrated.connect()), loop.run(migrated.connect("vigia_app"))
        try:
            loop.run(create_partitions(admin, MONTHS[0], MONTHS[-1]))
            loop.run(
                admin.execute(
                    "INSERT INTO ledger.record_type (record_type, writer_unit, chain_level,"
                    " schema_version, content_schema, source_key_path)"
                    " VALUES ($1, 'U-03', 'plant', 1, '{}', '/event_id')",
                    OBSERVABILITY_TYPE,
                )
            )
            yield Ledger(migrated, loop, admin, app, _session_before_the_starter())
        finally:
            loop.run(app.close())
            loop.run(admin.close())


# --- Eventos ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    zone: ZoneRef
    kind: str
    start: datetime
    month: int = 0
    end: datetime | None = None
    opener: uuid.UUID | None = None
    """``None``: apertura; si no, el ``event_id`` que cierra."""
    state: str = "degraded"
    event_id: uuid.UUID = field(default_factory=uuid.uuid4)

    def row(self, organization: OrganizationRef, plant: PlantRef) -> _Row:
        subject = {"kind": self.kind}
        if self.kind == "camera":
            subject["camera_id"] = str(self.zone.camera_id)
        document: dict[str, Any] = {
            "event_id": str(self.event_id),
            "contract_version": "1.0.0",
            "organization_id": str(organization.organization_id),
            "plant_id": str(plant.plant_id),
            "zone_id": str(self.zone.zone_id),
            "node_id": str(self.zone.node_id),
            "subject": subject,
            "phase": "opened" if self.opener is None else "closed",
            "state": self.state,
            "causes": [] if self.state == "observable" else ["focus"],
            "started_at": stamp(self.start),
            "node_time": {
                "started_at": stamp(self.start),
                "ended_at": stamp(self.end or self.start),
                "clock": {"synchronized": True, "offset_ms": 7, "source": "ntp.local"},
            },
            "evidence": [],
            "software_version": "1.0.0",
        }
        if self.opener is not None:
            document |= {"opened_event_id": str(self.opener), "ended_at": stamp(self.end or T0)}
        return _Row(
            received_at=MONTHS[self.month],
            record_type=OBSERVABILITY_TYPE,
            plant_id=plant.plant_id,
            zone_id=self.zone.zone_id,
            node_id=self.zone.node_id,
            content=canonicalize(document),
            source_key=str(self.event_id),
            occurred_at=self.start,  # lo que escribe la ingesta (test_fleet_ingest)
        )


def at(ms: int) -> datetime:
    return T0 + ms * MS


@dataclass(frozen=True)
class Piece:
    """Un tramo generado, aún sin zona: su apertura, sus cierres o un huérfano."""

    shape: str
    kind: str
    start: int
    lengths: tuple[int, int]
    months: tuple[int, int, int]
    states: tuple[str, str]
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID]

    def events(self, zone: ZoneRef, sibling: ZoneRef) -> list[Event]:
        first, second, third = self.ids
        opened = Event(
            sibling if self.shape == "opened_elsewhere" else zone,
            self.kind,
            at(self.start),
            self.months[0],
            state=self.states[0],
            event_id=first,
        )

        def close(index: int, event_id: uuid.UUID, opener: uuid.UUID) -> Event:
            return Event(
                zone,
                self.kind,
                at(self.start),
                self.months[index + 1],
                at(self.start + self.lengths[index]),
                opener,
                self.states[1],
                event_id,
            )

        match self.shape:
            case "open":
                return [opened]
            case "pair" | "opened_elsewhere":
                return [opened, close(0, second, first)]
            case "orphan":
                return [close(0, second, first)]
            case "double_close":
                return [opened, close(0, second, first), close(1, third, first)]
            case _:  # "close_of_a_close": cita un cierre, no una apertura, así que es huérfano
                return [close(0, second, first), close(1, third, second)]


SHAPES: Final = (
    "open",
    "pair",
    "pair",
    "orphan",
    "double_close",
    "opened_elsewhere",
    "close_of_a_close",
)
_month: Final = st.integers(0, 2)
_length: Final = st.integers(0, 6)
_state: Final = st.sampled_from(("observable", "degraded", "not_observable"))
pieces: Final = st.builds(
    Piece,
    shape=st.sampled_from(SHAPES),
    kind=st.sampled_from(("zone", "zone", "zone", "camera", "signal_reader", "clock")),
    start=st.integers(0, 8),
    lengths=st.tuples(_length, _length),
    months=st.tuples(_month, _month, _month),
    states=st.tuples(_state, _state),
    ids=st.tuples(st.uuids(), st.uuids(), st.uuids()),
)


# --- Equivalencia -----------------------------------------------------------------------------


@settings(max_examples=30)
@given(story=st.lists(pieces, max_size=9))
def test_the_index_walk_equals_the_whole_history(ledger: Ledger, story: list[Piece]) -> None:
    organization, zone, sibling = ledger.site()
    events = [event for piece in story for event in piece.events(zone, sibling)]
    assume(len({event.event_id for event in events}) == len(events))
    ledger.write(organization, events)
    ledger.same(organization, zone, [at(ms) for ms in range(-1, 10)])


def _uuid(value: int) -> uuid.UUID:
    return uuid.UUID(int=(0x7 << 76) | (0b10 << 62) | value)


def _ids(rows: set[tuple[Any, ...]]) -> set[int]:
    """Los identificadores cortos (``_uuid``) de los eventos elegidos."""
    return {row[1].int & 0xFFFF for row in rows}


def test_ties_in_the_same_millisecond_go_to_the_greatest_event_id(ledger: Ledger) -> None:
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(0), month=2, event_id=_uuid(1)),
            Event(zone, "zone", at(0), 0, at(5), _uuid(900), event_id=_uuid(3)),  # huérfano
            Event(zone, "zone", at(0), month=1, event_id=_uuid(2)),
            Event(zone, "camera", at(0), month=1, event_id=_uuid(9)),
        ],
    )
    before, during = ledger.same(organization, zone, [at(-1), at(0)])
    assert (before, _ids(during)) == (set(), {3})


def test_a_close_is_an_orphan_only_without_its_opening_in_the_zone(ledger: Ledger) -> None:
    """La apertura que llegó dos meses tarde cuenta; la de la zona vecina o un cierre, no."""
    for month, opening_zone, phase, expected in (
        (2, "zone", "opened", {1, 2}),
        (0, "sibling", "opened", {2}),
        (0, "zone", "closed", {2}),
    ):
        organization, zone, sibling = ledger.site()
        ledger.write(
            organization,
            [
                Event(
                    zone if opening_zone == "zone" else sibling,
                    "zone",
                    at(0),
                    month,
                    None if phase == "opened" else at(1),
                    None if phase == "opened" else _uuid(900),
                    event_id=_uuid(1),
                ),
                Event(zone, "zone", at(0), 1, at(5), _uuid(1), event_id=_uuid(2)),
            ],
        )
        (rows,) = ledger.same(organization, zone, [at(3)])
        assert _ids(rows) == expected, (month, opening_zone, phase)


def test_a_close_received_months_later_closes_its_opening(ledger: Ledger) -> None:
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(0), month=0, event_id=_uuid(1)),
            *(Event(zone, "signal_reader", at(ms), month=1) for ms in range(1, 6)),
            Event(zone, "zone", at(0), 2, at(4), _uuid(1), "observable", _uuid(2)),
        ],
    )
    during, after = ledger.same(organization, zone, [at(2), at(6)])
    assert _ids(during) == _ids(after) == {1, 2}


def test_a_close_that_starts_after_its_opening_is_also_found(ledger: Ledger) -> None:
    """El contrato no obliga al cierre a repetir el ``started_at`` de su apertura: todo cierre que
    pudo terminar el tramo antes del instante empezó entre los dos."""
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(0), event_id=_uuid(1)),
            Event(zone, "zone", at(3), 1, at(4), _uuid(1), "observable", _uuid(2)),
        ],
    )
    for rows in ledger.same(organization, zone, [at(3), at(4), at(9)]):
        assert _ids(rows) == {1, 2}


@pytest.mark.parametrize("spread", [True, False], ids=["varias_tandas", "empatados_en_el_borde"])
def test_the_walk_crosses_its_batches(ledger: Ledger, spread: bool) -> None:
    """Más eventos de por medio que una tanda (64), y todos en el milisegundo en que se corta."""
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(0), event_id=_uuid(1)),
            *(
                Event(zone, "signal_reader", at(n if spread else 0), n % 3, event_id=_uuid(n + 100))
                for n in range(1, 200)
            ),
        ],
    )
    before, *found = ledger.same(organization, zone, [at(-1), at(0), at(100), at(300)])
    assert before == set()
    assert [_ids(rows) for rows in found] == [{1}] * 3


def test_a_zone_without_zone_events_or_without_events(ledger: Ledger) -> None:
    organization, zone, sibling = ledger.site()
    ledger.write(
        organization,
        [
            *(Event(zone, "signal_reader", at(ms), month=ms % 3) for ms in range(6)),
            Event(sibling, "zone", at(0)),
        ],
    )
    assert ledger.same(organization, zone, [at(-5), at(3), at(50)]) == [set(), set(), set()]
    assert ledger.starter(NEW_SQL, organization, zone, at(-5))[0] == at(0)
    empty, lonely, _ = ledger.site()
    assert ledger.same(empty, lonely, [at(0)]) == [set()]
    assert ledger.starter(NEW_SQL, empty, lonely, at(0)) == (None, set())


# --- Coste ------------------------------------------------------------------------------------


def _scans(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    if str(plan.get("Relation Name", "")).startswith("ledger_record"):
        yield plan
    for child in plan.get("Plans", ()):
        yield from _scans(child)


def _cost(
    ledger: Ledger,
    sql: str,
    organization: OrganizationRef,
    zone: ZoneRef,
    instant: datetime,
    mode: str,
) -> tuple[int, int]:
    """``(filas del expediente, bloques)`` leídos como ``vigia_app``, con la RLS activa."""

    zone_ids = (organization.organization_id, zone.zone_id)

    async def explain() -> Any:
        async with ledger.app.transaction():
            await set_scope(ledger.app, organization.organization_id)
            for setting in ledger.settings if sql is NEW_SQL else ():
                await ledger.app.execute(setting)
            await ledger.app.execute(f"SET LOCAL plan_cache_mode = {mode}")
            await ledger.app.execute(f"PREPARE o79 (uuid, uuid, timestamptz) AS {numbered(sql)}")
            try:
                return await ledger.app.fetchval(
                    f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE o79 ('{zone_ids[0]}',"
                    f" '{zone_ids[1]}', '{instant.isoformat()}')"
                )
            finally:
                await ledger.app.execute("DEALLOCATE o79")

    plan = json.loads(ledger.loop.run(explain()))[0]["Plan"]
    rows = sum(
        (
            scan["Actual Rows"]
            + scan.get("Rows Removed by Filter", 0)
            + scan.get("Rows Removed by Index Recheck", 0)
        )
        * scan["Actual Loops"]
        for scan in _scans(plan)
    )
    return int(rows), int(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"])


@pytest.fixture(scope="module")
def noisy(ledger: Ledger) -> tuple[OrganizationRef, ZoneRef, int]:
    """Una zona como la real: 6 000 eventos de ``signal_reader`` alrededor de un tramo de zona, con
    una partición entera sin ningún evento de zona. Y otras 60 organizaciones pequeñas: el plan
    genérico calcula con su media y cree que la zona tiene unas pocas filas."""
    for _ in range(60):
        small, quiet, _sibling = ledger.site()
        ledger.write(small, [Event(quiet, "zone", at(n), month=n % 3) for n in range(12)])
    organization, zone, _ = ledger.site()
    count = 2_000
    ledger.write(
        organization,
        [
            *(Event(zone, "signal_reader", at(-10_000 - n), month=0) for n in range(count)),
            *(Event(zone, "signal_reader", at(-20_000 - n), month=1) for n in range(count)),
            Event(zone, "zone", at(0), month=1, event_id=_uuid(7_001)),
            *(Event(zone, "signal_reader", at(n), month=1) for n in range(1, 6)),
            Event(zone, "zone", at(0), 2, at(50), _uuid(7_001), "observable", _uuid(7_002)),
            *(Event(zone, "signal_reader", at(100 + n), month=2) for n in range(count)),
        ],
    )
    ledger.loop.run(ledger.admin.execute("ANALYZE ledger.ledger_record"))
    ledger.loop.run(ledger.admin.execute("ANALYZE ledger.record_source_key"))
    return organization, zone, 3 * count


@pytest.mark.parametrize("mode", ["force_custom_plan", "force_generic_plan"])
def test_the_history_of_the_zone_is_not_read_again(
    ledger: Ledger, noisy: tuple[OrganizationRef, ZoneRef, int], mode: str
) -> None:
    organization, zone, history = noisy
    assert _ids(ledger.same(organization, zone, [at(10)])[0]) == {7_001, 7_002}
    before, _ = _cost(ledger, ORACLE_SQL, organization, zone, at(10), mode)
    assert before >= history  # la medida ve la relectura de la sentencia anterior
    rows, blocks = _cost(ledger, NEW_SQL, organization, zone, at(10), mode)
    # Una tanda de 64 leída dos veces (su corte y su filtro), una fila de más por partición, los
    # siete eventos entre el iniciador y el instante y las lecturas por clave.
    assert rows <= 200
    assert blocks <= 400
