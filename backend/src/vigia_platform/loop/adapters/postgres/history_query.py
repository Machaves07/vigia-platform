"""La consulta del histórico de lo cerrado (TASK-586; O-11; LC-LAZ-05; BR-LAZ-01, 02, 09 y 12).

``ClosedFindingsQuery.page`` ejecuta **una sola sentencia** (sin contar la apertura del contexto
de la transacción) sobre la proyección ``loop.finding_state`` y devuelve, en una fila, tres listas
``jsonb``:

- ``items``: la página de los hallazgos ``closed`` y ``discarded`` sobre su **índice parcial**
  propio, ``finding_state_closed`` (``laz_0044``; el de la bandeja, ``finding_state_inbox``, solo
  cubre los siete estados activos). La sentencia repite los dos estados como literal para que el
  planificador pueda usar el índice también con un plan genérico. Orden y corte por clave
  ``(occurred_at_bucket, finding_state_id)``, la más reciente primero, con ``limit + 1`` filas
  para saber si hay otra;
- ``zones``: los identificadores de las zonas consultadas que el alcance deja ver (para responder
  ``not_found`` a una zona pedida fuera de él, igual que a una inexistente);
- ``partitions``: el control de la proyección de cada planta consultada que no está ``healthy``,
  con el mismo cálculo que la bandeja (``rebuilding``, ``diverged`` o la frontera de ingesta
  atrasada, BR-LAZ-156): sus filas no se sirven hasta recuperar la proyección (DR-LAZ-01).

Cada fila de la página lleva además la exposición medida y la acción en corto (``list_facts``,
A-141).

``ClosedFindingsQuery.summary`` es la otra sentencia (A-141): cuántas hay de cada estado por zona, y
las de riesgo controlado **por día de la planta y zona**, que son cientos y nadie abre una a una:
los ``CONTROLLED_DAYS`` días más recientes que tienen alguna (o los anteriores a ``before``), con
cuántas y lo visto en marcha (A-139, ``exposure_ms``): los minutos que toca alguna de ellas y
ninguna otra observación (``accreditation.measured.compute.owner``: la de riesgo controlado cede el
minuto); en zona unipersonal no sale (BR-LAZ-06) y el día es el de la ventana. Cada día trae
también el huso de su planta y si la zona es unipersonal: su riesgo controlado **desde la serie
única** (A-154, E5) lo añade el servicio (``ClosedFindingsService.summary``), no esta sentencia.

**Sin auditoría de consulta** (BR-LAZ-09): la sentencia nunca lee el expediente; la ficha de vida
que abre cada fila sí se audita. **Alcance** (BR-LAZ-01): la seguridad a nivel de fila acota la
organización; las zonas son las del alcance de la sesión con ``findings.read`` y, de ellas, las
pedidas. **BR-LAZ-12**: solo filas con la compuerta de uso ``approved`` en el instante del hecho.

**Lo del ensayo** (``shared.trial``, A-152) no cuenta con lo terminado y se pide aparte: con
``trial``, la lista son **todos** los casos del ensayo, en cualquier estado, también los que
quedaron abiertos o sin responder. Sin él también salen, marcados, si lo que se pide (el periodo o
el mes de cierre) termina antes de la fecha desde la que cuenta su zona. El resumen los cuenta.

La sentencia es fija: los filtros ausentes viajan como ``NULL`` y se construye aquí, al importar,
con constantes (nunca con datos de la petición).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.loop.adapters.postgres.inbox_query import (
    InboxCursor,
    InboxFilters,
    SessionScope,
)
from vigia_platform.loop.adapters.postgres.list_facts import (
    ACTION_SQL,
    EXPOSURE_SQL,
    IN_ZONE_SQL,
    covers_sql,
)
from vigia_platform.loop.domain.enums import FindingLifecycleState
from vigia_platform.loop.domain.time_aggregation import MAX_WINDOW_MINUTES
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import counting_sql, trial_before_sql, trial_sql

__all__ = [
    "CLOSED_STATES",
    "CONTROLLED_DAYS",
    "ClosedFindingsQuery",
    "ClosedRows",
    "SummaryRows",
    "closed_findings_statement",
    "closed_summary_statement",
]

CLOSED_STATES: Final = (
    FindingLifecycleState.CLOSED,
    FindingLifecycleState.DISCARDED,
    FindingLifecycleState.CONTROLLED_RISK,
)
"""Los estados del histórico y del índice parcial ``finding_state_closed`` (laz_0044; desde
laz_0050 también ``controlled_risk``, TASK-619: un hallazgo de riesgo controlado se ve en la lista
con su estado, nunca como pendiente)."""

CONTROLLED_DAYS: Final = 7
"""Los días con riesgo controlado que da cada resumen; los anteriores, con ``before``."""

_STATES_SQL: Final = ", ".join(f"'{state.value}'" for state in CLOSED_STATES)
_OTHER_STATES_SQL: Final = ", ".join(
    f"'{state.value}'"
    for state in FindingLifecycleState
    if state is not FindingLifecycleState.CONTROLLED_RISK
)
"""Los de las demás observaciones, escritos uno a uno para que sirvan los índices parciales."""
_MARGIN_SQL: Final = f"interval '{MAX_WINDOW_MINUTES} minutes'"
"""Prefiltro por cubo del borde inferior del periodo, como la bandeja (``inbox_query``)."""

_TRIAL_SQL: Final = trial_sql("f", before="z.trial_before")

_SCOPE: Final = """
WITH zones AS (
    SELECT z.organization_id, z.plant_id, z.zone_id, @TRIAL_BEFORE@ AS trial_before
    FROM identity.zone z
    WHERE z.organization_id = :organization_id
      AND (CAST(:organization_wide AS boolean)
           OR z.plant_id = ANY(CAST(:scope_plant_ids AS uuid[]))
           OR z.zone_id = ANY(CAST(:scope_zone_ids AS uuid[])))
      AND (CAST(:zone_ids AS uuid[]) IS NULL OR z.zone_id = ANY(CAST(:zone_ids AS uuid[])))
),
partition_health AS MATERIALIZED (
    SELECT p.plant_id,
           CASE WHEN c.state IN ('rebuilding', 'diverged') THEN c.state
                WHEN COALESCE((
                    SELECT e.ledger_sequence FROM shared.outbox_event e
                    WHERE e.organization_id = :organization_id AND e.plant_id = p.plant_id
                      AND e.event_name IN ('finding_received', 'detection_for_review_received')
                      AND e.ledger_sequence IS NOT NULL
                    ORDER BY e.ledger_sequence DESC LIMIT 1
                ), 0) > COALESCE(c.ingestion_frontier, 0) THEN 'diverged'
                ELSE 'healthy' END AS state
    FROM (SELECT DISTINCT plant_id FROM zones) p
    LEFT JOIN loop.loop_projection_checkpoint c
      ON c.organization_id = :organization_id AND c.plant_id = p.plant_id
),
"""
_CLOSED_IN: Final = """(f.lifecycle_state = 'closed' AND f.closed_at IS NOT NULL
           AND to_char(f.closed_at AT TIME ZONE pl.timezone, 'YYYY-MM')
               = CAST(:closed_in AS text))"""
"""Se cerró en el mes ``:closed_in`` (``AAAA-MM``), en la hora de su planta. La misma condición en
la lista y en el resumen: cuentan lo mismo."""
_MONTH_BEFORE: Final = """(to_date(CAST(:closed_in AS text) || '-01', 'YYYY-MM-DD')
           + interval '1 month') AT TIME ZONE pl.timezone <= z.trial_before"""
"""El mes ``:closed_in`` terminó antes de que la zona empezara a contar: se ve entero."""
_FINISHED_STATES: Final = f"f.lifecycle_state IN ({_STATES_SQL})\n      AND NOT @TRIAL@"
"""Lo terminado que cuenta, con los estados como literal para el índice parcial."""
_FINISHED_OR_TRIAL: Final = f"""CASE WHEN @TRIAL@
           THEN CAST(:trial AS boolean)
                OR COALESCE(CAST(:period_to AS timestamptz) <= z.trial_before, false)
                OR COALESCE({_MONTH_BEFORE}, false)
           ELSE NOT CAST(:trial AS boolean) AND f.lifecycle_state IN ({_STATES_SQL}) END"""
"""Con lo del ensayo que se pidió, en cualquier estado."""

_TEMPLATE: Final = """@SCOPE@page AS (
    SELECT f.finding_state_id, f.plant_id, f.zone_id, f.subject_kind, f.subject_id,
           f.current_action_id, f.closed_at, f.family, f.tier, f.lifecycle_state,
           f.current_classification_outcome, f.current_reason_category,
           f.current_action_id IS NOT NULL AS has_action,
           f.has_signed_root_cause, f.single_occupancy_zone, f.aggregation_window_minutes,
           f.occurred_at_exact, f.occurred_at_bucket, @MARK@ AS trial
    FROM loop.finding_state f
    JOIN zones z
      ON f.organization_id = z.organization_id AND f.plant_id = z.plant_id
     AND f.zone_id = z.zone_id
    JOIN identity.plant pl
      ON pl.organization_id = f.organization_id AND pl.plant_id = f.plant_id
    WHERE f.organization_id = :organization_id
      AND @LISTED@
      AND f.zone_gate_status_at_event = 'approved'
      AND NOT EXISTS (SELECT 1 FROM partition_health h
                      WHERE h.plant_id = f.plant_id AND h.state <> 'healthy')
      AND (CAST(:closed_in AS text) IS NULL OR @CLOSED_IN@)
      AND (CAST(:lifecycle_states AS text[]) IS NULL
           OR f.lifecycle_state = ANY(CAST(:lifecycle_states AS text[])))
      AND (CAST(:family AS text) IS NULL OR f.family = CAST(:family AS text))
      AND (CAST(:tier AS text) IS NULL OR f.tier = CAST(:tier AS text))
      AND (CAST(:period_from AS timestamptz) IS NULL
           OR (f.occurred_at_bucket >= CAST(:period_from AS timestamptz) - @MARGIN@
               AND CASE WHEN f.single_occupancy_zone THEN f.occurred_at_bucket
                        ELSE f.occurred_at_exact END >= CAST(:period_from AS timestamptz)))
      AND (CAST(:period_to AS timestamptz) IS NULL
           OR (f.occurred_at_bucket < CAST(:period_to AS timestamptz)
               AND CASE WHEN f.single_occupancy_zone THEN f.occurred_at_bucket
                        ELSE f.occurred_at_exact END < CAST(:period_to AS timestamptz)))
      AND (CAST(:after_bucket AS timestamptz) IS NULL
           OR (f.occurred_at_bucket, f.finding_state_id)
              < (CAST(:after_bucket AS timestamptz), CAST(:after_id AS uuid)))
    ORDER BY f.occurred_at_bucket DESC, f.finding_state_id DESC
    LIMIT :limit
),
listed AS (
    SELECT p.*, @EXPOSURE@ AS exposure_ms, @IN_ZONE@ AS in_zone, @ACTION@ AS action
    FROM page p
)
SELECT
    (SELECT COALESCE(jsonb_agg(to_jsonb(p)
                               ORDER BY p.occurred_at_bucket DESC, p.finding_state_id DESC),
                     '[]'::jsonb)
       FROM listed p) AS items,
    (SELECT COALESCE(jsonb_agg(z.zone_id ORDER BY z.zone_id), '[]'::jsonb)
       FROM zones z) AS zones,
    (SELECT COALESCE(jsonb_agg(jsonb_build_object('plant_id', h.plant_id, 'state', h.state)
                               ORDER BY h.plant_id), '[]'::jsonb)
       FROM partition_health h WHERE h.state <> 'healthy') AS partitions
