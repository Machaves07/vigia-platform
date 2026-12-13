"""Los tramos de un instante (O-79) y de un periodo (O-83, O-90), sin releer la historia.

``_ZONE_STARTER_AT`` pasó de marcar toda la historia de observabilidad de la zona (217 011 eventos
en la planta real, 8 s por detalle de hallazgo) a recorrer el índice por ``occurred_at`` hacia
atrás. Aquí se comprueba, en PostgreSQL 16 con las particiones reales y como ``vigia_app``:

- **Equivalencia**: la sentencia anterior queda solo en este módulo, como oráculo
  (``ORACLE_SQL``), y las dos dan las mismas filas y el mismo primer reporte en cada milisegundo
  de historias generadas (empates, huérfanos, tramos sin cerrar, cierres dobles, cierres que
  llegan antes que su apertura o meses después, aperturas de otra zona, otros sujetos, varias
  particiones) y de las dirigidas.
- **Coste**: con plan a medida y genérico, las filas y los bloques leídos no dependen de la
  historia de ``signal_reader``, esté donde esté, ni de los tramos de zona de otros meses. Se
  cuentan filas y bloques, no segundos.

``_ZONE_IN_PERIOD`` y ``_SUBJECTS_IN_PERIOD`` (todos los sujetos, O-90) se comparan igual con la
sentencia que marcaba la historia entera (``WHOLE_SQL``): en cada periodo, las mismas filas, o las
de la zona, y el mismo primer reporte.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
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

WHOLE_SQL: Final = """
WITH ev AS MATERIALIZED ( SELECT r.record_id, r.received_at, r.content_json ->> 'event_id' AS
event_key, r.content_json ->> 'opened_event_id' AS opened_key, r.content_json ->> 'phase' AS
phase, r.content_json -> 'subject' AS subject,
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
LEFT
JOIN opened AS o ON o.event_key = ev.opened_key),
chosen AS ( (SELECT record_id, received_at, event_key, phase
FROM marked
WHERE starter
AND started_at >= CAST(:period_start AS timestamptz)
AND started_at < CAST(:period_end AS timestamptz))
UNION ALL (SELECT DISTINCT ON (subject) record_id, received_at, event_key, phase
FROM marked
WHERE starter
AND started_at < CAST(:period_start AS timestamptz)
ORDER BY subject, started_at DESC,
CAST(event_key AS uuid) DESC)),
picked AS ( SELECT record_id, received_at
FROM chosen
UNION ALL SELECT m.record_id, m.received_at
FROM marked AS m
JOIN chosen AS c ON c.phase = 'opened'
AND m.opened_key = c.event_key
WHERE NOT m.starter),
events AS (SELECT r.record_id,
CAST(r.content_json ->> 'event_id' AS uuid) AS event_id, r.content_json -> 'subject' ->> 'kind'
AS subject_kind,
CAST(r.content_json -> 'subject' ->> 'camera_id' AS uuid) AS camera_id,
CAST(r.content_json -> 'subject' ->> 'signal_id' AS uuid) AS signal_id, r.content_json ->>
'phase' AS phase, r.content_json ->> 'state' AS state, ARRAY(SELECT
jsonb_array_elements_text(r.content_json -> 'causes')) AS causes,
CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at,
CAST(r.content_json ->> 'ended_at' AS timestamptz) AS ended_at,
CAST(r.content_json ->> 'opened_event_id' AS uuid) AS opened_event_id,
CAST(r.content_json -> 'node_time' -> 'clock' ->> 'offset_ms' AS bigint) AS clock_offset_ms
FROM picked AS p
JOIN ledger.ledger_record AS r ON r.record_id = p.record_id
AND r.received_at = p.received_at
WHERE r.organization_id = :organization_id
AND r.scope_zone_id = :zone_id
AND r.record_type = 'observability_event_received') SELECT f.first_report_at, e.*
FROM (SELECT min(started_at) AS first_report_at
FROM ev) AS f
LEFT
JOIN events AS e ON true
"""
"""La sentencia por periodo de antes de O-90, literal: marca toda la historia de la zona."""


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

    def period(
        self,
        sql: str,
        organization: OrganizationRef,
        zone: ZoneRef,
        start: datetime,
        end: datetime,
    ) -> tuple[datetime | None, list[tuple[Any, ...]]]:
        """``(first_report_at, filas)`` de una sentencia por periodo, como ``vigia_app``."""

        async def read() -> Any:
            async with self.app.transaction():
                await set_scope(self.app, organization.organization_id)
                for setting in PERIOD_SETTINGS.get(sql, ()):
                    await self.app.execute(setting)
                return await self.app.fetch(
                    numbered(sql, _PERIOD_PARAMETERS),
                    organization.organization_id,
                    zone.zone_id,
                    start,
                    end,
                )

        rows = self.loop.run(read())
        (first,) = {row["first_report_at"] for row in rows}
        return first, sorted(
            tuple(tuple(v) if isinstance(v, list) else v for v in tuple(row)[1:])
            for row in rows
            if row["record_id"] is not None
        )

    def same_periods(
        self,
        organization: OrganizationRef,
        zone: ZoneRef,
        periods: Sequence[tuple[datetime, datetime]],
    ) -> list[set[int]]:
        """Las tres sentencias coinciden en cada periodo; devuelve los eventos de la zona."""
        results = []
        for start, end in periods:
            first, everything = self.period(WHOLE_SQL, organization, zone, start, end)
            found = self.period(SUBJECTS_SQL, organization, zone, start, end)
            assert found == (first, everything), (start, end)
            openings = {row[1]: row[2] for row in everything if row[5] == "opened"}
            # De la zona: sus aperturas, sus huérfanos y los cierres de una apertura suya.
            expected = [
                row
                for row in everything
                if row[2] == "zone" and openings.get(row[10], "zone") == "zone"
            ]
            found = self.period(PERIOD_SQL, organization, zone, start, end)
            assert found == (first, expected), (start, end)
            results.append({row[1].int & 0xFFFF for row in expected})
        return results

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


def _session_before(sql: str, *, all_subjects: bool = False) -> tuple[str, ...]:
    """Los ajustes locales con que el servicio ejecuta la sentencia: aquí se usan los mismos."""
    recorder, unused = _Recorder(), cast(Any, None)
    service = coverage.CoverageService(database=unused, audit=unused)
    if sql is NEW_SQL:
        asyncio.run(service._instant_inputs(cast(Any, recorder), {}, T0))
    else:
        asyncio.run(service._period_inputs(cast(Any, recorder), {}, all_subjects))
    position = recorder.statements.index(sql)
    return tuple(s for s in recorder.statements[:position] if "set_config" in s)


NEW_SQL: Final = str(coverage._ZONE_STARTER_AT)
PERIOD_SQL: Final = str(coverage._ZONE_IN_PERIOD)
SUBJECTS_SQL: Final = str(coverage._SUBJECTS_IN_PERIOD)
PERIOD_SETTINGS: Final = {
    PERIOD_SQL: _session_before(PERIOD_SQL),
    SUBJECTS_SQL: _session_before(SUBJECTS_SQL, all_subjects=True),
}
"""Falla al importar si el servicio deja de ejecutar alguna de las dos."""
_PARAMETERS: Final = ("organization_id", "zone_id", "instant")
_PERIOD_PARAMETERS: Final = ("organization_id", "zone_id", "period_start", "period_end")


def numbered(sql: str, parameters: Sequence[str] = _PARAMETERS) -> str:
    for position, name in enumerate(parameters, start=1):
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
            yield Ledger(migrated, loop, admin, app, _session_before(NEW_SQL))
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
    device: int | None = None
    """Otra cámara u otra señal de la zona: el catálogo cambia y el sujeto también."""

    def row(self, organization: OrganizationRef, plant: PlantRef) -> _Row:
        subject = {"kind": self.kind}
        if self.kind == "camera":
            subject["camera_id"] = str(self.zone.camera_id)
        if self.device is not None:
            key = "camera_id" if self.kind == "camera" else "signal_id"
            subject[key] = str(uuid.uuid5(self.zone.zone_id, str(self.device)))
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
    device: int | None = None
    unit: int = 1
    """Milisegundos por paso: con 20 minutos, la historia reparte sus eventos en varias horas."""

    def events(self, zone: ZoneRef, sibling: ZoneRef) -> list[Event]:
        device = self.device if self.kind in ("camera", "signal_reader") else None
        return [
            replace(
                event,
                start=T0 + (event.start - T0) * self.unit,
                end=event.end and T0 + (event.end - T0) * self.unit,
                device=device,
            )
            for event in self._events(zone, sibling)
        ]

    def _events(self, zone: ZoneRef, sibling: ZoneRef) -> list[Event]:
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
    device=st.sampled_from((None, 1, 2)),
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


# --- Equivalencia del periodo (O-83) ------------------------------------------------------------


@settings(max_examples=25)
@given(story=st.lists(pieces, max_size=9), unit=st.sampled_from((1, 20 * 60_000)))
def test_the_rows_of_a_period_equal_the_whole_history(
    ledger: Ledger, story: list[Piece], unit: int
) -> None:
    organization, zone, sibling = ledger.site()
    events = [e for piece in story for e in replace(piece, unit=unit).events(zone, sibling)]
    assume(len({event.event_id for event in events}) == len(events))
    ledger.write(organization, events)
    borders = range(-1, 10, 2)
    ledger.same_periods(
        organization,
        zone,
        [(at(a * unit), at(b * unit)) for a in borders for b in (*borders, 4) if a < b],
    )


def test_spans_that_cross_the_borders_of_the_period(ledger: Ledger) -> None:
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(-900), 0, event_id=_uuid(1)),  # otro mes, ya terminado
            Event(zone, "zone", at(-900), 1, at(-800), _uuid(1), "observable", _uuid(2)),
            Event(zone, "zone", at(-100), 0, event_id=_uuid(3)),  # cruza el inicio
            Event(zone, "zone", at(-100), 2, at(50), _uuid(3), "observable", _uuid(4)),
            Event(zone, "zone", at(-100), 2, at(60), _uuid(3), "observable", _uuid(5)),
            Event(zone, "zone", at(90), 1, event_id=_uuid(6)),  # cruza el fin
            Event(zone, "zone", at(90), 2, at(400), _uuid(6), "observable", _uuid(7)),
            Event(zone, "zone", at(100), 1, event_id=_uuid(8)),  # empieza en el fin: fuera
        ],
    )
    inside, gap, after = ledger.same_periods(
        organization, zone, [(at(0), at(100)), (at(60), at(80)), (at(500), at(600))]
    )
    assert inside == {3, 4, 5, 6, 7}
    assert gap == {3, 4, 5}
    assert after == {8}  # abierto: sigue hasta el siguiente


def test_an_orphan_close_in_the_period_and_before_it(ledger: Ledger) -> None:
    """El que cita una apertura que no está, la de la zona vecina o un cierre, inicia su tramo; el
    que cita la apertura de una cámara, no: su apertura existe."""
    organization, zone, sibling = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(-10), 0, at(30), _uuid(900), event_id=_uuid(1)),
            Event(sibling, "zone", at(10), 0, event_id=_uuid(2)),
            Event(zone, "zone", at(10), 1, at(20), _uuid(2), event_id=_uuid(3)),
            Event(zone, "zone", at(12), 1, at(20), _uuid(3), event_id=_uuid(4)),
            Event(zone, "camera", at(14), 1, event_id=_uuid(5)),
            Event(zone, "zone", at(14), 1, at(20), _uuid(5), event_id=_uuid(6)),
        ],
    )
    (during,) = ledger.same_periods(organization, zone, [(at(0), at(100))])
    assert during == {1, 3, 4}


def test_a_close_in_the_period_of_an_opening_that_no_longer_ruled(ledger: Ledger) -> None:
    """A ya no regía al empezar el periodo (empezó B). Su cierre, que dice empezar dentro, no puede
    llegar sin ella: la composición lo tomaría por un tramo huérfano y cortaría el de B."""
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(0), state="not_observable", event_id=_uuid(1)),
            Event(zone, "zone", at(5), state="not_observable", event_id=_uuid(2)),
            Event(zone, "zone", at(12), 1, at(14), _uuid(1), "observable", _uuid(3)),
        ],
    )
    assert ledger.same_periods(organization, zone, [(at(10), at(30))]) == [{2}]


def test_ties_before_the_period_keep_only_the_greatest_event_id(ledger: Ledger) -> None:
    organization, zone, _ = ledger.site()
    ledger.write(
        organization,
        [
            Event(zone, "zone", at(0), month=2, event_id=_uuid(1)),
            Event(zone, "zone", at(0), 0, at(5), _uuid(1), "observable", _uuid(7)),
            Event(zone, "zone", at(0), month=1, event_id=_uuid(2)),
            Event(zone, "zone", at(0), 0, at(9), _uuid(900), event_id=_uuid(3)),  # huérfano
        ],
    )
    (previous, inside) = ledger.same_periods(
        organization, zone, [(at(1), at(100)), (at(0), at(100))]
    )
    assert (previous, inside) == ({3}, {1, 2, 3, 7})


def test_the_periods_of_one_organization_do_not_see_the_other(ledger: Ledger) -> None:
    first, zone, _ = ledger.site()
    second, other, _ = ledger.site()
    ledger.write(first, [Event(zone, "zone", at(0), event_id=_uuid(1))])
    ledger.write(second, [Event(other, "zone", at(1), event_id=_uuid(2))])
    period = (at(0), at(10))
    assert ledger.same_periods(first, zone, [period]) == [{1}]
    assert ledger.same_periods(second, other, [period]) == [{2}]
    # La zona ajena, con el contexto propio: la seguridad a nivel de fila no deja nada.
    assert ledger.period(PERIOD_SQL, second, zone, *period) == (None, [])


HOUR: Final = timedelta(hours=1)


def test_the_previous_span_of_each_subject_wherever_it_started(ledger: Ledger) -> None:
    """Cambio de catálogo: la cámara retirada sin cerrar meses atrás sigue en la capa del nodo; la
    que se cerró antes trae su cierre, aunque llegara después; la señal nueva, solo lo suyo."""
    organization, zone, _ = ledger.site()
    long_ago = T0 - timedelta(days=200)
    story = [
        Event(zone, "camera", long_ago, event_id=_uuid(1), device=1),
        Event(zone, "camera", long_ago + HOUR, event_id=_uuid(2), device=2),
        Event(zone, "camera", long_ago + HOUR, 2, T0 + HOUR, _uuid(2), event_id=_uuid(3), device=2),
        Event(zone, "camera", T0 - HOUR, event_id=_uuid(4), device=3),
        Event(zone, "camera", T0 - HOUR, 1, T0 - 30 * 60_000 * MS, _uuid(4), event_id=_uuid(5)),
        Event(zone, "signal_reader", T0 - 9 * HOUR, event_id=_uuid(6), device=1),
        Event(zone, "signal_reader", T0 - 2 * HOUR, event_id=_uuid(7), device=1),
        Event(zone, "signal_reader", T0 + HOUR, 1, event_id=_uuid(8), device=2),
        Event(zone, "clock", T0 - 5 * HOUR, 0, T0 + HOUR, _uuid(900), event_id=_uuid(9)),
    ]
    ledger.write(organization, story)
    periods = [(T0, T0 + 45 * HOUR), (T0 - 3 * HOUR, T0), (long_ago, long_ago + HOUR)]
    ledger.same_periods(organization, zone, periods)
    found = [ledger.period(SUBJECTS_SQL, organization, zone, *p)[1] for p in periods]
    assert [_ids(set(rows)) for rows in found] == [
        {1, 2, 3, 4, 5, 7, 8, 9},
        {1, 2, 3, 4, 5, 6, 7, 9},
        {1},
    ]


# --- Coste ------------------------------------------------------------------------------------


def _scans(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    relation = str(plan.get("Relation Name", ""))
    if relation.startswith(("ledger_record", "observability_subject_hour")):
        yield plan
    for child in plan.get("Plans", ()):
        yield from _scans(child)


def _cost(
    ledger: Ledger,
    sql: str,
    organization: OrganizationRef,
    zone: ZoneRef,
    moments: Sequence[datetime],
    mode: str,
) -> tuple[int, int]:
    """``(filas del expediente, bloques)`` leídos como ``vigia_app``, con la RLS activa."""

    values = [organization.organization_id, zone.zone_id, *(m.isoformat() for m in moments)]
    names = _PARAMETERS if len(moments) == 1 else _PERIOD_PARAMETERS
    types = ", ".join(("uuid", "uuid", *("timestamptz" for _ in moments)))
    session = {NEW_SQL: ledger.settings, **PERIOD_SETTINGS}.get(sql, ())

    async def explain() -> Any:
        async with ledger.app.transaction():
            await set_scope(ledger.app, organization.organization_id)
            for setting in session:
                await ledger.app.execute(setting)
            await ledger.app.execute(f"SET LOCAL plan_cache_mode = {mode}")
            await ledger.app.execute(f"PREPARE o79 ({types}) AS {numbered(sql, names)}")
            try:
                return await ledger.app.fetchval(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE o79 ("
                    + ", ".join(f"'{value}'" for value in values)
                    + ")"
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
    """Una zona como la real: 6 000 eventos de ``signal_reader`` alrededor de un tramo de zona, y
    2 000 tramos de zona anteriores. Y otras 60 organizaciones pequeñas: el plan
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
            *(Event(zone, "zone", at(-30_000 - n), month=0) for n in range(count)),
            Event(zone, "zone", at(0), month=1, event_id=_uuid(7_001)),
            *(Event(zone, "signal_reader", at(n), month=1) for n in range(1, 6)),
            Event(zone, "zone", at(0), 2, at(50), _uuid(7_001), "observable", _uuid(7_002)),
            *(Event(zone, "signal_reader", at(100 + n), month=2) for n in range(count)),
        ],
    )
    ledger.loop.run(ledger.admin.execute("ANALYZE ledger.ledger_record"))
    ledger.loop.run(ledger.admin.execute("ANALYZE ledger.record_source_key"))
    return organization, zone, 4 * count


