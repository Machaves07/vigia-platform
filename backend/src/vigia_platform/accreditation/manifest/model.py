"""``ExportManifest`` y sus piezas (LC-LAZ-24; DE §3.2 con las notas U04-H-03 y H-08; BR-LAZ-88 a
99; NFR Requirements, nota de BR-LAZ-90).

Lo que un tercero lee primero y la razón por la que **nada falta en silencio**:

- una sola organización y una sola planta (BR-LAZ-88);
- los **conteos por estado** de todos los hallazgos del periodo (abiertos, cerrados, incerrables,
  descartados, suspendidos y con evidencia marcada; BR-LAZ-89 y 94);
- cada artefacto con su hash y su tamaño, y las entradas **declaradas ausentes** con su motivo
  (el documento portátil y el verificador hasta TASK-319 y TASK-346): nunca se omiten;
- ``package_form`` y, en la forma sin clips, el aviso fijo y la lista de clips con hash, duración
  y zona (nota de BR-LAZ-90);
- puntos de control y claves públicas vigentes y retiradas (BR-LAZ-91, BR-NUC-55);
- el resumen de cobertura **con sus huecos** y el aviso fijo «no se observó» (BR-LAZ-93);
- los estándares citados con su texto y su hash (BR-LAZ-95), los acuerdos por zona con firmantes
  y sustituciones (BR-LAZ-96), los tramos de acta no vigente (BR-LAZ-97), los clips frente a los
  adjuntos declarados (BR-LAZ-98) y las zonas unipersonales con marcas agregadas (BR-LAZ-99);
- cada adjunto que el expediente declara **no recuperable** (DR-LAZ-04, runbook 7.3, paso 4;
  VIG-274): ``available = false``, sin ruta ni bytes, con su hash, la fecha de la comprobación y
  el registro que lo declara (versión 2 del manifiesto);
- cada foto difuminada de los hallazgos, con su hash, y cada tramo que no la lleva, con su motivo
  (versión 3, entrega 7, 7C).

**Textos fijos**: toda frase del manifiesto que no es dato de otra unidad sale de
``FIXED_TEXTS_ES``, una lista **cerrada**. Ninguna afirma que no ocurrió nada: dicen qué se
observó y qué no. Las pruebas comparan por **igualdad** contra esta lista, nunca por subcadena
(VIG-194).

Módulo puro: sin FastAPI, sin SQLAlchemy, sin E/S y sin hora del sistema.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

__all__ = [
    "ABSENT_KINDS",
    "AGGREGATION_NOTICE_ES",
    "ANONYMIZATION_STATEMENT_ES",
    "ASSIGNMENT_HISTORY_UNAVAILABLE_ES",
    "ATTACHMENT_UNRECOVERABLE_ES",
    "COVERAGE_NOTICE_ES",
    "DOCUMENT_ABSENT_ES",
    "EVIDENCE_FLAGGED_NOTICE_ES",
    "FIXED_TEXTS_ES",
    "INTERIM_CONTROL_NOTICE_ES",
    "MANIFEST_VERSION",
    "NOT_ELAPSED_CAUSE",
    "PHOTOS_NOTICE_ES",
    "PHOTO_ABSENT_REASONS_ES",
    "REGRESSION_NOTICE_ES",
    "REVOCATION_NOTICE_ES",
    "VERIFIER_ABSENT_ES",
    "VERIFIER_VERSION_ABSENT",
    "WITHOUT_AGREEMENT_NOTICE_ES",
    "WITHOUT_CLIPS_NOTICE_ES",
    "WITH_CLIPS_NOTICE_ES",
    "AbsentEntry",
    "ActorSnapshot",
    "AgreementEntry",
    "AgreementSignatoryEntry",
    "ArtifactEntry",
    "AssignmentEntry",
    "CheckpointEntry",
    "CoverageZoneSummary",
    "DeclaredAttachment",
    "DeclaredClip",
    "DeclaredPhoto",
    "ExportManifest",
    "FindingSummary",
    "GateIntervalEntry",
    "ManifestInputs",
    "OrganizationRef",
    "PlantRef",
    "RegressionPeriod",
    "RevokedGate",
    "StandardCited",
    "StateCounts",
    "UnrecoverableDeclaration",
    "UsageApprovalEntry",
    "ZoneEntry",
]

MANIFEST_VERSION: Final = 4
"""4 desde la entrega 7 (7D): ``usage_basis`` de cada intervalo de uso, las aprobaciones sin acuerdo
y los abiertos con control temporal (A-143, A-144).
3 desde la entrega 7 (7C): ``photos``, las fotos difuminadas de los hallazgos.
2 desde VIG-274: cada adjunto declara ``available`` y, si no lo está, su declaración
``unrecoverable`` con ``path`` nulo (DR-LAZ-04). El verificador lee también las anteriores."""

VERIFIER_VERSION_ABSENT: Final = "absent"
"""``verifier_version`` mientras el paquete no lleva el verificador (TASK-346 lo rellena)."""

NOT_ELAPSED_CAUSE: Final = "period_not_elapsed"
"""Causa del tramo final de un periodo que termina después de ``generated_at``: ese tiempo aún
no había pasado y por tanto **no se observó** (nunca se presenta como observado)."""

ABSENT_KINDS: Final = ("document", "verifier")
"""Entradas que el paquete puede declarar ausentes (nunca se omiten en silencio)."""

# --- Textos fijos (lista cerrada) ---------------------------------------------------------------

COVERAGE_NOTICE_ES: Final = (
    "Los tramos no observables o degradados de la línea de tiempo son tiempo en que Vigía no "
    "observó la zona, o la observó con limitaciones. De esos tramos el paquete solo afirma que no "
    "se observó: no dice qué pasó en ellos."
)
"""BR-LAZ-93: «no se observó», nunca «no ocurrió»."""

ANONYMIZATION_STATEMENT_ES: Final = (
    "Los artefactos de tipo clip son clips difuminados por el nodo, con la marca de anonimización "
    "comprobada por la plataforma al recibirlos. Los de tipo attachment son adjuntos subidos por "
    "personas bajo una declaración firmada de que no muestran a nadie identificable; la "
    "plataforma no puede verificar esa declaración."
)
"""BR-LAZ-98: distingue el clip verificado del adjunto declarado (P6)."""

WITHOUT_CLIPS_NOTICE_ES: Final = (
    "Este paquete es de la forma sin clips: cada clip se lista con su hash, su duración y su zona, "
    "pero sus bytes no van incluidos. Para recibirlos, pida una exportación con clips del mismo "
    "alcance."
)
"""Nota de BR-LAZ-90: el aviso fijo de la forma sin clips."""

WITH_CLIPS_NOTICE_ES: Final = (
    "Este paquete es de la forma con clips: incluye los bytes de cada clip listado, con su hash."
)

EVIDENCE_FLAGGED_NOTICE_ES: Final = (
    "Los hallazgos marcados con evidence_flagged tienen algún clip cuya verificación diferida de "
    "la marca de anonimización falló. Siguen en el expediente y van en el paquete con su marca: "
    "no se omiten."
)
"""BR-LAZ-94."""

REGRESSION_NOTICE_ES: Final = (
    "Los tramos con acta de walk-test no vigente se declaran por zona con su causa. La zona siguió "
    "en modo productivo: la anotación informa, no descalifica."
)
"""BR-LAZ-97."""

AGGREGATION_NOTICE_ES: Final = (
    "En las zonas de ocupación unipersonal, las marcas de tiempo de los hallazgos se presentan "
    "agregadas al inicio de su ventana para no señalar a una persona; esos registros se listan "
    "por su hash, sin su contenido. El expediente y su cadena de hashes conservan la marca exacta."
)
"""BR-LAZ-99: presente solo si alguna zona es unipersonal."""

REVOCATION_NOTICE_ES: Final = (
    "Alguna zona del paquete tuvo la compuerta de uso revocada durante el periodo. La zona se "
    "exporta con esta advertencia y nunca se omite; cada revocación figura con su fecha y con el "
    "motivo que declaró la gobernanza."
)
"""BR-LAZ-96: presente solo si alguna zona tuvo una revocación en el periodo."""

DOCUMENT_ABSENT_ES: Final = (
    "El documento portátil legible todavía no se genera en esta versión de la plataforma: la "
    "entrada se declara ausente."
)
VERIFIER_ABSENT_ES: Final = (
    "El verificador de cadena todavía no viaja dentro del paquete en esta versión de la "
    "plataforma: la entrada se declara ausente."
)
ASSIGNMENT_HISTORY_UNAVAILABLE_ES: Final = (
    "La historia de asignación de nodos de la zona no estaba disponible al componer el paquete: "
    "se declara ausente."
)
ATTACHMENT_UNRECOVERABLE_ES: Final = (
    "Este adjunto de cierre se perdió del depósito sin una versión anterior que restaurar: consta "
    "como no recuperable con su hash y la fecha en que se comprobó, y el paquete no lleva sus "
    "bytes. El hallazgo y su cierre no se alteran: el cierre sigue siendo válido con su "
    "descripción estructurada."
)
"""Runbook 7.3, paso 4 (DR-LAZ-04, VIG-274): en cada adjunto declarado no recuperable."""

WITHOUT_AGREEMENT_NOTICE_ES: Final = (
    "Sin acuerdo firmado: en los intervalos de uso con usage_basis distinto de agreement, la zona "
    "estuvo activa sin un acuerdo de uso firmado con el COPASST. Con without_agreement, una "
    "persona lo aprobó y consta quién, por qué y cuándo. Con unrecorded, no consta ninguna."
)
"""A-144, punto 3: cuando algún intervalo del periodo no tiene acuerdo."""

INTERIM_CONTROL_NOTICE_ES: Final = (
    "Un control temporal dice qué protege a las personas mientras llega la solución definitiva. No "
    "cierra el hallazgo ni cambia la fecha de su acción: los que lo tienen se cuentan dentro de "
    "los abiertos y de los vencidos."
)
"""A-143, punto 6: en todo paquete que lleve alguno."""

PHOTOS_NOTICE_ES: Final = (
    "Los artefactos de tipo photo son las fotos de los hallazgos, difuminadas por el nodo antes de "
    "enviarlas. La plataforma las guarda fuera de la cadena del expediente: las ata al paquete el "
    "SHA-256 que lista este manifiesto firmado. Cada tramo lleva aquí sus fotos, o el motivo "
    "por el que falta cada una hasta la última que se recibió. Si faltan fotos después de esa "
    "última, el paquete no puede saberlo. Que falte una foto no dice qué pasó."
)
"""Entrega 7, 7C: qué prueba una foto del paquete y qué no."""

PHOTO_ABSENT_REASONS_ES: Final[Mapping[str, str]] = {
    "not_available": (
        "No había ninguna foto de este tramo al componer el paquete: no se recibió, o venció y se "
        "borró."
    ),
    "missing": (
        "Esta foto, anterior a otras que sí constan, no estaba al componer el paquete: no se "
        "recibió, o venció y se borró."
    ),
    "expired": "La foto había vencido al componer el paquete.",
    "not_captured": "El nodo declaró esta foto sin imagen.",
    "blur_not_approved": (
        "La foto se difuminó con una versión que no está aprobada para salir de la plataforma: no "
        "se incluye."
    ),
}
"""Por qué un tramo, o una de sus fotos, no lleva imagen (lista cerrada)."""

FIXED_TEXTS_ES: Final = (
    COVERAGE_NOTICE_ES,
    ANONYMIZATION_STATEMENT_ES,
    WITHOUT_CLIPS_NOTICE_ES,
    WITH_CLIPS_NOTICE_ES,
    EVIDENCE_FLAGGED_NOTICE_ES,
    REGRESSION_NOTICE_ES,
    AGGREGATION_NOTICE_ES,
    REVOCATION_NOTICE_ES,
    DOCUMENT_ABSENT_ES,
    VERIFIER_ABSENT_ES,
    ASSIGNMENT_HISTORY_UNAVAILABLE_ES,
    ATTACHMENT_UNRECOVERABLE_ES,
    WITHOUT_AGREEMENT_NOTICE_ES,
    INTERIM_CONTROL_NOTICE_ES,
    PHOTOS_NOTICE_ES,
    *PHOTO_ABSENT_REASONS_ES.values(),
)
"""Lista **cerrada** de las frases que el manifiesto escribe por su cuenta."""


# --- Piezas -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationRef:
    organization_id: uuid.UUID
    code: str
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PlantRef:
    plant_id: uuid.UUID
    code: str
    name: str
    country: str
    timezone: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ActorSnapshot:
    """``generated_by``: la instantánea de quien pidió la exportación."""

    user_id: str
    display_name: str | None
    role_in_use: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class GateIntervalEntry:
    """Un intervalo de ``gate_history`` (montaje o uso) que se solapa con el periodo."""

    gate: str
    status: str
    effective_from: datetime
    effective_until: datetime | None
    decided_by: uuid.UUID
    reason_es: str | None
    record_id: uuid.UUID | None
    usage_basis: str | None = None
    """En un intervalo de uso aprobado, qué lo respalda: ``agreement``, ``without_agreement`` o
    ``unrecorded``; ``None`` en los demás (A-144)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageApprovalEntry:
    """Una aprobación del uso sin acuerdo firmado: quién, por qué y cuándo (A-144, punto 3)."""

    approval_id: uuid.UUID
    record_id: uuid.UUID
    reason_es: str
    approved_by: uuid.UUID
    approved_at: datetime
    commissioning_record_id: uuid.UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class AgreementSignatoryEntry:
    role: str
    user_id: uuid.UUID
    confirmed_at: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class AgreementEntry:
    """La vigencia de un acuerdo de uso en el periodo (BR-LAZ-96)."""

    agreement_id: uuid.UUID
    record_id: uuid.UUID
    status: str
    approved_at: datetime
    approved_by: uuid.UUID
    state_in_period: str
    """``current``, ``superseded`` o ``revoked``."""
    since: datetime
    """Desde cuándo está en ese estado (la aprobación si ``current``)."""
    replaces_agreement_id: uuid.UUID | None
    signatories: tuple[AgreementSignatoryEntry, ...]
    document_sha256: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssignmentEntry:
    """Una asignación de nodo de ``assignment_history``."""

    node_id: uuid.UUID | None
    assigned_at: datetime
    unassigned_at: datetime | None
    replaces_node_id: uuid.UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneEntry:
    zone_id: uuid.UUID
    code: str
    name: str
    gate_intervals: tuple[GateIntervalEntry, ...]
    agreements: tuple[AgreementEntry, ...]
    approvals_without_agreement: tuple[UsageApprovalEntry, ...] = field(default=(), kw_only=True)
    node_assignments: tuple[AssignmentEntry, ...] | None
    """``None`` si la historia no estaba disponible: se declara ausente con su motivo."""
    single_occupancy: bool
    aggregation_window_minutes: int


