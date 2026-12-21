"""Consumidor ``notification_engine`` (TASK-324; LC-LAZ-31; business-logic-model.md de U-04 §7.2,
``procesar_evento``; BR-LAZ-124 a 130 y 132; PAT-LAZ-RES-04 y RES-05; A-69).

Por cada evento del catálogo (``notifications.catalog``), en la transacción que el despachador abre
con el ``ScopeContext`` del evento (BR-LAZ-140):

1. **Idempotencia** por ``event_id`` (``Notification.source_event_id``): si el evento ya dejó un
   aviso en la organización, nada (``delivery.already_delivered``); dos entregas simultáneas
   chocan en ``notification_source_key`` y la segunda reintenta (``ConcurrentDelivery``).
2. **Fila del catálogo** y urgencia (``urgency_for``: las dos urgencias condicionadas).
3. **Destinatarios** (``notifications.recipients``) **antes de escribir nada**: si la identidad no
   responde, la excepción sale, no queda ninguna entrega y el evento reintenta; nunca hay
   destinatario por defecto. Los del cliente en la organización del evento; los del proveedor en
   la proveedora.
4. **Título y cuerpo** de la plantilla (``notifications.templates``), pasados por los dos
   validadores con los preparadores de la organización que recibe el aviso.
5. **Aviso en la aplicación** de inmediato, y el correo según ``delivery.email_plan``.

**Dos organizaciones.** Los avisos de la organización del evento van en la transacción del
despachador (se confirman con ``delivered``). Los del proveedor, cuando el evento es de un cliente,
van en una transacción propia de la proveedora con el contexto del sistema, **antes**: si falla,
la entrega se revierte y reintenta; si se confirma y después falla lo del cliente, el reintento la
encuentra hecha (su propia clave de idempotencia). Los avisos del proveedor no llevan planta ni zona
(son del cliente); el enlace sí apunta al objeto del cliente, que exige sesión y alcance.

**«Riesgo controlado»** (TASK-619): un ``finding_received`` cuyo hallazgo queda en «Riesgo
controlado» no deja **ningún** aviso (ni al cliente ni al proveedor): es un peligro aceptado, sin
acción posible. Se decide **por sujeto**, como la proyección, y no depende de cuál de los dos
consumidores llega antes:

- si el sujeto (el episodio del registro) ya está en ``loop.finding_state``, manda su estado
  (``controlled_risk`` o no): otro tramo del mismo episodio, o la propia proyección, ya decidió;
- si no, la misma regla y la misma tabla que el consumidor de la proyección
  (``loop.domain.treatment.treatment_at`` sobre ``loop.standard_treatment``) con el
  ``received_at`` **del registro del expediente** (``platform_record_id``), nunca el de la carga.

**A qué lleva** (A-141): el aviso de una observación guarda su ``finding_state_id``, leído de la
proyección al crearlo (``notifications.observations``); el evento solo nombra el
episodio, la detección o el registro. Una dudosa lleva a la cola de revisión con su detección. Si la
proyección todavía no la tiene (los dos consumidores reciben ``finding_received`` a la vez), guarda
la zona, que es cierta, y nunca el identificador del evento como si fuera el de la observación: la
lectura la resuelve por el evento de origen cuando ya esté.

**Orden de candados**: solo el compartido del tratamiento (``finding_received``, antes de
escribir nada). Las demás exclusiones son las claves ``notification_source_key``, que se reclaman
en orden de ``recipient_user_id`` (dos entregas del mismo evento no se interbloquean: la segunda
espera a la primera en la primera clave).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Protocol

from sqlalchemy import exc as sa_exc
from sqlalchemy import text

from vigia_platform.ledger.application.writer import violated_constraint
from vigia_platform.ledger.free_text import FreeTextPolicyRegistry, FreeTextPreparation
from vigia_platform.loop.adapters.postgres.treatment_repository import (
    PostgresStandardTreatmentRepository,
)
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.domain.enums import (
    FindingLifecycleState,
    NotificationAudience,
    NotificationUrgency,
)
from vigia_platform.loop.domain.treatment import applies_controlled_risk, treatment_at
from vigia_platform.notifications.catalog import (
    OBSERVATION_EVENTS,
    CatalogEntry,
    catalog_entry,
    subscribed_events,
)
from vigia_platform.notifications.delivery import (
    EmailPlan,
    EmailSenders,
    already_delivered,
    email_plan,
    write_notification,
)
from vigia_platform.notifications.observations import (
    Observation,
    find_observations,
    observation_ref,
)
from vigia_platform.notifications.recipients import (
    DeepLink,
    EventScope,
    RecipientDirectory,
    RecordReader,
    client_recipients,
    event_scope,
    provider_recipients,
)
from vigia_platform.notifications.templates import (
    RenderedNotification,
    facts_for,
    render,
    validated,
)
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.outbox.publish import OutboxEvent
from vigia_platform.shared.outbox.registries import Consumer, ConsumerRegistry
from vigia_platform.shared.trial import trial_before_sql

__all__ = [
    "NOTIFICATION_ENGINE",
    "NOTIFICATION_ENGINE_CONCURRENCY",
    "ConcurrentDelivery",
    "EngineContexts",
    "EngineDatabase",
    "NotificationEngine",
    "deep_link",
    "register_notification_engine",
]

NOTIFICATION_ENGINE: Final = "notification_engine"
NOTIFICATION_ENGINE_CONCURRENCY: Final = 4
"""El mamparo del diseño (``loop.worker.bulkheads.DEFAULT_CONCURRENCY``, LC-LAZ-40)."""
SOURCE_KEY_CONSTRAINT: Final = "notification_source_key_pkey"
_UNIQUE_VIOLATION: Final = "23505"

_log = get_logger("notifications.engine")

_FINDING_RECEIVED: Final = "finding_received"
_SUBJECT_STATE: Final = text(
    "SELECT lifecycle_state FROM loop.finding_state"
    " WHERE organization_id = :organization_id AND plant_id = :plant_id"
    " AND subject_kind = 'finding' AND subject_id = :subject_id"
)
"""El estado del sujeto del hallazgo si la proyección ya lo creó (TASK-619)."""
_COUNTS_SINCE: Final = text(
    "SELECT @TRIAL_BEFORE@ FROM identity.zone AS z"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id".replace(
        "@TRIAL_BEFORE@", trial_before_sql("z")
    )
)
_LINK_FIELDS: Final[Mapping[str, tuple[str, str]]] = {
    "export_available": ("export", "export_id"),
    "monthly_package_available": ("package", "package_id"),
    "commitments_recorded": ("package", "package_id"),
    "node_enrolled": ("node", "node_id"),
    "node_revoked": ("node", "node_id"),
    "node_decommissioned": ("node", "node_id"),
    "target_version_published": ("node", "node_id"),
    "update_result_received": ("node", "node_id"),
    "fleet_alarm_raised": ("node", "node_id"),
    "fleet_alarm_cleared": ("node", "node_id"),
}
"""El objeto al que lleva el aviso cuando la carga lo nombra (si no, la zona o la organización).
Los de una observación no están: la carga no nombra la que abre la consola (``_link``)."""


class ConcurrentDelivery(RuntimeError):
    """Otra entrega del mismo evento reclamó antes la clave de un destinatario.

    La transacción se revierte entera (también su correo) y el despachador reintenta: el
    reintento encuentra el evento ya entregado y termina sin efecto (PR-LAZ-40)."""

    code = "notification_concurrent_delivery"


class EngineContexts(Protocol):
    """Lo que el motor usa de ``ScopeContexts`` (U-02): el contexto del sistema de otra
    organización, como el de un evento."""

    def context_from_event(
        self, event: Any, *, unit: ActorUnit = ActorUnit.U02
    ) -> ScopeContext: ...


class EngineDatabase(Protocol):
    """La transacción propia de la proveedora (``shared.db.Database``)."""

    def transaction(self, context: ScopeContext) -> Any: ...


@dataclass(frozen=True, slots=True)
class _Organization:
    """El «evento» con el que se pide el contexto del sistema de la proveedora."""

    organization_id: uuid.UUID
    correlation_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _Draft:
    """``delivery.NotificationDraft`` de un evento en una organización."""

    entry: CatalogEntry
    source_event_id: uuid.UUID
    urgency: NotificationUrgency
    plant_id: uuid.UUID | None
    zone_id: uuid.UUID | None
    content: RenderedNotification
    deep_link: DeepLink


def _uuid(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def deep_link(event: OutboxEvent) -> DeepLink:
    """``deep_link_ref`` estructurado de lo que **nombra la carga**: un objeto del cliente, nunca
    una URL (BR-LAZ-128). El de una observación es aquí su zona: ``_observation_link`` la
    encuentra."""
    payload = event.payload
    named = _LINK_FIELDS.get(event.event_name)
    if named is not None:
        found = _uuid(payload.get(named[1]))
        if found is not None:
            return DeepLink(named[0], found)
    zone_id = _uuid(payload.get("zone_id"))
    if zone_id is not None:
        return DeepLink("zone", zone_id)
    return DeepLink("organization", event.organization_id)


@repository
class NotificationEngine:
    """El manejador de ``notification_engine`` (``ConsumerHandler``)."""

    def __init__(
        self,
        *,
        directory: RecipientDirectory,
        records: RecordReader,
        contexts: EngineContexts,
        database: EngineDatabase,
        senders: EmailSenders,
        free_text: FreeTextPolicyRegistry,
        clock: Clock,
        provider_organization_id: uuid.UUID,
        treatments: PostgresStandardTreatmentRepository | None = None,
    ) -> None:
        self._treatments = (
            treatments if treatments is not None else PostgresStandardTreatmentRepository()
        )
        self._directory = directory
        self._records = records
        self._contexts = contexts
        self._database = database
        self._senders = senders
        self._free_text = free_text
        self._clock = clock
        self._provider_organization_id = provider_organization_id

    def __repr__(self) -> str:
        return "NotificationEngine()"

    async def __call__(self, event: OutboxEvent, transaction: Transaction) -> None:
        await self.process(event, transaction)

    async def process(self, event: OutboxEvent, transaction: Transaction) -> int:
        """Procesa ``event`` y devuelve cuántos avisos creó (0 si ya estaba entregado)."""
        entry = catalog_entry(event.event_name)
        if entry is None:
            raise ValueError(f"evento no suscrito a notification_engine: {event.event_name}")
        context = transaction.context
        if context.organization_id != event.organization_id:
            raise ValueError("la transacción no es de la organización del evento")
        if event.event_name == _FINDING_RECEIVED and await self._controlled_risk(
            event, transaction
        ):
            return 0
        if await self._trial(event, transaction):
            return 0
        urgency = entry.urgency_for(event.payload)
        # Un plazo se dice por su último día, que depende de la hora de la planta (A-141).
        timezone = (
            await PostgresLoopConfigurationRepository.plant_timezone_in(transaction, event.plant_id)
            if event.plant_id is not None and "due_at" in event.payload
            else None
        )
        content = render(
            entry.template_key, facts_for(event.event_name, event.payload, timezone=timezone)
        )
        provider_id = self._provider_organization_id
        rule = entry.recipients
        client_side = entry.audience is not NotificationAudience.PROVIDER and bool(
            rule.client or rule.persons
        )
        provider_side = entry.audience is not NotificationAudience.CLIENT and bool(rule.provider)
        separate_provider = provider_side and event.organization_id != provider_id
        # Destinatarios primero (paso 3): sin respuesta de la identidad no se escribe nada.
        local: set[uuid.UUID] = set()
        scope = EventScope(None, None, ())
        if (client_side or provider_side) and await already_delivered(transaction, event.event_id):
            client_side = False
            provider_side = separate_provider
        if client_side:
            scope = await event_scope(event, transaction)
            local |= set(
                await client_recipients(
                    entry, event, scope, transaction, self._directory, self._records
                )
            )
        remote: tuple[uuid.UUID, ...] = ()
        provider_context = context
        if provider_side:
            if separate_provider:
                provider_context = self._contexts.context_from_event(
                    _Organization(provider_id, event.correlation_id), unit=ActorUnit.U04
                )
            found = await provider_recipients(entry, provider_context, self._directory)
            if separate_provider:
                remote = found
            else:
                local |= set(found)
        if not local and not remote:
            return 0
        link = await self._observation_link(event, transaction) or deep_link(event)
        created = 0
        if remote:
            draft = _Draft(entry, event.event_id, urgency, None, None, content, link)
            created += await self._provider_side(provider_context, draft, remote)
        if local:
            draft = _Draft(
                entry, event.event_id, urgency, scope.plant_id, scope.zone_id, content, link
            )
            plan = email_plan(
                entry, urgency, self._senders, under_concession=context.concession_id is not None
            )
            created += await self._write(transaction, draft, sorted(local), plan)
        return created

    async def _trial(self, event: OutboxEvent, transaction: Transaction) -> bool:
        """``True`` si el evento es de un caso del ensayo (``shared.trial``, A-152): de él no sale
        ningún aviso, aunque llegue o se registre algo cuando la zona ya cuenta.

        Manda cuándo pasó, no cuándo se recibió: de la proyección o, si aún no lo tiene, del
        registro con que llegó. Sin ninguno de los dos se avisa: el silencio nunca es el valor por
        defecto."""
        zone_id = _uuid(event.payload.get("zone_id"))
        if event.event_name not in OBSERVATION_EVENTS or zone_id is None:
            return False
        before = (
            await transaction.execute(
                _COUNTS_SINCE,
                {
                    "organization_id": event.organization_id,
                    "zone_id": zone_id,
                    "now": self._clock.now(),
                },
            )
        ).scalar()
        if before is None:
            return False
        observation = await self._observation(event, transaction)
        if observation is not None:
            return bool(observation.started_at < before)
        record_id = _uuid(event.payload.get("platform_record_id"))
        view = (
            None
            if record_id is None
            else await self._records.get(
                transaction.context, record_id, record_types=(event.event_name,)
            )
        )
        node_time = None if view is None else view.document().get("node_time")
        return (
            isinstance(node_time, Mapping)
            and datetime.fromisoformat(str(node_time["started_at"])) < before
        )

    async def _observation_link(
        self, event: OutboxEvent, transaction: Transaction
    ) -> DeepLink | None:
        """El enlace a la observación del evento, si ya se encuentra."""
        observation = await self._observation(event, transaction)
        if observation is None:
            return None
        return (
            DeepLink("queue_item", observation.subject_id)
            if observation.in_review
            else DeepLink("finding", observation.finding_state_id)
        )

    async def _observation(
        self, event: OutboxEvent, transaction: Transaction
    ) -> Observation | None:
        """La observación del evento en la proyección, o ``None`` si aún no está o no se pudo leer.

        Va en una transacción **propia**, como las lecturas de la identidad: si falla, el aviso sale
        igual, con su zona, y la lectura lo resolverá. El despachador ya entrega dentro de un punto
        de guardado, que no admite otro (``Transaction.savepoint``): en la suya, un fallo lo
        perdería."""
        if event.event_name not in OBSERVATION_EVENTS:
            return None
        try:
            async with self._database.transaction(transaction.context) as own:

                async def rows(statement: Any, parameters: Mapping[str, Any]) -> Sequence[Any]:
                    found: Sequence[Any] = (await own.execute(statement, parameters)).all()
                    return found

                (observation,) = await find_observations(
                    rows, event.organization_id, (observation_ref(event.payload),), None
                )
        except Exception:
            _log.exception(
                "no se pudo buscar la observación del aviso: queda con su zona",
                event_name=event.event_name,
                event_id=str(event.event_id),
            )
            return None
        return observation

    async def _controlled_risk(self, event: OutboxEvent, transaction: Transaction) -> bool:
        """``True`` si el hallazgo del evento queda en «Riesgo controlado» (TASK-619).

        Lee el registro del evento (``platform_record_id``): su ``received_at`` es el de la
        cadena, el mismo con el que decide la proyección. Si el sujeto ya existe manda su estado;
        si no, el tratamiento vigente en ese ``received_at``. Sin registro legible (la ingesta
        escribe el registro y el evento en la misma transacción, así que solo pasa con eventos
        sintéticos), el hallazgo sigue el lazo y se avisa, como antes de TASK-619: el silencio
        nunca es el valor por defecto."""
        record_id = _uuid(event.payload.get("platform_record_id"))
        view = (
            None
            if record_id is None
            else await self._records.get(
                transaction.context, record_id, record_types=(_FINDING_RECEIVED,)
            )
        )
        if view is None:
            return False
        document = view.document()
        zone_id = _uuid(document.get("zone_id"))
        standard = document.get("standard")
        standard_id = _uuid(standard.get("standard_id")) if isinstance(standard, Mapping) else None
        episode = document.get("episode")
        subject_id = _uuid(episode.get("episode_id")) if isinstance(episode, Mapping) else None
        if zone_id is None or standard_id is None or subject_id is None:
            return False
        await self._treatments.lock(transaction, zone_id, standard_id, exclusive=False)
        subject = (
            await transaction.execute(
                _SUBJECT_STATE,
                {
                    "organization_id": event.organization_id,
                    "plant_id": view.plant_id,
                    "subject_id": subject_id,
                },
            )
        ).first()
        if subject is not None:
            return str(subject.lifecycle_state) == FindingLifecycleState.CONTROLLED_RISK.value
        stored = await self._treatments.versions(transaction, zone_id, standard_id)
        return applies_controlled_risk(
            treatment_at((entry.current for entry in stored), view.received_at)
        )

    async def _provider_side(
        self, provider_context: ScopeContext, draft: _Draft, users: Sequence[uuid.UUID]
    ) -> int:
        """Los avisos de la proveedora en su propia transacción (contexto del sistema)."""
        async with self._database.transaction(provider_context) as transaction:
            if await already_delivered(transaction, draft.source_event_id):
                return 0
            plan = email_plan(draft.entry, draft.urgency, self._senders, under_concession=False)
            created: int = await self._write(transaction, draft, users, plan)
            return created

    async def _write(
        self,
        transaction: Transaction,
        draft: _Draft,
        users: Sequence[uuid.UUID],
        plan: tuple[EmailPlan, str | None],
    ) -> int:
        organization_id = transaction.context.organization_id
        await self._prepare(transaction)
        checked = _Draft(
            draft.entry,
            draft.source_event_id,
            draft.urgency,
            draft.plant_id,
            draft.zone_id,
            validated(self._free_text, draft.content, organization_id),
            draft.deep_link,
        )
        try:
            for user_id in sorted(users):
                await write_notification(transaction, checked, user_id, plan, self._clock)
        except sa_exc.IntegrityError as error:
            if violated_constraint(error, _UNIQUE_VIOLATION) == SOURCE_KEY_CONSTRAINT:
                raise ConcurrentDelivery(str(draft.source_event_id)) from error
            raise
        return len(users)

    async def _prepare(self, transaction: Transaction) -> None:
        """Los preparadores de los validadores (la lista de vocabulario de la organización que
        recibe el aviso), en su transacción, como hace el escritor (PAT-LAZ-REN-02)."""
        if not self._free_text.has_preparers:
            return

        async def rows(statement: Any, parameters: Mapping[str, Any]) -> Sequence[Any]:
            return (await transaction.execute(statement, parameters)).all()

        await self._free_text.prepare(
            FreeTextPreparation(
                organization_id=transaction.context.organization_id,
                rows=rows,
                clock=self._clock,
            )
        )


def register_notification_engine(
    registry: ConsumerRegistry, engine: NotificationEngine
) -> Consumer:
    """Registra ``notification_engine`` (U-04, sin dependencia externa: el correo lo envía el
    adaptador del ``EmailSenderPort``, que tiene su propio circuito)."""
    return registry.register(
        Consumer(
            consumer_name=NOTIFICATION_ENGINE,
            unit=ActorUnit.U04,
            subscribed_events=subscribed_events(),
            handler=engine,
        )
    )
