"""A qué lleva cada aviso (A-141), contra la API y PostgreSQL 16 real como ``vigia_app``.

El motor real procesa los eventos de la bandeja, ``GET /notifications`` los da a la persona, y su
enlace se **abre**: una observación responde 200 en ``GET /loop/findings/{finding_state_id}`` y una
dudosa está en ``GET /loop/review-queue`` con el identificador del enlace. Así se recorre cada tipo
del catálogo que recibe el coordinador SST; uno nuevo sin clasificar aquí hace fallar la prueba.

También: los avisos de antes (con el identificador del episodio, del hallazgo del nodo o de la
zona), el que llega antes que la proyección, un tramo posterior del episodio, el alcance perdido,
quien no lee hallazgos, dos organizaciones, la zona unipersonal y una sola lectura por página.

Solo datos generados. Cada garantía lleva el nombre de su mutación (``m_…``).
"""

from __future__ import annotations

import copy
import dataclasses
import json
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import IngestedSubject, LoopOrganization
from tests.loop_detail_support import STANDARD_TITLE, DetailStack, detail_stack
from tests.writer_support import unit_context
from vigia_platform.fleet.domain.ingest_order import IngestKind
from vigia_platform.identity.application.common import IdentityDependencies
from vigia_platform.identity.application.hierarchy import HierarchyService
from vigia_platform.loop.adapters.http.services import LOOP_STATE_KEY
from vigia_platform.loop.adapters.postgres.review_queue_repository import ReviewQueueRepository
from vigia_platform.loop.application.review_queue import ReviewQueueService
from vigia_platform.notifications import facts, observations
from vigia_platform.notifications.adapters.http.services import (
    NOTIFICATIONS_STATE_KEY,
    NotificationsHttp,
)
from vigia_platform.notifications.catalog import CATALOG, OBSERVATION_EVENTS
from vigia_platform.notifications.engine import NotificationEngine
from vigia_platform.notifications.reader import UNAVAILABLE, NotificationReader
from vigia_platform.shared.context import ActorKind, ActorUnit, Role, ScopeLevel
from vigia_platform.shared.outbox.publish import OutboxEvent
from vigia_platform.shared.runtime.units import free_text_registry, registered_units

pytestmark = pytest.mark.integration

DUE: Final = "2026-11-01T05:00:00.000Z"
BOGOTA: Final = ZoneInfo("America/Bogota")
ELSEWHERE: Final = {
    "monthly_package_available": "package",
    "commitments_recorded": "package",
    "adoption_low": "zone",
    "zone_activated": "zone",
    "catalog_updated": "zone",
    "gate_state_changed": "zone",
    "regression_marked": "zone",
    "regression_cleared": "zone",
}
"""Los avisos del coordinador que no son de una observación, y a qué llevan, escrito a mano."""
DETECTION_EVENTS: Final = frozenset(
    {
        "detection_for_review_received",
        "review_confirmed",
        "review_discarded",
        "review_overdue",
    }
)
COORDINATOR_EVENTS: Final = sorted(
    name for name, entry in CATALOG.items() if Role.COORDINATOR_SST in entry.recipients.client
)


class _NoSender:
    sender = None


class _Counting:
    """La base de la aplicación, contando sus lecturas."""

    def __init__(self, database: Any) -> None:
        self._database = database
        self.reads = 0

    async def read(self, *args: Any, **kwargs: Any) -> Any:
        self.reads += 1
        return await self._database.read(*args, **kwargs)

    def transaction(self, context: Any) -> Any:
        return self._database.transaction(context)