@dataclass(frozen=True, slots=True, kw_only=True)
class CoverageZoneSummary:
    """El resumen de la línea de tiempo de una zona: suma exactamente la duración del periodo."""

    zone_id: uuid.UUID
    observable_ms: int
    degraded_ms: int
    not_observable_ms: int
    no_communication_ms: int
    never_reported_ms: int
    zone_not_active_ms: int
    not_elapsed_ms: int
    interval_count: int

    @property
    def total_ms(self) -> int:
        return (
            self.observable_ms
            + self.degraded_ms
            + self.not_observable_ms
            + self.no_communication_ms
            + self.never_reported_ms
            + self.zone_not_active_ms
            + self.not_elapsed_ms
        )

    @property
    def unobserved_ms(self) -> int:
        """Lo que no se observó plenamente: todo menos ``observable``."""
        return self.total_ms - self.observable_ms


@dataclass(frozen=True, slots=True, kw_only=True)
class RegressionPeriod:
    """Un tramo con acta de walk-test no vigente (BR-LAZ-97), recortado al periodo."""

    zone_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime | None
    cause: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RevokedGate:
    """Una revocación de la compuerta de uso que se solapa con el periodo (BR-LAZ-96)."""

    zone_id: uuid.UUID
    since: datetime
    until: datetime | None
    reason_es: str | None
    record_id: uuid.UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class StandardCited:
    """La versión de un estándar con la que se evaluó algún hallazgo (BR-LAZ-95)."""

    zone_id: uuid.UUID
    standard_id: uuid.UUID
    version: int
    title_es: str
    declared_text: str
    declared_text_sha256: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DeclaredClip:
    """Un clip difuminado por el nodo (BR-LAZ-98): con sus bytes o solo declarado."""

    evidence_id: uuid.UUID
    clip_id: uuid.UUID
    zone_id: uuid.UUID
    subject_id: uuid.UUID
    record_id: uuid.UUID
    sha256: str
    size_bytes: int
    duration_ms: int | None
    media_kind: str
    path: str | None
    """La ruta dentro del paquete en la forma con clips; ``None`` en la forma sin clips."""


