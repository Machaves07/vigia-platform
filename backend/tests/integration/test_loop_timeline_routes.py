"""La ficha de vida del hallazgo: ``GET /loop/findings/{finding_state_id}/timeline`` (TASK-585;
O-11 y O-12; BR-LAZ-01, 06, 09, 12, 39, 46 y 112).

Sobre PostgreSQL 16 real como ``vigia_app`` y la aplicación real: la pila de acciones
(``tests/loop_actions_support``: clasificación, acción, evidencia, cierre y reapertura por sus
rutas y servicios reales, con la política de texto libre de producción) más el detalle con los
puertos reales de U-03 contados (``DetailPorts``) y la ficha de vida con ``LectorExpediente``.

- **Ciclo completo**: recibido, clasificación, acción, dos evidencias, vencimiento, cierre
  firmado, causa raíz y reapertura (con su acción nueva): un hito por registro del sujeto, en
  orden de expediente, con su ``record_id`` (oráculo: el expediente leído como superusuario).
- **Una sola auditoría**: cada petición deja exactamente **una** entrada de auditoría
  (``ledger_detail_read``, con el hallazgo como recurso), también con 50 evidencias; y a la vez,
  cada una de cinco peticiones simultáneas deja la suya.
- **Alcance**: zona hermana, otra planta, otra organización, sin ``findings.read``, el
  instalador bajo concesión y una zona sin compuerta de uso aprobada en el instante del hecho:
  ``not_found`` igual que un hallazgo inexistente, sin leer el expediente ni auditar una
  lectura; sin compuerta legible, el 503 del detalle. Con alcance de la zona o de la planta, 200.
- **Unipersonal**: todas las horas y los tiempos entre hitos salen de las horas agregadas.
- **Plazo de clasificación** (el caso del 22-11): la configuración creada **después** de la
  clasificación no cambia el plazo; ``met`` coincide con el numerador de la métrica de BR-LAZ-112
  sobre el mismo expediente.
- **Adjuntos del cierre** (TASK-609): una evidencia con un JPG y un PDF y su cierre traen sus
  referencias (``attachment_id``, tipo y tamaño) en orden, sin repetir y sin suma ni nombre de
  archivo; por las rutas reales, el cierre cita los PNG verificados de la evidencia; con 50
  adjuntos, una sola entrada de auditoría y ninguna ``closure_attachment_read_granted``.

Solo datos generados. Las marcas salen del reloj simulado, que arranca en la hora de la base
(retro 14); topes de las esperas de la base: 60 s (retro 15).
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.api_support import World
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import IngestedSubject, LoopOrganization, RealPorts
from tests.loop_actions_support import ActionsStack, Who, actions_stack
from tests.loop_classification_support import SAME_ORIGIN
from tests.loop_detail_support import DetailEvidenceStore, DetailPorts
from vigia_platform.accreditation.metrics.compute import compute_metrics
from vigia_platform.accreditation.metrics.model import MetricValue
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.fleet.application.finding_photos import FindingPhotos
from vigia_platform.fleet.application.inventory_read import FleetInventory
from vigia_platform.identity.adapters.authz_store import LedgerProviderQueryLedger
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME
from vigia_platform.ledger.application import reader as reader_module
from vigia_platform.ledger.application.audit_writer import AuditOperation, ResourceRef
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.ledger.application.evidence_read import EvidenceService as LedgerEvidence
from vigia_platform.ledger.application.reader import (
    LectorExpediente,
    LedgerQueryInvalid,
    SubjectRef,
)
from vigia_platform.ledger.application.writer import Receipt, RecordScope
from vigia_platform.loop.adapters.http.attachment_routes import ATTACHMENTS_STATE_KEY
from vigia_platform.loop.adapters.http.findings_routes import DETAIL_PATH
from vigia_platform.loop.adapters.http.services import LOOP_STATE_KEY, LoopHttp
from vigia_platform.loop.adapters.http.timeline_routes import TIMELINE_PATH
from vigia_platform.loop.application.detail import FindingDetailService
from vigia_platform.loop.application.inbox import InboxService
from vigia_platform.loop.application.timeline import FindingTimelineService
from vigia_platform.loop.calendar import month_bounds, period_of
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.domain.enums import MetricKey, MetricStatus, MetricUnit
from vigia_platform.loop.domain.time_aggregation import GRID_ORIGIN
from vigia_platform.shared.api.errors import DEFAULT_RETRY_AFTER_SECONDS
from vigia_platform.shared.api.labels import PlatformLabels
from vigia_platform.shared.api.middleware import ContextAuthorizer
from vigia_platform.shared.context import Role, ScopeLevel
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

_WINDOW: Final = 60
_STRIP: Final = frozenset({"correlation_id"})
_CONFIGURATION_REASON: Final = "Ajuste del plazo acordado en el comité de seguridad de la planta"
_ANALYSIS: Final = {
    "root_cause_category": "engineering",
    "root_cause_statement": "El trazado de la zona mezcla los flujos de carga y de paso",
    "conclusion": "Separar físicamente los flujos con un resguardo fijo en el acceso",
}


@dataclass
class TimelineStack:
    actions: ActionsStack
    ports: DetailPorts
    client: httpx.AsyncClient

    def get(self, who: Who, finding_state_id: uuid.UUID | str) -> httpx.Response:
        cookie, concession = who
        headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={cookie.value}"}
        if concession is not None:
            headers["X-Vigia-Concession"] = str(concession)
        path = TIMELINE_PATH.format(finding_state_id=finding_state_id)
        response: httpx.Response = self.actions.run(self.client.get(path, headers=headers))
        return response

    def audit_entries(self, organization: LoopOrganization) -> list[dict[str, Any]]:
        """**Todas** las entradas de auditoría de la organización, en orden de la cadena."""
        return [
            dict(row)
            for row in self.actions.fetch(
                "SELECT operation, outcome, actor_id, scope_plant_id, scope_zone_id,"
                " resource_kind, resource_id, result_count FROM shared.audit_entry"
                " WHERE organization_id = $1 ORDER BY chain_sequence",
                organization.organization_id,
            )
        ]

    def occupancy(self, finding_state_id: uuid.UUID, single: bool) -> None:
        self.actions.execute(
            "UPDATE loop.finding_state SET single_occupancy_zone = $2,"
            " aggregation_window_minutes = $3 WHERE finding_state_id = $1",
            finding_state_id,
            single,
            _WINDOW,
        )


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[TimelineStack]:
    with actions_stack(postgres_endpoint, "loop_timeline_routes") as built:
        world = built.world
        authz = world.stack.authz
        clock = authz.sessions.clock
        audit = authz.sessions.audit
        database = built.database
        queries = catalog_query_ports(database)
        fleet = FleetInventory(
            database=database,
            authorizer=authz.authorizer,
            audit=audit,
            clock=clock,
            provider_organization_id=authz.provider_organization_id,
        )
        coverage = CoverageService(database=database, audit=audit, clock=clock)
        ports = DetailPorts(
            wrapped=RealPorts(
                catalog=queries.catalog, gates=queries.gates, coverage=coverage, fleet=fleet
            )
        )
        detail = FindingDetailService(
            database=database,
            authorizer=authz.authorizer,
            reader=LectorExpediente(database=database, audit=audit, clock=clock),
            evidence=LedgerEvidence(
                database=database,
                audit=audit,
                storage=DetailEvidenceStore(world.stack.storage, clock),
            ),
            catalog=ports,
            gates=ports,
            fleet=ports,
            coverage=ports,
            photos=FindingPhotos(database=database, clock=clock),
        )
        timeline = FindingTimelineService(
            subjects=detail,
            reader=LectorExpediente(database=database, audit=audit, clock=clock),
            timezones=PostgresLoopConfigurationRepository(database),
        )
        app = World(clock=clock).app(
            runtime={
                "sessions": authz.contexts,
                "authorizer": ContextAuthorizer(
                    audit=authz.audit,
                    provider_organization_id=authz.provider_organization_id,
                    provider_queries=LedgerProviderQueryLedger(built.writer),
                    clock=clock,
                ),
                "state": {
                    LOOP_STATE_KEY: LoopHttp(
                        configuration=built.configuration,
                        classification=built.classification,
                        actions=built.actions,
                        evidence=built.evidence,
                        closure=built.closure,
                        reopening=built.reopening,
                        detail=detail,
                        timeline=timeline,
                        inbox=InboxService(database=database, authorizer=authz.authorizer),
                    ),
                    ATTACHMENTS_STATE_KEY: built.attachments,
                },
            },
        )
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=60.0
        )
        # Las peticiones de la pila de acciones van también por esta aplicación.
        actions = dataclasses.replace(built, client=client)
        try:
            yield TimelineStack(actions, ports, client)
        finally:
            built.run(client.aclose())


@pytest.fixture(autouse=True)
def _healthy(stack: TimelineStack) -> Iterator[None]:
    stack.ports.reset()
    yield
    stack.ports.reset()


@pytest.fixture
def coordinator(stack: TimelineStack) -> Who:
    return stack.actions.member(stack.actions.world.a)


def _ok(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _without(response: httpx.Response) -> tuple[int, dict[str, Any]]:
    return response.status_code, {k: v for k, v in response.json().items() if k not in _STRIP}


def _oracle(stack: TimelineStack, subject: IngestedSubject) -> list[tuple[str, str]]:
    """``(record_id, record_type)`` de cada registro del sujeto, en orden de cadena."""
    records = [
        (str(subject.record_id), "finding_received"),
        *[
            (str(r["record_id"]), str(r["record_type"]))
            for r in stack.actions.subject_records(subject)
        ],
    ]
    return records


def _analysis(stack: TimelineStack, subject: IngestedSubject) -> None:
    """``root_cause_analysis`` firmado por el escritor real (la ruta guiada la prueba TASK-315)."""
    world = stack.actions.world.stack
    stack.actions.write_record(
        subject,
        "root_cause_analysis",
        {
            "analysis_id": str(world.uuid7()),
            "subject_kind": subject.subject_kind,
            "subject_id": str(subject.subject_id),
            "anchor_record_id": str(subject.record_id),
            "why_steps": [
                {
                    "step_index": 1,
                    "statement": "La carretilla cruzó el pasillo peatonal con la estación activa",
                    "evidence_refs": [],
                }
            ],
            "cause_effect_branches": [],
            **_ANALYSIS,
            "state": "signed",
            "assistant": {"used": False},
            "signer": {
                "user_id": str(world.authz.operator_id),
                "display_name": "Coordinación SST sintética",
                "professional_license": "LIC-SST-0001",
            },
            "signed_at": format_timestamp(world.now()),
        },
    )


def _full_cycle(stack: TimelineStack, coordinator: Who) -> tuple[IngestedSubject, uuid.UUID]:
    """Recibido → clasificación → acción → 2 evidencias → vencimiento → cierre firmado → causa
    raíz → reapertura (con su acción nueva), todo por los caminos reales."""
    actions = stack.actions
    assignee = actions.user(actions.world.a)
    finding, action_id = actions.with_evidence(coordinator, assignee)
    # Otro hallazgo de la misma zona, con su clasificación, entre los registros del primero.
    actions.opened()
    second = actions.add_evidence(coordinator, action_id, actions.evidence_body())
    assert second.status_code == 201, second.text
    (row,) = actions.action_rows(finding)
    actions.write_overdue(finding, row)
    closed = actions.close(coordinator, finding, actions.closure_body())
    assert closed.status_code == 201, closed.text
    _analysis(stack, finding)
    reopened = actions.reopen(coordinator, finding, actions.reopening_body(assignee))
    assert reopened.status_code == 201, reopened.text
    return finding, action_id


# --- el ciclo completo ---------------------------------------------------------------------------


def test_the_full_cycle_has_one_milestone_per_record_in_ledger_order(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding, action_id = _full_cycle(stack, coordinator)
    finding_state_id = stack.actions.finding_state_id(finding)
    stack.occupancy(finding_state_id, False)
    body = _ok(stack.get(coordinator, finding_state_id))
    milestones = body["milestones"]
    assert [(m["record_id"], m["record_type"]) for m in milestones] == _oracle(stack, finding)
    assert [m["kind"] for m in milestones] == [
        "finding_received",
        "classification",
        "action_assigned",
        "action_evidence_added",
        "action_evidence_added",
        "action_overdue",
        "closure",
        "root_cause_analysis",
        "reopening",
        "action_assigned",
    ]
    sequences = [m["chain_sequence"] for m in milestones]
    assert sequences == sorted(sequences) and len(set(sequences)) == len(sequences)
    assert body["finding_state_id"] == str(finding_state_id)
    assert body["lifecycle_state"] == "action_assigned"
    assert body["truncated"] is False
    # Plazos: la acción vencida antes del cierre, fuera de plazo; la nueva, abierta.
    actions = [m for m in milestones if m["kind"] == "action_assigned"]
    assert [a["deadline"]["met"] for a in actions] == [False, None]
    (first,) = [m for m in milestones if m["kind"] == "classification"]
    # El valor depende del reloj compartido del módulo; el resumen dice lo mismo que el hito (la
    # regla y su borde los prueban tests/unit/test_loop_timeline.py y los dos casos del 22-11).
    assert isinstance(first["deadline"]["met"], bool)
    assert body["summary"]["classification_met"] is first["deadline"]["met"]
    # Quién: el rol en uso de quien clasificó, asignó y reabrió; nadie en lo del nodo y la tarea.
    by_kind = {m["kind"]: m for m in milestones}
    assert by_kind["finding_received"]["actor"] is None
    assert by_kind["action_overdue"]["actor"] is None
    assert by_kind["classification"]["actor"]["role_in_use"] == "coordinator_sst"
    assert by_kind["closure"]["details"]["professional_license"] == "LIC-SST-0001"
    assert by_kind["root_cause_analysis"]["details"]["root_cause_category"] == "engineering"
    assert actions[0]["details"]["action_type"] == "engineering"
    assert by_kind["reopening"]["details"]["from_state"] == "closed"
    assert body["summary"]["closed_at"] is None  # reabierto
    assert str(action_id) not in {a["record_id"] for a in actions}


# --- O-16: el responsable de cada acción en el detalle y el lazo ----------------------------------

_ACTION_FIELDS: Final = frozenset(
    {
        "action_id",
        "record_id",
        "action_type",
        "action_description",
        "expected_outcome",
        "state",
        "assigned_at",
        "due_at",
        "counts_as_overdue",
        "root_cause_analysis_id",
        "assignee_display_name",
    }
)
"""Los campos de ``ActionOut``: del responsable, solo su nombre visible (nunca su ``user_id``)."""
_FIRST_NAME: Final = "Persona de prueba (line_manager)"
_SECOND_NAME: Final = "Persona de prueba (plant_manager)"


def _named(stack: TimelineStack, role: Role, display_name: str) -> uuid.UUID:
    """Un responsable posible con un nombre visible sintético y literal."""
    user = stack.actions.user(stack.actions.world.a, role)
    stack.actions.execute(
        "UPDATE identity.user_account SET display_name = $2 WHERE user_id = $1",
        user,
        display_name,
    )
    return user


def _detail_actions(
    stack: TimelineStack, who: Who, finding_state_id: uuid.UUID
) -> list[dict[str, Any]]:
    response = stack.actions.get(who, DETAIL_PATH.format(finding_state_id=finding_state_id))
    actions: list[dict[str, Any]] = _ok(response)["actions"]
    return actions


def _reassigned(stack: TimelineStack, coordinator: Who) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Un hallazgo con una acción de ``first`` sustituida por otra de ``second``."""
    first = _named(stack, Role.LINE_MANAGER, _FIRST_NAME)
    second = _named(stack, Role.PLANT_MANAGER, _SECOND_NAME)
    finding, old = stack.actions.assigned(coordinator, first)
    response = stack.actions.assign(
        coordinator,
        finding,
        stack.actions.action_body(second, supersedes_action_id=str(old)),
    )
    assert response.status_code == 201, response.text
    return stack.actions.finding_state_id(finding), first, second