@dataclass
class Links:
    stack: DetailStack
    engine: NotificationEngine
    reader: NotificationReader
    database: _Counting

    @property
    def a(self) -> LoopOrganization:
        return self.stack.world.a

    # --- sujetos ---

    def finding(self, organization: LoopOrganization | None = None) -> IngestedSubject:
        subject = self.stack.received(organization)
        self.stack.occupancy(self.stack.finding_state_id(subject), False)
        return subject

    def doubtful(self) -> IngestedSubject:
        """Una dudosa en la cola, como la deja el consumidor de ``review_queue``."""
        world = self.stack.world
        detection = world.ingest_detection(self.a)
        consumer, _ = world.review_queue_consumer(database=self.stack.database)
        assert world.deliver_review_queue(consumer, world.review_queue_event(detection))
        return detection

    # --- eventos ---

    def publish(
        self,
        name: str,
        payload: Mapping[str, Any],
        organization: LoopOrganization | None = None,
    ) -> OutboxEvent:
        """Un evento en la bandeja, como lo deja quien lo publica."""
        place = organization or self.a
        event = self.stack.world.synthetic_event(place, name, payload)
        self.stack.world.stack.execute(
            "INSERT INTO shared.outbox_event (event_id, organization_id, plant_id, event_name,"
            " payload, correlation_id, created_at) VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7)",
            event.event_id,
            event.organization_id,
            event.plant_id,
            event.event_name,
            json.dumps(event.payload),
            event.correlation_id,
            event.created_at,
        )
        return event

    def deliver(self, event: OutboxEvent) -> None:
        context = unit_context(event.organization_id, ActorUnit.U04, kind=ActorKind.SYSTEM)

        async def run() -> None:
            # Como el despachador: dentro de su punto de guardado, que no admite otro.
            async with (
                self.stack.database.transaction(context) as transaction,
                transaction.savepoint(),
            ):
                await self.engine.process(event, transaction)

        self.stack.run(run())

    def stored(self, event: OutboxEvent) -> dict[str, Any]:
        rows = self.stack.fetch(
            "SELECT deep_link_ref::text AS link FROM notifications.notification"
            " WHERE source_event_id = $1",
            event.event_id,
        )
        found = {row["link"] for row in rows}
        assert len(found) == 1, found
        link: dict[str, Any] = json.loads(found.pop())
        return link

    def store(self, event: OutboxEvent, kind: str, link_id: object) -> None:
        """Deja el aviso como los de antes: con el identificador que llevaba el evento."""
        self.stack.world.stack.execute(
            "UPDATE notifications.notification SET deep_link_ref = $2::jsonb"
            " WHERE source_event_id = $1",
            event.event_id,
            json.dumps({"kind": kind, "id": str(link_id)}),
        )

    # --- la persona ---

    def notice(self, who: Any, event: OutboxEvent) -> dict[str, Any]:
        """El aviso de ``event`` como lo recibe ``who`` en ``GET /notifications``."""
        ids = {
            str(row["notification_id"])
            for row in self.stack.fetch(
                "SELECT notification_id FROM notifications.notification WHERE source_event_id = $1",
                event.event_id,
            )
        }
        response = self.stack.get(who, "/notifications?limit=200")
        assert response.status_code == 200, response.text
        (found,) = [item for item in response.json()["items"] if item["notification_id"] in ids]
        item: dict[str, Any] = found
        return item

    def opens(self, who: Any, notice: Mapping[str, Any]) -> bool:
        """¿Abre el enlace algo con contenido para ``who``?"""
        link = notice["deep_link_ref"]
        if link["kind"] == "queue_item":
            page = self.stack.get(who, "/loop/review-queue?limit=200")
            assert page.status_code == 200, page.text
            return link["id"] in {item["detection_id"] for item in page.json()["items"]}
        assert link["kind"] == "finding", link
        return self.stack.detail(who, link["id"]).status_code == 200


@pytest.fixture(scope="module")
def links(postgres_endpoint: PostgresEndpoint) -> Iterator[Links]:
    with detail_stack(postgres_endpoint, "notification_links") as stack:
        authz = stack.world.stack.authz
        clock, audit = authz.sessions.clock, authz.sessions.audit
        free_text = free_text_registry(registered_units())
        engine = NotificationEngine(
            directory=HierarchyService(
                IdentityDependencies(
                    database=stack.database,
                    writer=stack.writer,
                    audit=audit,
                    outbox=stack.world.stack.outbox,
                    authorizer=authz.authorizer,
                    free_text=free_text,
                    clock=clock,
                    provider_organization_id=authz.provider_organization_id,
                ),
                lookups=authz.contexts,
            ),
            records=_NoRecords(),
            contexts=authz.contexts,
            database=stack.database,
            senders=_NoSender(),
            free_text=free_text,
            clock=clock,
            provider_organization_id=authz.provider_organization_id,
        )
        counting = _Counting(stack.database)
        reader = NotificationReader(
            database=counting,
            authorizer=authz.authorizer,
            clock=clock,
            provider_organization_id=authz.provider_organization_id,
        )
        state = stack.client._transport.app.state  # type: ignore[attr-defined]
        setattr(
            state,
            LOOP_STATE_KEY,
            dataclasses.replace(
                getattr(state, LOOP_STATE_KEY),
                review_queue=ReviewQueueService(
                    database=stack.database,
                    writer=stack.writer,
                    authorizer=authz.authorizer,
                    clock=clock,
                    repository=ReviewQueueRepository(stack.database),
                ),
            ),
        )
        setattr(state, NOTIFICATIONS_STATE_KEY, NotificationsHttp(reader=reader))
        yield Links(stack, engine, reader, counting)


