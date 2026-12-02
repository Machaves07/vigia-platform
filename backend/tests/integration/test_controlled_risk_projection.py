"""«Riesgo controlado» en la proyección del lazo (TASK-619), contra PostgreSQL 16 real como
``vigia_app`` sobre ``LoopWorld`` (hallazgos ingresados por la ruta del contrato de U-03).

- **Clasificación sola**: con el tratamiento del estándar en ``controlled_risk`` vigente en el
  ``received_at``, un hallazgo nuevo queda ``controlled_risk`` con un registro
  ``controlled_risk_classification`` del sistema (versión del tratamiento) y no está entre los
  estados de la bandeja; sin tratamiento, sigue ``received``.
- **Vale para nuevos**: una versión con ``effective_from`` posterior al ``received_at`` no lo
  clasifica (``m_tratamiento_retroactivo``), aunque se proyecte después.
- **Concurrencia**: el ``PUT`` (candado exclusivo) y la proyección (compartido) se ordenan; con el
  candado del cambio tomado, la proyección espera y ve la versión confirmada. Al revés, con el
  servicio real: un hallazgo recibido y proyectado mientras el ``PUT`` espera el candado queda
  antes de la versión nueva (``effective_from`` del reloj de la base **después** del candado;
  la mutación «``effective_from`` antes del candado» la deja antes del ``received_at``).
- **Reconstrucción** (PR-LAZ-43): ``rebuild_plant`` deja el mismo estado y el mismo resumen.
- **RLS**: como ``vigia_app``, otra organización no ve ni escribe ``loop.standard_treatment``.
- **Solo anexar**: ``UPDATE`` y ``DELETE`` sobre ``loop.standard_treatment`` se rechazan.

Solo datos sintéticos.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Final

import pytest
from sqlalchemy import text
from vigia_contracts.models import api

from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_loop_projection_rebuild import _rebuilder
from tests.laz_support import IngestedSubject, LoopOrganization, LoopWorld, loop_world
from tests.writer_support import unit_context
from vigia_platform.fleet.domain.ingest_order import IngestKind
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.ledger.free_text import FreeTextPolicyRegistry
from vigia_platform.loop.adapters.postgres.inbox_query import INBOX_STATES
from vigia_platform.loop.adapters.postgres.treatment_repository import (
    PostgresStandardTreatmentRepository,
)
from vigia_platform.loop.application.treatment import StandardTreatmentService
from vigia_platform.shared.context import ActorKind, ActorUnit, Role, ScopeContext, ScopeLevel
from vigia_platform.shared.outbox.publish import OutboxEvent

pytestmark = pytest.mark.integration

SET_BY: Final = {
    "user_id": "0193a000-0000-7000-8000-000000000619",
    "display_name": "Administración sintética",
    "role_in_use": "administrator",
}
REASON: Final = "Peligro controlado acordado en el comité de seguridad"
_INSERT: Final = text(
    "INSERT INTO loop.standard_treatment (organization_id, plant_id, zone_id, standard_id,"
    " version, treatment, effective_from, set_by, reason_es, record_id)"
    " VALUES (:organization_id, :plant_id, :zone_id, :standard_id, 1, 'controlled_risk',"
    " :effective_from, CAST(:set_by AS jsonb), :reason_es, :record_id)"
)
_COUNT: Final = text("SELECT count(*) FROM loop.standard_treatment")


@pytest.fixture(scope="module")
def world(postgres_endpoint: PostgresEndpoint) -> Iterator[LoopWorld]:
    with loop_world(postgres_endpoint, "controlled_risk_projection") as built:
        yield built


@pytest.fixture(autouse=True)
def _release_instances(world: LoopWorld) -> Iterator[None]:
    yield
    world.stack.run(world.stack.release())


def _standard_of(world: LoopWorld, organization: LoopOrganization) -> uuid.UUID:
    document = world.stack.finding(organization.site)
    return uuid.UUID(str(document["standard"]["standard_id"]))


def _set_treatment(
    world: LoopWorld,
    organization: LoopOrganization,
    standard_id: uuid.UUID,
    *,
    version: int,
    treatment: str,
    effective_from: datetime,
) -> uuid.UUID:
    """Una versión del tratamiento escrita como superusuario (la ruta la prueba aparte)."""
    record_id = uuid.uuid4()
    world.stack.execute(
        "INSERT INTO loop.standard_treatment (organization_id, plant_id, zone_id, standard_id,"
        " version, treatment, effective_from, set_by, reason_es, record_id)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10)",
        organization.organization_id,
        organization.plant_id,
        organization.zone_id,
        standard_id,
        version,
        treatment,
        effective_from,
        json.dumps(SET_BY),
        REASON,
        record_id,
    )
    return record_id


def _project(world: LoopWorld, subject: IngestedSubject) -> dict[str, Any]:
    consumer, _ = world.projection_consumer()
    assert world.deliver(consumer, world.outbox_event(subject)) == 1
    row = world.finding_state(subject)
    assert row is not None
    return row


def _classifications(world: LoopWorld, organization: LoopOrganization) -> list[dict[str, Any]]:
    return world.stack.records("controlled_risk_classification", organization.organization_id)


def _received_at(world: LoopWorld, record_id: uuid.UUID) -> datetime:
    """El ``received_at`` del registro en el expediente (el reloj de la base, no el de la
    aplicación): la marca con la que se elige la versión del tratamiento."""
    (row,) = world.stack.fetch(
        "SELECT received_at FROM ledger.ledger_record WHERE record_id = $1", record_id
    )
    received: datetime = row["received_at"]
    return received


def test_a_new_finding_of_a_controlled_risk_standard_is_classified_by_the_system(
    world: LoopWorld,
) -> None:
    organization = world.organization()
    standard_id = _standard_of(world, organization)
    record_id = _set_treatment(
        world,
        organization,
        standard_id,
        version=1,
        treatment="controlled_risk",
        effective_from=world.stack.now() - timedelta(minutes=1),
    )
    subject = world.ingest_finding(organization)
    row = _project(world, subject)
    assert row["lifecycle_state"] == "controlled_risk"
    assert row["current_classification_outcome"] == "controlled_risk"
    assert row["current_reason_category"] == "standard_treatment"
    assert (row["due_at"], row["current_action_id"]) == (None, None)
    assert row["lifecycle_state"] not in {state.value for state in INBOX_STATES}
    (classification,) = _classifications(world, organization)
    content = classification["content"]
    assert content["classified_by"] == "system"
    assert content["subject_id"] == str(subject.subject_id)
    assert content["treatment"] == {
        "record_id": str(record_id),
        "version": 1,
        "treatment": "controlled_risk",
    }
    assert row["last_record_id"] == classification["record_id"]
    # Ningún evento del lazo: no hay aviso que dar.
    assert world.stack.events("controlled_risk_classification", organization.organization_id) == []


def test_reprojecting_a_missing_subject_reuses_its_controlled_risk_record(
    world: LoopWorld,
) -> None:
    """La clave de idempotencia es el sujeto: si la proyección perdió el sujeto (se reproyecta
    desde el expediente), la llegada siguiente **reutiliza** el registro
    ``controlled_risk_classification`` que ya existe, nunca escribe otro ni reintenta sin fin."""
    organization = world.organization()
    _set_treatment(
        world,
        organization,
        _standard_of(world, organization),
        version=1,
        treatment="controlled_risk",
        effective_from=world.stack.now() - timedelta(minutes=1),
    )
    subject = world.ingest_finding(organization)
    assert _project(world, subject)["lifecycle_state"] == "controlled_risk"
    (record,) = _classifications(world, organization)
    for table in ("finding_state", "episode", "loop_projection_checkpoint"):
        world.stack.execute(
            f"DELETE FROM loop.{table} WHERE organization_id = $1",  # noqa: S608
            organization.organization_id,
        )
    assert world.finding_state(subject) is None
    consumer, _ = world.projection_consumer()
    event = dataclasses.replace(world.outbox_event(subject), event_id=uuid.uuid4())
    assert world.deliver(consumer, event) == 1
    again = world.finding_state(subject)
    assert again is not None and again["lifecycle_state"] == "controlled_risk"
    assert again["last_record_id"] == record["record_id"]
    assert [r["record_id"] for r in _classifications(world, organization)] == [record["record_id"]]


def test_without_treatment_or_with_action_plan_the_finding_stays_received(
    world: LoopWorld,
) -> None:
    organization = world.organization()
    assert _project(world, world.ingest_finding(organization))["lifecycle_state"] == "received"
    _set_treatment(
        world,
        organization,
        _standard_of(world, organization),
        version=1,
        treatment="action_plan_required",
        effective_from=world.stack.now() - timedelta(minutes=1),
    )
    assert _project(world, world.ingest_finding(organization))["lifecycle_state"] == "received"
    assert _classifications(world, organization) == []


def test_a_change_after_reception_does_not_reach_the_finding(world: LoopWorld) -> None:
    """``m_tratamiento_retroactivo``: la versión posterior al ``received_at`` no cuenta, aunque
    ya exista cuando se proyecta el hallazgo."""
    organization = world.organization()
    standard_id = _standard_of(world, organization)
    before = world.ingest_finding(organization)
    _set_treatment(
        world,
        organization,
        standard_id,
        version=1,
        treatment="controlled_risk",
        effective_from=_received_at(world, before.record_id) + timedelta(milliseconds=1),
    )
    assert _project(world, before)["lifecycle_state"] == "received"
    after = world.ingest_finding(organization)
    assert _project(world, after)["lifecycle_state"] == "controlled_risk"
    assert len(_classifications(world, organization)) == 1


def test_a_held_change_orders_the_projection_after_it(world: LoopWorld) -> None:
    """Concurrencia: con el candado exclusivo del cambio tomado (un ``PUT`` en curso), la
    proyección espera; al confirmar el cambio, ve su versión. Nunca una mezcla."""
    organization = world.organization()
    standard_id = _standard_of(world, organization)
    subject = world.ingest_finding(organization)
    database = world.stack.primary.database
    repository = PostgresStandardTreatmentRepository()
    context = unit_context(organization.organization_id, ActorUnit.U04, kind=ActorKind.SYSTEM)
    consumer, _ = world.projection_consumer()
    event = world.outbox_event(subject)
    # Anclada al ``received_at`` del registro (el reloj de la base), no al de la aplicación: la
    # versión rige desde el instante mismo de la recepción.
    effective_from = _received_at(world, subject.record_id)

    async def change_then_project() -> int:
        held = asyncio.Event()
        release = asyncio.Event()

        async def change() -> None:
            async with database.transaction(context) as transaction:
                await repository.lock(
                    transaction, organization.zone_id, standard_id, exclusive=True
                )
                held.set()
                await release.wait()
                await transaction.execute(
                    _INSERT,
                    {
                        "organization_id": organization.organization_id,
                        "plant_id": organization.plant_id,
                        "zone_id": organization.zone_id,
                        "standard_id": standard_id,
                        "effective_from": effective_from,
                        "set_by": json.dumps(SET_BY),
                        "reason_es": REASON,
                        "record_id": uuid.uuid4(),
                    },
                )

        async def project() -> int:
            await held.wait()
            async with database.transaction(context) as transaction:
                return await consumer.apply(event, transaction)

        changing = asyncio.create_task(change())
        projecting = asyncio.create_task(project())
        await held.wait()
        await asyncio.sleep(0.5)
        assert not projecting.done()  # espera el candado del cambio
        release.set()
        await changing
        return await projecting

    assert world.stack.run(change_then_project()) == 1
    row = world.finding_state(subject)
    assert row is not None and row["lifecycle_state"] == "controlled_risk"


class _Catalog:
    """``CatalogQueryPort.standard_at`` del estándar de la zona de una organización."""

    def __init__(self, organization: LoopOrganization, standard_id: uuid.UUID) -> None:
        self._organization = organization
        self._standard_id = standard_id

    async def standard_at(
        self, context: Any, zone_id: uuid.UUID, standard_id: uuid.UUID, at: datetime
    ) -> Any:
        organization = self._organization
        if (
            context.organization_id != organization.organization_id
            or zone_id != organization.zone_id
            or standard_id != self._standard_id
        ):
            raise ResourceNotFound()
        return SimpleNamespace(
            organization_id=organization.organization_id,
            plant_id=organization.plant_id,
            zone_id=zone_id,
        )


def _administrator(world: LoopWorld, organization: LoopOrganization) -> ScopeContext:
    authz = world.stack.authz
    user = authz.add_user(organization.organization_id)
    authz.assign(organization.organization_id, user, Role.ADMINISTRATOR, ScopeLevel.ORGANIZATION)
    cookie = authz.open_session(organization.organization_id, user)
    context: ScopeContext = world.stack.run(authz.contexts.context_from_session(cookie)).context
    return context


def _service(
    world: LoopWorld, organization: LoopOrganization, standard_id: uuid.UUID
) -> StandardTreatmentService:
    free_text = FreeTextPolicyRegistry()
    free_text.seal()
    return StandardTreatmentService(
        repository=PostgresStandardTreatmentRepository(),
        database=world.stack.primary.database,
        writer=world.stack.primary.writer,
        authorizer=world.stack.authz.authorizer,
        catalog=_Catalog(organization, standard_id),  # type: ignore[arg-type]
        free_text=free_text,
        clock=world.stack.authz.sessions.clock,
    )


def test_a_finding_projected_while_the_put_waits_stays_before_the_new_version(
    world: LoopWorld,
) -> None:
    """Concurrencia con el servicio real: la proyección tiene el candado compartido; el ``PUT``
    espera el exclusivo; mientras espera llega un hallazgo y se proyecta con la versión de antes
    (``received``). Al confirmar, la versión nueva rige **después** de su ``received_at``: el
    hallazgo nunca queda en una versión que no le aplicó, ni en vivo ni al reconstruir.
    ``effective_from`` antes del candado (o del reloj de la aplicación) lo deja antes."""
    organization = world.organization()
    standard_id = _standard_of(world, organization)
    admin = _administrator(world, organization)
    service = _service(world, organization, standard_id)
    document = world.stack.finding(organization.site)
    world.stack.tick()
    consumer, ports = world.projection_consumer()
    database = world.stack.primary.database
    repository = PostgresStandardTreatmentRepository()
    event_context = world.event_context(organization)

    async def scenario() -> tuple[Any, uuid.UUID, int]:
        async with database.transaction(event_context) as transaction:
            await repository.lock(transaction, organization.zone_id, standard_id, exclusive=False)
            changing = asyncio.create_task(
                service.change(
                    admin,
                    organization.zone_id,
                    standard_id,
                    treatment="controlled_risk",
                    reason=REASON,
                )
            )
            await asyncio.sleep(0.5)
            assert not changing.done()  # el PUT espera el candado exclusivo
            response = await world.stack.send(organization.site, IngestKind.FINDING, document)
            assert response.status_code == 200, response.text
            record_id = uuid.UUID(api.parse_receipt(response.content).platform_record_id)
            event = OutboxEvent(
                event_id=uuid.uuid4(),
                organization_id=organization.organization_id,
                plant_id=organization.plant_id,
                event_name="finding_received",
                partition_key=str(organization.plant_id),
                ledger_sequence=1,
                payload={"platform_record_id": str(record_id)},
                correlation_id=uuid.uuid4(),
                created_at=world.stack.now(),
            )
            applied = await consumer.apply(event, transaction)
            assert not changing.done()
        return await changing, record_id, applied

    changed, record_id, applied = world.stack.run(scenario())
    assert applied == 1
    received_at = _received_at(world, record_id)
    assert changed.version == 1
    assert changed.effective_from is not None and changed.effective_from > received_at
    (row,) = world.stack.fetch(
        "SELECT effective_from FROM loop.standard_treatment WHERE record_id = $1",
        changed.record_id,
    )
    assert row["effective_from"] == changed.effective_from
    subject = IngestedSubject(organization, IngestKind.FINDING, document, record_id)
    online = world.finding_state(subject)
    assert online is not None and online["lifecycle_state"] == "received"
    assert _classifications(world, organization) == []
    rebuilder = _rebuilder(world, ports)
    world.stack.run(rebuilder.rebuild_plant(world.context(organization), organization.plant_id))
    rebuilt = world.finding_state(subject)
    assert rebuilt is not None
    assert (rebuilt["lifecycle_state"], rebuilt["projection_digest"]) == (
        "received",
        online["projection_digest"],
    )
    # El siguiente hallazgo, ya con la versión confirmada, sí es «Riesgo controlado».
    after = world.ingest_finding(organization)
    assert _project(world, after)["lifecycle_state"] == "controlled_risk"


def test_rebuild_gives_the_same_state_and_digest(world: LoopWorld) -> None:
    organization = world.organization()
    _set_treatment(
        world,
        organization,
        _standard_of(world, organization),
        version=1,
        treatment="controlled_risk",
        effective_from=world.stack.now() - timedelta(minutes=1),
    )
    consumer, ports = world.projection_consumer()
    subject = world.ingest_finding(organization)
    assert world.deliver(consumer, world.outbox_event(subject)) == 1
    online = world.finding_state(subject)
    assert online is not None and online["lifecycle_state"] == "controlled_risk"
    rebuilder = _rebuilder(world, ports)
    world.stack.run(rebuilder.rebuild_plant(world.context(organization), organization.plant_id))
    rebuilt = world.finding_state(subject)
    assert rebuilt is not None
    for column in (
        "lifecycle_state",
        "current_classification_outcome",
        "current_reason_category",
        "classification_count",
        "projection_digest",
    ):
        assert rebuilt[column] == online[column], column


def test_rls_keeps_each_organization_to_its_own_treatments(world: LoopWorld) -> None:
    mine, other = world.organization(), world.organization()
    _set_treatment(
        world,
        other,
        _standard_of(world, other),
        version=1,
        treatment="controlled_risk",
        effective_from=world.stack.now(),
    )
    database = world.stack.primary.database
    repository = PostgresStandardTreatmentRepository()
    context = unit_context(mine.organization_id, ActorUnit.U04, kind=ActorKind.SYSTEM)
    other_standard = _standard_of(world, other)
    now = world.stack.now()

    async def read_and_write() -> tuple[int, str]:
        async with database.transaction(context) as transaction:
            rows = await repository.versions(transaction, other.zone_id, other_standard)
            raw = (await transaction.execute(_COUNT, {})).scalar_one()
        try:
            async with database.transaction(context) as transaction:
                await transaction.execute(
                    _INSERT,
                    {
                        "organization_id": other.organization_id,
                        "plant_id": other.plant_id,
                        "zone_id": other.zone_id,
                        "standard_id": uuid.uuid4(),
                        "effective_from": now,
                        "set_by": json.dumps(SET_BY),
                        "reason_es": REASON,
                        "record_id": uuid.uuid4(),
                    },
                )
        except Exception as error:
            return len(rows) + int(raw), type(error).__name__
        return len(rows) + int(raw), "written"

    seen, written = world.stack.run(read_and_write())
    assert seen == 0
    assert written != "written"


def test_the_table_is_append_only(world: LoopWorld) -> None:
    organization = world.organization()
    _set_treatment(
        world,
        organization,
        _standard_of(world, organization),
        version=1,
        treatment="controlled_risk",
        effective_from=world.stack.now(),
    )
    for statement in (
        "UPDATE loop.standard_treatment SET treatment = 'action_plan_required'"
        " WHERE organization_id = $1",
        "DELETE FROM loop.standard_treatment WHERE organization_id = $1",
    ):
        with pytest.raises(Exception):  # noqa: B017 - el disparador rechaza la mutación
            world.stack.execute(statement, organization.organization_id)
