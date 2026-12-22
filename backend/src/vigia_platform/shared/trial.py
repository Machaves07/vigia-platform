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

**Coste por zona, nunca por fila.** Sin ``before``, ``trial_sql`` no lee la zona de cada fila:
las zonas con fecha que ya llegó y su instante de corte se leen **una vez por sentencia** (dos
subconsultas sin correlación, que PostgreSQL evalúa una sola vez como *InitPlan*) y cada fila solo
busca su zona en esa lista corta; la recepción solo se busca, por la clave del expediente, para los
hechos anteriores al corte. Aun así, el criterio encarece la **estimación** del plan (la búsqueda
de la recepción cuenta como si se hiciera en cada fila) y, con decenas de miles de filas, eso basta
para que PostgreSQL compile la sentencia con JIT: medio segundo o varios en cada ejecución. Por eso
las lecturas grandes preguntan antes ``counting_sql`` y, si ninguna zona cuenta aún, dejan el
criterio fuera: la bandeja de avisos, los correos agrupados, el Historial y los medidores del
trabajador.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Final
from zoneinfo import ZoneInfo

__all__ = [
    "counting_sql",
    "counts_from_sql",
    "trial_before",
    "trial_before_sql",
    "trial_sql",
    "zone_trial_before_sql",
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
    "(COALESCE(CASE WHEN @ROW@.single_occupancy_zone"
    " THEN @ROW@.occurred_at_bucket"
    " + make_interval(mins => @ROW@.aggregation_window_minutes) <= @BEFORE@"
    " ELSE @ROW@.occurred_at_exact < @BEFORE@ END, false)"
    " AND EXISTS (SELECT 1 FROM ledger.ledger_record AS arrival"
    " WHERE arrival.organization_id = @ROW@.organization_id"
    " AND arrival.record_id = @ROW@.anchor_record_id AND arrival.received_at < @BEFORE@))"
)
_DATED: Final = (
    "(SELECT array_agg(@WHAT@ ORDER BY dated.zone_id) FROM identity.zone AS dated"
    " JOIN identity.plant AS place ON place.organization_id = dated.organization_id"
    " AND place.plant_id = dated.plant_id WHERE dated.counts_from IS NOT NULL"
    " AND CAST(dated.counts_from AS timestamp) AT TIME ZONE place.timezone"
    " <= CAST(:now AS timestamptz))"
)
"""Algo de cada zona con fecha que ya llegó, en el orden de ``zone_id``; nulo si no hay ninguna.
Sin correlación con la fila: una sola lectura por sentencia (``InitPlan``)."""
_START: Final = "CAST(dated.counts_from AS timestamp) AT TIME ZONE place.timezone"
_ZONE_BEFORE: Final = "(@STARTS@)[array_position(@ZONES@, @ZONE_ID@)]".replace(
    "@STARTS@", _DATED.replace("@WHAT@", _START)
).replace("@ZONES@", _DATED.replace("@WHAT@", "dated.zone_id"))
"""``trial_before`` de la zona ``@ZONE_ID@`` (``zone_id`` es la clave de ``identity.zone``) sin
leerla por fila: su instante en la lista de zonas con fecha, o nulo si no está en ella."""


_COUNTING: Final = (
    "SELECT EXISTS (SELECT 1 FROM identity.zone AS z WHERE z.organization_id = :organization_id"
    " AND z.counts_from IS NOT NULL AND @BEFORE@ IS NOT NULL)"
)


def trial_before_sql(zone: str) -> str:
    """``trial_before`` de la fila ``zone`` de ``identity.zone`` (un alias, nunca un dato)."""
    return _BEFORE.replace("@ZONE@", zone)


def zone_trial_before_sql(zone_id: str) -> str:
    """``trial_before`` de la zona cuyo identificador es la expresión ``zone_id`` (del código, nunca
    un dato), sin leer ``identity.zone`` por fila; nulo si no tiene fecha o aún no llegó."""
    return _ZONE_BEFORE.replace("@ZONE_ID@", zone_id)


def counting_sql() -> str:
    """La sentencia «¿alguna zona de ``:organization_id`` cuenta ya desde una fecha, a ``:now``?».

    Lee solo las zonas. Si dice que no, ningún caso es del ensayo y quien lee **puede omitir el
    criterio** de su sentencia: es el corto circuito de las listas grandes (la bandeja de avisos,
    los correos agrupados, el Historial), cuyo plan con el criterio dentro cuesta más aunque no
    aparte nada."""
    return _COUNTING.replace("@BEFORE@", trial_before_sql("z"))


def counts_from_sql(zone: str) -> str:
    """``counts_from`` de la fila ``zone`` si ya llegó; ``NULL`` hasta entonces."""
    return f"CASE WHEN {trial_before_sql(zone)} IS NOT NULL THEN {zone}.counts_from END"


def trial_sql(row: str, *, before: str | None = None) -> str:
    """¿Es del ensayo la fila ``row`` de ``loop.finding_state``? Nunca nulo. (``row`` es un alias y
    ``before`` una expresión del código, nunca datos.)

    ``before``: donde la sentencia ya tiene ``trial_before_sql`` de su zona; sin ella, el corte sale
    de la lista de zonas con fecha (``zone_trial_before_sql``) por el ``zone_id`` de la fila."""
    if before is None:
        before = zone_trial_before_sql("@ROW@.zone_id")
    return _TRIAL.replace("@BEFORE@", before).replace("@ROW@", row)
