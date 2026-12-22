"""La observación de un aviso del lazo (A-141): de lo que nombra el evento a la que abre la consola.

Un evento no nombra la observación: nombra su **sujeto** (el episodio o la detección del nodo) o el
**registro** con que llegó (``platform_record_id``). La consola abre ``finding_state_id``, que es
el del primer registro del episodio. ``find_observations`` hace esa traducción sobre la proyección,
para el motor (al crear el aviso) y para la lectura (en cada página, también los avisos de antes,
que guardaron el identificador del evento). **Una** sentencia para todos los que se piden.

- Por el registro: la fila de la proyección que nació de él. Si el registro es un tramo posterior
  del episodio no hay ninguna, y el episodio se lee del propio registro.
- Por el sujeto: su fila, sea hallazgo o detección.
- Si nada coincide, o coinciden dos distintas, **no hay observación**: nunca una aproximada.

Con ``scope`` (la lectura de una persona) solo salen las de sus zonas que el detalle enseñaría: con
la compuerta de uso aprobada en el instante del hecho (BR-LAZ-12). Lo demás es como si no existiera.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import text

from vigia_platform.loop.adapters.postgres.inbox_query import SessionScope
from vigia_platform.loop.domain.enums import FindingLifecycleState
from vigia_platform.loop.domain.time_aggregation import presented
from vigia_platform.notifications.catalog import OBSERVATION_EVENTS
from vigia_platform.shared.trial import counting_sql, trial_sql, zone_trial_before_sql

__all__ = [
    "COUNTED_NOTICE_SQL",
    "COUNTING_ZONES",
    "Observation",
    "ObservationRef",
    "find_observations",
    "observation_ref",
]

_SUBJECT_FIELDS: Final = ("subject_id", "detection_id", "episode_id")
"""Con qué nombre lleva cada evento el sujeto: un solo valor, del mismo tipo, en los tres."""

_FIND: Final = text(
    """
    WITH asked AS (
        SELECT a.position, a.record_id,
               COALESCE(a.subject_id, (
                   SELECT CAST(r.content_json -> 'episode' ->> 'episode_id' AS uuid)
                   FROM ledger.ledger_record r
                   WHERE r.organization_id = :organization_id AND r.record_id = a.record_id
                     AND NOT EXISTS (
                         SELECT 1 FROM loop.finding_state n
                         WHERE n.organization_id = :organization_id
                           AND n.finding_state_id = a.record_id)
               )) AS subject_id
        FROM unnest(CAST(:record_ids AS uuid[]), CAST(:subject_ids AS uuid[]))
             WITH ORDINALITY AS a(record_id, subject_id, position)
    ),
    matched AS (
        SELECT a.position, f.*
        FROM asked a
        JOIN loop.finding_state f
          ON f.organization_id = :organization_id AND f.finding_state_id = a.record_id
        UNION
        SELECT a.position, f.*
        FROM asked a
        JOIN loop.finding_state f
          ON f.organization_id = :organization_id
         AND f.subject_kind IN ('finding', 'detection') AND f.subject_id = a.subject_id
    )
    SELECT m.position, m.finding_state_id, m.subject_kind, m.subject_id, m.zone_id,
           m.lifecycle_state, COALESCE(e.started_at, m.occurred_at_exact) AS started_at,
           m.single_occupancy_zone,
           m.aggregation_window_minutes, p.timezone, s.title_es AS situation_es
    FROM matched m
    JOIN identity.plant p ON p.organization_id = m.organization_id AND p.plant_id = m.plant_id
    LEFT JOIN loop.episode e
      ON e.episode_id = m.subject_id AND m.subject_kind = 'finding'
     AND e.organization_id = m.organization_id AND e.plant_id = m.plant_id
    LEFT JOIN catalog.declared_standard_version s
      ON s.standard_id = m.standard_id AND s.version = m.standard_version
     AND s.organization_id = m.organization_id
    WHERE CAST(:unscoped AS boolean) OR (
        (CAST(:organization_wide AS boolean)
         OR m.plant_id = ANY(CAST(:scope_plant_ids AS uuid[]))
         OR m.zone_id = ANY(CAST(:scope_zone_ids AS uuid[])))
        AND m.zone_gate_status_at_event = 'approved'
        AND EXISTS (
            SELECT 1 FROM catalog.gate_state_history g
            WHERE g.organization_id = m.organization_id AND g.plant_id = m.plant_id
              AND g.zone_id = m.zone_id AND g.gate = 'usage' AND g.status = 'approved'
              AND g.effective @> m.occurred_at_exact)
    )
    """
)


_NAMES: Final = ", ".join(f"'{name}'" for name in sorted(OBSERVATION_EVENTS))
_UUID_TEXT: Final = "'^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$'"


def _uuid_sql(value: str) -> str:
    """``value`` (una expresión de texto del código) como ``uuid``, o nulo si no lo es."""
    return f"CASE WHEN {value} ~ {_UUID_TEXT} THEN CAST({value} AS uuid) END"


_NAMED: Final = ", ".join(
    f"({_uuid_sql(f"event.payload ->> '{name}'")})" for name in _SUBJECT_FIELDS
)
COUNTED_NOTICE_SQL: Final = (
    "NOT (notification.event_name IN (@NAMES@)"
    " AND COALESCE(notification.created_at < @BEFORE@, false)"
    " AND (EXISTS (SELECT 1 FROM loop.finding_state AS f"
    " WHERE f.organization_id = notification.organization_id"
    " AND (f.finding_state_id = @LINK@ OR f.subject_id = @LINK@) AND @TRIAL@)"
    " OR EXISTS (SELECT 1 FROM shared.outbox_event AS event"
    " CROSS JOIN LATERAL (VALUES @NAMED@, ((SELECT CAST(r.content_json -> 'episode'"
    " ->> 'episode_id' AS uuid) FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = event.organization_id"
    " AND r.record_id = @RECORD@))) AS named (subject_id)"
    " JOIN loop.finding_state AS f ON f.organization_id = event.organization_id"
    " AND f.subject_kind IN ('finding', 'detection') AND f.subject_id = named.subject_id"
    " WHERE event.organization_id = notification.organization_id"
    " AND event.event_id = notification.source_event_id AND @TRIAL@)))".replace("@NAMES@", _NAMES)
    .replace("@NAMED@", _NAMED)
    .replace("@RECORD@", _uuid_sql("event.payload ->> 'platform_record_id'"))
    .replace("@LINK@", "CAST(notification.deep_link_ref ->> 'id' AS uuid)")
    .replace("@BEFORE@", zone_trial_before_sql("notification.zone_id"))
    .replace("@TRIAL@", trial_sql("f"))
)
"""La fila de ``notifications.notification`` no es un aviso de un caso del ensayo (A-152).

