"""La serie única de exposición (A-154; R-EXP-3 a 6; D3, D5 y D6) y el indicador mensual plegado
sobre ella (``exposure-v3``).

Oráculos independientes de ``loop.domain.zone_exposure``:

- la **fuerza bruta** segundo a segundo de ``strategies.exposure`` (dueño de cada segundo con la
  prioridad de R-EXP-4), sobre su cuadrícula de 400 s;
- la **regla de A-153 congelada** (``strategies.exposure_a153``): la unión por intervalos que había
  en ``main`` antes de la serie. Con ella se prueba que los confirmados y los pendientes **no
  cambian**, también hora por hora local, y en husos con cambio de hora o de cuarto de hora
  (``strategies.zone_exposure``).

Propiedades (nombres de la § 5 del plan de A-154):

- ``p_serie_igual_al_oraculo``: cada porción es exactamente lo que el dueño de cada segundo tiene en
  ese minuto;
- ``p_serie_igual_al_indicador``: la serie confirmada y pendiente suma lo mismo que
  ``compute_exposure`` y que A-153, en milisegundos;
- ``p_particion_aditiva``: cualquier corte del periodo en trozos seguidos suma el todo, estado por
  estado y episodio por episodio;
- ``p_horas_igual_al_dia``: las horas y las franjas de la planta suman el día, y cada hora es la de
  A-153 recortada a esa hora (D6);
- ``p_aporte_igual_al_mensual`` y ``p_aporte_no_supera_propio``;
- ``p_union_no_duplica``, ``p_reclasificar_conserva`` y ``p_excluidos_neutros``;
- ``p_minuto_cabe``: ninguna porción ni suma de un minuto pasa de 60 000 ms;
- ``p_monotonia_cobertura``: menos cobertura, más compuerta revocada o un ``counts_from`` más tarde
  nunca suben ninguna cifra ni ningún aporte;
- ``p_politica_unica``: la lista de familias y el tier están en un solo módulo y la serie y el
  indicador la aplican igual.

Solo datos generados.
"""

from __future__ import annotations

import ast
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.properties.laz.strategies import exposure as grid
from tests.properties.laz.strategies.exposure import ExposureCase, at, brute_force, exposure_cases
from tests.properties.laz.strategies.zone_exposure import (
    FAMILIES,
    HORIZON_MS,
    OUTCOMES,
    SeriesCase,
    series_cases,
)
from vigia_platform.accreditation.exposure import compute, repository
from vigia_platform.accreditation.exposure.compute import EpisodeInput, compute_exposure
from vigia_platform.loop.domain import zone_exposure as ze
from vigia_platform.loop.domain.zone_exposure import (
    COUNTED_FAMILIES,
    COUNTED_STATES,
    COUNTED_TIER,
    EpisodeState,
    LocalHour,
    MinuteSlice,
    Span,
    StateTotals,
    ZoneEpisode,
    by_episode,
    by_local_day,
    by_local_hour,
    by_local_slot,
    counted_instants,
    exposure_series,
    from_ms,
    hour_of_day,
    own_counted_ms,
    state_of,
    to_ms,
    totals,
)

_BOGOTA = ZoneInfo("America/Bogota")
_HOUR = timedelta(hours=1)
_SRC = Path(__file__).resolve().parents[3] / "src" / "vigia_platform"
_EXCLUDED = (EpisodeState.FALSE_POSITIVE, EpisodeState.AUTHORIZED)


def _grid_series(case: ExposureCase) -> tuple[MinuteSlice, ...]:
    counted = counted_instants(case.observable_spans(), case.revoked_spans(), case.period_span)
    return exposure_series(
        (episode.input().zone_episode() for episode in case.episodes), counted, case.period_span
    )


