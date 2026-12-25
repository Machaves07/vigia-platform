"""El tiempo en zona guardado de cada episodio (A-154, E4; ``loop.domain.episode_time_in_zone``).

Propiedades sobre los casos de la serie única (``strategies.zone_exposure``: todas las familias,
tiers y estados, husos con cambio de hora, cobertura con huecos, compuerta revocada y
``counts_from``), con el rato partido en «meses» por un corte cualquiera:

- ``p_union_no_duplica``: lo que aportan las filas suma exactamente la serie (un mismo rato con
  varias observaciones cuenta una vez), estado por estado, y el riesgo controlado nunca entra en lo
  que suma;
- ``p_meses_aditivos``: partir el rato en dos meses no cambia la cifra de ningún episodio;
- ``p_fila_acotada``: lo que aporta ≤ lo propio contado ≤ el tiempo en zona, y el tiempo en zona es
  el de A-153 (sin la espera de cierre);
- ``p_lista_igual_detalle``: con la fila vigente, la lista y el detalle dan el mismo tiempo en zona
  y la lista lo que guarda la fila; sin fila (o con una vieja), las dos lo calculan al vuelo con la
  misma función, y solo difieren si la zona se perdió en la espera de cierre;
- ``p_no_calculable``: sin señal dura, ninguna cifra de serie (nunca 0) y el tiempo en zona sigue;
- ``p_cruza_a_un_mes_no_calculable`` (M6, A-154 E7): a caballo de un mes sin señal dura, lo que
  aporta es lo de su parte calculable, lo mismo que el mensual de ese mes.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.properties.laz.strategies.zone_exposure import SeriesCase, series_cases
from vigia_platform.loop.domain.episode_time_in_zone import (
    NO_FIGURE,
    RULE_VERSION,
    CountedStatus,
    EpisodeFacts,
    EpisodeFigures,
    MonthPart,
    StoredFigures,
    counted_status,
    detail_time_in_zone,
    episode_figures,
    listed_time_in_zone,
)
from vigia_platform.loop.domain.zone_exposure import (
    EpisodeState,
    Span,
    StateTotals,
    by_episode,
    state_of,
    to_ms,
    totals,
)

_MS = timedelta(milliseconds=1)
_BEFORE = timedelta(hours=2)
_AFTER = timedelta(hours=6)


def _facts(case: SeriesCase, *, trial: frozenset[uuid.UUID] = frozenset()) -> list[EpisodeFacts]:
    """Cada episodio del caso con la espera de cierre que lleva de su última detección a su fin."""
    return [
        EpisodeFacts(
            episode_id=e.episode_id,
            family=e.family,
            tier=e.tier,
            state=state_of(e.classification_outcome),
            trial=e.episode_id in trial,
            started_at=e.started_at,
            ended_at=e.ended_at,
            continues_open=False,
            closing_wait_ms=(e.ended_at - e.last_seen_at) // _MS,
        )
        for e in case.episodes
    ]


def _parts(case: SeriesCase, cut: int | None, *, computable: bool = True) -> list[MonthPart]:
    """El rato del caso (con margen para todos sus episodios) en un mes, o en dos por ``cut``."""
    start, end = case.origin - _BEFORE, case.origin + _AFTER
    bounds = [start, end] if cut is None else [start, case.at(cut), end]
    parts = []
    for low, high in pairwise(bounds):
        span = Span(low, high)
        parts.append(
            MonthPart(
                span=span,
                computable=computable,
                counted=case.counted(span) if computable else (),
                series=case.series(span) if computable else (),
                losses=(),
            )
        )
    return parts


def _series_totals(parts: list[MonthPart]) -> StateTotals:
    return sum((totals(part.series) for part in parts), StateTotals())


def _stored(figure: EpisodeFigures) -> StoredFigures:
    """La fila como vuelve de la base (``to_jsonb``): marcas en texto, cifras como enteros."""
    found = StoredFigures.of(
        {
            "rule_version": figure.rule_version,
            "episode_ended_at": figure.episode_ended_at.isoformat(),
            "continues_open": figure.continues_open,
            "state": figure.state.value,
            "entered_at": figure.entered_at.isoformat(),
            "last_seen_at": figure.last_seen_at.isoformat(),
            "approximate": figure.approximate,
            "counted_status": figure.status.value,
            "own_counted_ms": figure.own_counted_ms,
            "counted_ms": figure.counted_ms,
            "controlled_ms": figure.controlled_ms,
            "trial": figure.trial,
            "settled": True,
        }
    )
    assert found is not None
    return found


_CUT = st.one_of(st.none(), st.integers(0, 4 * 3_600_000))


@given(case=series_cases(), cut=_CUT)
def test_p_union_no_duplica(case: SeriesCase, cut: int | None) -> None:
    parts = _parts(case, cut)
    figures = episode_figures(_facts(case), parts)
    reference = _series_totals(parts)
    counted = sum(f.counted_ms or 0 for f in figures if f.status is CountedStatus.COUNTS)
    controlled = sum(f.controlled_ms or 0 for f in figures)
    assert counted == reference.confirmed_ms + reference.pending_ms
    assert controlled == reference.controlled_ms
    for figure in figures:
        # D3: el riesgo controlado nunca entra en lo que suma.
        if figure.state is EpisodeState.CONTROLLED:
            assert figure.counted_ms == 0
        if figure.status is not CountedStatus.COUNTS:
            assert figure.counted_ms == 0


@given(case=series_cases(), cut=st.integers(0, 4 * 3_600_000))
def test_p_meses_aditivos(case: SeriesCase, cut: int) -> None:
    whole = episode_figures(_facts(case), _parts(case, None))
    split = episode_figures(_facts(case), _parts(case, cut))
    assert split == whole


@given(case=series_cases(), cut=_CUT)
def test_p_fila_acotada(case: SeriesCase, cut: int | None) -> None:
    for facts, figure in zip(
        _facts(case), episode_figures(_facts(case), _parts(case, cut)), strict=True
    ):
        assert figure.entered_at == facts.started_at
        # A-153: la última detección es el fin menos la espera de cierre, nunca ``ended_at``.
        assert figure.last_seen_at == facts.ended_at - (facts.closing_wait_ms or 0) * _MS
        assert figure.time_in_zone_ms == to_ms(figure.last_seen_at) - to_ms(figure.entered_at)
        assert figure.own_counted_ms is not None
        assert figure.counted_ms is not None and figure.controlled_ms is not None
        assert 0 <= figure.counted_ms + figure.controlled_ms <= figure.own_counted_ms
        assert figure.own_counted_ms <= figure.time_in_zone_ms


@given(case=series_cases(), cut=_CUT, unobservable=st.sampled_from((None, False, True)))
def test_p_lista_igual_detalle(
    case: SeriesCase, cut: int | None, unobservable: bool | None
) -> None:
    facts = _facts(case)
    for one, figure in zip(facts, episode_figures(facts, _parts(case, cut)), strict=True):
        stored = _stored(figure)
        listed = listed_time_in_zone(stored, one, single_occupancy=False)
        detail = detail_time_in_zone(
            stored,
            started_at=one.started_at,
            ended_at=one.ended_at,
            continues_open=one.continues_open,
            closing_wait_ms=one.closing_wait_ms,
            unobservable_at_close=unobservable,
        )
        # Con la fila vigente: la misma cifra en la lista, en el detalle y en la fila.
        assert listed.time_in_zone_ms == detail.time_in_zone_ms == figure.time_in_zone_ms
        assert listed.approximate == detail.approximate == figure.approximate
        assert (listed.counted_ms, listed.controlled_ms, listed.status) == (
            figure.counted_ms,
            figure.controlled_ms,
            figure.status,
        )
        assert listed.uncovered_ms == figure.time_in_zone_ms - (figure.own_counted_ms or 0)
        # Sin fila, o con una de otro último tramo: al vuelo, con la misma función.
        for kept in (None, replace(stored, episode_ended_at=one.ended_at + _MS)):
            fresh = listed_time_in_zone(kept, one, single_occupancy=False)
            again = detail_time_in_zone(
                kept,
                started_at=one.started_at,
                ended_at=one.ended_at,
                continues_open=one.continues_open,
                closing_wait_ms=one.closing_wait_ms,
                unobservable_at_close=unobservable,
            )
            if unobservable is not True:
                assert fresh.time_in_zone_ms == again.time_in_zone_ms
            assert fresh.approximate is True
            if fresh.status is None:
                assert fresh.counted_ms is None  # por calcular, nunca 0
        # Una zona unipersonal no da ninguna cifra por observación (BR-LAZ-06).
        assert listed_time_in_zone(stored, one, single_occupancy=True) == NO_FIGURE


@given(case=series_cases(), cut=_CUT)
def test_p_no_calculable(case: SeriesCase, cut: int | None) -> None:
    for figure in episode_figures(_facts(case), _parts(case, cut, computable=False)):
        assert figure.status is CountedStatus.NOT_COMPUTABLE
        assert (figure.own_counted_ms, figure.counted_ms, figure.controlled_ms) == (
            None,
            None,
            None,
        )
        assert figure.time_in_zone_ms >= 0
        assert figure.approximate is True  # sin cobertura leída, no se sabe si se perdió


@given(case=series_cases())
def test_trial_cases_keep_their_time_in_zone_and_add_nothing(case: SeriesCase) -> None:
    trial = frozenset(e.episode_id for e in case.episodes)
    for figure in episode_figures(_facts(case, trial=trial), _parts(case, None)):
        assert figure.status is CountedStatus.TRIAL
        assert (figure.counted_ms, figure.controlled_ms) == (0, 0)


# --- Ejemplos ---------------------------------------------------------------------------------

_T0 = datetime(2026, 11, 10, 15, 0, tzinfo=UTC)
_ZONE_SPAN = Span(_T0 - timedelta(hours=1), _T0 + timedelta(hours=1))


def _one(
    state: EpisodeState,
    *,
    family: str = "coexistence",
    tier: str = "tier_1",
    seconds: int = 30,
    wait_ms: int = 3_000,
    start: datetime = _T0,
    name: str = "a",
) -> EpisodeFacts:
    return EpisodeFacts(
        episode_id=uuid.uuid5(uuid.NAMESPACE_URL, f"vigia/e4/{name}"),
        family=family,
        tier=tier,
        state=state,
        trial=False,
        started_at=start,
        ended_at=start + timedelta(seconds=seconds),
        continues_open=False,
        closing_wait_ms=wait_ms,
    )


def _part(*episodes: EpisodeFacts, observable: bool = True) -> MonthPart:
    from vigia_platform.loop.domain.zone_exposure import (
        ZoneEpisode,
        counted_instants,
        exposure_series,
    )

    counted = counted_instants((_ZONE_SPAN,) if observable else (), (), _ZONE_SPAN)
    zone = [
        ZoneEpisode(
            episode_id=e.episode_id,
            family=e.family,
            tier=e.tier,
            state=e.state,
            entered_at=e.started_at,
            last_seen_at=e.ended_at - (e.closing_wait_ms or 0) * _MS,
        )
        for e in episodes
    ]
    return MonthPart(
        span=_ZONE_SPAN,
        computable=True,
        counted=counted,
        series=exposure_series(zone, counted, _ZONE_SPAN),
        losses=(),
    )


def test_a_confirmed_case_adds_its_time_in_zone_without_the_closing_wait() -> None:
    episode = _one(EpisodeState.CONFIRMED)
    (figure,) = episode_figures([episode], [_part(episode)])
    assert figure.last_seen_at == episode.ended_at - timedelta(seconds=3)
    assert (figure.time_in_zone_ms, figure.own_counted_ms, figure.counted_ms) == (
        27_000,
        27_000,
        27_000,
    )
    assert (figure.status, figure.controlled_ms, figure.rule_version) == (
        CountedStatus.COUNTS,
        0,
        RULE_VERSION,
    )


def test_controlled_risk_is_kept_apart_and_never_counts() -> None:
    episode = _one(EpisodeState.CONTROLLED)
    (figure,) = episode_figures([episode], [_part(episode)])
    assert (figure.status, figure.counted_ms, figure.controlled_ms) == (
        CountedStatus.CONTROLLED,
        0,
        27_000,
    )
    listed = listed_time_in_zone(_stored(figure), episode, single_occupancy=False)
    # D3: lo controlado sale aparte (controlled_ms) y lo que suma (counted_ms) es 0.
    assert (listed.counted_ms, listed.controlled_ms, listed.status, listed.shared_ms) == (
        0,
        27_000,
        CountedStatus.CONTROLLED,
        0,
    )


def test_two_cases_of_the_same_while_count_once_and_say_shared() -> None:
    first = _one(EpisodeState.CONFIRMED, name="first")
    second = _one(EpisodeState.CONFIRMED, name="second", start=_T0 + timedelta(seconds=10))
    figures = episode_figures([first, second], [_part(first, second)])
    by_id = {figure.episode_id: figure for figure in figures}
    assert by_id[first.episode_id].counted_ms == 27_000
    assert by_id[second.episode_id].own_counted_ms == 27_000
    assert by_id[second.episode_id].counted_ms == 10_000  # de 0:37 a 0:47
    listed = listed_time_in_zone(_stored(by_id[second.episode_id]), second, single_occupancy=False)
    assert (listed.time_in_zone_ms, listed.counted_ms, listed.shared_ms) == (27_000, 10_000, 17_000)


def test_without_coverage_the_case_keeps_its_time_and_says_uncovered() -> None:
    episode = _one(EpisodeState.PENDING)
    (figure,) = episode_figures([episode], [_part(episode, observable=False)])
    assert (figure.time_in_zone_ms, figure.own_counted_ms, figure.counted_ms) == (27_000, 0, 0)
    listed = listed_time_in_zone(_stored(figure), episode, single_occupancy=False)
    assert (listed.uncovered_ms, listed.shared_ms) == (27_000, 0)


@pytest.mark.parametrize(
    ("state", "family", "tier", "status"),
    [
        (EpisodeState.FALSE_POSITIVE, "coexistence", "tier_1", CountedStatus.NOT_COUNTED_STATE),
        (EpisodeState.AUTHORIZED, "dwell", "tier_1", CountedStatus.NOT_COUNTED_STATE),
        (EpisodeState.CONFIRMED, "guard_bypass", "tier_1", CountedStatus.NOT_COUNTED_STANDARD),
        (EpisodeState.CONFIRMED, "coexistence", "tier_2", CountedStatus.NOT_COUNTED_STANDARD),
        (EpisodeState.PENDING, "dwell", "tier_1", CountedStatus.COUNTS),
    ],
)
def test_what_does_not_count_keeps_its_time_and_adds_zero(
    state: EpisodeState, family: str, tier: str, status: CountedStatus
) -> None:
    episode = _one(state, family=family, tier=tier)
    (figure,) = episode_figures([episode], [_part(episode)])
    assert figure.status is status
    assert figure.time_in_zone_ms == 27_000
    assert figure.counted_ms == (27_000 if status is CountedStatus.COUNTS else 0)
    # Lo que no suma no comparte nada: «compartido» solo vale para lo que aporta.
    listed = listed_time_in_zone(_stored(figure), episode, single_occupancy=False)
    assert listed.shared_ms == (0 if status is CountedStatus.COUNTS else None)
    assert (
        counted_status(family=family, tier=tier, state=state, trial=False, computable=True)
        is status
    )


def test_the_list_without_a_row_computes_the_time_and_says_to_be_computed() -> None:
    episode = _one(EpisodeState.CONFIRMED)
    listed = listed_time_in_zone(None, episode, single_occupancy=False)
    assert (listed.time_in_zone_ms, listed.approximate) == (27_000, True)
    assert (listed.counted_ms, listed.status) == (None, None)
    # Lo que no suma no hace falta calcularlo: 0 enseguida.
    stopped = listed_time_in_zone(
        None, replace(episode, state=EpisodeState.FALSE_POSITIVE), single_occupancy=False
    )
    assert (stopped.counted_ms, stopped.status) == (0, CountedStatus.NOT_COUNTED_STATE)


def test_a_row_with_another_state_or_rule_does_not_give_what_it_adds() -> None:
    episode = _one(EpisodeState.CONFIRMED)
    (figure,) = episode_figures([episode], [_part(episode)])
    stored = _stored(figure)
    reclassified = listed_time_in_zone(
        stored, replace(episode, state=EpisodeState.PENDING), single_occupancy=False
    )
    assert (reclassified.time_in_zone_ms, reclassified.counted_ms) == (27_000, None)
    older = listed_time_in_zone(
        replace(stored, rule_version="exposure-v2"), episode, single_occupancy=False
    )
    assert (older.counted_ms, older.approximate) == (None, True)


def test_a_row_of_a_zone_without_hard_signal_stays_not_computable_after_a_reclassification() -> (
    None
):
    episode = _one(EpisodeState.CONFIRMED)
    (figure,) = episode_figures([episode], [replace(_part(episode), computable=False)])
    listed = listed_time_in_zone(
        _stored(figure), replace(episode, state=EpisodeState.PENDING), single_occupancy=False
    )
    assert (listed.counted_ms, listed.status) == (None, CountedStatus.NOT_COMPUTABLE)


def test_an_episode_outside_every_month_is_an_error() -> None:
    episode = _one(EpisodeState.CONFIRMED, start=_T0 + timedelta(days=3))
    with pytest.raises(ValueError, match="meses"):
        episode_figures([episode], [_part()])


def test_a_month_touches_half_open_and_an_empty_episode_by_its_instant() -> None:
    part = replace(_part(), series=())
    start, end = to_ms(_ZONE_SPAN.start), to_ms(_ZONE_SPAN.end)
    assert part.touches(start - 10, start + 1)
    assert not part.touches(start - 10, start)  # termina justo donde empieza el mes
    assert not part.touches(end, end + 10)
    assert part.touches(start, start)
    assert not part.touches(end, end)


def test_without_a_row_there_is_nothing_stored() -> None:
    assert StoredFigures.of(None) is None


def test_the_window_of_the_day_counts_only_its_state() -> None:
    from vigia_platform.loop.domain.zone_exposure import MinuteSlice, window_of_day

    minute = _T0
    series = [
        MinuteSlice(minute_utc=minute, episode_id=uuid.UUID(int=1), state=state, ms=amount)
        for state, amount in ((EpisodeState.PENDING, 1_000), (EpisodeState.CONFIRMED, 500))
    ]
    period = Span(minute, minute + timedelta(minutes=1))
    assert window_of_day(series, UTC, 60, period) == ((15 * 60, 500),)
    assert window_of_day(series, UTC, 60, period, EpisodeState.PENDING) == ((15 * 60, 1_000),)


def test_marks_below_the_millisecond_keep_one_definition_of_the_time_in_zone() -> None:
    """Una sola definición del tiempo en zona: la rejilla del milisegundo de la serie. Con marcas
    de submilisegundo la fila, el cálculo al vuelo y lo que aporta coinciden, y lo que aporta
    nunca supera el tiempo en zona (la restricción de laz_0057 usa la misma rejilla)."""
    start = _T0 + timedelta(microseconds=600)
    episode = replace(
        _one(EpisodeState.CONFIRMED, start=start, seconds=4),
        ended_at=start + timedelta(seconds=4, microseconds=-400),
    )
    (figure,) = episode_figures([episode], [_part(episode)])
    listed = listed_time_in_zone(None, episode, single_occupancy=False)
    grid = to_ms(figure.last_seen_at) - to_ms(figure.entered_at)
    assert figure.time_in_zone_ms == listed.time_in_zone_ms == grid
    assert figure.counted_ms == figure.own_counted_ms == grid


@given(case=series_cases(), cut=st.integers(0, 4 * 3_600_000), blind_first=st.booleans())
def test_p_cruza_a_un_mes_no_calculable(case: SeriesCase, cut: int, blind_first: bool) -> None:
    """M6 (A-154, E7): un episodio a caballo de un mes con señal dura y otro sin ella aporta lo de
    su parte calculable, lo mismo que el mensual de ese mes (así C7 y C8 cuadran); solo sin señal
    dura en **ningún** mes que toca es «no calculable». La parte sin señal dura queda «sin
    cobertura»: nunca pasa a lo propio contado."""
    first, second = _parts(case, cut)
    blind = replace(first if blind_first else second, computable=False, counted=(), series=())
    parts = [blind, second] if blind_first else [first, blind]
    seen = second if blind_first else first
    given_by_month = by_episode(seen.series)
    figures = episode_figures(_facts(case), parts)
    added = StateTotals()
    for facts, figure in zip(_facts(case), figures, strict=True):
        low, high = to_ms(facts.started_at), to_ms(facts.ended_at)
        if not seen.touches(low, high):
            assert figure.status is CountedStatus.NOT_COMPUTABLE
            assert figure.counted_ms is None
            continue
        assert figure.status is not CountedStatus.NOT_COMPUTABLE
        amount = given_by_month.get(facts.episode_id, StateTotals())
        if figure.status is CountedStatus.COUNTS:
            assert figure.counted_ms == amount.confirmed_ms + amount.pending_ms
            added += StateTotals(confirmed_ms=figure.counted_ms)
        if figure.status is CountedStatus.CONTROLLED:
            assert figure.controlled_ms == amount.controlled_ms
        assert figure.own_counted_ms is not None
        assert (figure.counted_ms or 0) + (figure.controlled_ms or 0) <= figure.own_counted_ms
        assert figure.own_counted_ms <= figure.time_in_zone_ms
    reference = totals(seen.series)
    assert added.confirmed_ms == reference.confirmed_ms + reference.pending_ms
