"""Tarea ``evaluate_signal_alarms`` contra PostgreSQL 16 real (TASK-629; V3.3; BR-BOR-12).

Pila de flota de ``tests/fleet_http_support.py`` (bandeja con ``fleet_alarm_raised`` y
``fleet_alarm_cleared``), un cliente de ``InventoryWorld`` con un nodo en la zona y el catálogo
vigente de la zona con P1 y P2 (``guard``), JUMBO (``auxiliary``), E1 (``energy``) y P9
(``guard`` sin dato). Los minutos se siembran como superusuario y la tarea corre como
``vigia_app`` en la transacción de la organización, con el reloj simulado. Criterios de TASK-629:

- **Pegada con la máquina en ciclo**: 24 h de P1 y P2 siempre en 0 con la máquina parando y
  arrancando abren ``signal_stuck`` para cada una (dos señales del mismo nodo: dos alarmas, la
  ranura es por zona y señal), con el valor 0 (``deasserted``) y el código en el evento; E1
  (``energy``) y P9 (sin dato) no. Con la máquina parada las 24 h, ninguna: mutación
  ``m_sin_exigir_ciclo``, la detecta ``test_with_the_machine_stopped_nothing_opens``.
- **Se cierra sola**: el primer minuto con ``changes > 0`` cierra la alarma (``since`` = ese
  minuto); repetir la tarea no publica nada más.
- **Salud**: un turno con el jumbo 8 % sin dato abre ``signal_unhealthy`` (umbral 5 % del
  horario); el turno siguiente sano la cierra.
- **Concurrencia**: dos ejecuciones a la vez abren una sola alarma (y un solo evento).
- **Datos faltantes**: con 1 100 de 1 440 minutos (76 %) no se evalúa; con 1 152 (80 %), sí.
- ``evaluate_fleet_alarms`` no toca las alarmas de señal.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import pytest

from tests.fleet_alarm_support import AlarmRows, AlarmTasks, alarm_tasks, run_in
from tests.fleet_http_support import FleetStack, fleet_stack
from tests.fleet_inventory_support import InventoryWorld
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.fleet.application.fleet_alarms import AlarmReport
from vigia_platform.fleet.application.signal_alarms import SignalAlarmEvaluator
from vigia_platform.fleet.domain.shifts import (
    Shift,
    ShiftInstance,
    ShiftSchedule,
    ShiftScheduleVersion,
    parse_local_time,
)
from vigia_platform.fleet.domain.signal_alarms import last_closed_shift
from vigia_platform.shared.signing.keys import format_timestamp, to_millisecond

pytestmark = pytest.mark.integration

DAY_MINUTES: Final = 24 * 60
SHIFTS: Final = [
    {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
    {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
    {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
]
_ZONE_MINUTES: Final = (
    "INSERT INTO fleet.zone_minute (organization_id, plant_id, area_id, zone_id, node_id,"
    " minute, row_id, received_at, catalog_version, running_ms, presence_ms,"
    ' presence_running_ms, entries, "values", heartbeat_id)'
    " SELECT $3, $4, NULL, $5, $6, m, gen_random_uuid(), m, 1,"
    # Con ciclo, la máquina anda dos horas y para dos: arranques y paradas en la ventana.
    " CASE WHEN $7::boolean AND extract(hour FROM m)::integer % 4 < 2 THEN 60000 ELSE 0 END,"
    " 0, 0, 0, '{}'::jsonb, gen_random_uuid()"
    " FROM generate_series($1::timestamptz, $2::timestamptz, interval '1 minute') AS m"
    " ON CONFLICT DO NOTHING"
)
_SIGNAL_MINUTES: Final = (
    "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, area_id, zone_id,"
    " node_id, minute, row_id, received_at, signal_id, signal_code, value_at_close,"
    " asserted_ms, invalid_ms, changes, asserted_running_ms, deasserts_while_running)"
    " SELECT $3, $4, NULL, $5, $6, m, gen_random_uuid(), m, $7, $8, $9, 0, $10, $11, 0, 0"
    " FROM generate_series($1::timestamptz, $2::timestamptz, interval '1 minute') AS m"
)


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[FleetStack]:
    with fleet_stack(postgres_endpoint, "signal_alarms") as built:
        yield built


@dataclass
class Site:
    stack: FleetStack
    world: InventoryWorld
    tasks: AlarmTasks
    evaluator: SignalAlarmEvaluator
    rows: AlarmRows
    plant: uuid.UUID
    zone: uuid.UUID
    node: uuid.UUID
    signals: dict[str, uuid.UUID]

    def now(self) -> datetime:
        return self.world.now()

    def evaluate(self) -> AlarmReport:
        report: AlarmReport = self.stack.run(
            run_in(self.stack.database, self.world.organization, self.evaluator.evaluate)
        )
        return report

    def minutes(
        self,
        code: str,
        count: int,
        *,
        cycling: bool = True,
        value: str = "deasserted",
        changes: int = 0,
        invalid_ms: int = 0,
        until: datetime | None = None,
    ) -> None:
        """``count`` minutos seguidos de la señal ``code`` que acaban en ``until`` (por omisión,
        ahora), con el minuto de la zona (la máquina en ciclo o parada según ``cycling``)."""
        end = until if until is not None else self.now()
        first = end - timedelta(minutes=count)
        self.stack.execute(
            _ZONE_MINUTES,
            first,
            end - timedelta(minutes=1),
            self.world.organization,
            self.plant,
            self.zone,
            self.node,
            cycling,
        )
        self.stack.execute(
            _SIGNAL_MINUTES,
            first,
            end - timedelta(minutes=1),
            self.world.organization,
            self.plant,
            self.zone,
            self.node,
            self.signals[code],
            code,
            value,
            invalid_ms,
            changes,
        )

    def alarms(self, kind: str) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.stack.fetch(
                "SELECT alarm_id, alarm_kind, node_id, zone_id, signal_code, raised_at, cleared_at"
                " FROM fleet.fleet_alarm WHERE zone_id = $1 AND alarm_kind = $2"
                " ORDER BY signal_code, raised_at",
                self.zone,
                kind,
            )
        ]

    def events(self, name: str) -> list[dict[str, Any]]:
        return [
            event
            for event in self.rows.events(name, self.node)
            if event["payload"].get("zone_id") == str(self.zone)
        ]


@pytest.fixture
def site(stack: FleetStack) -> Site:
    assert stack.outbox is not None
    sessions = stack.authz.sessions
    (row,) = stack.fetch("SELECT date_trunc('minute', now()) AS now")
    sessions.clock.set(to_millisecond(row["now"]))
    world = InventoryWorld.build(stack, zones=1)
    plant = world.plants[0]
    (zone,) = world.zones(plant)
    node = world.add_node(plant, [zone])
    signals = {code: uuid.uuid4() for code in ("P1", "P2", "JUMBO", "E1", "P9")}
    declared = [
        {"signal_id": str(signals["P1"]), "code": "P1", "role": "guard"},
        {"signal_id": str(signals["P2"]), "code": "P2", "role": "guard"},
        {"signal_id": str(signals["JUMBO"]), "code": "JUMBO", "role": "auxiliary"},
        {"signal_id": str(signals["E1"]), "code": "E1", "role": "energy"},
        {"signal_id": str(signals["P9"]), "code": "P9", "role": "guard", "no_data": True},
    ]
    stack.execute(
        "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
        " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
        " payload, envelope, single_occupancy, ledger_record_id)"
        " VALUES ($1, $2, $3, 1, $4, $5, 'administrator', 'Catálogo sintético de prueba',"
        " ARRAY['signals'], $6::jsonb, '{}', false, $7)",
        world.organization,
        plant,
        zone,
        world.now() - timedelta(days=10),
        stack.authz.operator_id,
        json.dumps({"signals": declared}),
        uuid.uuid4(),
    )
    tasks = alarm_tasks(
        clock=sessions.clock, outbox=stack.outbox, writer=stack.writer, audit=sessions.audit
    )
    return Site(
        stack=stack,
        world=world,
        tasks=tasks,
        evaluator=SignalAlarmEvaluator(tasks.deps),
        rows=AlarmRows(stack.fetch),
        plant=plant,
        zone=zone,
        node=node,
        signals=signals,
    )


# --- Sin cambios ---------------------------------------------------------------------------------


def test_stuck_signals_open_one_alarm_each_and_the_first_change_closes_it(site: Site) -> None:
    for code in ("P1", "P2", "E1", "P9"):
        site.minutes(code, DAY_MINUTES, value="unknown" if code == "P9" else "deasserted")
    report = site.evaluate()
    stuck = site.alarms("signal_stuck")
    assert [alarm["signal_code"] for alarm in stuck] == ["P1", "P2"]
    assert all(alarm["node_id"] == site.node and alarm["cleared_at"] is None for alarm in stuck)
    assert len(report.raised) == 2 and report.cleared == []
    raised = {
        event["payload"]["signal_code"]: event["payload"]
        for event in site.events("fleet_alarm_raised")
    }
    assert set(raised) == {"P1", "P2"}
    assert raised["P1"] == {
        "alarm_id": str(stuck[0]["alarm_id"]),
        "alarm_kind": "signal_stuck",
        "node_id": str(site.node),
        "zone_id": str(site.zone),
        "signal_code": "P1",
        "signal_value": "deasserted",
        "since": format_timestamp(site.now() - timedelta(minutes=DAY_MINUTES)),
    }
    # Otra vez, y la tarea de alarmas de nodo: nada nuevo, nada cerrado.
    assert site.evaluate().raised == []
    site.stack.run(
        run_in(site.stack.database, site.world.organization, site.tasks.evaluator.evaluate)
    )
    assert [alarm["cleared_at"] for alarm in site.alarms("signal_stuck")] == [None, None]
    # El primer minuto con un cambio de P1 la cierra; P2 sigue pegada.
    changed_at = site.now()
    site.stack.tick(60)
    site.minutes("P1", 1, changes=1, value="asserted")
    report = site.evaluate()
    assert [alarm.signal_code for alarm in report.cleared] == ["P1"]
    by_code = {alarm["signal_code"]: alarm for alarm in site.alarms("signal_stuck")}
    assert by_code["P1"]["cleared_at"] == site.now() and by_code["P2"]["cleared_at"] is None
    (cleared,) = site.events("fleet_alarm_cleared")
    assert cleared["payload"]["signal_code"] == "P1"
    assert cleared["payload"]["since"] == format_timestamp(changed_at)
    assert "signal_value" not in cleared["payload"]
    assert site.evaluate().cleared == []
    assert len(site.events("fleet_alarm_cleared")) == 1


def test_with_the_machine_stopped_nothing_opens(site: Site) -> None:
    """Mutación ``m_sin_exigir_ciclo``: sin arranque ni parada no hay con qué comparar."""
    site.minutes("P1", DAY_MINUTES, cycling=False)
    assert site.evaluate().raised == []
    assert site.alarms("signal_stuck") == []


def test_missing_hours_do_not_count_as_unchanged(site: Site) -> None:
    site.minutes("P1", 1_100)  # 76 % de la ventana de 24 h
    assert site.evaluate().raised == []
    site.minutes("P1", 52, until=site.now() - timedelta(minutes=1_100))  # 1 152: el 80 %
    assert [alarm.signal_code for alarm in site.evaluate().raised] == ["P1"]


def test_two_runs_at_once_open_a_single_alarm(site: Site) -> None:
    site.minutes("P1", DAY_MINUTES)

    async def both() -> list[AlarmReport]:
        database, organization = site.stack.database, site.world.organization
        return list(
            await asyncio.gather(
                run_in(database, organization, site.evaluator.evaluate),
                run_in(database, organization, site.evaluator.evaluate),
            )
        )

    reports = site.stack.run(both())
    assert sorted(len(report.raised) for report in reports) == [0, 1]
    assert len(site.alarms("signal_stuck")) == 1
    assert len(site.events("fleet_alarm_raised")) == 1


# --- Salud ---------------------------------------------------------------------------------------


def _schedule(site: Site) -> tuple[ShiftInstance, ZoneInfo]:
    """Horario de tres turnos vigente desde hace 10 días; el último turno cerrado y la zona."""
    effective_from = site.now() - timedelta(days=10)
    site.stack.execute(
        "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
        " effective_from, set_by, reason_es, created_at)"
        " VALUES ($1, $2, 1, $3::jsonb, $4, $5, 'Horario sintético de la planta', $4)",
        site.world.organization,
        site.plant,
        json.dumps(SHIFTS),
        effective_from,
        site.stack.authz.operator_id,
    )
    (row,) = site.stack.fetch("SELECT timezone FROM identity.plant WHERE plant_id = $1", site.plant)
    zone = ZoneInfo(str(row["timezone"]))
    version = ShiftScheduleVersion(
        plant_id=site.plant,
        version=1,
        schedule=ShiftSchedule(
            tuple(
                Shift(
                    item["code"],
                    parse_local_time(item["start_local"], "/shifts"),
                    parse_local_time(item["end_local"], "/shifts"),
                )
                for item in SHIFTS
            )
        ),
        effective_from=effective_from,
        set_by=site.stack.authz.operator_id,
        reason_es="Horario sintético de la planta",
        created_at=effective_from,
    )
    shift = last_closed_shift((version,), zone, site.now())
    assert shift is not None
    return shift, zone


def test_an_unhealthy_shift_opens_and_the_next_healthy_one_closes(site: Site) -> None:
    shift, _ = _schedule(site)
    minutes = shift.minutes_expected
    # El jumbo 8 % sin dato en el último turno cerrado (umbral 5 %): 4 800 ms de cada minuto.
    site.minutes("JUMBO", minutes, invalid_ms=4_800, until=shift.end)
    (alarm,) = site.evaluate().raised
    assert (alarm.alarm_kind.value, alarm.signal_code) == ("signal_unhealthy", "JUMBO")
    (event,) = site.events("fleet_alarm_raised")
    assert event["payload"]["since"] == format_timestamp(shift.start)
    assert event["payload"]["signal_code"] == "JUMBO"
    assert event["payload"].get("signal_value") is None  # solo signal_stuck lleva el valor
    assert site.evaluate().raised == []
    # El turno siguiente, sano (4 % sin dato): al cerrarse, la alarma se cierra.
    following = shift.end + (shift.end - shift.start)
    site.stack.tick((following - site.now()).total_seconds() + 60)
    site.minutes("JUMBO", minutes, invalid_ms=2_400, until=following)
    (cleared,) = site.evaluate().cleared
    assert cleared.alarm_id == alarm.alarm_id
    assert site.alarms("signal_unhealthy")[0]["cleared_at"] == site.now()
    assert site.evaluate().cleared == []


def test_a_signal_no_longer_watched_closes_its_alarm(site: Site) -> None:
    site.minutes("P1", DAY_MINUTES)
    assert len(site.evaluate().raised) == 1
    # Versión 2 del catálogo: P1 pasa a energy (la 1 queda reemplazada, solo anexar).
    now = site.now()
    site.stack.execute(
        "UPDATE catalog.zone_catalog_version SET superseded_at = $2"
        " WHERE zone_id = $1 AND catalog_version = 1",
        site.zone,
        now,
    )
    site.stack.execute(
        "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
        " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
        " payload, envelope, single_occupancy, ledger_record_id)"
        " VALUES ($1, $2, $3, 2, $4, $5, 'administrator', 'Catálogo sintético de prueba',"
        " ARRAY['signals'], $6::jsonb, '{}', false, $7)",
        site.world.organization,
        site.plant,
        site.zone,
        now,
        site.stack.authz.operator_id,
        json.dumps(
            {"signals": [{"signal_id": str(site.signals["P1"]), "code": "P1", "role": "energy"}]}
        ),
        uuid.uuid4(),
    )
    (cleared,) = site.evaluate().cleared
    assert cleared.signal_code == "P1"
