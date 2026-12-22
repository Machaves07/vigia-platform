"""«Cuenta desde» por zona (A-152): los avisos y los correos de un caso del ensayo.

Sobre PostgreSQL 16 real como ``vigia_app`` y un reloj simulado, con el motor, la lista y las tareas
de correo reales. ``start`` es la próxima medianoche de la planta (``America/Bogota``):

- **Motor**: ningún aviso nuevo de un caso del ensayo desde ``start``. Es el criterio de las listas
  y sobre la misma fila: lo que está en Pendientes avisa. Un caso con la marca de la víspera que
  llega cuando la zona ya cuenta avisa, y el que la proyección aún no tiene, también.
- **Lista y correos agrupados**: los avisos que ya había de esos casos ya no salen; los otros, sí.
- Un segundo antes de ``start`` todo sigue igual, y la zona sin fecha nunca cambia.

Solo datos generados.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from tests.counts_from_support import any_day_counts, arrived, reads
from tests.integration.conftest import PostgresEndpoint
from tests.loop_db import LoopScope, episode, finding_state, insert
from tests.notification_support import (
    NotificationWorld,
    Senders,
    StubSender,
    notification_world,
)
from vigia_platform.identity.authz.authorize import Authorizer
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.notifications.digest import DigestWeeklyTask
from vigia_platform.notifications.grouping import EmailGroupingTask
from vigia_platform.notifications.observations import COUNTED_NOTICE_SQL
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
        any_day_counts(self._execute)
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

    def case(
        self,
        zone_id: uuid.UUID,
        at: datetime,
        received: datetime | None = None,
        window: int | None = None,
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Un caso proyectado que pasó en ``at`` y llegó en ``received`` (enseguida, si no se dice):
        su fila y su sujeto. ``window``: los minutos de la ventana que empieza en ``at``, si la zona
        es unipersonal."""
        row, anchor = uuid.uuid4(), uuid.uuid4()
        user = self.member.user_id
        scope = LoopScope(self.organization, self.plant, zone_id, uuid.uuid4(), user, uuid.uuid4())
        self._execute(*_flat(finding_state(scope, at, state="open", finding_state_id=row)))
        arrived(self._execute, self.organization, [(anchor, received or at + SECOND)])
        self._execute(
            "UPDATE loop.finding_state SET anchor_record_id = $2, single_occupancy_zone = $3,"
            " aggregation_window_minutes = $4 WHERE finding_state_id = $1",
            row,
            anchor,
            window is not None,
            window or 60,
        )
        (found,) = self.world.fetch(
            "SELECT subject_id FROM loop.finding_state WHERE finding_state_id = $1", row
        )
        return row, uuid.UUID(str(found["subject_id"]))

    def deliver(self, name: str, **payload: Any) -> int:
        event = self.world.event(self.organization, name, payload, plant_id=self.plant)
        return self.world.deliver(self.world.engine(), event)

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
        (name, moment): site.case(zone, moment)[1]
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


def test_the_real_case_of_a_node_with_a_late_clock_is_told(world: NotificationWorld) -> None:
    """Ocho horas de atraso: a las 07:00 del día que cuenta llega un caso real con la marca de las
    23:00 de la víspera. Avisa, tenga ya su fila en la proyección o no."""
    site = Site(world)
    real = site.start + timedelta(hours=7)
    _, subject = site.case(site.dated, real - timedelta(hours=8), received=real)
    site.clock_to(real + MINUTE)
    assert site.confirmed(site.dated, subject) == 1
    for name, key in (
        ("finding_received", "finding_id"),
        ("detection_for_review_received", "detection_id"),
    ):
        payload = {
            "zone_id": str(site.dated),
            "node_id": str(uuid.uuid4()),
            key: str(uuid.uuid4()),
            "platform_record_id": str(uuid.uuid4()),
            "received_at": "2026-01-01T00:00:00.000Z",
        }
        assert site.deliver(name, **payload) == 1, name


def test_the_engine_places_the_case_as_the_lists_do(world: NotificationWorld) -> None:
    """Del episodio llega primero el tramo de las 00:00 y después el de las 23:59: las listas lo
    tienen en las 00:00, el episodio empieza en las 23:59. Está en Pendientes, así que avisa."""
    site = Site(world)
    _, subject = site.case(site.dated, site.start)
    user = site.member.user_id
    scope = LoopScope(site.organization, site.plant, site.dated, uuid.uuid4(), user, uuid.uuid4())
    sql, values = episode(scope, site.start - MINUTE)
    names = sql[sql.index("(") + 1 : sql.index(")")].split(", ")
    row = dict(zip(names, values, strict=True)) | {"episode_id": subject}
    site._execute(*_flat(insert("episode", row)))
    site.clock_to(site.start + timedelta(hours=1))
    assert site.confirmed(site.dated, subject) == 1


