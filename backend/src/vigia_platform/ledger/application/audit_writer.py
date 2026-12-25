"""Escritura de ``AuditEntry`` por la misma vía que el expediente (LC-NUC-10; BR-NUC-59 a 62).

``AuditWriter.append(context, operation, …)`` inserta una entrada en ``shared.audit_entry``; el
disparador ``vigia_chain_link('audit')`` la encadena igual que un registro (BR-NUC-60): toma la
exclusión de la cabeza de auditoría de la organización, fija ``chain_sequence``, ``occurred_at``
(no decreciente), ``previous_hash``, ``filters_hash`` y ``entry_hash`` sobre su sobre de forma
fija. Lo que la aplicación aporta:

- la instantánea del actor del contexto y su ``correlation_id`` (BR-NUC-49, 62);
- ``operation`` y ``outcome`` de sus listas cerradas (``audit_operation``, ``audit_outcome``);
- ``scope`` (planta y zona), ``resource_ref`` (``{kind, id}``), ``result_count`` y ``filters``:
  los filtros de una consulta tal como se pidieron, en bytes canónicos RFC 8785 de a lo sumo
  4 KB (BR-NUC-62). Nada de eso admite contraseñas, tokens ni texto libre sobre personas: son
  identificadores, códigos y los filtros de la consulta.

Con ``transaction`` la entrada va en la transacción del llamador (p. ej. la lectura que audita,
LC-NUC-11) y solo se confirma con ella; sin ella, el escritor abre y confirma la suya.

**Eventos sin organización** (cuenta desconocida, retardo por origen, intento sin contexto;
BR-NUC-61): ``append_without_organization(provider_context, …)`` los escribe en la cadena de la
**organización proveedora**, y rechaza cualquier contexto de otra organización.

Todo se valida antes de tocar la base y un fallo lanza ``AuditRejected`` (o ``ContextAbsent``
sin contexto): la auditoría no se degrada en silencio.
"""

from __future__ import annotations

import enum
import os
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from pydantic import JsonValue
from sqlalchemy import text

from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.ledger.canonical import (
    CanonicalFormError,
    canonical_bytes_sync,
    exceeds_canonical_size,
)
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ContextAbsent, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.ids import uuid7

__all__ = [
    "MAX_FILTERS_BYTES",
    "AuditOperation",
    "AuditOutcome",
    "AuditReceipt",
    "AuditRejected",
    "AuditWriter",
    "ResourceRef",
]

MAX_FILTERS_BYTES: Final = 4 * 1024
"""Tope de ``filters`` (BR-NUC-62; restricción ``audit_entry_filters_size``)."""

_FILTERS_BOUND_FACTOR: Final = 25
"""Cuántas veces puede pasar la cota de ``exceeds_canonical_size`` del tamaño canónico real: un
doble cuenta 25 bytes y puede ocupar uno; un texto no imprimible, seis por carácter."""

