"""Desde cuándo cuenta una zona y qué casos son «del ensayo» (A-152).

``identity.zone.counts_from`` (``gob_0056``) es el primer día, en la hora de su planta, en que lo
que pasa en la zona cuenta; siempre un día 1. **El criterio está solo aquí**, en SQL (``trial_sql``)
y en Python (``trial_before``). Un caso es del ensayo si:

- su zona tiene ``counts_from`` y ese día **ya llegó** en la hora de la planta; y
- pasó **y además llegó** a la plataforma antes de ese día. El que cruza la medianoche cuenta por su
  inicio; el de una zona unipersonal, solo si su ventana **entera** es anterior.

**Ante la duda, cuenta y avisa.** La hora del hecho la pone el nodo, cuyo reloj puede ir atrasado:
un caso real de hoy con la marca de la víspera no se esconde nunca. Por eso se exige también la
recepción, que la pone la plataforma: la del registro ancla (el primero con que llegó), en el
expediente. Si ese registro no se encuentra, cuenta. Solo se busca para los hechos anteriores.

Los días locales se comparan por el instante en que empieza ``counts_from`` en la planta: «hoy es
ese día o después» es ``now >= inicio``, y «es anterior», ``< inicio``. Hasta ese instante el
criterio no aparta nada, aunque la fecha ya esté puesta. La única excepción es el informe mensual,
que respeta la fecha desde que se pone (``accreditation.monthly.task``).

Solo se aplica **al leer**: no lo conocen ni el expediente, ni la proyección, ni la exportación, ni
la auditoría. Las sentencias que lo usan reciben el reloj de la lectura en ``:now``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Final
from zoneinfo import ZoneInfo

__all__ = ["counts_from_sql", "trial_before", "trial_before_sql", "trial_sql"]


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
    "(COALESCE(CASE WHEN @ROW@.single_occupancy_zone"
    " THEN @ROW@.occurred_at_bucket"
    " + make_interval(mins => @ROW@.aggregation_window_minutes) <= @BEFORE@"
    " ELSE @ROW@.occurred_at_exact < @BEFORE@ END, false)"
    " AND EXISTS (SELECT 1 FROM ledger.ledger_record AS arrival"
    " WHERE arrival.organization_id = @ROW@.organization_id"
    " AND arrival.record_id = @ROW@.anchor_record_id AND arrival.received_at < @BEFORE@))"
)
_TRIAL_OF_ITS_ZONE: Final = (
    "EXISTS (SELECT 1 FROM (SELECT @START@ AS at FROM identity.zone AS counted"
    " WHERE counted.organization_id = @ROW@.organization_id AND counted.zone_id = @ROW@.zone_id"
    " AND counted.counts_from IS NOT NULL OFFSET 0) AS since WHERE @TRIAL@)"
)


def trial_before_sql(zone: str) -> str:
    """``trial_before`` de la fila ``zone`` de ``identity.zone`` (un alias, nunca un dato)."""
    return _BEFORE.replace("@ZONE@", zone)


def counts_from_sql(zone: str) -> str:
    """``counts_from`` de la fila ``zone`` si ya llegó; ``NULL`` hasta entonces."""
    return f"CASE WHEN {trial_before_sql(zone)} IS NOT NULL THEN {zone}.counts_from END"


def trial_sql(row: str, *, before: str | None = None) -> str:
    """¿Es del ensayo la fila ``row`` de ``loop.finding_state``? Nunca nulo. (``row`` es un alias y
    ``before`` una expresión del código, nunca datos.)

    ``before``: donde la sentencia ya tiene ``trial_before_sql`` de su zona; sin ella, se busca aquí
    con ``organization_id`` y ``zone_id`` de la fila."""
    if before is None:
        found = _TRIAL_OF_ITS_ZONE.replace("@TRIAL@", _TRIAL.replace("@BEFORE@", "since.at"))
        return found.replace("@START@", trial_before_sql("counted")).replace("@ROW@", row)
    return _TRIAL.replace("@ROW@", row).replace("@BEFORE@", before)
