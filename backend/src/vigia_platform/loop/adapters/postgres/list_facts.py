"""Lo que las listas del lazo dicen de cada observación, además de su estado (A-141).

Piezas de SQL, constantes, para las sentencias de la bandeja (``inbox_query``), de lo pendiente
(``pending_query``) y del histórico (``history_query``). Las dos primeras son una subconsulta por
fila de la página ya cortada (alias ``p``), así que su coste no crece con lo que haya guardado:

- ``IN_ZONE_SQL`` (A-154, E4): el **tiempo en zona** de la observación y lo que aporta a la serie
  única, la cifra principal (R-EXP-8). Trae la fila de ``loop.episode_time_in_zone`` y lo que
  hace falta para calcularla al vuelo si falta o ya no sirve; ``listed_in_zone`` la resuelve con
  la misma función pura que el detalle (``loop.domain.episode_time_in_zone``). ``NULL`` si el
  sujeto es una detección y **siempre en una zona unipersonal** (BR-LAZ-06, R-EXP-9). Una lectura
  por fila de la página, por la clave de las dos tablas.
- ``EXPOSURE_SQL``: lo visto por la cámara con la máquina en marcha (A-139), que hasta A-154 era la
  cifra de la lista y se mantiene, con su significado, en ``exposure_ms``. Con la misma regla que
  el día de la zona
  (``accreditation.measured.compute.owner``): la de los minutos que son de esa observación. Un
  minuto que tocan dos es de la que no es de riesgo controlado y, entre iguales, de la más cercana a
  su centro. ``NULL`` si no se midió nada, si el sujeto es una detección (no tiene episodio) y
  **siempre en una zona unipersonal** (BR-LAZ-06): segundos y minutos acotarían más que la ventana.
  Las rivales de un minuto se buscan entre las que empezaron en el último día. ``OFFSET 0``, la
  agregación y ``LIMIT 1`` están para que la base las resuelva fila a fila por su índice: si puede
  aplanarlas, une las tablas enteras (con 40 000 observaciones, minutos en vez de milisegundos).
- ``ACTION_SQL``: la acción vigente en corto: el principio de lo que se hará, el **cargo** de quien
  responde (el rol con que hoy cubre la zona) y si ya tiene evidencia. Todo sale de la proyección
  del lazo salvo el cargo. **Nunca el nombre**: no está en la proyección, y estas listas se sirven
  de ella y sin auditoría de consulta (BR-LAZ-09); quién es lo dice el detalle, que sí se audita.
- ``PRODUCTIVE_SQL``: las zonas (CTE ``zones``) con montaje **y** uso aprobados hoy. Fuera de ellas
  la consola no enseña observaciones, salvo si el acuerdo se revocó (P9, BR-GOB-53).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from vigia_platform.loop.adapters.postgres.closing_wait import CLOSING_WAIT_JOIN
from vigia_platform.loop.domain.episode_time_in_zone import (
    NO_FIGURE,
    EpisodeFacts,
    ListedTimeInZone,
    StoredFigures,
    listed_time_in_zone,
)
from vigia_platform.loop.domain.solution_evidence import CONTROL_PHOTO_SQL
from vigia_platform.loop.domain.zone_exposure import state_of

__all__ = [
    "ACTION_SQL",
    "EXPOSURE_SQL",
    "IN_ZONE_SQL",
    "LATE_REVIEW_SQL",
    "MAX_SUMMARY_CHARS",
    "PRODUCTIVE_SQL",
    "covers_sql",
    "listed_in_zone",
]

MAX_SUMMARY_CHARS: Final = 160
"""Lo que una lista enseña de la acción; con más, se corta y se dice con puntos suspensivos."""


def covers_sql(minute: str, episode: str) -> str:
    """¿Toca el episodio ``episode`` el minuto ``minute``? (``compute._covers``, al revés.)

    Los límites quedan sobre el minuto, para que entren en el índice ``zone_minute_scope``."""
    return (
        f"{minute} > {episode}.started_at - interval '1 minute'"
        f" AND {minute} < greatest({episode}.ended_at,"
        f" {episode}.started_at + interval '1 microsecond')"
    )


def _claim(episode: str, outcome: str, finding: str) -> str:
    """Con qué derecho reclama un episodio el minuto: el menor se lo queda (``compute.owner``)."""
    center = "(m.minute + interval '30 seconds')"
    start, end = f"{episode}.started_at", f"{episode}.ended_at"
    return (
        f"ROW({outcome} IS NOT DISTINCT FROM 'controlled_risk',"
        f" CASE WHEN {start} > {center} THEN {start} - {center}"
        f" WHEN {end} < {center} THEN {center} - {end} ELSE interval '0' END,"
        f" greatest({start} - {center}, {center} - {start}), {start}, {finding}::text)"
    )


_EXPOSURE: Final = """(
    SELECT CAST(sum(m.presence_running_ms) AS bigint)
    FROM loop.episode e
    CROSS JOIN LATERAL (
        SELECT n.minute, n.presence_running_ms
        FROM fleet.zone_minute n
        WHERE n.organization_id = e.organization_id AND n.plant_id = e.plant_id
          AND n.zone_id = e.zone_id AND @COVERS@ AND n.presence_running_ms > 0
        OFFSET 0) m
    WHERE p.subject_kind = 'finding' AND NOT p.single_occupancy_zone
      AND e.organization_id = :organization_id AND e.episode_id = p.subject_id
      AND NOT COALESCE((
          SELECT bool_or(@RIVAL@
              < @OWN@)
          FROM loop.episode r
          LEFT JOIN LATERAL (
              SELECT q.current_classification_outcome, q.finding_state_id
              FROM loop.finding_state q
              WHERE q.organization_id = r.organization_id AND q.plant_id = r.plant_id
                AND q.zone_id = r.zone_id AND q.subject_id = r.episode_id
                AND q.subject_kind = 'finding'
              LIMIT 1) s ON true
          WHERE r.organization_id = e.organization_id AND r.plant_id = e.plant_id
            AND r.zone_id = e.zone_id AND r.episode_id <> e.episode_id
            AND r.started_at >= m.minute - interval '1 day'
            AND r.started_at < m.minute + interval '1 minute'
            AND (r.ended_at > m.minute OR r.started_at >= m.minute)), false)
)"""

EXPOSURE_SQL: Final = (
    _EXPOSURE.replace("@COVERS@", covers_sql("n.minute", "e"))
    .replace("@RIVAL@", _claim("r", "s.current_classification_outcome", "s.finding_state_id"))
    .replace("@OWN@", _claim("e", "p.current_classification_outcome", "p.finding_state_id"))
)

IN_ZONE_SQL: Final = """(
    SELECT jsonb_build_object(
        'started_at', e.started_at, 'ended_at', e.ended_at,
        'continues_open', e.continues_open, 'closing_wait_ms', w.closing_wait_ms,
        'stored', (SELECT to_jsonb(t) FROM loop.episode_time_in_zone t
                   WHERE t.organization_id = e.organization_id
                     AND t.episode_id = e.episode_id))
    FROM loop.episode AS e@WAIT@
    WHERE p.subject_kind = 'finding' AND NOT p.single_occupancy_zone
      AND e.organization_id = :organization_id AND e.episode_id = p.subject_id
)""".replace("@WAIT@", CLOSING_WAIT_JOIN)
"""El tiempo en zona de la fila ``p`` de ``loop.finding_state`` (``listed_in_zone``)."""


def _loaded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str | bytes) else value


def _instant(value: Any) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.utcoffset() is None:
        raise ValueError("marca sin zona horaria")
    return moment


def listed_in_zone(row: Mapping[str, Any], column: str = "in_zone") -> ListedTimeInZone:
    """La cifra de la observación de la fila ``row`` de una lista (``IN_ZONE_SQL`` en
    ``column``): la fila guardada si sirve; si no, al vuelo con la misma función que el detalle."""
    found = _loaded(row.get(column))
    if found is None or bool(row["single_occupancy_zone"]):
        return NO_FIGURE
    wait = found.get("closing_wait_ms")
    facts = EpisodeFacts(
        episode_id=uuid.UUID(str(row["subject_id"])),
        family=str(row["family"]),
        tier=str(row["tier"]),
        state=state_of(row.get("current_classification_outcome")),
        trial=bool(row.get("trial") or False),
        started_at=_instant(found["started_at"]),
        ended_at=_instant(found["ended_at"]),
        continues_open=bool(found["continues_open"]),
        closing_wait_ms=None if wait is None else int(wait),
    )
    return listed_time_in_zone(StoredFigures.of(found.get("stored")), facts, single_occupancy=False)


_ACTION: Final = """(
    SELECT jsonb_build_object(
        'summary', left(a.action_description, @CHARS@),
        'assignee_role', (
            SELECT g.role FROM identity.role_assignment g
            WHERE g.organization_id = a.organization_id AND g.user_id = a.assignee_user_id
              AND g.removed_at IS NULL
              AND g.role IN ('line_manager', 'plant_manager', 'coordinator_sst')
              AND (g.scope_level = 'organization'
                   OR (g.scope_level = 'plant' AND g.scope_id = a.plant_id)
                   OR (g.scope_level = 'zone' AND g.scope_id = a.zone_id))
            ORDER BY array_position(ARRAY['line_manager', 'plant_manager'], g.role) LIMIT 1),
        'has_evidence', EXISTS (
            SELECT 1 FROM loop.action_evidence_entry v
            WHERE v.organization_id = a.organization_id AND v.plant_id = a.plant_id
              AND v.action_id = a.action_id AND NOT @CONTROL_PHOTO@),
        'control_review_due_at', (
            SELECT c.review_due_at FROM loop.interim_control c
            WHERE c.organization_id = a.organization_id AND c.plant_id = a.plant_id
              AND c.action_id = a.action_id AND NOT EXISTS (
                  SELECT 1 FROM loop.interim_control n
                  WHERE n.organization_id = c.organization_id
                    AND n.previous_control_id = c.control_id)))
    FROM loop.corrective_action a
    WHERE a.organization_id = :organization_id AND a.action_id = p.current_action_id
)"""

ACTION_SQL: Final = _ACTION.replace("@CHARS@", str(MAX_SUMMARY_CHARS + 1)).replace(
    "@CONTROL_PHOTO@", CONTROL_PHOTO_SQL
)

PRODUCTIVE_SQL: Final = """productive AS MATERIALIZED (
    SELECT DISTINCT u.zone_id
    FROM catalog.gate_state_history u
    JOIN catalog.gate_state_history m
      ON m.organization_id = u.organization_id AND m.zone_id = u.zone_id
     AND m.gate = 'mounting' AND m.status = 'approved' AND m.effective_until IS NULL
    JOIN zones z ON z.organization_id = u.organization_id AND z.zone_id = u.zone_id
    WHERE u.organization_id = :organization_id
      AND u.gate = 'usage' AND u.status = 'approved' AND u.effective_until IS NULL
)"""

LATE_REVIEW_SQL: Final = """c.review_due_at < (
    SELECT date_trunc('day', CAST(:now AS timestamptz) AT TIME ZONE y.timezone)
           AT TIME ZONE y.timezone
    FROM identity.plant y
    WHERE y.organization_id = c.organization_id AND y.plant_id = c.plant_id)"""
"""¿Está atrasada la revisión del control temporal ``c``? (A-143). La fecha es el inicio de un día
de la planta: ese día toca, y está a tiempo hasta que acaba; atrasada es desde el siguiente."""