class _NoRecords:
    async def get(self, *_: Any, **__: Any) -> None:
        return None


def _subject(subject: IngestedSubject, **extra: Any) -> dict[str, Any]:
    return {
        "zone_id": str(subject.organization.zone_id),
        "subject_kind": subject.subject_kind,
        "subject_id": str(subject.subject_id),
        "record_id": str(uuid.uuid4()),
        **extra,
    }


def _payload(name: str, subject: IngestedSubject) -> dict[str, Any]:
    """La carga de ``name`` sobre ``subject`` con los campos de ``loop.events``: los nombres con que
    cada evento lleva su sujeto son los de verdad, y no todos llevan ``subject_kind``."""
    zone = str(subject.organization.zone_id)
    if name in DETECTION_EVENTS:
        return {"zone_id": zone, "detection_id": str(subject.subject_id), "review_due_at": DUE}
    if name == "late_segment_attached":
        return {"zone_id": zone, "episode_id": str(subject.subject_id), "segment_index": 1}
    if name in {"action_evidence_added", "unclosable_review_due", "unclosable_reviewed"}:
        return {"zone_id": zone, "subject_id": str(subject.subject_id), "review_due_at": DUE}
    return _subject(subject, due_at=DUE, days_overdue=3, escalation_level="coordinator")


def _event(links: Links, name: str) -> OutboxEvent:
    """Un evento de ``name`` sobre una observación ya proyectada."""
    world = links.stack.world
    if name == "finding_received":
        return world.outbox_event(links.finding())
    if name == "detection_for_review_received":
        return world.review_queue_event(links.doubtful())
    if name in {"review_confirmed", "review_discarded"}:
        # Ya resuelta: salió de la cola y sigue en su detalle.
        resolved = links.doubtful()
        world.stack.execute(
            "UPDATE loop.finding_state SET lifecycle_state = $2, classification_count = 1,"
            " current_classification_outcome = $3 WHERE subject_id = $1",
            resolved.subject_id,
            "open" if name == "review_confirmed" else "discarded",
            "confirmed" if name == "review_confirmed" else "false_positive",
        )
        world.stack.execute(
            "UPDATE loop.review_queue_item SET state = 'resolved', resolved_at = $2"
            " WHERE detection_id = $1",
            resolved.subject_id,
            links.stack.world.stack.now(),
        )
        return links.publish(name, _payload(name, resolved))
    subject = links.doubtful() if name in DETECTION_EVENTS else links.finding()
    return links.publish(name, _payload(name, subject))


def test_every_notice_of_the_coordinator_is_classified_here() -> None:
    assert set(COORDINATOR_EVENTS) == (set(COORDINATOR_EVENTS) & OBSERVATION_EVENTS) | set(
        ELSEWHERE
    )
    assert not OBSERVATION_EVENTS & set(ELSEWHERE)


@pytest.mark.parametrize("name", [n for n in COORDINATOR_EVENTS if n in OBSERVATION_EVENTS])
def test_m_enlace_al_episodio_each_notice_of_an_observation_opens_it(
    links: Links, name: str
) -> None:
    who = links.stack.member(links.a)
    event = _event(links, name)
    links.deliver(event)
    notice = links.notice(who, event)
    assert links.opens(who, notice)
    # El que se guardó ya es el bueno: la lectura no lo corrige.
    assert links.stored(event) == notice["deep_link_ref"]
    observation = notice["observation"]
    assert observation["zone_id"] == str(links.a.zone_id)
    doubtful = name in {"detection_for_review_received", "review_overdue"}
    assert notice["deep_link_ref"]["kind"] == ("queue_item" if doubtful else "finding")
    assert (observation["lifecycle_state"] == "in_review") is doubtful


@pytest.mark.parametrize("name", sorted(ELSEWHERE))
def test_the_other_notices_keep_their_destination(links: Links, name: str) -> None:
    who = links.stack.member(links.a)
    payload = {"zone_id": str(links.a.zone_id), "package_id": str(uuid.uuid4())}
    # Los publica otra unidad: aquí basta el evento, que esta lectura no mira.
    event = dataclasses.replace(
        links.stack.world.synthetic_event(
            links.a, name, {**payload, "silent_days": 14, "status": "approved"}
        ),
        correlation_id=links.stack.world.stack.uuid7(),
    )
    links.deliver(event)
    notice = links.notice(who, event)
    assert notice["deep_link_ref"]["kind"] == ELSEWHERE[name]
    assert notice["observation"] is None


