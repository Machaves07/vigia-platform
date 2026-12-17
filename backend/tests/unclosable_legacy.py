"""Las declaraciones «sin alternativa segura» de antes de A-143, para probar que se siguen leyendo.

La plataforma ya no las escribe (``UnclosableService.declare`` las rechaza). Las que hubiera en un
expediente se leen, se revisan, se convierten en acción, se exportan y se verifican igual, y para
probarlo hace falta escribirlas: este módulo conserva el camino que las escribía hasta la entrega 7
(LC-LAZ-09, SUP-U05-12), tal cual. Solo lo usan las pruebas.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.catalog.domain.ports import PlantPolicyState
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.identity.authz.context import with_unit
from vigia_platform.ledger.free_text import FreeTextField
from vigia_platform.loop.application.actions import LoopFinding, read_finding
from vigia_platform.loop.application.locks import lock_finding
from vigia_platform.loop.application.unclosable import (
    FINDING_UNCLOSABLE,
    UNCLOSABLE_STATE_DECLARED,
    DeclarationResult,
    UnclosableRejected,
    UnclosableService,
    _license,
    _log,
    _signer_snapshot,
    _text,
    _written,
    review_date,
)
from vigia_platform.loop.detail_codes import LoopDetailCode
from vigia_platform.loop.domain.lifecycle import (
    Accepted,
    DeclareUnclosable,
    LifecycleCode,
    PolicyStatus,
    Rejected,
    transition,
)
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.ids import uuid7
from vigia_platform.shared.outbox.publish import NewEvent
from vigia_platform.shared.signing.keys import format_timestamp, to_millisecond

__all__ = ["LegacyUnclosableService", "five_fields", "policy_status"]

DECISION_DATE_PATTERN: Final = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"
"""``CalendarDate`` de ``loop.record_types`` (DE §2.7)."""

_DECISION_DATE: Final = re.compile(DECISION_DATE_PATTERN)

EVALUATED_ALTERNATIVE_FIELD: Final = FreeTextField(
    UNCLOSABLE_STATE_DECLARED, "/evaluated_alternative", 20, 2000
)
REJECTION_REASON_FIELD: Final = FreeTextField(
    UNCLOSABLE_STATE_DECLARED, "/rejection_reason", 20, 2000
)
COMPENSATORY_MEASURE_FIELD: Final = FreeTextField(
    UNCLOSABLE_STATE_DECLARED, "/compensatory_measure", 20, 2000
)

_RESPONSIBLE: Final = text(
    "SELECT user_id, display_name FROM identity.user_account"
    " WHERE organization_id = :organization_id AND user_id = :user_id AND status = 'active'"
)

_INSERT_DECLARATION: Final = text(
    "INSERT INTO loop.unclosable_declaration (declaration_id, organization_id, plant_id, zone_id,"
    " subject_kind, subject_id, record_id, evaluated_alternative, rejection_reason,"
    " responsible_user_id, decision_date, compensatory_measure, review_due_at, policy_id,"
    " policy_version, policy_document_sha256, signer, declared_at)"
    " VALUES (:declaration_id, :organization_id, :plant_id, :zone_id, :subject_kind, :subject_id,"
    " :record_id, :evaluated_alternative, :rejection_reason, :responsible_user_id, :decision_date,"
    " :compensatory_measure, :review_due_at, :policy_id, :policy_version,"
    " :policy_document_sha256, CAST(:signer AS jsonb), :declared_at)"
)

_DECLARE_CODES: Final[Mapping[LifecycleCode, LoopDetailCode]] = {
    LifecycleCode.TRANSITION_NOT_ALLOWED: LoopDetailCode.TRANSITION_NOT_ALLOWED,
    LifecycleCode.UNCLOSABLE_FIELDS_INCOMPLETE: LoopDetailCode.UNCLOSABLE_FIELDS_INCOMPLETE,
    LifecycleCode.UNCLOSABLE_POLICY_NOT_SIGNED: LoopDetailCode.UNCLOSABLE_POLICY_NOT_SIGNED,
    LifecycleCode.UNCLOSABLE_POLICY_UNAVAILABLE: LoopDetailCode.UNCLOSABLE_POLICY_UNAVAILABLE,
    LifecycleCode.UNCLOSABLE_POLICY_REVOKED: LoopDetailCode.UNCLOSABLE_POLICY_REVOKED,
    LifecycleCode.UNCLOSABLE_REVIEW_DATE_OUT_OF_RANGE: (
        LoopDetailCode.UNCLOSABLE_REVIEW_DATE_OUT_OF_RANGE
    ),
    LifecycleCode.SIGNER_LICENSE_MISSING: LoopDetailCode.SIGNER_LICENSE_MISSING,
}


def policy_status(state: PlantPolicyState) -> PolicyStatus:
    """El estado de la política para la máquina (§2.7; BR-LAZ-53 y 56).

    ``GateQueryPort.plant_policy`` de U-03 (v1.5) expone ``loaded``: ``false`` es «la planta no
    tiene la política firmada» (``unclosable_policy_not_signed``, la compuerta que falta). Una
    marca de revocación, si el puerto la añade, se honra (``unclosable_policy_revoked``); U-04
    nunca interpreta los criterios por su cuenta (BR-LAZ-55)."""
    if getattr(state, "revoked", False):
        return PolicyStatus.REVOKED
    return PolicyStatus.LOADED if state.loaded else PolicyStatus.NOT_SIGNED


def _decision_date(value: object) -> str:
    """La fecha de la decisión (campo 4): ``AAAA-MM-DD`` y un día que exista."""
    if not isinstance(value, str) or _DECISION_DATE.fullmatch(value) is None:
        raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_FIELDS_INCOMPLETE)
    try:
        date.fromisoformat(value)
    except ValueError:
        raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_FIELDS_INCOMPLETE) from None
    return value


@dataclass(frozen=True, slots=True)
class FiveFields:
    """Los cinco campos de §2.7, ya validados (los textos en NFC)."""

    evaluated_alternative: str
    rejection_reason: str
    responsible_user_id: uuid.UUID
    decision_date: str
    compensatory_measure: str


def five_fields(
    *,
    evaluated_alternative: object,
    rejection_reason: object,
    responsible_user_id: object,
    decision_date: object,
    compensatory_measure: object,
) -> FiveFields:
    """Los cinco campos a la vez (BR-LAZ-52): falta cualquiera, ``unclosable_fields_incomplete``."""
    if type(responsible_user_id) is not uuid.UUID:
        raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_FIELDS_INCOMPLETE)
    return FiveFields(
        evaluated_alternative=_text(evaluated_alternative, EVALUATED_ALTERNATIVE_FIELD),
        rejection_reason=_text(rejection_reason, REJECTION_REASON_FIELD),
        responsible_user_id=responsible_user_id,
        decision_date=_decision_date(decision_date),
        compensatory_measure=_text(compensatory_measure, COMPENSATORY_MEASURE_FIELD),
    )


@dataclass(frozen=True, slots=True)
class _LoadedPolicy:
    """La política vigente tal como se copia al registro (§2.7; BR-LAZ-55)."""

    policy_id: uuid.UUID
    version: int
    signed_at: datetime
    document_sha256: str
    status: PolicyStatus

    @classmethod
    def of(cls, state: PlantPolicyState) -> _LoadedPolicy:
        """La política ``loaded`` completa; si el puerto la deja a medias, fallo cerrado."""
        if (
            state.policy_id is None
            or state.version is None
            or state.signed_at is None
            or state.document_sha256 is None
        ):
            raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_POLICY_UNAVAILABLE)
        return cls(
            policy_id=state.policy_id,
            version=state.version,
            signed_at=to_millisecond(state.signed_at),
            document_sha256=state.document_sha256,
            status=PolicyStatus.LOADED,
        )


@repository
class LegacyUnclosableService(UnclosableService):
    """``UnclosableService`` con el ``declare`` de antes de A-143."""

    async def declare(  # type: ignore[override]
        self,
        context: ScopeContext,
        finding_state_id: uuid.UUID,
        *,
        evaluated_alternative: object,
        rejection_reason: object,
        responsible_user_id: object,
        decision_date: object,
        compensatory_measure: object,
        review_due_at: object = None,
        professional_license: object = None,
    ) -> DeclarationResult:
        """Declara SIN ALTERNATIVA SEGURA DISPONIBLE el hallazgo ``finding_state_id``."""
        authorized, place = await self._authorized(context, finding_state_id)
        # El orden de los pasos es el de ``business-logic-model.md`` §8.2: la política (paso 2)
        # antes que los cinco campos (paso 3). Así el fallo cerrado del puerto (BR-LAZ-54) es
        # incondicional: sin respuesta del puerto no hay declaración, ni con el cuerpo a medias.
        policy = await self._policy(authorized, place)
        fields = five_fields(
            evaluated_alternative=evaluated_alternative,
            rejection_reason=rejection_reason,
            responsible_user_id=responsible_user_id,
            decision_date=decision_date,
            compensatory_measure=compensatory_measure,
        )
        writer_context = with_unit(authorized, ActorUnit.U04)
        async with self._database.transaction(writer_context) as transaction:
            await lock_finding(transaction, place.organization_id, place.subject_id)
            current = await read_finding(transaction, finding_state_id)
            if current is None or current.subject_id != place.subject_id:
                raise ResourceNotFound()  # pragma: no cover - la proyección no borra filas
            responsible = await self._responsible(transaction, current, fields.responsible_user_id)
            at = to_millisecond(self._clock.now())
            settings, _version = await self._configuration.settings_in(
                transaction, current.plant_id
            )
            due_at, in_range = review_date(
                review_due_at,
                at,
                default_months=settings["unclosable_review_default_months"],
                max_months=settings["unclosable_review_max_months"],
            )
            license_value = _license(professional_license)
            accepted = self._declare_transition(
                current, policy, in_range=in_range, license=license_value
            )
            return await self._write_declaration(
                transaction,
                writer_context,
                current,
                fields,
                responsible,
                policy,
                due_at,
                license_value,
                accepted,
                at,
            )

    @staticmethod
    def _declare_transition(
        current: LoopFinding, policy: _LoadedPolicy, *, in_range: bool, license: str | None
    ) -> Accepted:
        """Paso 6: la fila T10 de §4.1 con los hechos ya comprobados."""
        result = transition(
            current.snapshot,
            DeclareUnclosable(
                fields_complete=True,
                policy=policy.status,
                review_date_in_range=in_range,
                signer_has_license=license is not None,
            ),
        )
        if isinstance(result, Rejected):
            raise UnclosableRejected(_DECLARE_CODES[result.code])
        return result

    async def _write_declaration(
        self,
        transaction: Transaction,
        context: ScopeContext,
        current: LoopFinding,
        fields: FiveFields,
        responsible: tuple[uuid.UUID, str],
        policy: _LoadedPolicy,
        due_at: datetime,
        license_value: str | None,
        accepted: Accepted,
        at: datetime,
    ) -> DeclarationResult:
        """Paso 7: el registro, su evento, la proyección y la fila de la declaración."""
        declaration_id = uuid7(self._clock, self._random_bytes)
        record_id = uuid7(self._clock, self._random_bytes)
        signer = _signer_snapshot(context, license_value)
        content: dict[str, Any] = {
            "declaration_id": str(declaration_id),
            "subject_kind": current.subject_kind,
            "subject_id": str(current.subject_id),
            "anchor_record_id": str(current.anchor_record_id),
            "evaluated_alternative": fields.evaluated_alternative,
            "rejection_reason": fields.rejection_reason,
            "responsible_user_id": str(responsible[0]),
            "responsible_display_name": responsible[1],
            "decision_date": fields.decision_date,
            "compensatory_measure": fields.compensatory_measure,
            "review_due_at": format_timestamp(due_at),
            "policy": {
                "policy_id": str(policy.policy_id),
                "version": policy.version,
                "signed_at": format_timestamp(policy.signed_at),
                "document_sha256": policy.document_sha256,
            },
            "signer": signer,
            "declared_at": format_timestamp(at),
        }
        event = NewEvent(
            event_name=FINDING_UNCLOSABLE,
            payload={
                "zone_id": str(current.zone_id),
                "subject_kind": current.subject_kind,
                "subject_id": str(current.subject_id),
                "declaration_id": str(declaration_id),
                "record_id": str(record_id),
                "review_due_at": format_timestamp(due_at),
            },
        )
        result, step = await self._store.write_and_apply(
            transaction,
            self._writer,
            context,
            UNCLOSABLE_STATE_DECLARED,
            content,
            scope=current.scope,
            events=(event,),
            occurred_at=at,
            record_id=record_id,
        )
        receipt = _written(result)
        finding = step.finding
        if (
            not step.applied
            or finding is None
            or step.transition_id != accepted.transition.transition_id
        ):
            raise RuntimeError("la proyección no aplicó la declaración recién escrita")
        await transaction.execute(
            _INSERT_DECLARATION,
            {
                "declaration_id": declaration_id,
                "organization_id": current.organization_id,
                "plant_id": current.plant_id,
                "zone_id": current.zone_id,
                "subject_kind": current.subject_kind,
                "subject_id": current.subject_id,
                "record_id": receipt.record_id,
                "evaluated_alternative": fields.evaluated_alternative,
                "rejection_reason": fields.rejection_reason,
                "responsible_user_id": responsible[0],
                "decision_date": date.fromisoformat(fields.decision_date),
                "compensatory_measure": fields.compensatory_measure,
                "review_due_at": due_at,
                "policy_id": policy.policy_id,
                "policy_version": str(policy.version),
                "policy_document_sha256": policy.document_sha256,
                "signer": json.dumps(signer, ensure_ascii=False, allow_nan=False),
                "declared_at": at,
            },
        )
        return DeclarationResult(
            finding_state_id=current.finding_state_id,
            declaration_id=declaration_id,
            record_id=receipt.record_id,
            subject_kind=current.subject_kind,
            subject_id=current.subject_id,
            zone_id=current.zone_id,
            review_due_at=due_at,
            policy_id=policy.policy_id,
            policy_version=policy.version,
            policy_document_sha256=policy.document_sha256,
            transition_id=accepted.transition.transition_id,
            lifecycle_state=finding.state,
            declared_at=at,
            presented_at=current.presented(at),
            time_aggregated=current.single_occupancy_zone,
        )

    async def _responsible(
        self, transaction: Transaction, current: LoopFinding, user_id: uuid.UUID
    ) -> tuple[uuid.UUID, str]:
        """El responsable (campo 3): un usuario activo de la organización; si no, ``not_found``."""
        row = (
            await transaction.execute(
                _RESPONSIBLE,
                {"organization_id": current.organization_id, "user_id": user_id},
            )
        ).first()
        if row is None:
            raise ResourceNotFound()
        return uuid.UUID(str(row.user_id)), str(row.display_name)

    async def _policy(self, context: ScopeContext, place: LoopFinding) -> _LoadedPolicy:
        """Paso 3: la política de la planta, con fallo **cerrado** si el puerto no responde."""
        try:
            state = await self._gates.plant_policy(context, place.plant_id)
        except Exception as error:
            _log.warning(
                "política de planta sin respuesta: la declaración se rechaza",
                plant_id=str(place.plant_id),
                error=type(error).__name__,
            )
            raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_POLICY_UNAVAILABLE) from None
        status = policy_status(state)
        if status is PolicyStatus.NOT_SIGNED:
            raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_POLICY_NOT_SIGNED)
        if status is PolicyStatus.REVOKED:
            raise UnclosableRejected(LoopDetailCode.UNCLOSABLE_POLICY_REVOKED)
        return _LoadedPolicy.of(state)