def _sum(groups: Iterable[StateTotals]) -> StateTotals:
    result = StateTotals()
    for group in groups:
        result += group
    return result


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for start, end in sorted(span for span in spans if span[1] > span[0]):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def _union_ms(pairs: Iterable[tuple[int, int]], counted: Iterable[tuple[int, int]]) -> int:
    """La medida de la unión de ``pairs`` dentro de ``counted``, par a par (otra aritmética que la
    del dominio)."""
    inside = _merged(counted)
    return sum(
        max(0, min(end, high) - max(start, low))
        for start, end in _merged(pairs)
        for low, high in inside
    )


# --- R-EXP-4: el dueño de cada instante ------------------------------------------------------


@given(exposure_cases())
def test_p_serie_igual_al_oraculo(case: ExposureCase) -> None:
    oracle = brute_force(case)
    expected: Counter[tuple[int, uuid.UUID, EpisodeState]] = Counter()
    for second, owner in oracle.owner.items():
        moment = to_ms(at(second))
        expected[moment - moment % 60_000, owner.episode_id, state_of(owner.outcome)] += 1000
    got: Counter[tuple[int, uuid.UUID, EpisodeState]] = Counter()
    for piece in _grid_series(case):
        got[to_ms(piece.minute_utc), piece.episode_id, piece.state] += piece.ms
    assert got == expected
    series_totals = totals(_grid_series(case))
    assert (
        series_totals.confirmed_ms,
        series_totals.pending_ms,
        series_totals.controlled_ms,
    ) == (oracle.confirmed_ms, oracle.pending_ms, oracle.controlled_ms)


# --- el indicador mensual es un pliegue de la serie, con las cifras de A-153 ----------------------


@given(series_cases())
def test_p_serie_igual_al_indicador(case: SeriesCase) -> None:
    series = case.series()
    figures = case.figures()
    reference = case.a153()
    whole = totals(series)
    assert figures.confirmed_ms == whole.confirmed_ms == reference.confirmed_ms
    assert figures.pending_ms == whole.pending_ms == reference.pending_ms
    assert figures.controlled_ms == whole.controlled_ms
    assert sum(bucket.confirmed_ms for bucket in figures.hourly) == whole.confirmed_ms


@given(exposure_cases())
def test_p_serie_igual_al_indicador_en_la_cuadricula_de_pr_laz_36(case: ExposureCase) -> None:
    figures = compute_exposure(
        period=case.period_span,
        episodes=case.inputs(),
        observable=case.observable_spans(),
        revoked=case.revoked_spans(),
        hard_signal=True,
        threshold_percent=case.threshold,
        timezone=_BOGOTA,
        single_occupancy=False,
        window_minutes=60,
    )
    whole = totals(_grid_series(case))
    assert (figures.confirmed_ms, figures.pending_ms, figures.controlled_ms) == (
        whole.confirmed_ms,
        whole.pending_ms,
        whole.controlled_ms,
    )


# --- particiones -------------------------------------------------------------------------------


@given(series_cases(), st.lists(st.integers(1, HORIZON_MS - 1), max_size=6))
def test_p_particion_aditiva(case: SeriesCase, cuts: list[int]) -> None:
    low, high = case.period
    points = sorted({low, high, *(cut for cut in cuts if low < cut < high)})
    chunks = [case.series(case.span((a, b))) for a, b in pairwise(points)]
    whole = case.series()
    assert _sum(totals(chunk) for chunk in chunks) == totals(whole)
    by_chunk: Counter[tuple[uuid.UUID, EpisodeState]] = Counter()
    for chunk in chunks:
        for piece in chunk:
            by_chunk[piece.episode_id, piece.state] += piece.ms
    assert by_chunk == _by_owner(whole)
    # Los trozos alineados al minuto se cortan también sobre la serie ya hecha.
    minutes = sorted({cut - (to_ms(case.at(cut)) % 60_000) for cut in cuts if low < cut < high})
    aligned = [case.at(cut) for cut in minutes if low < cut < high]
    bounds: list[datetime | None] = [None, *aligned, None]
    folded = [totals(whole, start=start, end=end) for start, end in pairwise(bounds)]
    assert _sum(folded) == totals(whole)