MAX_RESULT_COUNT: Final = 2**31 - 1
_SNAKE: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class AuditOperation(enum.StrEnum):
    """``audit_operation`` (domain-entities §1)."""

    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"
    LOGIN_THROTTLED = "login_throttled"
    SECOND_FACTOR_ENROLLED = "second_factor_enrolled"
    SECOND_FACTOR_RESET = "second_factor_reset"
    PASSWORD_CHANGED = "password_changed"  # noqa: S105 - operación, no un secreto
    SESSION_CLOSED = "session_closed"
    SESSIONS_CLOSED_OTHERS = "sessions_closed_others"
    USER_INVITED = "user_invited"
    INVITATION_LINK_DISCLOSED = "invitation_link_disclosed"
    USER_ACTIVATED = "user_activated"
    USER_DEACTIVATED = "user_deactivated"
    USER_REACTIVATED = "user_reactivated"
    USER_PROFILE_CHANGED = "user_profile_changed"
    ROLE_ASSIGNED = "role_assigned"
    ROLE_REMOVED = "role_removed"
    ROLE_ASSIGNMENT_REJECTED = "role_assignment_rejected"
    ORGANIZATION_SETTINGS_CHANGED = "organization_settings_changed"
    PLANT_CREATED = "plant_created"
    ZONE_CREATED = "zone_created"
    AREA_CREATED = "area_created"
    """TASK-620 (V3.10): las seis operaciones del nivel área y del cambio de nombre, cada una en
    la transacción de su registro del mismo nombre, con la planta, la zona si la hay y el recurso
    (``area``, ``plant`` o ``zone``). Sin ``filters``: los nombres son texto libre y solo van al
    expediente. Sin migración (A-88): la columna solo exige ``snake_case``."""
    AREA_RENAMED = "area_renamed"
    AREA_RETIRED = "area_retired"
    ZONE_AREA_ASSIGNED = "zone_area_assigned"
    PLANT_RENAMED = "plant_renamed"
    ZONE_RENAMED = "zone_renamed"
    NODE_ZONE_ASSIGNED = "node_zone_assigned"
    NODE_ZONE_UNASSIGNED = "node_zone_unassigned"
    HIERARCHY_READ = "hierarchy_read"
    """``GET /hierarchy`` bajo concesión (BR-NUC-38): la lectura del proveedor, auditada."""
    CATALOG_READ = "catalog_read"
    """Lectura del catálogo de una planta bajo concesión (BR-NUC-38; como ``hierarchy_read``,
    A-50): ``GET /plants/{plant_id}/admissions`` (VIG-142)."""
    LEDGER_READ = "ledger_read"
    LEDGER_DETAIL_READ = "ledger_detail_read"
    EVIDENCE_READ_GRANTED = "evidence_read_granted"
    CLOSURE_ATTACHMENT_READ_GRANTED = "closure_attachment_read_granted"
    LABEL_READ = "label_read"
    COVERAGE_READ = "coverage_read"
    AUDIT_READ = "audit_read"
    EXPORT_REQUESTED = "export_requested"
    EXPORT_DOWNLOAD_GRANTED = "export_download_granted"
    """U-04 (LC-LAZ-20, TASK-345; PAT-LAZ-SEG-04, PR-LAZ-60): una URL de descarga de 15 min de un
    volumen (SUP-U05-40) o del documento portátil (SUP-U05-23) de una exportación, una entrada por
    URL en la transacción que la emite, con ``resource`` ``export`` y ``filters`` ``{artifact,
    sha256, records = access_grant_not_download, expires_at}``: registra la concesión de acceso,
    no la descarga efectiva."""
    MONTHLY_PACKAGE_DOWNLOAD_GRANTED = "monthly_package_download_granted"
    """U-04 (TASK-344; SUP-U05-41; PAT-LAZ-SEG-04): una URL de descarga de 15 min del paquete
    mensual sellado de una zona, una entrada por URL en la transacción que la emite, con
    ``resource`` ``monthly_package`` y ``filters`` ``{artifact, expires_at}``: registra la
    concesión de acceso, no la descarga efectiva."""
    INTEGRITY_VERIFICATION = "integrity_verification"
    CHECKPOINT = "checkpoint"
    KEY_ROTATED = "key_rotated"
    KEY_SET_PUBLISHED = "key_set_published"
    LIVE_VIEW_TOKEN_ISSUED = "live_view_token_issued"  # noqa: S105 - operación, no un secreto
    LIVE_VIEW_ACCESS_LOCAL = "live_view_access_local"
    AUTHORIZATION_DENIED = "authorization_denied"
    CSRF_REJECTED = "csrf_rejected"
    """Solo auditoría: la respuesta es ``forbidden`` (PAT-NUC-SEG-02, nota del 2026-09-23)."""
    CONTEXT_ABSENT_ATTEMPT = "context_absent_attempt"
    DEAD_LETTER_REPLAYED = "dead_letter_replayed"
    LOOP_PROJECTION_REBUILD = "loop_projection_rebuild"
    """Intención y finalización de la reconstrucción administrativa a demanda (TASK-326)."""
    CLOSURE_ATTACHMENT_UNRECOVERABLE_DECLARED = "closure_attachment_unrecoverable_declared"
    """``vigia-admin declare-unrecoverable-attachment`` (runbook 7.3, paso 4; VIG-274): intención y
    resultado, en la proveedora, con ``filters`` ``{organization_id, plant_id, attachment_id,
    sha256, detected_at}`` (y ``completed`` y ``record_id`` al terminar)."""
    RESTORE_DRILL_RECORDED = "restore_drill_recorded"
    NODE_CA_ROOT_REQUESTED = "node_ca_root_requested"
    """``vigia-admin`` va a publicar ``ca/root.pem`` (intención, antes de escribir; TASK-132)."""
    NODE_CA_ROOT_PUBLISHED = "node_ca_root_published"
    """``ca/root.pem`` publicado (``outcome = error`` si la escritura falló)."""
    """``vigia-admin record-restore-drill`` al terminar el runbook 6.1 (TASK-132)."""
    NODE_RATE_BRAKE_SET = "node_rate_brake_set"
    """``vigia-admin set-node-rate-brake``: freno global de emergencia de las rutas del contrato
    (TASK-206, NFR-GOB-33). La entrada **es** el ajuste: ``filters.per_minute`` con el límite
    o ``off``; ``vigia-api`` lee la última de la proveedora."""
    UNKNOWN_TOKEN_REPORTED = "unknown_token_reported"  # noqa: S105 - operación, no un secreto
    PRIVACY_NOTICE_ACCEPTED = "privacy_notice_accepted"
    """Nota fechada de §2.9 (NFR-NUC-29): aceptación del aviso, con la versión aceptada."""
    DOCUMENT_UPLOAD_GRANTED = "document_upload_granted"
    """U-03 (LC-GOB-05, VIG-143): concesión de subida de un documento firmado de planta, como
    ``evidence_read_granted``; la emite un instalador bajo concesión (BR-NUC-38)."""
    NODE_DECLARED = "node_declared"
    """U-03 (TASK-218): declaración de un nodo, con o sin reemplazo (``commissioning.run``)."""
    ENROLLMENT_CODE_ISSUED = "enrollment_code_issued"
    """U-03 (TASK-218): emisión de un código de alta; nunca lleva el código."""
    NODE_REVOKED = "node_revoked"
    """U-03 (TASK-218): revocación capa 1 de un nodo (``fleet.manage``)."""
    NODE_DECOMMISSIONED = "node_decommissioned"
    """U-03 (TASK-218): baja de un nodo ya revocado (``fleet.manage``)."""
    FLEET_READ = "fleet_read"
    """Lectura de la flota de una planta bajo concesión (BR-NUC-38; como ``catalog_read``):
    ``GET /nodes/{node_id}/enrollment-attempts`` (TASK-218)."""
    SIGNATORY_POLICY_CHANGED = "signatory_policy_changed"
    """U-03 (LC-GOB-04, VIG-149): ``PUT /plants/{plant_id}/signatory-policy``. La política de
    firmantes es una proyección sin tipo de registro (DE §2.7): esta entrada es su rastro, con
    ``filters`` ``{minimum, required_roles}``; la emite un instalador bajo concesión."""
    INGEST_REJECTED = "ingest_rejected"
    """U-03 (LC-GOB-12, TASK-221): rechazo **permanente** de una presentación del nodo (BR-GOB-96,
    PAT-GOB-SEG-08), con ``outcome = denied``, el nodo como ``resource``, la zona si es de la
    organización del certificado y ``filters`` ``{record_kind, code}``; nunca el contenido."""
    FLEET_THRESHOLDS_CHANGED = "fleet_thresholds_changed"
    """U-03 (LC-GOB-15, VIG-159): ``PUT /plants/{plant_id}/fleet-thresholds``. Los umbrales del
    panel son una proyección sin tipo de registro (DE §3.10; «los cambios quedan registrados»,
    interfaces §3.4): esta entrada es su rastro, con ``filters`` de los tres valores nuevos; la
    emite un instalador bajo concesión (``fleet.manage``). Mismo criterio que
    ``signatory_policy_changed`` (A-58)."""
    TARGET_VERSION_PUBLISHED = "target_version_published"
    """U-03 (LC-GOB-17, VIG-162): ``POST /fleet/target-versions``, en la misma transacción que el
    registro ``node_target_version_published``, con ``resource`` ``target_version_publication`` y
    ``result_count`` = nodos alcanzados; la emite un instalador bajo concesión (``fleet.manage``),
    que exige la auditoría normal de su escritura (BR-NUC-38). Mismo criterio que
    ``node_revoked``."""
    FLEET_SECURITY_ALERT = "fleet_security_alert"
    """U-03 (LC-GOB-16, VIG-161; NFR-GOB-36, BR-GOB-78, G-11): alerta de seguridad de la flota en
    la auditoría inalterable, con nodo (``resource`` ``node``), planta, zona, ``correlation_id`` y
    ``filters`` ``{alert_kind, alarm_id}``; hoy ``alert_kind`` es
    ``simulated_adapter_in_productive``, escrita en la transacción que levanta su alarma."""
    NODE_CONFIGURATION_CHANGED = "node_configuration_changed"
    """U-06 (TASK-544, D-11, Q7): ``vigia-admin node-configuration set``. La configuración del nodo
    es una proyección sin tipo de registro: esta entrada es su rastro, con ``resource`` ``node`` y
    ``filters`` de identificadores y enteros, nunca las fuentes de tiempo. Mismo criterio que
    ``fleet_thresholds_changed`` (A-58)."""
    ZONE_COUNTS_FROM_CHANGED = "zone_counts_from_changed"
    """``vigia-admin zone-counts-from`` (A-152): el día desde el que cuenta una zona no tiene tipo
    de registro; esta entrada es su rastro, con ``resource`` ``zone`` y ``filters``
    ``{organization_id, plant_id, zone_id, previous, counts_from}``. Mismo criterio que
    ``node_configuration_changed``."""
    EXPOSURE_RECOMPUTED = "exposure_recomputed"
    """``vigia-admin recompute-exposure`` (A-153): el indicador de exposición de una zona se
    recalcula con la regla vigente; el indicador es una proyección sin tipo de registro y esta
    entrada es su rastro, escrita antes de recalcular, con ``resource`` ``zone`` y ``filters``
    ``{organization_id, zone_id, periods}``. Mismo criterio que ``zone_counts_from_changed``."""
    EPISODE_TIME_IN_ZONE_BACKFILLED = "episode_time_in_zone_backfilled"
    """``vigia-admin backfill-episode-time-in-zone`` (A-154, E4): se rellena el tiempo en zona
    guardado de cada episodio (``loop.episode_time_in_zone``, una proyección sin tipo de
    registro); esta entrada es su rastro, escrita antes de escribir, con ``resource`` ``zone`` (o
    ``organization``) y ``filters`` ``{organization_id, zone_id, zones}``. Mismo criterio que
    ``exposure_recomputed``."""
    REVOCATION_LIST_REGENERATED = "revocation_list_regenerated"
    """U-03 (TASK-220, NFR-GOB-21): ``vigia-admin regenerate-revocation-list`` (y
    ``revocation-list publish``) regeneró y publicó ``ca/crl.pem`` desde el estado de la base,
    aunque no hubiera marca; ``outcome = error`` si no publicó. ``filters`` lleva el número de la
    lista, sus entradas y la versión del objeto; nunca el PEM ni números de serie."""
    WALK_TEST_REOPENED = "walk_test_reopened"
    """U-03 (LC-GOB-06, VIG-150): ``POST /walk-tests/{session_id}/reopen``. La reapertura no
    tiene tipo de registro (nota de TASK-214): esta entrada es su rastro, con ``resource``
    ``walk_test_session`` y ``filters`` ``{reason_es}``; cada reapertura deja la suya."""
    EPISODE_PHOTO_READ = "episode_photo_read"
    """U-03 (TASK-573, A-112, QF10): **cada** petición de ``GET
    /episode-photos/{photo_id}/image``, con ``resource`` ``episode_photo`` y la zona cuando la foto
    está al alcance. ``success`` (concedida: la entrada se confirma antes de servir los bytes; si
    no se escribe, no sale nada), ``denied`` (sin ``commissioning.run``, fuera de alcance, vencida,
    sin imagen o con la zona en ``productive``: ``not_found``) o ``error`` (la ``sha256`` de la
    fila no coincide con sus bytes: no se sirve). Nunca lleva bytes ni la suma de la imagen. Sin
    migración (A-88): la columna solo exige ``snake_case``. Mismo criterio que
    ``evidence_read_granted``."""
    FINDING_PHOTO_READ = "finding_photo_read"
    """U-04 (TASK-589, A-128 §6): **cada** petición de ``GET
    /loop/findings/{finding_state_id}/photos/{photo_id}/image``, con ``resource``
    ``finding_photo`` y la planta y la zona del hallazgo cuando el hallazgo está al alcance.
    ``success`` (la entrada se confirma en la transacción de la lectura, antes de servir un byte),
    ``denied`` (sin ``findings.read`` o ``evidence.read`` en la zona, hallazgo invisible, foto que
    no es de uno de sus registros, ``commissioning``, vencida o sin imagen: ``not_found``) o
    ``error`` (la ``sha256`` o el tamaño no coinciden con los bytes: no se sirve; o la compuerta
    del instante no se pudo leer). Nunca bytes, suma ni tamaño. Sin migración (A-88).

    También **cada** petición de ``GET /loop/findings/{finding_state_id}/photos/sequence``
    (TASK-621): **una** entrada por petición con ``resource`` ``finding_photo_sequence`` (el
    ``platform_record_id`` del registro), ``filters`` ``{photo_ids, integrity_failed}`` (los
    servidos y los retenidos por integridad) y ``result_count`` = servidos; ``error`` si alguna
    no coincide con su suma (las demás sí se sirven), ``denied`` si el registro no es del
    hallazgo o no tiene fotos."""

    FINDING_PHOTOS_DELETED = "finding_photos_deleted"
    """U-03 (R-3, A-148): el borrado diario quitó las fotos de un caso que cumplieron su plazo. Una
    entrada por caso y lote, en la transacción del borrado: ``resource`` ``finding``, la planta y la
    zona, ``filters`` ``{rule}`` (por qué plazo) y ``result_count`` = cuántas. Sin hora de las
    fotos, sin cámara, sin personas y sin nada de lo que enseñaban. Sin migración (A-88)."""
    FINDING_PHOTOS_KEPT = "finding_photos_kept"
    """U-03 (R-3, A-148): fotos que el borrado diario **no** pudo decidir porque no se sabe el
    estado de su caso, y que por eso se conservan. Una entrada por ejecución y motivo, con cuántas:
    ``case_state_unknown`` (el caso) o ``plant_cases_in_doubt`` (la planta)."""
    REVERSAL_PATCHES_DROPPED = "reversal_patches_dropped"
    """Contrato v1.8.0 (difuminado reversible; ``vigia_contracts.reversal.DROP_NOTICE``): la
    ingesta aceptó la foto **sin** sus trozos originales cifrados porque la suma de un cifrado no
    cuadraba o la llave no era del mes de la recepción ni del anterior. Una entrada por foto, en
    la transacción que la acepta, con ``outcome = denied``, el nodo como actor, la planta, la zona,
    ``resource`` ``episode_photo`` y ``filters`` ``{reason}`` (``hash_mismatch`` o ``key_month``).
    Nunca los trozos, sus sumas ni la imagen. Sin migración (A-88). ``denied`` y no otro resultado
    porque ``audit_outcome`` es una lista cerrada de tres (``success``, ``denied``, ``error``) y lo
    que se rechaza son los trozos (la foto se acepta: su constancia es el recibo); ampliar la lista
    sería un cambio del esquema de la auditoría que no compensa."""