"""

_SUMMARY: Final = """@SCOPE@finished AS MATERIALIZED (
    SELECT f.plant_id, f.zone_id, f.lifecycle_state, f.subject_kind, f.subject_id,
           f.single_occupancy_zone, @TRIAL@ AS trial,
           @CLOSED_IN@ AND (NOT @TRIAL@ OR @MONTH_BEFORE@) AS closed_in_month,
           (CASE WHEN f.single_occupancy_zone
                 THEN date_bin(make_interval(mins => f.aggregation_window_minutes),
                               f.occurred_at_exact, TIMESTAMPTZ 'epoch')
                 ELSE f.occurred_at_exact END AT TIME ZONE pl.timezone)::date AS day,
           pl.timezone
    FROM loop.finding_state f
    JOIN zones z
      ON f.organization_id = z.organization_id AND f.plant_id = z.plant_id
     AND f.zone_id = z.zone_id
    JOIN identity.plant pl
      ON pl.organization_id = f.organization_id AND pl.plant_id = f.plant_id
    WHERE f.organization_id = :organization_id
      AND f.lifecycle_state IN (@STATES@)
      AND f.zone_gate_status_at_event = 'approved'
      AND NOT EXISTS (SELECT 1 FROM partition_health h
                      WHERE h.plant_id = f.plant_id AND h.state <> 'healthy')
      AND (CAST(:before AS date) IS NULL
           OR (f.lifecycle_state = 'controlled_risk'
               AND f.occurred_at_bucket < CAST(:before AS date) + interval '2 days'))
),
trials AS MATERIALIZED (
    SELECT f.zone_id, count(*) AS total
    FROM loop.finding_state f
    JOIN zones z
      ON f.organization_id = z.organization_id AND f.plant_id = z.plant_id
     AND f.zone_id = z.zone_id
    WHERE f.organization_id = :organization_id AND CAST(:before AS date) IS NULL
      AND EXISTS (SELECT 1 FROM zones d WHERE d.trial_before IS NOT NULL)
      AND f.occurred_at_bucket < z.trial_before AND @TRIAL@
      AND f.zone_gate_status_at_event = 'approved'
      AND NOT EXISTS (SELECT 1 FROM partition_health h
                      WHERE h.plant_id = f.plant_id AND h.state <> 'healthy')
    GROUP BY f.zone_id
),
earlier AS MATERIALIZED (
    SELECT DISTINCT f.day FROM finished f
    WHERE f.lifecycle_state = 'controlled_risk' AND NOT f.trial
      AND (CAST(:before AS date) IS NULL OR f.day < CAST(:before AS date))
    ORDER BY f.day DESC LIMIT @DAYS@ + 1
),
shown AS MATERIALIZED (SELECT e.day FROM earlier e ORDER BY e.day DESC LIMIT @DAYS@),
controlled AS MATERIALIZED (
    SELECT f.* FROM finished f JOIN shown s ON s.day = f.day
    WHERE f.lifecycle_state = 'controlled_risk' AND NOT f.trial
),
others AS MATERIALIZED (
    SELECT f.zone_id, o.started_at, o.ended_at
    FROM loop.finding_state f
    JOIN zones z
      ON f.organization_id = z.organization_id AND f.plant_id = z.plant_id
     AND f.zone_id = z.zone_id
    CROSS JOIN LATERAL (
        SELECT e.started_at, e.ended_at FROM loop.episode e
        WHERE e.organization_id = f.organization_id AND e.episode_id = f.subject_id
        OFFSET 0) o
    WHERE f.organization_id = :organization_id AND f.subject_kind = 'finding'
      AND f.lifecycle_state IN (@OTHER_STATES@)
      AND f.occurred_at_bucket >= (SELECT min(s.day) FROM shown s) - interval '2 days'
      AND f.occurred_at_bucket < (SELECT max(s.day) FROM shown s) + interval '2 days'
),
minutes AS (
    SELECT DISTINCT ON (c.zone_id, m.minute, m.node_id)
           c.zone_id, c.day, m.presence_running_ms
    FROM controlled c
    CROSS JOIN LATERAL (
        SELECT e.organization_id, e.plant_id, e.zone_id, e.started_at, e.ended_at
        FROM loop.episode e
        WHERE e.organization_id = :organization_id AND e.episode_id = c.subject_id
        OFFSET 0) e
    CROSS JOIN LATERAL (
        SELECT n.minute, n.node_id, n.presence_running_ms
        FROM fleet.zone_minute n
        WHERE n.organization_id = e.organization_id AND n.plant_id = e.plant_id
          AND n.zone_id = e.zone_id AND @COVERS@ AND n.presence_running_ms > 0
        OFFSET 0) m
    WHERE c.subject_kind = 'finding' AND NOT c.single_occupancy_zone
      AND NOT EXISTS (SELECT 1 FROM others o
                      WHERE o.zone_id = c.zone_id AND @OTHER_COVERS@)
    ORDER BY c.zone_id, m.minute, m.node_id, e.started_at
),
measured AS (
    SELECT m.zone_id, m.day, CAST(sum(m.presence_running_ms) AS bigint) AS exposure_ms
    FROM minutes m GROUP BY m.zone_id, m.day
),
days AS (
    SELECT c.day, c.plant_id, c.zone_id, count(*) AS total, e.exposure_ms,
           min(c.timezone) AS timezone, bool_or(c.single_occupancy_zone) AS single_occupancy,
           (SELECT d.counts_from FROM identity.zone d
             WHERE d.organization_id = :organization_id AND d.zone_id = c.zone_id) AS counts_from
    FROM controlled c
    LEFT JOIN measured e ON e.zone_id = c.zone_id AND e.day = c.day
    GROUP BY c.day, c.plant_id, c.zone_id, e.exposure_ms
)
SELECT
    (SELECT COALESCE(jsonb_agg(to_jsonb(t) ORDER BY t.zone_id, t.lifecycle_state), '[]'::jsonb)
       FROM (SELECT f.zone_id, f.lifecycle_state, count(*) AS total
               FROM finished f WHERE CAST(:before AS date) IS NULL AND NOT f.trial
              GROUP BY f.zone_id, f.lifecycle_state) t) AS totals,
    (SELECT COALESCE(jsonb_object_agg(t.zone_id, t.total), '{}'::jsonb) FROM trials t) AS trials,
    (SELECT COALESCE(jsonb_agg(to_jsonb(t) ORDER BY t.zone_id), '[]'::jsonb)
       FROM (SELECT f.zone_id, count(*) AS total FROM finished f WHERE f.closed_in_month
              GROUP BY f.zone_id) t) AS closed_in_month,
    (SELECT COALESCE(jsonb_agg(to_jsonb(d) ORDER BY d.day DESC, d.zone_id), '[]'::jsonb)
       FROM days d) AS days,
    (SELECT CASE WHEN count(*) > @DAYS@
                 THEN (SELECT min(s.day) FROM shown s) END FROM earlier) AS next_before,
    (SELECT COALESCE(jsonb_agg(jsonb_build_object('plant_id', h.plant_id, 'state', h.state)
                               ORDER BY h.plant_id), '[]'::jsonb)
       FROM partition_health h WHERE h.state <> 'healthy') AS partitions
