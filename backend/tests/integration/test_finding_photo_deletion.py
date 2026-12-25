"""El borrado diario de las fotos del hallazgo (R-3, A-148) contra PostgreSQL y por HTTP.

Casos reales del lazo, ingeridos y respondidos por sus servicios; fotos sintéticas recibidas hace
400 días, así que lo que decide es la respuesta. El borrado corre como ``vigia_app`` con su propio
reloj simulado. La cuenta de los años, con reloj fijo, está en ``test_photo_keeping_rule``.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import Iterator, Mapping
from typing import Any, Final

import pytest
from sqlalchemy import text

from tests.dispatch_support import metric_points, metrics_with_reader
from tests.fleet_alarm_support import blocked_or_done, system
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_finding_photo_read import Photo, _episode, _node_record, _ok, _seed
from tests.laz_support import IngestedSubject, LoopOrganization
from tests.loop_classification_support import REASON, Who
from tests.loop_detail_support import DetailStack, detail_stack
from vigia_platform.fleet.adapters.postgres.episode_photo_queries import (
    DeletedPhoto,
    PostgresEpisodePhotoQueries,
    ScannedPhoto,
)
from vigia_platform.fleet.application.episode_photo_purge import EpisodePhotoPurger, FindingsReport
from vigia_platform.fleet.application.finding_photos import ExportPhotos, FindingPhotoKey
from vigia_platform.ledger.application.audit_writer import AuditWriter
from vigia_platform.shared.clock import SimulatedClock
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability.metrics import MetricName
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

DAY: Final = dt.timedelta(days=1)
OLD: Final = 400 * DAY
FALSE_ALARM: Final = "false_positive"
CONFIRMED: Final = "confirmed"
REINFORCED: Final = (
    "Se revisaron otra vez las fotos con mantenimiento: la máquina seguía en marcha durante la"
    " limpieza y la puerta estaba abierta."
)


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[DetailStack]:
    with detail_stack(postgres_endpoint, "finding_photo_deletion") as built:
        built.declare_standard(built.world.a)
        yield built


@pytest.fixture
def organization(stack: DetailStack) -> LoopOrganization:
    """Una organización por prueba: el borrado recorre la organización entera."""
    own = stack.world.organization()
    stack.declare_standard(own)
    return own


def _photo(stack: DetailStack, subject: IngestedSubject, *, index: int = 0) -> Photo:
    return _seed(
        stack,
        subject.organization,
        record_id=_node_record(subject),
        episode_id=_episode(subject),
        photo_index=index,
        received_at=stack.world.stack.now() - OLD,
    )


def _purger(stack: DetailStack, at: dt.datetime, **options: Any) -> EpisodePhotoPurger:
    clock = SimulatedClock(at)
    database = stack.world.stack.primary.database
    audit = AuditWriter(database=database, clock=clock, provider_organization_id=uuid.uuid4())

    async def rest(_seconds: float) -> None:
        return None

    return EpisodePhotoPurger(
        database=database, clock=clock, audit=audit, **{"sleep": rest, **options}
    )


def _purge(
    stack: DetailStack, organization: LoopOrganization, after: dt.timedelta, **options: Any
) -> FindingsReport:
    purger = _purger(stack, stack.world.stack.now() + after, **options)
    report: FindingsReport = stack.run(purger.purge_findings(system(organization.organization_id)))
    return report


def _alive(stack: DetailStack, organization: LoopOrganization) -> set[uuid.UUID]:
    rows = stack.fetch(
        "SELECT photo_id FROM fleet.episode_photo WHERE organization_id = $1",
        organization.organization_id,
    )
    return {uuid.UUID(str(row["photo_id"])) for row in rows}


def _entries(stack: DetailStack, organization: LoopOrganization) -> list[Mapping[str, Any]]:
    return [
        dict(row)
        for row in stack.fetch(
            "SELECT operation, outcome, actor_kind, scope_plant_id, scope_zone_id, resource_kind,"
            " resource_id, filters, result_count FROM shared.audit_entry"
            " WHERE organization_id = $1 AND operation LIKE 'finding_photos_%'"
            " ORDER BY chain_sequence",
            organization.organization_id,
        )
    ]


def _answer(
    stack: DetailStack, subject: IngestedSubject, outcome: str, *, again: bool = False
) -> None:
    who = stack.member(subject.organization)
    category = "real_coexistence" if outcome == CONFIRMED else "reflection_or_glare"
    text = REINFORCED if again else REASON
    response = stack.classify(who, subject, outcome, category, text, reinforced=again)
    assert response.status_code in (200, 201), response.text


def test_thirty_days_after_a_false_alarm_its_photos_go_and_the_rest_stay(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    discarded, waiting = stack.received(organization), stack.received(organization)
    gone = {_photo(stack, discarded, index=i).photo_id for i in range(3)}
    kept = _photo(stack, waiting).photo_id
    _answer(stack, discarded, FALSE_ALARM)
    metrics, reader = metrics_with_reader()
    assert _purge(stack, organization, 29 * DAY, metrics=metrics) == FindingsReport()
    assert _alive(stack, organization) == gone | {kept}
    report = _purge(stack, organization, 32 * DAY, metrics=metrics)
    assert (set(report.deleted), report.unknown, report.finished) == (gone, 0, True)
    assert _alive(stack, organization) == {kept}
    assert metric_points(reader, MetricName.EPISODE_PHOTOS_PURGED_TOTAL) == [
        ({"cause": "kept_long_enough", "zone_mode": "productive"}, 3.0)
    ]
    # La constancia: del caso, cuántas y por qué plazo. Nada de horas, cámaras ni personas.
    (entry,) = _entries(stack, organization)
    assert entry == {
        "operation": "finding_photos_deleted",
        "outcome": "success",
        "actor_kind": "system",
        "scope_plant_id": organization.plant_id,
        "scope_zone_id": organization.zone_id,
        "resource_kind": "finding",
        "resource_id": stack.finding_state_id(discarded),
        "filters": entry["filters"],
        "result_count": 3,
    }
    assert json.loads(entry["filters"]) == {"rule": "not_confirmed"}
    # Repetida, ni borra ni anota.
    assert _purge(stack, organization, 33 * DAY) == FindingsReport()
    assert len(_entries(stack, organization)) == 1


def test_confirming_again_saves_them(stack: DetailStack, organization: LoopOrganization) -> None:
    subject = stack.received(organization)
    photo = _photo(stack, subject)
    _answer(stack, subject, FALSE_ALARM)
    stack.tick(5)
    _answer(stack, subject, CONFIRMED, again=True)
    assert _purge(stack, organization, 60 * DAY) == FindingsReport()
    assert _alive(stack, organization) == {photo.photo_id}


def test_without_its_case_a_photo_stays_and_the_run_says_so(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    orphan = _seed(
        stack,
        organization,
        record_id=uuid.uuid4(),
        episode_id=uuid.uuid4(),
        received_at=stack.world.stack.now() - 20 * OLD,
    )
    assert _purge(stack, organization, DAY) == FindingsReport(unknown=1)
    assert _alive(stack, organization) == {orphan.photo_id}
    (entry,) = _entries(stack, organization)
    assert (entry["operation"], entry["result_count"], entry["resource_id"]) == (
        "finding_photos_kept",
        1,
        None,
    )


@pytest.mark.parametrize("state", ["rebuilding", "diverged"])
def test_while_the_cases_of_the_plant_are_in_doubt_nothing_is_deleted(
    stack: DetailStack, organization: LoopOrganization, state: str
) -> None:
    subject = stack.received(organization)
    photo = _photo(stack, subject)
    _answer(stack, subject, FALSE_ALARM)
    checkpoint = "UPDATE loop.loop_projection_checkpoint SET state = $2 WHERE plant_id = $1"
    stack.world.stack.execute(checkpoint, organization.plant_id, state)
    held = _purge(stack, organization, 60 * DAY)
    assert (held.deleted, held.held) == ((), 1)
    assert _alive(stack, organization) == {photo.photo_id}
    (entry,) = _entries(stack, organization)
    assert (entry["operation"], entry["result_count"], json.loads(entry["filters"])) == (
        "finding_photos_kept",
        1,
        {"reason": "plant_cases_in_doubt"},
    )
    stack.world.stack.execute(checkpoint, organization.plant_id, "healthy")
    assert _purge(stack, organization, 60 * DAY).deleted == (photo.photo_id,)


def test_small_batches_rest_between_them_and_leave_the_rest_for_tomorrow(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    subjects = [stack.received(organization) for _ in range(3)]
    photos = {_photo(stack, s, index=i).photo_id for s in subjects for i in range(2)}
    for subject in subjects:
        _answer(stack, subject, FALSE_ALARM)
    rests: list[float] = []

    async def rest(seconds: float) -> None:
        rests.append(seconds)

    sizes = {"scan_size": 4, "findings_batch_size": 2, "pause_s": 0.25, "sleep": rest}
    # Sin tiempo no empieza: todo queda para mañana y lo dice.
    stopped = _purge(stack, organization, 40 * DAY, budget_s=-1.0, **sizes)
    assert (stopped.deleted, stopped.finished, rests) == ((), False, [])
    report = _purge(stack, organization, 40 * DAY, **sizes)
    assert (set(report.deleted), report.finished) == (photos, True)
    assert rests == [0.25] * 4  # dos lotes, el tramo siguiente y el lote que quedaba
    assert _alive(stack, organization) == set()


def test_each_organization_only_loses_its_own(stack: DetailStack) -> None:
    own, other = stack.world.organization(), stack.world.organization()
    photos = {}
    for organization in (own, other):
        stack.declare_standard(organization)
        subject = stack.received(organization)
        photos[organization.organization_id] = _photo(stack, subject).photo_id
        _answer(stack, subject, FALSE_ALARM)
    assert _purge(stack, own, 40 * DAY).deleted == (photos[own.organization_id],)
    assert _alive(stack, other) == {photos[other.organization_id]}


def test_the_exported_file_follows_the_same_rule(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    """El expediente declara vencida la foto justo cuando deja de enseñarse y de guardarse."""
    subject = stack.received(organization)
    photo = _photo(stack, subject)
    _answer(stack, subject, FALSE_ALARM)
    exported = ExportPhotos(stack.world.stack.primary.database)
    key = FindingPhotoKey(_node_record(subject), _episode(subject), 0)

    def expired(after: dt.timedelta) -> bool:
        found = stack.run(
            exported.declared(
                system(organization.organization_id),
                plant_id=organization.plant_id,
                zone_id=organization.zone_id,
                keys=[key],
                at=stack.world.stack.now() + after,
            )
        )
        ((only,),) = found.values()
        assert only.photo_id == photo.photo_id
        return bool(only.expired)

    assert (expired(29 * DAY), expired(32 * DAY)) == (False, True)


class HeldScan(PostgresEpisodePhotoQueries):
    """Las sentencias reales, con una pausa entre ver que vencieron y borrarlas."""

    def __init__(self, database: Any) -> None:
        super().__init__(database)
        self.reached, self.release = asyncio.Event(), asyncio.Event()

    async def delete_due(
        self, transaction: Transaction, now: dt.datetime, photos: Any
    ) -> tuple[DeletedPhoto, ...]:
        self.reached.set()
        await asyncio.wait_for(self.release.wait(), timeout=60)
        return await super().delete_due(transaction, now, photos)

    async def scan_findings(
        self, transaction: Transaction, now: dt.datetime, **options: Any
    ) -> tuple[ScannedPhoto, ...]:
        return await super().scan_findings(transaction, now, **options)


def test_an_answer_that_changes_while_it_runs_saves_the_photo(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    """El borrado ya vio la foto vencida; antes de borrarla, alguien la confirma."""
    subject = stack.received(organization)
    photo = _photo(stack, subject)
    _answer(stack, subject, FALSE_ALARM)
    stack.tick(5)
    queries = HeldScan(stack.world.stack.primary.database)
    purger = _purger(stack, stack.world.stack.now() + 40 * DAY, queries=queries)

    async def first() -> asyncio.Task[FindingsReport]:
        task = asyncio.create_task(purger.purge_findings(system(organization.organization_id)))
        await asyncio.wait_for(queries.reached.wait(), timeout=60)
        return task

    running = stack.run(first())
    _answer(stack, subject, CONFIRMED, again=True)

    async def finish() -> FindingsReport:
        queries.release.set()
        return await asyncio.wait_for(running, timeout=60)

    assert stack.run(finish()) == FindingsReport()
    assert _alive(stack, organization) == {photo.photo_id}


def test_the_deletion_waits_for_an_answer_in_flight(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    """La respuesta tiene el candado de su planta y aún no confirma: el borrado espera y decide con
    ella, no con lo que había."""
    subject = stack.received(organization)
    photo = _photo(stack, subject)
    _answer(stack, subject, FALSE_ALARM)
    context = system(organization.organization_id)
    database = stack.world.stack.primary.database

    async def scenario() -> tuple[bool, FindingsReport]:
        async with database.transaction(context) as writer:
            await writer.execute(
                text(
                    "SELECT 1 FROM loop.loop_projection_checkpoint WHERE plant_id = :plant"
                    " FOR UPDATE"
                ),
                {"plant": organization.plant_id},
            )
            await writer.execute(
                text(
                    "UPDATE loop.finding_state SET lifecycle_state = 'open'"
                    " WHERE finding_state_id = :case"
                ),
                {"case": stack_case},
            )
            purger = _purger(stack, stack.world.stack.now() + 40 * DAY)
            task = asyncio.create_task(purger.purge_findings(context))
            await blocked_or_done(stack.world.stack.authz.sessions.admin, task)
            waited = not task.done()
        return waited, await asyncio.wait_for(task, timeout=60)

    stack_case = stack.finding_state_id(subject)
    waited, report = stack.run(scenario())
    assert waited
    assert report == FindingsReport()
    assert _alive(stack, organization) == {photo.photo_id}


def test_the_screen_says_until_when_and_that_they_were_deleted(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    who: Who = stack.member(organization)
    subject = stack.received(organization)
    photo = _photo(stack, subject)
    case = stack.finding_state_id(subject)

    def shown() -> tuple[Any, Any, Any]:
        body = _ok(stack.detail(who, case))
        photos = [p for record in body["records"] for p in record["photos"]]
        first = photos[0] if photos else {"kept_until": None, "kept_rule": None}
        return first["kept_until"], first["kept_rule"], body["photos_gone"]

    local = (photo.received_at - dt.timedelta(hours=5)).date()
    until, rule, gone = shown()
    assert (rule, gone) == ("unanswered", None)
    assert until == local.replace(year=local.year + 5).isoformat()
    _answer(stack, subject, FALSE_ALARM)
    until, rule, gone = shown()
    today = (stack.world.stack.now() - dt.timedelta(hours=5)).date()
    assert (until, rule, gone) == ((today + 30 * DAY).isoformat(), "not_confirmed", None)
    # m_borrada_hoy: cumplido el plazo ya no se enseña, y hasta que el borrado del día pase y deje
    # su constancia dice «se borrarán», sin fecha: nunca «se borraron hoy».
    stack.tick(40 * 86_400)
    who = stack.member(organization)
    until, _rule, gone = shown()
    assert (until, gone) == (None, {"deleted": 0, "deleted_at": None, "due": 1})
    image = f"/loop/findings/{case}/photos/{photo.photo_id}/image"
    assert stack.get(who, image).status_code == 404
    assert _alive(stack, organization) == {photo.photo_id}
    assert _purge(stack, organization, DAY).deleted == (photo.photo_id,)
    (stamp,) = stack.fetch(
        "SELECT occurred_at FROM shared.audit_entry WHERE resource_id = $1"
        " AND operation = 'finding_photos_deleted'",
        case,
    )
    until, _rule, gone = shown()
    # La fecha es la de la constancia, y no cambia con los días.
    assert (until, gone) == (
        None,
        {"deleted": 1, "deleted_at": format_timestamp(stamp["occurred_at"]), "due": 0},
    )
    stack.tick(3 * 86_400)
    who = stack.member(organization)
    assert shown()[2] == gone


def test_the_encrypted_patches_of_a_deleted_finding_photo_go_with_it(
    stack: DetailStack, organization: LoopOrganization
) -> None:
    """Contrato v1.8.0: el borrado del paso 3 se lleva también los trozos cifrados (cascada)."""
    discarded = stack.received(organization)
    photo = _photo(stack, discarded).photo_id
    stack.fetch(
        "INSERT INTO fleet.episode_photo_reversal (organization_id, photo_id, plant_id, frame_at,"
        " received_at, patch_count, patches, patches_sha256)"
        " SELECT organization_id, photo_id, plant_id, COALESCE(frame_at, received_at),"
        " received_at, 1, $2, encode(sha256($2), 'hex') FROM fleet.episode_photo"
        " WHERE photo_id = $1 RETURNING photo_id",
        photo,
        b'[{"region":{}}]',
    )

    def patches() -> set[uuid.UUID]:
        rows = stack.fetch(
            "SELECT photo_id FROM fleet.episode_photo_reversal WHERE organization_id = $1",
            organization.organization_id,
        )
        return {uuid.UUID(str(row["photo_id"])) for row in rows}

    assert patches() == {photo}
    _answer(stack, discarded, FALSE_ALARM)
    report = _purge(stack, organization, 32 * DAY)
    assert photo in report.deleted
    assert photo not in _alive(stack, organization)
    assert patches() == set()
