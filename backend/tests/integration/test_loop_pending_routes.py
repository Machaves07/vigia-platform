"""Lo pendiente del lazo: ``GET /loop/pending`` (A-141; BR-LAZ-01, 06, 09, 12 y 156; P9).

Sobre PostgreSQL 16 real como ``vigia_app`` y la aplicación real (``tests/loop_inbox_support``). El
oráculo es la bandeja: cada grupo cuenta exactamente las filas que ``GET /loop/findings`` da con
los estados del grupo, y la primera es la última de esa lista. Solo datos generados.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, Final

import pytest

from tests.integration.conftest import PostgresEndpoint
from tests.loop_db import LoopScope, corrective_action, interim_control
from tests.loop_inbox_support import SAME_ORIGIN, InboxStack, Who, exact_marks, inbox_stack
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME
from vigia_platform.loop.adapters.http.pending_routes import PENDING_PATH
from vigia_platform.loop.adapters.postgres.inbox_query import INBOX_STATES
from vigia_platform.loop.application.pending import PENDING_GROUPS
from vigia_platform.shared.context import Role, ScopeLevel
from vigia_platform.shared.ids import uuid7_at
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

GROUPS: Final = {
    "to_review": ["received"],
    "doubtful": ["in_review"],
    "without_action": ["open"],
    "in_progress": ["action_assigned", "unclosable", "suspended_by_reclassification"],
    "overdue": ["overdue"],
}
"""Los grupos, escritos aquí de forma literal (oráculo, no la constante)."""


def _columns(state: str) -> dict[str, Any]:
    if state in ("received", "in_review"):
        return {
            "lifecycle_state": state,
            "classification_count": 0,
            "current_classification_outcome": None,
        }
    columns: dict[str, Any] = {
        "lifecycle_state": state,
        "classification_count": 1,
        "current_classification_outcome": "confirmed",
    }
    if state == "suspended_by_reclassification":
        columns["previous_lifecycle_state"] = "open"
    return columns


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[InboxStack]:
    with inbox_stack(postgres_endpoint, "loop_pending") as built:
        for kind in ("mounting", "usage"):
            gate(built, kind, "approved")
        yield built


def pending(stack: InboxStack, who: Who, params: Any = None) -> Any:
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={who.value}"}
    return stack.run(stack.client.get(PENDING_PATH, params=params, headers=headers))


def body(stack: InboxStack, who: Who) -> dict[str, Any]:
    response = pending(stack, who)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return dict(response.json())


def gate(stack: InboxStack, kind: str, status: str) -> None:
    """La compuerta ``kind`` de la zona del sitio pasa a ``status`` ahora, como la deja U-03."""
    site = stack.world.a.site
    stack.world.stack.authz.sessions.clock.advance(1)
    stack.execute(
        "UPDATE catalog.gate_state_history SET effective_until = $3"
        " WHERE zone_id = $1 AND gate = $2 AND effective_until IS NULL",
        site.zone_id,
        kind,
        stack.now(),
    )
    stack.execute(
        "INSERT INTO catalog.gate_state_history (organization_id, plant_id, zone_id, gate,"
        " status, effective_from, decided_by, reason_es, ledger_record_id, record_id)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
        site.organization_id,
        site.plant_id,
        site.zone_id,
        kind,
        status,
        stack.now(),
        stack.world.stack.authz.operator_id,
        None if status == "approved" else "Retirada sintética",
        uuid.uuid4(),
        uuid.uuid4(),
    )


def test_groups_partition_the_active_states() -> None:
    grouped = [state for states in PENDING_GROUPS.values() for state in states]
    assert sorted(grouped) == sorted(INBOX_STATES)
    assert {name: [s.value for s in states] for name, states in PENDING_GROUPS.items()} == GROUPS


def test_each_group_counts_the_rows_the_inbox_shows(stack: InboxStack) -> None:
    who = stack.member(stack.world.a)
    finding = stack.finding()
    now = stack.now()
    amounts = {"received": 11, "open": 17, "in_review": 2, "action_assigned": 3, "overdue": 1}
    hours = 0
    for state, amount in amounts.items():
        for _ in range(amount):
            hours += 1
            moment = now - timedelta(days=2, hours=hours)
            stack.row(
                finding,
                occurred_at_exact=moment,
                occurred_at_bucket=moment,
                **_columns(state),
            )
    stack.row(finding, **_columns("unclosable"))
    stack.row(finding, **_columns("suspended_by_reclassification"))
    # Lo terminado no espera nada.
    stack.row(finding, **(_columns("open") | {"lifecycle_state": "closed"}))
    found = body(stack, who)
    for group, states in GROUPS.items():
        assert found[group] == len(stack.ids(who, {"lifecycle_state": states})), group
    assert (found["to_review"], found["without_action"]) == (12, 17)
    assert found["total"] == sum(found[group] for group in GROUPS)
    assert found["total"] == len(stack.ids(who))
    # Se empieza por la más antigua: la última de la lista, que va de la más nueva a la más vieja.
    for first, state in (
        ("first_to_review", "received"),
        ("first_without_action", "open"),
        ("first_doubtful", "in_review"),
    ):
        assert found[first]["finding_state_id"] == stack.ids(who, {"lifecycle_state": state})[-1]
    assert found["first_to_review"]["zone_id"] == str(stack.world.a.site.zone_id)
    assert found["first_to_review"]["subject_kind"] == "finding"
    assert found["partitions"] == []


def test_the_zones_add_up_each_group_and_each_one_is_its_own_inbox(stack: InboxStack) -> None:
    """R-16: la reunión del mes habla de unas zonas; sus recuentos son los de «Pendientes»."""
    who = stack.member(stack.world.a)
    finding = stack.finding()
    # La del acuerdo revocado se enseña aunque su zona no sea productiva (P9): cuenta en la suya.
    sibling = stack.zone_in(stack.world.a, stack.world.a.plant_id)
    for state, amount in (("received", 2), ("open", 3), ("overdue", 1), ("unclosable", 1)):
        for _ in range(amount):
            stack.row(
                finding,
                zone_id=sibling,
                zone_agreement_revoked=True,
                zone_agreement_revoked_at=stack.now(),
                **_columns(state),
            )
    # Sin acuerdo revocado y en una zona que no es productiva, no se enseña ni se cuenta.
    stack.row(finding, zone_id=sibling, **_columns("open"))
    try:
        found = body(stack, who)
        inboxes = {
            (group, zone["zone_id"]): stack.ids(
                who,
                {"lifecycle_state": states, "zone_id": zone["zone_id"], "pending": "true"},
            )
            for group, states in GROUPS.items()
            for zone in found["zones"]
        }
    finally:
        stack.execute("DELETE FROM loop.finding_state WHERE zone_id = $1", sibling)
    zones = {zone["zone_id"]: zone for zone in found["zones"]}
    assert len(zones) == len(found["zones"]) == 2
    for group in GROUPS:
        assert sum(zone[group] for zone in zones.values()) == found[group], group
    for (group, zone_id), listed in inboxes.items():
        assert zones[zone_id][group] == len(listed), (group, zone_id)
    assert zones[str(sibling)] == {
        "zone_id": str(sibling),
        "to_review": 2,
        "doubtful": 0,
        "without_action": 3,
        "in_progress": 1,
        "overdue": 1,
    }


def test_the_inbox_says_which_rows_the_count_includes(stack: InboxStack) -> None:
    """``pending`` de cada fila: la consola enseña esas, y son las que cuenta el total."""
    who = stack.member(stack.world.a)
    finding = stack.finding()
    revoked = stack.row(finding, zone_agreement_revoked=True, zone_agreement_revoked_at=stack.now())

    def listed() -> tuple[int, int]:
        items = stack.get(who).json()["items"]
        return len(items), sum(item["pending"] for item in items)

    rows, counted = listed()
    assert rows == counted == body(stack, who)["total"]
    gate(stack, "usage", "revoked")
    try:
        # La zona deja de ser productiva: solo queda la del acuerdo revocado.
        assert listed() == (rows, 1)
        assert body(stack, who)["total"] == 1
        # Con ``pending=true`` solo vienen esas, y las páginas se llenan con ellas.
        assert stack.ids(who, {"pending": "true", "limit": 1}) == [str(revoked)]
        assert len(stack.ids(who, {"pending": "false"})) == rows
    finally:
        gate(stack, "usage", "approved")
        stack.execute("DELETE FROM loop.finding_state WHERE finding_state_id = $1", revoked)


def test_due_soon_is_the_part_of_in_progress_within_seven_days(stack: InboxStack) -> None:
    who = stack.member(stack.world.a)
    finding = stack.finding()
    before = body(stack, who)
    for days in (1, 6, 8):
        stack.row(finding, due_at=stack.now() + timedelta(days=days), **_columns("action_assigned"))
    after = body(stack, who)
    assert after["due_soon"] - before["due_soon"] == 2
    assert after["in_progress"] - before["in_progress"] == 3


def test_m_aparte_a_late_review_is_counted_inside_what_is_in_progress(stack: InboxStack) -> None:
    """A-143: la revisión atrasada de un control temporal se destaca; no es otro grupo."""
    who = stack.member(stack.world.a)
    finding = stack.finding()
    before = body(stack, who)
    place = stack.world.a
    user = stack.world.stack.authz.add_user(place.organization_id)
    # Con 15 días de plazo: la primera debía revisarse ayer, la segunda toca hoy y la otra, mañana.
    for days_ago in (16, 15, 14):
        scope = LoopScope(
            place.organization_id,
            place.plant_id,
            place.zone_id,
            uuid.uuid4(),
            user,
            uuid.uuid4(),
        )
        at = stack.now() - timedelta(days=days_ago)
        for sql, args in (
            corrective_action(scope, at, action_id=scope.action_id),
            interim_control(scope, at),
        ):
            stack.execute(sql, *args)
        stack.row(
            finding,
            due_at=stack.now() + timedelta(days=30),
            current_action_id=scope.action_id,
            **_columns("action_assigned"),
        )
    after = body(stack, who)
    assert after["late_reviews"] - before["late_reviews"] == 1
    assert after["in_progress"] - before["in_progress"] == 3
    assert after["total"] == sum(after[name] for name in GROUPS)


def test_other_organization_and_other_plant_are_never_counted(stack: InboxStack) -> None:
    other = stack.member(stack.world.b)
    before = body(stack, other)
    stack.finding()
    assert body(stack, other) == before
    # Con alcance sobre otra zona, nada de esta.
    zone = stack.zone_in(stack.world.a, stack.world.a.plant_id)
    narrow = stack.member(stack.world.a, Role.COORDINATOR_SST, ScopeLevel.ZONE, zone)
    found = body(stack, narrow)
    assert (found["total"], found["first_to_review"]) == (0, None)


def test_a_finding_without_an_approved_gate_at_the_event_does_not_count(
    stack: InboxStack,
) -> None:
    who = stack.member(stack.world.a)
    finding = stack.finding()
    before = body(stack, who)["total"]
    stack.row(finding, zone_gate_status_at_event="pending", **_columns("received"))
    assert body(stack, who)["total"] == before


@pytest.mark.parametrize(
    ("state", "notice"),
    [("rebuilding", "projection_rebuilding"), ("diverged", "projection_diverged")],
)
def test_a_partition_that_is_not_healthy_is_declared_and_not_counted(
    stack: InboxStack, state: str, notice: str
) -> None:
    who = stack.member(stack.world.a)
    stack.finding()
    assert body(stack, who)["total"] > 0
    stack.checkpoint_state(stack.world.a, state)
    try:
        found = body(stack, who)
    finally:
        stack.checkpoint_state(stack.world.a, "healthy")
    assert (found["total"], found["first_to_review"]) == (0, None)
    assert found["partitions"] == [{"plant_id": str(stack.world.a.plant_id), "notice": notice}]


def test_a_projection_behind_the_ingestion_is_not_counted(stack: InboxStack) -> None:
    """DR-LAZ-01: sana en su control, pero detrás de lo ingerido, la cuenta no vale."""
    who = stack.member(stack.world.a)
    stack.finding()
    plant = stack.world.a.plant_id
    (row,) = stack.fetch(
        "SELECT ingestion_frontier FROM loop.loop_projection_checkpoint WHERE plant_id = $1", plant
    )
    move = "UPDATE loop.loop_projection_checkpoint SET ingestion_frontier = $2 WHERE plant_id = $1"
    stack.execute(move, plant, 0)
    try:
        found = body(stack, who)
    finally:
        stack.execute(move, plant, row["ingestion_frontier"])
    assert found["total"] == 0
    assert found["partitions"] == [{"plant_id": str(plant), "notice": "projection_diverged"}]


def test_a_single_occupancy_zone_never_gives_the_exact_time(stack: InboxStack) -> None:
    """BR-LAZ-06: en una zona unipersonal la hora exacta señala a una persona."""
    who = stack.member(stack.world.a)
    finding = stack.finding()
    exact = (stack.now() - timedelta(days=9)).replace(minute=17, second=23, microsecond=0)
    bucket = exact.replace(minute=0, second=0)
    for state, first in (
        ("received", "first_to_review"),
        ("open", "first_without_action"),
        ("in_review", "first_doubtful"),
    ):
        row = stack.row(
            finding,
            occurred_at_exact=exact,
            occurred_at_bucket=bucket,
            single_occupancy_zone=True,
            aggregation_window_minutes=60,
            subject_id=uuid7_at(exact, os.urandom(10)),
            **_columns(state),
        )
        assert exact_marks(body(stack, who), exact) == []
        found = body(stack, who)[first]
        assert found["finding_state_id"] == str(row)
        assert found["occurred_at"] == format_timestamp(bucket)


def test_only_what_the_lists_show_counts(stack: InboxStack) -> None:
    """La consola no enseña los hallazgos de una zona que hoy no es productiva, salvo con el
    acuerdo revocado: contarlos daría un número sin salida (P9)."""
    who = stack.member(stack.world.a)
    finding = stack.finding()
    shown = body(stack, who)["total"]
    assert shown > 0
    gate(stack, "mounting", "revoked")
    try:
        assert body(stack, who)["total"] == 0
        stack.row(
            finding,
            zone_agreement_revoked=True,
            zone_agreement_revoked_at=stack.now(),
            **_columns("received"),
        )
        assert body(stack, who)["total"] == 1
    finally:
        gate(stack, "mounting", "approved")
    assert body(stack, who)["total"] == shown + 1


def test_one_statement_no_audit_and_no_parameters(stack: InboxStack) -> None:
    who = stack.member(stack.world.a)
    count = "SELECT count(*) AS n FROM shared.audit_entry WHERE organization_id = $1"
    (before,) = stack.fetch(count, stack.world.a.organization_id)
    with stack.counting() as log:
        body(stack, who)
    assert sum("partition_health" in statement for statement in log.queries) == 1
    (after,) = stack.fetch(count, stack.world.a.organization_id)
    assert after["n"] == before["n"]
    assert pending(stack, who, {"user_id": str(uuid.uuid4())}).status_code == 400


def test_a_role_without_the_key_gets_not_found(stack: InboxStack) -> None:
    who = stack.member(stack.world.a, Role.COPASST)
    assert pending(stack, who).status_code == 404
