"""Hasta cuándo se conserva la foto de un hallazgo (R-3; A-148). **La única cuenta.**

El plazo no se guarda: sale, cada vez, de la recepción de la foto y del estado de su caso. La usan
el borrado diario, la lectura de las fotos, lo que dice la pantalla y el expediente exportado.

- **Confirmado: 5 años.** Si a los 5 años sigue abierto, hasta que se cierre.
- **Sin respuesta** (o una dudosa sin resolver): 5 años. No responder no acorta nada.
- **No quedó como riesgo confirmado** (falsa alarma, trabajo autorizado, riesgo controlado o dudosa
  descartada): 1 año.
- **Gracia:** ningún cambio acorta el plazo a menos de 30 días desde él, sea cual sea: una
  respuesta, el cierre de un caso antiguo o la resolución de una dudosa. El último cambio es la
  recepción del último registro del caso (``finding_state.last_record_id``): reconstruir la
  proyección no lo mueve.
- **Fallo cerrado hacia conservar:** sin caso, sin su último registro o con un estado que esta
  versión no conoce, no hay fecha y la foto no se borra. Borrar es lo único sin vuelta atrás.

Los plazos son **años de calendario en la hora de la planta**, y el último día entra entero: lo
recibido el 17 de diciembre de 2026 se conserva hasta que acaba el 17 de diciembre de 2027. Lo del
29 de febrero, un año después, hasta que acaba el 28.

La foto de un tramo es del caso de su episodio (``subject_kind = finding``) o de su detección
(``detection``). Si es de los dos, manda el plazo más largo.

``fleet`` lee aquí ``loop.finding_state`` como ya lo hace ``zone_minute_queries``: una lectura, con
la organización explícita y bajo la misma seguridad a nivel de fila.
"""

from __future__ import annotations

import enum
from typing import Final

__all__ = [
    "CONFIRMED_YEARS",
    "GRACE_DAYS",
    "OPEN_STATES",
    "OTHER_YEARS",
    "SHORTEST_DAYS",
    "SHORT_STATES",
    "UNANSWERED_STATES",
    "KeepRule",
    "keeping",
]

CONFIRMED_YEARS: Final = 5
OTHER_YEARS: Final = 1
GRACE_DAYS: Final = 30
SHORTEST_DAYS: Final = 365 * OTHER_YEARS
"""Ninguna foto vence antes: el borrado no mira las más recientes."""

SHORT_STATES: Final = ("discarded", "controlled_risk")
OPEN_STATES: Final = (
    "open",
    "action_assigned",
    "overdue",
    "suspended_by_reclassification",
    "unclosable",
)
UNANSWERED_STATES: Final = ("received", "in_review")
CLOSED_STATE: Final = "closed"


class KeepRule(enum.StrEnum):
    """Por qué se conserva hasta ese día."""

    CONFIRMED = "confirmed"
    WHILE_OPEN = "while_open"
    """Confirmado y abierto, con los 5 años cumplidos: sin fecha, hasta que se cierre."""
    UNANSWERED = "unanswered"
    NOT_CONFIRMED = "not_confirmed"
    UNKNOWN = "unknown"
    """No se puede saber: sin fecha, y no se borra."""


def _states(states: tuple[str, ...]) -> str:
    return ", ".join(f"'{state}'" for state in states)


def _after(moment: str, span: str) -> str:
    """El final del día de la planta que cae ``span`` después del día de ``moment``."""
    day = f"(({moment} AT TIME ZONE g.timezone)::date + {span})::date"
    return f"(({day} + 1)::timestamp AT TIME ZONE g.timezone)"


def keeping(photo: str, now: str) -> str:
    """``JOIN LATERAL`` que da, para la foto ``photo`` en el instante ``now``, ``k.kept_until`` (el
    primer instante en que ya no se conserva, o nulo sin fecha), ``k.kept_through`` (el último día
    entero, en la hora de la planta: el que se enseña), ``k.kept_rule`` y ``k.case_id``.

    ``photo`` y ``now`` son nombres del código, nunca datos."""
    known = _states((*SHORT_STATES, *OPEN_STATES, *UNANSWERED_STATES, CLOSED_STATE))
    long_until = _after(f"{photo}.received_at", f"make_interval(years => {CONFIRMED_YEARS})")
    short_until = _after(f"{photo}.received_at", f"make_interval(years => {OTHER_YEARS})")
    grace_until = _after("r.received_at", f"make_interval(days => {GRACE_DAYS})")
    return f"""
 CROSS JOIN LATERAL (
   SELECT
     CASE WHEN count(*) = 0 OR bool_or(c.unknown) OR bool_or(c.while_open) THEN NULL
          ELSE max(c.until) END AS kept_until,
     CASE WHEN count(*) = 0 OR bool_or(c.unknown) OR bool_or(c.while_open) THEN NULL
          ELSE max((c.until AT TIME ZONE c.timezone)::date) - 1 END AS kept_through,
     CASE WHEN count(*) = 0 OR bool_or(c.unknown) THEN '{KeepRule.UNKNOWN}'
          WHEN bool_or(c.while_open) THEN '{KeepRule.WHILE_OPEN}'
          ELSE (array_agg(c.rule ORDER BY c.until DESC, c.case_id))[1] END AS kept_rule,
     (array_agg(c.case_id ORDER BY c.until DESC NULLS FIRST, c.case_id))[1] AS case_id
   FROM (
     SELECT f.finding_state_id AS case_id, g.timezone,
       f.lifecycle_state NOT IN ({known}) OR r.received_at IS NULL
         OR g.timezone IS NULL AS unknown,
       f.lifecycle_state IN ({_states(OPEN_STATES)}) AND {long_until} <= {now} AS while_open,
       GREATEST(
         CASE WHEN f.lifecycle_state IN ({_states(SHORT_STATES)}) THEN {short_until}
              ELSE {long_until} END,
         {grace_until}) AS until,
       CASE WHEN f.lifecycle_state IN ({_states(SHORT_STATES)}) THEN '{KeepRule.NOT_CONFIRMED}'
            WHEN f.lifecycle_state IN ({_states(UNANSWERED_STATES)}) THEN '{KeepRule.UNANSWERED}'
            ELSE '{KeepRule.CONFIRMED}' END AS rule
     FROM loop.finding_state AS f
     LEFT JOIN identity.plant AS g
       ON g.organization_id = f.organization_id AND g.plant_id = f.plant_id
     LEFT JOIN LATERAL (
       SELECT l.received_at FROM ledger.ledger_record AS l
       WHERE l.organization_id = f.organization_id AND l.record_id = f.last_record_id LIMIT 1
     ) AS r ON true
     WHERE f.organization_id = {photo}.organization_id
       AND ((f.subject_kind = 'finding' AND f.subject_id = {photo}.episode_id)
         OR (f.subject_kind = 'detection' AND f.subject_id = {photo}.record_id))
   ) AS c
 ) AS k"""  # noqa: S608 - solo nombres y constantes del código