@pytest.mark.parametrize(
    ("name", "kind", "field"),
    [
        ("finding_received", "finding", "finding_id"),
        ("finding_confirmed", "finding", "subject_id"),
        ("action_assigned", "finding", "subject_id"),
        ("action_evidence_added", "zone", "zone_id"),
        ("unclosable_review_due", "finding", "subject_id"),
        ("late_segment_attached", "zone", "zone_id"),
    ],
)
def test_m_antiguos_sin_resolver_the_notices_already_sent_open_too(
    links: Links, name: str, kind: str, field: str
) -> None:
    who = links.stack.member(links.a)
    event = _event(links, name)
    links.deliver(event)
    before = event.payload[field]
    links.store(event, kind, before)
    if kind == "finding":
        # El defecto: ese identificador no abre nada.
        assert links.stack.detail(who, str(before)).status_code == 404
    notice = links.notice(who, event)
    assert links.opens(who, notice)
    # Se resuelve al leer: lo guardado no se reescribe.
    assert links.stored(event) == {"kind": kind, "id": str(before)}


def test_m_antes_que_la_proyeccion_it_never_stores_a_wrong_link(links: Links) -> None:
    """Los dos consumidores reciben ``finding_received`` a la vez."""
    who = links.stack.member(links.a)
    finding = links.stack.world.ingest_finding(links.a)
    event = links.stack.world.outbox_event(finding)
    links.deliver(event)
    assert links.stored(event) == {"kind": "zone", "id": str(links.a.zone_id)}
    notice = links.notice(who, event)
    assert notice["deep_link_ref"] == {"kind": UNAVAILABLE, "id": notice["notification_id"]}
    assert notice["observation"] is None
    links.stack.world.project(finding)
    assert links.opens(who, links.notice(who, event))


def test_m_tramo_posterior_a_later_segment_opens_its_episode(links: Links) -> None:
    who = links.stack.member(links.a)
    first = links.finding()
    document = copy.deepcopy(links.stack.world.stack.finding(links.a.site))
    document["episode"] = {
        **dict(first.document["episode"]),
        "segment_index": 1,
        "continues": False,
        "previous_segment_record_id": str(first.record_id),
    }
    second = links.stack.world._ingest(links.a, IngestKind.FINDING, document)
    event = links.stack.world.outbox_event(second)
    consumer, _ = links.stack.world.projection_consumer()
    links.stack.world.deliver(consumer, event)
    links.deliver(event)
    notice = links.notice(who, event)
    assert notice["deep_link_ref"]["id"] == str(links.stack.finding_state_id(first))
    assert links.opens(who, notice)


def test_m_fuera_de_alcance_a_zone_that_is_no_longer_theirs_has_no_link(links: Links) -> None:
    authz = links.stack.world.stack.authz
    organization = links.a.organization_id
    user = authz.add_user(organization)
    mine = authz.assign(organization, user, Role.COORDINATOR_SST, ScopeLevel.ZONE, links.a.zone_id)
    event = _event(links, "finding_confirmed")
    links.deliver(event)
    assert links.opens(*_seen(links, organization, user, event))
    authz.remove_assignment(mine)
    plant_id = links.stack.world.add_plant(links.a)
    authz.assign(organization, user, Role.COORDINATOR_SST, ScopeLevel.PLANT, plant_id)
    _, notice = _seen(links, organization, user, event)
    assert notice["deep_link_ref"] == {"kind": UNAVAILABLE, "id": notice["notification_id"]}
    # Ni el enlace ni nada de la observación: ni su zona ni su día.
    assert notice["observation"] is None
    # m_zona_ajena: tampoco cómo se llama.
    assert (notice["fact"]["zone_id"], notice["fact"]["zone_label"]) == (None, None)


def _seen(
    links: Links, organization: uuid.UUID, user: uuid.UUID, event: OutboxEvent
) -> tuple[Any, dict[str, Any]]:
    who = links.stack.world.stack.authz.open_session(organization, user), None
    return who, links.notice(who, event)


