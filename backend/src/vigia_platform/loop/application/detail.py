"""``loop.detail`` (LC-LAZ-06; C-PLA-22; SUP-U05-02 ``ver_detalle_hallazgo`` y SUP-U05-04
``consultar_historial_clasificaciones``): el detalle auditado de un hallazgo y su historial.

``FindingDetailService.detail(context, finding_state_id)``, en este orden:

1. **Alcance** (BR-LAZ-01): la fila de ``loop.finding_state`` de la organización y
   ``findings.read`` sobre **su zona**. Inexistente, de otra organización, de otra zona o planta
   fuera del alcance: ``ResourceNotFound`` (``not_found``, nunca ``forbidden``).
2. **Compuerta de uso del instante** por ``GateQueryPort.state_at`` (llamada 1 a U-03). Sin
   respuesta, **fallo cerrado**: ``FindingGateUnavailable`` (503 ``gate_state_unavailable``) y el
   hallazgo **no se muestra**, ni se lee el expediente (BR-LAZ-12, NFR-LAZ-29, PAT-LAZ-SEG-09). Si
   en el instante del hecho la compuerta no estaba ``approved``, el hallazgo no existe para nadie
   (``ResourceNotFound``), como en la bandeja.
3. **Proyección** (una transacción): el episodio con sus tramos faltantes declarados, las
   clasificaciones del sujeto por ``sequence_in_subject``, sus acciones y sus análisis.
4. **Expediente** por ``LectorExpediente.get`` de cada tramo presente del episodio (o del registro
   de anclaje de una detección): cada lectura deja su entrada ``ledger_detail_read`` con el
   identificador leído (BR-LAZ-09). De cada registro salen sus señales y sus clips (metadatos
   verificados, nunca el contenido).
5. **Lo que degrada declarando** (PAT-LAZ-RES-04; nunca oculta el hallazgo):
   ``CatalogQueryPort.standard_version`` (llamada 2) da el título, el texto y su ``sha256``; sin
   él, la cita ``(standard_id, version)`` y el aviso ``standard_text_unavailable``. Si la versión
   citada tiene ``effective_until``, el aviso ``later_standard_version`` con esa fecha: la versión
   dejó de regir entonces (sustituida o retirada; ``effective_until`` no lo distingue) y el
   hallazgo **conserva** la versión con la que se evaluó (BR-LAZ-152; nunca se reevalúa).
   ``FleetQueryPort.nodes_by_zone`` (llamada 3) da el estado de los nodos; sin él,
   ``node_state_unavailable``. ``CoveragePort.estado_en`` (U-02) da la cobertura del instante;
   sin ella, o si no llega dentro de ``COVERAGE_BUDGET_SECONDS``, ``coverage_unavailable`` y la
   zona **nunca** se presenta como observada.
   ``EvidencePort.url_lectura`` da la URL de cada clip (≤ 5 min, auditada, BR-LAZ-08); un clip
   ilegible o sin almacén deja su referencia y ``evidence_url_unavailable``, y los demás clips se
   siguen pidiendo (solo un almacén caído corta el resto).
   **Tiempo en zona** del episodio (A-153; ``loop.domain.time_in_zone``): ``entered_at``,
   ``last_seen_at``, ``time_in_zone_ms`` y ``time_in_zone_approximate``, con la espera de cierre
   del catálogo vigente en ``ended_at`` (``loop.adapters.postgres.closing_wait``, la misma unión
   que el indicador de exposición) y, si el último tramo ya cerró, la línea de cobertura de U-02
   en la espera y hasta ``ended_at + CLOSE_TOLERANCE`` (``CoveragePort.linea_de_tiempo``, con el
   ``statement_timeout`` de la cobertura del instante, en paralelo con ella y bajo el mismo
   tope) para saber si cerró al perder la cobertura o salir de productivo. Sin esa línea, se
   resta la espera y la cifra se marca aproximada. **Desde A-154 (E4)** manda la fila de
   ``loop.episode_time_in_zone`` si se calculó con la regla vigente y con el mismo último tramo:
   es la misma cifra que dan las listas, y entonces no se lee la cobertura del cierre
   (``loop.domain.episode_time_in_zone.detail_time_in_zone``). **En una zona unipersonal**
   (A-154, E7; BR-LAZ-06, R-EXP-9, D4) el detalle no da ninguna cifra por observación:
   ``time_in_zone_ms`` y ``time_in_zone_approximate`` van ``None`` (``detail_figure``), como en
   las listas, y las dos marcas salen por ventana como las demás.
6. **Fotos del hallazgo** (A-128, TASK-589) por ``FindingPhotoPort.record_photos`` (``fleet``, sin
   SQL de ``fleet`` aquí), en **una** consulta para todos los registros leídos: por cada registro,
   las fotos ``productive`` vivas con su ``record_id`` del nodo (``finding_id`` o
   ``detection_id`` del documento; el ``record_id`` del expediente es el ``platform_record_id`` y
   no sirve) **y** la misma zona, episodio y tramo, en el orden de ``photo_order``: por la hora
   presentada del cuadro (O-77). Solo metadatos (sin
   bytes, suma, tamaño ni URL) y **sin** entrada de auditoría propia: el detalle sigue dejando las
   suyas y nada más. La imagen se pide aparte (``loop.application.finding_photo``).
7. **Nombre de cada señal y valores de proceso** (A-129, TASK-595) por ``RecordCatalogPort``
   (``fleet``, sin SQL de ``catalog`` aquí), en **una** consulta para todos los registros leídos:
   las versiones del catálogo de la zona vigentes en la ventana de esos registros; de cada uno, la
   versión del paso 7 de la ingesta (``fleet.domain.record_declarations``), nunca la vigente hoy.
   De ella salen ``code`` y ``description_es`` de cada señal y, por variable de proceso, el nombre,
   la clase, la unidad, los decimales y el par de estados. Sin declaración, esos campos van
   ``None`` (nunca un error); sin respuesta del puerto, igual. **Sin** auditoría propia. De la
   misma versión salen el código de la cámara y el título del estándar de cada foto (O-76).

**A lo sumo tres llamadas a U-03** por detalle (NFR-LAZ-03): ``state_at``, ``standard_version``
y ``nodes_by_zone``, una vez cada una y nunca dentro de un bucle. La ocupación unipersonal, el
acuerdo revocado (con su fecha) y el acta no vigente salen de las columnas enriquecidas de la
proyección, como en la bandeja (cero llamadas).

``classifications(context, finding_state_id)`` (SUP-U05-04) es el historial completo del sujeto
desde ``loop.classification`` (una fila por registro ``classification``, ninguna se edita) en
orden de ``sequence_in_subject``, que es el orden de la cadena porque cada clasificación se
escribe bajo la exclusión del sujeto. Mismo alcance que el detalle; sin llamadas a U-03 (el
hallazgo sin compuerta de uso aprobada en el instante del hecho tampoco se muestra aquí, por la
columna de la proyección, como en la bandeja).

Si el sujeto es una detección, el historial lleva también su **resolución de la cola**
(``loop.review_resolution``, T05 o T06; VIG-359): es la decisión humana que la confirmó o la
descartó, con su motivo, su autor y su rol en uso, y no es una clasificación (no tiene secuencia
ni efecto sobre el lazo), así que va en su propia lista.

**Agregación temporal** (BR-LAZ-06 y 07, PR-LAZ-02): en una zona unipersonal **toda** marca del
detalle y del historial es el inicio de su ventana (``loop.domain.time_aggregation``); el
expediente conserva la marca exacta y su ``content_hash`` no cambia. ``finding_detail`` y
``classification_history`` son la composición **pura** de lo leído: la propiedad PR-LAZ-02 las
recorre sin base. Ningún dato de persona observada (BR-LAZ-02 y 03): el autor de una
clasificación es el usuario de la plataforma que decidió (P8).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final, Protocol

from sqlalchemy import text
from vigia_contracts.models.enumerations import GateStatus

from vigia_platform.catalog.domain.enums import GateKind
from vigia_platform.catalog.domain.gates import GateInterval
from vigia_platform.catalog.domain.ports import CatalogQueryPort, GateQueryPort
from vigia_platform.catalog.domain.standard import DeclaredStandardVersion
from vigia_platform.fleet.application.finding_photos import (
    FindingPhoto,
    FindingPhotoKey,
    FindingPhotoPort,
    GonePhotos,
)
from vigia_platform.fleet.application.record_declarations import RecordCatalogPort, RecordCatalogs
from vigia_platform.fleet.domain.clock_tolerance import Window
from vigia_platform.fleet.domain.record_declarations import (
    DeclaredCatalogVersion,
    ProcessContextView,
    catalog_window,
    process_context_view,
    record_version,
    started_at_of,
)
from vigia_platform.fleet.ports import FleetQueryPort, ZoneNode
from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.coverage import CoveragePort
from vigia_platform.ledger.application.evidence_read import (
    EvidenceNotFound,
    EvidencePort,
    EvidenceUnreadable,
)
from vigia_platform.ledger.application.reader import LedgerRecordView
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.ledger.domain.coverage import CoveragePeriod, CoverageStatus
from vigia_platform.loop.adapters.postgres.closing_wait import CLOSING_WAIT_JOIN
from vigia_platform.loop.adapters.postgres.treatment_repository import (
    PostgresStandardTreatmentRepository,
)
from vigia_platform.loop.application.classification import SUBJECT_RESOURCE_KIND
from vigia_platform.loop.calendar import age_in_days
from vigia_platform.loop.detail_codes import LoopDetailCode
from vigia_platform.loop.domain.enums import FindingDetailNotice, FindingLifecycleState, SubjectKind
from vigia_platform.loop.domain.episode_time_in_zone import (
    StoredFigures,
    detail_figure,
    detail_time_in_zone,
)
from vigia_platform.loop.domain.time_aggregation import presented
from vigia_platform.loop.domain.time_in_zone import (
    CLOSE_TOLERANCE,
    closes_unobservable,
    coverage_losses,
)
from vigia_platform.loop.domain.treatment import TreatmentVersion
from vigia_platform.shared.api.errors import ExternalDependencyDown
from vigia_platform.shared.clock import Clock, SystemClock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.trial import trial_sql

__all__ = [
    "MAX_DETAIL_RECORDS",
    "ActionView",
    "AnalysisView",
    "AppliedTreatmentView",
    "ClassificationHistory",
    "ClassificationView",
    "ClipView",
    "CoverageAtEvent",
    "DetailInputs",
    "DetailNotice",
    "DoubtView",
    "EpisodeView",
    "FindingDetail",
    "FindingDetailService",
    "FindingGateUnavailable",
    "FindingPhotoView",
    "GateAtEvent",
    "NodeView",
    "RecordFacts",
    "RecordReader",
    "RecordView",
    "ReviewResolutionView",
    "SignalView",
    "StandardCitation",
    "TimePresenter",
    "applied_treatment",
    "classification_history",
    "finding_detail",
    "photo_key",
    "photo_order",
    "segment_photos",
    "standard_text_sha256",
]

MAX_DETAIL_RECORDS: Final = 64
"""Tramos del expediente que el detalle lee como mucho ``[objetivo propio]``; un episodio con
más lo **declara** (``segment_records_limited``) en vez de alargar la lectura sin tope, y nunca
oculta los demás: sus identificadores siguen en ``episode.segment_record_ids``."""

COVERAGE_STATEMENT_TIMEOUT: Final = timedelta(seconds=3)
"""Tope de cada sentencia de la cobertura del detalle ``[objetivo propio]`` (O-79)."""
COVERAGE_BUDGET_SECONDS: Final = 4.0
"""Tope total de la cobertura del detalle: muy por debajo de los 10 s que espera la consola, y
por encima del de la sentencia, para que la corte el servidor y la conexión siga sana."""
_READ: Final = PermissionKey.FINDINGS_READ
_MILLISECOND: Final = timedelta(milliseconds=1)
_NO_FRAME: Final = datetime.min.replace(tzinfo=UTC)
_log = get_logger("loop.detail")

_CONTROLLED_RISK: Final = "controlled_risk_classification"
_CONTROLLED_RISK_RECORD: Final = text(
    "SELECT record_id FROM ledger.record_source_key WHERE organization_id = :organization_id"
    " AND record_type = 'controlled_risk_classification' AND source_key = :source_key"
)
"""El registro «Riesgo controlado» del sujeto por su clave de idempotencia (``subject_id``)."""
_SUBJECT: Final = text(
    "SELECT finding_state_id, organization_id, plant_id, zone_id, subject_kind, subject_id,"
    " anchor_record_id, family, tier, standard_id, standard_version, lifecycle_state,"
    " current_classification_outcome, classification_count, due_at, overdue_days, age_days,"
    " observability_state_at_event, zone_gate_status_at_event, zone_agreement_revoked,"
    " zone_agreement_revoked_at, single_occupancy_zone, aggregation_window_minutes,"
    " walk_test_regression_pending, walk_test_regression_cause, occurred_at_exact,"
    " evidence_flagged, missing_segments_declared,"
    " (SELECT p.timezone FROM identity.plant p WHERE p.organization_id = f.organization_id"
    " AND p.plant_id = f.plant_id) AS plant_timezone, @TRIAL@ AS trial"
    " FROM loop.finding_state f"
    " WHERE organization_id = :organization_id AND finding_state_id = :finding_state_id".replace(
        "@TRIAL@", trial_sql("f")
    )
)
_EPISODE: Final = text(
    "SELECT e.episode_id, e.segment_record_ids, e.segment_count, e.expected_segment_count,"
    " e.missing_segment_indexes, e.started_at, e.ended_at, e.total_episode_duration_ms,"
    " e.total_condition_duration_ms, e.continues_open, w.closing_wait_ms,"
    " (SELECT to_jsonb(t) FROM loop.episode_time_in_zone AS t"
    " WHERE t.organization_id = e.organization_id AND t.episode_id = e.episode_id)"
    " AS stored_in_zone"
    " FROM loop.episode AS e@WAIT@"
    " WHERE e.organization_id = :organization_id AND e.plant_id = :plant_id"
    " AND e.zone_id = :zone_id AND e.episode_id = :subject_id".replace("@WAIT@", CLOSING_WAIT_JOIN)
)
"""El episodio con la espera de cierre de su catálogo (A-153) y su fila de
``loop.episode_time_in_zone`` (A-154, E4), la misma que leen las listas."""
_CLASSIFICATIONS: Final = text(
    "SELECT classification_id, record_id, sequence_in_subject, outcome, reason_category,"
    " reason_text, is_reclassification, reinforced_reason, previous_outcome, effect_on_loop,"
    " classified_by, classified_at"
    " FROM loop.classification WHERE organization_id = :organization_id AND plant_id = :plant_id"
    " AND zone_id = :zone_id AND subject_id = :subject_id"
    " ORDER BY sequence_in_subject, classification_id"
)
_REVIEW_RESOLUTIONS: Final = text(
    "SELECT resolution_id, record_id, outcome, reason_category, reason_text, resolved_by,"
    " resolved_at"
    " FROM loop.review_resolution WHERE organization_id = :organization_id"
    " AND plant_id = :plant_id AND zone_id = :zone_id AND detection_id = :subject_id"
    " ORDER BY resolved_at, resolution_id"
)
_REVIEW_ITEM: Final = text(
    "SELECT review_reason, max_confidence, review_threshold, publication_threshold"
    " FROM loop.review_queue_item WHERE organization_id = :organization_id"
    " AND plant_id = :plant_id AND zone_id = :zone_id AND detection_id = :subject_id"
)
"""Por qué la detección está en la cola (7E, O-99): lo que el nodo midió y no se atrevió a publicar.
El motivo solo está aquí: no viaja en el contenido de ``DetectionForReview``."""
_ACTIONS: Final = text(
    # O-16 (A-126): el nombre visible del responsable sale del directorio de la organización en la
    # misma lectura; solo el nombre, nunca su ``user_id`` ni otro campo de la cuenta.
    "SELECT a.action_id, a.record_id, a.action_type, a.action_description, a.expected_outcome,"
    " a.state, a.assigned_at, a.due_at, a.counts_as_overdue, a.root_cause_analysis_id,"
    " u.display_name AS assignee_display_name"
    " FROM loop.corrective_action AS a"
    " LEFT JOIN identity.user_account AS u"
    " ON u.organization_id = a.organization_id AND u.user_id = a.assignee_user_id"
    " WHERE a.organization_id = :organization_id"
    " AND a.plant_id = :plant_id AND a.zone_id = :zone_id AND a.subject_id = :subject_id"
    " ORDER BY a.assigned_at, a.action_id"
)
"""Las acciones del sujeto con el nombre visible de su responsable (O-16).