@dataclass(frozen=True, slots=True, kw_only=True)
class UnrecoverableDeclaration:
    """El registro ``closure_attachment_unrecoverable`` de un adjunto (DR-LAZ-04, VIG-274)."""

    record_id: uuid.UUID
    declaration_id: uuid.UUID
    detected_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class DeclaredAttachment:
    """Un adjunto de cierre subido por una persona bajo declaración firmada (BR-LAZ-98).

    Si el expediente lo declara no recuperable (runbook 7.3, paso 4), ``unrecoverable`` lleva esa
    declaración y ``path`` es ``None``: el paquete no lleva sus bytes y lo dice, con su hash y su
    fecha, en vez de fallar o de omitirlo."""

    attachment_id: uuid.UUID
    subject_id: uuid.UUID
    zone_id: uuid.UUID
    sha256: str
    size_bytes: int
    content_type: str
    path: str | None
    unrecoverable: UnrecoverableDeclaration | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DeclaredPhoto:
    """Una foto difuminada de un tramo del hallazgo, con sus bytes en ``path``, o el motivo por el
    que no va. Sin horas ni identificador propio: en una zona unipersonal dirían cuándo fue. El
    ``record_id`` sí lleva la hora a la que llegó el registro, igual que en ``findings/``."""

    record_id: uuid.UUID
    subject_id: uuid.UUID
    zone_id: uuid.UUID
    photo_index: int | None
    """Su lugar en el tramo; ``None`` si el tramo no tiene ninguna."""
    photo_role: str | None
    path: str | None
    sha256: str | None = None
    size_bytes: int | None = None
    blur_params_version: str | None = None
    absent_reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class FindingSummary:
    """Lo que el manifiesto cuenta de cada hallazgo del paquete."""

    subject_id: uuid.UUID
    zone_id: uuid.UUID
    lifecycle_state: str
    evidence_flagged: bool
    interim_control: bool = False
    """Su acción vigente tiene un control temporal; sigue abierto o vencido igual (A-143)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactEntry:
    path: str
    kind: str
    sha256: str
    size_bytes: int
    volume: int


@dataclass(frozen=True, slots=True, kw_only=True)
class AbsentEntry:
    """Una entrada que el paquete debería llevar y no lleva todavía, con su motivo."""

    kind: str
    reason_es: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckpointEntry:
    """Un punto de control de U-02 tomado antes de componer (BR-LAZ-91)."""

    kind: str
    plant_id: uuid.UUID | None
    entry_id: uuid.UUID
    sequence: int
    entry_hash: str
    content: Mapping[str, Any]


@dataclass(frozen=True, slots=True, kw_only=True)
class StateCounts:
    """Conteos por estado de todos los hallazgos del periodo (BR-LAZ-89)."""

    finding_count: int
    open_finding_count: int
    closed_finding_count: int
    unclosable_count: int
    discarded_count: int
    suspended_count: int
    evidence_flagged_count: int
    open_with_interim_control_count: int
    """De ``open_finding_count``, los que tienen un control temporal: nunca se suman aparte."""
    overdue_with_interim_control_count: int
    """De los vencidos, los que tienen un control temporal."""
    by_state: Mapping[str, int]


@dataclass(frozen=True, slots=True, kw_only=True)
class ManifestInputs:
    """Todo lo que ``build_manifest`` necesita; nada sale de la hora del sistema."""

    export_id: uuid.UUID
    package_form: str
    organization: OrganizationRef
    plant: PlantRef
    period_from: datetime
    period_to: datetime
    generated_at: datetime
    generated_by: ActorSnapshot
    zones: tuple[ZoneEntry, ...]
    findings: tuple[FindingSummary, ...]
    coverage: tuple[CoverageZoneSummary, ...]
    regression_periods: tuple[RegressionPeriod, ...]
    revoked_gates: tuple[RevokedGate, ...]
    standards_cited: tuple[StandardCited, ...]
    clips: tuple[DeclaredClip, ...]
    attachments: tuple[DeclaredAttachment, ...]
    artifacts: tuple[ArtifactEntry, ...]
    absent: tuple[AbsentEntry, ...]
    checkpoints: tuple[CheckpointEntry, ...]
    checkpoint_public_keys: tuple[Mapping[str, str], ...]
    photos: tuple[DeclaredPhoto, ...] = ()
    verifier_version: str = VERIFIER_VERSION_ABSENT


@dataclass(frozen=True, slots=True, kw_only=True)
class ExportManifest:
    """El manifiesto compuesto (DE §3.2); ``to_json`` da su forma canónica."""

    export_id: uuid.UUID
    package_form: str
    package_form_notice_es: str
    organization: OrganizationRef
    plant: PlantRef
    period_from: datetime
    period_to: datetime
    generated_at: datetime
    generated_by: ActorSnapshot
    counts: StateCounts
    zones: tuple[ZoneEntry, ...]
    coverage_summary: tuple[CoverageZoneSummary, ...]
    regression_periods: tuple[RegressionPeriod, ...]
    revoked_gates: tuple[RevokedGate, ...]
    standards_cited: tuple[StandardCited, ...]
    clips: tuple[DeclaredClip, ...]
    attachments: tuple[DeclaredAttachment, ...]
    aggregated_zone_ids: tuple[uuid.UUID, ...]
    artifacts: tuple[ArtifactEntry, ...]
    absent: tuple[AbsentEntry, ...]
    checkpoints: tuple[CheckpointEntry, ...]
    checkpoint_public_keys: tuple[Mapping[str, str], ...]
    photos: tuple[DeclaredPhoto, ...]
    verifier_version: str
    coverage_notice_es: str = COVERAGE_NOTICE_ES
    anonymization_statement_es: str = ANONYMIZATION_STATEMENT_ES
    evidence_flagged_notice_es: str = EVIDENCE_FLAGGED_NOTICE_ES
    regression_notice_es: str = REGRESSION_NOTICE_ES
    photos_notice_es: str = PHOTOS_NOTICE_ES
    without_agreement_notice_es: str | None = None
    interim_control_notice_es: str | None = None
    aggregation_notice_es: str | None = None
    revocation_notice_es: str | None = None