def _by_owner(series: Iterable[MinuteSlice]) -> Counter[tuple[uuid.UUID, EpisodeState]]:
    result: Counter[tuple[uuid.UUID, EpisodeState]] = Counter()
    for piece in series:
        result[piece.episode_id, piece.state] += piece.ms
    return result


def _local_hour_runs(case: SeriesCase) -> list[tuple[tuple[object, int, int], Span]]:
    """Los tramos seguidos del periodo que caen en una misma hora de la planta (día, hora de pared
    y desfase), minuto a minuto: otra cuenta que la del dominio, sin suponer que la hora local
    empieza cada hora UTC (en Chatham, el cambio cae a las 02:45)."""
    low, high = to_ms(case.period_span.start), to_ms(case.period_span.end)
    runs: list[tuple[tuple[object, int, int], int, int]] = []
    minute = low - low % 60_000
    while minute < high:
        local = from_ms(minute).astimezone(case.timezone)
        offset = local.utcoffset()
        assert offset is not None
        key = (local.date(), local.hour, int(offset.total_seconds()) // 60)
        start, end = max(low, minute), min(high, minute + 60_000)
        if runs and runs[-1][0] == key and runs[-1][2] == start:
            runs[-1] = (key, runs[-1][1], end)
        else:
            runs.append((key, start, end))
        minute += 60_000
    return [(key, Span(from_ms(start), from_ms(end))) for key, start, end in runs]


@given(series_cases(), st.sampled_from((15, 45, 60, 90, 420, 480)))
def test_p_horas_igual_al_dia(case: SeriesCase, width: int) -> None:
    series = case.series()
    days = by_local_day(series, case.timezone)
    hours = by_local_hour(series, case.timezone)
    per_day: dict[object, StateTotals] = {}
    for hour, amount in hours.items():
        per_day[hour.day] = per_day.get(hour.day, StateTotals()) + amount
    assert per_day == dict(days)
    slots: dict[object, StateTotals] = {}
    for (day, _), amount in by_local_slot(series, case.timezone, width).items():
        slots[day] = slots.get(day, StateTotals()) + amount
    assert slots == dict(days)
    whole = totals(series)
    assert _sum(days.values()) == whole
    for state in COUNTED_STATES:
        assert sum(hour_of_day(series, case.timezone, width, state)) == whole.of(state)
    # D6: cada hora de la planta es lo de A-153 recortado a esa hora, no lo que empezó en ella.
    expected: dict[tuple[object, int, int], tuple[int, int]] = {}
    buckets = [0] * 24
    for key, piece in _local_hour_runs(case):
        reference = case.a153(piece)
        confirmed, pending = expected.get(key, (0, 0))
        expected[key] = (confirmed + reference.confirmed_ms, pending + reference.pending_ms)
        buckets[key[1]] += reference.confirmed_ms
    for key, (confirmed, pending) in expected.items():
        got = hours.get(LocalHour(*key), StateTotals())
        assert (got.confirmed_ms, got.pending_ms) == (confirmed, pending), key
    assert set(hours) <= {LocalHour(*key) for key in expected}
    assert [bucket.confirmed_ms for bucket in case.figures().hourly] == buckets


# --- aportes ---------------------------------------------------------------------------------


@given(series_cases())
def test_p_aporte_igual_al_mensual(case: SeriesCase) -> None:
    series = case.series()
    contributions = by_episode(series)
    assert _sum(contributions.values()) == totals(series)
    figures = case.figures()
    assert sum(c.confirmed_ms for c in contributions.values()) == figures.confirmed_ms
    reference = {key: amount for key, amount in case.a153().contributions if amount}
    confirmed = {key: c.confirmed_ms for key, c in contributions.items() if c.confirmed_ms}
    assert confirmed == reference


@given(series_cases())
def test_p_aporte_no_supera_propio(case: SeriesCase) -> None:
    counted = case.counted()
    contributions = by_episode(case.series())
    for episode in case.zone_episodes():
        got = contributions.get(episode.episode_id, StateTotals())
        own = own_counted_ms(episode, counted)
        assert sum(got.of(state) for state in COUNTED_STATES) == got.of(episode.state)
        assert got.of(episode.state) <= (own if episode.counts else 0)


# --- unión, reclasificación y excluidos ------------------------------------------------------


@given(series_cases())
def test_p_union_no_duplica(case: SeriesCase) -> None:
    series = case.series()
    whole = totals(series)
    every = whole.confirmed_ms + whole.pending_ms + whole.controlled_ms
    counting = [episode.in_zone for episode in case.zone_episodes() if episode.counts]
    assert every == _union_ms(counting, case.counted())
    twins = tuple(
        replace(episode, episode_id=uuid.UUID(int=(episode.episode_id.int + 2**127) % 2**128))
        for episode in case.episodes
    )
    again = case.with_episodes((*case.episodes, *twins))
    assert totals(again.series()) == whole
    assert again.figures().hourly == case.figures().hourly


@given(series_cases(), st.data())
def test_p_reclasificar_conserva(case: SeriesCase, data: st.DataObject) -> None:
    before = totals(case.series())
    outcomes = ("confirmed", None, "controlled_risk")
    moved = tuple(
        replace(episode, classification_outcome=data.draw(st.sampled_from(outcomes)))
        if state_of(episode.classification_outcome) in COUNTED_STATES
        else episode
        for episode in case.episodes
    )
    after = totals(case.with_episodes(moved).series())
    assert sum(after.of(s) for s in COUNTED_STATES) == sum(before.of(s) for s in COUNTED_STATES)
    discarded = tuple(
        replace(
            episode,
            classification_outcome=data.draw(
                st.sampled_from((episode.classification_outcome, "false_positive"))
            ),
        )
        for episode in case.episodes
    )
    fewer = totals(case.with_episodes(discarded).series())
    assert sum(fewer.of(s) for s in COUNTED_STATES) <= sum(before.of(s) for s in COUNTED_STATES)


@st.composite
def _neutral(draw: st.DrawFn, origin: datetime) -> EpisodeInput:
    start = draw(st.integers(0, HORIZON_MS))
    end = draw(st.integers(start, start + 5_400_000))
    counted_policy = draw(st.booleans())
    return EpisodeInput(
        episode_id=uuid.UUID(int=draw(st.integers(0, 2**128 - 1))),
        family=draw(st.sampled_from(FAMILIES)) if counted_policy else "guard_bypass",
        tier=COUNTED_TIER if counted_policy else draw(st.sampled_from(("tier_1", "tier_2"))),
        started_at=origin + timedelta(milliseconds=start),
        ended_at=origin + timedelta(milliseconds=end),
        last_seen_at=origin + timedelta(milliseconds=draw(st.integers(start, end))),
        classification_outcome=(
            draw(st.sampled_from(("false_positive", "authorized_operation")))
            if counted_policy
            else draw(st.sampled_from(OUTCOMES))
        ),
    )


@given(series_cases(), st.data())
def test_p_excluidos_neutros(case: SeriesCase, data: st.DataObject) -> None:
    series = case.series()
    extra = tuple(data.draw(_neutral(case.origin)) for _ in range(data.draw(st.integers(1, 4))))
    assert case.with_episodes((*case.episodes, *extra)).series() == series
    kept = tuple(episode for episode in case.episodes if episode.zone_episode().counts)
    assert case.with_episodes(kept).series() == series
    assert case.with_episodes((*kept, *extra)).figures() == case.figures()


# --- minutos y cobertura ---------------------------------------------------------------------


@given(series_cases())
def test_p_minuto_cabe(case: SeriesCase) -> None:
    counted = case.counted()
    per_minute: Counter[int] = Counter()
    low, high = to_ms(case.period_span.start), to_ms(case.period_span.end)
    for piece in case.series():
        minute = to_ms(piece.minute_utc)
        assert minute % 60_000 == 0
        assert piece.minute_utc.utcoffset() == timedelta(0)
        assert 0 < piece.ms <= 60_000
        assert low - 60_000 < minute < high
        per_minute[minute] += piece.ms
    for minute, amount in per_minute.items():
        inside = sum(
            max(0, min(minute + 60_000, end) - max(minute, start)) for start, end in counted
        )
        assert amount <= inside <= 60_000


@given(series_cases(), st.integers(-60_000, HORIZON_MS), st.integers(0, HORIZON_MS), st.data())
def test_p_monotonia_cobertura(
    case: SeriesCase, hole_start: int, hole_length: int, data: st.DataObject
) -> None:
    before = case.series()
    hole = (hole_start, hole_start + hole_length)
    holed = tuple(
        piece
        for start, end in case.observable
        for piece in ((start, min(end, hole[0])), (max(start, hole[1]), end))
        if piece[1] > piece[0]
    )
    later = data.draw(st.integers(case.counts_from or 0, HORIZON_MS))
    for changed in (
        replace(case, observable=holed),
        replace(case, revoked=(*case.revoked, hole)),
        replace(case, counts_from=later),
    ):
        after = changed.series()
        for state in COUNTED_STATES:
            assert totals(after).of(state) <= totals(before).of(state)
        old = _by_owner(before)
        for key, amount in _by_owner(after).items():
            assert amount <= old[key]


# --- R-EXP-3: una sola política --------------------------------------------------------------


@given(
    st.sampled_from((*FAMILIES, "otra_familia")),
    st.sampled_from(("tier_1", "tier_2", "tier_3")),
    st.sampled_from(tuple(EpisodeState)),
)
def test_p_politica_unica(family: str, tier: str, state: EpisodeState) -> None:
    start = datetime(2026, 11, 30, 23, 59, 30, tzinfo=UTC)
    episode = ZoneEpisode(
        episode_id=uuid.UUID(int=7),
        family=family,
        tier=tier,
        state=state,
        entered_at=start,
        last_seen_at=start + timedelta(seconds=40),
    )
    period = Span(start - _HOUR, start + _HOUR)
    series = exposure_series((episode,), counted_instants((period,), (), period), period)
    sums = family in COUNTED_FAMILIES and tier == COUNTED_TIER and state in COUNTED_STATES
    assert bool(series) is sums is episode.counts
    assert totals(series).of(state) == (40_000 if sums else 0)


def test_p_politica_unica_en_un_solo_modulo() -> None:
    """La lista vive solo en ``loop.domain.zone_exposure``: ningún otro módulo de ``src`` escribe
    un conjunto con ``coexistence`` y ``dwell``, el indicador no tiene copia propia y la lectura
    de la base usa las mismas constantes (por parámetro, no escritas en el SQL)."""
    owners = []
    for path in sorted(_SRC.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "dwell" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Set | ast.List | ast.Tuple):
                values = {
                    item.value
                    for item in node.elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                }
                if {"coexistence", "dwell"} <= values:
                    owners.append(path.relative_to(_SRC).as_posix())
    assert owners == ["loop/domain/zone_exposure.py"]
    assert "COUNTED_FAMILIES" not in vars(compute)
    assert "COUNTED_TIER" not in vars(compute)
    assert repository.COUNTED_FAMILIES is ze.COUNTED_FAMILIES
    assert repository.COUNTED_TIER is ze.COUNTED_TIER
    sql = str(repository._EPISODES)
    assert ":families" in sql and ":tier" in sql
    assert "coexistence" not in sql and "dwell" not in sql and "tier_1" not in sql
    # El oráculo de PR-LAZ-36 lleva su propia copia a propósito: cambiar la política sin adenda
    # lo pone en rojo.
    assert grid._COUNTED_FAMILIES == COUNTED_FAMILIES


# --- ejemplos ----------------------------------------------------------------------------------


def _episode(
    start: datetime, seconds: float, outcome: str | None, *, salt: int = 0, family: str = "dwell"
) -> EpisodeInput:
    end = start + timedelta(seconds=seconds)
    return EpisodeInput(
        episode_id=uuid.UUID(int=salt),
        family=family,
        tier="tier_1",
        started_at=start,
        ended_at=end + timedelta(seconds=30),
        last_seen_at=end,
        classification_outcome=outcome,
    )


def _month(
    episodes: Iterable[EpisodeInput], timezone: ZoneInfo = _BOGOTA
) -> compute.ExposureFigures:
    start = datetime(2026, 12, 1, tzinfo=timezone)
    end = datetime(2027, 1, 1, tzinfo=timezone)
    return compute_exposure(
        period=Span(start, end),
        episodes=tuple(episodes),
        observable=(Span(start, end),),
        revoked=(),
        hard_signal=True,
        threshold_percent=80,
        timezone=timezone,
        single_occupancy=False,
        window_minutes=60,
    )


def test_a_moment_across_the_hour_is_split_between_both_hours() -> None:
    """D6: de 10:59:40 a 11:00:20, 20 s a las 10 y 20 s a las 11 (antes, 40 s a las 10)."""
    start = datetime(2026, 12, 15, 10, 59, 40, tzinfo=_BOGOTA)
    figures = _month((_episode(start, 40, "confirmed"),))
    assert figures.confirmed_ms == 40_000
    hits = {
        bucket.start_minute: bucket.confirmed_ms for bucket in figures.hourly if bucket.confirmed_ms
    }
    assert hits == {600: 20_000, 660: 20_000}


def test_two_findings_of_the_same_stretch_count_their_time_in_zone_once() -> None:
    """Dos hallazgos del mismo tramo (otro estándar, las mismas horas) cuentan su tiempo en zona
    una sola vez."""
    madrid = ZoneInfo("Europe/Madrid")
    start = datetime(2026, 12, 9, 9, 41, 17, tzinfo=madrid)
    first = _episode(start, 51.7, "confirmed", salt=1)
    twin = replace(first, episode_id=uuid.UUID(int=2), family="coexistence")
    figures = _month((first, twin), madrid)
    assert (figures.confirmed_ms, figures.pending_ms, figures.controlled_ms) == (51_700, 0, 0)
    assert sum(bucket.confirmed_ms for bucket in figures.hourly) == 51_700


def test_priority_confirmed_then_pending_then_controlled_and_ties_by_start_and_id() -> None:
    start = datetime(2026, 12, 10, 8, 0, tzinfo=_BOGOTA)
    controlled = _episode(start, 60, "controlled_risk", salt=1)
    pending = _episode(start + timedelta(seconds=10), 30, None, salt=2)
    confirmed = _episode(start + timedelta(seconds=20), 10, "confirmed", salt=3)
    figures = _month((controlled, pending, confirmed))
    # Confirmado [20, 30); pendiente [10, 40) sin eso: 20 s; controlado [0, 60) sin lo demás: 30 s.
    assert (figures.confirmed_ms, figures.pending_ms, figures.controlled_ms) == (
        10_000,
        20_000,
        30_000,
    )
    # Dos pendientes con la misma entrada: lo compartido es del menor ``episode_id``.
    low = _episode(start, 30, None, salt=5)
    high = _episode(start, 40, None, salt=4)
    period = Span(start - _HOUR, start + _HOUR)
    series = exposure_series(
        (low.zone_episode(), high.zone_episode()), counted_instants((period,), (), period), period
    )
    owners = by_episode(series)
    assert owners[uuid.UUID(int=4)].pending_ms == 40_000
    assert uuid.UUID(int=5) not in owners


def test_between_two_of_the_same_state_the_one_that_entered_first_keeps_what_they_share() -> None:
    """Desempate de R-EXP-4 por la entrada, no por el ``episode_id``: el que entró primero tiene el
    id **mayor** y aun así se queda el rato compartido."""
    start = datetime(2026, 12, 10, 8, 0, tzinfo=_BOGOTA)
    first = _episode(start, 60, "confirmed", salt=9)
    later = _episode(start + timedelta(seconds=10), 60, "confirmed", salt=1)
    period = Span(start - _HOUR, start + _HOUR)
    series = exposure_series(
        (later.zone_episode(), first.zone_episode()),
        counted_instants((period,), (), period),
        period,
    )
    owners = by_episode(series)
    # El primero, [0, 60); el segundo solo lo suyo, [60, 70).
    assert owners[uuid.UUID(int=9)] == StateTotals(confirmed_ms=60_000)
    assert owners[uuid.UUID(int=1)] == StateTotals(confirmed_ms=10_000)


def test_controlled_risk_never_takes_from_confirmed_nor_pending() -> None:
    start = datetime(2026, 12, 10, 8, 0, tzinfo=_BOGOTA)
    alone = _month((_episode(start, 60, "confirmed", salt=1), _episode(start, 60, None, salt=2)))
    shared = _month(
        (
            _episode(start, 60, "confirmed", salt=1),
            _episode(start, 60, None, salt=2),
            _episode(start - timedelta(seconds=30), 120, "controlled_risk", salt=0),
        )
    )
    assert (shared.confirmed_ms, shared.pending_ms) == (alone.confirmed_ms, alone.pending_ms)
    assert shared.controlled_ms == 60_000


def test_an_episode_across_the_month_border_is_split_between_both_months() -> None:
    timezone = ZoneInfo("Asia/Kathmandu")
    start = datetime(2026, 11, 30, 23, 59, 30, tzinfo=timezone)
    episode = _episode(start, 75, "confirmed")
    november = compute_exposure(
        period=Span(datetime(2026, 11, 1, tzinfo=timezone), datetime(2026, 12, 1, tzinfo=timezone)),
        episodes=(episode,),
        observable=(Span(start - _HOUR, start + _HOUR),),
        revoked=(),
        hard_signal=True,
        threshold_percent=0,
        timezone=timezone,
        single_occupancy=False,
        window_minutes=60,
    )
    december = _month((episode,), timezone)
    assert (november.confirmed_ms, december.confirmed_ms) == (30_000, 45_000)
    assert [b.confirmed_ms for b in november.hourly if b.confirmed_ms] == [30_000]
    assert [b.start_minute for b in december.hourly if b.confirmed_ms] == [0]


def test_counts_from_removes_the_instants_before_it() -> None:
    start = datetime(2026, 12, 31, 23, 59, 0, tzinfo=_BOGOTA)
    cut = datetime(2027, 1, 1, tzinfo=_BOGOTA)
    period = Span(start, start + _HOUR)
    counted = counted_instants((period,), (), period, counts_from=cut)
    assert counted == ((to_ms(cut), to_ms(start + _HOUR)),)
    episode = _episode(start, 90, "confirmed").zone_episode()
    assert totals(exposure_series((episode,), counted, period)).confirmed_ms == 30_000


def test_folds_reject_borders_inside_a_minute_unknown_outcomes_and_odd_widths() -> None:
    start = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="minuto"):
        totals((), start=start + timedelta(seconds=1))
    with pytest.raises(ValueError, match="minuto"):
        totals((), end=start + timedelta(milliseconds=1))
    assert totals((), start=start, end=start) == StateTotals()
    with pytest.raises(ValueError, match="desconocida"):
        state_of("otra")
    for width in (14, 481):
        with pytest.raises(ValueError, match="15 a 480"):
            hour_of_day((), UTC, width)
        with pytest.raises(ValueError, match="15 a 480"):
            by_local_slot((), UTC, width)
    with pytest.raises(ValueError, match="anterior"):
        ZoneEpisode(
            episode_id=uuid.UUID(int=1),
            family="dwell",
            tier="tier_1",
            state=EpisodeState.CONFIRMED,
            entered_at=start,
            last_seen_at=start - timedelta(milliseconds=1),
        )
    with pytest.raises(ValueError, match="termina antes"):
        Span(start, start - timedelta(milliseconds=1))
    with pytest.raises(ValueError, match="zona horaria"):
        to_ms(datetime(2026, 12, 10, 8, 0))  # noqa: DTZ001 - la marca sin zona es el caso
    odd = timezone(timedelta(minutes=5, seconds=30))
    piece = MinuteSlice(
        minute_utc=start, episode_id=uuid.UUID(int=1), state=EpisodeState.CONFIRMED, ms=1
    )
    with pytest.raises(ValueError, match="minutos enteros"):
        by_local_day((piece,), odd)