La unión es ``LEFT JOIN`` y **sin** filtro de estado: un responsable desactivado conserva su
nombre (``identity.user_account`` no borra filas; la desactivación solo cambia ``status``), y la
acción sigue mostrando a quién se asignó. Solo si la fila no es visible (la seguridad a nivel de
fila no la deja ver) el nombre es ``None`` y la consola dice «Responsable no disponible»."""
_ANALYSES: Final = text(
    "SELECT analysis_id, record_id, state, root_cause_category, root_cause_statement, conclusion,"
    " signed_at, created_at"
    " FROM loop.root_cause_analysis WHERE organization_id = :organization_id"
    " AND plant_id = :plant_id AND zone_id = :zone_id AND subject_id = :subject_id"
    " ORDER BY created_at, analysis_id"
)


class FindingGateUnavailable(ExternalDependencyDown):
    """``GateQueryPort`` no respondió: el hallazgo no se muestra (503 ``gate_state_unavailable``).

    Es ``ExternalDependencyDown``: aun sin la traducción de la ruta, la respuesta es un 503 y
    nunca el hallazgo."""

    detail_code: Final = LoopDetailCode.GATE_STATE_UNAVAILABLE

    def __init__(self) -> None:
        super().__init__("gate_query_port")


class RecordReader(Protocol):
    """Lo que el detalle usa de ``LectorExpediente``: ``get``, auditado."""

    async def get(
        self,
        context: ScopeContext,
        record_id: uuid.UUID,
        *,
        record_types: tuple[str, ...] | None = None,
    ) -> LedgerRecordView | None: ...


# --- valores del detalle ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DetailNotice:
    code: FindingDetailNotice
    since: datetime | None = None
    """Desde cuándo (acuerdo revocado, versión posterior), agregada en zona unipersonal."""
    cause: str | None = None
    """La causa que U-03 declara (acta no vigente)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class StandardCitation:
    """La versión con la que se evaluó, para siempre (H-16); el texto puede faltar (degradado)."""

    standard_id: uuid.UUID
    version: int
    title_es: str | None
    declared_text: str | None
    declared_text_sha256: str | None
    effective_from: datetime | None
    superseded_since: datetime | None
    """Desde cuándo rige una versión posterior del catálogo (BR-LAZ-152)."""
    superseded_in_catalog_version: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class GateAtEvent:
    """La compuerta de uso en el instante del hecho (siempre ``approved``: si no, no se muestra)."""

    status: str
    effective_from: datetime
    effective_until: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class CoverageAtEvent:
    state: str
    causes: tuple[str, ...]
    layer: str


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeCameraView:
    camera_id: uuid.UUID
    code: str | None
    connected: bool
    observability_state: str


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeView:
    node_id: uuid.UUID
    code: str
    communication_state: str
    since: datetime
    last_heartbeat_at: datetime | None
    cameras: tuple[NodeCameraView, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SignalView:
    signal_id: uuid.UUID | None
    role: str
    value: str
    valid: bool
    read_at: datetime | None
    code: str | None = None
    """El código de la señal en la versión del catálogo del registro (``None`` sin declaración)."""
    description_es: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ClipView:
    """Un clip del expediente: la referencia siempre; la URL solo si el almacén la concede."""

    evidence_id: uuid.UUID
    clip_id: uuid.UUID
    camera_id: uuid.UUID
    segment: str
    media_kind: str
    content_type: str
    size_bytes: int
    sha256: str
    duration_ms: int | None
    starts_at: datetime | None
    ends_at: datetime | None
    read_url: str | None
    """URL prefirmada de solo lectura, vigente a lo sumo 5 minutos (BR-NUC-66)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FindingPhotoView:
    """Una foto del hallazgo (A-128): metadatos con sus marcas presentadas; nunca los bytes, su
    suma, su tamaño ni una URL (la imagen se pide por su ruta, auditada)."""

    photo_id: uuid.UUID
    photo_index: int
    photo_role: str
    segment_index: int
    classified_as: str
    camera_id: uuid.UUID | None
    camera_code: str | None
    """El código de la cámara en la versión del catálogo del registro; ``None`` sin ella."""
    frame_at: datetime | None
    family: str
    standard_id: uuid.UUID
    standard_version: int
    standard_title_es: str | None
    """El título del estándar citado en esa misma versión del catálogo; ``None`` sin ella."""
    max_confidence: float
    started_at: datetime
    ended_at: datetime
    episode_duration_ms: int
    """Del inicio al cierre del tramo: puede incluir la espera antes de cerrar (O-76)."""
    condition_duration_ms: int | None
    """Lo que el registro declara con la condición cierta; ``None`` si no lo trae."""
    received_at: datetime
    kept_through: date | None
    """El último día que se conserva, en la hora de la planta; ``None`` sin fecha."""
    kept_rule: str
    has_image: bool
    image_absent_reason: str | None
    width: int | None
    height: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordView:
    """Un registro del expediente leído por ``LectorExpediente`` (auditado)."""

    record_id: uuid.UUID
    record_type: str
    chain_sequence: int
    content_hash: str
    segment_index: int | None
    received_at: datetime
    occurred_at: datetime | None
    signals: tuple[SignalView, ...]
    clips: tuple[ClipView, ...]
    photos: tuple[FindingPhotoView, ...] = ()
    """Las fotos ``productive`` de este registro y su tramo, en el orden de ``photo_order``."""
    process_context: ProcessContextView | None = None
    """Los valores de proceso del tramo con su nombre (A-129); ``None`` si el registro no los
    trae."""


@dataclass(frozen=True, slots=True, kw_only=True)
class EpisodeView:
    episode_id: uuid.UUID
    segment_record_ids: tuple[uuid.UUID, ...]
    segment_count: int
    expected_segment_count: int
    missing_segment_indexes: tuple[int, ...]
    started_at: datetime
    ended_at: datetime
    total_episode_duration_ms: int
    total_condition_duration_ms: int
    continues_open: bool
    entered_at: datetime
    """Tiempo en zona (A-153): la primera detección (presentada como las demás marcas)."""
    last_seen_at: datetime
    """La última detección: ``ended_at`` sin la espera de cierre del catálogo."""
    time_in_zone_ms: int | None
    """De la primera a la última detección, exacto (como las demás duraciones); ``None`` en una
    zona unipersonal (R-EXP-9)."""
    time_in_zone_approximate: bool | None
    """No se pudo restar la espera con seguridad (cierre al perder la cobertura, sin catálogo o
    sin cobertura que lo diga); ``None`` en una zona unipersonal."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClassifiedBy:
    """El usuario de la plataforma que clasificó (P8), nunca una persona observada."""

    user_id: uuid.UUID
    display_name: str
    role_in_use: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ClassificationView:
    classification_id: uuid.UUID
    record_id: uuid.UUID
    sequence_in_subject: int
    outcome: str
    reason_category: str
    reason_text: str
    is_reclassification: bool
    reinforced_reason: bool
    previous_outcome: str | None
    effect_on_loop: str
    classified_at: datetime
    classified_by: ClassifiedBy


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewResolutionView:
    """La resolución humana de la detección en la cola (T05 o T06), con su autor (P8)."""

    resolution_id: uuid.UUID
    record_id: uuid.UUID
    outcome: str
    reason_category: str
    reason_text: str
    resolved_at: datetime
    resolved_by: ClassifiedBy


@dataclass(frozen=True, slots=True, kw_only=True)
class DoubtView:
    """Qué hizo dudosa a la detección (7E, O-99) y, si ya se resolvió, con qué respuesta. Una dudosa
    no es una observación medida: aquí no hay ninguna duración ni exposición."""

    review_reason: str
    """``low_confidence``, ``ambiguous``, ``no_bounding_box`` u ``other``."""
    max_confidence: float
    review_threshold: float
    publication_threshold: float
    resolution: ReviewResolutionView | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ActionView:
    action_id: uuid.UUID
    record_id: uuid.UUID
    action_type: str
    action_description: str
    expected_outcome: str | None
    state: str
    assigned_at: datetime
    due_at: datetime
    counts_as_overdue: bool
    root_cause_analysis_id: uuid.UUID | None
    assignee_display_name: str | None
    """El nombre visible del responsable (un usuario de la plataforma, BR-LAZ-38), nunca su
    identificador; ``None`` si su cuenta no es visible (O-16)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisView:
    analysis_id: uuid.UUID
    record_id: uuid.UUID | None
    state: str
    root_cause_category: str | None
    root_cause_statement: str | None
    conclusion: str | None
    signed_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class AppliedTreatmentView:
    """El tratamiento del estándar que clasificó el hallazgo como «Riesgo controlado» (TASK-619):
    la versión **guardada** que cita su registro ``controlled_risk_classification``, nunca una
    recalculada al leer."""

    treatment: str
    version: int
    effective_from: datetime
    record_id: uuid.UUID
    """El registro ``standard_treatment_set`` de esa versión."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FindingDetail:
    """SUP-U05-02: el hallazgo con todas sus marcas presentadas y sus secciones degradadas."""

    finding_state_id: uuid.UUID
    subject_kind: str
    subject_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    family: str
    tier: str
    lifecycle_state: FindingLifecycleState
    classification_outcome: str | None
    classification_count: int
    age_days: int
    observability_state_at_event: str
    occurred_at: datetime
    due_at: datetime | None
    overdue_days: int
    time_aggregated: bool
    aggregation_window_minutes: int | None
    evidence_flagged: bool
    standard: StandardCitation
    gate: GateAtEvent
    coverage: CoverageAtEvent | None
    nodes: tuple[NodeView, ...] | None
    episode: EpisodeView | None
    records: tuple[RecordView, ...]
    classifications: tuple[ClassificationView, ...]
    actions: tuple[ActionView, ...]
    analyses: tuple[AnalysisView, ...]
    notices: tuple[DetailNotice, ...]
    applied_treatment: AppliedTreatmentView | None = None
    """Solo en ``controlled_risk``: el tratamiento aplicado y su versión (TASK-619)."""
    doubt: DoubtView | None = None
    """Solo en una detección: qué la hizo dudosa y cómo se resolvió (7E)."""
    photos_gone: GonePhotos | None = None
    """Cuántas fotos se borraron al cumplir su plazo, si ya no queda ninguna (R-3)."""
    trial: bool = False
    """Es del ensayo (``shared.trial``): se ve entero y no se le pide nada."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClassificationHistory:
    """SUP-U05-04: todas las clasificaciones del sujeto, en orden."""

    finding_state_id: uuid.UUID
    time_aggregated: bool
    aggregation_window_minutes: int | None
    classifications: tuple[ClassificationView, ...]
    review_resolutions: tuple[ReviewResolutionView, ...] = ()
    """La resolución de la cola si el sujeto es una detección ya resuelta; vacía si no."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DetailInputs:
    """Lo leído para un detalle, con las marcas **exactas**; ``None`` = el puerto no respondió."""

    subject: Mapping[str, Any]
    """La fila de ``loop.finding_state``."""
    gate: GateInterval
    standard: DeclaredStandardVersion | None
    nodes: Sequence[ZoneNode] | None
    coverage: CoverageStatus | None
    episode: Mapping[str, Any] | None
    records: Sequence[LedgerRecordView]
    records_limited: bool
    """El episodio tiene más de ``MAX_DETAIL_RECORDS`` tramos: se leyeron los primeros."""
    read_urls: Mapping[uuid.UUID, str]
    """URL concedida por evidencia; una evidencia que falta aquí no tuvo URL."""
    evidence_urls_unavailable: bool
    classifications: Sequence[Mapping[str, Any]]
    actions: Sequence[Mapping[str, Any]]
    analyses: Sequence[Mapping[str, Any]]
    photos: Mapping[FindingPhotoKey, Sequence[FindingPhoto]] = field(default_factory=dict)
    """Las fotos del hallazgo por tramo de registro (``photo_key``), con las marcas exactas."""
    declarations: Mapping[uuid.UUID, DeclaredCatalogVersion | None] = field(default_factory=dict)
    """La versión del catálogo de cada registro leído, por ``record_id`` del expediente; un
    registro que no está o con ``None`` va sin declaración."""
    treatments: Sequence[TreatmentVersion] = ()
    """Las versiones del tratamiento del estándar del hallazgo (solo si es ``controlled_risk``)."""
    cited_treatment: Mapping[str, Any] | None = None
    """``treatment`` del registro ``controlled_risk_classification`` del sujeto (``record_id``,
    ``version`` y ``treatment`` de la versión aplicada), solo si es ``controlled_risk``."""
    review_item: Mapping[str, Any] | None = None
    """El elemento de la cola de la detección; ``None`` si es un hallazgo o no lo tiene."""
    review_resolution: Mapping[str, Any] | None = None
    """La resolución de la detección, si ya la hay."""
    photos_gone: GonePhotos | None = None
    """Sin ninguna foto, las que se borraron al cumplir su plazo."""
    now: datetime | None = None
    """El reloj de la lectura: de él sale la antigüedad, que la proyección no guarda."""
    unobservable_at_close: bool | None = None
    """¿La línea observable terminó en el cierre del episodio (A-153)? ``None``: no se sabe (la
    cobertura no respondió) o no hace falta (el último tramo sigue)."""


@dataclass(frozen=True, slots=True)
class RecordFacts:
    """Lo que hace falta de un registro para buscar su versión del catálogo."""

    record_id: uuid.UUID
    record_type: str
    document: Mapping[str, Any]
    received_at: datetime


# --- composición pura ------------------------------------------------------------------------


def standard_text_sha256(declared_text: str) -> str:
    """El ``sha256`` del texto declarado en UTF-8 (el mismo que cita la exportación)."""
    return hashlib.sha256(declared_text.encode("utf-8")).hexdigest()


def _uuid(value: Any) -> uuid.UUID:
    return uuid.UUID(str(value))


def _optional_uuid(value: Any) -> uuid.UUID | None:
    return None if value is None else _uuid(value)


def _optional_text(value: Any) -> str | None:
    return None if value is None else str(value)


def _instant(value: Any) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.utcoffset() is None:
        raise ValueError("marca sin zona horaria")
    return moment


def _optional_instant(value: Any) -> datetime | None:
    return None if value is None else _instant(value)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str | bytes) else value


