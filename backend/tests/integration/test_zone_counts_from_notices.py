"""«Cuenta desde» por zona (A-152): los avisos y los correos de un caso del ensayo.

Sobre PostgreSQL 16 real como ``vigia_app`` y un reloj simulado, con el motor, la lista y las tareas
de correo reales. ``start`` es la próxima medianoche de la planta (``America/Bogota``):

- **Motor**: ningún aviso nuevo de un caso del ensayo desde ``start``, aunque se registre o llegue
  entonces; manda cuándo pasó, de la proyección o, si aún no lo tiene, del registro con que llegó.
- **Lista y correos agrupados**: los avisos que ya había de esos casos ya no salen; los otros, sí.
- Un segundo antes de ``start`` todo sigue igual, y la zona sin fecha nunca cambia.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from tests.integration.conftest import PostgresEndpoint
from tests.loop_db import LoopScope, finding_state
from tests.notification_support import (
    NotificationWorld,
    Senders,
    StubRecords,
    StubSender,
    notification_world,
)
from vigia_platform.identity.authz.authorize import Authorizer
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.notifications.digest import DigestWeeklyTask
from vigia_platform.notifications.grouping import EmailGroupingTask
from vigia_platform.notifications.reader import NotificationReader
from vigia_platform.shared.context import Role, ScopeLevel

pytestmark = pytest.mark.integration

BOGOTA: Final = ZoneInfo("America/Bogota")
SECOND: Final = timedelta(seconds=1)
MINUTE: Final = timedelta(minutes=1)
DAY: Final = timedelta(days=1)


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[NotificationWorld]:
    with notification_world(postgres_endpoint, "counts_from_notices") as built:
        yield built


class Site:
    """Una organización con dos zonas en su planta: ``dated``, con fecha, y ``plain``, sin ella."""

    def __init__(self, world: NotificationWorld) -> None:
        self.world = world
        self.organization, self.plant, self.dated = world.new_organization()
        self.plain = world.add_zone(self.organization, self.plant)
        self.member = world.add_member(
            self.organization, Role.COORDINATOR_SST, ScopeLevel.ORGANIZATION, self.organization
        )
        self.day: date = world.clock.now().astimezone(BOGOTA).date() + DAY
        self.start = datetime.combine(self.day, time(), BOGOTA).astimezone(UTC)
        self._execute(
            "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1", self.dated, self.day
        )

    def _execute(self, sql: str, *args: Any) -> None:
        async def run() -> None:
            connection = await self.world.superuser()
            try:
                await connection.execute(sql, *args)
            finally:
                await connection.close()

        self.world.run(run())

    def clock_to(self, moment: datetime) -> None:
        self.world.clock.advance((moment - self.world.clock.now()).total_seconds())

    def case(self, zone_id: uuid.UUID, at: datetime) -> uuid.UUID:
        """Un caso proyectado que pasó en ``at``; devuelve su sujeto."""
        row = uuid.uuid4()
        user = self.member.user_id
        scope = LoopScope(self.organization, self.plant, zone_id, uuid.uuid4(), user, uuid.uuid4())
        self._execute(*_flat(finding_state(scope, at, state="open", finding_state_id=row)))
        (found,) = self.world.fetch(
            "SELECT subject_id FROM loop.finding_state WHERE finding_state_id = $1", row
        )
        return uuid.UUID(str(found["subject_id"]))

    def deliver(self, name: str, records: StubRecords | None = None, **payload: Any) -> int:
        event = self.world.event(self.organization, name, payload, plant_id=self.plant)
        return self.world.deliver(self.world.engine(records=records), event)

    def confirmed(self, zone_id: uuid.UUID, subject: uuid.UUID) -> int:
        """Avisos que deja ``finding_confirmed`` sobre ese caso."""
        return self.deliver(
            "finding_confirmed",
            zone_id=str(zone_id),
            subject_kind="finding",
            subject_id=str(subject),
            record_id=str(uuid.uuid4()),
        )


def _flat(statement: tuple[str, list[Any]]) -> list[Any]:
    sql, values = statement
    return [sql, *values]


# --- el motor -------------------------------------------------------------------------------------


def test_no_new_notice_of_a_trial_case_from_midnight_on(world: NotificationWorld) -> None:
    site = Site(world)
    late, first = site.start - MINUTE, site.start
    cases = {
        (name, moment): site.case(zone, moment)
        for name, zone in (("dated", site.dated), ("plain", site.plain))
        for moment in (late, first)
    }

    def delivered() -> dict[tuple[str, bool], int]:
        return {
            (name, moment == late): site.confirmed(
                site.dated if name == "dated" else site.plain, subject
            )
            for (name, moment), subject in cases.items()
        }

    everywhere = {(name, trial): 1 for name in ("dated", "plain") for trial in (True, False)}
    site.clock_to(site.start - SECOND)
    assert delivered() == everywhere
    site.clock_to(site.start)
    assert delivered() == everywhere | {("dated", True): 0}


def test_the_time_of_the_fact_decides_even_before_the_projection_has_it(
    world: NotificationWorld,
) -> None:
    """``finding_received`` llega al motor y a la proyección a la vez: sin fila, manda el registro.
    Pasó a las 23:59 y se recibió a las 00:05: no avisa. Pasó a las 00:00: avisa."""
    site = Site(world)
    site.clock_to(site.start + 5 * MINUTE)

    def received(name: str, zone_id: uuid.UUID, at: datetime | None) -> int:
        record = uuid.uuid4()
        stamp = None if at is None else at.isoformat().replace("+00:00", "Z")
        documents = {} if stamp is None else {record: {"node_time": {"started_at": stamp}}}
        subject = "detection_id" if name.startswith("detection") else "finding_id"
        payload = {
            "zone_id": str(zone_id),
            "node_id": str(uuid.uuid4()),
            subject: str(uuid.uuid4()),
            "platform_record_id": str(record),
            "received_at": "2026-01-01T00:00:00.000Z",
        }
        return site.deliver(name, StubRecords(documents), **payload)

    for name in ("finding_received", "detection_for_review_received"):
        assert received(name, site.dated, site.start - MINUTE) == 0, name
        assert received(name, site.dated, site.start) == 1, name
        assert received(name, site.plain, site.start - MINUTE) == 1, name
        # Sin registro ni proyección se avisa: el silencio nunca es el valor por defecto.
        assert received(name, site.dated, None) == 1, name


def test_what_is_not_about_a_case_is_still_told(world: NotificationWorld) -> None:
    site = Site(world)
    site.clock_to(site.start + DAY)
    told = site.deliver(
        "monthly_package_available",
        zone_id=str(site.dated),
        package_id=str(uuid.uuid4()),
        record_id=str(uuid.uuid4()),
        period="2026-12",
    )
    assert told == 1


# --- la lista y los correos -----------------------------------------------------------------------


def _listed(site: Site) -> set[uuid.UUID]:
    world = site.world
    reader = NotificationReader(
        database=world.database,
        authorizer=Authorizer(audit=Mock(), provider_organization_id=world.provider_id),
        clock=world.clock,
        provider_organization_id=world.provider_id,
    )
    page = world.run(reader.list_own(world.member_context(site.member)))
    return {item.notification_id for item in page.items}


def _seed(site: Site, urgency: str) -> dict[str, uuid.UUID]:
    """Avisos creados antes de que ``dated`` empiece a contar, y uno de después."""

    def notice(zone: uuid.UUID, at: datetime, event_name: str = "finding_received") -> uuid.UUID:
        return site.world.seed_delivery(
            site.organization,
            site.member.user_id,
            urgency=urgency,
            plant_id=site.plant,
            zone_id=zone,
            created_at=at,
            event_name=event_name,
        )

    early = site.start - 2 * SECOND
    return {
        "del ensayo": notice(site.dated, early),
        "de después": notice(site.dated, site.start),
        "sin fecha": notice(site.plain, early),
        "de la zona": notice(site.dated, early, "zone_activated"),
    }


def test_the_list_drops_the_notices_of_trial_cases_and_only_those(
    world: NotificationWorld,
) -> None:
    site = Site(world)
    notices = _seed(site, "normal")
    site.clock_to(site.start - SECOND)
    assert _listed(site) == set(notices.values())
    site.clock_to(site.start)
    assert _listed(site) == set(notices.values()) - {notices["del ensayo"]}


@pytest.mark.parametrize("kind", ["normal", "digest"])
def test_the_grouped_emails_leave_the_trial_cases_out(world: NotificationWorld, kind: str) -> None:
    """Los correos agrupados y el resumen semanal: lo del ensayo que esperaba ya no sale."""
    site = Site(world)
    notices = _seed(site, kind)
    task: Any = (
        EmailGroupingTask(
            configuration=PostgresLoopConfigurationRepository(world.database),
            senders=Senders(StubSender()),
            clock=world.clock,
        )
        if kind == "normal"
        else DigestWeeklyTask(senders=Senders(StubSender()), clock=world.clock)
    )
    context = world.event_context(world.event(site.organization, "finding_received", {}))

    async def run() -> None:
        async with world.database.transaction(context) as transaction:
            await task.run(transaction)

    site.clock_to(site.start + 8 * DAY)
    world.run(run())
    batches = world.fetch(
        "SELECT notification_ids FROM notifications.digest_batch WHERE organization_id = $1",
        site.organization,
    )
    assert [set(batch["notification_ids"]) for batch in batches] == [
        set(notices.values()) - {notices["del ensayo"]}
    ]
