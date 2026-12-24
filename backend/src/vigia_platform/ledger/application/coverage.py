"""``CoveragePort``: línea de tiempo de cobertura de una zona y su estado en un instante.

LC-NUC-17 ``ledger.coverage``.

Operaciones del puerto (business-logic-model §7 y §10.1; PAT-NUC-REN-04):

- ``linea_de_tiempo(context, zone_id, period)``: la partición exacta de ``[from, to)`` en tramos
  de estado compuesto, la capa ``node_report`` sin componer y el resumen. El periodo tiene como
  mucho **31 días** (``PeriodTooLong``, ``period_too_long``): U-04 y U-05 piden por tramos y
  concatenan (PR-NUC-51).
- ``estado_en(context, zone_id, instant)``: el compuesto en un instante (lo que U-04 adjunta a
  cada hallazgo por su ``node_time.started_at``), con lecturas puntuales por índice: la
  asignación vigente, la última compuerta, la comunicación del nodo (``CommunicationState`` o, si
  el instante es anterior a ella, la última declaración que ya regía) y el último tramo ``zone``
  del nodo.

La composición es la función pura de ``ledger.domain.coverage``; aquí solo se cargan sus entradas
de ``ledger.ledger_record`` (``observability_event_received``, ``gate_state_changed`` y
``node_communication_state_changed``, con los campos del contrato y de U-03), de
``identity.zone_node_assignment`` y de ``ledger.communication_state``. De la historia se carga solo
lo que puede influir en el periodo: por sujeto, el último inicio de tramo anterior a ``from`` y
los del periodo con sus cierres; por capa de plataforma, la última declaración anterior y las del
periodo. El estado compuesto y el resumen solo dependen de los eventos de sujeto ``zone``: para
ellos se leen, por su índice parcial, los del periodo y el tramo que regía al empezar (O-83), o el
que rige en el instante (O-79), sea cual sea la historia de los demás sujetos. Solo quien pide la
capa del nodo de **todos** los sujetos (``all_subjects``) recorre la historia entera de la zona.
Sin caché: un cierre huérfano tardío puede cambiar un periodo ya consultado y la verdad es siempre
el expediente.

**Alcance.** La seguridad a nivel de fila limita a la organización del contexto; además la zona
tiene que estar en ``allowed_scopes`` (la organización entera, su planta o ella misma). Una zona
que no existe o está fuera del alcance lanza ``CoverageZoneNotFound`` (``not_found``, nunca
``forbidden``). Qué **rol** puede consultar la cobertura lo decide ``authorize`` en la ruta
(TASK-137).

**Auditoría** (BR-NUC-59): cada consulta válida escribe exactamente una entrada
``coverage_read`` en la misma transacción que las lecturas, con la zona y el periodo o el
instante pedidos; también la de una zona no encontrada (``result_count`` 0, sin planta ni zona en
el alcance de la entrada). Una consulta inválida (``CoverageInputInvalid``) o demasiado larga
(``PeriodTooLong``) no consulta ni audita nada.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol, cast

from pydantic import JsonValue
from sqlalchemy import text
from sqlalchemy.engine import Row

from vigia_platform.ledger.application.audit_writer import AuditOperation, AuditWriter
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.ledger.domain.coverage import (
    AssignmentInput,
    CommunicationInput,
    CommunicationState,
    CoverageInputInvalid,
    CoverageInputs,
    CoverageInterval,
    CoveragePeriod,
    CoverageStatus,
    CoverageSummary,
    EventPhase,
    GateInput,
    ObservabilityInput,
    PeriodTooLong,
    Subject,
    ZoneMode,
    check_period,
    compose_timeline,
    state_at,
)
from vigia_platform.shared.clock import Clock, SystemClock
from vigia_platform.shared.context import (
    ActorKind,
    ActorUnit,
    ContextAbsent,
    ContextOrigin,
    ScopeContext,
    ScopeLevel,
    repository,
)
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability.metrics import Operation, PlatformMetrics, get_metrics

__all__ = [
    "CoverageInputInvalid",
    "CoveragePeriod",
    "CoveragePort",
    "CoverageService",
    "CoverageTimeline",
    "CoverageZoneNotFound",
    "PeriodTooLong",
]

OBSERVABILITY_TYPE: Final = "observability_event_received"
GATE_TYPE: Final = "gate_state_changed"
COMMUNICATION_TYPE: Final = "node_communication_state_changed"


class CoverageZoneNotFound(LookupError):
    """La zona no existe o está fuera del alcance: la interfaz responde ``not_found``."""

    code: Final = "not_found"

    def __init__(self) -> None:
        super().__init__("zona no encontrada")


@dataclass(frozen=True, slots=True)
class CoverageTimeline:
    """``CoverageTimeline`` (domain-entities §3.8)."""

    organization_id: uuid.UUID
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    period: CoveragePeriod
    intervals: tuple[CoverageInterval, ...]
    node_intervals: tuple[CoverageInterval, ...]
    """La capa del nodo sin componer: los tramos del sujeto ``zone`` o, si la consulta pidió
    ``all_subjects``, los de todos los sujetos. ``intervals`` y ``summary`` son los mismos."""
    summary: CoverageSummary


class CoveragePort(Protocol):
    """El puerto que consumen U-04 y U-05 (business-logic-model §10.1)."""

    async def linea_de_tiempo(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: CoveragePeriod,
        *,
        all_subjects: bool = False,
        statement_timeout: timedelta | None = None,
    ) -> CoverageTimeline: ...

    async def estado_en(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        instant: datetime,
        *,
        statement_timeout: timedelta | None = None,
    ) -> CoverageStatus: ...


# --- Sentencias -------------------------------------------------------------------------------
#
# Las marcas se truncan al milisegundo en la base igual que en la composición, para que los
# límites y los desempates por ``(marca, identificador)`` coincidan.

_STATEMENT_TIMEOUT: Final = text("SELECT set_config('statement_timeout', :milliseconds, true)")
"""``SET LOCAL``: se deshace con la transacción y la conexión vuelve al pool como estaba."""

_ZONE: Final = text(
    "SELECT z.plant_id FROM identity.zone AS z"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id"
)

_ASSIGNMENTS_IN_PERIOD: Final = text(
    "SELECT a.assignment_id, a.node_id, a.assigned_at, a.unassigned_at"
    " FROM identity.zone_node_assignment AS a"
    " WHERE a.organization_id = :organization_id AND a.zone_id = :zone_id"
    " AND date_trunc('milliseconds', a.assigned_at) < CAST(:period_end AS timestamptz)"
    " AND (a.unassigned_at IS NULL"
    " OR date_trunc('milliseconds', a.unassigned_at) > CAST(:period_start AS timestamptz))"
)

_ASSIGNMENT_AT: Final = text(
    "SELECT a.assignment_id, a.node_id, a.assigned_at, a.unassigned_at"
    " FROM identity.zone_node_assignment AS a"
    " WHERE a.organization_id = :organization_id AND a.zone_id = :zone_id"
    " AND date_trunc('milliseconds', a.assigned_at) <= CAST(:instant AS timestamptz)"
    " AND (a.unassigned_at IS NULL"
    " OR date_trunc('milliseconds', a.unassigned_at) > CAST(:instant AS timestamptz))"
    " ORDER BY date_trunc('milliseconds', a.assigned_at) DESC, a.assignment_id DESC"
    " LIMIT 1"
)

_GATES_IN_PERIOD: Final = text(
    "WITH g AS ("
    " SELECT r.record_id, r.content_json ->> 'resulting_mode' AS resulting_mode,"
    " date_trunc('milliseconds', coalesce(r.occurred_at, r.received_at)) AS changed_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'gate_state_changed')"
    " (SELECT record_id, resulting_mode, changed_at FROM g"
    " WHERE changed_at <= CAST(:period_start AS timestamptz)"
    " ORDER BY changed_at DESC, record_id DESC LIMIT 1)"
    " UNION ALL"
    " (SELECT record_id, resulting_mode, changed_at FROM g"
    " WHERE changed_at > CAST(:period_start AS timestamptz)"
    " AND changed_at < CAST(:period_end AS timestamptz))"
)

_GATE_AT: Final = text(
    "SELECT r.record_id, r.content_json ->> 'resulting_mode' AS resulting_mode,"
    " date_trunc('milliseconds', coalesce(r.occurred_at, r.received_at)) AS changed_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'gate_state_changed'"
    " AND date_trunc('milliseconds', coalesce(r.occurred_at, r.received_at))"
    " <= CAST(:instant AS timestamptz)"
    " ORDER BY changed_at DESC, r.record_id DESC LIMIT 1"
)

_COMMUNICATION_IN_PERIOD: Final = text(
    "WITH c AS ("
    " SELECT r.record_id, r.scope_node_id AS node_id, r.content_json ->> 'state' AS state,"
    " date_trunc('milliseconds', CAST(r.content_json ->> 'since' AS timestamptz)) AS since,"
    " date_trunc('milliseconds', CAST(r.content_json ->> 'last_heartbeat_at' AS timestamptz))"
    " AS last_heartbeat_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id IS NULL"
    " AND r.record_type = 'node_communication_state_changed'"
    " AND r.scope_node_id = ANY(CAST(:node_ids AS uuid[]))),"
    " e AS (SELECT c.*, CASE WHEN c.state = 'mute' AND c.last_heartbeat_at IS NOT NULL"
    " THEN c.last_heartbeat_at ELSE c.since END AS effective FROM c)"
    " (SELECT DISTINCT ON (node_id) record_id, node_id, state, since, last_heartbeat_at FROM e"
    " WHERE effective <= CAST(:period_start AS timestamptz)"
    " ORDER BY node_id, since DESC, record_id DESC)"
    " UNION ALL"
    " (SELECT record_id, node_id, state, since, last_heartbeat_at FROM e"
    " WHERE effective > CAST(:period_start AS timestamptz)"
    " AND effective < CAST(:period_end AS timestamptz))"
)

_COMMUNICATION_STATE: Final = text(
    "SELECT s.source_record_id AS record_id, s.node_id, s.state, s.since, s.last_heartbeat_at"
    " FROM ledger.communication_state AS s"
    " WHERE s.organization_id = :organization_id AND s.node_id = :node_id"
)

_COMMUNICATION_AT: Final = text(
    "WITH c AS ("
    " SELECT r.record_id, r.scope_node_id AS node_id, r.content_json ->> 'state' AS state,"
    " date_trunc('milliseconds', CAST(r.content_json ->> 'since' AS timestamptz)) AS since,"
    " date_trunc('milliseconds', CAST(r.content_json ->> 'last_heartbeat_at' AS timestamptz))"
    " AS last_heartbeat_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id IS NULL"
    " AND r.record_type = 'node_communication_state_changed'"
    " AND r.scope_node_id = :node_id)"
    " SELECT record_id, node_id, state, since, last_heartbeat_at FROM c"
    " WHERE CASE WHEN state = 'mute' AND last_heartbeat_at IS NOT NULL"
    " THEN last_heartbeat_at ELSE since END <= CAST(:instant AS timestamptz)"
    " ORDER BY since DESC, record_id DESC LIMIT 1"
)

# Eventos de la zona con los campos del contrato; ``starter`` marca las aperturas y los cierres
# huérfanos (sin apertura de la zona con ese ``event_id``), que son los que inician un tramo.
#
# Coste lineal en la historia de la zona (VIG-91, seguimiento de VIG-64): ``ev`` proyecta de cada
# evento solo lo que decide la elección (identificadores, fase, sujeto y ``started_at``); los
# huérfanos salen de una antirreunión con las aperturas (por tabla hash, que se reparte en lotes si
# no cabe en ``work_mem``: un ``NOT EXISTS`` sobre la CTE pasaba a recorrerla por fila, cuadrático,
# en cuanto la historia dejaba de caber); y solo de los eventos elegidos se leen todos los campos,
# por clave primaria. La historia se sigue leyendo entera: un índice sobre ``content_json`` no
# sirve como condición de índice bajo la seguridad a nivel de fila (``->>`` no es ``LEAKPROOF``).
#
# ``events`` devuelve los elegidos con todos sus campos junto al primer reporte de la zona (el
# ``started_at`` más antiguo de su historia), en la misma pasada: siempre sale al menos una fila,
# con ``record_id`` nulo si no se eligió ningún evento.
#
# Solo se usa con ``all_subjects``: el último tramo anterior de **cada** sujeto no se puede acotar
# sin conocer los sujetos. Todo lo demás lee ``_ZONE_IN_PERIOD``.
_OBSERVABILITY_IN_PERIOD: Final = text(
    "WITH ev AS MATERIALIZED ("
    " SELECT r.record_id, r.received_at,"
    " r.content_json ->> 'event_id' AS event_key,"
    " r.content_json ->> 'opened_event_id' AS opened_key,"
    " r.content_json ->> 'phase' AS phase,"
    " r.content_json -> 'subject' AS subject,"
    " CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'),"
    " opened AS (SELECT DISTINCT event_key FROM ev WHERE phase = 'opened'),"
    " marked AS (SELECT ev.*, (ev.phase = 'opened' OR o.event_key IS NULL) AS starter"
    " FROM ev LEFT JOIN opened AS o ON o.event_key = ev.opened_key),"
    " chosen AS ("
    " (SELECT record_id, received_at, event_key, phase FROM marked WHERE starter"
    " AND started_at >= CAST(:period_start AS timestamptz)"
    " AND started_at < CAST(:period_end AS timestamptz))"
    " UNION ALL"
    " (SELECT DISTINCT ON (subject) record_id, received_at, event_key, phase FROM marked"
    " WHERE starter AND started_at < CAST(:period_start AS timestamptz)"
    " ORDER BY subject, started_at DESC, CAST(event_key AS uuid) DESC)),"
    " picked AS ("
    " SELECT record_id, received_at FROM chosen"
    " UNION ALL"
    " SELECT m.record_id, m.received_at FROM marked AS m"
    " JOIN chosen AS c ON c.phase = 'opened' AND m.opened_key = c.event_key"
    " WHERE NOT m.starter),"
    " events AS (SELECT r.record_id,"
    " CAST(r.content_json ->> 'event_id' AS uuid) AS event_id,"
    " r.content_json -> 'subject' ->> 'kind' AS subject_kind,"
    " CAST(r.content_json -> 'subject' ->> 'camera_id' AS uuid) AS camera_id,"
    " CAST(r.content_json -> 'subject' ->> 'signal_id' AS uuid) AS signal_id,"
    " r.content_json ->> 'phase' AS phase, r.content_json ->> 'state' AS state,"
    " ARRAY(SELECT jsonb_array_elements_text(r.content_json -> 'causes')) AS causes,"
    " CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at,"
    " CAST(r.content_json ->> 'ended_at' AS timestamptz) AS ended_at,"
    " CAST(r.content_json ->> 'opened_event_id' AS uuid) AS opened_event_id,"
    " CAST(r.content_json -> 'node_time' -> 'clock' ->> 'offset_ms' AS bigint)"
    " AS clock_offset_ms"
    " FROM picked AS p JOIN ledger.ledger_record AS r"
    " ON r.record_id = p.record_id AND r.received_at = p.received_at"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received')"
    " SELECT f.first_report_at, e.* FROM (SELECT min(started_at) AS first_report_at FROM ev)"
    " AS f LEFT JOIN events AS e ON true"
)

# Los tramos del sujeto ``zone``, **sin releer la historia** (O-79 en un instante, O-83 en un
# periodo: 217 011 eventos en una zona, casi todos de ``signal_reader``).
#
# Se apoyan en que ``occurred_at`` de estos registros **es** su ``started_at``, que es lo que
# escribe ``fleet.application.ingest``, su único escritor (nunca nulo), y en el índice parcial
# ``ledger_record_zone_observability`` (nuc_0053), que solo tiene los eventos de sujeto ``zone`` en
# orden de ``occurred_at``: los de los demás sujetos no se tocan. Bajo la seguridad a nivel de fila
# un filtro sobre ``content_json`` no puede ser condición de índice, pero sí el predicado de un
# índice parcial, y por eso las sentencias lo repiten literal. Sin ese índice dan lo mismo, más
# despacio.
#
# - ``walk`` recorre hacia atrás desde el instante (o desde el inicio del periodo, excluido), en
#   tandas de 64 eventos de zona, y para en la tanda que tiene un iniciador. La tanda se corta por
#   la marca del evento 64, no por el propio evento: los empatados con él entran en la misma tanda.
#   Un solo recorrido con ``LIMIT 1`` sobre el filtro no vale: el planificador no sabe lo selectivo
#   que es un filtro sobre ``content_json``, calcula que tendrá que leerlo todo y lee y ordena la
#   historia. Por lo mismo se ejecutan tras ``_INDEX_ORDER``.
# - ``chosen`` desempata por ``event_id`` entre los iniciadores de ese mismo milisegundo.
# - Un cierre es huérfano si la clave de idempotencia de su apertura (``source_key`` =
#   ``event_id``) no lleva a una apertura **de la zona**: una lectura por clave primaria por cierre,
#   llegue cuando llegue la apertura. La subconsulta es escalar para que nunca pase a una tabla hash
#   sobre toda la organización.
# - Los cierres de una apertura llevan su mismo ``started_at`` (aunque lleguen meses después), así
#   que están en el tramo ya recorrido. También se ve todo cierre que empiece después que su
#   apertura y pueda terminar el tramo antes del final pedido. Quedan fuera los que digan empezar
#   antes que su apertura (incoherente), los que digan empezar después del final (no cambian el
#   estado: solo faltaría su registro en ``source_record_ids``) y los de otro sujeto que el de su
#   apertura; ni el nodo ni los generadores de U-01 los producen. Un cierre que falta alarga un
#   tramo, nunca lo borra.
#
# ``_ZONE_IN_PERIOD`` añade a ese tramo previo los del periodo: todas las aperturas, los cierres
# huérfanos y los cierres de una apertura elegida (la previa o una de zona del periodo). Un cierre
# cuya apertura existe pero no se eligió se descarta, como antes: si se entregara sin ella, la
# composición lo tomaría por huérfano. Todo en **una** sentencia: con dos, una apertura que se
# confirmara entre las dos dejaría su cierre sin apertura. ``read_from`` se calcula aparte porque,
# bajo la seguridad a nivel de fila, un ``coalesce`` en la comparación no sería condición de índice.
_INDEX_ORDER: Final = text(
    "SELECT set_config('enable_sort', 'off', true), set_config('jit', 'off', true)"
)
"""``SET LOCAL``: el orden lo da el índice y no una ordenación. Sin ``jit``, porque el planificador
penaliza con un coste enorme la ordenación que sí hace falta (el desempate, de unas filas) y por ese
coste compilaría la sentencia, que tarda segundos."""

_ZONE_STARTER_AT: Final = text(
    "WITH RECURSIVE walk AS ("
    " SELECT CAST(:instant AS timestamptz) + interval '1 millisecond' AS reached_at,"
    " CAST(NULL AS timestamptz) AS found_at"
    " UNION ALL"
    " SELECT b.reached_at, (SELECT max(r.occurred_at) FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at >= b.reached_at AND r.occurred_at < w.reached_at"
    " AND (r.content_json ->> 'phase' = 'opened' OR (SELECT o.record_id"
    " FROM ledger.record_source_key AS k JOIN ledger.ledger_record AS o"
    " ON o.record_id = k.record_id AND o.received_at = k.received_at"
    " WHERE k.organization_id = :organization_id"
    " AND k.record_type = 'observability_event_received'"
    " AND k.source_key = r.content_json ->> 'opened_event_id'"
    " AND o.organization_id = :organization_id AND o.scope_zone_id = :zone_id"
    " AND o.record_type = 'observability_event_received'"
    " AND o.content_json ->> 'phase' = 'opened') IS NULL))"
    " FROM walk AS w CROSS JOIN LATERAL (SELECT min(n.occurred_at) AS reached_at"
    " FROM (SELECT r.occurred_at FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at < w.reached_at"
    " ORDER BY r.occurred_at DESC LIMIT 64) AS n) AS b"
    " WHERE w.found_at IS NULL AND b.reached_at IS NOT NULL),"
    " latest AS MATERIALIZED ("
    " SELECT date_trunc('milliseconds', max(found_at)) AS started_ms FROM walk),"
    " chosen AS MATERIALIZED ("
    " SELECT r.record_id, r.content_json"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at >= (SELECT started_ms FROM latest)"
    " AND r.occurred_at < (SELECT started_ms FROM latest) + interval '1 millisecond'"
    " AND (r.content_json ->> 'phase' = 'opened' OR (SELECT o.record_id"
    " FROM ledger.record_source_key AS k JOIN ledger.ledger_record AS o"
    " ON o.record_id = k.record_id AND o.received_at = k.received_at"
    " WHERE k.organization_id = :organization_id"
    " AND k.record_type = 'observability_event_received'"
    " AND k.source_key = r.content_json ->> 'opened_event_id'"
    " AND o.organization_id = :organization_id AND o.scope_zone_id = :zone_id"
    " AND o.record_type = 'observability_event_received'"
    " AND o.content_json ->> 'phase' = 'opened') IS NULL)"
    " ORDER BY CAST(r.content_json ->> 'event_id' AS uuid) DESC LIMIT 1),"
    " picked AS ("
    " SELECT record_id, content_json FROM chosen"
    " UNION ALL"
    " SELECT r.record_id, r.content_json FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at >= (SELECT started_ms FROM latest)"
    " AND r.occurred_at < CAST(:instant AS timestamptz) + interval '1 millisecond'"
    " AND r.content_json ->> 'phase' = 'closed'"
    " AND r.content_json ->> 'opened_event_id'"
    " = (SELECT c.content_json ->> 'event_id' FROM chosen AS c"
    " WHERE c.content_json ->> 'phase' = 'opened')),"
    " events AS (SELECT r.record_id,"
    " CAST(r.content_json ->> 'event_id' AS uuid) AS event_id,"
    " r.content_json -> 'subject' ->> 'kind' AS subject_kind,"
    " CAST(r.content_json -> 'subject' ->> 'camera_id' AS uuid) AS camera_id,"
    " CAST(r.content_json -> 'subject' ->> 'signal_id' AS uuid) AS signal_id,"
    " r.content_json ->> 'phase' AS phase, r.content_json ->> 'state' AS state,"
    " ARRAY(SELECT jsonb_array_elements_text(r.content_json -> 'causes')) AS causes,"
    " CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at,"
    " CAST(r.content_json ->> 'ended_at' AS timestamptz) AS ended_at,"
    " CAST(r.content_json ->> 'opened_event_id' AS uuid) AS opened_event_id,"
    " CAST(r.content_json -> 'node_time' -> 'clock' ->> 'offset_ms' AS bigint)"
    " AS clock_offset_ms"
    " FROM picked AS r)"
    " SELECT f.first_report_at, e.* FROM (SELECT (SELECT r.occurred_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received' AND r.occurred_at IS NOT NULL"
    " ORDER BY r.occurred_at LIMIT 1) AS first_report_at) AS f LEFT JOIN events AS e ON true"
)

_ZONE_IN_PERIOD: Final = text(
    "WITH RECURSIVE walk AS ("
    " SELECT CAST(:period_start AS timestamptz) AS reached_at,"
    " CAST(NULL AS timestamptz) AS found_at"
    " UNION ALL"
    " SELECT b.reached_at, (SELECT max(r.occurred_at) FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at >= b.reached_at AND r.occurred_at < w.reached_at"
    " AND (r.content_json ->> 'phase' = 'opened' OR (SELECT o.record_id"
    " FROM ledger.record_source_key AS k JOIN ledger.ledger_record AS o"
    " ON o.record_id = k.record_id AND o.received_at = k.received_at"
    " WHERE k.organization_id = :organization_id"
    " AND k.record_type = 'observability_event_received'"
    " AND k.source_key = r.content_json ->> 'opened_event_id'"
    " AND o.organization_id = :organization_id AND o.scope_zone_id = :zone_id"
    " AND o.record_type = 'observability_event_received'"
    " AND o.content_json ->> 'phase' = 'opened') IS NULL))"
    " FROM walk AS w CROSS JOIN LATERAL (SELECT min(n.occurred_at) AS reached_at"
    " FROM (SELECT r.occurred_at FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at < w.reached_at"
    " ORDER BY r.occurred_at DESC LIMIT 64) AS n) AS b"
    " WHERE w.found_at IS NULL AND b.reached_at IS NOT NULL),"
    " latest AS MATERIALIZED ("
    " SELECT date_trunc('milliseconds', max(found_at)) AS started_ms,"
    " coalesce(date_trunc('milliseconds', max(found_at)), CAST(:period_start AS timestamptz))"
    " AS read_from FROM walk),"
    " chosen AS MATERIALIZED ("
    " SELECT r.record_id, r.content_json"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at >= (SELECT started_ms FROM latest)"
    " AND r.occurred_at < (SELECT started_ms FROM latest) + interval '1 millisecond'"
    " AND (r.content_json ->> 'phase' = 'opened' OR (SELECT o.record_id"
    " FROM ledger.record_source_key AS k JOIN ledger.ledger_record AS o"
    " ON o.record_id = k.record_id AND o.received_at = k.received_at"
    " WHERE k.organization_id = :organization_id"
    " AND k.record_type = 'observability_event_received'"
    " AND k.source_key = r.content_json ->> 'opened_event_id'"
    " AND o.organization_id = :organization_id AND o.scope_zone_id = :zone_id"
    " AND o.record_type = 'observability_event_received'"
    " AND o.content_json ->> 'phase' = 'opened') IS NULL)"
    " ORDER BY CAST(r.content_json ->> 'event_id' AS uuid) DESC LIMIT 1),"
    " picked AS ("
    " SELECT record_id, content_json FROM chosen"
    " UNION ALL"
    " SELECT r.record_id, r.content_json FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received'"
    " AND r.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND r.occurred_at >= (SELECT read_from FROM latest)"
    " AND r.occurred_at < CAST(:period_end AS timestamptz)"
    " AND CASE WHEN r.content_json ->> 'phase' = 'opened'"
    " THEN r.occurred_at >= CAST(:period_start AS timestamptz)"
    " WHEN r.content_json ->> 'opened_event_id'"
    " = (SELECT c.content_json ->> 'event_id' FROM chosen AS c"
    " WHERE c.content_json ->> 'phase' = 'opened') THEN true"
    " WHEN r.occurred_at < CAST(:period_start AS timestamptz) THEN false"
    " ELSE coalesce((SELECT o.content_json -> 'subject' ->> 'kind' = 'zone'"
    " AND o.occurred_at >= CAST(:period_start AS timestamptz)"
    " AND o.occurred_at < CAST(:period_end AS timestamptz)"
    " FROM ledger.record_source_key AS k JOIN ledger.ledger_record AS o"
    " ON o.record_id = k.record_id AND o.received_at = k.received_at"
    " WHERE k.organization_id = :organization_id"
    " AND k.record_type = 'observability_event_received'"
    " AND k.source_key = r.content_json ->> 'opened_event_id'"
    " AND o.organization_id = :organization_id AND o.scope_zone_id = :zone_id"
    " AND o.record_type = 'observability_event_received'"
    " AND o.content_json ->> 'phase' = 'opened'), true) END),"
    " events AS (SELECT r.record_id,"
    " CAST(r.content_json ->> 'event_id' AS uuid) AS event_id,"
    " r.content_json -> 'subject' ->> 'kind' AS subject_kind,"
    " CAST(r.content_json -> 'subject' ->> 'camera_id' AS uuid) AS camera_id,"
    " CAST(r.content_json -> 'subject' ->> 'signal_id' AS uuid) AS signal_id,"
    " r.content_json ->> 'phase' AS phase, r.content_json ->> 'state' AS state,"
    " ARRAY(SELECT jsonb_array_elements_text(r.content_json -> 'causes')) AS causes,"
    " CAST(r.content_json ->> 'started_at' AS timestamptz) AS started_at,"
    " CAST(r.content_json ->> 'ended_at' AS timestamptz) AS ended_at,"
    " CAST(r.content_json ->> 'opened_event_id' AS uuid) AS opened_event_id,"
    " CAST(r.content_json -> 'node_time' -> 'clock' ->> 'offset_ms' AS bigint)"
    " AS clock_offset_ms"
    " FROM picked AS r)"
    " SELECT f.first_report_at, e.* FROM (SELECT (SELECT r.occurred_at"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id AND r.scope_zone_id = :zone_id"
    " AND r.record_type = 'observability_event_received' AND r.occurred_at IS NOT NULL"
    " ORDER BY r.occurred_at LIMIT 1) AS first_report_at) AS f LEFT JOIN events AS e ON true"
)


# --- Conversión de filas ------------------------------------------------------------------------


def _id(value: uuid.UUID) -> uuid.UUID:
    """``uuid.UUID`` exacto (asyncpg devuelve una subclase propia)."""
    return uuid.UUID(int=value.int)


def _optional_id(value: uuid.UUID | None) -> uuid.UUID | None:
    return None if value is None else _id(value)


def _observability(row: Row[Any]) -> ObservabilityInput:
    return ObservabilityInput(
        record_id=_id(row.record_id),
        event_id=_id(row.event_id),
        subject=Subject(
            kind=row.subject_kind,
            camera_id=_optional_id(row.camera_id),
            signal_id=_optional_id(row.signal_id),
        ),
        phase=EventPhase(row.phase),
        state=row.state,
        causes=tuple(row.causes),
        started_at=row.started_at,
        ended_at=row.ended_at,
        opened_event_id=_optional_id(row.opened_event_id),
        clock_offset_ms=None if row.clock_offset_ms is None else int(row.clock_offset_ms),
    )


def _events(
    rows: Sequence[Row[Any]],
) -> tuple[tuple[ObservabilityInput, ...], datetime | None]:
    """Los eventos elegidos y el primer reporte de la zona (siempre llega al menos una fila)."""
    events = tuple(_observability(row) for row in rows if row.record_id is not None)
    return events, rows[0].first_report_at if rows else None


def _communication(row: Row[Any]) -> CommunicationInput:
    return CommunicationInput(
        record_id=_id(row.record_id),
        node_id=_id(row.node_id),
        state=CommunicationState(row.state),
        since=row.since,
        last_heartbeat_at=row.last_heartbeat_at,
    )


def _gate(row: Row[Any]) -> GateInput:
    return GateInput(
        record_id=_id(row.record_id), at=row.changed_at, resulting_mode=ZoneMode(row.resulting_mode)
    )


def _assignment(row: Row[Any]) -> AssignmentInput:
    return AssignmentInput(
        assignment_id=_id(row.assignment_id),
        node_id=_id(row.node_id),
        assigned_at=row.assigned_at,
        unassigned_at=row.unassigned_at,
    )


def _effective(change: CommunicationInput) -> datetime:
    if change.state is CommunicationState.MUTE and change.last_heartbeat_at is not None:
        return change.last_heartbeat_at
    return change.since


def _stamp(moment: datetime) -> str:
    """Marca en UTC con milisegundos y ``Z`` (la forma del contrato), para la auditoría."""
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="milliseconds") + "Z"


def _require_context(context: object) -> ScopeContext:
    if not isinstance(context, ScopeContext):
        raise ContextAbsent()
    return context


def _zone_id(value: object) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise CoverageInputInvalid("zone_id debe ser uuid.UUID")
    return _id(value)


def _instant(value: object) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise CoverageInputInvalid("instant debe ser una marca con zona horaria")
    # Al milisegundo, como la composición.
    return value.replace(microsecond=value.microsecond - value.microsecond % 1000)


def _visible(context: ScopeContext, plant_id: uuid.UUID, zone_id: uuid.UUID) -> bool:
    # Los constructores de trabajo interno no tienen asignaciones de usuario. La consulta y
    # RLS ya fijan su organización; reconstrucción y proyección necesitan este puerto de U-02.
    if (
        context.actor.kind is ActorKind.SYSTEM
        and context.actor.unit is ActorUnit.U04
        and context.origin in {ContextOrigin.PERIODIC_ITERATION, ContextOrigin.OUTBOX_EVENT}
    ):
        return True
    for scope in context.allowed_scopes:
        if scope.scope_level is ScopeLevel.ORGANIZATION:
            if scope.scope_id == context.organization_id:
                return True
        elif scope.scope_level is ScopeLevel.PLANT:
            if scope.scope_id == plant_id:
                return True
        elif scope.scope_id == zone_id:
            return True
    return False


# --- El puerto ------------------------------------------------------------------------------------


@repository
class CoverageService:
    """``CoveragePort`` sobre PostgreSQL."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        audit: AuditWriter,
        clock: Clock | None = None,
        metrics: PlatformMetrics | None = None,
    ) -> None:
        self._database = database
        self._audit = audit
        self._clock = clock if clock is not None else SystemClock()
        self._metrics = metrics

    async def linea_de_tiempo(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: CoveragePeriod,
        *,
        all_subjects: bool = False,
        statement_timeout: timedelta | None = None,
    ) -> CoverageTimeline:
        """La línea de tiempo de la zona en ``period``; escribe una entrada ``coverage_read``.

        Con ``statement_timeout``, como ``estado_en``: la sentencia que lo supere la cancela el
        servidor y la transacción, que es solo de esta lectura, se revierte sin auditoría.

        El estado compuesto y el resumen no dependen de ``all_subjects``, que solo añade a
        ``node_intervals`` los tramos de cámaras, señales, reloj y cola y, para saber cuál regía
        al empezar, relee la historia de la zona entera (O-83).

        Mide ``operation_duration_ms`` con ``operation=ledger_timeline`` (NFR-NUC-01) al
        devolverla; una entrada inválida, una zona fuera del alcance o un fallo no se miden.
        """
        started = self._clock.monotonic()
        timeline = await self._timeline(
            context, zone_id, period, all_subjects, statement_timeout=statement_timeout
        )
        metrics = self._metrics if self._metrics is not None else get_metrics()
        metrics.record_operation(Operation.LEDGER_TIMELINE, self._clock.monotonic() - started)
        return timeline

    async def _timeline(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: CoveragePeriod,
        all_subjects: bool,
        *,
        statement_timeout: timedelta | None = None,
    ) -> CoverageTimeline:
        context = _require_context(context)
        zone = _zone_id(zone_id)
        check_period(period)  # CoverageInputInvalid o PeriodTooLong antes de tocar la base
        filters: dict[str, JsonValue] = {
            "zone_id": str(zone),
            "period_from": _stamp(period.start),
            "period_to": _stamp(period.end),
        }
        parameters = {
            "organization_id": context.organization_id,
            "zone_id": zone,
            "period_start": period.start,
            "period_end": period.end,
        }
        async with self._database.transaction(context) as transaction:
            if statement_timeout is not None:
                milliseconds = max(1, statement_timeout // timedelta(milliseconds=1))
                await transaction.execute(_STATEMENT_TIMEOUT, {"milliseconds": str(milliseconds)})
            plant_id = await self._visible_zone(transaction, context, zone)
            if plant_id is None:
                await self._audited(transaction, context, filters, None, None, 0)
                composition = None
            else:
                inputs = await self._period_inputs(transaction, parameters, all_subjects)
                composition = compose_timeline(inputs, period)
                await self._audited(
                    transaction, context, filters, plant_id, zone, len(composition.intervals)
                )
        if composition is None or plant_id is None:
            raise CoverageZoneNotFound()
        return CoverageTimeline(
            organization_id=context.organization_id,
            plant_id=plant_id,
            zone_id=zone,
            period=composition.period,
            intervals=composition.intervals,
            node_intervals=composition.node_intervals,
            summary=composition.summary,
        )

    async def estado_en(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        instant: datetime,
        *,
        statement_timeout: timedelta | None = None,
    ) -> CoverageStatus:
        """El compuesto de la zona en ``instant``; escribe una entrada ``coverage_read``.

        Con ``statement_timeout``, la sentencia que lo supere la cancela el servidor y sale
        ``TemporarilyUnavailable``: la transacción, que es solo de esta consulta, se revierte sin
        entrada de auditoría y la conexión vuelve sana al pool.
        """
        context = _require_context(context)
        zone = _zone_id(zone_id)
        moment = _instant(instant)
        filters: dict[str, JsonValue] = {"zone_id": str(zone), "instant": _stamp(moment)}
        parameters = {
            "organization_id": context.organization_id,
            "zone_id": zone,
            "instant": moment,
        }
        async with self._database.transaction(context) as transaction:
            if statement_timeout is not None:
                milliseconds = max(1, statement_timeout // timedelta(milliseconds=1))
                await transaction.execute(_STATEMENT_TIMEOUT, {"milliseconds": str(milliseconds)})
            plant_id = await self._visible_zone(transaction, context, zone)
            if plant_id is None:
                await self._audited(transaction, context, filters, None, None, 0)
                status = None
            else:
                inputs = await self._instant_inputs(transaction, parameters, moment)
                status = state_at(inputs, moment)
                await self._audited(transaction, context, filters, plant_id, zone, 1)
        if status is None:
            raise CoverageZoneNotFound()
        return status

    # --- Lecturas -----------------------------------------------------------------------------

    @staticmethod
    async def _visible_zone(
        transaction: Transaction, context: ScopeContext, zone_id: uuid.UUID
    ) -> uuid.UUID | None:
        row = (
            await transaction.execute(
                _ZONE, {"organization_id": context.organization_id, "zone_id": zone_id}
            )
        ).first()
        if row is None:
            return None
        plant_id = _id(row.plant_id)
        return plant_id if _visible(context, plant_id, zone_id) else None

    @staticmethod
    async def _rows(
        transaction: Transaction, statement: Any, parameters: dict[str, Any]
    ) -> Sequence[Row[Any]]:
        return (await transaction.execute(statement, parameters)).all()

    async def _period_inputs(
        self, transaction: Transaction, parameters: dict[str, Any], all_subjects: bool
    ) -> CoverageInputs:
        assignments = tuple(
            _assignment(row)
            for row in await self._rows(transaction, _ASSIGNMENTS_IN_PERIOD, parameters)
        )
        node_ids = sorted({assignment.node_id for assignment in assignments})
        communication: tuple[CommunicationInput, ...] = ()
        if node_ids:
            communication = tuple(
                _communication(row)
                for row in await self._rows(
                    transaction, _COMMUNICATION_IN_PERIOD, {**parameters, "node_ids": node_ids}
                )
            )
        gates = tuple(
            _gate(row) for row in await self._rows(transaction, _GATES_IN_PERIOD, parameters)
        )
        statement = _OBSERVABILITY_IN_PERIOD
        if not all_subjects:
            statement = _ZONE_IN_PERIOD
            await transaction.execute(_INDEX_ORDER)
        observability, first_report_at = _events(
            await self._rows(transaction, statement, parameters)
        )
        return CoverageInputs(
            observability=observability,
            communication=communication,
            gates=gates,
            assignments=assignments,
            first_report_at=first_report_at,
        )

    async def _instant_inputs(
        self, transaction: Transaction, parameters: dict[str, Any], moment: datetime
    ) -> CoverageInputs:
        assignments = tuple(
            _assignment(row) for row in await self._rows(transaction, _ASSIGNMENT_AT, parameters)
        )
        communication: tuple[CommunicationInput, ...] = ()
        if assignments:
            node = {**parameters, "node_id": assignments[0].node_id}
            current = await self._rows(transaction, _COMMUNICATION_STATE, node)
            # ``CommunicationState`` es la última declaración del nodo: si ya regía en el
            # instante, es la respuesta; si no, la última declaración que regía entonces.
            projected = tuple(_communication(row) for row in current)
            if projected and _effective(projected[0]) <= moment:
                communication = projected
            else:
                communication = tuple(
                    _communication(row)
                    for row in await self._rows(transaction, _COMMUNICATION_AT, node)
                )
        gates = tuple(_gate(row) for row in await self._rows(transaction, _GATE_AT, parameters))
        await transaction.execute(_INDEX_ORDER)
        observability, first_report_at = _events(
            await self._rows(transaction, _ZONE_STARTER_AT, parameters)
        )
        return CoverageInputs(
            observability=observability,
            communication=communication,
            gates=gates,
            assignments=assignments,
            first_report_at=first_report_at,
        )

    async def _audited(
        self,
        transaction: Transaction,
        context: ScopeContext,
        filters: dict[str, JsonValue],
        plant_id: uuid.UUID | None,
        zone_id: uuid.UUID | None,
        result_count: int,
    ) -> None:
        await self._audit.append(
            context,
            AuditOperation.COVERAGE_READ,
            plant_id=plant_id,
            zone_id=zone_id,
            filters=filters,
            result_count=result_count,
            transaction=transaction,
        )


class UnauditedCoverage(CoverageService):
    """La misma línea de tiempo que ``CoverageService``, **sin** la entrada ``coverage_read``.

    Solo para ``vigia-admin check-exposure-coherence`` (A-154, E3; R-EXP-14): un diagnóstico del
    operador que corre entero en transacciones ``READ ONLY`` y no escribe nada, tampoco en la
    auditoría (la escritura fallaría). No sirve la cobertura a ninguna persona ni a ninguna ruta:
    quien se la enseña a alguien usa ``CoverageService``, que audita cada consulta (BR-NUC-59).

    No está en ``__all__`` a propósito, y ``tests/unit/test_unaudited_coverage_boundary.py`` exige
    que solo la nombren este módulo y ``accreditation.coherence.reader``: usarla en otro sitio,
    por ejemplo en una ruta, deja de auditar la cobertura.
    """

    def __init__(self, *, database: LedgerDatabase, clock: Clock | None = None) -> None:
        # Sin escritor: ``_audited`` no escribe, así que nunca se usa.
        super().__init__(database=database, audit=cast(AuditWriter, None), clock=clock)

    async def _audited(
        self,
        transaction: Transaction,
        context: ScopeContext,
        filters: dict[str, JsonValue],
        plant_id: uuid.UUID | None,
        zone_id: uuid.UUID | None,
        result_count: int,
    ) -> None:
        """No escribe nada: es la lectura del comprobador de solo lectura."""
        return None
