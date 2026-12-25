"""El histórico de lo cerrado: ``GET /loop/closed-findings`` (TASK-586; O-11; BR-LAZ-01, 02, 06,
09 y 12; LC-LAZ-05).

Sobre PostgreSQL 16 real como ``vigia_app`` y la aplicación real (el mundo de U-04 de
``tests/laz_support``: hallazgos ingresados por las rutas del contrato de U-03 y proyectados;
filas de ``finding_state`` copiadas como superusuario con las columnas que cada prueba fija), con
el histórico, la bandeja, el detalle y la ficha de vida montados en la misma aplicación:

- **Solo lo cerrado**: con filas en los nueve estados, la lista da exactamente las ``closed`` y
  ``discarded`` del alcance, en orden ``(occurred_at_bucket, finding_state_id)`` descendente, sin
  repetidos al paginar de 1 en 1 (oráculo: la proyección leída como superusuario).
- **Paginación** (propiedad, como PR-APP-15 y PR-LAZ-57): para todo conjunto generado (estados
  mezclados, cubos repetidos) y todo límite de 1 a 200, recorrer todas las páginas da la misma
  lista que una sola consulta de 200.
- **Alcance**: otra organización, otra planta, la zona hermana y una zona sin compuerta de uso
  aprobada en el instante del hecho (BR-LAZ-12) nunca aparecen; una zona ajena pedida responde
  igual que una inexistente (``not_found``).
- **Sin filtro por persona**: cualquier parámetro fuera de BR-LAZ-02, un estado activo, un orden
  o un límite fuera de 1 a 200, ``invalid_request``.
- **Sin auditoría de consulta** (BR-LAZ-09): listar no escribe ninguna entrada; abrir la ficha de
  vida de una fila escribe exactamente una.
- **Índice**: ``EXPLAIN`` de la sentencia usa ``finding_state_closed`` (``laz_0044``), que está en
  la tabla y en cada partición con el predicado de los dos estados; la migración sube y, como toda
  migración de la plataforma, no baja (NFR-NUC-14).

Solo datos generados. Las marcas salen del reloj simulado, que arranca en la hora de la base
(retro 14); topes de las esperas de la base: 60 s (retro 15).
"""

from __future__ import annotations

import importlib.util
import json
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import text

from tests.api_support import World
from tests.counts_from_support import count_from_tomorrow
from tests.integration.conftest import PostgresEndpoint
from tests.laz_support import IngestedSubject, LoopOrganization, RealPorts, loop_world
from tests.loop_detail_support import DetailEvidenceStore
from tests.loop_inbox_support import SAME_ORIGIN, InboxStack, Who, exact_marks
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.fleet.application.finding_photos import FindingPhotos
from vigia_platform.fleet.application.inventory_read import FleetInventory
from vigia_platform.identity.adapters.authz_store import LedgerProviderQueryLedger
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.ledger.application.evidence_read import EvidenceService
from vigia_platform.ledger.application.reader import LectorExpediente
from vigia_platform.loop.adapters.http.history_routes import (
    CLOSED_FINDINGS_PATH,
    CLOSED_SUMMARY_PATH,
)
from vigia_platform.loop.adapters.http.services import LOOP_STATE_KEY, LoopHttp
from vigia_platform.loop.adapters.http.timeline_routes import TIMELINE_PATH
from vigia_platform.loop.adapters.postgres.history_query import (
    CLOSED_STATES,
    CONTROLLED_DAYS,
    closed_findings_statement,
)
from vigia_platform.loop.adapters.postgres.inbox_query import InboxCursor, InboxFilters
from vigia_platform.loop.application import history as history_module
from vigia_platform.loop.application.detail import FindingDetailService
from vigia_platform.loop.application.history import (
    MAX_HISTORY_PAGE,
    ClosedFindingsPage,
    ClosedFindingsService,
    HistoryRequestInvalid,
)
from vigia_platform.loop.application.inbox import InboxService
from vigia_platform.loop.application.timeline import FindingTimelineService
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.domain.enums import FindingLifecycleState
from vigia_platform.loop.domain.episode_time_in_zone import RULE_VERSION
from vigia_platform.loop.domain.time_aggregation import GRID_ORIGIN, bucket_start
from vigia_platform.shared.api.middleware import ContextAuthorizer
from vigia_platform.shared.context import Role, ScopeLevel
from vigia_platform.shared.ids import uuid7_at
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

BACKEND: Final = Path(__file__).resolve().parents[2]
BASE: Final = datetime(2026, 10, 12, 8, 0, tzinfo=UTC)
BUDGET: Final = {"ci": 25, "pr": 25, "nightly": 200}
"""Ejemplos por perfil: cada uno siembra una zona nueva sobre la base real y la recorre."""
EXAMPLES: Final = BUDGET.get(settings.get_current_profile_name(), BUDGET["nightly"])
_EXPLAIN_SQL: Final = "EXPLAIN (FORMAT JSON) " + closed_findings_statement()
_EXPLAIN: Final = text(_EXPLAIN_SQL)
"""El plan de la sentencia del histórico (solo constantes)."""

ACTIVE: Final = (
    "received",
    "in_review",
    "open",
    "action_assigned",
    "overdue",
    "unclosable",
    "suspended_by_reclassification",
)
"""Los siete estados activos, escritos aquí de forma literal (oráculo, no la constante)."""
CLOSED: Final = ("closed", "discarded", "controlled_risk")
"""Los estados del histórico, escritos aquí de forma literal (``controlled_risk``: TASK-619)."""


def _columns(state: str) -> dict[str, Any]:
    """Columnas coherentes con las restricciones de ``finding_state`` para ``state``."""
    if state in ("received", "in_review"):
        return {
            "lifecycle_state": state,
            "classification_count": 0,
            "current_classification_outcome": None,
        }
    outcome = {"discarded": "false_positive", "controlled_risk": "controlled_risk"}.get(
        state, "confirmed"
    )
    columns: dict[str, Any] = {
        "lifecycle_state": state,
        "classification_count": 1,
        "current_classification_outcome": outcome,
    }
    if state == "suspended_by_reclassification":
        columns["previous_lifecycle_state"] = "open"
    return columns