@pytest.mark.parametrize("mode", ["force_custom_plan", "force_generic_plan"])
def test_the_history_of_the_zone_is_not_read_again(
    ledger: Ledger, noisy: tuple[OrganizationRef, ZoneRef, int], mode: str
) -> None:
    organization, zone, history = noisy
    assert _ids(ledger.same(organization, zone, [at(10)])[0]) == {7_001, 7_002}
    before, _ = _cost(ledger, ORACLE_SQL, organization, zone, [at(10)], mode)
    assert before >= history  # la medida ve la relectura de la sentencia anterior
    # Justo después del iniciador y con 2 000 eventos de señal de por medio: cuesta lo mismo.
    for instant in (at(10), at(60_000)):
        rows, blocks = _cost(ledger, NEW_SQL, organization, zone, [instant], mode)
        # Una tanda de 64 leída dos veces (su corte y su filtro), una fila de más por partición y
        # las lecturas por clave.
        assert rows <= 200
        assert blocks <= 400


@pytest.mark.parametrize("mode", ["force_custom_plan", "force_generic_plan"])
def test_a_period_reads_its_zone_events_and_not_the_history(
    ledger: Ledger, noisy: tuple[OrganizationRef, ZoneRef, int], mode: str
) -> None:
    organization, zone, history = noisy
    for period in ((at(-5), at(60_000)), (at(25), at(60_000))):  # con el tramo dentro y de antes
        (found,) = ledger.same_periods(organization, zone, [period])
        assert {7_001, 7_002} <= found
        assert _cost(ledger, WHOLE_SQL, organization, zone, period, mode)[0] >= history
        rows, blocks = _cost(ledger, PERIOD_SQL, organization, zone, period, mode)
        assert rows <= 200
        assert blocks <= 400