def test_m_sin_findings_read_who_cannot_read_findings_gets_no_link(links: Links) -> None:
    """El mando de línea responsable de una acción recibe su aviso, pero no lee observaciones."""
    authz = links.stack.world.stack.authz
    organization = links.a.organization_id
    user = authz.add_user(organization)
    authz.assign(organization, user, Role.LINE_MANAGER, ScopeLevel.ZONE, links.a.zone_id)
    finding = links.finding()
    payload = _payload("action_assigned", finding)
    event = links.publish("action_assigned", {**payload, "assignee_user_id": str(user)})
    links.deliver(event)
    who, notice = _seen(links, organization, user, event)
    assert notice["deep_link_ref"]["kind"] == UNAVAILABLE
    assert notice["observation"] is None
    assert links.stack.detail(who, str(links.stack.finding_state_id(finding))).status_code == 404


def test_m_otra_organizacion_an_event_never_resolves_to_another_organization(
    links: Links,
) -> None:
    theirs = links.finding(links.stack.world.b)
    who = links.stack.member(links.a)
    payload = {**_payload("finding_confirmed", theirs), "zone_id": str(links.a.zone_id)}
    event = links.publish("finding_confirmed", payload)
    links.deliver(event)
    assert links.stored(event)["kind"] == "zone"
    assert links.notice(who, event)["deep_link_ref"]["kind"] == UNAVAILABLE
    # Tampoco por el registro: el evento de la otra organización no se lee desde esta.
    foreign = links.stack.world.outbox_event(theirs)
    links.stack.world.stack.execute(
        "UPDATE notifications.notification SET source_event_id = $2 WHERE source_event_id = $1",
        event.event_id,
        foreign.event_id,
    )
    notice = links.notice(who, foreign)
    assert notice["deep_link_ref"]["kind"] == UNAVAILABLE
    assert notice["observation"] is None


def test_m_sin_acuerdo_it_is_not_offered_if_the_detail_would_not_show_it(links: Links) -> None:
    who = links.stack.member(links.a)
    event = _event(links, "finding_confirmed")
    links.deliver(event)
    links.stack.world.stack.execute(
        "UPDATE loop.finding_state SET zone_gate_status_at_event = 'revoked' WHERE subject_id = $1",
        uuid.UUID(str(event.payload["subject_id"])),
    )
    notice = links.notice(who, event)
    assert notice["deep_link_ref"]["kind"] == UNAVAILABLE


def test_m_compuerta_del_hecho_it_follows_the_gate_the_detail_reads(links: Links) -> None:
    place = links.stack.world.organization()
    who = links.stack.member(place)
    subject = links.finding(place)
    event = links.publish("finding_confirmed", _payload("finding_confirmed", subject), place)
    links.deliver(event)
    assert links.opens(who, links.notice(who, event))
    row = links.stack.world.finding_state(subject)
    assert row is not None
    # El acuerdo terminó justo antes del hecho: el detalle dejaría de enseñarlo.
    links.stack.world.stack.execute(
        "UPDATE catalog.gate_state_history SET effective_until = $2"
        " WHERE zone_id = $1 AND gate = 'usage'",
        place.zone_id,
        row["occurred_at_exact"] - timedelta(seconds=1),
    )
    assert links.stack.detail(who, row["finding_state_id"]).status_code == 404
    assert links.notice(who, event)["deep_link_ref"]["kind"] == UNAVAILABLE


def test_m_una_cualquiera_with_two_candidates_there_is_no_link(links: Links) -> None:
    """Un identificador que nombra dos sujetos no abre ninguno: nunca uno aproximado."""
    who = links.stack.member(links.a)
    event = _event(links, "finding_confirmed")
    links.stack.world.stack.execute(
        "UPDATE loop.finding_state SET subject_id = $2 WHERE finding_state_id = $1",
        links.stack.finding_state_id(links.doubtful()),
        uuid.UUID(str(event.payload["subject_id"])),
    )
    links.deliver(event)
    assert links.stored(event)["kind"] == "zone"
    assert links.notice(who, event)["deep_link_ref"]["kind"] == UNAVAILABLE


def _starts(links: Links, episode_id: uuid.UUID, started: datetime) -> None:
    """El episodio empieza en ``started`` y dura dos minutos."""
    links.stack.world.stack.execute(
        "UPDATE loop.episode SET started_at = $2, ended_at = $3 WHERE episode_id = $1",
        episode_id,
        started.astimezone(UTC),
        started.astimezone(UTC) + timedelta(minutes=2),
    )