def _load_migration(name: str = "laz_0044_closed_findings_index.py") -> Any:
    path = BACKEND / "migrations" / "versions" / name
    spec = importlib.util.spec_from_file_location(f"{path.stem}_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class HistoryStack:
    inbox: InboxStack
    """Siembra, personas y utilidades del mundo (``loop_inbox_support``)."""
    history: ClosedFindingsService
    client: httpx.AsyncClient

    def _get(self, who: Who, path: str, params: Any = None) -> httpx.Response:
        headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={who.value}"}
        response: httpx.Response = self.inbox.run(
            self.client.get(path, params=params, headers=headers)
        )
        return response

    def get(self, who: Who, params: Any = None) -> httpx.Response:
        return self._get(who, CLOSED_FINDINGS_PATH, params)

    def timeline(self, who: Who, finding_state_id: uuid.UUID | str) -> httpx.Response:
        return self._get(who, TIMELINE_PATH.format(finding_state_id=finding_state_id))

    def ids(self, who: Who, params: Any = None) -> list[str]:
        """Los ``finding_state_id`` de todas las páginas, en orden."""
        seen: list[str] = []
        query = dict(params or {})
        while True:
            body = _body(self.get(who, query))
            seen += [item["finding_state_id"] for item in body["items"]]
            if body["next_cursor"] is None:
                return seen
            query["cursor"] = body["next_cursor"]

    def audit_count(self, organization: LoopOrganization) -> int:
        (row,) = self.inbox.fetch(
            "SELECT count(*) AS n FROM shared.audit_entry WHERE organization_id = $1",
            organization.organization_id,
        )
        return int(row["n"])

    def expected(self, zone_ids: list[uuid.UUID]) -> list[str]:
        """El oráculo: las filas cerradas, descartadas o de riesgo controlado (TASK-619) con
        compuerta aprobada de esas zonas, en orden de clave descendente (leídas como
        superusuario)."""
        rows = self.inbox.fetch(
            "SELECT finding_state_id FROM loop.finding_state WHERE zone_id = ANY($1::uuid[])"
            " AND lifecycle_state IN ('closed', 'discarded', 'controlled_risk')"
            " AND zone_gate_status_at_event = 'approved'"
            " ORDER BY occurred_at_bucket DESC, finding_state_id DESC",
            zone_ids,
        )
        return [str(row["finding_state_id"]) for row in rows]


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[HistoryStack]:
    with loop_world(postgres_endpoint, "loop_history_routes") as world:
        base = world.stack
        authz = base.authz
        clock = authz.sessions.clock
        audit = authz.sessions.audit
        database = base.database()
        queries = catalog_query_ports(database)
        ports = RealPorts(
            catalog=queries.catalog,
            gates=queries.gates,
            coverage=CoverageService(database=database, audit=audit, clock=clock),
            fleet=FleetInventory(
                database=database,
                authorizer=authz.authorizer,
                audit=audit,
                clock=clock,
                provider_organization_id=authz.provider_organization_id,
            ),
        )
        detail = FindingDetailService(
            database=database,
            authorizer=authz.authorizer,
            reader=LectorExpediente(database=database, audit=audit, clock=clock),
            evidence=EvidenceService(
                database=database, audit=audit, storage=DetailEvidenceStore(base.storage, clock)
            ),
            catalog=ports.catalog,
            gates=ports.gates,
            fleet=ports.fleet,
            coverage=ports.coverage,
            photos=FindingPhotos(database=database, clock=clock),
            clock=clock,
        )
        timeline = FindingTimelineService(
            subjects=detail,
            reader=LectorExpediente(database=database, audit=audit, clock=clock),
            timezones=PostgresLoopConfigurationRepository(database),
        )
        inbox = InboxService(database=database, authorizer=authz.authorizer, clock=clock)
        history = ClosedFindingsService(database=database, authorizer=authz.authorizer, clock=clock)
        app = World(clock=clock).app(
            runtime={
                "sessions": authz.contexts,
                "authorizer": ContextAuthorizer(
                    audit=authz.audit,
                    provider_organization_id=authz.provider_organization_id,
                    provider_queries=LedgerProviderQueryLedger(base.primary.writer),
                    clock=clock,
                ),
                "state": {
                    LOOP_STATE_KEY: LoopHttp(
                        inbox=inbox, detail=detail, timeline=timeline, history=history
                    )
                },
            },
        )
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=60.0
        )
        try:
            yield HistoryStack(InboxStack(world, database, inbox, client), history, client)
        finally:
            base.run(client.aclose())
            base.run(database.dispose())