class _Presenter:
    """La marca que se devuelve: agregada en zona unipersonal, exacta si no (BR-LAZ-06)."""

    def __init__(self, subject: Mapping[str, Any]) -> None:
        self.single = bool(subject["single_occupancy_zone"])
        self.window = int(subject["aggregation_window_minutes"])

    def __call__(self, moment: Any) -> datetime:
        return presented(_instant(moment), single_occupancy=self.single, window_minutes=self.window)

    def optional(self, moment: Any) -> datetime | None:
        return None if moment is None else self(moment)

    @property
    def window_minutes(self) -> int | None:
        return self.window if self.single else None


def _classification(row: Mapping[str, Any], shown: _Presenter) -> ClassificationView:
    author = _json(row["classified_by"])
    return ClassificationView(
        classification_id=_uuid(row["classification_id"]),
        record_id=_uuid(row["record_id"]),
        sequence_in_subject=int(row["sequence_in_subject"]),
        outcome=str(row["outcome"]),
        reason_category=str(row["reason_category"]),
        reason_text=str(row["reason_text"]),
        is_reclassification=bool(row["is_reclassification"]),
        reinforced_reason=bool(row["reinforced_reason"]),
        previous_outcome=row["previous_outcome"],
        effect_on_loop=str(row["effect_on_loop"]),
        classified_at=shown(row["classified_at"]),
        classified_by=ClassifiedBy(
            user_id=_uuid(author["user_id"]),
            display_name=str(author["display_name"]),
            role_in_use=str(author["role_in_use"]),
        ),
    )


