"""El control temporal de una acción y las soluciones en curso (A-143; entrega 7, 7D).

Sobre PostgreSQL real, con el expediente, la proyección y la autorización reales
(``unclosable_stack``). Cada garantía lleva el nombre de su mutación (``m_…``):

- registrarlo **no cambia** el estado ni la fecha, y la acción vence igual;
- sin un control que funcione no se registra nada;
- la revisión es en 30 días como máximo, y en 15 si no se dice;
- cada revisión es un registro nuevo que cita al último, y dos a la vez no caben;
- el control es de **su** acción: si otra la sustituye, hay que volver a comprobarlo;
- la revisión que llega a su fecha se avisa una sola vez, y queda a la vista hasta que se hace;
- lo que cuentan las listas va dentro de los abiertos y de los vencidos, nunca aparte.

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.counts_from_support import count_everything, count_from_tomorrow
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import IngestedSubject
from tests.loop_unclosable_support import UnclosableStack, Who, unclosable_stack
from vigia_platform.loop.adapters.http.interim_control_routes import INTERIM_CONTROLS_PATH
from vigia_platform.loop.application.actions import ActionRejected
from vigia_platform.loop.application.interim_control import InterimControlService
from vigia_platform.loop.calendar import last_day
from vigia_platform.loop.domain.enums import DefinitiveSolutionMissing, InterimProtection
from vigia_platform.notifications.facts import Place, fact_of
from vigia_platform.notifications.templates import facts_for
from vigia_platform.shared.context import Role, ScopeLevel
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

DAY: Final = timedelta(days=1)
PLANT_TIME: Final = ZoneInfo("America/Bogota")


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[UnclosableStack]:
    with unclosable_stack(postgres_endpoint, "interim") as built:
        yield built


def _body(**changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "works_on_site": True,
        "protection": "restricted_access",
        "missing": "machine_stop",
    }
    body.update(changes)
    return {key: value for key, value in body.items() if value is not None}


def _action(stack: UnclosableStack, subject: IngestedSubject) -> uuid.UUID:
    return uuid.UUID(str(stack.world.finding_state(subject)["current_action_id"]))


def _record(
    stack: UnclosableStack, who: Who, action_id: uuid.UUID, **changes: Any
) -> httpx.Response:
    return stack.post(who, INTERIM_CONTROLS_PATH.format(action_id=action_id), _body(**changes))


def _another_zone(stack: UnclosableStack, subject: IngestedSubject) -> uuid.UUID:
    (row,) = stack.fetch(
        "SELECT zone_id FROM identity.zone WHERE organization_id = $1 AND zone_id <> $2 LIMIT 1",
        subject.organization.organization_id,
        subject.organization.zone_id,
    )
    return uuid.UUID(str(row["zone_id"]))


def _rejected(response: httpx.Response) -> tuple[int, str, str | None]:
    body = response.json()
    return response.status_code, body["code"], body.get("detail_code")


def _get(stack: UnclosableStack, who: Who, path: str) -> dict[str, Any]:
    response = stack.get(who, path)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _solutions(stack: UnclosableStack, who: Who, subject: IngestedSubject) -> list[dict[str, Any]]:
    body = _get(stack, who, f"/loop/zones/{subject.organization.zone_id}/solutions")
    mine = str(stack.finding_state_id(subject))
    # La zona es la de todas las pruebas del módulo: solo la de ``subject``.
    return [item for item in body["items"] if item["finding_state_id"] == mine]


def _late_in_zone(stack: UnclosableStack, who: Who, subject: IngestedSubject) -> int:
    items = _get(stack, who, f"/loop/zones/{subject.organization.zone_id}/solutions")["items"]
    return sum(item["control"] is not None and item["control"]["review_late"] for item in items)


def _late_reviews(stack: UnclosableStack, subject: IngestedSubject) -> int:
    """Las que cuenta el panel de vencidos del gerente en la misma zona."""
    place = subject.organization
    manager = stack.member(place, Role.PLANT_MANAGER)
    path = f"/loop/overdue?plant_id={place.plant_id}&zone_id={place.zone_id}"
    total: int = _get(stack, manager, path)["late_reviews"]
    return total


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _review_of(verified_at: str, days: int) -> datetime:
    """El inicio del día de la planta, ``days`` días después del de la comprobación."""
    day = _instant(verified_at).astimezone(PLANT_TIME).date() + days * DAY
    return datetime.combine(day, time.min, PLANT_TIME)


def _controls(stack: UnclosableStack, subject: IngestedSubject) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in stack.fetch(
            "SELECT * FROM loop.interim_control WHERE subject_id = $1 ORDER BY verified_at",
            subject.subject_id,
        )
    ]


def test_m_cierra_o_aplaza_a_control_changes_neither_the_state_nor_the_date(
    stack: UnclosableStack,
) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    before = stack.world.finding_state(subject)
    response = _record(stack, who, _action(stack, subject))
    assert response.status_code == 201, response.text
    body = response.json()
    after = stack.world.finding_state(subject)
    for column in ("lifecycle_state", "due_at", "current_action_id", "overdue_since"):
        assert after[column] == before[column], column
    assert body["lifecycle_state"] == "action_assigned"
    assert _instant(body["due_at"]) == before["due_at"]
    (record,) = stack.records_of(subject, "interim_control_recorded")
    content = record["content"]
    assert content["action_id"] == str(before["current_action_id"])
    assert content["works_on_site"] is True and "previous_control_id" not in content
    assert content["verified_by"]["role_in_use"] == "coordinator_sst"
    # La zona es unipersonal: la respuesta da la comprobación agregada; el expediente, la exacta.
    assert body["time_aggregated"] is True
    assert _instant(body["verified_at"]) <= _instant(content["verified_at"])
    # 15 días naturales si no se dice otra cosa (A-143, punto 3): un día de la planta, sin hora.
    assert body["review_due_at"] == content["review_due_at"]
    assert _instant(content["review_due_at"]) == _review_of(content["verified_at"], 15)
    (row,) = _controls(stack, subject)
    assert (row["record_id"], row["notified_at"]) == (record["record_id"], None)
    assert stack.events(subject.organization, record["record_id"]) == []


def test_m_cierra_o_aplaza_the_action_expires_with_its_control(stack: UnclosableStack) -> None:
    subject = stack.overdue()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    assert _record(stack, who, _action(stack, subject)).status_code == 201
    assert stack.world.finding_state(subject)["lifecycle_state"] == "overdue"
    (item,) = _solutions(stack, who, subject)
    assert item["overdue"] is True and item["control"] is not None


def test_m_control_que_no_funciona_nothing_is_recorded_without_one_that_works(
    stack: UnclosableStack,
) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    before = stack.untouched(subject)
    response = _record(stack, who, _action(stack, subject), works_on_site=False)
    assert _rejected(response) == (400, "invalid_request", "loop_interim_control_not_working")
    assert stack.untouched(subject) == before and _controls(stack, subject) == []


@pytest.mark.parametrize(("days", "accepted"), [(1, True), (30, True), (31, False), (0, False)])
def test_m_revision_larga_the_review_is_within_thirty_days(
    stack: UnclosableStack, days: int, accepted: bool
) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    response = _record(stack, who, _action(stack, subject), review_days=days)
    if accepted:
        body = response.json()
        (record,) = stack.records_of(subject, "interim_control_recorded")
        assert _instant(body["review_due_at"]) == _review_of(record["content"]["verified_at"], days)
    else:
        assert _rejected(response) == (
            400,
            "invalid_request",
            "loop_interim_control_review_out_of_range",
        )
        assert _controls(stack, subject) == []


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"protection": "other", "protection_detail": "Vigía en la entrada"}, 201),
        ({"protection": "other"}, 400),
        ({"protection_detail": "Sobra este texto"}, 400),
        ({"missing": "other", "missing_detail": "Contratista externo"}, 201),
        ({"missing": "other", "missing_detail": "   .  "}, 400),
        ({"missing": "nadie_sabe"}, 400),
        # Solo lleva la foto que se sube con él: no cita la evidencia de la solución.
        ({"evidence_entry_id": str(uuid.uuid4())}, 400),
    ],
)
def test_other_and_only_other_carries_its_text(
    stack: UnclosableStack, changes: dict[str, Any], status: int
) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    response = _record(stack, who, _action(stack, subject), **changes)
    assert response.status_code == status, response.text
    assert len(_controls(stack, subject)) == (1 if status == 201 else 0)


def test_the_text_never_names_the_observed_person(stack: UnclosableStack) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    response = _record(
        stack,
        who,
        _action(stack, subject),
        protection="other",
        protection_detail="El operario Pedro Gómez se queda fuera",
    )
    assert _rejected(response) == (400, "invalid_request", "loop_person_attribution_detected")
    assert _controls(stack, subject) == []


def test_m_revision_reescrita_each_review_is_a_new_record_that_cites_the_last(
    stack: UnclosableStack,
) -> None:
    subject = stack.assigned()
    who, action = stack.member(subject.organization, Role.COORDINATOR_SST), _action(stack, subject)
    first = _record(stack, who, action).json()["control_id"]
    # Sin citar al último, o citando a otro, alguien se adelantó: nada se escribe.
    for previous in (None, str(uuid.uuid4())):
        late = _record(stack, who, action, previous_control_id=previous)
        assert _rejected(late) == (409, "conflict", "loop_transition_not_allowed")
    second = _record(
        stack, who, action, previous_control_id=first, protection="provisional_guard"
    ).json()["control_id"]
    stale = _record(stack, who, action, previous_control_id=first)
    assert _rejected(stale) == (409, "conflict", "loop_transition_not_allowed")
    records = [r["content"] for r in stack.records_of(subject, "interim_control_recorded")]
    assert [r.get("previous_control_id") for r in records] == [None, first]
    assert [str(row["control_id"]) for row in _controls(stack, subject)] == [first, second]
    (item,) = _solutions(stack, who, subject)
    assert item["control"]["control_id"] == second
    assert item["control"]["protection"] == "provisional_guard"


def test_two_reviews_at_once_leave_one(stack: UnclosableStack) -> None:
    subject = stack.assigned()
    who, action = stack.member(subject.organization, Role.COORDINATOR_SST), _action(stack, subject)
    first = uuid.UUID(_record(stack, who, action).json()["control_id"])
    context = stack.context(who)

    async def both() -> list[Any]:
        return await asyncio.gather(
            *(
                stack.interim_controls.record(
                    context,
                    action,
                    works_on_site=True,
                    protection=InterimProtection.RESTRICTED_ACCESS,
                    missing=DefinitiveSolutionMissing.DESIGN,
                    previous_control_id=first,
                )
                for _ in range(2)
            ),
            return_exceptions=True,
        )

    results = stack.run(both())
    assert sum(isinstance(result, ActionRejected) for result in results) == 1, results
    assert len(_controls(stack, subject)) == 2


def test_m_control_heredado_another_action_does_not_inherit_it(stack: UnclosableStack) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    old = _action(stack, subject)
    assert _record(stack, who, old).status_code == 201
    stack.reassign(subject)
    assert _action(stack, subject) != old
    (item,) = _solutions(stack, who, subject)
    assert item["control"] is None and item["replaced_action_control"] is True
    # Ni se registra ya sobre la acción sustituida.
    assert _rejected(_record(stack, who, old)) == (409, "conflict", "loop_transition_not_allowed")
    assert _record(stack, who, _action(stack, subject)).status_code == 201
    (item,) = _solutions(stack, who, subject)
    assert item["control"] is not None and item["replaced_action_control"] is False


def test_only_a_live_action_takes_one_and_only_who_manages_actions(stack: UnclosableStack) -> None:
    closed = stack.assigned()
    coordinator = stack.member(closed.organization, Role.COORDINATOR_SST)
    action = _action(stack, closed)
    stack.close(closed)
    response = _record(stack, coordinator, action)
    assert _rejected(response) == (409, "conflict", "loop_transition_not_allowed")
    subject = stack.assigned()
    action = _action(stack, subject)
    for who in (
        stack.member(subject.organization, Role.PLANT_MANAGER),
        stack.installer(subject.organization),
        stack.member(stack.world.b, Role.COORDINATOR_SST),
    ):
        assert _record(stack, who, action).status_code == 404
    zone = stack.member(
        subject.organization, Role.COORDINATOR_SST, ScopeLevel.ZONE, _another_zone(stack, subject)
    )
    assert _record(stack, zone, action).status_code == 404
    assert _record(stack, coordinator, uuid.uuid4()).status_code == 404
    assert _controls(stack, subject) == []


def _mark(stack: UnclosableStack, subject: IngestedSubject) -> int:
    service: InterimControlService = stack.interim_controls

    async def run() -> int:
        async with stack.database.transaction(
            stack.periodic_context(subject.organization)
        ) as transaction:
            return await service.mark_due(transaction)

    return int(stack.run(run()))


def _due_events(stack: UnclosableStack, subject: IngestedSubject) -> list[dict[str, Any]]:
    return [
        json.loads(row["payload"])
        for row in stack.fetch(
            "SELECT payload FROM shared.outbox_event WHERE event_name = $1"
            " AND payload ->> 'subject_id' = $2 ORDER BY created_at",
            "interim_control_review_due",
            str(subject.subject_id),
        )
    ]


def test_m_aviso_repetido_a_review_that_is_due_is_told_once_and_stays_in_sight(
    stack: UnclosableStack,
) -> None:
    subject = stack.assigned()
    who, action = stack.member(subject.organization, Role.COORDINATOR_SST), _action(stack, subject)
    first = _record(stack, who, action, review_days=2).json()
    _mark(stack, subject)
    assert _due_events(stack, subject) == []
    stack.tick(2 * DAY.total_seconds())
    who = stack.member(subject.organization, Role.COORDINATOR_SST)  # su sesión ya venció
    _mark(stack, subject)
    (event,) = _due_events(stack, subject)
    assert event["control_id"] == first["control_id"]
    assert event["action_id"] == str(action) and event["zone_id"] == str(
        subject.organization.zone_id
    )
    _mark(stack, subject)
    assert len(_due_events(stack, subject)) == 1
    # Al día siguiente está atrasado, hasta que se revisa (y en ``test_loop_pending_routes``).
    stack.tick(DAY.total_seconds())
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    (item,) = _solutions(stack, who, subject)
    assert item["control"]["review_late"] is True
    reviewed = _record(stack, who, action, previous_control_id=first["control_id"])
    assert reviewed.status_code == 201, reviewed.text
    (item,) = _solutions(stack, who, subject)
    assert item["control"]["review_late"] is False
    _mark(stack, subject)
    assert len(_due_events(stack, subject)) == 1


@pytest.mark.parametrize("hour", [10, 20])
def test_m_dia_equivocado_the_notice_goes_out_on_the_day_everyone_reads(
    stack: UnclosableStack, hour: int
) -> None:
    """Comprobado a las 10:00 o a las 20:00 de la planta (ya otro día en UTC): se revisa el mismo
    día, el aviso de la 01:00 sale ese día y todo lo que lo dice nombra ese."""
    local = stack.now().astimezone(PLANT_TIME)
    start = datetime.combine(local.date() + DAY, time(hour), PLANT_TIME)
    stack.tick((start - stack.now()).total_seconds())
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    start = stack.now()
    response = _record(stack, who, _action(stack, subject), review_days=2)
    assert response.status_code == 201, response.text
    expected = start.astimezone(PLANT_TIME).date() + 2 * DAY
    due_at = response.json()["review_due_at"]
    assert _instant(due_at) == datetime.combine(expected, time.min, PLANT_TIME)
    (item,) = _solutions(stack, who, subject)
    assert item["control"]["review_day"] == expected.isoformat()
    assert item["control"]["review_late"] is False

    def task_of(day: date) -> None:
        """La tarea, a su hora (06:00 UTC, la 01:00 de la planta)."""
        moment = datetime.combine(day, time(1), PLANT_TIME)
        stack.tick((moment - stack.now()).total_seconds())
        _mark(stack, subject)

    task_of(expected - DAY)
    assert _due_events(stack, subject) == []
    task_of(expected)
    (event,) = _due_events(stack, subject)
    assert event["review_due_at"] == due_at
    said = facts_for("interim_control_review_due", event, timezone=str(PLANT_TIME))
    assert said["review_day"] == expected.strftime("%d/%m/%Y")
    # Ese día toca, y está a tiempo hasta que acaba; desde el siguiente, atrasada. Lo dicen igual la
    # zona y el panel del gerente.
    for moment, late in (
        (datetime.combine(expected, time(0, 1), PLANT_TIME), False),
        (datetime.combine(expected, time(23, 59), PLANT_TIME), False),
        (datetime.combine(expected + DAY, time(0, 1), PLANT_TIME), True),
    ):
        if moment > stack.now():
            stack.tick((moment - stack.now()).total_seconds())
        who = stack.member(subject.organization, Role.COORDINATOR_SST)  # su sesión ya venció
        (item,) = _solutions(stack, who, subject)
        assert item["control"]["review_late"] is late, moment
        assert _late_reviews(stack, subject) == _late_in_zone(stack, who, subject), moment


def test_m_un_dia_de_mas_every_place_says_the_same_last_day(stack: UnclosableStack) -> None:
    """El plazo guarda su fin exclusivo, la medianoche siguiente: la zona, el aviso y el correo
    dicen el último día, el mismo que sale del plazo que leen Pendientes y la ficha."""
    subject = stack.assigned()
    (action,) = stack.action_rows(subject)
    due: datetime = action["due_at"]
    midnight = due.astimezone(PLANT_TIME)
    assert (midnight.hour, midnight.minute) == (0, 0)
    last = midnight.date() - DAY
    assert last_day(due, PLANT_TIME) == last
    # La lista y la ficha sacan el plazo de aquí, y la consola le hace la misma cuenta.
    (shown,) = stack.fetch(
        "SELECT due_at FROM loop.finding_state WHERE finding_state_id = $1",
        stack.finding_state_id(subject),
    )
    assert shown["due_at"] == due
    payload = {"due_at": format_timestamp(due)}
    zone = str(PLANT_TIME)
    assert facts_for("finding_overdue", payload, timezone=zone)["due_date"] == last.strftime(
        "%d/%m/%Y"
    )
    place = Place(subject.organization.zone_id, "Zona de prueba", zone, None)
    assert fact_of("finding_overdue", payload, due, place, None).day == last
    for moment, overdue in (
        (datetime.combine(last, time(8), PLANT_TIME), False),
        (datetime.combine(last, time(23, 59), PLANT_TIME), False),
        (datetime.combine(last + DAY, time(0, 1), PLANT_TIME), True),
    ):
        stack.tick((moment - stack.now()).total_seconds())
        who = stack.member(subject.organization, Role.COORDINATOR_SST)  # su sesión ya venció
        (item,) = _solutions(stack, who, subject)
        assert (item["due_day"], item["overdue"]) == (last.isoformat(), overdue), moment


def test_m_zona_sin_uso_what_the_inbox_hides_is_not_a_solution_in_progress(
    stack: UnclosableStack,
) -> None:
    """Lo que ocurrió con la zona sin aprobar no está en la bandeja, y aquí tampoco."""
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    assert len(_solutions(stack, who, subject)) == 1
    stack.execute(
        "UPDATE loop.finding_state SET zone_gate_status_at_event = 'pending'"
        " WHERE finding_state_id = $1",
        stack.finding_state_id(subject),
    )
    assert _solutions(stack, who, subject) == []


def test_a_closed_case_has_nothing_to_review(stack: UnclosableStack) -> None:
    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    assert _record(stack, who, _action(stack, subject), review_days=1).status_code == 201
    stack.close(subject)
    stack.tick(2 * DAY.total_seconds())
    who = stack.member(subject.organization, Role.COORDINATOR_SST)  # su sesión ya venció
    _mark(stack, subject)
    assert _due_events(stack, subject) == []
    assert all(
        item["finding_state_id"] != str(stack.finding_state_id(subject))
        for item in _solutions(stack, who, subject)
    )


def test_m_aparte_the_overdue_panel_counts_it_inside(stack: UnclosableStack) -> None:
    subject = stack.overdue()
    coordinator = stack.member(subject.organization, Role.COORDINATOR_SST)
    manager = stack.member(subject.organization, Role.PLANT_MANAGER)
    place = subject.organization
    path = f"/loop/overdue?plant_id={place.plant_id}&zone_id={place.zone_id}"

    def zone() -> dict[str, Any]:
        (found,) = _get(stack, manager, path)["zones"]
        return dict(found)

    before = zone()
    assert _record(stack, coordinator, _action(stack, subject)).status_code == 201
    after = zone()
    assert after["overdue_count"] == before["overdue_count"]
    assert after["with_control_count"] == before["with_control_count"] + 1
    assert after["with_control_count"] <= after["overdue_count"]


def test_m_incerrable_nuevo_a_declaration_is_no_longer_accepted(stack: UnclosableStack) -> None:
    """La de verdad, no la que las pruebas usan para escribir las de antes."""
    from vigia_platform.loop.application.unclosable import UnclosableRejected, UnclosableService

    subject = stack.assigned()
    who = stack.member(subject.organization, Role.COORDINATOR_SST)
    before = stack.untouched(subject)
    service = stack.service_like(UnclosableService)
    with pytest.raises(UnclosableRejected) as rejected:
        stack.run(
            service.declare(
                stack.context(who),
                stack.finding_state_id(subject),
                evaluated_alternative="x" * 40,
                professional_license="LIC-1",
            )
        )
    assert rejected.value.detail_code.value == "loop_unclosable_no_longer_accepted"
    assert stack.untouched(subject) == before


def test_the_review_of_a_trial_control_is_not_told(stack: UnclosableStack) -> None:
    """«Cuenta desde» (A-152): el control se puso en el ensayo y su revisión cae después."""
    subject = stack.assigned()
    who, action = stack.member(subject.organization, Role.COORDINATOR_SST), _action(stack, subject)
    assert _record(stack, who, action, review_days=2).status_code == 201
    zone = subject.organization.zone_id
    count_from_tomorrow(stack.execute, zone, stack.now())
    try:
        stack.tick(3 * DAY.total_seconds())
        assert _mark(stack, subject) == 0
        assert _due_events(stack, subject) == []
    finally:
        count_everything(stack.execute, zone)
    _mark(stack, subject)
    assert len(_due_events(stack, subject)) == 1