def test_m_dia_del_primero_en_llegar_the_day_is_the_one_the_episode_starts(links: Links) -> None:
    """Los tramos pueden llegar desordenados: manda el menor inicio, como en el día medido."""
    who = links.stack.member(links.a)
    first = links.finding()
    started = datetime.fromisoformat(str(first.document["node_time"]["started_at"]))
    document = copy.deepcopy(
        links.stack.world.stack.finding(links.a.site, started - timedelta(minutes=3))
    )
    document["episode"] = {
        **dict(first.document["episode"]),
        "segment_index": 1,
        "continues": False,
        "previous_segment_record_id": str(first.record_id),
    }
    second = links.stack.world._ingest(links.a, IngestKind.FINDING, document)
    consumer, _ = links.stack.world.projection_consumer()
    links.stack.world.deliver(consumer, links.stack.world.outbox_event(second))
    state, episode = links.stack.world.finding_state(first), links.stack.world.episode(first)
    assert state is not None and episode is not None
    # Así lo deja la proyección: la fila, con el que llegó primero; el episodio, con el menor.
    assert state["occurred_at_exact"] - episode["started_at"] == timedelta(minutes=3)
    event = links.publish("finding_confirmed", _payload("finding_confirmed", first))
    links.deliver(event)
    # A caballo de la medianoche de la planta: 23:58 y 00:01.
    late = episode["started_at"].astimezone(BOGOTA).replace(hour=23, minute=58)
    _starts(links, first.subject_id, late)
    links.stack.world.stack.execute(
        "UPDATE loop.finding_state SET occurred_at_exact = $2 WHERE finding_state_id = $1",
        state["finding_state_id"],
        late.astimezone(UTC) + timedelta(minutes=3),
    )
    links.stack.occupancy(state["finding_state_id"], False)
    observation = links.notice(who, event)["observation"]
    assert observation["day"] == late.date().isoformat()
    # En una zona unipersonal, el de su ventana y nunca una hora.
    links.stack.occupancy(state["finding_state_id"], True)
    single = links.notice(who, event)["observation"]
    assert single["day"] == late.date().isoformat()
    assert set(single) == {"finding_state_id", "subject_kind", "lifecycle_state", "zone_id", "day"}


def test_m_cruzados_each_notice_of_a_page_opens_its_own(links: Links) -> None:
    place = links.stack.world.organization()
    who = links.stack.member(place)
    expected: dict[str, str] = {}

    def add(subject: IngestedSubject) -> None:
        event = links.publish("finding_confirmed", _payload("finding_confirmed", subject), place)
        links.deliver(event)
        expected[links.notice(who, event)["notification_id"]] = str(
            links.stack.finding_state_id(subject)
        )

    add(links.finding(place))
    # En medio, uno que no es de una observación y otro que no se puede resolver.
    zone = dataclasses.replace(
        links.stack.world.synthetic_event(
            place, "adoption_low", {"zone_id": str(place.zone_id), "silent_days": 14}
        ),
        correlation_id=links.stack.world.stack.uuid7(),
    )
    links.deliver(zone)
    add(links.finding(place))
    lost = links.stack.world.ingest_finding(place)
    links.deliver(links.stack.world.outbox_event(lost))
    add(links.finding(place))
    response = links.stack.get(who, "/notifications?limit=50")
    items = response.json()["items"]
    assert [item["deep_link_ref"]["kind"] for item in items] == [
        "finding",
        UNAVAILABLE,
        "finding",
        "zone",
        "finding",
    ]
    opened = {
        item["notification_id"]: item["deep_link_ref"]["id"]
        for item in items
        if item["deep_link_ref"]["kind"] == "finding"
    }
    assert opened == expected and len(set(expected.values())) == 3