def _review_resolution(row: Mapping[str, Any], shown: _Presenter) -> ReviewResolutionView:
    author = _json(row["resolved_by"])
    return ReviewResolutionView(
        resolution_id=_uuid(row["resolution_id"]),
        record_id=_uuid(row["record_id"]),
        outcome=str(row["outcome"]),
        reason_category=str(row["reason_category"]),
        reason_text=str(row["reason_text"]),
        resolved_at=shown(row["resolved_at"]),
        resolved_by=ClassifiedBy(
            user_id=_uuid(author["user_id"]),
            display_name=str(author["display_name"]),
            role_in_use=str(author["role_in_use"]),
        ),
    )


def classification_history(
    subject: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    resolutions: Sequence[Mapping[str, Any]] = (),
) -> ClassificationHistory:
    """El historial con sus marcas presentadas; ``rows`` ya viene en orden de secuencia y
    ``resolutions`` (la resolución de la cola de una detección) en orden de ``resolved_at``."""
    shown = _Presenter(subject)
    return ClassificationHistory(
        finding_state_id=_uuid(subject["finding_state_id"]),
        time_aggregated=shown.single,
        aggregation_window_minutes=shown.window_minutes,
        classifications=tuple(_classification(row, shown) for row in rows),
        review_resolutions=tuple(_review_resolution(row, shown) for row in resolutions),
    )


def _standard(
    subject: Mapping[str, Any], declared: DeclaredStandardVersion | None, shown: _Presenter
) -> StandardCitation:
    standard_id = _uuid(subject["standard_id"])
    version = int(subject["standard_version"])
    if declared is None:
        return StandardCitation(
            standard_id=standard_id,
            version=version,
            title_es=None,
            declared_text=None,
            declared_text_sha256=None,
            effective_from=None,
            superseded_since=None,
            superseded_in_catalog_version=None,
        )
    return StandardCitation(
        standard_id=standard_id,
        version=version,
        title_es=declared.title_es,
        declared_text=declared.declared_text,
        declared_text_sha256=standard_text_sha256(declared.declared_text),
        effective_from=shown(declared.effective_from),
        superseded_since=shown.optional(declared.effective_until),
        superseded_in_catalog_version=declared.retired_in_catalog_version,
    )


def _node(node: ZoneNode, shown: _Presenter) -> NodeView:
    return NodeView(
        node_id=node.node_id,
        code=node.code,
        communication_state=node.communication_state.value,
        since=shown(node.since),
        last_heartbeat_at=shown.optional(node.last_heartbeat_at),
        cameras=tuple(
            NodeCameraView(
                camera_id=camera.camera_id,
                code=camera.code,
                connected=camera.connected,
                observability_state=camera.observability_state,
            )
            for camera in node.cameras
        ),
    )


def _signal(
    signal: Mapping[str, Any], shown: _Presenter, declared: DeclaredCatalogVersion | None
) -> SignalView:
    signal_id = _optional_uuid(signal.get("signal_id"))
    name = None if declared is None or signal_id is None else declared.signals.get(signal_id)
    return SignalView(
        signal_id=signal_id,
        role=str(signal["role"]),
        value=str(signal["value"]),
        valid=bool(signal["valid"]),
        read_at=shown.optional(_optional_instant(signal.get("read_at"))),
        code=None if name is None else name.code,
        description_es=None if name is None else name.description_es,
    )


