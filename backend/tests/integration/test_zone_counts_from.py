"""«Cuenta desde» por zona (A-152): lo del ensayo, lista por lista, en la medianoche de la planta.

Sobre PostgreSQL 16 real como ``vigia_app``, con los servicios reales y un reloj simulado. Una misma
planta (``America/Bogota``) con dos zonas: ``dated``, que cuenta desde el 1 de enero de 2027, y
``plain``, sin fecha. En cada una, un caso por estado a las **23:59** del 31 de diciembre y otro a
las **00:00** del 1 de enero; el de antes llegó treinta segundos después de pasar.

- **La víspera** (un segundo antes de la medianoche local) cada lectura da exactamente lo mismo que
  sin fecha.
- **En el instante exacto** desaparecen los casos del ensayo de ``dated``, y solo esos.
- El Historial los tiene todos, también los abiertos y los que nadie respondió.
- **Ante la duda, cuenta**: el que dice ser de la víspera y llega cuando la zona ya cuenta (el reloj
  del nodo va atrasado) está en Pendientes; el de una ventana que cruza la medianoche, también.
- La columna: ``vigia_app`` la escribe, sin más permiso sobre la zona; la de otra organización, no.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import pytest
from asyncpg.exceptions import CheckViolationError
from sqlalchemy import text

from tests.counts_from_support import arrived, reads
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import LoopOrganization, LoopWorld, loop_world
from tests.loop_db import (
    LoopScope,
    Statement,
    corrective_action,
    finding_state,
    insert,
    interim_control,
    review_queue_item,
)
from vigia_platform.accreditation.trial import NO_CUT, period_cut
from vigia_platform.loop.adapters.postgres.inbox_query import InboxFilters
from vigia_platform.loop.adapters.postgres.review_queue_repository import ReviewQueueRepository
from vigia_platform.loop.application.deadlines import DeadlineEvaluator, OverdueService
from vigia_platform.loop.application.history import ClosedFindingsService
from vigia_platform.loop.application.inbox import InboxService
from vigia_platform.loop.application.pending import PendingService
from vigia_platform.loop.application.solutions import SolutionService
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.observability.worker import _FINDINGS
from vigia_platform.shared.clock import SimulatedClock
from vigia_platform.shared.trial import trial_before

pytestmark = pytest.mark.integration

COUNTS_FROM: Final = date(2027, 1, 1)
START: Final = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)
"""La medianoche del 1 de enero en Bogotá."""
SECOND: Final = timedelta(seconds=1)
HALF: Final = timedelta(seconds=30)
MINUTE: Final = timedelta(minutes=1)
DAY: Final = timedelta(days=1)
LATER: Final = START + 40 * DAY
BEFORE, AT = START - MINUTE, START
ACTIVE: Final = (
    "received",
    "in_review",
    "open",
    "action_assigned",
    "overdue",
    "unclosable",
    "suspended_by_reclassification",
)
FINISHED: Final = ("closed", "discarded", "controlled_risk")
OPEN_ACTIONS: Final = ("action_assigned", "overdue")

type Case = tuple[str, str, datetime]
"""``(zona, estado, hora del hecho)``: así se nombra cada caso sembrado."""


def _with(statement: Statement, table: str, **columns: Any) -> Statement:
    """La misma fila con otras columnas."""
    sql, values = statement
    names = sql[sql.index("(") + 1 : sql.index(")")].split(", ")
    return insert(table, {**dict(zip(names, values, strict=True)), **columns})


@dataclass
class Scene:
    world: LoopWorld
    organization: LoopOrganization
    zones: dict[str, uuid.UUID]
    cases: dict[uuid.UUID, Case]
    """Por ``finding_state_id``."""
    subjects: dict[uuid.UUID, Case]
    database: Any

    def run(self, awaitable: Awaitable[Any]) -> Any:
        return self.world.stack.run(awaitable)

    def counts_from(self, day: date | None) -> None:
        self.world.stack.execute(
            "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1", self.zones["dated"], day
        )

    def inside(self, read: Callable[[Any], Awaitable[Any]]) -> Any:
        """``read`` en una transacción de ``vigia_app`` con el contexto de la organización."""

        async def run() -> Any:
            context = self.world.event_context(self.organization)
            async with self.database.transaction(context) as transaction:
                return await read(transaction)

        return self.run(run())

    def row_of(self, case: Case) -> uuid.UUID:
        return next(row for row, found in self.cases.items() if found == case)


def _seed(world: LoopWorld) -> Scene:
    organization = world.organization()
    world.stack.execute(
        "UPDATE identity.plant SET timezone = 'America/Bogota' WHERE plant_id = $1",
        organization.plant_id,
    )
    user = world.stack.authz.add_user(organization.organization_id)
    zones = {"dated": organization.zone_id, "plain": uuid.uuid4()}
    world.stack.execute(
        "INSERT INTO identity.zone (zone_id, organization_id, plant_id, code, name, created_at,"
        " created_by) VALUES ($1, $2, $3, 'ZN-SIN-FECHA', 'Zona sintética', $4, $5)",
        zones["plain"],
        organization.organization_id,
        organization.plant_id,
        world.stack.now(),
        world.stack.authz.operator_id,
    )
    cases: dict[uuid.UUID, Case] = {}
    subjects: dict[uuid.UUID, Case] = {}
    arrivals: list[tuple[uuid.UUID, datetime]] = []

    def add(statement: Statement, table: str, **columns: Any) -> None:
        sql, values = _with(statement, table, **columns)
        world.stack.execute(sql, *values)

    for name, zone_id in zones.items():
        for gate in ("mounting", "usage"):
            world.stack.execute(
                "INSERT INTO catalog.gate_state_history (organization_id, plant_id, zone_id, gate,"
                " status, effective_from, decided_by, reason_es, ledger_record_id, record_id)"
                " SELECT $1, $2, $3, $4, 'approved', $5, $6, NULL, $7, $8 WHERE NOT EXISTS ("
                "SELECT 1 FROM catalog.gate_state_history WHERE zone_id = $3 AND gate = $4"
                " AND status = 'approved' AND effective_until IS NULL)",
                organization.organization_id,
                organization.plant_id,
                zone_id,
                gate,
                world.stack.now(),
                world.stack.authz.operator_id,
                uuid.uuid4(),
                uuid.uuid4(),
            )
        for moment in (BEFORE, AT):
            received = moment + HALF
            for state in (*ACTIVE, *FINISHED):
                scope = LoopScope(
                    organization.organization_id,
                    organization.plant_id,
                    zone_id,
                    organization.site.node_id,
                    user,
                    uuid.uuid4(),
                )
                subject, row = uuid.uuid4(), uuid.uuid4()
                anchor = uuid.uuid4()
                arrivals.append((anchor, received))
                columns: dict[str, Any] = {
                    "subject_id": subject,
                    "anchor_record_id": anchor,
                    "projection_updated_at": received,
                }
                if state == "in_review":
                    columns["subject_kind"] = "detection"
                    add(
                        review_queue_item(scope, moment),
                        "review_queue_item",
                        detection_id=subject,
                        received_at=received,
                        review_due_at=received + DAY,
                    )
                if state in OPEN_ACTIONS:
                    due = received + DAY
                    columns |= {
                        "due_at": due,
                        "current_action_id": scope.action_id,
                        "current_action_type": "engineering",
                        "assignee_user_id": user,
                    }
                    if state == "overdue":
                        columns["overdue_since"] = due
                    action = corrective_action(scope, received, action_id=scope.action_id)
                    add(action, "corrective_action", subject_id=subject, due_at=due)
                    control = interim_control(scope, received)
                    add(control, "interim_control", subject_id=subject, review_due_at=due)
                if state == "closed":
                    # La de antes se cerró ya en enero.
                    columns["closed_at"] = START + timedelta(hours=1)
                built = finding_state(scope, moment, state=state, finding_state_id=row)
                add(built, "finding_state", **columns)
                cases[row] = subjects[subject] = (name, state, moment)
    arrived(world.stack.execute, organization.organization_id, arrivals)
    return Scene(world, organization, zones, cases, subjects, world.stack.database())


@pytest.fixture(scope="module")
def scene(postgres_endpoint: PostgresEndpoint) -> Iterator[Scene]:
    with loop_world(postgres_endpoint, "zone_counts_from") as world:
        built = _seed(world)
        try:
            yield built
        finally:
            world.stack.run(built.database.dispose())


@pytest.fixture(autouse=True)
def _no_date(scene: Scene) -> Iterator[None]:
    yield
    scene.counts_from(None)


# --- cada lectura, por los casos que enseña ------------------------------------------------------


def _service(kind: Any, scene: Scene, now: datetime, **more: Any) -> Any:
    return kind(
        database=scene.database,
        authorizer=scene.world.stack.authz.authorizer,
        clock=SimulatedClock(now),
        **more,
    )


def _inbox(scene: Scene, now: datetime, *, pending_only: bool = False) -> set[Case]:
    service = _service(InboxService, scene, now)
    context = scene.world.context(scene.organization)
    page = scene.run(service.page(context, pending_only=pending_only))
    assert page.partitions == () and not any(item.trial for item in page.items)
    assert all(item.pending for item in page.items)
    return {scene.cases[item.finding_state_id] for item in page.items}


def _pending(scene: Scene, now: datetime) -> set[tuple[str, str, int]]:
    """Por zona y grupo, cuántas; con las revisiones atrasadas y de qué zona es la primera."""
    service = _service(PendingService, scene, now)
    work = scene.run(service.read(scene.world.context(scene.organization)))
    names = {zone: name for name, zone in scene.zones.items()}
    groups = ("to_review", "doubtful", "without_action", "in_progress", "overdue")
    found = {
        (names[zone.zone_id], group, getattr(zone, group))
        for zone in work.zones
        for group in groups
    }
    first = scene.cases[work.first_to_review.finding_state_id]
    assert sum(getattr(zone, g) for zone in work.zones for g in groups) == work.total
    return found | {
        ("todas", "late_reviews", work.late_reviews),
        ("la primera", "antes" if first[2] == BEFORE else "después", 1),
    }


def _review_queue(scene: Scene, now: datetime) -> set[Case]:
    repository = ReviewQueueRepository(scene.database)
    items = scene.inside(
        lambda transaction: repository.pending_page(
            transaction,
            organization_id=scene.organization.organization_id,
            organization_wide=True,
            plant_ids=(),
            zone_ids=(),
            after=None,
            limit=200,
            now=now,
        )
    )
    return {scene.subjects[item.detection_id] for item in items}


def _reminders(scene: Scene, now: datetime) -> set[Case]:
    """Los elementos vencidos de la cola a los que tocaría recordar."""
    repository = ReviewQueueRepository(scene.database)
    items = scene.inside(
        lambda transaction: repository.due_candidates(
            transaction,
            organization_id=scene.organization.organization_id,
            now=now,
            after=None,
            limit=200,
        )
    )
    return {scene.subjects[item.detection_id] for item in items}


def _deadlines(scene: Scene, now: datetime) -> set[Case]:
    """Las acciones que la tarea de plazos declararía vencidas."""
    evaluator = DeadlineEvaluator(
        writer=scene.world.stack.primary.writer,
        clock=SimulatedClock(now),
        configuration=PostgresLoopConfigurationRepository(scene.database),
    )
    organization_id = scene.organization.organization_id
    items = scene.inside(lambda tx: evaluator._pending(tx, organization_id, now))
    return {scene.cases[item.finding.finding_state_id] for item in items}


def _solutions(scene: Scene, now: datetime) -> set[Case]:
    service = _service(SolutionService, scene, now)
    context = scene.world.context(scene.organization)
    return {
        scene.cases[item.finding_state_id]
        for zone in scene.zones.values()
        for item in scene.run(service.of_zone(context, zone)).items
    }


def _overdue(scene: Scene, now: datetime) -> set[Any]:
    """El panel de vencidos: sus filas, su recuento por zona y sus revisiones atrasadas."""
    configuration = PostgresLoopConfigurationRepository(scene.database)
    service = _service(OverdueService, scene, now, configuration=configuration)
    context = scene.world.context(scene.organization)
    page = scene.run(service.page(context, scene.organization.plant_id))
    names = {zone: name for name, zone in scene.zones.items()}
    return (
        {scene.cases[item.finding_state_id] for item in page.items}
        | {("zona", names[zone.zone_id], zone.overdue_count) for zone in page.zones}
        | {("revisiones", page.late_reviews)}
    )


def _worker_gauges(scene: Scene, now: datetime) -> set[tuple[str, int]]:
    organization_id = scene.organization.organization_id

    async def read(transaction: Any) -> Any:
        found = await transaction.execute(
            _FINDINGS, {"organization_id": organization_id, "now": now}
        )
        return next(row for row in found.all() if row.plant_id == scene.organization.plant_id)

    row = scene.inside(read)
    return {("sin clasificar", row.unclassified), ("vencidas", row.overdue)}


def _finished(scene: Scene, now: datetime) -> set[Case]:
    context = scene.world.context(scene.organization)
    page = scene.run(_service(ClosedFindingsService, scene, now).page(context, limit=200))
    assert not any(item.trial for item in page.items)
    return {scene.cases[item.finding_state_id] for item in page.items}


def _finished_totals(scene: Scene, now: datetime) -> set[tuple[Any, ...]]:
    context = scene.world.context(scene.organization)
    names = {zone: name for name, zone in scene.zones.items()}
    summary = scene.run(_service(ClosedFindingsService, scene, now).summary(context))
    return {
        (names[day.zone_id], day.day.isoformat(), day.count) for day in summary.controlled_days
    } | {
        (names[zone.zone_id], zone.closed, zone.discarded, zone.controlled_risk)
        for zone in summary.zones
    }


LISTS: Final[dict[str, tuple[Callable[[Scene, datetime], set[Any]], tuple[str, ...]]]] = {
    "bandeja": (_inbox, ACTIVE),
    "bandeja de pendientes": (lambda s, now: _inbox(s, now, pending_only=True), ACTIVE),
    "cola de revisión": (_review_queue, ("in_review",)),
    "recordatorios": (_reminders, ("in_review",)),
    "plazos": (_deadlines, OPEN_ACTIONS),
    "soluciones": (_solutions, OPEN_ACTIONS),
    "historial": (_finished, FINISHED),
}
"""Cada lista de casos con los estados que enseña."""
COUNTS: Final[dict[str, Callable[[Scene, datetime], set[Any]]]] = {
    "pendientes": _pending,
    "vencidos": _overdue,
    "medidores del trabajador": _worker_gauges,
    "totales del historial": _finished_totals,
}


def _cases(states: tuple[str, ...]) -> set[Case]:
    return {
        (zone, state, moment)
        for zone in ("dated", "plain")
        for state in states
        for moment in (BEFORE, AT)
    }


@pytest.mark.parametrize("name", [*LISTS, *COUNTS])
def test_the_eve_nothing_changes(scene: Scene, name: str) -> None:
    """Un segundo antes de la medianoche local, con la fecha puesta, todo es como sin ella."""
    read = LISTS[name][0] if name in LISTS else COUNTS[name]
    eve = START - SECOND
    without = read(scene, eve)
    scene.counts_from(COUNTS_FROM)
    assert read(scene, eve) == without
    # Con todo ya vencido, una fecha que aún no llega tampoco cambia nada.
    scene.counts_from(COUNTS_FROM + 365 * DAY)
    late = read(scene, LATER)
    scene.counts_from(None)
    assert late == read(scene, LATER)


@pytest.mark.parametrize("name", LISTS)
@pytest.mark.parametrize("now", [START, LATER], ids=["medianoche", "dias_despues"])
def test_from_midnight_only_the_trial_cases_of_the_dated_zone_leave(
    scene: Scene, name: str, now: datetime
) -> None:
    read, states = LISTS[name]
    scene.counts_from(COUNTS_FROM)
    # En la medianoche todavía no ha vencido nada: los plazos son del día siguiente.
    due = now == LATER or name not in ("recordatorios", "plazos")
    expected = {case for case in _cases(states) if case[0] == "plain" or case[2] == AT}
    assert read(scene, now) == (expected if due else set())
    scene.counts_from(None)
    assert read(scene, now) == (_cases(states) if due else set())


def test_from_midnight_every_count_leaves_the_trial_out(scene: Scene) -> None:
    scene.counts_from(COUNTS_FROM)
    assert _pending(scene, LATER) == {
        ("dated", "to_review", 1),
        ("dated", "doubtful", 1),
        ("dated", "without_action", 1),
        ("dated", "in_progress", 3),
        ("dated", "overdue", 1),
        ("plain", "to_review", 2),
        ("plain", "doubtful", 2),
        ("plain", "without_action", 2),
        ("plain", "in_progress", 6),
        ("plain", "overdue", 2),
        ("todas", "late_reviews", 6),
        ("la primera", "antes", 1),
    }
    # «Empieza por» en la zona con fecha: la más antigua ya no es la del ensayo.
    scene.world.stack.execute(
        "UPDATE loop.finding_state SET zone_gate_status_at_event = 'pending' WHERE zone_id = $1",
        scene.zones["plain"],
    )
    try:
        assert ("la primera", "después", 1) in _pending(scene, LATER)
    finally:
        scene.world.stack.execute(
            "UPDATE loop.finding_state SET zone_gate_status_at_event = 'approved'"
            " WHERE zone_id = $1",
            scene.zones["plain"],
        )
    assert _overdue(scene, LATER) == {
        case for case in _cases(OPEN_ACTIONS) if case[0] == "plain" or case[2] == AT
    } | {("zona", "dated", 2), ("zona", "plain", 4), ("revisiones", 6)}
    assert _worker_gauges(scene, LATER) == {("sin clasificar", 6), ("vencidas", 6)}
    assert _finished_totals(scene, LATER) == {
        ("dated", 1, 1, 1),
        ("plain", 2, 2, 2),
        ("dated", "2027-01-01", 1),
        ("plain", "2027-01-01", 1),
        ("plain", "2026-12-31", 1),
    }


# --- el historial: todo el ensayo se encuentra ----------------------------------------------------

TRIAL: Final = {("dated", state, BEFORE) for state in (*ACTIVE, *FINISHED)}


def test_the_history_gives_every_trial_case_in_any_state(scene: Scene) -> None:
    context = scene.world.context(scene.organization)
    history = _service(ClosedFindingsService, scene, START)
    names = {zone: name for name, zone in scene.zones.items()}

    def trial(filters: InboxFilters | None = None) -> tuple[set[Case], int]:
        seen: list[Any] = []
        cursor = None
        while True:
            page = scene.run(
                history.page(context, filters=filters, trial=True, limit=3, after=cursor)
            )
            seen += page.items
            cursor = page.next_cursor
            if cursor is None:
                break
        assert all(item.trial for item in seen)
        return {scene.cases[item.finding_state_id] for item in seen}, len(seen)

    def totals() -> dict[str, int]:
        zones = scene.run(history.summary(context)).zones
        return {names[zone.zone_id]: zone.trial for zone in zones}

    assert trial() == (set(), 0)
    assert totals() == {"dated": 0, "plain": 0}
    scene.counts_from(COUNTS_FROM)
    # Página a página, todos y una vez: también los abiertos y los que nadie respondió.
    assert trial() == (TRIAL, 10)
    assert trial(InboxFilters(zone_ids=(scene.zones["plain"],))) == (set(), 0)
    assert totals() == {"dated": 10, "plain": 0}


def test_a_period_before_the_date_is_seen_whole_and_marked(scene: Scene) -> None:
    """Punto 5: lo que es entero anterior se ve completo, con la marca; lo que cruza, no."""
    context = scene.world.context(scene.organization)
    scene.counts_from(COUNTS_FROM)
    dated = (scene.zones["dated"],)
    december = InboxFilters(zone_ids=dated, period_from=START - 31 * DAY, period_to=START)
    crossing = InboxFilters(zone_ids=dated, period_from=START - 31 * DAY, period_to=START + DAY)

    def seen(service: Any, filters: InboxFilters) -> tuple[set[Case], set[bool]]:
        items = scene.run(service.page(context, filters=filters, limit=200)).items
        return {scene.cases[item.finding_state_id] for item in items}, {i.trial for i in items}

    history = _service(ClosedFindingsService, scene, LATER)
    assert seen(history, december) == (TRIAL, {True})
    assert seen(history, crossing) == ({("dated", state, AT) for state in FINISHED}, {False})
    inbox = _service(InboxService, scene, LATER)
    assert seen(inbox, december) == ({("dated", state, BEFORE) for state in ACTIVE}, {True})
    assert seen(inbox, crossing) == ({("dated", state, AT) for state in ACTIVE}, {False})
    # Se ven, pero no esperan nada: nunca son «pendientes».
    items = scene.run(inbox.page(context, filters=december)).items
    assert not any(item.pending for item in items)
    assert scene.run(inbox.page(context, filters=december, pending_only=True)).items == ()


def test_the_closures_of_a_month_leave_the_trial_cases_out(scene: Scene) -> None:
    """La de antes se cerró ya en enero: no es un cierre de enero. Diciembre se ve entero."""
    context = scene.world.context(scene.organization)
    names = {zone: name for name, zone in scene.zones.items()}
    history = _service(ClosedFindingsService, scene, LATER)

    def closed(month: str) -> tuple[set[Case], dict[str, int]]:
        page = scene.run(history.page(context, closed_in=month, limit=200))
        summary = scene.run(history.summary(context, closed_in=month))
        return (
            {scene.cases[item.finding_state_id] for item in page.items},
            {names[zone.zone_id]: zone.closed for zone in summary.closed_in_month},
        )

    late = ("dated", "closed", BEFORE)
    both = {(zone, "closed", moment) for zone in ("dated", "plain") for moment in (BEFORE, AT)}
    assert closed("2027-01") == (both, {"dated": 2, "plain": 2})
    scene.counts_from(COUNTS_FROM)
    assert closed("2027-01") == (both - {late}, {"dated": 1, "plain": 2})
    move = "UPDATE loop.finding_state SET closed_at = $2 WHERE finding_state_id = $1"
    scene.world.stack.execute(move, scene.row_of(late), BEFORE)
    try:
        assert closed("2026-12") == ({late}, {"dated": 1})
    finally:
        scene.world.stack.execute(move, scene.row_of(late), START + timedelta(hours=1))


# --- el corte de un periodo (métricas, exposición e informe) --------------------------------------


def test_a_period_is_cut_only_if_it_goes_past_the_date_and_the_date_came(scene: Scene) -> None:
    def cut(*, end: datetime, now: datetime) -> Any:
        return scene.inside(lambda tx: period_cut(tx, scene.zones["dated"], end=end, now=now))

    scene.counts_from(COUNTS_FROM)
    february = START + 31 * DAY
    assert cut(end=february, now=START - SECOND) == NO_CUT
    # Diciembre termina justo donde empieza a contar: se ve entero.
    assert cut(end=START, now=LATER) == NO_CUT
    found = cut(end=february, now=START)
    assert found.counts_from == COUNTS_FROM
    assert {scene.subjects[subject] for subject in found.subjects} == TRIAL
    scene.counts_from(None)
    assert cut(end=february, now=START) == NO_CUT


def test_a_window_that_crosses_midnight_counts(scene: Scene) -> None:
    """BR-LAZ-06: de una zona unipersonal solo se sabe la ventana. Es del ensayo si **entera** es
    anterior; si cruza la medianoche no se puede saber de qué lado fue, y cuenta."""
    case = ("dated", "received", AT)
    row = scene.row_of(case)
    change = (
        "UPDATE loop.finding_state SET occurred_at_exact = $2, occurred_at_bucket = $3,"
        " single_occupancy_zone = $4, aggregation_window_minutes = $5 WHERE finding_state_id = $1"
    )
    scene.counts_from(COUNTS_FROM)
    window = START - timedelta(hours=5)
    """Las 19:00 del 31 en la planta: con ocho horas, hasta las 03:00 del 1."""
    execute = scene.world.stack.execute
    with _received(scene, row, BEFORE):
        try:
            for exact in (START - timedelta(hours=1), START + 90 * MINUTE):
                execute(change, row, exact, window, True, 480)
                assert case in _inbox(scene, LATER, pending_only=True), exact
            # La que termina justo a medianoche es entera de la víspera.
            execute(change, row, START - 20 * MINUTE, START - timedelta(hours=1), True, 60)
            assert case not in _inbox(scene, LATER)
            execute(change, row, START - 20 * MINUTE, START - 59 * MINUTE, True, 60)
            assert case in _inbox(scene, LATER)
        finally:
            execute(change, row, AT, AT, False, 60)


def test_the_real_case_of_a_node_with_a_late_clock_is_pending(scene: Scene) -> None:
    """El nodo lleva el reloj ocho horas atrasado: a las 07:00 del día 1 manda un caso de verdad con
    la marca de las 23:00 de la víspera. Está en todas las listas, y en el Historial no es del
    ensayo. También si su registro no se encuentra: ante la duda, cuenta."""
    case = ("dated", "received", BEFORE)
    row = scene.row_of(case)
    scene.counts_from(COUNTS_FROM)
    context = scene.world.context(scene.organization)
    history = _service(ClosedFindingsService, scene, LATER)

    def trials() -> set[Case]:
        page = scene.run(history.page(context, trial=True, limit=200))
        return {scene.cases[item.finding_state_id] for item in page.items}

    assert case not in _inbox(scene, LATER, pending_only=True) and case in trials()
    for received in (START, START + timedelta(hours=7), None):
        with _received(scene, row, received):
            assert case in _inbox(scene, LATER, pending_only=True), received
            assert case not in trials()
            assert ("dated", "to_review", 2) in _pending(scene, LATER)
    # Un milisegundo antes de la medianoche ya había llegado: es del ensayo.
    with _received(scene, row, START - timedelta(milliseconds=1)):
        assert case not in _inbox(scene, LATER)


@contextmanager
def _received(scene: Scene, row: uuid.UUID, at: datetime | None) -> Iterator[None]:
    """Mientras dura, el registro con que llegó el caso es de ``at`` (``None``: no está)."""
    execute, fetch = scene.world.stack.execute, scene.world.stack.fetch
    owner = scene.organization.organization_id
    anchor = "UPDATE loop.finding_state SET anchor_record_id = $2 WHERE finding_state_id = $1"
    (found,) = fetch(
        "SELECT anchor_record_id FROM loop.finding_state WHERE finding_state_id = $1", row
    )
    other = uuid.uuid4()
    if at is not None:
        arrived(execute, owner, [(other, at)])
    execute(anchor, row, other)
    try:
        yield
    finally:
        execute(anchor, row, found["anchor_record_id"])


# --- el coste: por zona, nunca por fila -----------------------------------------------------------

EARLIER: Final = date(2026, 12, 1)
"""Una fecha de ``plain`` que ya llegó y no aparta ninguno de sus casos: todos son de después."""
OPEN: Final = ("received", "in_review", *OPEN_ACTIONS)
"""Los estados que miran los medidores del trabajador."""


@pytest.mark.parametrize("name", LISTS)
def test_each_zone_cuts_at_its_own_date(scene: Scene, name: str) -> None:
    """Con dos zonas con fecha, cada caso se corta por la de **su** zona: los cortes salen de una
    sola lectura de las zonas por sentencia y no se cruzan."""
    read, states = LISTS[name]
    expected = {case for case in _cases(states) if case[0] == "plain" or case[2] == AT}
    scene.counts_from(COUNTS_FROM)
    assert read(scene, LATER) == expected
    change = "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1"
    scene.world.stack.execute(change, scene.zones["plain"], EARLIER)
    try:
        assert read(scene, LATER) == expected
    finally:
        scene.world.stack.execute(change, scene.zones["plain"], None)


def _plan(scene: Scene, statement: str, now: datetime) -> Any:
    """El plan ejecutado de ``statement`` (con ``:organization_id`` y ``:now``), como app."""

    # Sentencia fija del producto, no un dato: se arma fuera de text() (VIG001), como _EXPLAIN_SQL.
    explained = "EXPLAIN (ANALYZE, VERBOSE, FORMAT JSON) " + statement

    async def read(transaction: Any) -> Any:
        found = await transaction.execute(
            text(explained),
            {"organization_id": scene.organization.organization_id, "now": now},
        )
        return found.scalar_one()

    return scene.inside(read)


@pytest.mark.parametrize(
    ("day", "now"),
    [(None, LATER), (COUNTS_FROM, START - SECOND), (COUNTS_FROM, LATER)],
    ids=["sin_fecha", "la_vispera", "con_fecha"],
)
def test_the_criterion_reads_the_zones_once_per_statement_not_per_row(
    scene: Scene, day: date | None, now: datetime
) -> None:
    """Los medidores del trabajador miran cada caso abierto de la organización. El corte de cada
    zona sale de leer las zonas una vez por sentencia (una por planta, como mucho), nunca una por
    caso; sin una fecha que ya llegó no se busca la recepción de ninguno, y con ella, solo la de
    los anteriores al corte."""
    plants = 1
    cases = [case for case in scene.cases.values() if case[1] in OPEN]
    assert len(cases) > plants
    scene.counts_from(day)
    plan = _plan(scene, str(_FINDINGS), now)
    zones = reads(plan, "identity.zone")
    assert zones and max(zones) <= plants, zones
    counting = day is not None and now >= START
    earlier = [case for case in cases if counting and case[0] == "dated" and case[2] == BEFORE]
    assert max(reads(plan, "ledger.ledger_record"), default=0) <= len(earlier)


# --- la columna -----------------------------------------------------------------------------------


def test_the_criterion_is_the_same_in_python() -> None:
    assert trial_before(None, "America/Bogota", LATER) is None
    assert trial_before(COUNTS_FROM, "America/Bogota", START - SECOND) is None
    assert trial_before(COUNTS_FROM, "America/Bogota", START) == START


def test_the_column_only_takes_the_first_day_of_a_month(scene: Scene) -> None:
    for day in (date(2027, 1, 2), date(2027, 1, 15), date(2027, 1, 31)):
        with pytest.raises(CheckViolationError, match="zone_counts_from_first_day"):
            scene.counts_from(day)


def test_the_application_role_changes_only_that_column_and_only_in_its_organization(
    scene: Scene,
) -> None:
    def set_everywhere(day: date | None) -> set[uuid.UUID]:
        """Sin ``WHERE``: solo la seguridad a nivel de fila decide qué zonas toca."""

        async def write(transaction: Any) -> Any:
            statement = text("UPDATE identity.zone SET counts_from = :day RETURNING zone_id")
            return (await transaction.execute(statement, {"day": day})).all()

        return {uuid.UUID(str(row.zone_id)) for row in scene.inside(write)}

    foreign = "SELECT count(*) AS n FROM identity.zone WHERE organization_id <> $1"
    mine = scene.organization.organization_id
    assert scene.world.stack.fetch(foreign, mine)[0]["n"] > 0
    own = scene.world.stack.fetch(foreign.replace("<>", "="), mine)[0]["n"]
    changed = set_everywhere(COUNTS_FROM)
    assert set(scene.zones.values()) <= changed and len(changed) == own
    touched = scene.world.stack.fetch(foreign + " AND counts_from IS NOT NULL", mine)
    assert touched[0]["n"] == 0
    set_everywhere(None)
    columns = scene.world.stack.fetch(
        "SELECT column_name FROM information_schema.column_privileges WHERE grantee = 'vigia_app'"
        " AND table_schema = 'identity' AND table_name = 'zone' AND privilege_type = 'UPDATE'"
    )
    assert {row["column_name"] for row in columns} == {"name", "area_id", "counts_from"}
    (allowed,) = scene.world.stack.fetch(
        "SELECT has_table_privilege('vigia_app', 'identity.zone', 'DELETE') AS deletes"
    )
    assert allowed["deletes"] is False