Se oculta solo si se creó antes de que la zona empezara a contar **y** se identifica con un caso que
es del ensayo: por su enlace o por el sujeto de su evento, como ``NotificationReader`` (el que llegó
antes que la proyección guardó el enlace de su zona). Si no se identifica con ninguno, ante la duda
se muestra. Los avisos que llegarían después los para ``NotificationEngine``.

Solo se pone en la sentencia si ``COUNTING_ZONES`` dice que alguna zona ya cuenta: sin ninguna no
aparta nada, y con él cada página de 20 000 avisos tardaba cinco veces más (A-152)."""
COUNTING_ZONES: Final = text(counting_sql())
"""¿Alguna zona de ``:organization_id`` cuenta ya desde una fecha, a ``:now``? (``shared.trial``)"""


class ReadRows(Protocol):
    """Una lectura en la transacción o con el contexto de quien pregunta."""

    async def __call__(self, statement: Any, parameters: Mapping[str, Any], /) -> Sequence[Any]: ...


@dataclass(frozen=True, slots=True)
class ObservationRef:
    """Lo que un evento dice de su observación."""

    record_id: uuid.UUID | None
    """El registro con que llegó al expediente (``platform_record_id``)."""
    subject_id: uuid.UUID | None
    """El episodio o la detección del nodo."""


@dataclass(frozen=True, slots=True)
class Observation:
    finding_state_id: uuid.UUID
    subject_kind: str
    subject_id: uuid.UUID
    zone_id: uuid.UUID
    lifecycle_state: str
    day: date
    """El día de la planta en que **empezó**, como en el día medido: el menor inicio de sus tramos,
    no el del primero que llegó. En una zona unipersonal, el de su ventana (BR-LAZ-06)."""
    started_at: datetime
    """Cuándo empezó; en una zona unipersonal, el inicio de su ventana, nunca la hora."""
    window_minutes: int | None
    """Lo que dura esa ventana, o ``None`` si la zona no es unipersonal."""
    situation_es: str | None
    """Qué se vio, con el nombre que la planta le dio en su catálogo."""

    @property
    def in_review(self) -> bool:
        """Es una dudosa que espera en la cola de revisión."""
        return self.lifecycle_state == FindingLifecycleState.IN_REVIEW.value


def _uuid(value: object) -> uuid.UUID | None:
    if not isinstance(value, str | uuid.UUID):
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def observation_ref(payload: Mapping[str, object]) -> ObservationRef:
    """La referencia que lleva la carga de un evento del lazo."""
    subject = next(
        (found for name in _SUBJECT_FIELDS if (found := _uuid(payload.get(name))) is not None),
        None,
    )
    return ObservationRef(_uuid(payload.get("platform_record_id")), subject)


async def find_observations(
    read: ReadRows,
    organization_id: uuid.UUID,
    refs: Sequence[ObservationRef],
    scope: SessionScope | None,
) -> tuple[Observation | None, ...]:
    """La observación de cada referencia, en su orden; ``None`` si no hay una y solo una."""
    if not refs:
        return ()
    rows = await read(
        _FIND,
        {
            "organization_id": organization_id,
            "record_ids": [ref.record_id for ref in refs],
            "subject_ids": [ref.subject_id for ref in refs],
            "unscoped": scope is None,
            "organization_wide": scope is not None and scope.organization_wide,
            "scope_plant_ids": [] if scope is None else list(scope.plant_ids),
            "scope_zone_ids": [] if scope is None else list(scope.zone_ids),
        },
    )
    found: dict[int, dict[uuid.UUID, Observation]] = {}
    for row in rows:
        observation = _observation(row)
        found.setdefault(int(row.position), {})[observation.finding_state_id] = observation
    return tuple(
        next(iter(matches.values())) if len(matches := found.get(position, {})) == 1 else None
        for position in range(1, len(refs) + 1)
    )


def _observation(row: Any) -> Observation:
    single, window = bool(row.single_occupancy_zone), int(row.aggregation_window_minutes)
    started: datetime = presented(row.started_at, single_occupancy=single, window_minutes=window)
    return Observation(
        finding_state_id=uuid.UUID(str(row.finding_state_id)),
        subject_kind=str(row.subject_kind),
        subject_id=uuid.UUID(str(row.subject_id)),
        zone_id=uuid.UUID(str(row.zone_id)),
        lifecycle_state=str(row.lifecycle_state),
        day=started.astimezone(ZoneInfo(str(row.timezone))).date(),
        started_at=started,
        window_minutes=window if single else None,
        situation_es=row.situation_es,
    )
