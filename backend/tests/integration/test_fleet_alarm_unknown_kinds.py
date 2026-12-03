"""Lectura tolerante de alarmas de flota: una clase que la imagen no conoce (revisión de #368, B1).

Una base migrada por una imagen **posterior** puede tener en ``fleet.fleet_alarm`` filas de una
clase nueva; la imagen anterior debe ignorarlas, no romper. Para simularlo, este módulo (con su
propia base) quita los ``CHECK`` de clase de ``fleet_alarm`` y ``open_fleet_alarm``, como haría
la migración futura, y siembra como superusuario una alarma abierta ``future_kind`` en un nodo
junto a una alarma de nodo y una de señal conocidas. Luego, como ``vigia_app``:

- ``evaluate_fleet_alarms`` y ``detect_mute_nodes`` (``open_alarms``), ``open_alarm_counts`` y
  ``evaluate_signal_alarms`` (``open_signal_alarms``) no fallan;
- ``GET /fleet/alarms`` responde 200 sin la fila desconocida y con las conocidas;
- la métrica por clase no publica la desconocida.

Mutación ``m_lectura_sin_filtro`` (quitar ``alarm_kind = ANY(:kinds)`` de ``_OPEN_ALARMS``): la
detecta ``test_unknown_alarm_kinds_are_ignored_by_every_read`` con ``ValueError: 'future_kind' is
not a valid FleetAlarmKind``.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Final

import pytest
from sqlalchemy import text

from tests.fleet_alarm_support import alarm_tasks, run_in, system
from tests.fleet_http_support import FleetStack, fleet_stack
from tests.fleet_inventory_support import InventoryWorld
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.fleet.application.signal_alarms import SignalAlarmEvaluator
from vigia_platform.fleet.domain.enums import FleetAlarmKind
from vigia_platform.shared.signing.keys import to_millisecond

pytestmark = pytest.mark.integration

FUTURE: Final = "future_kind"
_INSERT: Final = text(
    "INSERT INTO fleet.fleet_alarm (alarm_id, organization_id, plant_id, alarm_kind, node_id,"
    " zone_id, raised_at, raised_event_id, signal_code)"
    " VALUES (:alarm_id, :organization_id, :plant_id, :alarm_kind, :node_id, :zone_id,"
    " :raised_at, :raised_event_id, :signal_code)"
)


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[FleetStack]:
    with fleet_stack(postgres_endpoint, "fleet_alarm_unknown_kinds") as built:
        # La migración futura: sus clases nuevas ya no están en los CHECK de esta imagen.
        built.execute("ALTER TABLE fleet.fleet_alarm DROP CONSTRAINT fleet_alarm_kind_values")
        built.execute(
            "ALTER TABLE fleet.open_fleet_alarm DROP CONSTRAINT open_fleet_alarm_kind_values"
        )
        yield built


def _alarm(
    stack: FleetStack,
    world: InventoryWorld,
    plant: uuid.UUID,
    node: uuid.UUID,
    kind: str,
    *,
    zone: uuid.UUID | None = None,
    signal_code: str | None = None,
) -> None:
    """Una alarma abierta, insertada como ``vigia_app`` en la transacción de la organización (el
    disparador ocupa su ranura con la RLS de la organización)."""

    async def insert() -> None:
        async with stack.database.transaction(system(world.organization)) as transaction:
            await transaction.execute(
                _INSERT,
                {
                    "alarm_id": uuid.uuid4(),
                    "organization_id": world.organization,
                    "plant_id": plant,
                    "alarm_kind": kind,
                    "node_id": node,
                    "zone_id": zone,
                    "raised_at": world.now() - timedelta(minutes=5),
                    "raised_event_id": uuid.uuid4(),
                    "signal_code": signal_code,
                },
            )

    stack.run(insert())


def test_unknown_alarm_kinds_are_ignored_by_every_read(stack: FleetStack) -> None:
    assert stack.outbox is not None
    sessions = stack.authz.sessions
    (row,) = stack.fetch("SELECT date_trunc('minute', now()) AS now")
    sessions.clock.set(to_millisecond(row["now"]))
    world = InventoryWorld.build(stack, zones=1)
    plant = world.plants[0]
    (zone,) = world.zones(plant)
    node = world.add_node(plant, [zone])
    _alarm(stack, world, plant, node, FUTURE)
    _alarm(stack, world, plant, node, FleetAlarmKind.VERSION_RETIRING.value)
    _alarm(
        stack,
        world,
        plant,
        node,
        FleetAlarmKind.SIGNAL_STUCK.value,
        zone=zone,
        signal_code="P1",
    )
    tasks = alarm_tasks(
        clock=sessions.clock, outbox=stack.outbox, writer=stack.writer, audit=sessions.audit
    )
    organization, database = world.organization, stack.database

    async def counts() -> dict[FleetAlarmKind, int]:
        async with database.transaction(system(organization)) as transaction:
            return await tasks.deps.store.open_alarm_counts(transaction)

    # Las alarmas abiertas por clase (la métrica), sin la desconocida.
    assert stack.run(counts()) == {
        FleetAlarmKind.VERSION_RETIRING: 1,
        FleetAlarmKind.SIGNAL_STUCK: 1,
    }
    # La consola: 200, sin la desconocida y con las dos conocidas.
    response = world.get(world.admin, "/fleet/alarms", {"node_id": str(node)})
    assert response.status_code == 200, response.text
    kinds = sorted(alarm["alarm_kind"] for alarm in response.json()["alarms"])
    assert kinds == ["signal_stuck", "version_retiring"]
    # Las tres tareas que leen las alarmas abiertas, sin fallar (las conocidas siguen su ciclo:
    # sin condición, version_retiring y la señal sin catálogo se cierran).
    stack.run(run_in(database, organization, tasks.evaluator.evaluate))
    stack.run(run_in(database, organization, tasks.detector.detect))
    stack.run(run_in(database, organization, SignalAlarmEvaluator(tasks.deps).evaluate))
    assert stack.run(counts()) == {}
    # La fila desconocida sigue ahí: se ignora, no se toca.
    (stored,) = stack.fetch(
        "SELECT cleared_at FROM fleet.fleet_alarm WHERE node_id = $1 AND alarm_kind = $2",
        node,
        FUTURE,
    )
    assert stored["cleared_at"] is None