def _signals(
    document: Mapping[str, Any], shown: _Presenter, declared: DeclaredCatalogVersion | None
) -> tuple[SignalView, ...]:
    signals: Sequence[Mapping[str, Any]] = document.get("signals") or ()
    return tuple(_signal(signal, shown, declared) for signal in signals)


def _segment_index(document: Mapping[str, Any]) -> int | None:
    episode = document.get("episode")
    if isinstance(episode, Mapping) and isinstance(episode.get("segment_index"), int):
        return int(episode["segment_index"])
    return None


def photo_key(document: object) -> FindingPhotoKey | None:
    """El tramo de un registro del hallazgo en ``fleet.episode_photo``: el ``finding_id`` o el
    ``detection_id`` del documento (el ``record_id`` del nodo), su episodio y su tramo; ``None``
    si el documento no los trae (un registro que no es de un tramo)."""
    if not isinstance(document, Mapping):
        return None
    node_record = document.get("finding_id", document.get("detection_id"))
    episode = document.get("episode")
    if node_record is None or not isinstance(episode, Mapping):
        return None
    index = episode.get("segment_index")
    if type(index) is not int:
        return None
    try:
        return FindingPhotoKey(
            uuid.UUID(str(node_record)), uuid.UUID(str(episode.get("episode_id"))), index
        )
    except ValueError:
        return None


class TimePresenter(Protocol):
    """La marca que se devuelve (``_Presenter`` aquí, ``_Shown`` en la ficha de vida)."""

    def __call__(self, moment: Any) -> datetime: ...

    def optional(self, moment: Any) -> datetime | None: ...


def _condition_duration(document: Mapping[str, Any]) -> int | None:
    value = document.get("condition_duration_ms")
    return value if type(value) is int and value >= 0 else None


def finding_photo_view(
    photo: FindingPhoto,
    shown: TimePresenter,
    document: Mapping[str, Any],
    declared: DeclaredCatalogVersion | None,
    *,
    segment_index: int,
) -> FindingPhotoView:
    """La foto con sus marcas presentadas por ``shown`` (agregadas en zona unipersonal). Hasta
    cuándo se conserva va como **día** de la planta, el último entero: no dice ninguna hora. Las
    duraciones del tramo, como las del episodio, van exactas; la de la condición sale de
    ``document``, el registro del tramo. El código de la cámara y el título del estándar, de
    ``declared``."""
    duration = (photo.ended_at - photo.started_at) // _MILLISECOND
    return FindingPhotoView(
        photo_id=photo.photo_id,
        photo_index=photo.photo_index,
        photo_role=photo.photo_role,
        segment_index=segment_index,
        classified_as=photo.classified_as,
        camera_id=photo.camera_id,
        camera_code=None if declared is None else declared.camera_code(photo.camera_id),
        frame_at=shown.optional(photo.frame_at),
        family=photo.family,
        standard_id=photo.standard_id,
        standard_version=photo.standard_version,
        standard_title_es=(
            None
            if declared is None
            else declared.standard_title(photo.standard_id, photo.standard_version)
        ),
        max_confidence=photo.max_confidence,
        started_at=shown(photo.started_at),
        ended_at=shown(photo.ended_at),
        episode_duration_ms=max(int(duration), 0),
        condition_duration_ms=_condition_duration(document),
        received_at=shown(photo.received_at),
        kept_through=photo.kept_through,
        kept_rule=photo.kept_rule.value,
        has_image=photo.has_image,
        image_absent_reason=photo.image_absent_reason,
        width=photo.width,
        height=photo.height,
    )


class _Framed(Protocol):
    """Lo que ``photo_order`` mira de una foto ya presentada."""

    @property
    def frame_at(self) -> datetime | None: ...
    @property
    def photo_index(self) -> int: ...
    @property
    def photo_id(self) -> uuid.UUID: ...


def photo_order(photo: _Framed) -> tuple[bool, datetime, int, str]:
    """La única regla del orden de las fotos de un tramo (O-77): por la hora del cuadro **tal como
    se presenta** y, si empata, por ``photo_index``; sin hora, al final. La consola no reordena.

    En zona unipersonal las horas llegan agregadas (BR-LAZ-06): dentro de una ventana empatan y
    manda ``photo_index``. Ordenar por la hora exacta diría ahí cuándo fue la ``peak``."""
    moment = photo.frame_at
    return (moment is None, moment or _NO_FRAME, photo.photo_index, str(photo.photo_id))


def segment_photos(
    document: Mapping[str, Any],
    photos: Mapping[FindingPhotoKey, Sequence[FindingPhoto]],
    shown: TimePresenter,
    declared: DeclaredCatalogVersion | None,
) -> tuple[FindingPhotoView, ...]:
    """Las fotos del tramo del registro ``document``, en el orden de ``photo_order``."""
    key = photo_key(document)
    if key is None:
        return ()
    found = (
        finding_photo_view(photo, shown, document, declared, segment_index=key.segment_index)
        for photo in photos.get(key, ())
    )
    return tuple(sorted(found, key=photo_order))


def _record(
    record: LedgerRecordView,
    read_urls: Mapping[uuid.UUID, str],
    shown: _Presenter,
    photos: Mapping[FindingPhotoKey, Sequence[FindingPhoto]],
    declared: DeclaredCatalogVersion | None = None,
) -> RecordView:
    document = record.document()
    document = document if isinstance(document, Mapping) else {}
    return RecordView(
        record_id=record.record_id,
        record_type=record.record_type,
        chain_sequence=record.chain_sequence,
        content_hash=record.content_hash,
        segment_index=_segment_index(document),
        received_at=shown(record.received_at),
        occurred_at=shown.optional(record.occurred_at),
        signals=_signals(document, shown, declared),
        clips=tuple(
            ClipView(
                evidence_id=evidence.evidence_id,
                clip_id=evidence.clip_id,
                camera_id=evidence.camera_id,
                segment=evidence.segment,
                media_kind=evidence.media_kind,
                content_type=evidence.content_type,
                size_bytes=evidence.size_bytes,
                sha256=evidence.sha256,
                duration_ms=evidence.duration_ms,
                starts_at=shown.optional(evidence.starts_at),
                ends_at=shown.optional(evidence.ends_at),
                read_url=read_urls.get(evidence.evidence_id),
            )
            for evidence in record.evidences
        ),
        photos=segment_photos(document, photos, shown, declared),
        process_context=process_context_view(
            document.get("process_context"),
            declared,
            started_at=started_at_of(document),
            shown=shown,
        ),
    )


def _stored_in_zone(row: Mapping[str, Any]) -> StoredFigures | None:
    """La fila de ``loop.episode_time_in_zone`` del episodio, o ``None`` si no la hay."""
    return StoredFigures.of(_json(row.get("stored_in_zone")))


def _fresh_in_zone(row: Mapping[str, Any]) -> bool:
    """¿Sirve la fila guardada? Entonces el tiempo en zona es el suyo, como en las listas, y no
    hace falta leer la cobertura del cierre."""
    stored = _stored_in_zone(row)
    return stored is not None and stored.same_interval(
        _instant(row["ended_at"]), bool(row["continues_open"])
    )


def _episode(
    row: Mapping[str, Any], shown: _Presenter, unobservable_at_close: bool | None
) -> EpisodeView:
    wait = row.get("closing_wait_ms")
    in_zone = detail_time_in_zone(
        _stored_in_zone(row),
        started_at=_instant(row["started_at"]),
        ended_at=_instant(row["ended_at"]),
        closing_wait_ms=None if wait is None else int(wait),
        continues_open=bool(row["continues_open"]),
        unobservable_at_close=unobservable_at_close,
    )
    return EpisodeView(
        entered_at=shown(in_zone.entered_at),
        last_seen_at=shown(in_zone.last_seen_at),
        time_in_zone_ms=detail_figure(in_zone.time_in_zone_ms, single_occupancy=shown.single),
        time_in_zone_approximate=None if shown.single else in_zone.approximate,
        episode_id=_uuid(row["episode_id"]),
        segment_record_ids=tuple(_uuid(i) for i in row["segment_record_ids"]),
        segment_count=int(row["segment_count"]),
        expected_segment_count=int(row["expected_segment_count"]),
        missing_segment_indexes=tuple(int(i) for i in row["missing_segment_indexes"]),
        started_at=shown(row["started_at"]),
        ended_at=shown(row["ended_at"]),
        total_episode_duration_ms=int(row["total_episode_duration_ms"]),
        total_condition_duration_ms=int(row["total_condition_duration_ms"]),
        continues_open=bool(row["continues_open"]),
    )


