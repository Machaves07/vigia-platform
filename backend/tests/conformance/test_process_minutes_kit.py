"""El minuto del latido del kit v1.7.0 contra la plataforma real (TASK-631; V3.9; TASK-611).

La suite (``heartbeat.process_minutes_rules``) solo mira la respuesta: un latido con
``process_minutes`` coherente se acepta. Esta prueba usa lo mismo que la suite para hablar con la
plataforma real (la composición de producción detrás del balanceador ``nodes.`` con mTLS y la raíz
efímera de ``vigia-node-ca``) y comprueba además **lo guardado**:

- un latido del generador del kit con minutos de todas las zonas del nodo de prueba (sus catálogos
  vigentes en la plataforma) se acepta y cada ``(zona, minuto)`` queda una vez en
  ``fleet.zone_minute`` con el ``heartbeat_id`` del latido, la versión citada y una fila por señal
  y por condición en las otras dos tablas;
- repetido (mismo ``heartbeat_id``) y reenviado en otro latido, no añade filas.

Los minutos son los últimos ya terminados de cada zona; se espera guardado cada uno que caiga
dentro de la asignación vigente de su zona (los anteriores se descartan con ``zone_not_assigned``,
lo que prueba ``tests/integration/test_heartbeat_zone_minutes.py``). Solo datos sintéticos
(NFR-CTR-43).
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from typing import Any, Final

import pytest
from vigia_contracts.conformance import generators as g
from vigia_contracts.conformance.checks import PlatformUrl
from vigia_contracts.conformance.checks._core import derive_seed, draw_seeded
from vigia_contracts.conformance.checks._data import fresh_heartbeat
from vigia_contracts.conformance.checks._platform import PlatformSession
from vigia_contracts.conformance.cli import load_provision

from tests.conformance.conftest import PlatformTarget, conformance_seed
from tests.conformance.platform_target import ENROLLMENT_PATH, INGEST_PATH

pytestmark = pytest.mark.integration

MINUTE: Final = dt.timedelta(minutes=1)


@pytest.fixture(scope="module")
def session(platform_target: PlatformTarget) -> Iterator[PlatformSession]:
    seed = derive_seed(conformance_seed(), "minuto-del-latido")
    provision = load_provision(platform_target.provisioned.provision_file)
    platform = PlatformUrl(
        platform_target.nodes.url + INGEST_PATH,
        platform_target.app.url + ENROLLMENT_PATH,
        provision.primary,
        second=provision.second,
        certificates=provision.certificates,
        verify=provision.verify,
    )
    built = PlatformSession(platform.open(seed), seed)
    try:
        yield built
    finally:
        built.close()


def _assigned_since(platform_target: PlatformTarget, node_id: str, zone_id: str) -> dt.datetime:
    (row,) = platform_target.stack.fetch(
        "SELECT max(assigned_at) AS since FROM identity.zone_node_assignment"
        " WHERE node_id = $1 AND zone_id = $2 AND unassigned_at IS NULL",
        uuid.UUID(node_id),
        uuid.UUID(zone_id),
    )
    since: dt.datetime = row["since"]
    return since


def _stamp(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:00.000Z")


def _recent_closed(session: PlatformSession, document: dict[str, Any]) -> dict[str, Any]:
    """Los minutos de cada zona, consecutivos y ya terminados: el último cierra al empezar el
    minuto actual (uno futuro se descartaría con ``clock_ahead``)."""
    now = session.now().astimezone(dt.UTC).replace(second=0, microsecond=0)
    taken: dict[str, int] = {}
    for minute in document["process_minutes"]:
        zone = str(minute["zone_id"]).lower()
        taken[zone] = taken.get(zone, 0) + 1
        minute["minute"] = _stamp(now - taken[zone] * MINUTE)
    return document


def _expected(
    platform_target: PlatformTarget, session: PlatformSession, document: dict[str, Any]
) -> set[tuple[uuid.UUID, dt.datetime]]:
    """Los minutos que caen dentro de la asignación vigente de su zona (los anteriores se
    descartan con ``zone_not_assigned``)."""
    since = {
        zone: _assigned_since(platform_target, session.primary.node_id, str(zone))
        for zone, _ in _keys(document)
    }
    return {(zone, at) for zone, at in _keys(document) if since[zone] <= at}


def _key(minute: dict[str, Any]) -> tuple[uuid.UUID, dt.datetime]:
    return uuid.UUID(str(minute["zone_id"])), dt.datetime.fromisoformat(str(minute["minute"]))


def _keys(document: dict[str, Any]) -> set[tuple[uuid.UUID, dt.datetime]]:
    return {_key(minute) for minute in document["process_minutes"]}


def _stored(platform_target: PlatformTarget, node_id: str, table: str) -> list[Any]:
    query = {
        "zone_minute": "SELECT zone_id, minute, heartbeat_id, catalog_version"
        " FROM fleet.zone_minute WHERE node_id = $1",
        "zone_minute_signal": "SELECT zone_id, minute, signal_id FROM fleet.zone_minute_signal"
        " WHERE node_id = $1",
        "zone_minute_condition": "SELECT zone_id, minute, standard_id"
        " FROM fleet.zone_minute_condition WHERE node_id = $1",
    }[table]
    rows: list[Any] = platform_target.stack.fetch(query, uuid.UUID(node_id))
    return rows


def test_kit_minutes_are_stored_once_in_the_three_tables(
    session: PlatformSession, platform_target: PlatformTarget
) -> None:
    node_id = session.primary.node_id
    catalogs = [dict(zone.catalog) for zone in session.primary.zones]
    drawn = draw_seeded(g.heartbeat(*catalogs, node_id=node_id, process_minutes=True), session.seed)
    document = _recent_closed(session, fresh_heartbeat(session, drawn))
    keys = _keys(document)
    expected = _expected(platform_target, session, document)
    before = {
        (row["zone_id"], row["minute"]) for row in _stored(platform_target, node_id, "zone_minute")
    }
    reply = session.heartbeat(document)
    assert reply.accepted, reply.outcome_es()
    rows = _stored(platform_target, node_id, "zone_minute")
    mine = {
        (row["zone_id"], row["minute"]): row
        for row in rows
        if (row["zone_id"], row["minute"]) in keys
    }
    # Cada minuto dentro de la asignación queda guardado; fuera de ella, solo si ya estaba.
    assert expected <= set(mine) <= expected | before
    fresh = expected - before
    by_key = {_key(minute): minute for minute in document["process_minutes"]}
    for key, row in mine.items():
        if key in fresh:
            assert row["heartbeat_id"] == uuid.UUID(document["heartbeat_id"])
            assert row["catalog_version"] == by_key[key]["catalog_version"]
    for table, field in (
        ("zone_minute_signal", "signals"),
        ("zone_minute_condition", "conditions"),
    ):
        stored = [
            row
            for row in _stored(platform_target, node_id, table)
            if (row["zone_id"], row["minute"]) in fresh
        ]
        assert len(stored) == sum(len(by_key[key][field]) for key in fresh), table

    # Repetido y reenviado en otro latido: ni una fila más.
    counts = {
        table: len(_stored(platform_target, node_id, table))
        for table in ("zone_minute", "zone_minute_signal", "zone_minute_condition")
    }
    again = session.heartbeat(document)
    assert again.accepted, again.outcome_es()
    resent = json.loads(json.dumps(document))
    resent["heartbeat_id"] = session.fresh_uuid7()
    other = session.heartbeat(resent)
    assert other.accepted, other.outcome_es()
    assert {table: len(_stored(platform_target, node_id, table)) for table in counts} == counts
