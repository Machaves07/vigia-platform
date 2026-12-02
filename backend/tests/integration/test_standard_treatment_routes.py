"""Las dos rutas del tratamiento por estándar (TASK-619), sobre PostgreSQL 16 real como
``vigia_app`` y la aplicación real (``create_app`` con la cadena de middleware y
``ContextAuthorizer``).

- **Libro mayor**: cada ``PUT`` deja exactamente un ``standard_treatment_set`` con usuario,
  motivo y versión, y la fila de ``loop.standard_treatment`` con esa misma versión y el
  ``effective_from`` del reloj de la base después del candado; el ``GET`` la devuelve. Sin
  versiones, el tratamiento de por defecto (``action_plan_required``, versión 0).
- **Validación**: sin motivo o corto, ``loop_configuration_change_reason_required``; un
  tratamiento desconocido, ``invalid_request``; en los dos casos nada se escribe.
- **Permisos**: leer pide ``catalog.read`` (la coordinación SST lee, TASK-623) y cambiar,
  ``catalog.manage``; sin la clave, denegado como inexistente
  (``not_found``, con ``authorization_denied`` auditado, la regla de toda la plataforma); un
  estándar que no está declarado en la zona y una zona de otra organización, ``not_found``; nada
  se escribe.
  (``m_sin_permiso`` lo detectan esta prueba y la de aislamiento por ruta.)
- **Concurrencia**: dos ``PUT`` simultáneos dan dos versiones consecutivas, nunca dos iguales, con
  ``effective_from`` estrictamente creciente.

El ``CatalogQueryPort`` es un doble: declara un solo estándar por zona sembrada (lo que el
servicio le pide es si el estándar está en la zona y de qué planta es). Solo datos generados.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Final

import httpx
import pytest

from tests.api_support import World
from tests.authz_support import AuthzEnvironment, Site, authz_environment
from tests.examples.test_ledger_routes import StubEvidenceStorage
from tests.integration.conftest import PostgresEndpoint
from tests.outbox_support import app_database
from tests.writer_support import save_record_types, unit_context
from vigia_platform.identity.adapters.authz_store import LedgerProviderQueryLedger
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME, SessionCookie
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.ledger.application.writer import EscritorExpediente
from vigia_platform.ledger.evidence import EvidenceVerifier
from vigia_platform.ledger.free_text import FreeTextPolicyRegistry
from vigia_platform.ledger.record_types.u02 import U02_RECORD_TYPES
from vigia_platform.ledger.registry import RecordTypeRegistry
from vigia_platform.loop.adapters.http.services import LOOP_STATE_KEY, LoopHttp
from vigia_platform.loop.adapters.postgres.treatment_repository import (
    PostgresStandardTreatmentRepository,
)
from vigia_platform.loop.application.treatment import StandardTreatmentService
from vigia_platform.loop.events import register_loop_event_types
from vigia_platform.loop.record_types import register_loop_record_types
from vigia_platform.shared.api.middleware import ContextAuthorizer
from vigia_platform.shared.context import ActorKind, ActorUnit, Role, ScopeLevel
from vigia_platform.shared.outbox.publish import Outbox
from vigia_platform.shared.outbox.registries import OutboxCatalog
from vigia_platform.shared.outbox.store import SqlOutboxCatalogStore
from vigia_platform.shared.outbox.u02_events import register_u02_event_types
from vigia_platform.shared.signing.keys import to_millisecond

pytestmark = pytest.mark.integration

SAME_ORIGIN: Final = {"Sec-Fetch-Site": "same-origin"}
REASON: Final = "Peligro controlado acordado en el comité de seguridad"
PATH: Final = "/loop/zones/{zone}/standards/{standard}/treatment"

Who = SessionCookie


class FakeCatalog:
    """``CatalogQueryPort.standard_at`` de un estándar por zona sembrada."""

    def __init__(self) -> None:
        self.declared: dict[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID, uuid.UUID]] = {}

    def declare(self, organization: uuid.UUID, plant: uuid.UUID, zone: uuid.UUID) -> uuid.UUID:
        standard = uuid.uuid4()
        self.declared[(zone, standard)] = (organization, plant)
        return standard

    async def standard_at(
        self, context: Any, zone_id: uuid.UUID, standard_id: uuid.UUID, at: datetime
    ) -> Any:
        found = self.declared.get((zone_id, standard_id))
        if found is None or found[0] != context.organization_id:
            raise ResourceNotFound()
        return SimpleNamespace(organization_id=found[0], plant_id=found[1], zone_id=zone_id)


@dataclass
class TreatmentStack:
    authz: AuthzEnvironment
    catalog: FakeCatalog
    service: StandardTreatmentService
    client: httpx.AsyncClient

    def run(self, awaitable: Any) -> Any:
        return self.authz.run(awaitable)

    def member(self, site: Site, role: Role = Role.ADMINISTRATOR) -> Who:
        user = self.authz.add_user(site.organization_id)
        self.authz.assign(site.organization_id, user, role, ScopeLevel.ORGANIZATION, None)
        return self.authz.open_session(site.organization_id, user)

    def send(self, who: Who, method: str, path: str, body: Any = None) -> httpx.Response:
        self.authz.sessions.clock.advance(1.0)
        headers = {**SAME_ORIGIN, "Cookie": f"{SESSION_COOKIE_NAME}={who.value}"}
        response: httpx.Response = self.run(
            self.client.request(method, path, json=body, headers=headers)
        )
        return response

    def records(self, zone: uuid.UUID) -> list[dict[str, Any]]:
        return [
            {**dict(row), "content": json.loads(row["content"])}
            for row in self.authz.fetch(
                "SELECT record_id, actor_role_in_use, actor_unit, received_at,"
                " ledger.vigia_bytes_to_jsonb(content)::text AS content FROM ledger.ledger_record"
                " WHERE record_type = 'standard_treatment_set' AND scope_zone_id = $1"
                " ORDER BY chain_sequence",
                zone,
            )
        ]

    def rows(self, zone: uuid.UUID) -> list[Any]:
        return list(
            self.authz.fetch(
                "SELECT * FROM loop.standard_treatment WHERE zone_id = $1 ORDER BY version", zone
            )
        )


def _free_text() -> FreeTextPolicyRegistry:
    registry = FreeTextPolicyRegistry()
    registry.seal()
    return registry


@contextlib.contextmanager
def treatment_stack(endpoint: PostgresEndpoint) -> Iterator[TreatmentStack]:
    with authz_environment(endpoint, "standard_treatment_routes") as authz:
        sessions = authz.sessions
        (now,) = authz.fetch("SELECT now() AS now")
        sessions.clock.set(to_millisecond(now["now"]))
        registry = RecordTypeRegistry()
        for definition in U02_RECORD_TYPES:
            registry.register(definition)
        register_loop_record_types(registry)
        outbox_catalog = OutboxCatalog()
        register_u02_event_types(outbox_catalog.event_types)
        register_loop_event_types(outbox_catalog.event_types)

        async def synchronize() -> None:
            system = unit_context(uuid.uuid4(), ActorUnit.U02, kind=ActorKind.SYSTEM)
            async with sessions.database.transaction(system) as transaction:
                await save_record_types(transaction, registry)
                await outbox_catalog.synchronize(SqlOutboxCatalogStore(transaction), sessions.clock)
            registry.seal()

        authz.run(synchronize())
        database = app_database(sessions.migrated, worker_pool_size=8, lock_timeout_ms=60_000)
        writer = EscritorExpediente(
            database=database,
            registry=registry,
            free_text=_free_text(),
            evidence=EvidenceVerifier(StubEvidenceStorage(), sessions.clock),
            outbox=Outbox(outbox_catalog, sessions.clock),
            clock=sessions.clock,
        )
        catalog = FakeCatalog()
        service = StandardTreatmentService(
            repository=PostgresStandardTreatmentRepository(),
            database=database,
            writer=writer,
            authorizer=authz.authorizer,
            catalog=catalog,  # type: ignore[arg-type]
            free_text=_free_text(),
            clock=sessions.clock,
        )
        app = World(clock=sessions.clock).app(
            runtime={
                "sessions": authz.contexts,
                "authorizer": ContextAuthorizer(
                    audit=authz.audit,
                    provider_organization_id=authz.provider_organization_id,
                    provider_queries=LedgerProviderQueryLedger(writer),
                    clock=sessions.clock,
                ),
                "state": {LOOP_STATE_KEY: LoopHttp(treatment=service)},
            },
        )
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=60.0
        )
        try:
            yield TreatmentStack(authz, catalog, service, client)
        finally:
            authz.run(client.aclose())
            authz.run(database.dispose())


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[TreatmentStack]:
    with treatment_stack(postgres_endpoint) as built:
        yield built


def _seeded(stack: TreatmentStack) -> tuple[Site, uuid.UUID, uuid.UUID]:
    site = stack.authz.add_site(plants=1, zones_per_plant=1)
    ((plant, zone),) = site.zones()
    return site, zone, stack.catalog.declare(site.organization_id, plant, zone)


def _path(zone: uuid.UUID, standard: uuid.UUID) -> str:
    return PATH.format(zone=zone, standard=standard)


def _error(response: httpx.Response) -> tuple[int, str | None, str | None]:
    body = response.json()
    return response.status_code, body.get("code"), body.get("detail_code")


def test_each_put_leaves_its_record_and_version(stack: TreatmentStack) -> None:
    site, zone, standard = _seeded(stack)
    admin = stack.member(site)
    initial = stack.send(admin, "GET", _path(zone, standard))
    assert initial.status_code == 200, initial.text
    assert (initial.json()["treatment"], initial.json()["version"]) == ("action_plan_required", 0)
    changed = stack.send(
        admin, "PUT", _path(zone, standard), {"treatment": "controlled_risk", "reason": REASON}
    )
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert (body["treatment"], body["version"], body["reason"]) == ("controlled_risk", 1, REASON)
    assert body["set_by"]["role_in_use"] == "administrator"
    (record,) = stack.records(zone)
    content = record["content"]
    assert (content["version"], content["treatment"], content["previous_treatment"]) == (
        1,
        "controlled_risk",
        "action_plan_required",
    )
    assert content["reason"] == REASON and content["applies_to_new_findings_only"] is True
    assert record["actor_unit"] == "U-04" and record["actor_role_in_use"] == "administrator"
    (row,) = stack.rows(zone)
    assert row["record_id"] == record["record_id"] == uuid.UUID(body["record_id"])
    assert (row["version"], row["treatment"]) == (1, "controlled_risk")
    assert stack.send(admin, "GET", _path(zone, standard)).json() == body
    back = stack.send(
        admin,
        "PUT",
        _path(zone, standard),
        {"treatment": "action_plan_required", "reason": REASON},
    )
    assert (back.json()["version"], back.json()["treatment"]) == (2, "action_plan_required")
    assert [r["content"]["previous_treatment"] for r in stack.records(zone)] == [
        "action_plan_required",
        "controlled_risk",
    ]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"treatment": "controlled_risk"}, "loop_configuration_change_reason_required"),
        (
            {"treatment": "controlled_risk", "reason": "corto"},
            "loop_configuration_change_reason_required",
        ),
        ({"treatment": "discarded", "reason": REASON}, None),
        ({"treatment": "controlled_risk", "reason": REASON, "extra": 1}, None),
    ],
)
def test_invalid_changes_write_nothing(
    stack: TreatmentStack, body: dict[str, Any], expected: str | None
) -> None:
    site, zone, standard = _seeded(stack)
    response = stack.send(stack.member(site), "PUT", _path(zone, standard), body)
    status, code, detail = _error(response)
    assert (status, code) == (400, "invalid_request") or status == 422, response.text
    assert detail == expected
    assert stack.records(zone) == [] and stack.rows(zone) == []


def test_without_catalog_manage_or_out_of_zone_nothing_is_written(stack: TreatmentStack) -> None:
    """``m_sin_permiso``: la coordinación SST no tiene ``catalog.manage``."""
    site, zone, standard = _seeded(stack)
    coordinator = stack.member(site, Role.COORDINATOR_SST)
    body = {"treatment": "controlled_risk", "reason": REASON}
    # La plataforma deniega como inexistente (``Authorizer.deny``: ``authorization_denied`` en la
    # auditoría y ``not_found`` hacia fuera), igual que la configuración del lazo.
    denied = stack.send(coordinator, "PUT", _path(zone, standard), body)
    assert _error(denied)[:2] == (404, "not_found"), denied.text
    admin = stack.member(site)
    # Un estándar que no está en la zona y una zona de otra organización: not_found.
    assert _error(stack.send(admin, "PUT", _path(zone, uuid.uuid4()), body))[:2] == (
        404,
        "not_found",
    )
    _other, other_zone, other_standard = _seeded(stack)
    assert _error(stack.send(admin, "PUT", _path(other_zone, other_standard), body))[:2] == (
        404,
        "not_found",
    )
    assert stack.records(zone) == [] and stack.records(other_zone) == []


def test_catalog_read_reads_and_without_it_not_found(stack: TreatmentStack) -> None:
    """TASK-623: el ``GET`` pide ``catalog.read``, como las demás lecturas del catálogo: la
    coordinación SST (sin ``catalog.manage``) lee el tratamiento vigente; una persona de la
    organización sin ningún rol (sin ``catalog.read``) recibe ``not_found``. Nada se escribe."""
    site, zone, standard = _seeded(stack)
    coordinator = stack.member(site, Role.COORDINATOR_SST)
    read = stack.send(coordinator, "GET", _path(zone, standard))
    assert read.status_code == 200, read.text
    assert (read.json()["treatment"], read.json()["version"]) == ("action_plan_required", 0)
    nobody = stack.authz.open_session(
        site.organization_id, stack.authz.add_user(site.organization_id)
    )
    denied = stack.send(nobody, "GET", _path(zone, standard))
    assert _error(denied)[:2] == (404, "not_found"), denied.text
    assert stack.records(zone) == [] and stack.rows(zone) == []


def test_simultaneous_puts_give_consecutive_versions(stack: TreatmentStack) -> None:
    site, zone, standard = _seeded(stack)
    admin = stack.member(site)
    context = stack.run(stack.authz.contexts.context_from_session(admin)).context

    async def both() -> list[Any]:
        return await asyncio.gather(
            *(
                stack.service.change(
                    context, zone, standard, treatment="controlled_risk", reason=REASON
                )
                for _ in range(3)
            ),
            return_exceptions=True,
        )

    results = stack.run(both())
    assert sorted(r.version for r in results) == [1, 2, 3], results
    assert [row["version"] for row in stack.rows(zone)] == [1, 2, 3]
    # Reloj de la base después del candado y sin retroceder: estrictamente creciente.
    effective = [row["effective_from"] for row in stack.rows(zone)]
    assert effective == sorted(set(effective))