class AuditOutcome(enum.StrEnum):
    """``audit_outcome`` (domain-entities §1)."""

    SUCCESS = "success"
    DENIED = "denied"
    ERROR = "error"


class AuditRejected(ValueError):
    """La entrada no se escribe; nada se insertó. ``code`` es una lista cerrada."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """``resource_ref``: qué se leyó, exportó o concedió (``{kind, id}``)."""

    kind: str
    id: uuid.UUID


@dataclass(frozen=True, slots=True)
class AuditReceipt:
    """La entrada tal como la encadenó el disparador."""

    entry_id: uuid.UUID
    chain_sequence: int
    occurred_at: datetime


_INSERT_ENTRY: Final = text(
    "INSERT INTO shared.audit_entry (entry_id, organization_id, actor_kind, actor_id,"
    " actor_display_name_snapshot, actor_role_in_use, actor_concession_id, actor_unit,"
    " operation, scope_plant_id, scope_zone_id, resource_kind, resource_id, filters,"
    " result_count, outcome, correlation_id)"
    " VALUES (:entry_id, :organization_id, :actor_kind, :actor_id,"
    " :actor_display_name_snapshot, :actor_role_in_use, :actor_concession_id, :actor_unit,"
    " :operation, :scope_plant_id, :scope_zone_id, :resource_kind, :resource_id, :filters,"
    " :result_count, :outcome, :correlation_id)"
    " RETURNING entry_id, chain_sequence, occurred_at"
)


def _optional_uuid(value: object, name: str) -> uuid.UUID | None:
    if value is not None and type(value) is not uuid.UUID:
        raise AuditRejected("audit_entry_invalid", f"{name} debe ser uuid.UUID")
    return value


@repository
class AuditWriter:
    """``audit_writer.append``: la cadena de auditoría por organización (BR-NUC-60)."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        clock: Clock,
        provider_organization_id: uuid.UUID,
        random_bytes: Callable[[int], bytes] = os.urandom,
    ) -> None:
        if type(provider_organization_id) is not uuid.UUID:
            raise TypeError("provider_organization_id debe ser uuid.UUID")
        self._database = database
        self._clock = clock
        self._random_bytes = random_bytes
        self._provider_organization_id = provider_organization_id

    @property
    def provider_organization_id(self) -> uuid.UUID:
        return self._provider_organization_id

    async def append(
        self,
        context: ScopeContext,
        operation: AuditOperation | str,
        *,
        outcome: AuditOutcome | str = AuditOutcome.SUCCESS,
        plant_id: uuid.UUID | None = None,
        zone_id: uuid.UUID | None = None,
        resource: ResourceRef | None = None,
        filters: Mapping[str, JsonValue] | None = None,
        result_count: int | None = None,
        transaction: Transaction | None = None,
    ) -> AuditReceipt:
        """Anexa una entrada a la cadena de auditoría de la organización del contexto."""
        if not isinstance(context, ScopeContext):
            raise ContextAbsent()
        parameters = self._parameters(
            context, operation, outcome, plant_id, zone_id, resource, filters, result_count
        )
        if transaction is not None:
            if not isinstance(transaction, Transaction):
                raise ContextAbsent()
            if transaction.context.organization_id != context.organization_id:
                raise AuditRejected("audit_entry_invalid", "la transacción es de otra organización")
            return await self._insert(transaction, parameters)
        async with self._database.transaction(context) as own:
            receipt = await self._insert(own, parameters)
        return receipt

    async def append_without_organization(
        self,
        provider_context: ScopeContext,
        operation: AuditOperation | str,
        **fields: Any,
    ) -> AuditReceipt:
        """Evento sin organización: a la cadena de la organización proveedora (BR-NUC-61)."""
        if not isinstance(provider_context, ScopeContext):
            raise ContextAbsent()
        if provider_context.organization_id != self._provider_organization_id:
            raise AuditRejected(
                "audit_entry_invalid",
                "un evento sin organización solo se audita en la cadena de la proveedora",
            )
        return await self.append(provider_context, operation, **fields)

    def _parameters(
        self,
        context: ScopeContext,
        operation: str,
        outcome: str,
        plant_id: object,
        zone_id: object,
        resource: object,
        filters: object,
        result_count: object,
    ) -> dict[str, Any]:
        try:
            operation_value = AuditOperation(operation).value
        except ValueError:
            raise AuditRejected("audit_operation_unknown", "operación fuera de la lista") from None
        try:
            outcome_value = AuditOutcome(outcome).value
        except ValueError:
            raise AuditRejected("audit_entry_invalid", "resultado fuera de la lista") from None
        resource_kind: str | None = None
        resource_id: uuid.UUID | None = None
        if resource is not None:
            if not isinstance(resource, ResourceRef) or not isinstance(resource.kind, str):
                raise AuditRejected("audit_entry_invalid", "resource debe ser ResourceRef")
            if not _SNAKE.fullmatch(resource.kind):
                raise AuditRejected("audit_entry_invalid", "resource.kind debe ser snake_case")
            resource_kind = resource.kind
            resource_id = _optional_uuid(resource.id, "resource.id")
            if resource_id is None:
                raise AuditRejected("audit_entry_invalid", "resource.id es obligatorio")
        if result_count is not None and (
            type(result_count) is not int or not 0 <= result_count <= MAX_RESULT_COUNT
        ):
            raise AuditRejected("audit_entry_invalid", "result_count fuera de rango")
        filters_bytes: bytes | None = None
        if filters is not None:
            if not isinstance(filters, Mapping):
                raise AuditRejected("audit_entry_invalid", "filters debe ser un objeto JSON")
            # Sin serializar: la cota de ``exceeds_canonical_size`` es a lo sumo 25 veces el
            # tamaño canónico (un doble), así que por encima de 25 veces 4 KB seguro que no cabe.
            if exceeds_canonical_size(dict(filters), _FILTERS_BOUND_FACTOR * MAX_FILTERS_BYTES):
                raise AuditRejected("filters_too_large", f"filters supera {MAX_FILTERS_BYTES} B")
            try:
                filters_bytes = canonical_bytes_sync(dict(filters))
            except CanonicalFormError:
                raise AuditRejected("audit_entry_invalid", "filters no es JSON canónico") from None
            if len(filters_bytes) > MAX_FILTERS_BYTES:
                raise AuditRejected("filters_too_large", f"filters supera {MAX_FILTERS_BYTES} B")
        actor = context.actor
        return {
            "entry_id": uuid7(self._clock, self._random_bytes),
            "organization_id": context.organization_id,
            "actor_kind": actor.kind.value,
            "actor_id": actor.id,
            "actor_display_name_snapshot": actor.display_name_snapshot,
            "actor_role_in_use": None if actor.role_in_use is None else actor.role_in_use.value,
            "actor_concession_id": actor.concession_id,
            "actor_unit": actor.unit.value,
            "operation": operation_value,
            "scope_plant_id": _optional_uuid(plant_id, "plant_id"),
            "scope_zone_id": _optional_uuid(zone_id, "zone_id"),
            "resource_kind": resource_kind,
            "resource_id": resource_id,
            "filters": filters_bytes,
            "result_count": result_count,
            "outcome": outcome_value,
            "correlation_id": context.correlation_id,
        }

    @staticmethod
    async def _insert(transaction: Transaction, parameters: Mapping[str, Any]) -> AuditReceipt:
        row = (await transaction.execute(_INSERT_ENTRY, dict(parameters))).one()
        return AuditReceipt(
            entry_id=row.entry_id,
            chain_sequence=int(row.chain_sequence),
            occurred_at=row.occurred_at,
        )