def test_each_action_of_the_detail_names_its_assignee_and_never_its_id(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding_state_id, first, second = _reassigned(stack, coordinator)
    stack.occupancy(finding_state_id, False)
    actions = _detail_actions(stack, coordinator, finding_state_id)
    assert [(a["state"], a["assignee_display_name"]) for a in actions] == [
        ("superseded", _FIRST_NAME),
        ("assigned", _SECOND_NAME),
    ]
    for action in actions:
        assert set(action) == _ACTION_FIELDS
        assert {str(first), str(second)}.isdisjoint(action.values())
    # El mismo nombre que la ficha de vida guarda como instantánea al asignar (TASK-585).
    milestones = _ok(stack.get(coordinator, finding_state_id))["milestones"]
    assert [
        m["details"]["assignee_display_name"] for m in milestones if m["kind"] == "action_assigned"
    ] == [_FIRST_NAME, _SECOND_NAME]


def test_a_deactivated_assignee_keeps_its_name_in_the_detail(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding_state_id, first, _ = _reassigned(stack, coordinator)
    stack.actions.deactivate(first)
    actions = _detail_actions(stack, coordinator, finding_state_id)
    assert [a["assignee_display_name"] for a in actions] == [_FIRST_NAME, _SECOND_NAME]


def test_in_a_single_occupancy_zone_the_assignee_is_named_and_the_times_stay_aggregated(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding_state_id, _, _ = _reassigned(stack, coordinator)
    stack.occupancy(finding_state_id, True)
    actions = _detail_actions(stack, coordinator, finding_state_id)
    assert [a["assignee_display_name"] for a in actions] == [_FIRST_NAME, _SECOND_NAME]
    marks = [a[key] for a in actions for key in ("assigned_at", "due_at")]
    assert all(_on_grid(mark) for mark in marks), marks


# --- una sola auditoría por petición -------------------------------------------------------------


def _evidence(
    stack: TimelineStack,
    subject: IngestedSubject,
    action_id: uuid.UUID,
    attachments: Sequence[Mapping[str, Any]] = (),
) -> uuid.UUID:
    """Una entrada ``action_evidence_added`` por el escritor real (la ruta limita a 20 por acción;
    aquí se prueba la lectura con muchas); su ``evidence_entry_id``."""
    world = stack.actions.world.stack
    stack.actions.tick()
    entry_id = world.uuid7()
    # Una entrada de evidencia no mueve el estado (no se «aplica»): basta con que se escriba.
    receipt, _ = stack.actions.world.write(
        subject.organization,
        "action_evidence_added",
        {
            "evidence_entry_id": str(entry_id),
            "action_id": str(action_id),
            "subject_id": str(subject.subject_id),
            "description": "Resguardo fijo revisado y anclado en el acceso de la zona",
            "performed_at": format_timestamp(world.now() - timedelta(hours=1)),
            "performed_by_role": "Técnico de mantenimiento",
            "attachments": [dict(attachment) for attachment in attachments],
            "added_by": {
                "user_id": str(world.authz.operator_id),
                "display_name": "Coordinación SST sintética",
                "role_in_use": "coordinator_sst",
            },
            "added_at": format_timestamp(world.now()),
        },
    )
    assert isinstance(receipt, Receipt), receipt
    return entry_id


def _one_entry(
    stack: TimelineStack, who: Who, subject: IngestedSubject, expected_count: int
) -> dict[str, Any]:
    organization = subject.organization
    finding_state_id = stack.actions.finding_state_id(subject)
    before = stack.audit_entries(organization)
    body = _ok(stack.get(who, finding_state_id))
    after = stack.audit_entries(organization)
    (entry,) = after[len(before) :]
    assert entry["operation"] == "ledger_detail_read"
    assert entry["outcome"] == "success"
    assert (entry["resource_kind"], entry["resource_id"]) == ("finding", finding_state_id)
    assert entry["scope_zone_id"] == organization.zone_id
    assert entry["result_count"] == expected_count == len(body["milestones"])
    assert entry["actor_id"] == stack.actions.context(who).actor.id
    return body


def test_each_request_leaves_exactly_one_audit_entry_also_with_fifty_evidences(
    stack: TimelineStack, coordinator: Who
) -> None:
    actions = stack.actions
    finding, action_id = actions.assigned(coordinator, actions.user(actions.world.a))
    _one_entry(stack, coordinator, finding, 3)
    for _ in range(50):
        _evidence(stack, finding, action_id)
    body = _one_entry(stack, coordinator, finding, 53)
    assert [m["kind"] for m in body["milestones"]].count("action_evidence_added") == 50


def test_concurrent_requests_leave_one_audit_entry_each(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding, _ = stack.actions.assigned(coordinator, stack.actions.user(stack.actions.world.a))
    finding_state_id = stack.actions.finding_state_id(finding)
    organization = finding.organization
    before = len(stack.audit_entries(organization))
    cookie, _ = coordinator
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={cookie.value}"}
    path = TIMELINE_PATH.format(finding_state_id=finding_state_id)

    async def together() -> list[httpx.Response]:
        return list(
            await asyncio.gather(*(stack.client.get(path, headers=headers) for _ in range(5)))
        )

    responses = stack.actions.run(together())
    assert [r.status_code for r in responses] == [200] * 5
    bodies = [r.json()["milestones"] for r in responses]
    assert all(b == bodies[0] for b in bodies)
    added = stack.audit_entries(organization)[before:]
    assert [(e["operation"], e["resource_id"]) for e in added] == [
        ("ledger_detail_read", finding_state_id)
    ] * 5


# --- alcance -------------------------------------------------------------------------------------


def _denied(stack: TimelineStack, who: Who, finding: IngestedSubject) -> None:
    finding_state_id = stack.actions.finding_state_id(finding)
    organization = finding.organization
    reads = [
        e
        for e in stack.audit_entries(organization)
        if e["operation"] == "ledger_detail_read" and e["resource_id"] == finding_state_id
    ]
    stack.ports.reset()
    response = stack.get(who, finding_state_id)
    missing = stack.get(who, uuid.uuid4())
    assert _without(response) == _without(missing)
    assert (response.status_code, response.json()["code"]) == (404, "not_found")
    assert stack.ports.calls == {}
    assert [
        e
        for e in stack.audit_entries(organization)
        if e["operation"] == "ledger_detail_read" and e["resource_id"] == finding_state_id
    ] == reads


def _member(stack: TimelineStack, role: Role, level: ScopeLevel, scope: uuid.UUID) -> Who:
    return stack.actions.member(stack.actions.world.a, role, level, scope)


def test_findings_read_on_the_sibling_zone_does_not_see_the_timeline(stack: TimelineStack) -> None:
    finding = stack.actions.received()
    site = finding.organization.site
    who = _member(stack, Role.COORDINATOR_SST, ScopeLevel.ZONE, site.other_zone_id)
    _denied(stack, who, finding)


def test_findings_read_on_another_plant_does_not_see_the_timeline(stack: TimelineStack) -> None:
    finding = stack.actions.received()
    plant = stack.actions.world.add_plant(finding.organization)
    _denied(stack, _member(stack, Role.PLANT_MANAGER, ScopeLevel.PLANT, plant), finding)


def test_another_organization_without_the_key_or_under_concession_does_not_see_it(
    stack: TimelineStack,
) -> None:
    actions = stack.actions
    finding = actions.received()
    _denied(stack, actions.member(actions.world.b), finding)
    _denied(stack, actions.member(actions.world.a, Role.LINE_MANAGER), finding)
    _denied(stack, actions.member(actions.world.a, Role.ADMINISTRATOR), finding)
    _denied(stack, actions.installer(actions.world.a), finding)


def test_a_zone_without_an_approved_usage_gate_at_the_event_does_not_show_it(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding = stack.actions.received()
    finding_state_id = stack.actions.finding_state_id(finding)
    for status in ("pending", "revoked", None):
        stack.ports.reset()
        stack.ports.gate_status = status
        before = len(stack.audit_entries(finding.organization))
        response = stack.get(coordinator, finding_state_id)
        missing = stack.get(coordinator, uuid.uuid4())
        assert _without(response) == _without(missing)
        assert response.status_code == 404
        assert len(stack.audit_entries(finding.organization)) == before


def test_without_a_readable_gate_the_timeline_fails_closed_with_the_detail_503(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding = stack.actions.received()
    stack.ports.down.add("state_at")
    before = len(stack.audit_entries(finding.organization))
    response = stack.get(coordinator, stack.actions.finding_state_id(finding))
    assert response.status_code == 503, response.text
    body = response.json()
    assert body == {
        "code": "temporarily_unavailable",
        "detail_code": "loop_gate_state_unavailable",
        "message_es": PlatformLabels.load().label("api_error_code", "temporarily_unavailable"),
        "correlation_id": body["correlation_id"],
        "retry_after_seconds": DEFAULT_RETRY_AFTER_SECONDS,
    }
    assert dict(stack.ports.calls) == {"state_at": 1}
    assert len(stack.audit_entries(finding.organization)) == before


def test_findings_read_on_the_zone_or_the_plant_of_the_finding_sees_it(
    stack: TimelineStack,
) -> None:
    finding = stack.actions.received()
    site = finding.organization.site
    for who in (
        _member(stack, Role.COORDINATOR_SST, ScopeLevel.ZONE, site.zone_id),
        _member(stack, Role.PLANT_MANAGER, ScopeLevel.PLANT, site.plant_id),
    ):
        body = _ok(stack.get(who, stack.actions.finding_state_id(finding)))
        assert [m["record_id"] for m in body["milestones"]] == [str(finding.record_id)]


def test_an_unknown_query_parameter_is_invalid(stack: TimelineStack, coordinator: Who) -> None:
    finding = stack.actions.received()
    path = TIMELINE_PATH.format(finding_state_id=stack.actions.finding_state_id(finding))
    cookie, _ = coordinator
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={cookie.value}"}
    response = stack.actions.run(
        stack.client.get(f"{path}?zone_id={uuid.uuid4()}", headers=headers)
    )
    assert (response.status_code, response.json()["code"]) == (400, "invalid_request")


def test_the_response_is_not_stored(stack: TimelineStack, coordinator: Who) -> None:
    finding = stack.actions.received()
    response = stack.get(coordinator, stack.actions.finding_state_id(finding))
    assert response.headers["cache-control"] == "no-store"


# --- unipersonal ---------------------------------------------------------------------------------


def _on_grid(stamp: str) -> bool:
    moment = datetime.fromisoformat(stamp)
    return (moment - GRID_ORIGIN) % timedelta(minutes=_WINDOW) == timedelta(0)


def test_in_a_single_occupancy_zone_every_time_and_gap_is_aggregated(
    stack: TimelineStack, coordinator: Who
) -> None:
    finding, _ = _full_cycle(stack, coordinator)
    finding_state_id = stack.actions.finding_state_id(finding)
    stack.occupancy(finding_state_id, True)
    body = _ok(stack.get(coordinator, finding_state_id))
    assert (body["time_aggregated"], body["aggregation_window_minutes"]) == (True, _WINDOW)
    milestones = body["milestones"]
    marks = [
        *[m["at"] for m in milestones],
        *[m["deadline"]["due_at"] for m in milestones if m["deadline"] is not None],
        *[
            m["details"][key]
            for m in milestones
            for key in ("due_at", "performed_at", "review_due_at")
            if m["details"][key] is not None
        ],
        *[v for v in (body["summary"]["received_at"], body["summary"]["closed_at"]) if v],
        body["occurred_at"],
    ]
    assert len(marks) > len(milestones)
    assert all(_on_grid(mark) for mark in marks), marks
    window_ms = _WINDOW * 60_000
    gaps = [m["elapsed_ms_since_previous"] for m in milestones[1:]]
    assert all(gap is not None and gap % window_ms == 0 for gap in gaps), gaps


# --- el plazo de clasificación: el caso del 22-11 ------------------------------------------------


def _metric_numerator(stack: TimelineStack, organization: LoopOrganization) -> tuple[int, int]:
    """El numerador y el denominador de BR-LAZ-112 sobre el expediente real de la planta."""
    records = stack.actions.world.ledger_records(organization)
    (reception,) = [r for r in records if r.record_type == "finding_received"]
    (row,) = stack.actions.fetch(
        "SELECT timezone FROM identity.plant WHERE plant_id = $1", organization.plant_id
    )
    timezone = str(row["timezone"])
    start, end = month_bounds(timezone, period_of(reception.received_at, timezone))
    later = max(r.received_at for r in records) + timedelta(days=60)
    previous = start - timedelta(days=31)
    values = compute_metrics(
        records,
        organization_id=organization.organization_id,
        plant_id=organization.plant_id,
        zone_id=organization.zone_id,
        start=start,
        end=max(end, later),
        previous_start=previous,
        cutoff=max(end, later),
        timezone=timezone,
        approved=True,
        adoption_count=0,
        exposure=MetricValue(
            key=MetricKey.EXPOSURE,
            status=MetricStatus.COMPUTED,
            unit=MetricUnit.MINUTES,
            value=0.0,
            excluded_unclosable_count=0,
        ),
    )
    (metric,) = [v for v in values if v.key is MetricKey.CLASSIFIED_IN_TIME]
    assert metric.numerator is not None and metric.denominator is not None
    return metric.numerator, metric.denominator


def _answer_last_day(stack: TimelineStack, organization: Any, finding: Any) -> str | None:
    """El último día para responder que dice la bandeja (A-141)."""
    actions = stack.actions
    cookie, _ = actions.member(organization)
    headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={cookie.value}"}
    body = _ok(actions.run(stack.client.get("/loop/findings", headers=headers)))
    (item,) = [
        each
        for each in body["items"]
        if each["finding_state_id"] == str(actions.finding_state_id(finding))
    ]
    day: str | None = item["answer_last_day"]
    return day


def _last_day(stack: TimelineStack, organization: Any, due_at: str) -> str:
    """El último día entero antes del fin exclusivo de la ficha, en la planta."""
    (plant,) = stack.actions.world.stack.fetch(
        "SELECT timezone FROM identity.plant WHERE plant_id = $1", organization.plant_id
    )
    last = datetime.fromisoformat(due_at) - timedelta(seconds=1)
    return last.astimezone(ZoneInfo(plant["timezone"])).date().isoformat()


def test_a_configuration_created_after_the_classification_never_moves_its_deadline(
    stack: TimelineStack,
) -> None:
    """El 22-11: la configuración del lazo de la planta nació dos minutos después de la
    clasificación. Aquí la clasificación llega ocho días después (fuera de los 3 días hábiles de
    fábrica) y la configuración, creada después, da 30: la ficha sigue diciendo «fuera de plazo»
    y coincide con la métrica."""
    actions = stack.actions
    organization = actions.world.organization()  # una planta sin configuración del lazo
    finding = actions.received(organization)
    listed = _answer_last_day(stack, organization, finding)
    actions.tick(8 * 24 * 3600)
    actions.classify(finding)
    actions.tick(167)
    actions.run(
        actions.configuration.change(
            actions.context(actions.member(organization, Role.PLANT_MANAGER)),
            organization.plant_id,
            integers={"classification_deadline_business_days": 30},
            business_calendar=None,
            reason=_CONFIGURATION_REASON,
        )
    )
    who = actions.member(organization)
    body = _ok(stack.get(who, actions.finding_state_id(finding)))
    (classification,) = [m for m in body["milestones"] if m["kind"] == "classification"]
    assert classification["deadline"]["met"] is False
    assert body["summary"]["classification_met"] is False
    assert listed == _last_day(stack, organization, classification["deadline"]["due_at"])
    # Los dos cambios de configuración (la versión 1 de fábrica y la 2) son posteriores y de la
    # planta: no son hitos del hallazgo.
    assert [m["kind"] for m in body["milestones"]] == ["finding_received", "classification"]
    assert _metric_numerator(stack, organization) == (0, 1)
    # La columna de la proyección sigue nula: ningún código la rellena (O-12); la ficha no la usa.
    row = actions.world.finding_state(finding)
    assert row is not None and row["classified_within_deadline"] is None


def test_a_configuration_before_the_reception_sets_the_deadline(stack: TimelineStack) -> None:
    actions = stack.actions
    # La recepción lleva la hora de la base; el cambio, la del reloj simulado, que solo va unas
    # décimas por delante: en una máquina lenta la hora real lo alcanza. Aquí va un día por delante.
    (row,) = actions.fetch("SELECT now() AS at")
    actions.tick(max(0.0, (row["at"] - actions.now()).total_seconds()) + 24 * 3600)
    organization = actions.world.organization()
    actions.run(
        actions.configuration.change(
            actions.context(actions.member(organization, Role.PLANT_MANAGER)),
            organization.plant_id,
            integers={"classification_deadline_business_days": 30},
            business_calendar=None,
            reason=_CONFIGURATION_REASON,
        )
    )
    actions.tick()
    finding = actions.received(organization)
    # La recepción lleva la hora de la base, y el cambio, la del reloj simulado, que va por delante:
    # aquí tiene que ser anterior, como lo es en la cadena.
    actions.execute(
        "UPDATE loop.plant_loop_configuration SET changed_at = now() - interval '1 day'"
        " WHERE plant_id = $1",
        organization.plant_id,
    )
    listed = _answer_last_day(stack, organization, finding)
    actions.tick()
    actions.run(
        actions.configuration.change(
            actions.context(actions.member(organization, Role.PLANT_MANAGER)),
            organization.plant_id,
            integers={"classification_deadline_business_days": 5},
            business_calendar=None,
            reason=_CONFIGURATION_REASON,
        )
    )
    # La proyección ya no sabe con qué plazo se recibió: la bandeja no da uno equivocado.
    assert _answer_last_day(stack, organization, finding) is None
    actions.tick(8 * 24 * 3600)
    actions.classify(finding)
    # Un coordinador con alcance solo de zona ve la regla de su planta (la de 30 días).
    who = actions.member(
        organization, Role.COORDINATOR_SST, ScopeLevel.ZONE, organization.site.zone_id
    )
    body = _ok(stack.get(who, actions.finding_state_id(finding)))
    (classification,) = [m for m in body["milestones"] if m["kind"] == "classification"]
    assert classification["deadline"]["met"] is True
    assert _metric_numerator(stack, organization) == (1, 1)
    assert listed == _last_day(stack, organization, classification["deadline"]["due_at"])
    # Ya respondida, no hay plazo que decir.
    assert _answer_last_day(stack, organization, finding) is None
    due = datetime.fromisoformat(classification["deadline"]["due_at"])
    reception = datetime.fromisoformat(body["summary"]["received_at"])
    assert due - reception > timedelta(days=30)
    assert due.tzinfo is not None and due.utcoffset() == timedelta(0)
    assert reception.astimezone(UTC) == reception


# --- la lectura del expediente, sin la ruta: cada filtro de subject_history ----------------------


def _reader(stack: TimelineStack) -> LectorExpediente:
    authz = stack.actions.world.stack.authz
    return LectorExpediente(
        database=stack.actions.database, audit=authz.sessions.audit, clock=authz.sessions.clock
    )


def _subject(stack: TimelineStack, finding: IngestedSubject) -> SubjectRef:
    site = finding.organization.site
    return SubjectRef(
        plant_id=site.plant_id,
        zone_id=site.zone_id,
        subject_id=finding.subject_id,
        anchor_record_id=finding.record_id,
        resource=ResourceRef("finding", stack.actions.finding_state_id(finding)),
    )


def _history(
    stack: TimelineStack,
    who: Who,
    finding: IngestedSubject,
    *,
    limit: int = 500,
    preceding: tuple[str, ...] = (),
) -> Any:
    return stack.actions.run(
        _reader(stack).subject_history(
            stack.actions.context(who),
            _subject(stack, finding),
            limit=limit,
            preceding_types=preceding,
        )
    )


def _write_in_zone(
    stack: TimelineStack, finding: IngestedSubject, zone_id: uuid.UUID, action_id: str
) -> uuid.UUID:
    """Una entrada de evidencia que cita al sujeto pero escrita en **otra** zona de su planta."""
    world = stack.actions.world
    organization = finding.organization
    context = world.context(organization)
    database = world.stack.primary.database
    writer = world.stack.primary.writer
    world.stack.tick()
    content = {
        "evidence_entry_id": str(world.stack.uuid7()),
        "action_id": action_id,
        "subject_id": str(finding.subject_id),
        "description": "Resguardo fijo revisado y anclado en el acceso de la zona",
        "performed_at": format_timestamp(world.stack.now() - timedelta(hours=1)),
        "performed_by_role": "Técnico de mantenimiento",
        "attachments": [],
        "added_by": {
            "user_id": str(world.stack.authz.operator_id),
            "display_name": "Coordinación SST sintética",
            "role_in_use": "coordinator_sst",
        },
        "added_at": format_timestamp(world.stack.now()),
    }

    async def run() -> Any:
        async with database.transaction(context) as transaction:
            return await writer.write(
                context,
                "action_evidence_added",
                content,
                scope=RecordScope(plant_id=organization.plant_id, zone_id=zone_id),
                transaction=transaction,
            )

    receipt = world.stack.run(run())
    assert isinstance(receipt, Receipt), receipt
    return receipt.record_id


def test_the_reader_returns_only_the_subject_records_of_its_zone(
    stack: TimelineStack, coordinator: Who
) -> None:
    actions = stack.actions
    finding, action_id = actions.assigned(coordinator, actions.user(actions.world.a))
    actions.opened()  # otro hallazgo de la zona, con su clasificación
    stray = _write_in_zone(stack, finding, finding.organization.site.other_zone_id, str(action_id))
    history = _history(stack, coordinator, finding)
    assert history is not None
    ids = [str(r.record_id) for r in history.records]
    assert ids == [record_id for record_id, _ in _oracle(stack, finding) if record_id != str(stray)]
    assert str(stray) not in ids
    assert len(ids) == 3  # recibido, clasificación y acción
    assert history.truncated is False


def test_the_reader_does_not_see_a_subject_outside_the_scope_and_audits_it_empty(
    stack: TimelineStack,
) -> None:
    actions = stack.actions
    finding = actions.received()
    site = finding.organization.site
    who = _member(stack, Role.COORDINATOR_SST, ScopeLevel.ZONE, site.other_zone_id)
    before = len(stack.audit_entries(finding.organization))
    assert _history(stack, who, finding) is None
    (entry,) = stack.audit_entries(finding.organization)[before:]
    assert (entry["operation"], entry["result_count"]) == ("ledger_detail_read", 0)
    assert (entry["scope_plant_id"], entry["scope_zone_id"]) == (None, None)
    assert entry["resource_id"] == actions.finding_state_id(finding)
    # Con el alcance de la zona del hallazgo, sí.
    own = _member(stack, Role.COORDINATOR_SST, ScopeLevel.ZONE, site.zone_id)
    seen = _history(stack, own, finding)
    assert seen is not None and [r.record_id for r in seen.records] == [finding.record_id]


def test_the_reader_caps_the_subject_records_and_says_truncated(
    stack: TimelineStack, coordinator: Who
) -> None:
    actions = stack.actions
    finding, _ = actions.assigned(coordinator, actions.user(actions.world.a))
    capped = _history(stack, coordinator, finding, limit=2)
    assert capped is not None
    assert [r.record_type for r in capped.records] == ["finding_received", "classification"]
    assert capped.truncated is True
    exact = _history(stack, coordinator, finding, limit=3)
    assert exact is not None and (len(exact.records), exact.truncated) == (3, False)


def _configure(
    stack: TimelineStack, organization: LoopOrganization, plant_id: uuid.UUID, days: int = 7
) -> None:
    """Un cambio real del plazo (un valor igual al vigente no escribe nada)."""
    actions = stack.actions
    actions.tick()
    actions.run(
        actions.configuration.change(
            actions.context(actions.member(organization, Role.PLANT_MANAGER)),
            plant_id,
            integers={"classification_deadline_business_days": days},
            business_calendar=None,
            reason=_CONFIGURATION_REASON,
        )
    )


def test_the_reader_brings_only_the_plant_configuration_before_the_reception(
    stack: TimelineStack,
) -> None:
    actions = stack.actions
    organization = actions.world.organization()
    _configure(stack, organization, organization.plant_id)  # antes: cuenta
    _configure(stack, organization, actions.world.add_plant(organization))  # otra planta
    finding = actions.received(organization)
    _configure(stack, organization, organization.plant_id, days=9)  # después: no cuenta
    records = actions.world.ledger_records(organization)
    (reception,) = [r for r in records if r.record_id == finding.record_id]
    expected = [
        r.record_id
        for r in records
        if r.record_type == "loop_configuration_changed"
        and r.chain_sequence < reception.chain_sequence
    ]
    assert len(expected) == 2  # la versión 1 de fábrica y el cambio
    later = [
        r
        for r in records
        if r.record_type == "loop_configuration_changed"
        and r.chain_sequence > reception.chain_sequence
    ]
    assert len(later) == 1  # el cambio posterior existe en el expediente y no debe llegar
    who = actions.member(organization)
    history = _history(stack, who, finding, preceding=("loop_configuration_changed",))
    assert history is not None and history.preceding_complete is True
    assert [r.record_id for r in history.preceding] == expected
    # Sin tipos pedidos, nada de planta; con otro tipo, solo ese (aquí ninguno).
    plain = _history(stack, who, finding)
    assert plain is not None and plain.preceding == ()
    # Un tipo fuera de la lista cerrada del lector no se lee (esta lectura salta el alcance).
    with pytest.raises(LedgerQueryInvalid):
        _history(stack, who, finding, preceding=("export_produced",))


def test_the_reader_drops_the_configuration_when_it_exceeds_its_cap(
    stack: TimelineStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    actions = stack.actions
    organization = actions.world.organization()
    _configure(stack, organization, organization.plant_id)
    finding = actions.received(organization)
    monkeypatch.setattr(reader_module, "MAX_PRECEDING_RECORDS", 1)
    who = actions.member(organization)
    history = _history(stack, who, finding, preceding=("loop_configuration_changed",))
    assert history is not None
    assert (history.preceding_complete, history.preceding) == (False, ())
    # La ficha no inventa la regla: sin la configuración completa, el plazo no se sabe.
    actions.classify(finding)
    body = _ok(stack.get(who, actions.finding_state_id(finding)))
    (classification,) = [m for m in body["milestones"] if m["kind"] == "classification"]
    assert classification["deadline"] is None
    assert body["summary"]["classification_met"] is None


def _write_plain(
    stack: TimelineStack, subject: IngestedSubject, record_type: str, content: dict[str, Any]
) -> uuid.UUID:
    """Un registro del lazo por el escritor real, sin proyección (la ficha lee el expediente)."""
    stack.actions.tick()
    receipt, _ = stack.actions.world.write(subject.organization, record_type, content, apply=False)
    assert isinstance(receipt, Receipt), receipt
    return receipt.record_id


def test_a_detection_and_its_queue_resolution_are_milestones(
    stack: TimelineStack, coordinator: Who
) -> None:
    """``detection_id`` cita al sujeto en la detección y en su resolución de la cola."""
    actions = stack.actions
    detection = actions.in_review()
    world = actions.world.stack
    document = detection.document
    resolution = _write_plain(
        stack,
        detection,
        "review_resolution",
        {
            "resolution_id": str(world.uuid7()),
            "detection_id": str(detection.subject_id),
            "anchor_record_id": str(detection.record_id),
            "outcome": "review_confirmed",
            "reason_category": "real_coexistence",
            "reason_text": "Coexistencia sintética confirmada al revisar la detección de la zona",
            "max_confidence": 0.4,
            "review_threshold": 0.3,
            "publication_threshold": 0.6,
            "review_reason": "low_confidence",
            "family": document["family"],
            "standard": document["standard"],
            "zone_id": str(detection.organization.zone_id),
            "resolved_by": {
                "user_id": str(world.authz.operator_id),
                "display_name": "Revisión sintética de la cola",
                "role_in_use": "coordinator_sst",
            },
            "resolved_at": format_timestamp(world.now()),
        },
    )
    finding_state_id = actions.finding_state_id(detection)
    stack.occupancy(finding_state_id, False)
    body = _ok(stack.get(coordinator, finding_state_id))
    assert [(m["kind"], m["record_type"], m["record_id"]) for m in body["milestones"]] == [
        ("other", "detection_for_review_received", str(detection.record_id)),
        ("review_resolution", "review_resolution", str(resolution)),
    ]
    resolved = body["milestones"][1]
    assert resolved["actor"] == {
        "role_in_use": "coordinator_sst",
        "display_name": "Revisión sintética de la cola",
    }
    assert (resolved["details"]["outcome"], resolved["deadline"]) == ("review_confirmed", None)
    assert body["subject_kind"] == "detection"


def test_a_late_segment_is_a_milestone_without_its_exact_delay(
    stack: TimelineStack, coordinator: Who
) -> None:
    """``episode_id`` cita al episodio en el tramo tardío; en zona unipersonal, su hora agregada y
    ni su índice ni su retraso (reconstruirían la hora exacta)."""
    actions = stack.actions
    finding = actions.received()
    late = _write_plain(
        stack,
        finding,
        "late_segment_attached",
        {
            "segment_record_id": str(uuid.uuid4()),
            "episode_id": str(finding.subject_id),
            "segment_index": 1,
            "previous_segment_record_id": str(finding.record_id),
            "received_at": format_timestamp(actions.now()),
            "episode_state_at_arrival": "received",
            "reopened_loop": False,
            "delay_ms": 3_456_789,
        },
    )
    finding_state_id = actions.finding_state_id(finding)
    stack.occupancy(finding_state_id, True)
    body = _ok(stack.get(coordinator, finding_state_id))
    assert [(m["kind"], m["record_id"]) for m in body["milestones"]] == [
        ("finding_received", str(finding.record_id)),
        ("late_segment_attached", str(late)),
    ]
    segment = body["milestones"][1]
    assert _on_grid(segment["at"]), segment["at"]
    assert segment["elapsed_ms_since_previous"] % (_WINDOW * 60_000) == 0
    assert {k: v for k, v in segment["details"].items() if v is not None} == {}
    assert "delay_ms" not in segment["details"] and "segment_index" not in segment["details"]


def test_the_reader_never_brings_a_zone_record_as_plant_configuration(
    stack: TimelineStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La lectura de planta se salta ``allowed_scopes``: solo registros **sin zona**. Con otro tipo
    admitido a propósito, un registro de la zona hermana anterior al anclaje no llega."""
    actions = stack.actions
    organization = actions.world.organization()
    placeholder = actions.received(organization)
    stray = _write_in_zone(
        stack, placeholder, organization.site.other_zone_id, str(actions.world.stack.uuid7())
    )
    _configure(stack, organization, organization.plant_id)  # de planta, de otro tipo
    finding = actions.received(organization)
    records = actions.world.ledger_records(organization)
    (reception,) = [r for r in records if r.record_id == finding.record_id]
    (written,) = [r for r in records if r.record_id == stray]
    assert written.chain_sequence < reception.chain_sequence  # anterior al anclaje, de la planta
    monkeypatch.setattr(
        reader_module,
        "PRECEDING_RECORD_TYPES",
        frozenset({"loop_configuration_changed", "action_evidence_added"}),
    )
    who = actions.member(organization)
    history = _history(stack, who, finding, preceding=("action_evidence_added",))
    assert history is not None and history.preceding_complete is True
    assert history.preceding == ()  # ni el de la zona hermana ni la configuración (otro tipo)


# --- TASK-609: los adjuntos del cierre en la ficha -----------------------------------------------

_REFERENCE_FIELDS: Final = frozenset({"attachment_id", "content_type", "size_bytes"})


def _declared(stack: TimelineStack, content_type: str, note: str) -> dict[str, Any]:
    """Un adjunto declarado en una evidencia del escritor real: la ficha no lee el almacén, así
    que basta su referencia (los bytes son sintéticos y solo dan la suma)."""
    data = f"adjunto sintético {note} {uuid.uuid4().hex}".encode()
    return {
        "attachment_id": str(stack.actions.world.stack.uuid7()),
        "sha256": hashlib.sha256(data).hexdigest(),
        "content_type": content_type,
        "size_bytes": len(data),
        "filename": f"evidencia-{note}.bin",
        "no_identifiable_person_declared": True,
    }


def _reference(attachment: Mapping[str, Any]) -> dict[str, Any]:
    return {key: attachment[key] for key in _REFERENCE_FIELDS}


def _write_closure_of(
    stack: TimelineStack,
    subject: IngestedSubject,
    action_id: uuid.UUID,
    entry_ids: Sequence[uuid.UUID],
    digests: Sequence[str],
) -> None:
    """``closure`` firmado por el escritor real con las sumas que cita (como ``write_closure``)."""
    world = stack.actions.world.stack
    stack.actions.write_record(
        subject,
        "closure",
        {
            "closure_id": str(world.uuid7()),
            "subject_kind": subject.subject_kind,
            "subject_id": str(subject.subject_id),
            "anchor_record_id": str(subject.record_id),
            "action_id": str(action_id),
            "action_type": "engineering",
            "closure_description": "Resguardo instalado y verificado en el acceso de la zona",
            "evidence_entry_ids": [str(entry) for entry in entry_ids],
            "attachment_digests": list(digests),
            "referenced_clip_ids": [],
            "signer": {
                "user_id": str(world.authz.operator_id),
                "display_name": "Coordinación SST sintética",
                "professional_license": "LIC-SST-0001",
            },
            "signed_at": format_timestamp(world.now()),
        },
    )


def _by_id(reference: Mapping[str, Any]) -> str:
    return str(reference["attachment_id"])


def _read_grants(stack: TimelineStack, organization: LoopOrganization) -> list[dict[str, Any]]:
    return [
        entry
        for entry in stack.audit_entries(organization)
        if entry["operation"] == AuditOperation.CLOSURE_ATTACHMENT_READ_GRANTED.value
    ]


def test_an_evidence_with_a_jpg_and_a_pdf_and_its_closure_bring_their_references(
    stack: TimelineStack, coordinator: Who
) -> None:
    actions = stack.actions
    finding, action_id = actions.assigned(coordinator, actions.user(actions.world.a))
    jpg = _declared(stack, "image/jpeg", "jpg")
    pdf = _declared(stack, "application/pdf", "pdf")
    entry = _evidence(stack, finding, action_id, [jpg, pdf])
    # La misma suma dos veces: el cierre la nombra una sola vez.
    _write_closure_of(
        stack, finding, action_id, [entry], [pdf["sha256"], jpg["sha256"], pdf["sha256"]]
    )
    stack.occupancy(actions.finding_state_id(finding), False)
    body = _one_entry(stack, coordinator, finding, 5)
    by_kind = {m["kind"]: m for m in body["milestones"]}
    assert by_kind["action_evidence_added"]["attachments"] == [_reference(jpg), _reference(pdf)]
    # m_sin_adjuntos_del_cierre: el cierre trae los que cierra, en el orden de sus sumas.
    assert by_kind["closure"]["attachments"] == [_reference(pdf), _reference(jpg)]
    assert all(
        m["attachments"] == []
        for m in body["milestones"]
        if m["kind"] not in ("action_evidence_added", "closure")
    )
    # Ni la suma ni el nombre del archivo en la respuesta; ninguna URL emitida.
    for attachment in (jpg, pdf):
        assert attachment["sha256"] not in set(_values(body))
        assert attachment["filename"] not in set(_values(body))
    assert _read_grants(stack, finding.organization) == []


def test_the_closure_by_its_route_brings_the_verified_attachments_of_the_evidence(
    stack: TimelineStack, coordinator: Who
) -> None:
    """Por las rutas reales: dos PNG verificados en la evidencia y el cierre que los cita."""
    actions = stack.actions
    finding, action_id = actions.assigned(coordinator, actions.user(actions.world.a))
    claims = [actions.uploaded(finding), actions.uploaded(finding)]
    added = actions.add_evidence(coordinator, action_id, actions.evidence_body(attachments=claims))
    assert added.status_code == 201, added.text
    closed = actions.close(coordinator, finding, actions.closure_body())
    assert closed.status_code == 201, closed.text
    body = _ok(stack.get(coordinator, actions.finding_state_id(finding)))
    by_kind = {m["kind"]: m for m in body["milestones"]}
    expected = [
        {
            "attachment_id": claim["attachment_id"],
            "content_type": "image/png",
            "size_bytes": claim["size_bytes"],
        }
        for claim in claims
    ]
    assert by_kind["action_evidence_added"]["attachments"] == expected
    # El cierre cita las sumas en el orden que fija su servicio: los mismos, sin repetir.
    closure = by_kind["closure"]["attachments"]
    assert len(closure) == len(expected)
    assert sorted(closure, key=_by_id) == sorted(expected, key=_by_id)
    assert _read_grants(stack, finding.organization) == []


def test_fifty_attachments_still_leave_one_audit_entry_and_no_url(
    stack: TimelineStack, coordinator: Who
) -> None:
    """m_url_en_la_ficha: firmar las URL al componer la ficha dejaría una entrada por adjunto."""
    actions = stack.actions
    finding, action_id = actions.assigned(coordinator, actions.user(actions.world.a))
    kinds = ("image/jpeg", "application/pdf", "image/png")
    for index in range(10):
        _evidence(
            stack,
            finding,
            action_id,
            [_declared(stack, kinds[(index + n) % 3], f"{index}-{n}") for n in range(5)],
        )
    body = _one_entry(stack, coordinator, finding, 13)
    references = [r for m in body["milestones"] for r in m["attachments"]]
    assert len(references) == len({r["attachment_id"] for r in references}) == 50
    assert all(set(r) == _REFERENCE_FIELDS for r in references)
    assert _read_grants(stack, finding.organization) == []


def _values(value: Any) -> Iterator[Any]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _values(item)
    else:
        yield value