def _action(row: Mapping[str, Any], shown: _Presenter) -> ActionView:
    return ActionView(
        action_id=_uuid(row["action_id"]),
        record_id=_uuid(row["record_id"]),
        action_type=str(row["action_type"]),
        action_description=str(row["action_description"]),
        expected_outcome=row["expected_outcome"],
        state=str(row["state"]),
        assigned_at=shown(row["assigned_at"]),
        due_at=shown(row["due_at"]),
        counts_as_overdue=bool(row["counts_as_overdue"]),
        root_cause_analysis_id=_optional_uuid(row["root_cause_analysis_id"]),
        assignee_display_name=_optional_text(row["assignee_display_name"]),
    )


def _analysis(row: Mapping[str, Any], shown: _Presenter) -> AnalysisView:
    return AnalysisView(
        analysis_id=_uuid(row["analysis_id"]),
        record_id=_optional_uuid(row["record_id"]),
        state=str(row["state"]),
        root_cause_category=row["root_cause_category"],
        root_cause_statement=row["root_cause_statement"],
        conclusion=row["conclusion"],
        signed_at=shown.optional(_optional_instant(row["signed_at"])),
        created_at=shown(row["created_at"]),
    )


def _notices(inputs: DetailInputs, shown: _Presenter) -> tuple[DetailNotice, ...]:
    subject = inputs.subject
    notices: list[DetailNotice] = []
    if subject["zone_agreement_revoked"]:
        notices.append(
            DetailNotice(
                FindingDetailNotice.AGREEMENT_REVOKED,
                since=shown.optional(_optional_instant(subject["zone_agreement_revoked_at"])),
            )
        )
    if subject["walk_test_regression_pending"]:
        notices.append(
            DetailNotice(
                FindingDetailNotice.WALK_TEST_REGRESSION_PENDING,
                cause=subject["walk_test_regression_cause"],
            )
        )
    if subject["evidence_flagged"]:
        notices.append(DetailNotice(FindingDetailNotice.EVIDENCE_FLAGGED))
    if subject["missing_segments_declared"]:
        notices.append(DetailNotice(FindingDetailNotice.MISSING_SEGMENTS_DECLARED))
    if inputs.standard is None:
        notices.append(DetailNotice(FindingDetailNotice.STANDARD_TEXT_UNAVAILABLE))
    elif inputs.standard.effective_until is not None:
        notices.append(
            DetailNotice(
                FindingDetailNotice.LATER_STANDARD_VERSION,
                since=shown(inputs.standard.effective_until),
            )
        )
    if inputs.coverage is None:
        notices.append(DetailNotice(FindingDetailNotice.COVERAGE_UNAVAILABLE))
    if inputs.nodes is None:
        notices.append(DetailNotice(FindingDetailNotice.NODE_STATE_UNAVAILABLE))
    if inputs.records_limited:
        notices.append(DetailNotice(FindingDetailNotice.SEGMENT_RECORDS_LIMITED))
    if inputs.evidence_urls_unavailable:
        notices.append(DetailNotice(FindingDetailNotice.EVIDENCE_URL_UNAVAILABLE))
    return tuple(notices)


def _doubt(inputs: DetailInputs, shown: _Presenter) -> DoubtView | None:
    item, resolution = inputs.review_item, inputs.review_resolution
    if item is None:
        return None
    return DoubtView(
        review_reason=str(item["review_reason"]),
        max_confidence=float(item["max_confidence"]),
        review_threshold=float(item["review_threshold"]),
        publication_threshold=float(item["publication_threshold"]),
        resolution=None if resolution is None else _review_resolution(resolution, shown),
    )


def finding_detail(inputs: DetailInputs) -> FindingDetail:
    """El detalle con **todas** sus marcas presentadas; lo leído no cambia (PR-LAZ-02)."""
    subject = inputs.subject
    shown = _Presenter(subject)
    gate = inputs.gate
    coverage = inputs.coverage
    return FindingDetail(
        finding_state_id=_uuid(subject["finding_state_id"]),
        subject_kind=str(subject["subject_kind"]),
        subject_id=_uuid(subject["subject_id"]),
        plant_id=_uuid(subject["plant_id"]),
        zone_id=_uuid(subject["zone_id"]),
        family=str(subject["family"]),
        tier=str(subject["tier"]),
        lifecycle_state=FindingLifecycleState(subject["lifecycle_state"]),
        classification_outcome=subject["current_classification_outcome"],
        classification_count=int(subject["classification_count"]),
        age_days=(
            int(subject["age_days"])
            if inputs.now is None
            else age_in_days(
                shown(subject["occurred_at_exact"]), inputs.now, subject.get("plant_timezone")
            )
        ),
        observability_state_at_event=str(subject["observability_state_at_event"]),
        occurred_at=shown(subject["occurred_at_exact"]),
        due_at=shown.optional(_optional_instant(subject["due_at"])),
        overdue_days=int(subject["overdue_days"]),
        time_aggregated=shown.single,
        aggregation_window_minutes=shown.window_minutes,
        evidence_flagged=bool(subject["evidence_flagged"]),
        standard=_standard(subject, inputs.standard, shown),
        gate=GateAtEvent(
            status=gate.status.value,
            effective_from=shown(gate.effective_from),
            effective_until=shown.optional(gate.effective_until),
        ),
        coverage=(
            None
            if coverage is None
            else CoverageAtEvent(
                state=coverage.state.value,
                causes=tuple(str(cause) for cause in coverage.causes),
                layer=coverage.layer.value,
            )
        ),
        nodes=None if inputs.nodes is None else tuple(_node(n, shown) for n in inputs.nodes),
        episode=(
            None
            if inputs.episode is None
            else _episode(inputs.episode, shown, inputs.unobservable_at_close)
        ),
        records=tuple(
            _record(r, inputs.read_urls, shown, inputs.photos, inputs.declarations.get(r.record_id))
            for r in inputs.records
        ),
        classifications=tuple(_classification(r, shown) for r in inputs.classifications),
        actions=tuple(_action(r, shown) for r in inputs.actions),
        analyses=tuple(_analysis(r, shown) for r in inputs.analyses),
        notices=_notices(inputs, shown),
        applied_treatment=applied_treatment(
            inputs.subject, inputs.cited_treatment, inputs.treatments
        ),
        doubt=_doubt(inputs, shown),
        photos_gone=inputs.photos_gone,
        trial=bool(subject.get("trial")),
    )


def applied_treatment(
    subject: Mapping[str, Any],
    cited: Mapping[str, Any] | None,
    treatments: Sequence[TreatmentVersion],
) -> AppliedTreatmentView | None:
    """La versión del tratamiento que **cita** el registro ``controlled_risk_classification``
    (``cited``), tal como se guardó en ``loop.standard_treatment``: la que el consumidor aplicó,
    no una recalculada ahora. Sin registro o sin esa versión visible, ``None``."""
    if subject["lifecycle_state"] != FindingLifecycleState.CONTROLLED_RISK.value or cited is None:
        return None
    record_id = cited.get("record_id")
    version = next((v for v in treatments if str(v.record_id) == str(record_id)), None)
    if version is None:
        return None
    return AppliedTreatmentView(
        treatment=version.treatment.value,
        version=version.version,
        effective_from=version.effective_from,
        record_id=version.record_id,
    )


# --- el servicio -----------------------------------------------------------------------------


def _mappings(rows: Sequence[Any]) -> list[Mapping[str, Any]]:
    return [row._mapping for row in rows]


