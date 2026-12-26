"""Las comprobaciones de coherencia de la exposición, sin E/S (A-154, E3; R-EXP-14).

Módulo **puro**: sin base, sin reloj y sin marco. ``reader`` le pasa lo que la plataforma calcula
o guarda hoy como exposición (``ZoneEvidence``) y aquí se compara, **en milisegundos exactos y sin
tolerancia**, con la cifra de referencia: la serie única de E2 (``loop.domain.zone_exposure``)
armada con los mismos insumos que el indicador mensual (``ExposureService.month_inputs``).

**Qué se compara** (``Check``). Cada comprobación es una igualdad entre una vista y la referencia o
entre las partes y el todo de una misma vista:

- ``C1`` días = mes: la suma de los días de la referencia contra el indicador mensual guardado
  (``accreditation.exposure_indicator``), confirmados y pendientes, en un mes terminado;
- ``C2`` horas = día y ``C3`` franjas = día: las horas y las franjas de la referencia y de Métricas
  suman su día, y los cubos del indicador guardado suman sus confirmados;
- ``C4`` turnos = rango: la exposición de cada turno de Proceso (A-154, E7: la serie cortada en el
  rato de la fila de ``fleet.zone_shift_summary``) contra la referencia del mismo rato;
- ``C5`` Σ aportes = día y ``C6`` aporte ≤ tiempo propio: la referencia, episodio a episodio;
- ``C7`` lista = detalle: la cifra de cada observación en las listas del lazo (su tiempo en zona
  **y** lo que aporta, de ``loop.episode_time_in_zone`` o al vuelo, A-154 E4) y en Métricas contra
  su tiempo en zona (A-153), el del detalle, y lo que aporta en la referencia;
- ``C8`` guardado = recalculado: estado, cobertura y cubos del indicador guardado contra el mismo
  cálculo hecho ahora, y la fila guardada de cada episodio (``loop.episode_time_in_zone``): su
  versión de la regla, lo que aporta y su riesgo controlado (``controlled_ms``) contra la
  referencia;
- ``C9`` instantánea = indicador: la exposición de ``program_metric_snapshot`` contra la
  referencia;
- ``C10`` «no calculable» igual en todas: sin señal dura, ninguna vista da una cifra (nunca 0); en
  Proceso, su estado (A-154, E7);
- ``C11`` ensayo igual en todas: los casos del ensayo (A-152) no suman en ninguna; en Proceso
  (A-154, E7), lo anterior al corte de la zona, por instante, sale aparte (``trial_ms``) y es lo
  mismo que la referencia antes del corte;
- ``C12`` nada fino en las unipersonales (BR-LAZ-06, R-EXP-9): ni cifra por observación ni cubos
  más finos que la ventana;
- ``C13`` lo visto en marcha (A-139, ``presence_running_ms``) no es la exposición: las vistas que
  hoy lo enseñan como exposición (el día y las horas de Métricas) y la exposición del día de
  Proceso (A-154, E7, desde la serie) contra la referencia. Lo de Métricas **hoy no cuadra**: es
  la deuda que mide E5;
- ``C14`` lo que no suma (falsa alarma, trabajo autorizado, riesgo controlado) sale aparte y no se
  suma en ninguna vista: en Proceso (E7), lo que suma de más que la referencia y su riesgo
  controlado, aparte, contra el de la referencia.

**Lo sellado se informa y no falla** (BR-LAZ-102, R-EXP-13): una discrepancia de un mes con su
paquete mensual ``sealed`` sale marcada ``sealed`` y no cuenta para el código de salida.

**Unipersonales** (R-EXP-9): de una zona unipersonal solo salen cifras del día (con la regla de
Métricas: cada ventana de la cuadrícula ``GRID_ORIGIN`` es del día en que empieza y solo cuenta si
ya cerró) y conteos; nunca una hora, un turno ni una observación.

Nada identifica a una persona: solo identificadores técnicos (zona, episodio) y cifras.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.exposure.service import MonthInputs
from vigia_platform.accreditation.measured.compute import DayReport
from vigia_platform.accreditation.measured.compute import Totals as MeasuredTotals
from vigia_platform.loop.domain.episode_time_in_zone import (
    RULE_VERSION,
    ListedTimeInZone,
    StoredFigures,
)
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import (
    COUNTED_STATES,
    EpisodeState,
    MinuteSlice,
    StateTotals,
    by_episode,
    by_local_day,
    by_local_hour,
    counts,
    own_counted_ms,
    to_ms,
    totals,
)

__all__ = [
    "CHECK_NAMES",
    "CLOSES_IN",
    "MINUTE_MS",
    "PENDING_NOTES",
    "Check",
    "CheckTally",
    "DayEvidence",
    "DaySummary",
    "Finding",
    "MonthEvidence",
    "Observation",
    "ShiftRow",
    "SnapshotMonth",
    "StoredMonth",
    "Unit",
    "View",
    "ZoneEvidence",
    "ZoneResult",
    "check_zone",
    "minutes_to_ms",
    "percent_to_ms",
    "same",
]

MINUTE_MS: Final = 60_000
_MINUTE: Final = timedelta(minutes=1)
_SEALED: Final = "sealed"


class Check(enum.StrEnum):
    C1 = "C1"
    C2 = "C2"
    C3 = "C3"
    C4 = "C4"
    C5 = "C5"
    C6 = "C6"
    C7 = "C7"
    C8 = "C8"
    C9 = "C9"
    C10 = "C10"
    C11 = "C11"
    C12 = "C12"
    C13 = "C13"
    C14 = "C14"


CHECK_NAMES: Final[Mapping[Check, str]] = {
    Check.C1: "días = mes",
    Check.C2: "horas = día",
    Check.C3: "franjas = día",
    Check.C4: "turnos = rango",
    Check.C5: "suma de aportes = día",
    Check.C6: "aporte ≤ tiempo propio",
    Check.C7: "lista = detalle",
    Check.C8: "indicador guardado = recalculado",
    Check.C9: "instantánea = indicador",
    Check.C10: "«no calculable» igual en todas las vistas",
    Check.C11: "ensayo igual en todas las vistas",
    Check.C12: "nada fino en las zonas unipersonales",
    Check.C13: "visto en marcha (A-139) frente a la exposición",
    Check.C14: "lo que no suma, aparte",
}

PENDING_NOTES: Final[Mapping[Check, str]] = {
    Check.C13: "pendiente E5: el resumen de Semana y Mes y los días con riesgo controlado del"
    " historial usan la misma regla A-139 que el día y no se recorren aquí",
}
"""Lo que una comprobación aún no puede mirar porque su vista no existe: sale en la salida."""


class View(enum.StrEnum):
    """Dónde enseña o guarda hoy la plataforma la cifra comparada (identificadores estables)."""

    REFERENCE = "referencia"
    MONTHLY = "indicador_mensual"
    SNAPSHOT = "instantanea_metricas"
    METRICS_DAY = "metricas_dia"
    METRICS_OBSERVATIONS = "metricas_observaciones"
    PROCESS_DAY = "proceso_dia"
    PROCESS_SHIFTS = "proceso_turnos"
    LISTS = "listas"
    DETAIL = "detalle"
    EPISODE_ROWS = "tiempo_en_zona_guardado"
    """``loop.episode_time_in_zone`` (A-154, E4)."""


CLOSES_IN: Final[Mapping[View, str | None]] = {
    View.REFERENCE: None,
    View.MONTHLY: "E8",
    View.SNAPSHOT: "E8",
    View.METRICS_DAY: "E5",
    View.METRICS_OBSERVATIONS: "E5",
    View.PROCESS_DAY: "E7",
    View.PROCESS_SHIFTS: "E7",
    View.LISTS: "E4",
    View.DETAIL: "E7",
    View.EPISODE_ROWS: "E4",
}
"""La entrega de A-154 que pasa cada vista a la serie (plan, § 6)."""


class Unit(enum.StrEnum):
    MS = "ms"
    COUNT = "count"
    STATUS = "status"
    MINUTES = "minutes"


def same(expected: int | str | None, found: int | str | None) -> bool:
    """La igualdad de toda comprobación: exacta, sin tolerancia (R-EXP-14)."""
    return expected == found


def minutes_to_ms(minutes: float) -> int:
    """Los milisegundos de una columna de minutos en ``Float``: la inversa exacta de como se
    guardan (``ms / 60 000`` con ``ms`` entero muy por debajo de 2⁵³)."""
    return round(minutes * MINUTE_MS)


def percent_to_ms(percent: float, period_ms: int) -> int:
    """Lo observable de un porcentaje guardado en ``Float`` (``observable · 100 / periodo``): la
    inversa exacta, como ``minutes_to_ms``."""
    return round(percent * period_ms / 100)


# --- Evidencia ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredMonth:
    """La fila guardada de ``accreditation.exposure_indicator``, en milisegundos."""

    status: str
    confirmed_ms: int
    pending_ms: int
    observable_ms: int
    buckets: tuple[tuple[int, int, int], ...]
    """``(minuto de inicio, ancho, confirmados en ms)`` de cada cubo."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotMonth:
    """La exposición guardada en ``accreditation.program_metric_snapshot``."""

    status: str
    confirmed_ms: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class MonthEvidence:
    inputs: MonthInputs
    stored: StoredMonth | None
    snapshot: SnapshotMonth | None
    packages: tuple[str, ...]
    """Los estados de sus paquetes mensuales (``monthly_package``)."""

    @property
    def sealed(self) -> bool:
        return _SEALED in self.packages

    @property
    def closed(self) -> bool:
        return self.inputs.end <= self.inputs.now

    @property
    def computable(self) -> bool:
        return self.inputs.not_computable_reason_es is None


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation:
    """Una observación de la zona con su tiempo en zona (A-153), de cualquier familia."""

    episode_id: uuid.UUID
    finding_state_id: uuid.UUID | None
    family: str
    tier: str
    state: EpisodeState
    entered_at: datetime
    last_seen_at: datetime
    trial: bool = False
    """Del ensayo (A-152, ``shared.trial``): no aporta nada en ninguna vista."""
    detail_ms: int | None = None
    """La cifra que da el detalle del hallazgo (``episode_time_in_zone.detail_figure``): su tiempo
    en zona, o ninguna en una zona unipersonal (R-EXP-9)."""

    @property
    def time_in_zone_ms(self) -> int:
        return to_ms(self.last_seen_at) - to_ms(self.entered_at)

    @property
    def counted(self) -> bool:
        """¿Puede quedarse instantes de la serie? (R-EXP-3 y 4)."""
        return counts(self.family, self.tier) and self.state in COUNTED_STATES