def test_m_tumba_el_aviso_a_failed_search_never_loses_the_notice(
    links: Links, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = links.stack.member(links.a)
    event = _event(links, "finding_confirmed")
    with monkeypatch.context() as broken:
        broken.setattr(observations, "_FIND", text("SELECT 1 / 0"))
        links.deliver(event)
    assert links.stored(event) == {"kind": "zone", "id": str(links.a.zone_id)}
    # Y la lectura lo resuelve cuando ya se puede.
    assert links.opens(who, links.notice(who, event))


def test_m_tumba_la_lista_a_failed_search_leaves_the_notices_without_link(
    links: Links, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = links.stack.member(links.a)
    event = _event(links, "finding_confirmed")
    links.deliver(event)
    with monkeypatch.context() as broken:
        broken.setattr(observations, "_FIND", text("SELECT 1 / 0"))
        notice = links.notice(who, event)
    assert notice["deep_link_ref"] == {"kind": UNAVAILABLE, "id": notice["notification_id"]}
    assert notice["observation"] is None
    assert links.opens(who, links.notice(who, event))


def test_m_hora_de_una_zona_unipersonal_the_day_is_the_one_of_its_window(links: Links) -> None:
    """El día es el de la planta, y en una zona unipersonal, el de la ventana (BR-LAZ-06)."""
    who = links.stack.member(links.a)
    event = _event(links, "finding_confirmed")
    links.deliver(event)
    subject = uuid.UUID(str(event.payload["subject_id"]))
    (row,) = links.stack.fetch(
        "SELECT finding_state_id, occurred_at_exact FROM loop.finding_state WHERE subject_id = $1",
        subject,
    )
    exact: datetime = row["occurred_at_exact"]
    shown = links.notice(who, event)["observation"]
    assert shown["day"] == exact.astimezone(BOGOTA).date().isoformat()
    # Mañana a las 00:30 en la planta: con una ventana de ocho horas, empezó hoy a las 19:00.
    midnight = exact.astimezone(BOGOTA).replace(hour=0, minute=30) + timedelta(days=1)
    _starts(links, subject, midnight)
    links.stack.occupancy(row["finding_state_id"], False)
    plain = links.notice(who, event)["observation"]["day"]
    links.stack.occupancy(row["finding_state_id"], True, 480)
    windowed = links.notice(who, event)["observation"]["day"]
    assert datetime.fromisoformat(plain) - datetime.fromisoformat(windowed) == timedelta(days=1)


def test_m_una_por_aviso_a_page_is_resolved_with_one_read(links: Links) -> None:
    authz = links.stack.world.stack.authz
    organization = links.a.organization_id
    user = authz.add_user(organization)
    authz.assign(organization, user, Role.COORDINATOR_SST)
    subject = links.finding()
    for name in ("finding_confirmed", "action_assigned", "finding_closed", "finding_overdue"):
        for _ in range(3):
            links.deliver(links.publish(name, _payload(name, subject)))
    who = authz.open_session(organization, user), None
    links.database.reads = 0
    response = links.stack.get(who, "/notifications?limit=50")
    items = response.json()["items"]
    assert len(items) == 12
    assert {item["deep_link_ref"]["id"] for item in items} == {
        str(links.stack.finding_state_id(subject))
    }
    # Si alguna zona cuenta ya desde una fecha (A-152), la lista, sus observaciones y sus zonas:
    # cuatro lecturas, sean cuantos sean los avisos.
    assert links.database.reads == 4


def _signed_by(links: Links, user: uuid.UUID) -> str:
    """Un registro del expediente firmado por ``user``; devuelve su ``record_id``."""
    world, place = links.stack.world, links.a
    context = unit_context(place.organization_id, ActorUnit.U04, actor_id=user)
    content = world.classification_content(links.finding())
    receipt: list[Any] = []

    async def run() -> None:
        async with world.stack.primary.database.transaction(context) as transaction:
            receipt.append(
                await world.stack.primary.writer.write(
                    context,
                    "classification",
                    content,
                    scope=world.scope(place),
                    transaction=transaction,
                )
            )

    links.stack.run(run())
    return str(receipt[0].record_id)


def _asked(links: Links, who: Any) -> set[str]:
    """Los avisos que cuenta la campana del coordinador."""
    response = links.stack.get(who, "/notifications?limit=200&status=unread&asks=true")
    assert response.status_code == 200, response.text
    return {item["notification_id"] for item in response.json()["items"]}


def test_m_lo_propio_what_the_person_did_asks_them_for_nothing(links: Links) -> None:
    authz = links.stack.world.stack.authz
    organization = links.a.organization_id
    people = [authz.add_user(organization) for _ in range(2)]
    for person in people:
        authz.assign(organization, person, Role.COORDINATOR_SST)
    record_id = _signed_by(links, people[0])
    subject = links.finding()
    for name in ("action_assigned", "finding_reopened"):
        event = links.publish(name, {**_payload(name, subject), "record_id": record_id})
        links.deliver(event)
        who, mine = _seen(links, organization, people[0], event)
        assert (mine["own"], mine["asks"]) == (True, False)
        assert mine["notification_id"] not in _asked(links, who)
        # Para quien no lo hizo, sigue igual.
        who, other = _seen(links, organization, people[1], event)
        assert (other["own"], other["asks"]) == (False, True)
        assert other["notification_id"] in _asked(links, who)
    # m_sin_registro: si no se sabe quién lo hizo, es ajeno.
    event = links.publish("action_assigned", _payload("action_assigned", subject))
    links.deliver(event)
    who, unknown = _seen(links, organization, people[0], event)
    assert (unknown["own"], unknown["asks"]) == (False, True)
    assert unknown["notification_id"] in _asked(links, who)
    # m_carga_mala: un ``record_id`` que no es un identificador tampoco tumba la lista.
    payload = {**_payload("action_assigned", subject), "record_id": "no-es-un-registro"}
    event = links.publish("action_assigned", payload)
    links.deliver(event)
    who, broken = _seen(links, organization, people[0], event)
    assert (broken["own"], broken["asks"]) == (False, True)
    assert broken["notification_id"] in _asked(links, who)
    # m_inmediato_propio: lo inmediato no se aparta aunque lo haya hecho él (BR-LAZ-126).
    payload = {**_payload("finding_unclosable", subject), "record_id": record_id}
    event = links.publish("finding_unclosable", payload)
    links.deliver(event)
    who, urgent = _seen(links, organization, people[0], event)
    assert urgent["urgency"] == "immediate"
    assert (urgent["own"], urgent["asks"]) == (False, True)
    assert urgent["notification_id"] in _asked(links, who)


def test_m_hora_del_aviso_a_notice_tells_when_it_happened_not_when_it_arrived(
    links: Links,
) -> None:
    place = links.stack.world.organization()
    links.stack.declare_standard(place)
    who = links.stack.member(place)
    subject = links.finding(place)
    event = links.stack.world.outbox_event(subject)
    links.deliver(event)
    started = links.stack.world.stack.now().replace(minute=23, second=17, microsecond=0)
    started -= timedelta(hours=9)
    _starts(links, subject.subject_id, started)
    fact = links.notice(who, event)["fact"]
    assert datetime.fromisoformat(fact["at"]) == started
    assert fact["window_minutes"] is None
    assert fact["day"] == started.astimezone(BOGOTA).date().isoformat()
    assert fact["timezone"] == "America/Bogota"
    assert fact["zone_label"] == "Zona sintética"
    assert fact["zone_id"] == str(place.zone_id)
    assert fact["situation_es"] == STANDARD_TITLE


def test_m_minuto_exacto_a_single_occupancy_zone_only_tells_its_window(links: Links) -> None:
    """Ni la hora del hecho ni la de llegada del aviso, que el nodo manda a los segundos."""
    who = links.stack.member(links.a)
    subject = links.finding()
    event = links.stack.world.outbox_event(subject)
    links.deliver(event)
    started = links.stack.world.stack.now().replace(minute=23, second=17)
    _starts(links, subject.subject_id, started)
    (stored,) = links.stack.fetch(
        "SELECT DISTINCT created_at FROM notifications.notification WHERE source_event_id = $1",
        event.event_id,
    )
    links.stack.occupancy(links.stack.finding_state_id(subject), True, 60)
    notice = links.notice(who, event)
    hour = started.replace(minute=0, second=0, microsecond=0)
    assert datetime.fromisoformat(notice["fact"]["at"]) == hour
    assert notice["fact"]["window_minutes"] == 60
    arrived: datetime = stored["created_at"]
    assert datetime.fromisoformat(notice["created_at"]) == arrived.replace(
        minute=0, second=0, microsecond=0
    )


def test_m_zona_unipersonal_hoy_an_arrival_not_resolved_yet_follows_its_zone(links: Links) -> None:
    """Todavía no está en la proyección: manda el catálogo de la zona."""
    place = links.stack.world.organization()
    who = links.stack.member(place)
    event = links.stack.world.outbox_event(links.stack.world.ingest_finding(place))
    links.deliver(event)
    (stored,) = links.stack.fetch(
        "SELECT DISTINCT created_at FROM notifications.notification WHERE source_event_id = $1",
        event.event_id,
    )
    arrived: datetime = stored["created_at"]
    for single, shown in (
        (False, arrived.replace(microsecond=arrived.microsecond // 1000 * 1000)),
        (True, arrived.replace(minute=0, second=0, microsecond=0)),
    ):
        links.stack.world.set_single_occupancy(place, single, 60)
        notice = links.notice(who, event)
        assert datetime.fromisoformat(notice["created_at"]) == shown
        assert (notice["fact"]["at"], notice["fact"]["day"]) == (None, None)


def test_the_notices_survive_without_the_names_of_their_zones(
    links: Links, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = links.stack.member(links.a)
    event = _event(links, "finding_confirmed")
    links.deliver(event)
    with monkeypatch.context() as broken:
        broken.setattr(facts, "_PLACES", text("SELECT 1 / 0"))
        assert links.notice(who, event)["fact"]["zone_label"] is None
    assert links.notice(who, event)["fact"]["zone_label"] == "Zona sintética"
