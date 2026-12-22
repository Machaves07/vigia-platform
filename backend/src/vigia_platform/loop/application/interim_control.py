"""``loop.lifecycle``: el control temporal de una acción (A-143; entrega 7, 7D).

Sustituye a la declaración «sin alternativa segura disponible». La solución definitiva a veces toma
tiempo: la acción sigue abierta, con su responsable y su fecha, y además dice **qué protege a las
personas mientras tanto**, quién lo comprobó, qué falta y cuándo se revisa.

``record(context, action_id, ...)``, en el orden de sus pasos:

1. **Alcance**: la acción de la organización, el hallazgo de su sujeto y ``actions.manage`` sobre
   **su zona** (el permiso que ya administra acciones). Inexistente, de otra organización, fuera de
   alcance o bajo concesión de proveedor: ``ResourceNotFound``, sin escribir nada.
2. **Que funcione**: quien lo registra confirma que lo comprobó en el sitio. Sin eso,
   ``loop_interim_control_not_working``: no hay control que registrar, y la consola dice que pares
   la máquina o restrinjas el acceso. Vigía no lo hace.
3. **Lo que se dijo**: la protección y lo que falta, de dos listas cerradas; «Otro» y solo «Otro»
   lleva su texto corto, que pasa la política base y los dos validadores del expediente.
4. **La revisión**: un **día** de la planta, ``review_days`` días naturales después del de hoy, de 1
   al máximo de la planta (``interim_control_review_max_days``, 30 como mucho); sin ellos, los de
   por defecto (15). Fuera de rango, ``loop_interim_control_review_out_of_range``. Se guarda el
   inicio de ese día en la hora de la planta, sea cual sea la hora de la comprobación: el aviso
   sale ese día y todo el que lo dice nombra el mismo.
5. **En una sola transacción**, con los candados de la evidencia de la acción (el hallazgo y
   después sus acciones): la acción es la **vigente** y está viva; ``previous_control_id`` cita el
   último control de **esa** acción (nulo en el primero), y si otra persona registró uno entre
   medias es ``loop_transition_not_allowed``. Se escriben el registro ``interim_control_recorded``,
   su fila y, si lleva foto, **su** entrada de evidencia (``EvidenceService.write_in``, con la
   hora de aquí): las dos cosas o ninguna. Una foto sin su control contaría como evidencia de la
   solución definitiva y dejaría cerrar el caso.

**No cambia el estado del hallazgo ni la fecha de la acción**: no hay transición en la tabla de §4.1
para él, así que el caso sigue abierto, cuenta como abierto y vence igual. Cada revisión es un
registro nuevo que cita al anterior; ninguno se reescribe. Si la acción se sustituye por otra, el
control no la sigue: hay que volver a comprobarlo.

``mark_due(transaction)`` es la tarea diaria ``interim_control_review_due``: avisa **una vez** de
cada control vigente cuya revisión llegó a su fecha. Vigente es el último de una acción que sigue
siendo la de un hallazgo abierto: uno ya revisado, o de un caso cerrado, no avisa. La marca
``notified_at`` y el aviso van en la misma transacción.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import text

from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import EscritorExpediente, LedgerDatabase
from vigia_platform.ledger.free_text import FreeTextField, FreeTextRejected, apply_base_policy
from vigia_platform.loop.adapters.attachments.verify import AttachmentClaim
from vigia_platform.loop.application.actions import (
    LIVE_ACTION_STATES,
    ActionRejected,
    ActionRequestInvalid,
    LoopFinding,
    action_rows,
    actor_snapshot,
    finding_from,
    read_finding,
    written,
)
from vigia_platform.loop.application.evidence import (
    ACTION_RESOURCE_KIND,
    AttachmentVerifier,
    EvidenceService,
)
from vigia_platform.loop.application.locks import lock_actions, lock_finding
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.detail_codes import LoopDetailCode
from vigia_platform.loop.domain.enums import (
    DefinitiveSolutionMissing,
    FindingLifecycleState,
    InterimProtection,
)
from vigia_platform.loop.projection.store import LoopProjectionStore
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.ids import uuid7
from vigia_platform.shared.outbox.publish import NewEvent, OutboxPort
from vigia_platform.shared.outbox.registries import (
    PeriodicTask,
    PeriodicTaskRegistry,
    Schedule,
    TaskIteration,
)
from vigia_platform.shared.signing.keys import format_timestamp, to_millisecond
from vigia_platform.shared.trial import trial_sql

__all__ = [
    "DETAIL_MAX_CHARS",
    "DETAIL_MIN_CHARS",
    "INTERIM_CONTROL_RECORDED",
    "INTERIM_CONTROL_REVIEW_DUE",
    "SCHEDULE",
    "TASK_NAME",
    "ControlPhoto",
    "InterimControlResult",
    "InterimControlService",
    "detail_of",
    "register_interim_control_review_due",
    "review_due",
]

INTERIM_CONTROL_RECORDED: Final = "interim_control_recorded"
INTERIM_CONTROL_REVIEW_DUE: Final = "interim_control_review_due"
TASK_NAME: Final = "interim_control_review_due"
SCHEDULE: Final = Schedule.daily(hour=6)
"""Diaria, por organización, a la misma hora que las demás revisiones ``[estimación propia]``."""
DETAIL_MIN_CHARS: Final = 5
DETAIL_MAX_CHARS: Final = 200
"""Los límites del texto de «Otro» (``InterimDetail``, ``laz_0054``)."""

S = FindingLifecycleState
_WITH_CONTROL: Final = frozenset({S.ACTION_ASSIGNED, S.OVERDUE})
_PROTECTION: Final = FreeTextField(
    INTERIM_CONTROL_RECORDED, "/protection_detail", DETAIL_MIN_CHARS, DETAIL_MAX_CHARS
)
_MISSING: Final = FreeTextField(
    INTERIM_CONTROL_RECORDED, "/missing_detail", DETAIL_MIN_CHARS, DETAIL_MAX_CHARS
)

_ACTION: Final = text(
    "SELECT a.action_id, f.finding_state_id, f.organization_id, f.plant_id, f.zone_id,"
    " f.subject_kind, f.subject_id, f.anchor_record_id, f.lifecycle_state,"
    " f.previous_lifecycle_state, f.due_at, f.current_action_id, f.single_occupancy_zone,"
    " f.aggregation_window_minutes FROM loop.corrective_action AS a"
    " JOIN loop.finding_state AS f ON f.organization_id = a.organization_id"
    " AND f.plant_id = a.plant_id AND f.subject_id = a.subject_id"
    " WHERE a.organization_id = :organization_id AND a.action_id = :action_id"
)
_LAST: Final = text(
    "SELECT c.control_id FROM loop.interim_control AS c"
    " WHERE c.organization_id = :organization_id AND c.plant_id = :plant_id"
    " AND c.action_id = :action_id AND NOT EXISTS (SELECT 1 FROM loop.interim_control AS n"
    " WHERE n.organization_id = c.organization_id AND n.previous_control_id = c.control_id)"
)
"""El último de la cadena de la acción: el que nadie cita (una sola fila, por sus índices)."""
_INSERT: Final = text(
    "INSERT INTO loop.interim_control (control_id, organization_id, plant_id, zone_id, subject_id,"
    " action_id, record_id, previous_control_id, protection, protection_detail, missing,"
    " missing_detail, evidence_entry_id, verified_by, verified_at, review_due_at) VALUES"
    " (:control_id, :organization_id, :plant_id, :zone_id, :subject_id, :action_id, :record_id,"
    " :previous_control_id, :protection, :protection_detail, :missing, :missing_detail,"
    " :evidence_entry_id, CAST(:verified_by AS jsonb), :verified_at, :review_due_at)"
)
_MARK_DUE: Final = text(
    "UPDATE loop.interim_control AS c SET notified_at = :at FROM loop.finding_state AS f"
    " WHERE c.organization_id = :organization_id AND c.notified_at IS NULL"
    " AND c.review_due_at <= :at AND f.organization_id = c.organization_id"
    " AND f.plant_id = c.plant_id AND f.subject_id = c.subject_id"
    " AND f.current_action_id = c.action_id"
    " AND f.lifecycle_state IN ('action_assigned', 'overdue')"
    " AND NOT EXISTS (SELECT 1 FROM loop.interim_control AS n"
    " WHERE n.organization_id = c.organization_id AND n.previous_control_id = c.control_id)"
    " AND NOT @TRIAL@"
    " RETURNING c.control_id, c.plant_id, c.zone_id, c.subject_id, c.action_id,"
    " c.review_due_at".replace("@TRIAL@", trial_sql("f"))
)


def detail_of(value: object, field: FreeTextField, *, other: bool) -> str | None:
    """El texto de «Otro» en NFC; obligatorio con «Otro» y prohibido sin él."""
    if not other:
        if value is not None:
            raise ActionRequestInvalid("el texto va solo con other")
        return None
    if not isinstance(value, str):
        raise ActionRequestInvalid("other exige su texto")
    try:
        normalized = apply_base_policy(value, field)
    except FreeTextRejected:
        raise ActionRequestInvalid("texto rechazado por la política base") from None
    if len(normalized.strip()) < field.min_length:
        raise ActionRequestInvalid("texto más corto que su mínimo")
    return normalized


def review_due(
    value: object, at: datetime, timezone: str, *, default_days: int, max_days: int
) -> datetime:
    """El inicio, en la planta, del día en que se revisa: ``value`` días después del de ``at``."""
    days = default_days if value is None else value
    if type(days) is not int:
        raise ActionRequestInvalid("review_days es un entero")
    if not 1 <= days <= max_days:
        raise ActionRejected(LoopDetailCode.INTERIM_CONTROL_REVIEW_OUT_OF_RANGE)
    place = ZoneInfo(timezone)
    day = at.astimezone(place).date() + timedelta(days=days)
    return datetime.combine(day, time.min, place).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ControlPhoto:
    """La foto del control, ya subida: su adjunto, qué muestra y con qué cargo se tomó."""

    attachment: AttachmentClaim
    description: str
    performed_by_role: str


@dataclass(frozen=True, slots=True)
class InterimControlResult:
    """El recibo del control: el estado y la fecha de la acción, los de antes."""

    finding_state_id: uuid.UUID
    action_id: uuid.UUID
    control_id: uuid.UUID
    previous_control_id: uuid.UUID | None
    record_id: uuid.UUID
    lifecycle_state: FindingLifecycleState
    due_at: datetime | None
    review_due_at: datetime
    """El inicio de un día de la planta: no dice a qué hora se comprobó."""
    verified_at: datetime
    """La marca **exacta** del registro; a una persona se le devuelve ``presented_at``."""
    presented_at: datetime
    time_aggregated: bool


@repository
class InterimControlService:
    """``loop.lifecycle``: registrar y revisar el control temporal, y su tarea diaria."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        writer: EscritorExpediente,
        authorizer: Authorizer,
        clock: Clock,
        configuration: PostgresLoopConfigurationRepository | None = None,
        outbox: OutboxPort | None = None,
        store: LoopProjectionStore | None = None,
        random_bytes: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self._database = database
        self._writer = writer
        self._authorizer = authorizer
        self._clock = clock
        self._configuration = (
            configuration
            if configuration is not None
            else PostgresLoopConfigurationRepository(database)
        )
        self._outbox = outbox
        self._store = store if store is not None else LoopProjectionStore()
        self._random_bytes = random_bytes
        self._evidence = EvidenceService(
            database=database,
            writer=writer,
            authorizer=authorizer,
            clock=clock,
            store=self._store,
            random_bytes=random_bytes,
        )

    def __repr__(self) -> str:
        return "InterimControlService()"

    async def record(
        self,
        context: ScopeContext,
        action_id: uuid.UUID,
        *,
        works_on_site: bool,
        protection: InterimProtection,
        missing: DefinitiveSolutionMissing,
        protection_detail: object = None,
        missing_detail: object = None,
        review_days: object = None,
        photo: ControlPhoto | None = None,
        verifier: AttachmentVerifier | None = None,
        previous_control_id: uuid.UUID | None = None,
    ) -> InterimControlResult:
        """Registra el control temporal de ``action_id``, o su revisión si cita al anterior."""
        authorized, place = await self._authorized(context, action_id)
        if works_on_site is not True:
            raise ActionRejected(LoopDetailCode.INTERIM_CONTROL_NOT_WORKING)
        chosen, pending = InterimProtection(protection), DefinitiveSolutionMissing(missing)
        chosen_text = detail_of(
            protection_detail, _PROTECTION, other=chosen is InterimProtection.OTHER
        )
        pending_text = detail_of(
            missing_detail, _MISSING, other=pending is DefinitiveSolutionMissing.OTHER
        )
        at = to_millisecond(self._clock.now())
        entry = (
            None
            if photo is None
            else await self._evidence.prepared(
                authorized,
                place,
                description=photo.description,
                performed_by_role=photo.performed_by_role,
                performed_at=at,
                attachments=(photo.attachment,),
                verifier=verifier,
            )
        )
        writer_context = with_unit(authorized, ActorUnit.U04)
        async with self._database.transaction(writer_context) as transaction:
            await lock_finding(transaction, place.organization_id, place.subject_id)
            actions = action_rows(
                await lock_actions(
                    transaction, place.organization_id, place.plant_id, place.subject_id
                )
            )
            current = await read_finding(transaction, place.finding_state_id)
            action = actions.get(action_id)
            if (
                current is None
                or action is None
                or current.state not in _WITH_CONTROL
                or current.current_action_id != action_id
                or action.state not in LIVE_ACTION_STATES
            ):
                raise ActionRejected(LoopDetailCode.TRANSITION_NOT_ALLOWED)
            await self._follows(transaction, current, action_id, previous_control_id)
            settings, _version = await self._configuration.settings_in(
                transaction, current.plant_id
            )
            timezone = await self._configuration.plant_timezone_in(transaction, current.plant_id)
            if timezone is None:  # pragma: no cover - el hallazgo es de una planta que existe
                raise ResourceNotFound()
            due_at = review_due(
                review_days,
                at,
                timezone,
                default_days=settings["interim_control_review_default_days"],
                max_days=settings["interim_control_review_max_days"],
            )
            evidence_entry_id = None
            if entry is not None:
                evidence_entry_id, _record = await self._evidence.write_in(
                    transaction, writer_context, current, action_id, entry, at, of_control=True
                )
            control_id = uuid7(self._clock, self._random_bytes)
            record_id = uuid7(self._clock, self._random_bytes)
            signer = actor_snapshot(writer_context)
            optional = {
                "previous_control_id": previous_control_id,
                "protection_detail": chosen_text,
                "missing_detail": pending_text,
                "evidence_entry_id": evidence_entry_id,
            }
            content: dict[str, Any] = {
                "control_id": str(control_id),
                "subject_kind": current.subject_kind,
                "subject_id": str(current.subject_id),
                "action_id": str(action_id),
                "protection": chosen.value,
                "works_on_site": True,
                "missing": pending.value,
                "verified_by": signer,
                "verified_at": format_timestamp(at),
                "review_due_at": format_timestamp(due_at),
                **{name: str(value) for name, value in optional.items() if value is not None},
            }
            result, _step = await self._store.write_and_apply(
                transaction,
                self._writer,
                writer_context,
                INTERIM_CONTROL_RECORDED,
                content,
                scope=current.scope,
                events=(),
                occurred_at=at,
                record_id=record_id,
            )
            receipt = written(result)
            await transaction.execute(
                _INSERT,
                {
                    "control_id": control_id,
                    "organization_id": current.organization_id,
                    "plant_id": current.plant_id,
                    "zone_id": current.zone_id,
                    "subject_id": current.subject_id,
                    "action_id": action_id,
                    "record_id": receipt.record_id,
                    "protection": chosen.value,
                    "missing": pending.value,
                    "verified_by": json.dumps(signer, ensure_ascii=False),
                    "verified_at": at,
                    "review_due_at": due_at,
                    **optional,
                },
            )
        return InterimControlResult(
            finding_state_id=current.finding_state_id,
            action_id=action_id,
            control_id=control_id,
            previous_control_id=previous_control_id,
            record_id=receipt.record_id,
            lifecycle_state=current.state,
            due_at=current.due_at,
            review_due_at=due_at,
            verified_at=at,
            presented_at=current.presented(at),
            time_aggregated=current.single_occupancy_zone,
        )

    async def mark_due(self, transaction: Transaction) -> int:
        """Avisa de los controles vigentes cuya revisión llegó; devuelve cuántos (la segunda
        ejecución, ninguno). No escribe el expediente ni cambia ningún estado. De un caso del ensayo
        no avisa (``shared.trial``)."""
        now = to_millisecond(self._clock.now())
        rows = (
            await transaction.execute(
                _MARK_DUE,
                {
                    "organization_id": transaction.context.organization_id,
                    "at": now,
                    "now": now,
                },
            )
        ).all()
        if rows and self._outbox is None:
            raise RuntimeError("la tarea interim_control_review_due necesita la bandeja de salida")
        for row in sorted(rows, key=lambda row: str(row.control_id)):
            assert self._outbox is not None  # noqa: S101 - comprobado arriba
            await self._outbox.publish(
                transaction,
                NewEvent(
                    event_name=INTERIM_CONTROL_REVIEW_DUE,
                    plant_id=uuid.UUID(str(row.plant_id)),
                    payload={
                        "zone_id": str(row.zone_id),
                        "subject_id": str(row.subject_id),
                        "action_id": str(row.action_id),
                        "control_id": str(row.control_id),
                        "review_due_at": format_timestamp(row.review_due_at),
                    },
                ),
            )
        return len(rows)

    # --- pasos -----------------------------------------------------------------------------------

    async def _authorized(
        self, context: ScopeContext, action_id: uuid.UUID
    ) -> tuple[ScopeContext, LoopFinding]:
        """Paso 1: la acción y su hallazgo, y ``actions.manage`` sobre su zona."""
        if not isinstance(context, ScopeContext) or type(action_id) is not uuid.UUID:
            raise ResourceNotFound()
        rows = await self._database.read(
            context, _ACTION, {"organization_id": context.organization_id, "action_id": action_id}
        )
        if not rows:
            raise ResourceNotFound()
        place = finding_from(rows[0])
        resource = Resource(
            place.organization_id,
            ACTION_RESOURCE_KIND,
            action_id,
            plant_id=place.plant_id,
            zone_id=place.zone_id,
        )
        authorized = await self._authorizer.authorize(
            context, PermissionKey.ACTIONS_MANAGE, resource
        )
        if authorized.concession_id is not None:  # pragma: no cover - la matriz ya lo deniega
            await self._authorizer.deny(authorized, PermissionKey.ACTIONS_MANAGE, resource)
        return authorized, place

    @staticmethod
    async def _follows(
        transaction: Transaction,
        current: LoopFinding,
        action_id: uuid.UUID,
        previous: uuid.UUID | None,
    ) -> None:
        """``previous`` es el último control de la acción; si no, alguien se adelantó."""
        row = (await transaction.execute(_LAST, _action_key(current, action_id))).first()
        last = None if row is None else uuid.UUID(str(row.control_id))
        if last != previous:
            raise ActionRejected(LoopDetailCode.TRANSITION_NOT_ALLOWED)


def _action_key(current: LoopFinding, action_id: uuid.UUID) -> dict[str, Any]:
    return {
        "organization_id": current.organization_id,
        "plant_id": current.plant_id,
        "action_id": action_id,
    }


def register_interim_control_review_due(
    registry: PeriodicTaskRegistry, service: InterimControlService
) -> PeriodicTask:
    """Registra ``interim_control_review_due`` (diaria, por organización) en el planificador."""

    async def handler(transaction: Transaction) -> None:
        await service.mark_due(transaction)

    return registry.register(
        TASK_NAME,
        SCHEDULE,
        handler,
        unit=ActorUnit.U04,
        iteration=TaskIteration.PER_ORGANIZATION,
    )