"""


def closed_findings_statement(*, with_trial: bool = False, counting: bool = True) -> str:
    """La sentencia del histórico (solo constantes); ``with_trial``, la que puede traer lo del
    ensayo. Van aparte para que la de siempre siga en el índice parcial de lo terminado. Con
    ``counting=False`` (ninguna zona cuenta aún desde una fecha) el criterio es ``false``: no
    hay casos del ensayo y el plan no carga con él."""
    trial = _TRIAL_SQL if counting else "false"
    return (
        _TEMPLATE.replace("@SCOPE@", _SCOPE)
        .replace("@LISTED@", _FINISHED_OR_TRIAL if with_trial else _FINISHED_STATES)
        .replace("@MARK@", "@TRIAL@" if with_trial else "false")
        .replace("@MARGIN@", _MARGIN_SQL)
        .replace("@CLOSED_IN@", _CLOSED_IN)
        .replace("@EXPOSURE@", EXPOSURE_SQL)
        .replace("@IN_ZONE@", IN_ZONE_SQL)
        .replace("@ACTION@", ACTION_SQL)
        .replace("@TRIAL_BEFORE@", trial_before_sql("z"))
        .replace("@TRIAL@", trial)
    )


def closed_summary_statement(*, counting: bool = True) -> str:
    """La sentencia del resumen del histórico (solo constantes); ``counting`` como en
    ``closed_findings_statement``."""
    trial = _TRIAL_SQL if counting else "false"
    return (
        _SUMMARY.replace("@SCOPE@", _SCOPE)
        .replace("@STATES@", _STATES_SQL)
        .replace("@OTHER_STATES@", _OTHER_STATES_SQL)
        .replace("@DAYS@", str(CONTROLLED_DAYS))
        .replace("@CLOSED_IN@", _CLOSED_IN)
        .replace("@MONTH_BEFORE@", _MONTH_BEFORE)
        .replace("@TRIAL_BEFORE@", trial_before_sql("z"))
        .replace("@TRIAL@", trial)
        .replace("@COVERS@", covers_sql("n.minute", "e"))
        .replace("@OTHER_COVERS@", covers_sql("m.minute", "o"))
    )


_STATEMENT: Final = text(closed_findings_statement())
_WITH_TRIAL: Final = text(closed_findings_statement(with_trial=True))
_PLAIN: Final = text(closed_findings_statement(counting=False))
_DATED: Final = text(counting_sql())
"""¿Alguna zona de la organización cuenta ya desde una fecha? Sin ninguna, ningún caso es del
ensayo: la sentencia con lo del ensayo y la de siempre dan lo mismo que ``_PLAIN``, sin criterio."""


async def _dated(transaction: Transaction, organization_id: uuid.UUID, now: datetime) -> bool:
    """``_DATED``: una lectura de las zonas, nunca de los casos."""
    found = await transaction.execute(_DATED, {"organization_id": organization_id, "now": now})
    return bool(found.scalar())


_SUMMARY_STATEMENT: Final = text(closed_summary_statement())
_SUMMARY_PLAIN: Final = text(closed_summary_statement(counting=False))


@dataclass(frozen=True, slots=True)
class ClosedRows:
    """La fila única de la sentencia, ya decodificada."""

    items: tuple[dict[str, Any], ...]
    zone_ids: tuple[uuid.UUID, ...]
    partitions: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class SummaryRows:
    """La fila única del resumen, ya decodificada."""

    totals: tuple[dict[str, Any], ...]
    trials: dict[str, int]
    """Por zona, cuántos casos del ensayo hay, en cualquier estado; vacío con ``before``."""
    closed_in_month: tuple[dict[str, Any], ...]
    """Por zona, las que se cerraron en el mes pedido; vacía sin mes."""
    days: tuple[dict[str, Any], ...]
    next_before: date | None
    partitions: tuple[dict[str, Any], ...]


def _loaded(value: Any) -> list[Any]:
    loaded = json.loads(value) if isinstance(value, str | bytes) else value
    return list(loaded)


def _array(values: Sequence[uuid.UUID] | None) -> list[uuid.UUID] | None:
    return None if values is None else list(values)


@repository
class ClosedFindingsQuery:
    """La lectura del histórico dentro de la transacción (con contexto) del llamador."""

    async def page(
        self,
        transaction: Transaction,
        *,
        organization_id: uuid.UUID,
        scope: SessionScope,
        filters: InboxFilters,
        after: InboxCursor | None,
        limit: int,
        now: datetime,
        closed_in: str | None = None,
        trial: bool = False,
    ) -> ClosedRows:
        states = (
            None
            if filters.lifecycle_states is None
            else [state.value for state in filters.lifecycle_states]
        )
        # Lo del ensayo sale con el periodo o el mes de cierre, si alguna zona ya cuenta (A-152).
        counting = await _dated(transaction, organization_id, now)
        asked = filters.period_to is not None or closed_in is not None
        with_trial = trial or (asked and counting)
        result = await transaction.execute(
            _WITH_TRIAL if with_trial else _STATEMENT if counting else _PLAIN,
            {
                "organization_id": organization_id,
                "organization_wide": scope.organization_wide,
                "scope_plant_ids": _array(scope.plant_ids),
                "scope_zone_ids": _array(scope.zone_ids),
                "zone_ids": _array(filters.zone_ids),
                "lifecycle_states": states,
                "family": filters.family,
                "tier": filters.tier,
                "period_from": filters.period_from,
                "period_to": filters.period_to,
                "after_bucket": None if after is None else after.occurred_at_bucket,
                "after_id": None if after is None else after.finding_state_id,
                "limit": limit,
                "closed_in": closed_in,
                "now": now,
                **({"trial": trial} if with_trial else {}),
            },
        )
        row = result.one()
        return ClosedRows(
            items=tuple(dict(entry) for entry in _loaded(row.items)),
            zone_ids=tuple(uuid.UUID(str(zone)) for zone in _loaded(row.zones)),
            partitions=tuple(dict(entry) for entry in _loaded(row.partitions)),
        )

    async def summary(
        self,
        transaction: Transaction,
        *,
        organization_id: uuid.UUID,
        scope: SessionScope,
        before: date | None,
        now: datetime,
        closed_in: str | None = None,
    ) -> SummaryRows:
        counting = await _dated(transaction, organization_id, now)
        result = await transaction.execute(
            _SUMMARY_STATEMENT if counting else _SUMMARY_PLAIN,
            {
                "organization_id": organization_id,
                "organization_wide": scope.organization_wide,
                "scope_plant_ids": _array(scope.plant_ids),
                "scope_zone_ids": _array(scope.zone_ids),
                "zone_ids": None,
                "before": before,
                "closed_in": closed_in,
                "now": now,
            },
        )
        row = result.one()
        return SummaryRows(
            totals=tuple(dict(entry) for entry in _loaded(row.totals)),
            trials={
                str(zone): int(total)
                for zone, total in (
                    json.loads(row.trials) if isinstance(row.trials, str | bytes) else row.trials
                ).items()
            },
            closed_in_month=tuple(dict(entry) for entry in _loaded(row.closed_in_month)),
            days=tuple(dict(entry) for entry in _loaded(row.days)),
            next_before=row.next_before,
            partitions=tuple(dict(entry) for entry in _loaded(row.partitions)),
        )