def _year(ledger: Ledger, hours: int, every: timedelta = HOUR) -> tuple[OrganizationRef, ZoneRef]:
    """Una cámara abierta al principio y sin cerrar, y luego ``hours`` pares de una señal, de uno
    en uno cada ``every``, hasta ``T0``; y en el periodo, siempre los mismos eventos."""
    organization, zone, _ = ledger.site()
    story = [Event(zone, "camera", T0 - (hours + 1) * every, event_id=_uuid(1), device=1)]
    for n in range(-hours, 24):
        start, opener = T0 + n * (every if n < 0 else HOUR), uuid.uuid4()
        story += [
            Event(zone, "signal_reader", start, n % 3, event_id=opener),
            Event(zone, "signal_reader", start, n % 3, start + HOUR / 2, opener),
        ]
    ledger.write(organization, story)
    return organization, zone


@pytest.mark.parametrize("mode", ["force_custom_plan", "force_generic_plan"])
def test_all_the_subjects_of_a_period_do_not_read_the_history_again(
    ledger: Ledger, noisy: tuple[OrganizationRef, ZoneRef, int], mode: str
) -> None:
    """O-90: el mismo periodo lee lo mismo con 3 000 eventos anteriores que con 300, y trae el
    tramo que la cámara dejó abierto antes de todos ellos."""
    period = (T0 + HOUR / 4, T0 + 45 * HOUR)
    read = []
    for hours in (150, 1_500):
        organization, zone = _year(ledger, hours)
        ledger.loop.run(ledger.admin.execute("ANALYZE ledger.ledger_record"))
        ledger.loop.run(ledger.admin.execute("ANALYZE ledger.observability_subject_hour"))
        ledger.same_periods(organization, zone, [period])
        rows = ledger.period(SUBJECTS_SQL, organization, zone, *period)[1]
        assert 1 in _ids(set(rows))
        assert _cost(ledger, WHOLE_SQL, organization, zone, period, mode)[0] >= 2 * hours
        read.append(_cost(ledger, SUBJECTS_SQL, organization, zone, period, mode))
    (few, few_blocks), (many, many_blocks) = read
    assert many <= few + 10  # algún registro más por hora o por partición, nunca la historia
    assert many <= 200
    assert many_blocks <= few_blocks + 100