def test_the_folds_add_by_state_and_cut_by_minute() -> None:
    start = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)

    def piece(minute: int, state: EpisodeState, ms: int) -> MinuteSlice:
        return MinuteSlice(
            minute_utc=start + timedelta(minutes=minute),
            episode_id=uuid.UUID(int=minute),
            state=state,
            ms=ms,
        )

    series = (
        piece(0, EpisodeState.CONFIRMED, 1_000),
        piece(1, EpisodeState.PENDING, 2_000),
        piece(2, EpisodeState.CONTROLLED, 4_000),
        piece(3, EpisodeState.CONFIRMED, 8_000),
    )
    whole = totals(series)
    assert (whole.confirmed_ms, whole.pending_ms, whole.controlled_ms) == (9_000, 2_000, 4_000)
    assert [whole.of(state) for state in EpisodeState] == [9_000, 2_000, 4_000, 0, 0]
    middle = totals(series, start=start + timedelta(minutes=1), end=start + timedelta(minutes=3))
    assert middle == StateTotals(pending_ms=2_000, controlled_ms=4_000)
    assert totals(series, start=start + timedelta(minutes=3)) == StateTotals(confirmed_ms=8_000)
    assert totals(series, end=start + timedelta(minutes=1)) == StateTotals(confirmed_ms=1_000)
    assert sum(hour_of_day(series, UTC, 60)) == 9_000
    assert sum(hour_of_day(series, UTC, 60, EpisodeState.PENDING)) == 2_000
    assert sum(hour_of_day(series, UTC, 60, EpisodeState.CONTROLLED)) == 4_000
    assert hour_of_day(series, UTC, 60)[8] == 9_000