@repository
class FindingDetailService:
    """``ver_detalle_hallazgo`` (SUP-U05-02) y ``consultar_historial_clasificaciones`` (04)."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        authorizer: Authorizer,
        reader: RecordReader,
        evidence: EvidencePort,
        catalog: CatalogQueryPort,
        gates: GateQueryPort,
        fleet: FleetQueryPort,
        coverage: CoveragePort,
        photos: FindingPhotoPort,
        catalogs: RecordCatalogPort | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._database = database
        self._authorizer = authorizer
        self._reader = reader
        self._evidence = evidence
        self._catalog = catalog
        self._gates = gates
        self._fleet = fleet
        self._coverage = coverage
        self._photos = photos
        self._catalogs = catalogs if catalogs is not None else RecordCatalogs(database=database)

    def __repr__(self) -> str:
        return "FindingDetailService()"

    async def detail(self, context: ScopeContext, finding_state_id: uuid.UUID) -> FindingDetail:
        """El detalle auditado; ``FindingGateUnavailable`` si la compuerta no se puede leer."""
        authorized, subject = await self._authorized(context, finding_state_id)
        zone_id = _uuid(subject["zone_id"])
        occurred_at = _instant(subject["occurred_at_exact"])
        gate = await self._gate(authorized, zone_id, occurred_at)
        episode, classifications, actions, analyses, review = await self._projection(
            authorized, subject
        )
        review_item, review_resolution = review
        records, limited = await self._records(authorized, subject, episode)
        read_urls, urls_unavailable = await self._read_urls(authorized, records)
        photos = await self.record_photos(authorized, subject, (r.document() for r in records))
        declarations = await self.record_declarations(
            authorized, subject, (_facts(r) for r in records)
        )
        treatments, cited = await self._treatments(authorized, subject)
        coverage, unobservable_at_close = await self._coverage_reads(
            authorized, zone_id, occurred_at, episode
        )
        return finding_detail(
            DetailInputs(
                subject=subject,
                gate=gate,
                standard=await self._standard(authorized, subject),
                nodes=await self._nodes(authorized, zone_id),
                coverage=coverage,
                episode=episode,
                records=records,
                records_limited=limited,
                read_urls=read_urls,
                evidence_urls_unavailable=urls_unavailable,
                classifications=classifications,
                actions=actions,
                analyses=analyses,
                photos=photos,
                declarations=declarations,
                treatments=treatments,
                cited_treatment=cited,
                review_item=review_item,
                review_resolution=review_resolution,
                photos_gone=await self._photos_gone(authorized, subject, records, photos),
                now=self._clock.now(),
                unobservable_at_close=unobservable_at_close,
            )
        )

    async def _photos_gone(
        self,
        context: ScopeContext,
        subject: Mapping[str, Any],
        records: Sequence[LedgerRecordView],
        photos: Mapping[FindingPhotoKey, Sequence[FindingPhoto]],
    ) -> GonePhotos | None:
        """Si no queda ninguna foto, las que hubo y cumplieron su plazo: ``None`` es que no
        llegaron."""
        keys = [key for r in records if (key := photo_key(r.document())) is not None]
        if any(photos.values()) or not keys:
            return None
        return await self._photos.gone(
            context,
            _uuid(subject["finding_state_id"]),
            plant_id=_uuid(subject["plant_id"]),
            zone_id=_uuid(subject["zone_id"]),
            episode_id=keys[0].episode_id,
            since=min(r.received_at for r in records),
        )

    async def _treatments(
        self, context: ScopeContext, subject: Mapping[str, Any]
    ) -> tuple[tuple[TreatmentVersion, ...], Mapping[str, Any] | None]:
        """Solo para un hallazgo ``controlled_risk``: las versiones del tratamiento del estándar y
        el ``treatment`` que cita su registro ``controlled_risk_classification`` (uno por sujeto:
        su clave de idempotencia es ``subject_id``), leído por ``get`` (auditado)."""
        if subject["lifecycle_state"] != FindingLifecycleState.CONTROLLED_RISK.value:
            return (), None
        async with self._database.transaction(context) as transaction:
            stored = await PostgresStandardTreatmentRepository().versions(
                transaction, _uuid(subject["zone_id"]), _uuid(subject["standard_id"])
            )
            found = (
                await transaction.execute(
                    _CONTROLLED_RISK_RECORD,
                    {
                        "organization_id": context.organization_id,
                        "source_key": str(subject["subject_id"]),
                    },
                )
            ).first()
        cited: Mapping[str, Any] | None = None
        if found is not None:
            record = await self._reader.get(
                context, _uuid(found.record_id), record_types=(_CONTROLLED_RISK,)
            )
            treatment = None if record is None else record.document().get("treatment")
            cited = treatment if isinstance(treatment, Mapping) else None
        return tuple(entry.current for entry in stored), cited

    async def record_declarations(
        self,
        context: ScopeContext,
        subject: Mapping[str, Any],
        records: Iterable[RecordFacts],
    ) -> dict[uuid.UUID, DeclaredCatalogVersion | None]:
        """La versión del catálogo de cada registro de ``records`` (ya leídos y auditados), por
        ``record_id``, en **una** consulta a las versiones de la zona del sujeto vigentes en sus
        ventanas, sin auditoría propia. Sin respuesta del puerto, ninguna (los nombres van ``None``
        y el detalle se sigue mostrando). También para la ficha de vida (TASK-595)."""
        windows: dict[uuid.UUID, tuple[RecordFacts, Window]] = {}
        for record in records:
            window = catalog_window(record.document, record.received_at)
            if window is not None:
                windows[record.record_id] = (record, window)
        if not windows:
            return {}
        span = Window(
            min(window.start for _, window in windows.values()),
            max(window.end for _, window in windows.values()),
        )
        try:
            versions = await self._catalogs.versions(
                context, zone_id=_uuid(subject["zone_id"]), window=span
            )
        except Exception:
            _log.exception("versiones del catálogo no disponibles: nombres sin declaración")
            return {}
        return {
            record_id: record_version(
                versions,
                record.document,
                record_type=record.record_type,
                received_at=record.received_at,
            )
            for record_id, (record, _) in windows.items()
        }

    async def record_photos(
        self,
        context: ScopeContext,
        subject: Mapping[str, Any],
        documents: Iterable[object],
    ) -> Mapping[FindingPhotoKey, tuple[FindingPhoto, ...]]:
        """Las fotos de los tramos de ``documents`` (documentos de registros del sujeto ya leídos
        y auditados) en la planta y la zona del sujeto, en una consulta y sin auditoría propia.
        También para la ficha de vida (TASK-589)."""
        keys = tuple(dict.fromkeys(k for k in map(photo_key, documents) if k is not None))
        if not keys:
            return {}
        return await self._photos.record_photos(
            context,
            plant_id=_uuid(subject["plant_id"]),
            zone_id=_uuid(subject["zone_id"]),
            keys=keys,
        )

    async def segment_record_ids(
        self, transaction: Transaction, subject: Mapping[str, Any]
    ) -> tuple[uuid.UUID, ...]:
        """Los ``platform_record_id`` de los registros del sujeto, en ``transaction``: los tramos
        presentes del episodio o el registro de anclaje (los que lee el detalle, sin tope)."""
        if subject["subject_kind"] == SubjectKind.FINDING.value:
            found = (await transaction.execute(_EPISODE, _place(subject))).first()
            if found is not None and found.segment_record_ids:
                return tuple(_uuid(i) for i in found.segment_record_ids)
        return (_uuid(subject["anchor_record_id"]),)

    async def classifications(
        self, context: ScopeContext, finding_state_id: uuid.UUID
    ) -> ClassificationHistory:
        """El historial completo de clasificaciones del sujeto, desde la proyección, con la
        resolución de la cola si el sujeto es una detección (en la misma transacción)."""
        authorized, subject = await self._authorized(context, finding_state_id)
        if subject["zone_gate_status_at_event"] != GateStatus.APPROVED.value:
            raise ResourceNotFound()  # BR-LAZ-12, como la bandeja: sin acuerdo no hay dato
        place = _place(subject)
        resolutions: Sequence[Any] = ()
        async with self._database.transaction(authorized) as transaction:
            rows = (await transaction.execute(_CLASSIFICATIONS, place)).all()
            if subject["subject_kind"] == SubjectKind.DETECTION.value:
                resolutions = (await transaction.execute(_REVIEW_RESOLUTIONS, place)).all()
        return classification_history(subject, _mappings(rows), _mappings(resolutions))

    async def visible_subject(
        self, context: ScopeContext, finding_state_id: uuid.UUID
    ) -> tuple[ScopeContext, Mapping[str, Any]]:
        """Los pasos 1 y 2 del detalle, para otra lectura del mismo hallazgo (la ficha de vida,
        TASK-585): alcance con ``findings.read`` sobre su zona y compuerta de uso aprobada en el
        instante del hecho (``ResourceNotFound`` o ``FindingGateUnavailable``, como el detalle).
        Devuelve el contexto autorizado y la fila de ``loop.finding_state``."""
        authorized, subject = await self._authorized(context, finding_state_id)
        await self._gate(
            authorized, _uuid(subject["zone_id"]), _instant(subject["occurred_at_exact"])
        )
        return authorized, subject

    # --- pasos -----------------------------------------------------------------------------------

    async def _authorized(
        self, context: ScopeContext, finding_state_id: uuid.UUID
    ) -> tuple[ScopeContext, Mapping[str, Any]]:
        """La fila de la organización y ``findings.read`` sobre **su zona** (BR-LAZ-01)."""
        if not isinstance(context, ScopeContext) or type(finding_state_id) is not uuid.UUID:
            raise ResourceNotFound()
        rows = await self._database.read(
            context,
            _SUBJECT,
            {
                "organization_id": context.organization_id,
                "finding_state_id": finding_state_id,
                "now": self._clock.now(),
            },
        )
        if not rows:
            raise ResourceNotFound()
        subject: Mapping[str, Any] = dict(rows[0]._mapping)
        resource = Resource(
            _uuid(subject["organization_id"]),
            SUBJECT_RESOURCE_KIND,
            _uuid(subject["finding_state_id"]),
            plant_id=_uuid(subject["plant_id"]),
            zone_id=_uuid(subject["zone_id"]),
        )
        authorized = await self._authorizer.authorize(context, _READ, resource)
        return authorized, subject

    async def _gate(self, context: ScopeContext, zone_id: uuid.UUID, at: datetime) -> GateInterval:
        """Llamada 1 a U-03. Sin respuesta, fallo cerrado; sin acuerdo en el instante, no existe."""
        try:
            gate = await self._gates.state_at(context, zone_id, GateKind.USAGE, at)
        except Exception:
            _log.exception("compuerta no legible en el detalle")
            raise FindingGateUnavailable() from None
        if gate is not None and (gate.zone_id != zone_id or gate.gate is not GateKind.USAGE):
            _log.warning("la compuerta devuelta no es la de uso de la zona del hallazgo")
            raise FindingGateUnavailable()
        if gate is None or gate.status is not GateStatus.APPROVED:
            raise ResourceNotFound()
        return gate

    async def _projection(
        self, context: ScopeContext, subject: Mapping[str, Any]
    ) -> tuple[
        Mapping[str, Any] | None,
        list[Mapping[str, Any]],
        list[Mapping[str, Any]],
        list[Mapping[str, Any]],
        tuple[Mapping[str, Any] | None, Mapping[str, Any] | None],
    ]:
        place = _place(subject)
        async with self._database.transaction(context) as transaction:
            episode = None
            item = resolution = None
            if subject["subject_kind"] == SubjectKind.DETECTION.value:
                item = (await transaction.execute(_REVIEW_ITEM, place)).first()
                # La última, como el historial: la transición solo admite una.
                resolution = next(
                    reversed((await transaction.execute(_REVIEW_RESOLUTIONS, place)).all()), None
                )
            if subject["subject_kind"] == SubjectKind.FINDING.value:
                found = (await transaction.execute(_EPISODE, place)).first()
                episode = None if found is None else found._mapping
            classifications = (await transaction.execute(_CLASSIFICATIONS, place)).all()
            actions = (await transaction.execute(_ACTIONS, place)).all()
            analyses = (await transaction.execute(_ANALYSES, place)).all()
        return (
            episode,
            _mappings(classifications),
            _mappings(actions),
            _mappings(analyses),
            (
                None if item is None else item._mapping,
                None if resolution is None else resolution._mapping,
            ),
        )

    async def _records(
        self,
        context: ScopeContext,
        subject: Mapping[str, Any],
        episode: Mapping[str, Any] | None,
    ) -> tuple[tuple[LedgerRecordView, ...], bool]:
        """Cada tramo presente por ``LectorExpediente.get``: una entrada de auditoría por tramo."""
        identifiers: list[uuid.UUID] = (
            [_uuid(i) for i in episode["segment_record_ids"]]
            if episode is not None and episode["segment_record_ids"]
            else [_uuid(subject["anchor_record_id"])]
        )
        records: list[LedgerRecordView] = []
        for record_id in identifiers[:MAX_DETAIL_RECORDS]:
            record = await self._reader.get(context, record_id)
            if record is None:
                # El expediente manda: un tramo que el alcance no ve no se inventa.
                raise ResourceNotFound()
            records.append(record)
        return tuple(records), len(identifiers) > MAX_DETAIL_RECORDS

    async def _read_urls(
        self, context: ScopeContext, records: Sequence[LedgerRecordView]
    ) -> tuple[dict[uuid.UUID, str], bool]:
        """La URL de cada clip; sin almacén, la referencia y el aviso (nunca oculta el hallazgo)."""
        urls: dict[uuid.UUID, str] = {}
        tried: set[uuid.UUID] = set()
        unavailable = False
        for evidence_id in (e.evidence_id for r in records for e in r.evidences):
            if evidence_id in tried:
                continue
            tried.add(evidence_id)
            try:
                grant = await self._evidence.url_lectura(context, evidence_id)
            except (EvidenceNotFound, EvidenceUnreadable):
                # Solo este clip queda sin URL; los demás se siguen pidiendo (BR-LAZ-08).
                unavailable = True
                continue
            except Exception:
                # Almacén o base caídos: no se insiste con el resto de los clips.
                _log.exception("URL de evidencia no disponible")
                unavailable = True
                break
            urls[evidence_id] = grant.url
        return urls, unavailable

    async def _standard(
        self, context: ScopeContext, subject: Mapping[str, Any]
    ) -> DeclaredStandardVersion | None:
        """Llamada 2 a U-03: la versión citada, con su texto; si no, degradado."""
        zone_id = _uuid(subject["zone_id"])
        standard_id = _uuid(subject["standard_id"])
        version = int(subject["standard_version"])
        try:
            declared = await self._catalog.standard_version(context, zone_id, standard_id, version)
        except Exception:
            _log.exception("texto del estándar no disponible")
            return None
        if (
            declared.zone_id != zone_id
            or declared.standard_id != standard_id
            or declared.version != version
            or not declared.declared_text
        ):
            return None
        return declared

    async def _nodes(self, context: ScopeContext, zone_id: uuid.UUID) -> Sequence[ZoneNode] | None:
        """Llamada 3 a U-03: el estado de los nodos de la zona; si no, degradado."""
        try:
            return tuple(await self._fleet.nodes_by_zone(context, zone_id))
        except Exception:
            _log.exception("estado del nodo no disponible")
            return None

    async def _coverage_reads(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        at: datetime,
        episode: Mapping[str, Any] | None,
    ) -> tuple[CoverageStatus | None, bool | None]:
        """Las dos lecturas de U-02 del detalle, **a la vez y bajo un solo tope**: la cobertura
        del instante (``_coverage_at``) y si la zona se perdió al cierre del episodio
        (``_closes_unobservable``, A-153).

        Con tope: el formulario de clasificar no espera a la cobertura (O-79). Cada sentencia la
        corta el servidor a los ``COVERAGE_STATEMENT_TIMEOUT``; las dos juntas, incluida la espera
        de una conexión, ``COVERAGE_BUDGET_SECONDS``. Lo que no llegue a tiempo es ``None``, y lo
        que sí llegó se usa."""
        instant = asyncio.ensure_future(self._coverage_at(context, zone_id, at))
        close = asyncio.ensure_future(self._closes_unobservable(context, zone_id, episode))
        done, pending = await asyncio.wait((instant, close), timeout=COVERAGE_BUDGET_SECONDS)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
            _log.warning("cobertura del detalle fuera de su tope")
        return (
            instant.result() if instant in done else None,
            close.result() if close in done else None,
        )

    async def _coverage_at(
        self, context: ScopeContext, zone_id: uuid.UUID, at: datetime
    ) -> CoverageStatus | None:
        """``CoveragePort.estado_en`` (U-02); sin ella, la zona nunca se presenta como observada.
        La transacción es solo de la cobertura."""
        try:
            return await self._coverage.estado_en(
                context, zone_id, at, statement_timeout=COVERAGE_STATEMENT_TIMEOUT
            )
        except Exception:
            _log.exception("cobertura del instante no disponible")
            return None

    async def _closes_unobservable(
        self, context: ScopeContext, zone_id: uuid.UUID, episode: Mapping[str, Any] | None
    ) -> bool | None:
        """¿La zona se perdió en la espera o justo al cierre del episodio (A-153)?

        Una lectura de la línea de tiempo de U-02 que cubre la ventana de
        ``closes_unobservable`` (``[ended_at - espera, ended_at + CLOSE_TOLERANCE]``) con
        ``CLOSE_TOLERANCE`` de margen antes, para ver el tramo observable que termina en su
        borde, y hasta ahora como mucho; ``None`` sin episodio, si el último tramo sigue o si la
        cobertura no responde."""
        if episode is None or bool(episode["continues_open"]) or _fresh_in_zone(episode):
            return None
        ended_at = _instant(episode["ended_at"])
        wait = episode.get("closing_wait_ms")
        closing_wait_ms = None if wait is None else int(wait)
        before = max((closing_wait_ms or 0) * _MILLISECOND, CLOSE_TOLERANCE) + CLOSE_TOLERANCE
        # U-02 exige marcas al milisegundo.
        start = _floor_ms(ended_at - before)
        end = _floor_ms(min(ended_at + CLOSE_TOLERANCE + _MILLISECOND, self._clock.now()))
        if end <= start:
            return None
        try:
            timeline = await self._coverage.linea_de_tiempo(
                context,
                zone_id,
                CoveragePeriod(start=start, end=end),
                statement_timeout=COVERAGE_STATEMENT_TIMEOUT,
            )
        except Exception:
            _log.exception("cobertura del cierre no disponible")
            return None
        return closes_unobservable(
            ended_at, coverage_losses(timeline.intervals), closing_wait_ms=closing_wait_ms
        )


def _floor_ms(moment: datetime) -> datetime:
    return moment - timedelta(microseconds=moment.microsecond % 1000)


def _facts(record: LedgerRecordView) -> RecordFacts:
    document = record.document()
    return RecordFacts(
        record_id=record.record_id,
        record_type=record.record_type,
        document=document if isinstance(document, Mapping) else {},
        received_at=record.received_at,
    )


def _place(subject: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "organization_id": _uuid(subject["organization_id"]),
        "plant_id": _uuid(subject["plant_id"]),
        "zone_id": _uuid(subject["zone_id"]),
        "subject_id": _uuid(subject["subject_id"]),
    }
