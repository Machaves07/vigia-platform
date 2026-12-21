"""Desde cuándo cuenta una zona y qué hechos son «del ensayo» (A-152).

``identity.zone.counts_from`` (``gob_0056``) es el primer día, en la hora de su planta, en que lo
que pasa en la zona cuenta. **El criterio está solo aquí**, en SQL (``trial_sql``) y en Python
(``trial_before``). Un hecho es del ensayo si:

- su zona tiene ``counts_from`` y ese día **ya llegó** en la hora de la planta; y
- el hecho (cuándo pasó, no cuándo se recibió) es de un día anterior. El que cruza la medianoche
  cuenta por su inicio.

Los días locales se comparan por el instante en que empieza ``counts_from`` en la planta, que es lo
mismo: «hoy es ese día o después» es ``now >= inicio``, y «es de un día anterior», ``hecho <
inicio``. Hasta ese instante el criterio no aparta nada, aunque la fecha ya esté puesta.

Solo se aplica **al leer**: no lo conocen ni el expediente, ni la proyección, ni la exportación, ni
la auditoría. Las sentencias que lo usan reciben el reloj de la lectura en ``:now``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Final
from zoneinfo import ZoneInfo

__all__ = [
    "FINDING_FACT_SQL",
    "counts_from_sql",
    "trial_before",
    "trial_before_sql",
    "trial_sql",
]


def trial_before(counts_from: date | None, timezone: str, now: datetime) -> datetime | None:
    """El instante desde el que cuenta la zona; ``None`` si no tiene fecha o aún no llegó."""
    if counts_from is None:
        return None
    start = datetime.combine(counts_from, time(), tzinfo=ZoneInfo(timezone)).astimezone(UTC)
    return start if now >= start else None


_BEFORE: Final = (
    "(SELECT start.at FROM (SELECT CAST(@ZONE@.counts_from AS timestamp)"
    " AT TIME ZONE place.timezone AS at FROM identity.plant AS place"
    " WHERE place.organization_id = @ZONE@.organization_id"
    " AND place.plant_id = @ZONE@.plant_id) AS start"
    " WHERE start.at <= CAST(:now AS timestamptz))"
)
_TRIAL: Final = (
    "EXISTS (SELECT 1 FROM identity.zone AS counted"
    " WHERE counted.organization_id = @ROW@.organization_id AND counted.zone_id = @ROW@.zone_id"
    " AND counted.counts_from IS NOT NULL AND @FACT@ < @BEFORE@)"
)


def trial_before_sql(zone: str) -> str:
    """``trial_before`` de la fila ``zone`` de ``identity.zone`` (un alias, nunca un dato)."""
    return _BEFORE.replace("@ZONE@", zone)


def counts_from_sql(zone: str) -> str:
    """``counts_from`` de la fila ``zone`` si ya llegó; ``NULL`` hasta entonces."""
    return f"CASE WHEN {trial_before_sql(zone)} IS NOT NULL THEN {zone}.counts_from END"


FINDING_FACT_SQL: Final = (
    "CASE WHEN @ROW@.single_occupancy_zone THEN @ROW@.occurred_at_bucket"
    " ELSE @ROW@.occurred_at_exact END"
)
"""Cuándo pasó una fila de ``loop.finding_state``: la marca que se enseña. En una zona unipersonal,
el inicio de su ventana: con la exacta se sabría a qué lado de la medianoche ocurrió (BR-LAZ-06)."""


def trial_sql(row: str, *, before: str | None = None, fact: str | None = None) -> str:
    """¿Es del ensayo la fila ``row``? Nunca nulo. (Alias y expresiones del código, nunca datos.)

    ``fact``: la expresión de cuándo pasó; sin ella, la de ``loop.finding_state``. ``before``: la
    columna donde la sentencia ya dejó ``trial_before_sql`` de su zona; sin ella, se busca aquí con
    ``organization_id`` y ``zone_id`` de la fila."""
    moment = FINDING_FACT_SQL.replace("@ROW@", row) if fact is None else fact
    if before is not None:
        return f"COALESCE({moment} < {before}, false)"
    found = _TRIAL.replace("@BEFORE@", trial_before_sql("counted"))
    return found.replace("@ROW@", row).replace("@FACT@", moment)
