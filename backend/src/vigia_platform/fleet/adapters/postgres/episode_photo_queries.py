"""Lectura y purga de ``fleet.episode_photo`` sobre PostgreSQL (TASK-573; A-112; QF5 y QF10).

Todas las sentencias nombran explícita la organización de la transacción (defensa en profundidad,
NFR-GOB-30: sin RLS, como superusuario, siguen sin tocar otra organización) y reciben el instante
del ``Clock`` inyectado (``:now``); ninguna lee la hora de la base.

**Foto retirada.** Una foto deja de existir para la lectura (y la purga la borra) si su zona tiene
una compuerta de **uso** ``approved`` que ya empezó (``effective_from <= now``) y que seguía vigente
cuando la foto llegó o después (``effective_until`` nulo o posterior a ``received_at``): la zona
pasó a ``productive`` con la foto ya guardada (BR-GOB-30, A-112 punto 5). Se mira la historia
(``catalog.gate_state_history``, la verdad de BR-GOB-20), no la proyección: una aprobación revocada
antes de la purga no devuelve a la vista las fotos que ya habían quedado retiradas. Una foto que
llega después de una revocación es de la nueva puesta en marcha y se ve.

**Vencida**: en ``commissioning``, ``expires_at <= now``: a 1 ms de ``expires_at`` la foto sigue; en
``expires_at`` ni se sirve ni sobrevive a la purga. La del **hallazgo** no guarda fecha: la calcula
``photo_keeping`` con el estado de su caso (R-3, A-148), y sin fecha nunca vence.

**Modo** (A-128, TASK-588). La tabla guarda también la foto del hallazgo (``zone_mode =
productive``). La lectura de la instaladora (cursor, listado e imagen de SCR-06) y la retirada por
paso a ``productive`` llevan el filtro explícito ``zone_mode = 'commissioning'``: una foto del
hallazgo no aparece nunca en SCR-06, ni aunque la zona vuelva a ``commissioning`` por una
regresión, y no se purga al aprobar la compuerta de uso. El vencimiento vale para los dos modos. La
lectura de la foto del hallazgo (TASK-589) es aparte: filas ``productive`` por ``record_id``
(índice ``episode_photo_record``, por organización, planta y ``record_id``), vivas según
``photo_keeping``.

- ``zone``: la zona en la organización del contexto, si la RLS la deja ver;
- ``zone_retired``: la compuerta de uso de la zona está aprobada **ahora** (el listado responde
  ``not_found`` entero);
- ``page`` y ``cursor``: el listado por clave, el más reciente primero por ``(started_at,
  photo_id)``, con ``from``/``to`` sobre ``started_at`` (el inicio del tramo: cuándo hubo el
  episodio). **Nunca** selecciona la columna ``image``; sí ``process_context`` (``gob_0046``,
  TASK-595), que se devuelve tal como se guardó;
- ``location`` y ``image``: la foto de la petición de imagen; ``image`` es la única sentencia que
  lee los bytes, y solo de una foto viva;
- ``purge_retired`` y ``purge_expired``: ``DELETE`` de a lo sumo ``limit`` filas, que devuelve solo
  las que borró, con su modo (una pasada repetida o solapada no cuenta dos veces);
- ``record_photos`` y ``finding_image`` (TASK-589): la foto del hallazgo. Solo filas
  ``productive`` vivas de la organización, la **planta** y la zona del hallazgo (el índice
  ``episode_photo_record`` empieza por ``(organization_id, plant_id)``) con el ``record_id`` del
  nodo **y** el mismo episodio y tramo de su registro. ``record_photos`` nunca selecciona la
  columna ``image``; ``finding_image`` exige además que el registro esté entre los del hallazgo
  (``ledger.ledger_record`` por su ``platform_record_id``, con el ``finding_id`` o el
  ``detection_id``, el episodio y el tramo de la foto en su contenido).
- ``record_sequence`` (TASK-621): las fotos de **un** registro del hallazgo (su
  ``platform_record_id``, que debe estar entre los del hallazgo) con sus bytes, por
  ``photo_index``, como mucho ``limit``; las mismas condiciones que ``finding_image``.

SQL sin valores en trazas ni registros (NFR-GOB-57); ``StoredImage`` no muestra sus bytes.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.fleet.adapters.postgres.photo_keeping import SHORTEST_DAYS, KeepRule, keeping
from vigia_platform.fleet.domain.episode_photo import ZoneMode
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction

__all__ = [
    "DeletedPhoto",
    "EpisodePhotoSummary",
    "ExportPhoto",
    "FindingPhoto",
    "FindingPhotoKey",
    "GonePhotos",
    "PhotoLocation",
    "PostgresEpisodePhotoQueries",
    "PurgedPhoto",
    "ScannedPhoto",
    "SequencePhoto",
    "StoredImage",
]

# La cuenta del plazo es una constante del módulo (``photo_keeping``): ningún dato entra por formato
# (NFR-NUC-19); las sentencias que la usan se componen aquí y ``text()`` recibe la constante.
_KEPT_NOW: Final = keeping("p", "CAST(:now AS timestamptz)")
_KEPT_AT: Final = keeping("p", "CAST(:at AS timestamptz)")

_ZONE: Final = text(
    "SELECT z.organization_id, z.plant_id, z.zone_id FROM identity.zone AS z"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id"
)
_ZONE_RETIRED: Final = text(
    "SELECT EXISTS (SELECT 1 FROM catalog.gate_state_history AS h"
    " WHERE h.organization_id = :organization_id AND h.zone_id = :zone_id"
    " AND h.gate = 'usage' AND h.status = 'approved'"
    " AND h.effective_from <= CAST(:now AS timestamptz)"
    " AND (h.effective_until IS NULL OR h.effective_until > CAST(:now AS timestamptz)))"
    " AS retired"
)
_CURSOR: Final = text(
    "SELECT p.started_at, p.photo_id FROM fleet.episode_photo AS p"
    " WHERE p.organization_id = :organization_id AND p.zone_id = :zone_id"
    " AND p.photo_id = :photo_id AND p.zone_mode = 'commissioning'"
    " AND p.expires_at > CAST(:now AS timestamptz)"
    " AND NOT EXISTS (SELECT 1 FROM catalog.gate_state_history AS h"
    " WHERE h.organization_id = p.organization_id AND h.zone_id = p.zone_id"
    " AND h.gate = 'usage' AND h.status = 'approved'"
    " AND h.effective_from <= CAST(:now AS timestamptz)"
    " AND (h.effective_until IS NULL OR h.effective_until > p.received_at))"
)
_PAGE: Final = text(
    "SELECT p.photo_id, p.organization_id, p.plant_id, p.zone_id, p.node_id, p.episode_id,"
    " p.segment_index, p.classified_as, p.family, p.standard_id, p.standard_version,"
    " p.max_confidence, p.started_at, p.ended_at, p.received_at, p.expires_at, p.camera_id,"
    " p.frame_at, p.width, p.height, p.size_bytes, p.blur_params_version, p.image_absent_reason,"
    " p.process_context"
    " FROM fleet.episode_photo AS p"
    " WHERE p.organization_id = :organization_id AND p.zone_id = :zone_id"
    " AND p.zone_mode = 'commissioning' AND p.expires_at > CAST(:now AS timestamptz)"
    " AND NOT EXISTS (SELECT 1 FROM catalog.gate_state_history AS h"
    " WHERE h.organization_id = p.organization_id AND h.zone_id = p.zone_id"
    " AND h.gate = 'usage' AND h.status = 'approved'"
    " AND h.effective_from <= CAST(:now AS timestamptz)"
    " AND (h.effective_until IS NULL OR h.effective_until > p.received_at))"
    " AND (CAST(:since AS timestamptz) IS NULL OR p.started_at >= CAST(:since AS timestamptz))"
    " AND (CAST(:until AS timestamptz) IS NULL OR p.started_at < CAST(:until AS timestamptz))"
    " AND (CAST(:after_started_at AS timestamptz) IS NULL"
    " OR (p.started_at, p.photo_id) < (CAST(:after_started_at AS timestamptz),"
    " CAST(:after_photo_id AS uuid)))"
    " ORDER BY p.started_at DESC, p.photo_id DESC LIMIT :limit"
)
_LOCATION: Final = text(
    "SELECT p.organization_id, p.plant_id, p.zone_id FROM fleet.episode_photo AS p"
    " WHERE p.organization_id = :organization_id AND p.photo_id = :photo_id"
)
_IMAGE: Final = text(
    "SELECT p.plant_id, p.zone_id, p.size_bytes, p.sha256, p.image FROM fleet.episode_photo AS p"
    " WHERE p.organization_id = :organization_id AND p.photo_id = :photo_id"
    " AND p.zone_mode = 'commissioning'"
    " AND p.expires_at > CAST(:now AS timestamptz)"
    " AND NOT EXISTS (SELECT 1 FROM catalog.gate_state_history AS h"
    " WHERE h.organization_id = p.organization_id AND h.zone_id = p.zone_id"
    " AND h.gate = 'usage' AND h.status = 'approved'"
    " AND h.effective_from <= CAST(:now AS timestamptz)"
    " AND (h.effective_until IS NULL OR h.effective_until > p.received_at))"
)
_PURGE_RETIRED: Final = text(
    "DELETE FROM fleet.episode_photo AS p WHERE p.organization_id = :organization_id"
    " AND p.photo_id IN (SELECT q.photo_id FROM fleet.episode_photo AS q"
    " WHERE q.organization_id = :organization_id"
    " AND q.zone_mode = 'commissioning'"
    " AND EXISTS (SELECT 1 FROM catalog.gate_state_history AS h"
    " WHERE h.organization_id = q.organization_id AND h.zone_id = q.zone_id"
    " AND h.gate = 'usage' AND h.status = 'approved'"
    " AND h.effective_from <= CAST(:now AS timestamptz)"
    " AND (h.effective_until IS NULL OR h.effective_until > q.received_at))"
    " ORDER BY q.photo_id LIMIT :limit)"
    " RETURNING p.photo_id, p.zone_mode"
)
_PURGE_EXPIRED: Final = text(
    "DELETE FROM fleet.episode_photo AS p WHERE p.organization_id = :organization_id"
    " AND p.photo_id IN (SELECT q.photo_id FROM fleet.episode_photo AS q"
    " WHERE q.organization_id = :organization_id AND q.zone_mode = 'commissioning'"
    " AND q.expires_at <= CAST(:now AS timestamptz)"
    " ORDER BY q.photo_id LIMIT :limit)"
    " AND p.zone_mode = 'commissioning' AND p.expires_at <= CAST(:now AS timestamptz)"
    " RETURNING p.photo_id, p.zone_mode"
)
_PURGE_REVERSAL: Final = text(
    "DELETE FROM fleet.episode_photo_reversal AS r WHERE r.organization_id = :organization_id"
    " AND r.photo_id IN (SELECT q.photo_id FROM fleet.episode_photo_reversal AS q"
    " WHERE q.organization_id = :organization_id"
    " AND q.frame_at <= ((CAST(:now AS timestamptz) AT TIME ZONE 'UTC') - interval '12 months')"
    " AT TIME ZONE 'UTC'"
    " ORDER BY q.photo_id LIMIT :limit)"
    " AND r.frame_at <= ((CAST(:now AS timestamptz) AT TIME ZONE 'UTC') - interval '12 months')"
    " AT TIME ZONE 'UTC'"
    " RETURNING r.photo_id"
)
"""Los trozos originales cifrados (``gob_0058``) con 12 meses desde ``frame_at``: los meses de
calendario de PostgreSQL, los mismos que cuenta la llave del mes, restados en UTC (como el mes de
la llave) y no en la zona de la sesión. Solo la fila de los trozos: la foto visible sigue su
propio plazo."""
_PLANTS: Final = text(
    "SELECT g.plant_id FROM identity.plant AS g WHERE g.organization_id = :organization_id"
    " ORDER BY g.plant_id"
)
_SCAN_FINDINGS_SQL: Final = (
    "SELECT p.photo_id, p.plant_id, p.received_at, k.kept_rule,"  # noqa: S608 - nombres del código
    " COALESCE(k.kept_until <= CAST(:now AS timestamptz), false) AS due"
    " FROM (SELECT q.* FROM fleet.episode_photo AS q"
    " WHERE q.organization_id = :organization_id AND q.plant_id = :plant_id"
    " AND q.zone_mode = 'productive'"
    f" AND q.received_at < CAST(:now AS timestamptz) - make_interval(days => {SHORTEST_DAYS})"
    " AND (CAST(:after_received_at AS timestamptz) IS NULL OR (q.received_at, q.photo_id)"
    " > (CAST(:after_received_at AS timestamptz), CAST(:after_photo_id AS uuid)))"
    " ORDER BY q.received_at, q.photo_id LIMIT :limit) AS p"
    f"{_KEPT_NOW}"
    " ORDER BY p.received_at, p.photo_id"
)
_SCAN_FINDINGS: Final = text(_SCAN_FINDINGS_SQL)
"""Un tramo de las fotos del hallazgo de una planta que ya pudieron cumplir el plazo más corto, por
recepción."""
_LOCK_PLANTS: Final = text(
    "SELECT c.plant_id FROM loop.loop_projection_checkpoint AS c"
    " WHERE c.organization_id = :organization_id AND c.state = 'healthy'"
    " AND c.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " ORDER BY c.plant_id FOR SHARE"
)
"""Todo lo que cambia un caso toma antes esta fila (``loop.projection.store``): mientras se borra no
cambia ninguno, y lo que estaba cambiando ya terminó. Una planta cuya proyección se está rehaciendo
o no cuadra con el expediente no sale: allí no se sabe el estado de los casos y no se borra nada."""
_DELETE_DUE_SQL: Final = (
    "DELETE FROM fleet.episode_photo AS d USING ("  # noqa: S608 - nombres del código
    " SELECT p.photo_id, p.plant_id, p.zone_id, k.case_id, k.kept_rule"
    " FROM fleet.episode_photo AS p"
    f"{_KEPT_NOW}"
    " WHERE p.organization_id = :organization_id AND p.zone_mode = 'productive'"
    " AND p.photo_id = ANY(CAST(:photo_ids AS uuid[]))"
    " AND p.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND k.kept_until <= CAST(:now AS timestamptz)) AS t"
    " WHERE d.organization_id = :organization_id AND d.photo_id = t.photo_id"
    " RETURNING t.photo_id, t.plant_id, t.zone_id, t.case_id, t.kept_rule"
)
_DELETE_DUE: Final = text(_DELETE_DUE_SQL)
"""La regla se vuelve a calcular con los casos quietos: solo lo que **ahora** ha vencido."""
GONE_ENTRIES: Final = 500
"""Constancias de borrado de un caso que se leen como mucho (una por lote de 50 fotos)."""
_GONE_SQL: Final = (
    "SELECT max(a.occurred_at) AS at, COALESCE(sum(a.result_count), 0) AS deleted,"  # noqa: S608 - nombres del código
    " (SELECT count(*) FROM fleet.episode_photo AS p"
    f"{_KEPT_NOW}"
    " WHERE p.organization_id = :organization_id AND p.plant_id = :plant_id"
    " AND p.zone_id = :zone_id AND p.episode_id = :episode_id AND p.zone_mode = 'productive'"
    " AND k.kept_until <= CAST(:now AS timestamptz)) AS due"
    " FROM (SELECT e.occurred_at, e.result_count FROM shared.audit_entry AS e"
    " WHERE e.organization_id = :organization_id AND e.operation = 'finding_photos_deleted'"
    " AND e.resource_id = :case_id AND e.occurred_at >= CAST(:since AS timestamptz)"
    f" AND e.resource_kind = 'finding' ORDER BY e.occurred_at DESC LIMIT {GONE_ENTRIES}) AS a"
)
_GONE: Final = text(_GONE_SQL)
"""Lo que ya no se enseña de un caso: lo borrado, con la fecha de su constancia en la auditoría
(índice ``audit_entry_finding_photos_deleted`` de ``gob_0055``), y lo vencido que el borrado diario
aún no ha quitado, sin fecha."""
_RECORD_PHOTOS_SQL: Final = (
    "SELECT p.photo_id, p.record_id, p.episode_id, p.segment_index, p.photo_index, p.photo_role,"  # noqa: S608 - nombres del código
    " p.classified_as, p.family, p.standard_id, p.standard_version, p.max_confidence,"
    " p.started_at, p.ended_at, p.received_at, k.kept_through, k.kept_rule, p.camera_id,"
    " p.frame_at, p.width, p.height, p.image IS NOT NULL AS has_image, p.image_absent_reason"
    " FROM fleet.episode_photo AS p"
    " JOIN unnest(CAST(:record_ids AS uuid[]), CAST(:episode_ids AS uuid[]),"
    " CAST(:segment_indexes AS integer[])) AS q(record_id, episode_id, segment_index)"
    " ON p.record_id = q.record_id AND p.episode_id = q.episode_id"
    " AND p.segment_index = q.segment_index"
    f"{_KEPT_NOW}"
    " WHERE p.organization_id = :organization_id AND p.plant_id = :plant_id"
    " AND p.zone_id = :zone_id AND p.zone_mode = 'productive'"
    " AND (k.kept_until IS NULL OR k.kept_until > CAST(:now AS timestamptz))"
    " ORDER BY p.record_id, p.episode_id, p.segment_index, p.photo_index, p.photo_id"
)
_RECORD_PHOTOS: Final = text(_RECORD_PHOTOS_SQL)
_EXPORT_PHOTOS_SQL: Final = (
    "SELECT p.photo_id, p.record_id, p.episode_id, p.segment_index, p.photo_index, p.photo_role,"  # noqa: S608 - nombres del código
    " p.size_bytes, p.sha256, p.blur_params_version, p.image_absent_reason,"
    " COALESCE(k.kept_until <= CAST(:at AS timestamptz), false) AS expired"
    " FROM fleet.episode_photo AS p"
    " JOIN unnest(CAST(:record_ids AS uuid[]), CAST(:episode_ids AS uuid[]),"
    " CAST(:segment_indexes AS integer[])) AS q(record_id, episode_id, segment_index)"
    " ON p.record_id = q.record_id AND p.episode_id = q.episode_id"
    " AND p.segment_index = q.segment_index"
    f"{_KEPT_AT}"
    " WHERE p.organization_id = :organization_id AND p.plant_id = :plant_id"
    " AND p.zone_id = :zone_id AND p.zone_mode = 'productive'"
    " AND p.received_at <= CAST(:at AS timestamptz)"
    " ORDER BY p.record_id, p.episode_id, p.segment_index, p.photo_index"
)
_EXPORT_PHOTOS: Final = text(_EXPORT_PHOTOS_SQL)
"""Las fotos que un paquete compuesto en ``at`` lleva o declara: sin las que llegaron después."""
_EXPORT_IMAGE: Final = text(
    "SELECT p.image FROM fleet.episode_photo AS p"
    " WHERE p.organization_id = :organization_id AND p.plant_id = :plant_id"
    " AND p.zone_id = :zone_id AND p.photo_id = :photo_id AND p.zone_mode = 'productive'"
    " AND p.image IS NOT NULL"
)
_FINDING_IMAGE_SQL: Final = (
    "SELECT p.plant_id, p.zone_id, p.size_bytes, p.sha256, p.image FROM fleet.episode_photo AS p"  # noqa: S608 - nombres del código
    f"{_KEPT_NOW}"
    " WHERE p.organization_id = :organization_id AND p.plant_id = :plant_id"
    " AND p.zone_id = :zone_id AND p.photo_id = :photo_id AND p.zone_mode = 'productive'"
    " AND (k.kept_until IS NULL OR k.kept_until > CAST(:now AS timestamptz))"
    " AND EXISTS (SELECT 1 FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = p.organization_id AND r.plant_id = p.plant_id"
    " AND r.scope_zone_id = p.zone_id AND r.record_id = ANY(CAST(:record_ids AS uuid[]))"
    " AND (r.content_json ->> 'finding_id' = CAST(p.record_id AS text)"
    " OR r.content_json ->> 'detection_id' = CAST(p.record_id AS text))"
    " AND r.content_json -> 'episode' ->> 'episode_id' = CAST(p.episode_id AS text)"
    " AND r.content_json -> 'episode' ->> 'segment_index' = CAST(p.segment_index AS text))"
)
_FINDING_IMAGE: Final = text(_FINDING_IMAGE_SQL)

_RECORD_SEQUENCE_SQL: Final = (
    "SELECT p.photo_id, p.photo_index, p.photo_role, p.camera_id, p.frame_at, p.width, p.height,"  # noqa: S608 - nombres del código
    " p.size_bytes, p.sha256, p.image, p.image_absent_reason FROM fleet.episode_photo AS p"
    " JOIN ledger.ledger_record AS r"
    " ON r.organization_id = p.organization_id AND r.plant_id = p.plant_id"
    " AND r.scope_zone_id = p.zone_id"
    " AND (r.content_json ->> 'finding_id' = CAST(p.record_id AS text)"
    " OR r.content_json ->> 'detection_id' = CAST(p.record_id AS text))"
    " AND r.content_json -> 'episode' ->> 'episode_id' = CAST(p.episode_id AS text)"
    " AND r.content_json -> 'episode' ->> 'segment_index' = CAST(p.segment_index AS text)"
    f"{_KEPT_NOW}"
    " WHERE p.organization_id = :organization_id AND p.plant_id = :plant_id"
    " AND p.zone_id = :zone_id AND p.zone_mode = 'productive'"
    " AND (k.kept_until IS NULL OR k.kept_until > CAST(:now AS timestamptz))"
    " AND r.record_id = :record_id AND r.record_id = ANY(CAST(:record_ids AS uuid[]))"
    " ORDER BY p.photo_index, p.photo_id LIMIT :limit"
)
_RECORD_SEQUENCE: Final = text(_RECORD_SEQUENCE_SQL)
"""El orden aquí solo fija qué filas entran en ``limit`` (la posición es única por tramo, 0 a 20).
El que ve la persona lo pone ``loop`` con la hora ya presentada (``detail.photo_order``, O-77)."""


def _plain(value: object) -> uuid.UUID:
    """asyncpg devuelve su propio tipo de UUID."""
    return value if type(value) is uuid.UUID else uuid.UUID(str(value))


def _optional(value: object) -> uuid.UUID | None:
    return None if value is None else _plain(value)


@dataclass(frozen=True, slots=True)
class PhotoLocation:
    """Dónde está una foto: lo que se autoriza (``commissioning.run`` sobre su zona)."""

    organization_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class EpisodePhotoSummary:
    """Una foto del listado: metadatos y el motivo de su ausencia; nunca los bytes ni su suma."""

    photo_id: uuid.UUID
    organization_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    node_id: uuid.UUID
    episode_id: uuid.UUID
    segment_index: int
    classified_as: str
    family: str
    standard_id: uuid.UUID
    standard_version: int
    max_confidence: float
    started_at: datetime
    ended_at: datetime
    received_at: datetime
    expires_at: datetime
    camera_id: uuid.UUID | None
    frame_at: datetime | None
    width: int | None
    height: int | None
    size_bytes: int | None
    blur_params_version: str | None
    image_absent_reason: str | None
    process_context: Mapping[str, Any] | None = None
    """El bloque ``process_context`` guardado (``gob_0046``; A-129, Q6), o ``None`` sin bloque."""


@dataclass(frozen=True, slots=True)
class ScannedPhoto:
    """Una foto del hallazgo que el borrado mira."""

    photo_id: uuid.UUID
    plant_id: uuid.UUID
    received_at: datetime
    rule: KeepRule
    due: bool


@dataclass(frozen=True, slots=True)
class DeletedPhoto:
    """Una foto del hallazgo borrada: lo que se anota, sin nada de lo que enseñaba."""

    photo_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    case_id: uuid.UUID
    rule: KeepRule


@dataclass(frozen=True, slots=True)
class GonePhotos:
    """Las fotos de un caso que ya no se enseñan porque cumplieron su plazo."""

    deleted: int
    """Las que se borraron, según su constancia en la auditoría."""
    deleted_at: datetime | None
    """Cuándo se borraron las últimas; ``None`` si todavía no se ha borrado ninguna."""
    due: int
    """Las vencidas que el borrado diario aún no ha quitado."""


@dataclass(frozen=True, slots=True)
class PurgedPhoto:
    """Una foto que borró la purga y su modo (la etiqueta ``zone_mode`` de la métrica)."""

    photo_id: uuid.UUID
    zone_mode: ZoneMode


@dataclass(frozen=True, slots=True)
class StoredImage:
    """La foto viva de una petición de imagen: su zona, lo declarado y sus bytes (si los hay)."""

    plant_id: uuid.UUID
    zone_id: uuid.UUID
    size_bytes: int | None
    sha256: str | None
    data: bytes | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class SequencePhoto:
    """Una foto de la secuencia de un registro (TASK-621): metadatos, lo declarado y sus bytes (si
    los hay); ``repr`` nunca muestra los bytes."""

    photo_id: uuid.UUID
    photo_index: int
    photo_role: str
    camera_id: uuid.UUID | None
    frame_at: datetime | None
    width: int | None
    height: int | None
    size_bytes: int | None
    sha256: str | None
    data: bytes | None = field(repr=False)
    image_absent_reason: str | None


@dataclass(frozen=True, slots=True)
class FindingPhotoKey:
    """El tramo de un registro del hallazgo: el ``record_id`` **del nodo** (``finding_id`` o
    ``detection_id`` del documento, nunca el ``platform_record_id``), su episodio y su tramo."""

    record_id: uuid.UUID
    episode_id: uuid.UUID
    segment_index: int


@dataclass(frozen=True, slots=True)
class FindingPhoto:
    """Una foto del hallazgo: metadatos y si hay imagen; nunca los bytes, su suma ni su tamaño."""

    photo_id: uuid.UUID
    photo_index: int
    photo_role: str
    classified_as: str
    family: str
    standard_id: uuid.UUID
    standard_version: int
    max_confidence: float
    started_at: datetime
    ended_at: datetime
    received_at: datetime
    kept_through: date | None
    """El último día que se conserva, en la hora de la planta; ``None`` sin fecha."""
    kept_rule: KeepRule
    camera_id: uuid.UUID | None
    frame_at: datetime | None
    width: int | None
    height: int | None
    has_image: bool
    image_absent_reason: str | None


@dataclass(frozen=True, slots=True)
class ExportPhoto:
    """Una foto del hallazgo para el paquete exportado: lo declarado al recibirla, sin sus bytes."""

    photo_id: uuid.UUID
    photo_index: int
    photo_role: str
    size_bytes: int | None
    sha256: str | None
    blur_params_version: str | None
    image_absent_reason: str | None
    expired: bool
    """Ya había vencido en el instante del paquete."""


def _finding_photo(values: Any) -> FindingPhoto:
    return FindingPhoto(
        photo_id=_plain(values["photo_id"]),
        photo_index=int(values["photo_index"]),
        photo_role=str(values["photo_role"]),
        classified_as=str(values["classified_as"]),
        family=str(values["family"]),
        standard_id=_plain(values["standard_id"]),
        standard_version=int(values["standard_version"]),
        max_confidence=float(values["max_confidence"]),
        started_at=values["started_at"],
        ended_at=values["ended_at"],
        received_at=values["received_at"],
        kept_through=values["kept_through"],
        kept_rule=KeepRule(values["kept_rule"]),
        camera_id=_optional(values["camera_id"]),
        frame_at=values["frame_at"],
        width=values["width"],
        height=values["height"],
        has_image=bool(values["has_image"]),
        image_absent_reason=values["image_absent_reason"],
    )


def _block(value: Any) -> Mapping[str, Any] | None:
    """La columna ``jsonb`` (asyncpg la entrega como texto) como objeto, o ``None``."""
    block = json.loads(value) if isinstance(value, str | bytes) else value
    return block if isinstance(block, Mapping) else None


def _summary(row: Any) -> EpisodePhotoSummary:
    values = row._mapping
    return EpisodePhotoSummary(
        photo_id=_plain(values["photo_id"]),
        organization_id=_plain(values["organization_id"]),
        plant_id=_plain(values["plant_id"]),
        zone_id=_plain(values["zone_id"]),
        node_id=_plain(values["node_id"]),
        episode_id=_plain(values["episode_id"]),
        segment_index=int(values["segment_index"]),
        classified_as=str(values["classified_as"]),
        family=str(values["family"]),
        standard_id=_plain(values["standard_id"]),
        standard_version=int(values["standard_version"]),
        max_confidence=float(values["max_confidence"]),
        started_at=values["started_at"],
        ended_at=values["ended_at"],
        received_at=values["received_at"],
        expires_at=values["expires_at"],
        camera_id=_optional(values["camera_id"]),
        frame_at=values["frame_at"],
        width=values["width"],
        height=values["height"],
        size_bytes=values["size_bytes"],
        blur_params_version=values["blur_params_version"],
        image_absent_reason=values["image_absent_reason"],
        process_context=_block(values["process_context"]),
    )


@repository
class PostgresEpisodePhotoQueries:
    """Las sentencias de la lectura (listado e imagen) y de la purga de la foto del episodio."""

    def __init__(self, database: LedgerDatabase) -> None:
        self._database = database

    async def zone(self, context: ScopeContext, zone_id: uuid.UUID) -> PhotoLocation | None:
        """La zona en la organización del contexto (si la RLS la deja ver), o ``None``."""
        rows = await self._database.read(
            context, _ZONE, {"organization_id": context.organization_id, "zone_id": zone_id}
        )
        if not rows:
            return None
        row = rows[0]
        return PhotoLocation(_plain(row.organization_id), _plain(row.plant_id), _plain(row.zone_id))

    async def location(self, context: ScopeContext, photo_id: uuid.UUID) -> PhotoLocation | None:
        """La planta y la zona de la foto (si la RLS la deja ver), o ``None``; sin bytes."""
        rows = await self._database.read(
            context, _LOCATION, {"organization_id": context.organization_id, "photo_id": photo_id}
        )
        if not rows:
            return None
        row = rows[0]
        return PhotoLocation(_plain(row.organization_id), _plain(row.plant_id), _plain(row.zone_id))

    async def zone_retired(
        self, transaction: Transaction, zone_id: uuid.UUID, now: datetime
    ) -> bool:
        """¿La compuerta de uso de la zona está aprobada en ``now``?"""
        row = (
            await transaction.execute(
                _ZONE_RETIRED,
                {
                    "organization_id": transaction.context.organization_id,
                    "zone_id": zone_id,
                    "now": now,
                },
            )
        ).one()
        return bool(row.retired)

    async def page(
        self,
        transaction: Transaction,
        zone_id: uuid.UUID,
        *,
        now: datetime,
        since: datetime | None,
        until: datetime | None,
        after: uuid.UUID | None,
        limit: int,
    ) -> tuple[EpisodePhotoSummary, ...] | None:
        """Las fotos vivas de la zona, la más reciente primero; ``None`` si el cursor no es una
        foto viva de la zona."""
        organization_id = transaction.context.organization_id
        after_started_at: datetime | None = None
        after_photo_id: uuid.UUID | None = None
        if after is not None:
            cursor = (
                await transaction.execute(
                    _CURSOR,
                    {
                        "organization_id": organization_id,
                        "zone_id": zone_id,
                        "photo_id": after,
                        "now": now,
                    },
                )
            ).first()
            if cursor is None:
                return None
            after_started_at, after_photo_id = cursor.started_at, _plain(cursor.photo_id)
        result = await transaction.execute(
            _PAGE,
            {
                "organization_id": organization_id,
                "zone_id": zone_id,
                "now": now,
                "since": since,
                "until": until,
                "after_started_at": after_started_at,
                "after_photo_id": after_photo_id,
                "limit": limit,
            },
        )
        return tuple(_summary(row) for row in result)

    async def image(
        self, transaction: Transaction, photo_id: uuid.UUID, now: datetime
    ) -> StoredImage | None:
        """La foto viva (sin vencer ni retirada) con sus bytes, o ``None``."""
        row = (
            await transaction.execute(
                _IMAGE,
                {
                    "organization_id": transaction.context.organization_id,
                    "photo_id": photo_id,
                    "now": now,
                },
            )
        ).first()
        if row is None:
            return None
        data = row.image
        return StoredImage(
            plant_id=_plain(row.plant_id),
            zone_id=_plain(row.zone_id),
            size_bytes=row.size_bytes,
            sha256=row.sha256,
            data=None if data is None else bytes(data),
        )

    async def record_photos(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        keys: tuple[FindingPhotoKey, ...],
        now: datetime,
    ) -> dict[FindingPhotoKey, tuple[FindingPhoto, ...]]:
        """Las fotos ``productive`` vivas de cada tramo de ``keys`` en la planta y la zona, por
        ``photo_index``; un tramo sin fotos no aparece. Sin bytes."""
        if not keys:
            return {}
        rows = await self._database.read(
            context,
            _RECORD_PHOTOS,
            {
                "organization_id": context.organization_id,
                "plant_id": plant_id,
                "zone_id": zone_id,
                "record_ids": [key.record_id for key in keys],
                "episode_ids": [key.episode_id for key in keys],
                "segment_indexes": [key.segment_index for key in keys],
                "now": now,
            },
        )
        found: dict[FindingPhotoKey, list[FindingPhoto]] = {}
        for row in rows:
            values = row._mapping
            key = FindingPhotoKey(
                _plain(values["record_id"]),
                _plain(values["episode_id"]),
                int(values["segment_index"]),
            )
            found.setdefault(key, []).append(_finding_photo(values))
        return {key: tuple(photos) for key, photos in found.items()}

    async def export_photos(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        keys: Sequence[FindingPhotoKey],
        at: datetime,
    ) -> Mapping[FindingPhotoKey, tuple[ExportPhoto, ...]]:
        """Las fotos de esos tramos recibidas hasta ``at``, también las vencidas; sin bytes."""
        rows = await self._database.read(
            context,
            _EXPORT_PHOTOS,
            {
                "organization_id": context.organization_id,
                "plant_id": plant_id,
                "zone_id": zone_id,
                "record_ids": [key.record_id for key in keys],
                "episode_ids": [key.episode_id for key in keys],
                "segment_indexes": [key.segment_index for key in keys],
                "at": at,
            },
        )
        found: dict[FindingPhotoKey, list[ExportPhoto]] = {}
        for row in rows:
            key = FindingPhotoKey(
                _plain(row.record_id), _plain(row.episode_id), int(row.segment_index)
            )
            found.setdefault(key, []).append(
                ExportPhoto(
                    photo_id=_plain(row.photo_id),
                    photo_index=int(row.photo_index),
                    photo_role=str(row.photo_role),
                    size_bytes=row.size_bytes,
                    sha256=row.sha256,
                    blur_params_version=row.blur_params_version,
                    image_absent_reason=row.image_absent_reason,
                    expired=bool(row.expired),
                )
            )
        return {key: tuple(photos) for key, photos in found.items()}

    async def export_image(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        photo_id: uuid.UUID,
    ) -> bytes | None:
        """Los bytes de una foto que ``export_photos`` dio, o ``None`` si ya se borró."""
        rows = await self._database.read(
            context,
            _EXPORT_IMAGE,
            {
                "organization_id": context.organization_id,
                "plant_id": plant_id,
                "zone_id": zone_id,
                "photo_id": photo_id,
            },
        )
        return bytes(rows[0].image) if rows else None

    async def finding_image(
        self,
        transaction: Transaction,
        photo_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        record_ids: tuple[uuid.UUID, ...],
        now: datetime,
    ) -> StoredImage | None:
        """La foto ``productive`` viva de uno de los registros ``record_ids`` (sus
        ``platform_record_id``) en la planta y la zona, con sus bytes; ``None`` si no lo es."""
        row = (
            await transaction.execute(
                _FINDING_IMAGE,
                {
                    "organization_id": transaction.context.organization_id,
                    "plant_id": plant_id,
                    "zone_id": zone_id,
                    "photo_id": photo_id,
                    "record_ids": list(record_ids),
                    "now": now,
                },
            )
        ).first()
        if row is None:
            return None
        data = row.image
        return StoredImage(
            plant_id=_plain(row.plant_id),
            zone_id=_plain(row.zone_id),
            size_bytes=row.size_bytes,
            sha256=row.sha256,
            data=None if data is None else bytes(data),
        )

    async def record_sequence(
        self,
        transaction: Transaction,
        record_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        record_ids: tuple[uuid.UUID, ...],
        now: datetime,
        limit: int,
    ) -> tuple[SequencePhoto, ...]:
        """Las fotos ``productive`` vivas del registro ``record_id`` (su ``platform_record_id``, si
        está entre ``record_ids``) en la planta y la zona, con sus bytes, por ``photo_index``."""
        result = await transaction.execute(
            _RECORD_SEQUENCE,
            {
                "organization_id": transaction.context.organization_id,
                "plant_id": plant_id,
                "zone_id": zone_id,
                "record_id": record_id,
                "record_ids": list(record_ids),
                "now": now,
                "limit": limit,
            },
        )
        return tuple(
            SequencePhoto(
                photo_id=_plain(row.photo_id),
                photo_index=int(row.photo_index),
                photo_role=str(row.photo_role),
                camera_id=_optional(row.camera_id),
                frame_at=row.frame_at,
                width=row.width,
                height=row.height,
                size_bytes=row.size_bytes,
                sha256=row.sha256,
                data=None if row.image is None else bytes(row.image),
                image_absent_reason=row.image_absent_reason,
            )
            for row in result
        )

    async def purge_retired(
        self, transaction: Transaction, now: datetime, *, limit: int
    ) -> tuple[PurgedPhoto, ...]:
        """Borra a lo sumo ``limit`` fotos de puesta en marcha de zonas que pasaron a
        ``productive`` (nunca una foto del hallazgo)."""
        result = await transaction.execute(
            _PURGE_RETIRED,
            {"organization_id": transaction.context.organization_id, "now": now, "limit": limit},
        )
        return tuple(PurgedPhoto(_plain(row.photo_id), ZoneMode(row.zone_mode)) for row in result)

    async def purge_expired(
        self, transaction: Transaction, now: datetime, *, limit: int
    ) -> tuple[PurgedPhoto, ...]:
        """Borra a lo sumo ``limit`` fotos de **puesta en marcha** con ``expires_at <= now``. Las
        del hallazgo no tienen fecha propia: ``scan_findings`` y ``delete_due``."""
        result = await transaction.execute(
            _PURGE_EXPIRED,
            {"organization_id": transaction.context.organization_id, "now": now, "limit": limit},
        )
        return tuple(PurgedPhoto(_plain(row.photo_id), ZoneMode(row.zone_mode)) for row in result)

    async def purge_reversal_patches(
        self, transaction: Transaction, now: datetime, *, limit: int
    ) -> tuple[uuid.UUID, ...]:
        """Borra a lo sumo ``limit`` filas de trozos originales cifrados con 12 meses desde
        ``frame_at`` (contrato v1.8.0) y devuelve sus ``photo_id``; la foto no se toca."""
        result = await transaction.execute(
            _PURGE_REVERSAL,
            {"organization_id": transaction.context.organization_id, "now": now, "limit": limit},
        )
        return tuple(_plain(row.photo_id) for row in result)

    async def plants(self, transaction: Transaction) -> tuple[uuid.UUID, ...]:
        """Las plantas de la organización."""
        rows = await transaction.execute(
            _PLANTS, {"organization_id": transaction.context.organization_id}
        )
        return tuple(_plain(row.plant_id) for row in rows)

    async def scan_findings(
        self,
        transaction: Transaction,
        now: datetime,
        *,
        plant_id: uuid.UUID,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[ScannedPhoto, ...]:
        """Las siguientes ``limit`` fotos del hallazgo de una planta, con si ya vencieron."""
        result = await transaction.execute(
            _SCAN_FINDINGS,
            {
                "organization_id": transaction.context.organization_id,
                "plant_id": plant_id,
                "now": now,
                "after_received_at": None if after is None else after[0],
                "after_photo_id": None if after is None else after[1],
                "limit": limit,
            },
        )
        return tuple(
            ScannedPhoto(
                _plain(row.photo_id),
                _plain(row.plant_id),
                row.received_at,
                KeepRule(row.kept_rule),
                bool(row.due),
            )
            for row in result
        )

    async def delete_due(
        self, transaction: Transaction, now: datetime, photos: Sequence[ScannedPhoto]
    ) -> tuple[tuple[DeletedPhoto, ...], int]:
        """Borra, de ``photos``, las que siguen vencidas ahora que sus casos no pueden cambiar, y
        cuenta las de plantas cuya información de casos se está rehaciendo o no cuadra: esas no."""
        organization = {"organization_id": transaction.context.organization_id}
        plants = await transaction.execute(
            _LOCK_PLANTS, {**organization, "plant_ids": sorted({p.plant_id for p in photos})}
        )
        known = {_plain(row.plant_id) for row in plants}
        held = sum(photo.plant_id not in known for photo in photos)
        if not known:
            return (), held
        result = await transaction.execute(
            _DELETE_DUE,
            {
                **organization,
                "photo_ids": [photo.photo_id for photo in photos],
                "plant_ids": sorted(known),
                "now": now,
            },
        )
        gone = tuple(
            DeletedPhoto(
                _plain(row.photo_id),
                _plain(row.plant_id),
                _plain(row.zone_id),
                _plain(row.case_id),
                KeepRule(row.kept_rule),
            )
            for row in result
        )
        return gone, held

    async def gone(
        self,
        context: ScopeContext,
        case_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        episode_id: uuid.UUID,
        since: datetime,
        now: datetime,
    ) -> GonePhotos | None:
        """Las fotos de un caso que ya no están porque cumplieron su plazo, o ``None``."""
        rows = await self._database.read(
            context,
            _GONE,
            {
                "organization_id": context.organization_id,
                "case_id": case_id,
                "plant_id": plant_id,
                "zone_id": zone_id,
                "episode_id": episode_id,
                "since": since,
                "now": now,
            },
        )
        row = rows[0] if rows else None
        if row is None or int(row.deleted) + int(row.due) == 0:
            return None
        return GonePhotos(int(row.deleted), row.at, int(row.due))
