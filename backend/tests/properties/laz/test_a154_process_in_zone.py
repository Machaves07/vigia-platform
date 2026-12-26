"""Proceso desde la serie única del tiempo en zona (A-154, E7; R-EXP-4 a 10; D3, D4, D5 y D11).

Los indicadores de Proceso (``fleet.application.indicators``) cortan **por instante** la misma
serie que pliega el indicador mensual, con sus mismos insumos (``zone_indicators.series_month``
sobre ``MonthInputs``). Los oráculos son independientes de ``row_in_zone``: el indicador mensual
(``compute_exposure``), la serie recortada con ``zone_exposure.totals`` y la aritmética de
intervalos de esta prueba.

Propiedades (nombres de la § 5 del plan de A-154):

- ``p_turnos_igual_al_rango``: cualquier reparto del rato en turnos seguidos suma, estado por
  estado, lo mismo que el rato entero, y cada turno es la serie de su rato;
- ``p_aporte_igual_al_mensual``: el mes de Proceso (la suma de sus filas) es el indicador mensual:
  confirmados, por revisar y, aparte, riesgo controlado;
- ``p_aporte_no_supera_propio``: lo que una fila suma (y su riesgo controlado) nunca pasa de la
  unión de los ratos en zona de los episodios que cuentan, dentro de la fila y de lo contado;
- ``p_excluidos_neutros``: añadir falsas alarmas, trabajos autorizados o familias y tiers que no
  suman no cambia ninguna cifra de ninguna fila;
- ``p_unipersonal_sin_grano_fino``: en una zona unipersonal cada fila es la suma de ventanas
  enteras y cerradas de la cuadrícula única que empiezan en ella; mover un corte dentro de una
  ventana no cambia nada (ningún minuto suelto se deduce restando dos filas);
- ``p_ensayo_igual_en_todas``: con ``counts_from``, lo anterior no suma en ninguna fila, el mes
  de Proceso sigue siendo el mensual y ``process_rows`` aparta los días del ensayo.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

from hypothesis import assume, given
from hypothesis import strategies as st

from tests.properties.laz.strategies.zone_exposure import FAMILIES, SeriesCase, series_cases
from vigia_platform.accreditation.exposure.compute import EpisodeInput
from vigia_platform.accreditation.exposure.service import MonthInputs
from vigia_platform.fleet.application.indicators import (
    InZone,
    InZoneStatus,
    PeriodRow,
    SeriesMonth,
    Treatments,
    combine_in_zone,
    row_in_zone,
    totals,
    with_in_zone,
)
from vigia_platform.fleet.application.zone_indicators import process_rows, series_month
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import (
    COUNTED_FAMILIES,
    COUNTED_TIER,
    MINUTE_MS,
    StateTotals,
    counts,
    from_ms,
    state_of,
    to_ms,
)
from vigia_platform.loop.domain.zone_exposure import totals as series_totals

PLANT = uuid.UUID(int=1)
ZONE = uuid.UUID(int=101)
_FAR = timedelta(days=30)
_EXCLUDED_OUTCOMES = ("false_positive", "authorized_operation")


def _inputs(case: SeriesCase, *, single: bool = False, window: int = 60) -> MonthInputs:
    """El caso como lo leería ``ExposureService.month_inputs``: su rato es el «mes»."""
    period = case.period_span
    return MonthInputs(
        zone_id=ZONE,
        plant_id=PLANT,
        timezone=str(case.timezone),
        period="2026-11",
        start=period.start,
        end=period.end,
        now=period.end + _FAR,
        not_computable_reason_es=None,
        episodes=case.episodes,
        observable=tuple(case.span(pair) for pair in case.observable),
        revoked=tuple(case.span(pair) for pair in case.revoked),
        counts_from=case.counts_from_at,
        counts_from_day=None,
        trial_subjects=frozenset(),
        losses=(),
        threshold_percent=80,
        single_occupancy=single,
        window_minutes=window,
    )


def _floor(moment: datetime) -> datetime:
    return from_ms(to_ms(moment) - to_ms(moment) % MINUTE_MS)


def _ceil(moment: datetime) -> datetime:
    return from_ms(-(-to_ms(moment) // MINUTE_MS) * MINUTE_MS)


def _row(start: datetime, end: datetime, day: date | None = None) -> PeriodRow:
    return PeriodRow(
        plant_id=PLANT,
        area_id=None,
        zone_id=ZONE,
        shift_date=day or start.date(),
        shift_label="00:00-00:00",
        start=start,
        end=end,
        minutes_expected=0,
        minutes_received=0,
        running_ms=0,
        presence_running_ms=0,
    )


def _envelope(case: SeriesCase) -> tuple[datetime, datetime]:
    """El rato del caso llevado a minutos enteros (los bordes de un turno caen en minuto)."""
    period = case.period_span
    return _floor(period.start), _ceil(period.end)


@st.composite
def _cuts(draw: st.DrawFn, start: datetime, end: datetime) -> list[datetime]:
    """Cortes en minuto entero dentro de ``[start, end]``, en orden, con los dos bordes."""
    minutes = (to_ms(end) - to_ms(start)) // MINUTE_MS
    inner = draw(st.lists(st.integers(1, max(1, minutes - 1)), max_size=6, unique=True))
    points = sorted({0, minutes, *(m for m in inner if 0 < m < minutes)})
    return [start + timedelta(minutes=m) for m in points]


def _rows(cuts: Sequence[datetime]) -> list[PeriodRow]:
    return [_row(low, high) for low, high in pairwise(cuts)]


def _in_zone(
    rows: Iterable[PeriodRow], month: SeriesMonth, *, closed_before: datetime | None = None
) -> tuple[PeriodRow, ...]:
    now = month.end + _FAR
    return with_in_zone(
        rows,
        {ZONE: (month,)},
        now=now,
        closed_before=now if closed_before is None else closed_before,
    )


def _states(figure: InZone) -> tuple[int | None, int | None, int | None]:
    return figure.confirmed_ms, figure.pending_ms, figure.controlled_ms


def _sum(figures: Iterable[InZone]) -> tuple[int, int, int]:
    found = [_states(figure) for figure in figures]
    return (
        sum(f[0] or 0 for f in found),
        sum(f[1] or 0 for f in found),
        sum(f[2] or 0 for f in found),
    )


@given(st.data())
def test_p_turnos_igual_al_rango(data: st.DataObject) -> None:
    case = data.draw(series_cases())
    start, end = _envelope(case)
    month = series_month(_inputs(case))
    cuts = data.draw(_cuts(start, end))
    shifts = _in_zone(_rows(cuts), month)
    (whole,) = _in_zone([_row(start, end)], month)
    assert _sum(row.in_zone for row in shifts) == _states(whole.in_zone)
    # Y cada turno es la serie de su rato, cortada por instante.
    for row in shifts:
        expected = series_totals(month.series, start=row.start, end=row.end)
        assert _states(row.in_zone) == (
            expected.confirmed_ms,
            expected.pending_ms,
            expected.controlled_ms,
        )
    # El grupo de los turnos (como un día de Proceso) es la suma de sus turnos.
    group = totals(shifts, Treatments()).in_zone
    assert _states(group) == _states(whole.in_zone)


@given(st.data())
def test_p_aporte_igual_al_mensual(data: st.DataObject) -> None:
    case = data.draw(series_cases())
    inputs = _inputs(case)
    start, end = _envelope(case)
    rows = _in_zone(_rows(data.draw(_cuts(start, end))), series_month(inputs))
    monthly = inputs.figures()
    of_month = totals(rows, Treatments()).in_zone
    assert of_month.status in (InZoneStatus.COMPUTED, InZoneStatus.PARTIAL)
    assert (of_month.confirmed_ms, of_month.pending_ms) == (
        monthly.confirmed_ms,
        monthly.pending_ms,
    )
    assert of_month.counted_ms == (monthly.confirmed_ms or 0) + (monthly.pending_ms or 0)
    # El riesgo controlado va aparte: el de la serie del mensual, nunca sumado.
    assert of_month.controlled_ms == series_totals(inputs.series()).controlled_ms


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for low, high in sorted(span for span in spans if span[1] > span[0]):
        if result and low <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], high))
        else:
            result.append((low, high))
    return result


def _measure_inside(spans: Iterable[tuple[int, int]], inside: Iterable[tuple[int, int]]) -> int:
    total = 0
    zone = _merged(inside)
    for low, high in _merged(spans):
        for a, b in zone:
            total += max(0, min(high, b) - max(low, a))
    return total


@given(st.data())
def test_p_aporte_no_supera_propio(data: st.DataObject) -> None:
    case = data.draw(series_cases())
    start, end = _envelope(case)
    rows = _in_zone(_rows(data.draw(_cuts(start, end))), series_month(_inputs(case)))
    counted = case.counted()
    for row in rows:
        low, high = to_ms(row.start), to_ms(row.end)
        own = [
            (max(low, to_ms(e.started_at)), min(high, to_ms(e.last_seen_at)))
            for e in case.episodes
            if counts(e.family, e.tier)
            and state_of(e.classification_outcome).value in ("confirmed", "pending", "controlled")
        ]
        ceiling = _measure_inside(own, counted)
        figure = row.in_zone
        assert (figure.counted_ms or 0) + (figure.controlled_ms or 0) <= ceiling
        assert (figure.counted_ms or 0) + (figure.controlled_ms or 0) <= high - low


@st.composite
def _excluded(draw: st.DrawFn, case: SeriesCase) -> tuple[EpisodeInput, ...]:
    """Episodios que no se quedan ningún instante: falsa alarma, trabajo autorizado, o una familia
    o un tier que no suman, en cualquier estado."""
    found = []
    for index in range(draw(st.integers(1, 4))):
        start = draw(st.integers(0, 4 * 3_600_000))
        seen = draw(st.integers(start, start + 60 * 60_000))
        if draw(st.booleans()):
            family = draw(st.sampled_from(sorted(COUNTED_FAMILIES)))
            tier = COUNTED_TIER
            outcome = draw(st.sampled_from(_EXCLUDED_OUTCOMES))
        else:
            family = draw(st.sampled_from([f for f in FAMILIES if f not in COUNTED_FAMILIES]))
            tier = draw(st.sampled_from(("tier_1", "tier_2")))
            outcome = draw(st.sampled_from((None, "confirmed", "controlled_risk")))
        found.append(
            EpisodeInput(
                episode_id=uuid.UUID(int=10**30 + index),
                family=family,
                tier=tier,
                started_at=case.at(start),
                ended_at=case.at(seen + 3_000),
                last_seen_at=case.at(seen),
                classification_outcome=outcome,
            )
        )
    return tuple(found)


@given(st.data())
def test_p_excluidos_neutros(data: st.DataObject) -> None:
    case = data.draw(series_cases())
    more = case.with_episodes((*case.episodes, *data.draw(_excluded(case))))
    start, end = _envelope(case)
    rows = _rows(data.draw(_cuts(start, end)))
    before = _in_zone(rows, series_month(_inputs(case)))
    after = _in_zone(rows, series_month(_inputs(more)))
    assert [_states(r.in_zone) for r in before] == [_states(r.in_zone) for r in after]


@given(st.data(), st.sampled_from((15, 45, 60, 120)))
def test_p_unipersonal_sin_grano_fino(data: st.DataObject, window: int) -> None:
    case = data.draw(series_cases())
    month = series_month(_inputs(case, single=True, window=window))
    assert month.window_minutes == window
    start, end = _envelope(case)
    width = timedelta(minutes=window)
    closed_before = data.draw(
        st.sampled_from((end + _FAR, end, start + (end - start) / 2))
    ).replace(microsecond=0)
    cuts = data.draw(_cuts(start, end))
    rows = _in_zone(_rows(cuts), month, closed_before=closed_before)
    for row in rows:
        # Cada fila es la suma de ventanas enteras y cerradas que empiezan en ella.
        expected = StateTotals()
        for piece in month.series:
            opens = bucket_start(piece.minute_utc, window)
            if row.start <= opens < row.end and opens + width <= closed_before:
                expected += series_totals((piece,))
        assert _states(row.in_zone) == (
            expected.confirmed_ms,
            expected.pending_ms,
            expected.controlled_ms,
        )
        assert row.in_zone.ratio is None
    # Mover el fin de una fila dentro de la misma ventana (sin cruzar un inicio de ventana) no
    # cambia nada: restar dos filas nunca da un minuto suelto.
    moment = data.draw(st.integers(1, max(1, (to_ms(end) - to_ms(start)) // MINUTE_MS - 1)))
    cut = start + timedelta(minutes=moment)
    opens = bucket_start(cut, window)
    assume(start < opens < cut)
    later = min(opens + width, end)
    assume(later > cut)
    (one,) = _in_zone([_row(start, cut)], month, closed_before=closed_before)
    other_minutes = data.draw(st.integers(0, (to_ms(later) - to_ms(cut)) // MINUTE_MS - 1))
    (two,) = _in_zone(
        [_row(start, cut + timedelta(minutes=other_minutes))], month, closed_before=closed_before
    )
    if bucket_start(cut + timedelta(minutes=other_minutes), window) == opens:
        assert _states(one.in_zone) == _states(two.in_zone)


@given(st.data())
def test_p_ensayo_igual_en_todas(data: st.DataObject) -> None:
    """A-152 con una sola regla (revisión de E7, B1): lo anterior al corte de la zona, por instante,
    no suma en ninguna fila y sale aparte en ``trial_ms``, **pida el rango que pida** y haya
    llegado o no la fecha. Lo que suma es el mensual con el corte; lo del ensayo, lo que el mismo
    rato sin corte suma de más; y ``process_rows`` solo aparta días si el rango cruza la fecha."""
    case = data.draw(series_cases())
    start, end = _envelope(case)
    minutes = (to_ms(end) - to_ms(start)) // MINUTE_MS
    counts_from = start + timedelta(minutes=data.draw(st.integers(0, minutes)))
    uncut = replace(case, counts_from=None)
    cut = replace(case, counts_from=(counts_from - case.origin) // timedelta(milliseconds=1))
    # El mes tal como lo lee el mensual cuando el periodo es entero anterior (sin corte): Proceso
    # corta por su cuenta con el corte de la zona.
    month = series_month(_inputs(uncut))
    now = month.end + _FAR
    whole = _rows([start, end])
    rows = with_in_zone(
        _rows(data.draw(_cuts(start, end))),
        {ZONE: (month,)},
        now=now,
        closed_before=now,
        trial_before={ZONE: counts_from},
    )
    for row in rows:
        if row.end <= counts_from:
            assert (row.in_zone.counted_ms, row.in_zone.controlled_ms) == (0, 0)
            assert row.in_zone.observable_ms == 0
    of_month = totals(rows, Treatments()).in_zone
    with_cut = _inputs(cut).figures()
    without = _inputs(uncut).figures()
    assert of_month.counted_ms == (with_cut.confirmed_ms or 0) + (with_cut.pending_ms or 0)
    assert of_month.trial_ms == (
        (without.confirmed_ms or 0) + (without.pending_ms or 0) - (of_month.counted_ms or 0)
    )
    # Pida el rango que pida: el rato entero da lo mismo que la suma de sus filas.
    (one,) = with_in_zone(
        whole, {ZONE: (month,)}, now=now, closed_before=now, trial_before={ZONE: counts_from}
    )
    assert (one.in_zone.counted_ms, one.in_zone.trial_ms) == (
        of_month.counted_ms,
        of_month.trial_ms,
    )
    # El porcentaje es sobre lo observable desde el corte (D8).
    observable_since = sum(
        max(0, min(to_ms(end), b) - max(to_ms(counts_from), a)) for a, b in month.observable
    )
    assert of_month.observable_ms == observable_since
    # process_rows aparta los días anteriores solo si el rango cruza la fecha (A-152, punto 3); sin
    # ella, todos. Lo que suma no cambia: lo corta trial_cuts.
    day = data.draw(st.dates(date(2026, 1, 1), date(2027, 12, 31)))
    first = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    days = [
        _row(first + timedelta(days=i), first + timedelta(days=i + 1), day + timedelta(days=i))
        for i in range(4)
    ]
    assert process_rows(days, frozenset({ZONE})) == tuple(days)
    assert process_rows(days, frozenset()) == ()
    since = day + timedelta(days=data.draw(st.integers(0, 4)))
    kept = process_rows(days, frozenset({ZONE}), {ZONE: since})
    assert [row.shift_date for row in kept] == [r.shift_date for r in days if r.shift_date >= since]


def test_without_hard_signal_or_without_an_input_no_row_has_a_figure() -> None:
    """D11: sin señal dura, «no calculable» y ninguna cifra (nunca 0); sin un insumo, «sin dato».
    El peor estado manda en el grupo, también entre zonas (R-EXP-10)."""
    start = datetime(2026, 11, 10, 5, tzinfo=UTC)
    end = start + timedelta(hours=8)
    blind = SeriesMonth(start=start - _FAR, end=end + _FAR, status=InZoneStatus.NOT_COMPUTABLE)
    missing = replace(blind, status=InZoneStatus.UNAVAILABLE)
    for month, status in (
        (blind, InZoneStatus.NOT_COMPUTABLE),
        (missing, InZoneStatus.UNAVAILABLE),
    ):
        figure = row_in_zone(start, end, (month,), now=end, closed_before=end)
        assert figure.status is status
        assert (figure.confirmed_ms, figure.pending_ms, figure.controlled_ms) == (None, None, None)
        assert figure.counted_ms is None and figure.ratio is None
    seen = SeriesMonth(
        start=start - _FAR,
        end=end + _FAR,
        status=InZoneStatus.COMPUTED,
        observable=((to_ms(start), to_ms(end)),),
        threshold_percent=80,
    )
    other = uuid.UUID(int=202)
    rows = (
        replace(
            _row(start, end), in_zone=row_in_zone(start, end, (seen,), now=end, closed_before=end)
        ),
        replace(
            _row(start, end),
            zone_id=other,
            in_zone=row_in_zone(start, end, (blind,), now=end, closed_before=end),
        ),
    )
    group = combine_in_zone(rows)
    assert group.status is InZoneStatus.NOT_COMPUTABLE and group.counted_ms is None
    assert group.zones == 2
    # Una zona sola, con todo observable: 0 calculado (no «no calculable») y porcentaje 0.
    alone = combine_in_zone(rows[:1])
    assert (alone.status, alone.counted_ms, alone.ratio) == (InZoneStatus.COMPUTED, 0, 0.0)
    # Sin meses leídos de la zona, «sin dato».
    (unread,) = with_in_zone([_row(start, end)], {}, now=end, closed_before=end)
    assert unread.in_zone.status is InZoneStatus.UNAVAILABLE
