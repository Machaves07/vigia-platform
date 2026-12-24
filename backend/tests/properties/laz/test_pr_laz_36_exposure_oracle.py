"""PR-LAZ-36 (oráculo): el indicador de exposición coincide con la suma directa del **tiempo en
zona** de los episodios confirmados de ``coexistence`` y ``dwell``, ``tier_1``, contado una vez por
zona y restringido a lo observable; los minutos pendientes se declaran aparte (TASK-322 y A-153;
BR-LAZ-17, 118 y 119; DE §3.5).

El oráculo (``strategies.exposure.brute_force``) recorre el tiempo **segundo a segundo** con
conjuntos de enteros, sin aritmética de intervalos: un segundo cuenta si es observable, está en el
periodo y no tiene la compuerta de uso revocada; un segundo contado suma una vez si algún episodio
confirmado lo tiene en su intervalo en zona ``[inicio, última detección)``. Sobre los episodios
generados (todas las familias, los dos tiers, las cuatro clasificaciones posibles y la ausencia de
clasificación, dentro y a caballo del periodo, solapados y repetidos con las mismas horas):

- los minutos **confirmados** son exactamente los del oráculo, y los **pendientes** (sin ninguna
  clasificación, sin lo ya confirmado), también, **aparte**: quitar todos los pendientes no cambia
  los confirmados;
- la unión nunca supera los instantes contados ni cuenta dos veces un rato: repetir un episodio
  con las mismas horas (otro estándar del mismo tramo) no cambia ninguna cifra;
- ningún episodio aporta más que sus instantes contados en zona, y la duración de la condición no
  cambia nada;
- la distribución horaria suma exactamente los confirmados (nunca los pendientes), con cada rato
  en el cubo de la hora local **en que pasó** (A-154, D6, ``exposure-v3``; antes, en el de la hora
  en que empezó su episodio).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

from tests.properties.laz.strategies.exposure import (
    ExposureCase,
    GeneratedEpisode,
    at,
    brute_force,
    exposure_cases,
)
from vigia_platform.accreditation.exposure.compute import (
    ExposureFigures,
    HourlyBucket,
    compute_exposure,
    to_ms,
)
from vigia_platform.loop.domain.enums import ExposureStatus
from vigia_platform.loop.domain.zone_exposure import counted_instants, own_counted_ms

_BOGOTA = ZoneInfo("America/Bogota")


def figures(case: ExposureCase, *, hard_signal: bool = True) -> ExposureFigures:
    return compute_exposure(
        period=case.period_span,
        episodes=case.inputs(),
        observable=case.observable_spans(),
        revoked=case.revoked_spans(),
        hard_signal=hard_signal,
        threshold_percent=case.threshold,
        timezone=_BOGOTA,
        single_occupancy=False,
        window_minutes=60,
    )


@given(exposure_cases())
def test_pr_laz_36_confirmed_and_pending_minutes_are_the_direct_sum(case: ExposureCase) -> None:
    result = figures(case)
    oracle = brute_force(case)
    assert result.confirmed_ms == oracle.confirmed_ms
    assert result.pending_ms == oracle.pending_ms
    assert result.observable_ms == oracle.observable_ms
    assert result.confirmed_minutes == oracle.confirmed_ms / 60_000
    assert result.pending_classification_minutes == oracle.pending_ms / 60_000
    assert result.observable_coverage_percent == oracle.observable_ms * 100 / oracle.period_ms
    assert sum(bucket.confirmed_ms for bucket in result.hourly) == oracle.confirmed_ms
    per_hour = [0] * 24
    for second, owner in oracle.owner.items():
        if owner.outcome == "confirmed":
            per_hour[at(second).astimezone(_BOGOTA).hour] += 1000
    expected = tuple(
        HourlyBucket(start_minute=hour * 60, width_minutes=60, confirmed_ms=amount)
        for hour, amount in enumerate(per_hour)
    )
    assert result.hourly == expected


@given(exposure_cases())
def test_pr_laz_36_pending_minutes_are_declared_apart_never_added(case: ExposureCase) -> None:
    without_pending = case.with_episodes(
        tuple(episode for episode in case.episodes if episode.outcome is not None)
    )
    assert figures(without_pending).confirmed_ms == figures(case).confirmed_ms
    assert figures(without_pending).pending_ms == 0


@given(exposure_cases())
def test_pr_laz_36_the_union_never_exceeds_the_counted_time_nor_counts_a_moment_twice(
    case: ExposureCase,
) -> None:
    result = figures(case)
    oracle = brute_force(case)
    assert result.confirmed_ms is not None and result.pending_ms is not None
    assert result.confirmed_ms + result.pending_ms <= oracle.counted_ms
    repeated = case.with_episodes(
        (
            *case.episodes,
            *(
                replace(episode, episode_id=uuid.UUID(int=episode.episode_id.int + 2**80))
                for episode in case.episodes
            ),
        )
    )
    again = figures(repeated)
    assert (again.confirmed_ms, again.pending_ms) == (result.confirmed_ms, result.pending_ms)
    assert again.hourly == result.hourly


@given(exposure_cases(), st.data())
def test_pr_laz_36_no_episode_contributes_more_than_its_counted_time_in_zone(
    case: ExposureCase, data: st.DataObject
) -> None:
    counted = counted_instants(case.observable_spans(), case.revoked_spans(), case.period_span)
    for episode in case.episodes:
        amount = own_counted_ms(episode.input().zone_episode(), counted)
        low, high = to_ms(at(episode.start)), to_ms(at(episode.last_seen))
        counted_inside = sum(max(0, min(high, end) - max(low, start)) for start, end in counted)
        assert amount == counted_inside
        other = replace(episode, condition_ms=data.draw(st.integers(0, 10**7)))
        assert own_counted_ms(other.input().zone_episode(), counted) == amount
    result = figures(case)
    conditions = case.with_episodes(tuple(replace(e, condition_ms=0) for e in case.episodes))
    assert figures(conditions) == result


def _episode(
    start: int, end: int, outcome: str | None, *, last_seen: int | None = None, salt: str = ""
) -> GeneratedEpisode:
    return GeneratedEpisode(
        start=start,
        end=end,
        last_seen=end if last_seen is None else last_seen,
        family="dwell",
        tier="tier_1",
        outcome=outcome,
        episode_id=uuid.uuid5(uuid.NAMESPACE_URL, f"vigia/exposure/{start}/{end}/{outcome}{salt}"),
    )


def test_a_fully_observed_episode_counts_its_whole_time_in_zone() -> None:
    case = ExposureCase(
        period=(0, 3600),
        observable=((0, 3600),),
        revoked=(),
        episodes=(
            _episode(60, 330, "confirmed", last_seen=300),
            _episode(400, 460, None, last_seen=430),
        ),
        threshold=80,
    )
    result = figures(case)
    assert (result.confirmed_ms, result.pending_ms) == (240_000, 30_000)
    assert result.status is ExposureStatus.COMPUTED
    assert result.confirmed_minutes == 4.0


def test_a_gap_in_the_coverage_inside_the_episode_is_never_counted() -> None:
    # 300 s en zona y 100 s sin observar dentro: cuentan los 200 s observados.
    case = ExposureCase(
        period=(0, 3600),
        observable=((0, 100), (200, 3600)),
        revoked=(),
        episodes=(_episode(0, 330, "confirmed", last_seen=300),),
        threshold=0,
    )
    assert figures(case).confirmed_ms == 200_000


def test_an_episode_across_the_period_border_is_split_and_never_counted_twice() -> None:
    episode = _episode(3500, 3730, "confirmed", last_seen=3700)
    first = ExposureCase((0, 3600), ((0, 7200),), (), (episode,), 0)
    second = ExposureCase((3600, 7200), ((0, 7200),), (), (episode,), 0)
    assert figures(first).confirmed_ms == 100_000
    assert figures(second).confirmed_ms == 100_000
    assert figures(first).confirmed_ms + figures(second).confirmed_ms == 200_000


def test_two_findings_of_the_same_segment_count_once_and_pending_loses_what_is_confirmed() -> None:
    confirmed = _episode(100, 160, "confirmed", last_seen=130)
    twin = replace(confirmed, episode_id=uuid.uuid5(uuid.NAMESPACE_URL, "vigia/exposure/twin"))
    pending = _episode(110, 190, None, last_seen=160)
    case = ExposureCase((0, 3600), ((0, 3600),), (), (confirmed, twin, pending), 0)
    result = figures(case)
    # Confirmado [100, 130): 30 s una vez. Pendiente [110, 160) sin lo confirmado: [130, 160).
    assert (result.confirmed_ms, result.pending_ms) == (30_000, 30_000)


def test_a_short_episode_inside_a_long_one_never_reopens_what_the_long_one_covers() -> None:
    # [0, 100) cubre a [10, 20) y a [30, 40): la unión son 100 s, todos de quien empezó primero.
    long = _episode(0, 103, "confirmed", last_seen=100)
    inner = _episode(10, 23, "confirmed", last_seen=20)
    later = _episode(30, 43, "confirmed", last_seen=40)
    result = figures(ExposureCase((0, 3600), ((0, 3600),), (), (long, inner, later), 0))
    assert result.confirmed_ms == 100_000
    assert [bucket.confirmed_ms for bucket in result.hourly if bucket.confirmed_ms] == [100_000]


def test_other_families_tier_2_and_discarded_outcomes_never_count() -> None:
    counted = _episode(0, 60, "confirmed")
    episodes = (
        replace(counted, family="guard_bypass"),
        replace(counted, family="startup_transition"),
        replace(counted, tier="tier_2"),
        replace(counted, outcome="authorized_operation"),
        replace(counted, outcome="false_positive"),
        replace(counted, tier="tier_2", outcome=None),
    )
    result = figures(ExposureCase((0, 3600), ((0, 3600),), (), episodes, 0))
    assert (result.confirmed_ms, result.pending_ms) == (0, 0)
    assert figures(ExposureCase((0, 3600), ((0, 3600),), (), (counted,), 0)).confirmed_ms == 60_000
