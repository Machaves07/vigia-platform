"""Métricas desde la serie única del tiempo en zona (A-154, E5; ``accreditation.measured.in_zone``).

Propiedades sobre los casos de la serie (``strategies.zone_exposure``: todas las familias, tiers y
estados, husos con cambio de hora y de cuarto de hora, cobertura con huecos, compuerta revocada y
``counts_from``), con el rato extendido a días locales enteros y, a veces, partido en dos «meses»
por una medianoche local:

- ``p_dia_igual_a_la_serie``: el día de Métricas es la serie de ese día local, por instante
  (oráculo: ``by_local_day`` de la serie del rato entero);
- ``p_horas_igual_al_dia`` y ``p_franjas_igual_al_dia``: las horas de pared y las franjas suman el
  día, estado por estado, con cualquier horario de turnos;
- ``p_hora_repetida_junta`` (R-EXP-9, la regla de E5): una sola fila por hora de pared, la de la
  hora repetida con lo de sus dos pasadas (``by_local_hour`` juntado por hora);
- ``p_particion_aditiva``: los días juntos son el periodo entero, también el estado;
- ``p_resumen_igual_al_dia``: el resumen de la Semana y el Mes da, día a día, lo mismo que el día, y
  sus horas y franjas suman el periodo;
- ``p_meses_juntos``: partir el rato en dos meses no cambia ninguna cifra;
- ``p_excluidos_neutros``: añadir falsas alarmas, trabajos autorizados u observaciones de familias o
  tiers que no suman no cambia nada;
- ``p_ensayo_igual_en_todas``: con el ensayo fuera de la serie y ``counts_from``, los días suman el
  indicador mensual y lo del ensayo no aporta en ninguna observación;
- ``p_unipersonal_sin_grano_fino``: en una zona unipersonal solo hay ventanas de la cuadrícula
  única, cerradas, del ancho exacto, que suman el día con la regla de que una ventana es del día en
  que empieza; ni horas, ni franjas, ni porcentaje;
- ``p_observacion_igual_a_la_serie``: lo que aporta cada observación es su parte de la serie, y su
  tiempo propio nunca es menor;
- ``p_nodo_suma_de_zonas``: el nodo es la suma de sus zonas y su porcentaje «hasta» no pasa de 1.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.properties.laz.strategies.zone_exposure import SeriesCase, series_cases, to_offset
from vigia_platform.accreditation.exposure.compute import EpisodeInput, compute_exposure
from vigia_platform.accreditation.measured.compute import band_spans, day_report
from vigia_platform.accreditation.measured.in_zone import (
    InZoneFigures,
    InZoneMonth,
    InZoneStatus,
    ZoneInZone,
    combine,
    day_in_zone,
    node_in_zone,
    observation_figures,
    period_figures,
    single_day_in_zone,
    summary_in_zone,
)
from vigia_platform.accreditation.measured.summary import band_cuts, period_summary
from vigia_platform.fleet.application.indicators import InZoneStatus as FleetStatus
from vigia_platform.fleet.application.indicators import SeriesMonth, row_in_zone
from vigia_platform.loop.domain.episode_time_in_zone import CountedStatus, EpisodeFacts, MonthPart
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import (
    EpisodeState,
    MinuteSlice,
    Span,
    StateTotals,
    by_episode,
    by_local_day,
    by_local_hour,
    counted_instants,
    exposure_series,
    from_ms,
    state_of,
    to_ms,
    totals,
)

_DAY = timedelta(days=1)
_WAIT_MS = 2_000
_THRESHOLD = 80


def _midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)


@dataclass(frozen=True)
class Zone:
    """Un caso de la serie extendido a días locales enteros."""

    case: SeriesCase
    days: tuple[date, ...]
    cut: date | None
    """La medianoche local que parte el rato en dos meses, si se parte."""
    trial: frozenset[uuid.UUID] = frozenset()

    @property
    def timezone(self) -> ZoneInfo:
        return self.case.timezone

    @property
    def start(self) -> datetime:
        return _midnight(self.days[0], self.timezone)

    @property
    def end(self) -> datetime:
        return _midnight(self.days[-1] + _DAY, self.timezone)

    def day_span(self, day: date) -> tuple[datetime, datetime]:
        return _midnight(day, self.timezone), _midnight(day + _DAY, self.timezone)

    def episodes(self) -> tuple[EpisodeInput, ...]:
        return tuple(e for e in self.case.episodes if e.episode_id not in self.trial)

    def _observable(self) -> list[Span]:
        return [self.case.span(pair) for pair in self.case.observable]

    def _revoked(self) -> list[Span]:
        return [self.case.span(pair) for pair in self.case.revoked]

    def counted(self, span: Span) -> tuple[tuple[int, int], ...]:
        return counted_instants(
            self._observable(), self._revoked(), span, counts_from=self.case.counts_from_at
        )

    def series(self, span: Span | None = None) -> tuple[MinuteSlice, ...]:
        chosen = Span(self.start, self.end) if span is None else span
        return exposure_series(
            (e.zone_episode() for e in self.episodes()), self.counted(chosen), chosen
        )

    def month(self, span: Span, *, computable: bool = True) -> InZoneMonth:
        return InZoneMonth(
            part=MonthPart(
                span=span,
                computable=computable,
                counted=self.counted(span) if computable else (),
                series=self.series(span) if computable else (),
                losses=(),
            ),
            observable=counted_instants(
                self._observable(), (), span, counts_from=self.case.counts_from_at
            )
            if computable
            else (),
            threshold_percent=_THRESHOLD,
        )

    def in_zone(self) -> ZoneInZone:
        if self.cut is None:
            return ZoneInZone(months=(self.month(Span(self.start, self.end)),))
        middle = _midnight(self.cut, self.timezone)
        return ZoneInZone(
            months=(self.month(Span(self.start, middle)), self.month(Span(middle, self.end)))
        )

    def facts(self) -> list[EpisodeFacts]:
        """Cada episodio como lo lee Métricas, con una espera de cierre fija (``ended_at`` es la
        última detección más la espera, sin pérdidas de cobertura)."""
        return [
            EpisodeFacts(
                episode_id=e.episode_id,
                family=e.family,
                tier=e.tier,
                state=state_of(e.classification_outcome),
                trial=e.episode_id in self.trial,
                started_at=e.started_at,
                ended_at=e.last_seen_at + timedelta(milliseconds=_WAIT_MS),
                continues_open=False,
                closing_wait_ms=_WAIT_MS,
            )
            for e in self.case.episodes
        ]


@st.composite
def zones(draw: st.DrawFn, *, with_trial: bool = False) -> Zone:
    case = draw(series_cases())
    zone = case.timezone
    first = (case.origin - timedelta(hours=2)).astimezone(zone).date()
    last = (case.origin + timedelta(hours=6)).astimezone(zone).date()
    days = tuple(first + index * _DAY for index in range((last - first).days + 1))
    cut = draw(st.one_of(st.none(), st.sampled_from(days[1:]) if len(days) > 1 else st.none()))
    # Los episodios terminan antes de que lo haga el rato (sus meses están leídos).
    end = _midnight(days[-1] + _DAY, zone) - timedelta(milliseconds=_WAIT_MS)
    episodes = tuple(
        e
        for e in case.episodes
        if e.last_seen_at <= end and e.started_at >= _midnight(days[0], zone)
    )
    case = case.with_episodes(episodes)
    if draw(st.booleans()):
        # Cobertura de días enteros con huecos (revisión del PR 443, B2): salen días ``computed``
        # y ``partial`` mezclados, no solo los del rato corto de ``series_cases``.
        low = to_offset(_midnight(days[0], zone), case.origin)
        high = to_offset(_midnight(days[-1] + _DAY, zone), case.origin)
        gaps = sorted(
            draw(
                st.lists(
                    st.tuples(st.integers(low, high), st.integers(0, 8 * 3_600_000)), max_size=3
                )
            )
        )
        observable: list[tuple[int, int]] = []
        cursor = low
        for start, length in gaps:
            if start > cursor:
                observable.append((cursor, start))
            cursor = max(cursor, start + length)
        if cursor < high:
            observable.append((cursor, high))
        case = replace(case, observable=tuple(observable))
    trial: frozenset[uuid.UUID] = frozenset()
    if with_trial and episodes:
        trial = frozenset(draw(st.sets(st.sampled_from([e.episode_id for e in episodes]))))
    return Zone(case=case, days=days, cut=cut, trial=trial)


def _states(figures: InZoneFigures) -> StateTotals:
    found = figures.states()
    assert found is not None
    return found


def _sum(groups: Sequence[StateTotals]) -> StateTotals:
    return sum(groups, StateTotals())


_NOW_FAR = datetime(2030, 1, 1, tzinfo=UTC)
"""Todo el rato ya pasó: ningún periodo está en curso."""


# --- el día ----------------------------------------------------------------------------------


@given(zones())
def test_p_dia_igual_a_la_serie(zone: Zone) -> None:
    oracle = by_local_day(zone.series(), zone.timezone)
    in_zone = zone.in_zone()
    for day in zone.days:
        start, end = zone.day_span(day)
        figures = period_figures(in_zone, start, end, _NOW_FAR)
        assert figures.status in (InZoneStatus.COMPUTED, InZoneStatus.PARTIAL)
        expected = oracle.get(day, StateTotals())
        assert _states(figures) == expected
        # Lo que suma es confirmado más por revisar; el riesgo controlado, aparte (D3).
        assert figures.counted_ms == expected.confirmed_ms + expected.pending_ms
        assert figures.in_progress is False


@given(
    zones(),
    st.lists(st.tuples(st.integers(0, 23), st.sampled_from((0, 15, 30, 45))), max_size=4),
)
def test_p_horas_igual_al_dia_y_p_franjas_igual_al_dia(
    zone: Zone, starts: list[tuple[int, int]]
) -> None:
    in_zone = zone.in_zone()
    for day in zone.days:
        start, end = zone.day_span(day)
        spans = band_spans([time(h, m) for h, m in starts] or [time(0)], day, zone.timezone)
        found = day_in_zone(
            in_zone, start=start, end=end, timezone=zone.timezone, band_spans=spans, now=_NOW_FAR
        )
        whole = _states(found.figures)
        assert _sum([hour.totals for hour in found.hours]) == whole
        assert _sum([band.totals for band in found.bands]) == whole
        assert [band.span for band in found.bands] == list(spans)
        assert all(0 <= hour.hour <= 23 for hour in found.hours)


@given(zones())
def test_p_hora_repetida_junta(zone: Zone) -> None:
    """R-EXP-9 (regla de E5): una fila por hora de pared; la repetida del atraso, junta."""
    in_zone = zone.in_zone()
    for day in zone.days:
        start, end = zone.day_span(day)
        found = day_in_zone(
            in_zone, start=start, end=end, timezone=zone.timezone, band_spans=(), now=_NOW_FAR
        )
        hours = [hour.hour for hour in found.hours]
        assert hours == sorted(set(hours))
        of_day = [p for p in zone.series() if start <= p.minute_utc < end]
        merged: dict[int, StateTotals] = {}
        for key, value in by_local_hour(of_day, zone.timezone).items():
            merged[key.hour] = merged.get(key.hour, StateTotals()) + value
        assert {hour.hour: hour.totals for hour in found.hours} == merged


@given(zones())
def test_p_particion_aditiva(zone: Zone) -> None:
    in_zone = zone.in_zone()
    days = [period_figures(in_zone, *zone.day_span(day), _NOW_FAR) for day in zone.days]
    whole = period_figures(in_zone, zone.start, zone.end, _NOW_FAR)
    assert combine(days) == whole


@given(zones())
def test_p_meses_juntos(zone: Zone) -> None:
    one = ZoneInZone(months=(zone.month(Span(zone.start, zone.end)),))
    two = zone.in_zone()
    for day in zone.days:
        start, end = zone.day_span(day)
        assert period_figures(one, start, end, _NOW_FAR) == period_figures(
            two, start, end, _NOW_FAR
        )
    facts = zone.facts()
    assert observation_figures(one, facts) == observation_figures(two, facts)


# --- el resumen ------------------------------------------------------------------------------


@given(zones(), st.lists(st.integers(0, 24 * 60 - 1), max_size=4))
def test_p_resumen_igual_al_dia(zone: Zone, cuts: list[int]) -> None:
    in_zone = zone.in_zone()
    created = zone.start - _DAY
    summary = period_summary(
        days=zone.days,
        zone=zone.timezone,
        now=_NOW_FAR,
        created_at=created,
        slots=(),
        presence=(),
        observations=(),
        cuts=band_cuts(time(minute // 60, minute % 60) for minute in cuts),
        in_zone=in_zone,
    )
    for day, found in zip(zone.days, summary.days, strict=True):
        report = day_report(
            day=day,
            zone=zone.timezone,
            now=_NOW_FAR,
            created_at=created,
            minutes=(),
            observations=(),
            in_zone=in_zone,
        )
        assert report.in_zone is not None
        assert found.in_zone == report.in_zone.figures
    whole = summary.in_zone
    assert whole is not None
    assert whole == period_figures(in_zone, zone.start, zone.end, _NOW_FAR)
    assert summary.in_zone_hours is not None and summary.bands is not None
    assert _sum([hour.totals for hour in summary.in_zone_hours]) == _states(whole)
    assert _sum([band.in_zone or StateTotals() for band in summary.bands]) == _states(whole)


@given(zones())
def test_summary_without_figures_in_one_day_has_none(zone: Zone) -> None:
    """D11: si un día del periodo no es calculable, el periodo, sus horas y sus franjas tampoco."""
    broken = ZoneInZone(months=(zone.month(Span(zone.start, zone.end), computable=False),))
    found = summary_in_zone(
        broken,
        days=[zone.day_span(day) for day in zone.days],
        timezone=zone.timezone,
        cuts=(0,),
        now=_NOW_FAR,
    )
    assert found is None
    figures = period_figures(broken, zone.start, zone.end, _NOW_FAR)
    assert figures.status is InZoneStatus.NOT_COMPUTABLE
    assert (figures.confirmed_ms, figures.counted_ms, figures.ratio) == (None, None, None)
    days = [period_figures(broken, *zone.day_span(day), _NOW_FAR) for day in zone.days]
    joined = combine(days)
    assert (joined.status, joined.counted_ms, joined.observable_ms) == (
        InZoneStatus.NOT_COMPUTABLE,
        None,
        None,
    )


# --- lo que no suma y el ensayo --------------------------------------------------------------


@given(zones(), st.data())
def test_p_excluidos_neutros(zone: Zone, data: st.DataObject) -> None:
    in_zone = zone.in_zone()
    extra = []
    for index, episode in enumerate(zone.episodes()):
        kind = data.draw(st.sampled_from(("false_positive", "authorized_operation", "family")))
        extra.append(
            replace(
                episode,
                episode_id=uuid.uuid5(episode.episode_id, f"neutro-{index}"),
                classification_outcome="confirmed" if kind == "family" else kind,
                family="guard_bypass" if kind == "family" else episode.family,
            )
        )
    noisy = replace(zone, case=zone.case.with_episodes((*zone.case.episodes, *extra)))
    with_noise = noisy.in_zone()
    for day in zone.days:
        start, end = zone.day_span(day)
        before = day_in_zone(
            in_zone, start=start, end=end, timezone=zone.timezone, band_spans=(), now=_NOW_FAR
        )
        after = day_in_zone(
            with_noise, start=start, end=end, timezone=zone.timezone, band_spans=(), now=_NOW_FAR
        )
        assert after == before
    figures = observation_figures(with_noise, noisy.facts())
    for episode in extra:
        assert figures[episode.episode_id].counted_ms == 0
        assert figures[episode.episode_id].controlled_ms == 0


@given(zones(with_trial=True))
def test_p_ensayo_igual_en_todas(zone: Zone) -> None:
    """A-152: el ensayo fuera de la serie y lo anterior a ``counts_from`` fuera de lo contado. Los
    días suman lo mismo que el indicador mensual del rato y ninguna observación del ensayo aporta
    nada; las demás aportan lo mismo en la observación que en la serie."""
    in_zone = zone.in_zone()
    days = combine([period_figures(in_zone, *zone.day_span(day), _NOW_FAR) for day in zone.days])
    monthly = compute_exposure(
        period=Span(zone.start, zone.end),
        episodes=zone.episodes(),
        observable=[zone.case.span(pair) for pair in zone.case.observable],
        revoked=[zone.case.span(pair) for pair in zone.case.revoked],
        hard_signal=True,
        threshold_percent=_THRESHOLD,
        timezone=zone.timezone,
        single_occupancy=False,
        window_minutes=60,
        counts_from=zone.case.counts_from_at,
    )
    assert (days.confirmed_ms, days.pending_ms, days.controlled_ms, days.observable_ms) == (
        monthly.confirmed_ms,
        monthly.pending_ms,
        monthly.controlled_ms,
        monthly.observable_ms,
    )
    assert days.status.value == monthly.status.value
    figures = observation_figures(in_zone, zone.facts())
    for episode_id in zone.trial:
        assert figures[episode_id].status is CountedStatus.TRIAL
        assert (figures[episode_id].counted_ms, figures[episode_id].controlled_ms) == (0, 0)


@given(zones())
def test_p_observacion_igual_a_la_serie(zone: Zone) -> None:
    in_zone = zone.in_zone()
    given_ = by_episode(zone.series())
    figures = observation_figures(in_zone, zone.facts())
    for facts in zone.facts():
        figure = figures[facts.episode_id]
        amount = given_.get(facts.episode_id, StateTotals())
        assert figure.time_in_zone_ms == to_ms(facts.ended_at) - _WAIT_MS - to_ms(facts.started_at)
        if figure.status is CountedStatus.COUNTS:
            assert figure.counted_ms == amount.confirmed_ms + amount.pending_ms
        elif figure.status is CountedStatus.CONTROLLED:
            assert figure.controlled_ms == amount.controlled_ms
        else:
            assert (figure.counted_ms, figure.controlled_ms) == (0, 0)
        assert figure.uncovered_ms is not None and figure.uncovered_ms >= 0
        if figure.shared_ms is not None:
            assert figure.shared_ms >= 0


# --- zona unipersonal ------------------------------------------------------------------------


@given(zones(), st.sampled_from((15, 45, 60, 90, 480)), st.integers(0, 10 * 60))
def test_p_unipersonal_sin_grano_fino(zone: Zone, window: int, closed_minutes: int) -> None:
    in_zone = zone.in_zone()
    series = zone.series()
    closed_before = zone.end - timedelta(minutes=closed_minutes)
    width = timedelta(minutes=window)
    for day in zone.days:
        start, end = zone.day_span(day)
        found = single_day_in_zone(
            in_zone,
            start=start,
            end=end,
            window_minutes=window,
            closed_before=closed_before,
            now=_NOW_FAR,
        )
        assert found.hours == () and found.bands == ()
        assert found.figures.ratio is None and found.figures.single_occupancy
        # Oráculo: cada porción va a la ventana de la cuadrícula única que la contiene; la ventana
        # es del día en que empieza y solo cuenta si ya cerró.
        expected = StateTotals()
        for piece in series:
            begins = bucket_start(piece.minute_utc, window)
            if begins.astimezone(zone.timezone).date() == day and begins + width <= closed_before:
                expected += totals((piece,))
        if not found.figures.has_figures:
            # Una ventana que pasa del rato leído: sin los meses, nunca una cifra a medias.
            assert found.figures.status is InZoneStatus.UNAVAILABLE
            continue
        assert _states(found.figures) == expected
        assert _sum([w.totals for w in found.windows]) == expected
        for each in found.windows:
            begins = start + timedelta(minutes=each.span[0])
            assert each.span[1] - each.span[0] == window
            assert bucket_start(begins, window) == begins
            assert begins + width <= closed_before


# --- varias zonas ----------------------------------------------------------------------------


@given(st.lists(zones(), min_size=1, max_size=3), st.booleans())
def test_p_nodo_suma_de_zonas(members: list[Zone], same_machine: bool) -> None:
    figures = [
        period_figures(member.in_zone(), member.start, member.end, _NOW_FAR) for member in members
    ]
    node = node_in_zone(figures, same_machine=same_machine)
    assert node.figures.confirmed_ms == sum(f.confirmed_ms or 0 for f in figures)
    assert node.figures.pending_ms == sum(f.pending_ms or 0 for f in figures)
    assert node.figures.controlled_ms == sum(f.controlled_ms or 0 for f in figures)
    assert node.figures.observable_ms == max(f.observable_ms or 0 for f in figures)
    if node.ratio is not None:
        assert 0 <= node.ratio <= 1
    if not same_machine and len(figures) > 1:
        assert node.ratio is None


def test_the_states_a_period_without_episodes_is_zero_not_none() -> None:
    """Un día observable sin ningún caso es 0 (calculado), nunca «sin dato»."""
    zone = ZoneInfo("America/Bogota")
    start = _midnight(date(2026, 11, 10), zone)
    end = start + _DAY
    month = InZoneMonth(
        part=MonthPart(
            span=Span(start, end),
            computable=True,
            counted=((to_ms(start), to_ms(end)),),
            series=(),
            losses=(),
        ),
        observable=((to_ms(start), to_ms(end)),),
        threshold_percent=_THRESHOLD,
    )
    figures = period_figures(ZoneInZone(months=(month,)), start, end, _NOW_FAR)
    assert (figures.status, figures.counted_ms, figures.controlled_ms, figures.ratio) == (
        InZoneStatus.COMPUTED,
        0,
        0,
        0.0,
    )


def test_the_node_percentage_is_up_to_and_never_passes_one() -> None:
    """R-EXP-10: dos zonas con personas a la vez suman más que lo observable de una; el porcentaje
    del nodo se lee «hasta» y se queda en 1."""
    figures = InZoneFigures(
        status=InZoneStatus.COMPUTED,
        in_progress=False,
        period_ms=1_000,
        threshold_percent=_THRESHOLD,
        confirmed_ms=600,
        pending_ms=0,
        controlled_ms=0,
        observable_ms=1_000,
    )
    node = node_in_zone([figures, figures])
    assert (node.figures.counted_ms, node.figures.observable_ms, node.ratio) == (1_200, 1_000, 1.0)


def test_a_node_with_a_zone_without_hard_signal_is_not_computable() -> None:
    """D11 en el nodo: con una zona «no calculable», el nodo tampoco da cifra ni porcentaje."""
    computed = InZoneFigures(
        status=InZoneStatus.COMPUTED,
        in_progress=False,
        period_ms=1_000,
        threshold_percent=_THRESHOLD,
        confirmed_ms=600,
        pending_ms=0,
        controlled_ms=0,
        observable_ms=1_000,
    )
    missing = replace(
        computed,
        status=InZoneStatus.NOT_COMPUTABLE,
        confirmed_ms=None,
        pending_ms=None,
        controlled_ms=None,
        observable_ms=None,
    )
    node = node_in_zone([computed, missing])
    assert (node.figures.status, node.figures.counted_ms, node.ratio) == (
        InZoneStatus.NOT_COMPUTABLE,
        None,
        None,
    )


def test_combine_recomputes_the_status_on_the_sum() -> None:
    """Revisión del PR 443, B2: un día ``partial`` y otro ``computed`` juntos son ``computed`` si
    lo observable de los dos llega al umbral, como el periodo entero (no el peor de los dos)."""
    zone = ZoneInfo("America/Bogota")
    first = _midnight(date(2026, 11, 10), zone)
    middle, end = first + _DAY, first + 2 * _DAY
    # El primer día, 70 % observable (bajo el 80 %); el segundo, entero: 85 % en los dos.
    seen = (
        (to_ms(first), to_ms(first) + 70 * 864_000),
        (to_ms(middle), to_ms(end)),
    )
    month = InZoneMonth(
        part=MonthPart(span=Span(first, end), computable=True, counted=seen, series=(), losses=()),
        observable=seen,
        threshold_percent=_THRESHOLD,
    )
    in_zone = ZoneInZone(months=(month,))
    days = [
        period_figures(in_zone, first, middle, _NOW_FAR),
        period_figures(in_zone, middle, end, _NOW_FAR),
    ]
    assert [day.status for day in days] == [InZoneStatus.PARTIAL, InZoneStatus.COMPUTED]
    whole = period_figures(in_zone, first, end, _NOW_FAR)
    assert whole.status is InZoneStatus.COMPUTED
    assert combine(days) == whole


def _repeated_hour_zone(
    timezone: ZoneInfo, day: date, passes: tuple[datetime, datetime]
) -> tuple[ZoneInZone, datetime, datetime]:
    """Una zona con un caso confirmado de 10 s en cada pasada de la hora repetida de ``day``."""
    start, end = _midnight(day, timezone), _midnight(day + _DAY, timezone)
    pieces = tuple(
        MinuteSlice(
            minute_utc=moment,
            episode_id=uuid.UUID(int=index + 1),
            state=EpisodeState.CONFIRMED,
            ms=10_000,
        )
        for index, moment in enumerate(passes)
    )
    whole = ((to_ms(start), to_ms(end)),)
    month = InZoneMonth(
        part=MonthPart(
            span=Span(start, end), computable=True, counted=whole, series=pieces, losses=()
        ),
        observable=whole,
        threshold_percent=_THRESHOLD,
    )
    return ZoneInZone(months=(month,)), start, end


@pytest.mark.parametrize(
    ("timezone", "day", "hour", "passes"),
    [
        # Santiago atrasa a medianoche del 05-04: las 23 h del 04-04 pasan dos veces (-03 y -04).
        (
            "America/Santiago",
            date(2026, 4, 4),
            23,
            (datetime(2026, 4, 5, 2, 30, tzinfo=UTC), datetime(2026, 4, 5, 3, 30, tzinfo=UTC)),
        ),
        # Madrid atrasa a las 03:00 del 25-10: las 02 h pasan dos veces (+02 y +01).
        (
            "Europe/Madrid",
            date(2026, 10, 25),
            2,
            (datetime(2026, 10, 25, 0, 30, tzinfo=UTC), datetime(2026, 10, 25, 1, 30, tzinfo=UTC)),
        ),
    ],
)
def test_the_repeated_hour_is_one_row_with_both_passes(
    timezone: str, day: date, hour: int, passes: tuple[datetime, datetime]
) -> None:
    """R-EXP-9 (revisión del PR 443, B3): con porciones en las dos pasadas de la hora repetida,
    el día y el resumen dan **una** fila de esa hora con la suma."""
    zone = ZoneInfo(timezone)
    assert passes[0].astimezone(zone).hour == passes[1].astimezone(zone).hour == hour
    assert passes[0].astimezone(zone).utcoffset() != passes[1].astimezone(zone).utcoffset()
    in_zone, start, end = _repeated_hour_zone(zone, day, passes)
    found = day_in_zone(in_zone, start=start, end=end, timezone=zone, band_spans=(), now=_NOW_FAR)
    assert [(row.hour, row.totals.confirmed_ms) for row in found.hours] == [(hour, 20_000)]
    summary = summary_in_zone(in_zone, days=[(start, end)], timezone=zone, cuts=(0,), now=_NOW_FAR)
    assert summary is not None
    assert [(row.hour, row.totals.confirmed_ms) for row in summary[0]] == [(hour, 20_000)]


@given(zones(), st.data())
def test_p_ensayo_por_instante_igual_que_proceso(zone: Zone, data: st.DataObject) -> None:
    """A-152 con una sola regla (A-154, E5 y E7): con un corte cualquiera de la zona, lo anterior
    es del ensayo (``trial_ms``), no suma ni entra en lo observable; lo que suma y lo del ensayo
    son lo de la serie sin corte, y Proceso (``row_in_zone``) da lo mismo con los mismos meses."""
    low, high = to_ms(zone.start), to_ms(zone.end)
    cut = from_ms(data.draw(st.integers(low, high)))
    plain = zone.in_zone()
    cut_zone = replace(plain, trial_before=cut)
    months = tuple(
        SeriesMonth(
            start=month.part.span.start,
            end=month.part.span.end,
            status=FleetStatus.COMPUTED,
            series=tuple(month.part.series),
            observable=month.observable,
            threshold_percent=month.threshold_percent,
        )
        for month in plain.months
    )
    for day in zone.days:
        start, end = zone.day_span(day)
        whole = period_figures(plain, start, end, _NOW_FAR)
        found = period_figures(cut_zone, start, end, _NOW_FAR)
        assert (found.counted_ms or 0) + (found.trial_ms or 0) == whole.counted_ms
        assert found.controlled_ms is not None and whole.controlled_ms is not None
        assert found.controlled_ms <= whole.controlled_ms
        process = row_in_zone(
            start, end, months, now=_NOW_FAR, closed_before=_NOW_FAR, trial_before=cut
        )
        assert (found.counted_ms, found.trial_ms, found.controlled_ms, found.observable_ms) == (
            process.counted_ms,
            process.trial_ms,
            process.controlled_ms,
            process.observable_ms,
        )
        assert found.ratio == process.ratio
        day_figures = day_in_zone(
            cut_zone, start=start, end=end, timezone=zone.timezone, band_spans=(), now=_NOW_FAR
        )
        assert _sum([hour.totals for hour in day_figures.hours]) == _states(found)