def test_a_window_that_crosses_midnight_is_told(world: NotificationWorld) -> None:
    site = Site(world)
    start = site.start - timedelta(hours=5)
    _, crossing = site.case(site.dated, start, window=480)
    _, whole = site.case(site.dated, start, window=300)
    site.clock_to(site.start)
    assert (site.confirmed(site.dated, crossing), site.confirmed(site.dated, whole)) == (1, 0)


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

    def notice(
        zone: uuid.UUID,
        at: datetime,
        event_name: str = "finding_received",
        case: uuid.UUID | None = None,
        event: dict[str, str] | None = None,
    ) -> uuid.UUID:
        found = site.world.seed_delivery(
            site.organization,
            site.member.user_id,
            urgency=urgency,
            plant_id=site.plant,
            zone_id=zone,
            created_at=at,
            event_name=event_name,
        )
        if event is not None:
            source = uuid.uuid4()

            async def publish() -> None:
                # Sin el catálogo de eventos de la plataforma: solo presta su carga.
                connection = await site.world.superuser()
                try:
                    await connection.execute("SET session_replication_role = replica")
                    await connection.execute(
                        "INSERT INTO shared.outbox_event (event_id, organization_id, plant_id,"
                        " event_name, payload, correlation_id, created_at)"
                        " VALUES ($1, $2, $3, $4, $5::jsonb, $1, $6)",
                        source,
                        site.organization,
                        site.plant,
                        event_name,
                        json.dumps(event),
                        at,
                    )
                finally:
                    await connection.close()

            site.world.run(publish())
            site._execute(
                "UPDATE notifications.notification SET source_event_id = $2"
                " WHERE notification_id = $1",
                found,
                source,
            )
        if case is not None:
            site._execute(
                "UPDATE notifications.notification SET deep_link_ref = $2::jsonb"
                " WHERE notification_id = $1",
                found,
                json.dumps({"kind": "finding", "id": str(case)}),
            )
        return found

    early = site.start - 2 * SECOND
    trial, subject = site.case(site.dated, site.start - MINUTE)
    crossing, crossing_subject = site.case(site.dated, site.start - timedelta(hours=5), window=480)
    return {
        "sin caso": notice(site.dated, early),
        "del ensayo, por su evento": notice(
            site.dated, early, "finding_confirmed", event={"subject_id": str(subject)}
        ),
        "de una ventana que cruza, por su evento": notice(
            site.dated, early, event={"episode_id": str(crossing_subject)}
        ),
        "del ensayo, con su enlace": notice(site.dated, early, case=trial),
        "de una ventana que cruza": notice(site.dated, early, case=crossing),
        "de después": notice(site.dated, site.start),
        "sin fecha": notice(site.plain, early),
        # Se corta por la fecha de la zona del aviso, no por la del caso al que lleva.
        "sin fecha, con el enlace del ensayo": notice(site.plain, early, case=trial),
        "de la zona": notice(site.dated, early, "zone_activated"),
    }


# Se ocultan solo los que se identifican con un caso del ensayo, por su enlace o por su evento. El
# que no se identifica con ninguno (llegó antes que la proyección y guardó el enlace de su zona) se
# sigue viendo: ante la duda, cuenta.
def _of_the_trial(notices: dict[str, uuid.UUID]) -> set[uuid.UUID]:
    return {notices["del ensayo, por su evento"], notices["del ensayo, con su enlace"]}


def test_the_list_drops_the_notices_of_trial_cases_and_only_those(
    world: NotificationWorld,
) -> None:
    site = Site(world)
    notices = _seed(site, "normal")
    site.clock_to(site.start - SECOND)
    assert _listed(site) == set(notices.values())
    site.clock_to(site.start)
    assert _listed(site) == set(notices.values()) - _of_the_trial(notices)


def test_each_notice_is_cut_at_the_date_of_its_zone(world: NotificationWorld) -> None:
    """Con fecha también en ``plain`` (una que ya llegó y no aparta nada), la lista oculta lo mismo:
    el corte de cada aviso es el de su zona, de una sola lectura de las zonas."""
    site = Site(world)
    notices = _seed(site, "normal")
    site._execute(
        "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1",
        site.plain,
        site.day - 30 * DAY,
    )
    site.clock_to(site.start)
    assert _listed(site) == set(notices.values()) - _of_the_trial(notices)


def test_the_list_reads_the_zones_once_and_not_once_per_notice(world: NotificationWorld) -> None:
    """El criterio de la lista lee las zonas una vez por sentencia, no una por aviso. Antes de que
    llegue la fecha no busca ningún caso, evento ni registro: no cuesta nada."""
    site = Site(world)
    notices = _seed(site, "normal")
    shown = (
        "SELECT count(*) FROM notifications.notification AS notification"  # noqa: S608
        " WHERE notification.organization_id = :organization_id AND " + COUNTED_NOTICE_SQL
    )
    context = world.member_context(site.member)

    def read(sql: str, moment: datetime) -> Any:
        parameters = {"organization_id": site.organization, "now": moment}
        ((value,),) = world.run(world.database.read(context, text(sql), parameters))
        return value

    for moment in (site.start - SECOND, site.start):
        site.clock_to(moment)
        trial = _of_the_trial(notices) if moment >= site.start else set()
        assert read(shown, moment) == len(notices) - len(trial)
        plan = read(f"EXPLAIN (ANALYZE, VERBOSE, FORMAT JSON) {shown}", moment)
        zones = reads(plan, "identity.zone")
        assert zones and max(zones) <= 1, zones
        if not trial:
            for table in ("loop.finding_state", "shared.outbox_event", "ledger.ledger_record"):
                assert sum(reads(plan, table)) == 0, table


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
        set(notices.values()) - _of_the_trial(notices)
    ]