def test_counted_instants_cut_the_revocation_at_both_borders() -> None:
    """Una revocación que empieza antes de lo observable y otra que termina después: lo contado es
    solo lo que queda entre las dos, sin tramos vacíos ni al revés."""
    base = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)

    def second(offset: int) -> datetime:
        return base + timedelta(seconds=offset)

    counted = counted_instants(
        (Span(second(0), second(1000)),),
        (Span(second(-10), second(150)), Span(second(500), second(2000))),
        Span(second(-60), second(2000)),
    )
    assert counted == ((to_ms(second(150)), to_ms(second(500))),)


def test_an_hour_cut_by_a_change_at_a_quarter_comes_out_in_two_pieces() -> None:
    """Chatham adelanta la hora a las 02:45 (de +12:45 a +13:45): de 02:30 a 02:45 y de 03:45 a
    04:00 son 30 min seguidos, en dos horas de la planta distintas."""
    timezone = ZoneInfo("Pacific/Chatham")
    start = datetime(2026, 9, 27, 2, 30, tzinfo=timezone)
    period = Span(start - _HOUR, start + _HOUR)
    episode = ZoneEpisode(
        episode_id=uuid.UUID(int=1),
        family="dwell",
        tier="tier_1",
        state=EpisodeState.CONFIRMED,
        entered_at=start,
        last_seen_at=start + timedelta(minutes=30),
    )
    series = exposure_series((episode,), counted_instants((period,), (), period), period)
    day = start.date()
    assert dict(by_local_hour(series, timezone)) == {
        LocalHour(day, 2, 765): StateTotals(confirmed_ms=900_000),
        LocalHour(day, 3, 825): StateTotals(confirmed_ms=900_000),
    }
    buckets = hour_of_day(series, timezone, 60)
    assert (buckets[2], buckets[3], sum(buckets)) == (900_000, 900_000, 1_800_000)