@dataclass(frozen=True, slots=True, kw_only=True)
class ShiftRow:
    """Un turno de Proceso (``fleet.zone_shift_summary``) del día, con su exposición (A-154, E7)."""

    start: datetime
    end: datetime
    counted_ms: int | None
    """Lo que suma en la exposición del turno (``in_zone.counted_ms``); ``None`` sin cifra."""
    controlled_ms: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DayEvidence:
    day: date
    start: datetime
    end: datetime
    metrics: DayReport
    """El día de Métricas tal como lo calcula hoy ``accreditation.measured`` (A-139)."""
    process_ms: int | None
    """La exposición del día en los indicadores de Proceso (``fleet.application.indicators``,
    ``in_zone.counted_ms``, A-154 E7); ``None`` sin cifra (``process_status``)."""
    shifts: tuple[ShiftRow, ...]
    listed: Mapping[uuid.UUID, ListedTimeInZone]
    """La cifra de cada episodio en las listas del lazo (``list_facts.listed_in_zone``)."""
    process_controlled_ms: int | None = None
    """El riesgo controlado del día en Proceso (``in_zone.controlled_ms``): aparte, nunca suma."""
    process_status: str = "computed"
    """El estado de la exposición del día en Proceso (``in_zone.status``)."""
    process_trial_ms: int | None = 0
    """Lo del ensayo del día en Proceso (``in_zone.trial_ms``): antes del corte, no suma."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneEvidence:
    organization_id: uuid.UUID
    zone_id: uuid.UUID
    timezone: str
    now: datetime
    window_minutes: int | None
    """La ventana de la zona si sale agregada (unipersonal, BR-LAZ-06); ``None`` si no."""
    months: tuple[MonthEvidence, ...]
    days: tuple[DayEvidence, ...]
    observations: tuple[Observation, ...]
    closed_grace: timedelta = timedelta(0)
    """Cuánto antes de ``now`` tiene que haber terminado una ventana unipersonal para contar."""
    stored: Mapping[uuid.UUID, StoredFigures] = field(default_factory=dict)
    """La fila de ``loop.episode_time_in_zone`` de cada episodio que la tiene (A-154, E4)."""
    trial_before: datetime | None = None
    """El instante desde el que cuenta la zona, haya llegado o no (A-152): en Proceso, lo anterior
    es del ensayo (``fleet.application.zone_indicators.trial_cuts``)."""

    @property
    def single_occupancy(self) -> bool:
        return self.window_minutes is not None


# --- Resultado ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class Finding:
    """Una discrepancia: lo esperado (la referencia o el todo) y lo encontrado (la vista)."""

    zone_id: uuid.UUID
    check: Check
    view: View
    part: str
    expected: int | str | None
    found: int | str | None
    unit: Unit = Unit.MS
    day: date | None = None
    period: str | None = None
    sealed: bool = False

    @property
    def difference_ms(self) -> int | None:
        if self.unit is Unit.MS and isinstance(self.expected, int) and isinstance(self.found, int):
            return self.found - self.expected
        return None

    @property
    def closes_in(self) -> str | None:
        return CLOSES_IN[self.view]


@dataclass(slots=True)
class CheckTally:
    compared: int = 0
    mismatches: int = 0
    sealed: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class DaySummary:
    """Lo que la referencia dice del día y, aparte, lo visto en marcha y lo que no suma."""

    day: date
    computable: bool
    confirmed_ms: int | None
    pending_ms: int | None
    controlled_ms: int | None
    seen_running_ms: int
    """Σ ``presence_running_ms`` del día (A-139): «visto por la cámara con la máquina en marcha»,
    **otra magnitud**, nunca la exposición (R-EXP-11)."""
    false_alarm_in_zone_ms: int
    authorized_in_zone_ms: int
    not_counted_family_in_zone_ms: int
    """El tiempo en zona de lo que no suma (C14, D5): rotulado aparte."""


@dataclass(slots=True)
class ZoneResult:
    zone_id: uuid.UUID
    single_occupancy: bool
    findings: list[Finding] = field(default_factory=list)
    tallies: dict[Check, CheckTally] = field(
        default_factory=lambda: {check: CheckTally() for check in Check}
    )
    days: list[DaySummary] = field(default_factory=list)

    def compare(
        self,
        check: Check,
        view: View,
        part: str,
        expected: int | str | None,
        found: int | str | None,
        *,
        unit: Unit = Unit.MS,
        day: date | None = None,
        period: str | None = None,
        sealed: bool = False,
    ) -> None:
        tally = self.tallies[check]
        tally.compared += 1
        if same(expected, found):
            return
        if sealed:
            tally.sealed += 1
        else:
            tally.mismatches += 1
        self.findings.append(
            Finding(
                zone_id=self.zone_id,
                check=check,
                view=view,
                part=part,
                expected=expected,
                found=found,
                unit=unit,
                day=day,
                period=period,
                sealed=sealed,
            )
        )


# --- Comprobación ------------------------------------------------------------------------------


_STATE_PARTS: Final = (
    ("confirmed", EpisodeState.CONFIRMED),
    ("pending", EpisodeState.PENDING),
    ("controlled", EpisodeState.CONTROLLED),
)


def _within(series: Iterable[MinuteSlice], start: datetime, end: datetime) -> list[MinuteSlice]:
    low, high = to_ms(start), to_ms(end)
    return [piece for piece in series if low <= to_ms(piece.minute_utc) < high]


def _counted(figures: StateTotals) -> int:
    """Lo que suma en la exposición: confirmados y por revisar (el riesgo controlado, aparte)."""
    return figures.confirmed_ms + figures.pending_ms


def _windows_of_day(
    series: Sequence[MinuteSlice],
    zone: ZoneInfo,
    day: date,
    window: int,
    closed_before: datetime,
) -> StateTotals:
    """El día de una zona unipersonal con la regla de Métricas: cada ventana de la cuadrícula es
    del día en que empieza y solo cuenta si terminó antes de ``closed_before``."""
    result = StateTotals()
    width = timedelta(minutes=window)
    for piece in series:
        start = bucket_start(piece.minute_utc, window)
        if start.astimezone(zone).date() == day and start + width <= closed_before:
            result += totals((piece,))
    return result


def _month_of(evidence: ZoneEvidence, start: datetime) -> MonthEvidence | None:
    for month in evidence.months:
        if month.inputs.start <= start < month.inputs.end:
            return month
    return None


def _in_zone_union(observations: Iterable[Observation], start: datetime, end: datetime) -> int:
    """La medida de la unión de los intervalos en zona de ``observations`` dentro del día."""
    low, high = to_ms(start), to_ms(end)
    spans = sorted(
        (max(low, to_ms(o.entered_at)), min(high, to_ms(o.last_seen_at))) for o in observations
    )
    total, cursor = 0, low
    for since, until in spans:
        since = max(since, cursor)
        if until > since:
            total += until - since
            cursor = until
    return total


def _process_reference(
    series: Sequence[MinuteSlice],
    spans: Sequence[tuple[datetime, datetime]],
    evidence: ZoneEvidence,
) -> tuple[StateTotals, StateTotals]:
    """La referencia de Proceso en ``spans`` (sus filas del día): ``(lo que suma, lo del
    ensayo)``. Cada porción, por su minuto o, en una zona unipersonal, por el inicio de su ventana
    de la cuadrícula (solo si ya cerró); la anterior al corte de la zona es del ensayo."""
    window = evidence.window_minutes
    width = None if window is None else timedelta(minutes=window)
    closed_before = evidence.now - evidence.closed_grace
    cut = evidence.trial_before
    counted = trial = StateTotals()
    for piece in series:
        if window is None or width is None:
            moment = piece.minute_utc
        else:
            moment = bucket_start(piece.minute_utc, window)
            if moment + width > closed_before:
                continue
        if not any(low <= moment < high for low, high in spans):
            continue
        if cut is not None and moment < cut:
            trial += totals((piece,))
        else:
            counted += totals((piece,))
    return counted, trial


def check_zone(evidence: ZoneEvidence) -> ZoneResult:
    """Todas las comprobaciones de una zona (ver el módulo)."""
    result = ZoneResult(zone_id=evidence.zone_id, single_occupancy=evidence.single_occupancy)
    series: list[MinuteSlice] = []
    trial: set[uuid.UUID] = set()
    for month in evidence.months:
        month_series = month.inputs.series()
        series.extend(month_series)
        trial |= month.inputs.trial_subjects
        _check_month(result, evidence, month, month_series)
    series.sort(key=lambda piece: to_ms(piece.minute_utc))
    by_state = {o.finding_state_id: o for o in evidence.observations if o.finding_state_id}
    given = by_episode(series)
    for day in evidence.days:
        found = _month_of(evidence, day.start)
        if found is None:  # pragma: no cover - el lector solo da días de meses leídos
            continue
        _check_day(result, evidence, found, day, series, by_state, trial, given)
    return result


def _expected_contribution(
    observation: Observation, given: Mapping[uuid.UUID, StateTotals]
) -> tuple[int, int]:
    """Lo que la observación aporta en la referencia: ``(suma, riesgo controlado)``. Lo del
    ensayo, de una familia que no suma o en un estado que no se queda instantes, nada."""
    if observation.trial or not observation.counted:
        return 0, 0
    amount = given.get(observation.episode_id, StateTotals())
    if observation.state is EpisodeState.CONTROLLED:
        return 0, amount.controlled_ms
    return amount.confirmed_ms + amount.pending_ms, 0


def _check_month(
    result: ZoneResult,
    evidence: ZoneEvidence,
    month: MonthEvidence,
    series: Sequence[MinuteSlice],
) -> None:
    inputs, period = month.inputs, month.inputs.period
    sealed = month.sealed
    if not month.computable:
        # C10: sin señal dura, ninguna fila ni instantánea con cifra (BR-LAZ-115, D11).
        result.compare(
            Check.C10,
            View.MONTHLY,
            "status",
            "not_computable",
            "not_computable" if month.stored is None else month.stored.status,
            unit=Unit.STATUS,
            period=period,
            sealed=sealed,
        )
        if month.snapshot is not None:
            result.compare(
                Check.C10,
                View.SNAPSHOT,
                "status",
                "not_computable",
                month.snapshot.status,
                unit=Unit.STATUS,
                period=period,
                sealed=sealed,
            )
        return
    reference = totals(series)
    counted = inputs.counted()
    # C5 y C6 sobre el mes: lo que aporta cada episodio suma el todo y nunca supera lo suyo.
    contributions = by_episode(series)
    added = sum(contributions.values(), StateTotals())
    for part, state in _STATE_PARTS:
        result.compare(
            Check.C5,
            View.REFERENCE,
            f"mes:{part}",
            reference.of(state),
            added.of(state),
            period=period,
        )
    over = 0
    for episode in inputs.episodes:
        zone_episode = episode.zone_episode()
        own = own_counted_ms(zone_episode, counted)
        given = contributions.get(episode.episode_id, StateTotals())
        mine = given.of(zone_episode.state)
        foreign = given.confirmed_ms + given.pending_ms + given.controlled_ms - mine
        if evidence.single_occupancy:
            over += int(mine > own or foreign != 0)
            continue
        result.compare(
            Check.C6,
            View.REFERENCE,
            f"episodio:{episode.episode_id}",
            own,
            max(own, mine) + foreign,
            period=period,
        )
    if evidence.single_occupancy:
        result.compare(
            Check.C6,
            View.REFERENCE,
            "episodios_que_superan",
            0,
            over,
            unit=Unit.COUNT,
            period=period,
        )
    if month.stored is not None:
        # C2 (mes): los cubos guardados suman sus confirmados.
        result.compare(
            Check.C2,
            View.MONTHLY,
            "suma_de_cubos",
            month.stored.confirmed_ms,
            sum(bucket[2] for bucket in month.stored.buckets),
            period=period,
            sealed=sealed,
        )
        if inputs.single_occupancy:
            widths = {bucket[1] for bucket in month.stored.buckets}
            result.compare(
                Check.C12,
                View.MONTHLY,
                "ancho_de_cubos",
                inputs.window_minutes,
                widths.pop() if len(widths) == 1 else -1,
                unit=Unit.MINUTES,
                period=period,
                sealed=sealed,
            )
    if not month.closed:
        return  # D9: un mes en curso no se compara con lo guardado.
    if month.stored is not None:
        stored = month.stored
        # C1: los días de la referencia, en la hora de la planta, suman el mes guardado.
        days = sum(by_local_day(series, ZoneInfo(inputs.timezone)).values(), StateTotals())
        result.compare(
            Check.C1,
            View.MONTHLY,
            "confirmed",
            days.confirmed_ms,
            stored.confirmed_ms,
            period=period,
            sealed=sealed,
        )
        result.compare(
            Check.C1,
            View.MONTHLY,
            "pending",
            days.pending_ms,
            stored.pending_ms,
            period=period,
            sealed=sealed,
        )
        # C8: el resto de la fila contra el mismo cálculo hecho ahora.
        figures = inputs.figures()
        result.compare(
            Check.C8,
            View.MONTHLY,
            "status",
            figures.status.value,
            stored.status,
            unit=Unit.STATUS,
            period=period,
            sealed=sealed,
        )
        result.compare(
            Check.C8,
            View.MONTHLY,
            "observable",
            figures.observable_ms,
            stored.observable_ms,
            period=period,
            sealed=sealed,
        )
        kept = {bucket[0]: bucket for bucket in stored.buckets}
        for bucket in figures.hourly:
            found = kept.pop(bucket.start_minute, None)
            result.compare(
                Check.C8,
                View.MONTHLY,
                f"cubo:{bucket.start_minute}",
                bucket.confirmed_ms,
                None if found is None or found[1] != bucket.width_minutes else found[2],
                period=period,
                sealed=sealed,
            )
        result.compare(
            Check.C8,
            View.MONTHLY,
            "cubos_de_mas",
            0,
            len(kept),
            unit=Unit.COUNT,
            period=period,
            sealed=sealed,
        )
    if month.snapshot is not None:
        # C9: la instantánea de métricas copia el indicador del mes.
        result.compare(
            Check.C9,
            View.SNAPSHOT,
            "confirmed",
            reference.confirmed_ms,
            month.snapshot.confirmed_ms,
            period=period,
            sealed=sealed,
        )


def _check_day(
    result: ZoneResult,
    evidence: ZoneEvidence,
    month: MonthEvidence,
    day: DayEvidence,
    series: Sequence[MinuteSlice],
    by_state: Mapping[uuid.UUID, Observation],
    trial: set[uuid.UUID],
    given: Mapping[uuid.UUID, StateTotals],
) -> None:
    zone = ZoneInfo(evidence.timezone)
    metrics = day.metrics.totals
    mine = [o for o in evidence.observations if o.entered_at.astimezone(zone).date() == day.day]
    not_counted = [o for o in evidence.observations if not o.counted]
    false_alarm = _in_zone_union(
        (o for o in not_counted if o.state is EpisodeState.FALSE_POSITIVE), day.start, day.end
    )
    authorized = _in_zone_union(
        (o for o in not_counted if o.state is EpisodeState.AUTHORIZED), day.start, day.end
    )
    other = _in_zone_union(
        (o for o in not_counted if not counts(o.family, o.tier)), day.start, day.end
    )

    def summary(figures: StateTotals | None) -> DaySummary:
        return DaySummary(
            day=day.day,
            computable=figures is not None,
            confirmed_ms=None if figures is None else figures.confirmed_ms,
            pending_ms=None if figures is None else figures.pending_ms,
            controlled_ms=None if figures is None else figures.controlled_ms,
            seen_running_ms=metrics.measured_ms,
            false_alarm_in_zone_ms=false_alarm,
            authorized_in_zone_ms=authorized,
            not_counted_family_in_zone_ms=other,
        )

    if not month.computable:
        # C10: sin señal dura la exposición es «no calculable» en toda vista, nunca una cifra.
        result.days.append(summary(None))
        result.compare(
            Check.C10,
            View.METRICS_DAY,
            "status",
            "not_computable",
            metrics.exposure_ms,
            unit=Unit.STATUS,
            day=day.day,
        )
        result.compare(
            Check.C10,
            View.PROCESS_DAY,
            "status",
            "not_computable",
            day.process_status if day.process_ms is None else day.process_ms,
            unit=Unit.STATUS,
            day=day.day,
        )
        return
    of_day = _within(series, day.start, day.end)
    reference = totals(of_day)
    result.days.append(summary(reference))
    single = evidence.window_minutes
    # C5: lo que aporta cada episodio suma el día.
    added = sum(by_episode(of_day).values(), StateTotals())
    for part, state in _STATE_PARTS:
        result.compare(
            Check.C5, View.REFERENCE, part, reference.of(state), added.of(state), day=day.day
        )
    # C13: el día de Métricas (A-139) y el de Proceso frente a la exposición.
    shown = (
        reference
        if single is None
        else _windows_of_day(series, zone, day.day, single, evidence.now - evidence.closed_grace)
    )
    for part, state in _STATE_PARTS:
        result.compare(
            Check.C13,
            View.METRICS_DAY,
            part,
            shown.of(state),
            getattr(metrics, f"{part}_ms"),
            day=day.day,
        )
    result.compare(Check.C13, View.METRICS_DAY, "unobserved", 0, metrics.unobserved_ms, day=day.day)
    # C13: la exposición del día de Proceso (A-154, E7) frente a la referencia del mismo rato: sus
    # turnos o el día natural; en una zona unipersonal, las ventanas cerradas que empiezan en él.
    spans = [(s.start, s.end) for s in day.shifts] or [(day.start, day.end)]
    process_reference, process_trial = _process_reference(series, spans, evidence)
    result.compare(
        Check.C13,
        View.PROCESS_DAY,
        "total",
        _counted(process_reference),
        day.process_ms,
        day=day.day,
    )
    # C14: Proceso pliega la serie, así que lo que no suma (falsas alarmas y trabajos autorizados)
    # no puede estar en lo que suma: lo que suma de más que la referencia, leído de Proceso, y su
    # riesgo controlado, aparte, frente al de la referencia (D3).
    result.compare(
        Check.C14,
        View.PROCESS_DAY,
        "de_mas_segun_proceso",
        0,
        max(0, (day.process_ms or 0) - _counted(process_reference)),
        day=day.day,
    )
    result.compare(
        Check.C14,
        View.PROCESS_DAY,
        "controlado_aparte",
        process_reference.controlled_ms,
        day.process_controlled_ms,
        day=day.day,
    )
    # C11: lo del ensayo en Proceso, por instante y aparte, es lo de la referencia antes del corte.
    result.compare(
        Check.C11,
        View.PROCESS_DAY,
        "ensayo",
        _counted(process_trial),
        day.process_trial_ms,
        day=day.day,
    )
    # C2: las horas de Métricas suman su día.
    hours = sum((hour.totals for hour in day.metrics.hours), MeasuredTotals())
    for part, _ in _STATE_PARTS:
        name = f"{part}_ms"
        result.compare(
            Check.C2,
            View.METRICS_DAY,
            f"suma_de_horas:{part}",
            getattr(metrics, name),
            getattr(hours, name),
            day=day.day,
        )
    # C11: los casos del ensayo no suman en Métricas.
    cut = month.inputs.counts_from_day is not None
    if cut and single is None:
        trial_ms = sum(
            report.exposure_ms or 0
            for report in day.metrics.observations
            if report.finding_state_id is not None
            and (found := by_state.get(report.finding_state_id)) is not None
            and found.episode_id in trial
        )
        result.compare(Check.C11, View.METRICS_DAY, "casos_del_ensayo", 0, trial_ms, day=day.day)
    if single is not None:
        _check_single_day(result, day, mine)
        return
    # C2: las horas de la referencia suman el día, y cada hora de Métricas frente a ella.
    by_hour: dict[int, StateTotals] = {}
    for key, value in by_local_hour(of_day, zone).items():
        by_hour[key.hour] = by_hour.get(key.hour, StateTotals()) + value
    for part, state in _STATE_PARTS:
        result.compare(
            Check.C2,
            View.REFERENCE,
            f"suma_de_horas:{part}",
            reference.of(state),
            sum(value.of(state) for value in by_hour.values()),
            day=day.day,
        )
    metric_hours = {hour.hour: hour.totals for hour in day.metrics.hours}
    for hour in sorted({*by_hour, *(h for h, t in metric_hours.items() if t.exposure_ms)}):
        expected = by_hour.get(hour, StateTotals())
        shown_hour = metric_hours.get(hour, MeasuredTotals())
        for part, state in _STATE_PARTS:
            result.compare(
                Check.C13,
                View.METRICS_DAY,
                f"hora:{hour:02d}:{part}",
                expected.of(state),
                getattr(shown_hour, f"{part}_ms"),
                day=day.day,
            )
    # C3: las franjas suman el día, en la referencia y en Métricas.
    banded = 0
    for low, high in (band.span for band in day.metrics.bands):
        banded += _counted(
            totals(_within(of_day, day.start + low * _MINUTE, day.start + high * _MINUTE))
        )
    result.compare(
        Check.C3, View.REFERENCE, "suma_de_franjas", _counted(reference), banded, day=day.day
    )
    result.compare(
        Check.C3,
        View.METRICS_DAY,
        "suma_de_franjas",
        metrics.exposure_ms,
        sum(band.exposure_ms for band in day.metrics.bands),
        day=day.day,
    )
    # C4: la exposición de cada turno de Proceso frente a la referencia del mismo rato.
    for shift in day.shifts:
        result.compare(
            Check.C4,
            View.PROCESS_SHIFTS,
            f"turno:{shift.start.isoformat()}",
            _counted(_process_reference(series, [(shift.start, shift.end)], evidence)[0]),
            shift.counted_ms,
            day=day.day,
        )
    # C7: la cifra de cada observación en las listas y en Métricas es su tiempo en zona, y lo que
    # aporta en las listas, lo que aporta en la referencia (A-154, E4).
    reports = {r.finding_state_id: r for r in day.metrics.observations if r.finding_state_id}
    for observation in mine:
        if observation.finding_state_id is None:
            continue
        part = f"episodio:{observation.episode_id}"
        counted, controlled = _expected_contribution(observation, given)
        listed = day.listed.get(observation.episode_id)
        if listed is not None:
            result.compare(
                Check.C7,
                View.LISTS,
                part,
                observation.time_in_zone_ms,
                listed.time_in_zone_ms,
                day=day.day,
            )
            result.compare(
                Check.C7,
                View.LISTS,
                f"aporte:{observation.episode_id}",
                counted,
                listed.counted_ms,
                day=day.day,
            )
            result.compare(
                Check.C7,
                View.LISTS,
                f"controlado:{observation.episode_id}",
                controlled,
                listed.controlled_ms,
                day=day.day,
            )
        stored = evidence.stored.get(observation.episode_id)
        if stored is not None:
            # C8: la fila guardada, con la regla vigente y lo que aporta en la referencia.
            result.compare(
                Check.C8,
                View.EPISODE_ROWS,
                f"regla:{observation.episode_id}",
                RULE_VERSION,
                stored.rule_version,
                unit=Unit.STATUS,
                day=day.day,
            )
            # Lo que aporta, solo si la fila sirve para eso: con el mismo estado y la misma marca
            # del ensayo que el episodio hoy (``StoredFigures.same_contribution``). Si no, el
            # trabajador la tiene por rehacer y las listas dicen «por calcular»: no es una cifra
            # servida que comparar.
            if stored.state is observation.state and stored.trial == observation.trial:
                result.compare(
                    Check.C8,
                    View.EPISODE_ROWS,
                    f"aporte:{observation.episode_id}",
                    counted,
                    stored.counted_ms,
                    day=day.day,
                )
                result.compare(
                    Check.C8,
                    View.EPISODE_ROWS,
                    f"controlado:{observation.episode_id}",
                    controlled,
                    stored.controlled_ms,
                    day=day.day,
                )
            result.compare(
                Check.C8,
                View.EPISODE_ROWS,
                f"tiempo_en_zona:{observation.episode_id}",
                observation.time_in_zone_ms,
                to_ms(stored.last_seen_at) - to_ms(stored.entered_at),
                day=day.day,
            )
        report = reports.get(observation.finding_state_id)
        if report is not None:
            result.compare(
                Check.C7,
                View.METRICS_OBSERVATIONS,
                part,
                observation.time_in_zone_ms,
                report.exposure_ms,
                day=day.day,
            )


def _check_single_day(result: ZoneResult, day: DayEvidence, mine: Sequence[Observation]) -> None:
    """C12: en una zona unipersonal ninguna vista da la cifra de una observación (D4)."""
    result.compare(
        Check.C12,
        View.METRICS_OBSERVATIONS,
        "con_cifra",
        0,
        sum(1 for r in day.metrics.observations if r.exposure_ms is not None),
        unit=Unit.COUNT,
        day=day.day,
    )
    # Solo las observaciones del día: ``day.listed`` trae las de todo el rato leído.
    result.compare(
        Check.C12,
        View.LISTS,
        "con_cifra",
        0,
        sum(
            1
            for o in mine
            if (listed := day.listed.get(o.episode_id)) is not None
            and listed.time_in_zone_ms is not None
        ),
        unit=Unit.COUNT,
        day=day.day,
    )
    # El detalle del hallazgo (A-154, E7): ninguna cifra por observación en una zona unipersonal.
    result.compare(
        Check.C12,
        View.DETAIL,
        "con_cifra",
        0,
        sum(1 for o in mine if o.finding_state_id is not None and o.detail_ms is not None),
        unit=Unit.COUNT,
        day=day.day,
    )