def _body(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _error(response: Any) -> tuple[int, str | None]:
    return response.status_code, response.json().get("code")


def _comparable(response: Any) -> tuple[int, Any]:
    body = response.json()
    return response.status_code, {k: v for k, v in body.items() if k != "correlation_id"}


def _nine_states(stack: HistoryStack, finding: IngestedSubject, zone_id: uuid.UUID) -> None:
    """Dos filas por estado en ``zone_id``, con cubos repetidos (empates por identificador)."""
    for index, state in enumerate(ACTIVE + CLOSED):
        for copy in range(2):
            moment = BASE - timedelta(hours=index % 3)
            stack.inbox.row(
                finding,
                zone_id=zone_id,
                occurred_at_exact=moment + timedelta(minutes=copy),
                occurred_at_bucket=moment,
                **_columns(state),
            )


# --- solo lo cerrado ------------------------------------------------------------------------------


def test_only_closed_and_discarded_in_key_order_one_by_one_to_the_end(
    stack: HistoryStack,
) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    _nine_states(stack, finding, organization.zone_id)
    expected = stack.expected([organization.zone_id])
    assert len(expected) == 6
    seen = stack.ids(who, {"limit": "1"})
    assert seen == expected
    assert len(seen) == len(set(seen))
    states = {
        str(row["finding_state_id"]): row["lifecycle_state"]
        for row in stack.inbox.fetch(
            "SELECT finding_state_id, lifecycle_state FROM loop.finding_state WHERE zone_id = $1",
            organization.zone_id,
        )
    }
    assert sorted(states[item] for item in seen) == [
        "closed",
        "closed",
        "controlled_risk",
        "controlled_risk",
        "discarded",
        "discarded",
    ]
    # El estado filtra dentro de los tres: cada uno solo da los suyos (``controlled_risk`` con
    # su estado propio, nunca como descartado: TASK-619).
    for state in CLOSED:
        assert {states[i] for i in stack.ids(who, {"lifecycle_state": state})} == {state}
    assert stack.ids(who, {"lifecycle_state": list(CLOSED)}) == expected
    # La bandeja, con las mismas filas, no da ninguna de ellas (cola de trabajo aparte).
    assert not set(seen) & set(stack.inbox.ids(who))


def test_a_row_has_only_zone_level_fields_and_its_values(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    exact = datetime(2026, 10, 7, 13, 47, 31, 123000, tzinfo=UTC)
    closed = stack.inbox.row(
        finding,
        occurred_at_exact=exact,
        occurred_at_bucket=bucket_start(exact, 60),
        single_occupancy_zone=False,
        current_reason_category="guard_bypassed",
        closed_at=exact + timedelta(days=2),
        current_action_id=uuid.uuid4(),
        has_signed_root_cause=True,
        **_columns("closed"),
    )
    discarded = stack.inbox.row(
        finding,
        occurred_at_exact=exact - timedelta(days=1),
        occurred_at_bucket=bucket_start(exact - timedelta(days=1), 60),
        single_occupancy_zone=False,
        current_reason_category=None,
        current_action_id=None,
        closed_at=exact,
        has_signed_root_cause=False,
        **_columns("discarded"),
    )
    body = _body(stack.get(who))
    assert body["partitions"] == [] and body["next_cursor"] is None
    by_id = {item["finding_state_id"]: item for item in body["items"]}
    assert set(by_id) == {str(closed), str(discarded)}
    row = stack.inbox.world.finding_state(finding)
    assert row is not None
    assert by_id[str(closed)] == {
        "finding_state_id": str(closed),
        "subject_kind": "finding",
        "plant_id": str(organization.plant_id),
        "zone_id": str(organization.zone_id),
        "family": row["family"],
        "tier": row["tier"],
        "lifecycle_state": "closed",
        "classification_outcome": "confirmed",
        "reason_category": "guard_bypassed",
        "has_action": True,
        "trial": False,
        "has_signed_root_cause": True,
        "occurred_at": format_timestamp(exact),
        "time_aggregated": False,
        "aggregation_window_minutes": None,
        "exposure_ms": None,
        # A-154, E4: copiada de una fila sin episodio propio: sin tiempo en zona.
        "time_in_zone_ms": None,
        "time_in_zone_approximate": None,
        "counted_ms": None,
        "controlled_ms": None,
        "counted_status": None,
        "uncovered_ms": None,
        "shared_ms": None,
        "closed_at": format_timestamp(exact + timedelta(days=2)),
        "action": None,
    }
    # Lo que no se cerró no tiene fecha de cierre, aunque la proyección conserve una.
    assert by_id[str(discarded)]["closed_at"] is None
    assert (
        by_id[str(discarded)]["lifecycle_state"],
        by_id[str(discarded)]["reason_category"],
        by_id[str(discarded)]["has_action"],
        by_id[str(discarded)]["has_signed_root_cause"],
    ) == ("discarded", None, False, False)


def test_the_history_gives_the_time_in_zone_stored_or_on_the_fly(stack: HistoryStack) -> None:
    """A-154, E4: un hallazgo cerrado de una zona que no es unipersonal da su tiempo en zona y lo
    que aporta: de ``loop.episode_time_in_zone`` si su fila sirve; si no, al vuelo (sin la espera
    de cierre de 3 s, aproximado) y lo que aporta, por calcular."""
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    exact = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
    closed = stack.inbox.row(
        finding,
        subject_id=finding.subject_id,
        occurred_at_exact=exact,
        occurred_at_bucket=bucket_start(exact, 60),
        single_occupancy_zone=False,
        current_reason_category="guard_bypassed",
        closed_at=exact + timedelta(days=1),
        current_action_id=uuid.uuid4(),
        has_signed_root_cause=False,
        **_columns("closed"),
    )
    (episode,) = stack.inbox.fetch(
        "SELECT episode_id, organization_id, plant_id, zone_id, started_at, ended_at,"
        " total_episode_duration_ms FROM loop.episode WHERE episode_id = $1",
        finding.subject_id,
    )

    def in_zone() -> tuple[Any, ...]:
        (item,) = [
            item
            for item in _body(stack.get(who))["items"]
            if item["finding_state_id"] == str(closed)
        ]
        return tuple(
            item[name]
            for name in (
                "time_in_zone_ms",
                "time_in_zone_approximate",
                "counted_ms",
                "controlled_ms",
                "counted_status",
            )
        )

    assert in_zone() == (episode["total_episode_duration_ms"] - 3_000, True, None, None, None)
    stack.inbox.execute(
        "INSERT INTO loop.episode_time_in_zone (organization_id, plant_id, zone_id, episode_id,"
        " rule_version, episode_ended_at, continues_open, state, trial, entered_at, last_seen_at,"
        " time_in_zone_ms, approximate, counted_status, own_counted_ms, counted_ms,"
        " controlled_ms, settled, computed_at) VALUES ($1, $2, $3, $4, $5, $6, false, 'confirmed',"
        " false, $7::timestamptz, $7::timestamptz + interval '1234 milliseconds', 1234, false,"
        " 'counts', 1200, 1000, 0, true, $6)",
        episode["organization_id"],
        episode["plant_id"],
        episode["zone_id"],
        episode["episode_id"],
        RULE_VERSION,
        episode["ended_at"],
        episode["started_at"],
    )
    assert in_zone() == (1234, False, 1000, 0, "counts")


def test_in_a_single_occupancy_zone_the_mark_is_the_start_of_its_window(
    stack: HistoryStack,
) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    exact = datetime(2026, 10, 9, 22, 59, 59, 999000, tzinfo=UTC)
    for window in (15, 60, 480):
        single = stack.inbox.row(
            finding,
            occurred_at_exact=exact,
            occurred_at_bucket=bucket_start(exact, window),
            single_occupancy_zone=True,
            aggregation_window_minutes=window,
            closed_at=exact,
            **_columns("closed"),
        )
        items = {item["finding_state_id"]: item for item in _body(stack.get(who))["items"]}
        shown = items[str(single)]
        assert (shown["time_aggregated"], shown["aggregation_window_minutes"]) == (True, window)
        moment = datetime.fromisoformat(shown["occurred_at"])
        assert (moment - GRID_ORIGIN) % timedelta(minutes=window) == timedelta(0)
        assert moment <= exact < moment + timedelta(minutes=window)
        assert shown["occurred_at"] != format_timestamp(exact)
        assert shown["closed_at"] == shown["occurred_at"]


def test_filters_are_zone_family_tier_state_and_period(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    base = datetime(2026, 10, 1, tzinfo=UTC)
    closed = _columns("closed")
    rows = {
        "early": stack.inbox.row(
            finding, occurred_at_exact=base, occurred_at_bucket=base, **closed
        ),
        "late": stack.inbox.row(
            finding,
            occurred_at_exact=base + timedelta(days=5),
            occurred_at_bucket=base + timedelta(days=5),
            **closed,
        ),
        "dwell": stack.inbox.row(finding, family="dwell", **closed),
        "tier_2": stack.inbox.row(finding, tier="tier_2", **closed),
        "other_zone": stack.inbox.row(finding, zone_id=organization.site.other_zone_id, **closed),
    }

    def ids(params: dict[str, Any]) -> set[str]:
        return set(stack.ids(who, params))

    assert ids({}) == {str(row) for row in rows.values()}
    assert ids({"family": "dwell"}) == {str(rows["dwell"])}
    assert ids({"tier": "tier_2"}) == {str(rows["tier_2"])}
    assert ids({"zone_id": str(organization.site.other_zone_id)}) == {str(rows["other_zone"])}
    assert str(rows["other_zone"]) not in ids({"zone_id": str(organization.site.zone_id)})
    # Periodo [from, to) sobre la marca que se muestra: el borde inferior entra, el superior no.
    assert ids(
        {"from": format_timestamp(base), "to": format_timestamp(base + timedelta(days=5))}
    ) == {str(rows["early"])}
    assert ids(
        {
            "from": format_timestamp(base + timedelta(milliseconds=1)),
            "to": format_timestamp(base + timedelta(days=5, milliseconds=1)),
        }
    ) == {str(rows["late"])}


def test_the_period_compares_the_mark_that_is_shown(stack: HistoryStack) -> None:
    """BR-LAZ-06 (sonda de la revisión de #332): exacta a las 10:45, cubo de 10:00. En zona no
    unipersonal se muestra la exacta y el periodo la compara a ella; en zona unipersonal, el cubo,
    así que mover ``from`` o ``to`` dentro de la ventana nunca deja bisecar la hora exacta."""
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    exact = datetime(2026, 10, 6, 10, 45, tzinfo=UTC)
    bucket = datetime(2026, 10, 6, 10, 0, tzinfo=UTC)
    common: dict[str, Any] = {
        "occurred_at_exact": exact,
        "occurred_at_bucket": bucket,
        "aggregation_window_minutes": 60,
        **_columns("closed"),
    }
    plain = str(stack.inbox.row(finding, single_occupancy_zone=False, **common))
    single = str(stack.inbox.row(finding, single_occupancy_zone=True, **common))

    def ids(params: dict[str, Any]) -> set[str]:
        return set(stack.ids(who, params)) & {plain, single}

    half = datetime(2026, 10, 6, 10, 30, tzinfo=UTC)
    eleven = datetime(2026, 10, 6, 11, 0, tzinfo=UTC)
    # ``from`` entre el cubo y la exacta: la exacta entra; la unipersonal (su cubo) no.
    assert ids({"from": format_timestamp(half)}) == {plain}
    assert ids({"from": format_timestamp(half), "to": format_timestamp(eleven)}) == {plain}
    # ``to`` entre el cubo y la exacta: la unipersonal (su cubo) entra; la exacta no.
    assert ids({"to": format_timestamp(half)}) == {single}
    assert ids({"from": format_timestamp(bucket), "to": format_timestamp(half)}) == {single}
    # Bordes de la exacta: [10:45, …) la incluye; [… , 10:45) no.
    assert ids({"from": format_timestamp(exact)}) == {plain}
    assert ids({"to": format_timestamp(exact)}) == {single}


@pytest.mark.parametrize(
    "params",
    [
        *({"lifecycle_state": state} for state in ACTIVE),
        {"lifecycle_state": "nope"},
        {"lifecycle_state": ["closed", "open"]},
        {"family": "headcount"},
        {"tier": "tier_3"},
        {"order": "newest_first"},
        {"order": "by_person"},
        {"limit": "0"},
        {"limit": "201"},
        {"limit": "-1"},
        {"from": "2026-10-01"},
        {"from": "2026-10-02T00:00:00Z", "to": "2026-10-01T00:00:00Z"},
        {"from": "2026-10-01T00:00:00Z", "to": "2026-10-01T00:00:00Z"},
        {"cursor": "!!"},
        {"cursor": "bm9wZQ"},
        {"cursor": "x" * 129},
        {"zone_id": "not-a-uuid"},
        {"zone_id": [str(uuid.UUID(int=index + 1)) for index in range(51)]},
        {"family": ["dwell", "coexistence"]},
        {"person_id": str(uuid.UUID(int=7))},
        {"user_id": str(uuid.UUID(int=8))},
        {"assignee_user_id": str(uuid.UUID(int=9))},
        {"shift": "night"},
        {"crew": "a"},
        {"team": "a"},
    ],
)
def test_any_parameter_outside_br_laz_02_is_invalid_request(
    stack: HistoryStack, params: dict[str, Any]
) -> None:
    who = stack.inbox.member(stack.inbox.world.a)
    assert _error(stack.get(who, params)) == (400, "invalid_request")


def test_the_page_is_50_by_default_200_at_most_and_the_cursor_continues(
    stack: HistoryStack,
) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    for index in range(201):
        moment = BASE - timedelta(hours=index)
        stack.inbox.row(
            finding, occurred_at_exact=moment, occurred_at_bucket=moment, **_columns("closed")
        )
    default = _body(stack.get(who))
    assert len(default["items"]) == 50 and default["next_cursor"] is not None
    first = _body(stack.get(who, {"limit": "200"}))
    assert len(first["items"]) == 200 and first["next_cursor"] is not None
    second = _body(stack.get(who, {"limit": "200", "cursor": first["next_cursor"]}))
    assert len(second["items"]) == 1 and second["next_cursor"] is None
    ids = [item["finding_state_id"] for item in first["items"] + second["items"]]
    assert ids == stack.expected([organization.zone_id])


# --- paginación: propiedad -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def template(stack: HistoryStack) -> IngestedSubject:
    return stack.inbox.finding(stack.inbox.world.a)


@given(
    states=st.lists(st.sampled_from(ACTIVE + CLOSED), min_size=0, max_size=14),
    hours=st.lists(st.integers(0, 3), min_size=14, max_size=14),
    limit=st.one_of(st.integers(1, 15), st.integers(1, MAX_HISTORY_PAGE)),
)
@settings(max_examples=EXAMPLES, deadline=None)
def test_walking_all_pages_with_any_limit_gives_the_single_query(
    stack: HistoryStack,
    template: IngestedSubject,
    states: list[str],
    hours: list[int],
    limit: int,
) -> None:
    organization = stack.inbox.world.a
    zone_id = stack.inbox.zone_in(organization, organization.plant_id)
    for index, state in enumerate(states):
        # Pocas horas distintas: hay cubos repetidos y el empate lo resuelve el identificador.
        moment = BASE - timedelta(hours=hours[index])
        stack.inbox.row(
            template,
            zone_id=zone_id,
            occurred_at_exact=moment,
            occurred_at_bucket=moment,
            **_columns(state),
        )
    context = stack.inbox.world.context(organization)
    filters = InboxFilters(zone_ids=(zone_id,))

    async def walk() -> tuple[list[uuid.UUID], list[int]]:
        seen: list[uuid.UUID] = []
        sizes: list[int] = []
        after: InboxCursor | None = None
        while True:
            page = await stack.history.page(context, filters=filters, after=after, limit=limit)
            assert isinstance(page, ClosedFindingsPage)
            sizes.append(len(page.items))
            seen += [item.finding_state_id for item in page.items]
            if page.next_cursor is None:
                return seen, sizes
            after = page.next_cursor
            assert len(sizes) <= len(states) + 1, "el recorrido no termina"

    single = stack.inbox.run(stack.history.page(context, filters=filters, limit=MAX_HISTORY_PAGE))
    assert single.next_cursor is None
    seen, sizes = stack.inbox.run(walk())
    assert seen == [item.finding_state_id for item in single.items]
    assert [str(i) for i in seen] == stack.expected([zone_id])
    assert all(size <= limit for size in sizes)


# --- alcance (BR-LAZ-01 y 12) --------------------------------------------------------------------


def test_a_zone_without_an_approved_gate_at_the_event_never_appears(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    shown = stack.inbox.row(finding, **_columns("closed"))
    pending = stack.inbox.row(finding, zone_gate_status_at_event="pending", **_columns("closed"))
    revoked = stack.inbox.row(finding, zone_gate_status_at_event="revoked", **_columns("discarded"))
    seen = stack.ids(who)
    assert seen == [str(shown)]
    assert str(pending) not in seen and str(revoked) not in seen


def test_a_zone_scope_never_shows_the_sibling_zone_of_its_plant(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    site = organization.site
    finding = stack.inbox.finding(organization)
    own = stack.inbox.row(finding, **_columns("closed"))
    sibling = stack.inbox.row(finding, zone_id=site.other_zone_id, **_columns("closed"))
    zone_user = stack.inbox.member(
        organization, Role.COORDINATOR_SST, ScopeLevel.ZONE, site.zone_id
    )
    assert stack.ids(zone_user) == [str(own)]
    sibling_response = stack.get(zone_user, {"zone_id": str(site.other_zone_id)})
    missing_response = stack.get(zone_user, {"zone_id": str(uuid.uuid4())})
    assert _error(sibling_response) == (404, "not_found")
    assert _comparable(sibling_response) == _comparable(missing_response)
    # Con alcance de organización la zona hermana sí aparece (la guarda es la del alcance).
    assert str(sibling) in stack.ids(stack.inbox.member(organization))


def test_the_scope_is_reduced_to_the_assignments_with_findings_read(
    stack: HistoryStack,
) -> None:
    """Sonda de la revisión de #332: coordinador SST en una zona y COPASST (sin
    ``findings.read``) en toda la organización. La asignación de COPASST no amplía lo que ve el
    histórico: solo su zona, y la zona hermana pedida responde ``not_found``."""
    organization = stack.inbox.world.organization()
    site = organization.site
    finding = stack.inbox.finding(organization)
    own = stack.inbox.row(finding, **_columns("closed"))
    sibling = stack.inbox.row(finding, zone_id=site.other_zone_id, **_columns("closed"))
    authz = stack.inbox.world.stack.authz
    user = authz.add_user(organization.organization_id)
    authz.assign(
        organization.organization_id, user, Role.COORDINATOR_SST, ScopeLevel.ZONE, site.zone_id
    )
    authz.assign(organization.organization_id, user, Role.COPASST, ScopeLevel.ORGANIZATION, None)
    who = authz.open_session(organization.organization_id, user)
    assert stack.ids(who) == [str(own)]
    assert str(sibling) not in stack.ids(who)
    sibling_response = stack.get(who, {"zone_id": str(site.other_zone_id)})
    assert _error(sibling_response) == (404, "not_found")
    assert _comparable(sibling_response) == _comparable(
        stack.get(who, {"zone_id": str(uuid.uuid4())})
    )


def test_the_response_is_never_cached(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    stack.inbox.row(stack.inbox.finding(organization), **_columns("closed"))
    response = stack.get(stack.inbox.member(organization))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


def test_a_plant_scope_never_shows_another_plant_of_its_organization(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    finding = stack.inbox.finding(organization)
    own = stack.inbox.row(finding, **_columns("discarded"))
    other_plant = stack.inbox.world.add_plant(organization)
    other_zone = stack.inbox.zone_in(organization, other_plant)
    elsewhere = stack.inbox.row(
        finding, plant_id=other_plant, zone_id=other_zone, **_columns("closed")
    )
    plant_user = stack.inbox.member(
        organization, Role.PLANT_MANAGER, ScopeLevel.PLANT, organization.plant_id
    )
    assert stack.ids(plant_user) == [str(own)]
    other_response = stack.get(plant_user, {"zone_id": str(other_zone)})
    assert _error(other_response) == (404, "not_found")
    assert _comparable(other_response) == _comparable(
        stack.get(plant_user, {"zone_id": str(uuid.uuid4())})
    )
    assert str(elsewhere) in stack.ids(stack.inbox.member(organization))


def test_another_organization_and_a_role_without_the_key_answer_not_found(
    stack: HistoryStack,
) -> None:
    a = stack.inbox.world.organization()
    b = stack.inbox.world.organization()
    who = stack.inbox.member(a)
    foreign = stack.inbox.row(stack.inbox.finding(b), **_columns("closed"))
    own = stack.inbox.row(stack.inbox.finding(a), **_columns("closed"))
    assert stack.ids(who) == [str(own)]
    assert str(foreign) not in stack.ids(who)
    foreign_response = stack.get(who, {"zone_id": str(b.zone_id)})
    missing_response = stack.get(who, {"zone_id": str(uuid.uuid4())})
    assert _error(foreign_response) == (404, "not_found")
    assert _comparable(foreign_response) == _comparable(missing_response)
    copasst = stack.inbox.member(a, Role.COPASST)
    assert _error(stack.get(copasst)) == (404, "not_found")


@pytest.mark.parametrize(
    ("state", "notice"),
    [("rebuilding", "projection_rebuilding"), ("diverged", "projection_diverged")],
)
def test_a_plant_whose_projection_is_not_healthy_is_declared_and_not_served(
    stack: HistoryStack, state: str, notice: str
) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    closed = stack.inbox.row(finding, **_columns("closed"))
    stack.inbox.checkpoint_state(organization, state)
    body = _body(stack.get(who))
    assert body["partitions"] == [{"plant_id": str(organization.plant_id), "notice": notice}]
    assert body["items"] == []
    stack.inbox.checkpoint_state(organization, "healthy")
    assert stack.ids(who) == [str(closed)]


# --- sin auditoría de consulta (BR-LAZ-09) -------------------------------------------------------


def test_listing_writes_no_audit_entry_and_opening_a_row_writes_exactly_one(
    stack: HistoryStack,
) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    # El hallazgo ingresado, cerrado en la proyección: su ficha lee su expediente real.
    stack.inbox.execute(
        "UPDATE loop.finding_state SET lifecycle_state = 'closed', classification_count = 1,"
        " current_classification_outcome = 'confirmed' WHERE finding_state_id = $1",
        finding.record_id,
    )
    before = stack.audit_count(organization)
    for params in ({}, {"limit": "1"}, {"lifecycle_state": "closed"}):
        body = _body(stack.get(who, params))
        assert [item["finding_state_id"] for item in body["items"]] == [str(finding.record_id)]
    assert stack.audit_count(organization) == before
    # Abrir la ficha de vida desde la fila: exactamente una entrada (la lectura auditada).
    (row,) = _body(stack.get(who))["items"]
    timeline = _body(stack.timeline(who, row["finding_state_id"]))
    assert timeline["finding_state_id"] == row["finding_state_id"]
    assert timeline["lifecycle_state"] == "closed"
    assert stack.audit_count(organization) == before + 1


# --- índice parcial y migración -------------------------------------------------------------------


def test_the_statement_uses_the_partial_closed_index(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    finding = stack.inbox.finding(organization)
    for index in range(20):
        stack.inbox.row(finding, **_columns(CLOSED[index % 2]))
    context = stack.inbox.world.context(organization)
    site = organization.site

    async def explain() -> Any:
        # Con pocas filas el planificador prefiere recorrer la tabla: se le quita esa opción para
        # ver si la sentencia **puede** usar el índice parcial (su predicado está implicado).
        async with stack.inbox.database.transaction(context) as transaction:
            await transaction.execute(text("SET LOCAL enable_seqscan = off"))
            result = await transaction.execute(
                _EXPLAIN,
                {
                    "organization_id": organization.organization_id,
                    "organization_wide": False,
                    "scope_plant_ids": [site.plant_id],
                    "scope_zone_ids": [],
                    "zone_ids": [site.zone_id],
                    "lifecycle_states": None,
                    "family": None,
                    "tier": None,
                    "period_from": None,
                    "period_to": None,
                    "after_bucket": None,
                    "after_id": None,
                    "limit": 51,
                    "closed_in": None,
                    "now": stack.inbox.now(),
                },
            )
            return result.scalar_one()

    raw = stack.inbox.run(explain())
    plan = (json.loads(raw) if isinstance(raw, str) else raw)[0]["Plan"]
    closed = _partition_indexes(stack, "finding_state_closed")
    inbox = _partition_indexes(stack, "finding_state_inbox")
    assert closed and inbox
    # Las particiones donde están las filas sembradas (como en ``test_laz_loop_schema``, el mes
    # del hallazgo): ahí se mira el plan; las vacías no dicen nada del índice.
    seeded = {
        str(row["relname"])
        for row in stack.inbox.fetch(
            "SELECT DISTINCT c.relname FROM loop.finding_state f"
            " JOIN pg_class c ON c.oid = f.tableoid WHERE f.organization_id = $1",
            organization.organization_id,
        )
    }
    scans = [
        {str(child["Index Name"]) for child in _nodes(node) if "Index Name" in child}
        for node in _nodes(plan)
        # Las filas de la página (alias ``f``); la exposición de cada una busca aparte, por su
        # sujeto, las que reclaman el mismo minuto.
        if node.get("Relation Name") in seeded and str(node.get("Alias")).startswith("f")
    ]
    # Cada lectura de esas particiones va por la copia del índice del histórico (un recorrido
    # secuencial daría un conjunto vacío) y nunca por la de la bandeja, que no cubre estos estados.
    assert scans, json.dumps(plan)
    assert all(used and used <= closed for used in scans), (scans, json.dumps(plan))
    assert not any(used & inbox for used in scans), scans


def _nodes(plan: Any) -> list[Any]:
    """Todos los nodos del plan de ``EXPLAIN (FORMAT JSON)``."""
    found = []
    pending = [plan]
    while pending:
        node = pending.pop()
        found.append(node)
        pending.extend(node.get("Plans", []))
    return found


def _partition_indexes(stack: HistoryStack, parent_index: str) -> set[str]:
    """Los índices de cada partición que cuelgan de ``parent_index`` de la tabla padre."""
    rows = stack.inbox.fetch(
        "SELECT child.relname FROM pg_inherits i JOIN pg_class child ON child.oid = i.inhrelid"
        " WHERE i.inhparent = $1::regclass",
        f"loop.{parent_index}",
    )
    return {str(row["relname"]) for row in rows}


def test_the_migration_creates_the_index_on_every_partition_and_only_goes_forward(
    stack: HistoryStack,
) -> None:
    migration = _load_migration()
    assert migration.revision == "laz_0044" and migration.down_revision == "gob_0043"
    assert CLOSED[:2] == migration.CLOSED_STATES
    # laz_0050 (TASK-619) rehace el índice con ``controlled_risk``: es el que queda en la base.
    widened = _load_migration("laz_0050_standard_treatment.py")
    assert tuple(state.value for state in CLOSED_STATES) == widened.CLOSED_STATES == CLOSED
    (parent,) = stack.inbox.fetch(
        "SELECT indexdef, obj_description('loop.finding_state_closed'::regclass, 'pg_class')"
        " AS comment FROM pg_indexes WHERE schemaname = 'loop'"
        " AND indexname = 'finding_state_closed'"
    )
    assert parent["indexdef"].endswith(
        "(organization_id, plant_id, zone_id, lifecycle_state, occurred_at_bucket DESC,"
        " finding_state_id) WHERE (lifecycle_state = ANY (ARRAY['closed'::text,"
        " 'discarded'::text, 'controlled_risk'::text]))"
    ), parent["indexdef"]
    assert parent["comment"] == (
        "Histórico de lo cerrado: closed, discarded y controlled_risk, en orden de cubo (TASK-586,"
        " TASK-619, PAT-LAZ-ESC-03)"
    )
    leaves = stack.inbox.fetch(
        "SELECT relid::regclass::text AS relid FROM pg_partition_tree('loop.finding_state')"
        " WHERE isleaf"
    )
    copies = stack.inbox.fetch(
        "SELECT relid::regclass::text AS relid FROM pg_partition_tree('loop.finding_state_closed')"
        " WHERE isleaf"
    )
    assert leaves and len(copies) == len(leaves)
    # Solo hacia adelante (NFR-NUC-14): la bajada se rechaza, como en toda migración.
    with pytest.raises(NotImplementedError):
        migration.downgrade()


# --- validación del servicio (las guardas que la ruta no deja llegar) --------------------------


@pytest.mark.parametrize(
    ("filters", "limit"),
    [
        (InboxFilters(), 0),
        (InboxFilters(), MAX_HISTORY_PAGE + 1),
        (InboxFilters(lifecycle_states=(FindingLifecycleState.OPEN,)), 1),
        (InboxFilters(lifecycle_states=()), 1),
        (InboxFilters(zone_ids=()), 1),
        (
            InboxFilters(
                period_from=datetime(2026, 10, 2, tzinfo=UTC),
                period_to=datetime(2026, 10, 2, tzinfo=UTC),
            ),
            1,
        ),
    ],
    ids=["limit_0", "limit_201", "active_state", "no_states", "no_zones", "empty_period"],
)
def test_the_service_rejects_impossible_filters(
    stack: HistoryStack, filters: InboxFilters, limit: int
) -> None:
    context = stack.inbox.world.context(stack.inbox.world.a)
    with pytest.raises(HistoryRequestInvalid):
        stack.inbox.run(stack.history.page(context, filters=filters, limit=limit))


def test_the_service_denies_a_context_without_findings_read(
    stack: HistoryStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defensa en profundidad bajo la guarda de la ruta: si el contexto no conserva ninguna
    asignación con ``findings.read`` (``narrowed`` da ``None``), el servicio deniega (auditado)
    con ``ResourceNotFound`` sin abrir transacción, nunca con una lista."""
    organization = stack.inbox.world.organization()
    stack.inbox.row(stack.inbox.finding(organization), **_columns("closed"))
    monkeypatch.setattr(history_module, "narrowed", lambda *args, **kwargs: None)
    context = stack.inbox.world.context(organization)
    with pytest.raises(ResourceNotFound):
        stack.inbox.run(stack.history.page(context))


# --- el resumen (A-141) --------------------------------------------------------------------------


def _summary(stack: HistoryStack, who: Who, **params: str) -> dict[str, Any]:
    return _body(stack._get(who, CLOSED_SUMMARY_PATH, params or None))


def _bogota_noon(day: int) -> datetime:
    """Mediodía del ``day``-ésimo día de octubre de 2026 en la planta (UTC-5)."""
    return datetime(2026, 10, 1, 17, tzinfo=UTC) + timedelta(days=day - 1)


def test_the_summary_counts_what_the_list_shows_by_zone_and_state(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    sibling = organization.site.other_zone_id
    for state, zone, amount in (
        ("closed", organization.zone_id, 2),
        ("discarded", organization.zone_id, 3),
        ("controlled_risk", organization.zone_id, 4),
        ("controlled_risk", sibling, 1),
        ("open", organization.zone_id, 1),
    ):
        for _ in range(amount):
            stack.inbox.row(finding, zone_id=zone, **_columns(state))
    stack.inbox.row(finding, zone_gate_status_at_event="pending", **_columns("closed"))
    before = stack.audit_count(organization)
    body = _summary(stack, who)
    assert stack.audit_count(organization) == before  # BR-LAZ-09
    zones = {zone.pop("zone_id"): zone for zone in body["zones"]}
    assert zones == {
        str(organization.zone_id): {
            "closed": 2,
            "discarded": 3,
            "controlled_risk": 4,
            "trial": 0,
        },
        str(sibling): {"closed": 0, "discarded": 0, "controlled_risk": 1, "trial": 0},
    }
    assert sum(sum(zone.values()) for zone in zones.values()) == len(stack.ids(who))
    assert sum(day["count"] for day in body["controlled_days"]) == 5
    # Con alcance de una zona, solo la suya; otra organización, nada.
    narrow = stack.inbox.member(organization, Role.COORDINATOR_SST, ScopeLevel.ZONE, sibling)
    assert [zone["zone_id"] for zone in _summary(stack, narrow)["zones"]] == [str(sibling)]
    outsider = stack.inbox.member(stack.inbox.world.organization())
    assert _summary(stack, outsider)["zones"] == []


def test_the_closed_ones_of_a_month_are_those_signed_in_it_at_the_hour_of_the_plant(
    stack: HistoryStack,
) -> None:
    """R-16: manda cuándo se cerró, no cuándo ocurrió; la lista del mes son las que se cuentan."""
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    sibling = organization.site.other_zone_id

    def closed(at: datetime, zone: uuid.UUID, state: str = "closed") -> None:
        stack.inbox.row(finding, zone_id=zone, **(_columns(state) | {"closed_at": at}))

    edge = datetime(2026, 11, 1, 5, tzinfo=UTC)  # medianoche del 1 de noviembre en la planta
    closed(edge - timedelta(minutes=1), organization.zone_id)
    closed(edge, organization.zone_id)
    closed(edge + timedelta(days=12), organization.zone_id)
    closed(edge + timedelta(days=30) - timedelta(minutes=1), sibling)
    closed(edge + timedelta(days=30), sibling)
    # Reabierta, o descartada, ya no es una cerrada de ese mes.
    closed(edge + timedelta(days=2), organization.zone_id, "open")
    closed(edge + timedelta(days=2), organization.zone_id, "discarded")

    def month(period: str) -> dict[str, int]:
        found = _summary(stack, who, closed_in=period)["closed_in_month"]
        listed = _body(stack.get(who, {"closed_in": period}))["items"]
        counted = {zone["zone_id"]: zone["closed"] for zone in found}
        assert sum(counted.values()) == len(listed)
        assert all(
            sum(item["zone_id"] == zone for item in listed) == n for zone, n in counted.items()
        )
        return counted

    assert month("2026-10") == {str(organization.zone_id): 1}
    assert month("2026-11") == {str(organization.zone_id): 2, str(sibling): 1}
    assert month("2026-12") == {str(sibling): 1}
    assert month("2027-01") == {}
    assert _summary(stack, who)["closed_in_month"] == []
    for bad in ("2026-13", "2026-1", "noviembre"):
        assert stack.get(who, {"closed_in": bad}).status_code == 400
        assert stack._get(who, CLOSED_SUMMARY_PATH, {"closed_in": bad}).status_code == 400


def test_the_controlled_ones_come_by_day_of_the_plant_and_page_by_day(
    stack: HistoryStack,
) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)

    def controlled(at: datetime, **columns: Any) -> None:
        stack.inbox.row(
            finding,
            occurred_at_exact=at,
            occurred_at_bucket=bucket_start(at, 60),
            **(_columns("controlled_risk") | columns),
        )

    for day in range(1, CONTROLLED_DAYS + 3):
        controlled(_bogota_noon(day))
    # Las 22:00 de la planta del día 16 ya son el 17 en UTC: cuentan el 16.
    last = CONTROLLED_DAYS + 2
    controlled(_bogota_noon(last) + timedelta(hours=10))
    # Lo que no es de riesgo controlado no abre ningún día.
    stack.inbox.row(
        finding,
        occurred_at_exact=_bogota_noon(last + 3),
        occurred_at_bucket=bucket_start(_bogota_noon(last + 3), 60),
        **_columns("closed"),
    )
    first = _summary(stack, who)
    days = [(day["day"], day["count"]) for day in first["controlled_days"]]
    assert days == [
        (f"2026-10-{day:02d}", 2 if day == last else 1)
        for day in range(last, last - CONTROLLED_DAYS, -1)
    ]
    assert first["next_before"] == "2026-10-03"
    second = _summary(stack, who, before=first["next_before"])
    assert [day["day"] for day in second["controlled_days"]] == ["2026-10-02", "2026-10-01"]
    assert second["next_before"] is None
    # Los totales son los de la primera: no se vuelven a contar.
    assert len(first["zones"]) == 1
    assert second["zones"] == []


def test_the_hour_of_the_plant_decides_the_day_before_which_is_asked(stack: HistoryStack) -> None:
    """Las 22:00 de la planta ya son el día siguiente en UTC, y siguen siendo de su día."""
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    at = _bogota_noon(5) + timedelta(hours=10)
    stack.inbox.row(
        stack.inbox.finding(organization),
        occurred_at_exact=at,
        occurred_at_bucket=bucket_start(at, 60),
        **_columns("controlled_risk"),
    )
    assert [day["day"] for day in _summary(stack, who, before="2026-10-06")["controlled_days"]] == [
        "2026-10-05"
    ]
    assert _summary(stack, who, before="2026-10-05")["controlled_days"] == []


@pytest.mark.parametrize("single", [True, False])
def test_in_a_single_occupancy_zone_no_list_tells_the_exact_moment(
    stack: HistoryStack, single: bool
) -> None:
    """BR-LAZ-06: ni en una marca ni dentro de un identificador que el nodo crea con el hecho."""
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    finding = stack.inbox.finding(organization)
    exact = datetime(2026, 10, 7, 13, 47, 31, 123000, tzinfo=UTC)
    for state in ACTIVE + CLOSED:
        for kind in ("finding", "detection"):
            stack.inbox.row(
                finding,
                subject_kind=kind,
                subject_id=uuid7_at(exact, os.urandom(10)),
                occurred_at_exact=exact,
                occurred_at_bucket=bucket_start(exact, 60),
                single_occupancy_zone=single,
                aggregation_window_minutes=60,
                **_columns(state),
            )
    # La plantilla sobra: solo quedan las filas de la prueba.
    stack.inbox.execute(
        "DELETE FROM loop.finding_state WHERE finding_state_id = $1", finding.record_id
    )
    inbox = _body(stack.inbox.get(who))
    closed = _body(stack.get(who))
    assert (len(inbox["items"]), len(closed["items"])) == (14, 6)
    summary = _summary(stack, who)
    if single:
        for body in (inbox, closed, summary):
            assert exact_marks(body, exact) == []
    else:
        # Donde la hora sí se dice, la dice la marca; la detección, además, abre su cola.
        assert len(exact_marks(inbox, exact)) == 14 + 7
        assert {item["subject_kind"] for item in inbox["items"] if item["subject_id"]} == {
            "detection"
        }


def test_the_summary_declares_a_plant_it_cannot_count(stack: HistoryStack) -> None:
    organization = stack.inbox.world.organization()
    who = stack.inbox.member(organization)
    stack.inbox.row(stack.inbox.finding(organization), **_columns("controlled_risk"))
    stack.inbox.checkpoint_state(organization, "rebuilding")
    body = _summary(stack, who)
    assert (body["zones"], body["controlled_days"]) == ([], [])
    assert body["partitions"] == [
        {"plant_id": str(organization.plant_id), "notice": "projection_rebuilding"}
    ]


@pytest.mark.parametrize(
    "params", [{"before": "ayer"}, {"before": "2026-02-30"}, {"zone_id": str(uuid.uuid4())}]
)
def test_the_summary_only_takes_a_day(stack: HistoryStack, params: dict[str, str]) -> None:
    who = stack.inbox.member(stack.inbox.world.a)
    assert _error(stack._get(who, CLOSED_SUMMARY_PATH, params)) == (400, "invalid_request")


def test_without_findings_read_the_summary_is_not_found(stack: HistoryStack) -> None:
    copasst = stack.inbox.member(stack.inbox.world.a, Role.COPASST)
    assert _error(stack._get(copasst, CLOSED_SUMMARY_PATH)) == (404, "not_found")


# --- del ensayo -----------------------------------------------------------------------------------


def test_a_trial_case_opens_by_its_link_whole_and_marked(stack: HistoryStack) -> None:
    """«Cuenta desde» (A-152): una sin responder del ensayo se encuentra en el Historial, y su
    detalle y su ficha se abren enteros, con la marca. La víspera no la llevan."""
    inbox = stack.inbox
    organization = inbox.world.organization()
    finding = inbox.finding(organization)
    path = f"/loop/findings/{finding.record_id}"
    count_from_tomorrow(inbox.execute, organization.zone_id, inbox.now())

    def seen() -> dict[str, Any]:
        who = inbox.member(organization)
        summary = _body(stack._get(who, CLOSED_SUMMARY_PATH))
        return {
            "detalle": _body(stack._get(who, path))["trial"],
            "ficha": _body(stack.timeline(who, finding.record_id))["trial"],
            "historial": stack.ids(who),
            "ensayo": stack.ids(who, {"trial": "true"}),
            "bandeja": inbox.ids(who),
            "cuantas": [zone["trial"] for zone in summary["zones"]],
        }

    case = str(finding.record_id)
    assert seen() == {
        "detalle": False,
        "ficha": False,
        "historial": [],
        "ensayo": [],
        "bandeja": [case],
        "cuantas": [],
    }
    inbox.world.stack.tick(24 * 3600)
    assert seen() == {
        "detalle": True,
        "ficha": True,
        "historial": [],
        "ensayo": [case],
        "bandeja": [],
        "cuantas": [1],
    }
    # Otra organización no ve nada de esto.
    other = inbox.member(inbox.world.b)
    assert case not in stack.ids(other, {"trial": "true"})
    assert stack._get(other, path).status_code == 404


def test_the_days_of_the_trial_take_no_room_in_the_controlled_ones(stack: HistoryStack) -> None:
    """Una página de riesgo controlado son los últimos días que cuentan: los que solo tienen casos
    del ensayo no gastan sitio ni dejan la página vacía."""
    inbox = stack.inbox
    organization = inbox.world.organization()
    finding = inbox.finding(organization)
    days = [inbox.now() - timedelta(days=ago) for ago in range(1, CONTROLLED_DAYS + 3)]
    for index, at in enumerate(days):
        inbox.row(
            finding,
            # El más antiguo, en la zona sin fecha.
            zone_id=organization.zone_id
            if index < len(days) - 1
            else organization.site.other_zone_id,
            occurred_at_exact=at,
            occurred_at_bucket=bucket_start(at, 60),
            **_columns("controlled_risk"),
        )
    count_from_tomorrow(inbox.execute, organization.zone_id, inbox.now())
    inbox.world.stack.tick(24 * 3600)
    found = _summary(stack, inbox.member(organization))
    assert [day["zone_id"] for day in found["controlled_days"]] == [
        str(organization.site.other_zone_id)
    ]
    assert found["next_before"] is None
