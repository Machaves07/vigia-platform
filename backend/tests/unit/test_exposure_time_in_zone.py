"""El tiempo en zona de un episodio y su suma en el indicador de exposición (A-153; BR-LAZ-118).

Casos de la regla, uno a uno, sobre ``loop.domain.time_in_zone`` y
``accreditation.exposure.repository.EpisodeFacts.input`` (lo que el indicador usa por episodio) y
``compute_exposure``:

- cierre normal: la última detección es ``ended_at`` menos la espera de cierre, una sola vez;
- corte por el máximo con varios tramos: mientras el último tramo sigue no se resta nada; al
  cerrar, se resta una vez;
- zona no observable al cierre (dentro de la tolerancia de 1 s): no se resta y es aproximada;
  fuera de la tolerancia, cierre normal;
- espera de 3 s frente a 30 s: manda la del catálogo del episodio;
- episodio que cruza el borde del periodo: cada mes cuenta su parte del intervalo en zona.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span, compute_exposure
from vigia_platform.accreditation.exposure.repository import EpisodeFacts
from vigia_platform.loop.domain.time_in_zone import (
    CLOSE_TOLERANCE,
    closes_unobservable,
    observable_ends,
    time_in_zone,
)

_START = datetime(2026, 11, 3, 15, 0, tzinfo=UTC)
_BOGOTA = ZoneInfo("America/Bogota")


def _s(seconds: float) -> datetime:
    return _START + timedelta(seconds=seconds)


def _facts(
    started: float,
    ended: float,
    *,
    wait_ms: int | None = 30_000,
    continues: bool = False,
    outcome: str | None = "confirmed",
    salt: str = "",
) -> EpisodeFacts:
    return EpisodeFacts(
        episode_id=uuid.uuid5(uuid.NAMESPACE_URL, f"vigia/time-in-zone/{started}/{ended}{salt}"),
        family="coexistence",
        tier="tier_1",
        started_at=_s(started),
        ended_at=_s(ended),
        continues_open=continues,
        closing_wait_ms=wait_ms,
        condition_duration_ms=1_000,
        classification_outcome=outcome,
    )


def _confirmed_ms(
    facts: tuple[EpisodeFacts, ...],
    *,
    period: tuple[float, float] = (0, 3600),
    observable: tuple[tuple[float, float], ...] = ((0, 3600),),
) -> int:
    spans = tuple(Span(_s(a), _s(b)) for a, b in observable)
    ends = observable_ends(((s.start, s.end) for s in spans), cut=_s(period[1]))
    result = compute_exposure(
        period=Span(_s(period[0]), _s(period[1])),
        episodes=tuple(fact.input(ends) for fact in facts),
        observable=spans,
        revoked=(),
        hard_signal=True,
        threshold_percent=0,
        timezone=_BOGOTA,
        single_occupancy=False,
        window_minutes=60,
    )
    assert result.confirmed_ms is not None
    return result.confirmed_ms


# --- cierre normal ---------------------------------------------------------------------------


def test_a_normal_close_subtracts_the_closing_wait_once() -> None:
    # Entró a los 12 s, el tramo cerró a los 85 s con 30 s de espera: última detección a los 55 s.
    result = time_in_zone(
        started_at=_s(12),
        ended_at=_s(85),
        closing_wait_ms=30_000,
        continues_open=False,
        unobservable_at_close=False,
    )
    assert (result.entered_at, result.last_seen_at) == (_s(12), _s(55))
    assert result.time_in_zone_ms == 43_000
    assert result.approximate is False
    assert _confirmed_ms((_facts(12, 85),)) == 43_000


def test_the_gaps_inside_the_episode_count() -> None:
    # La regla no mira dentro del intervalo: un hueco antes de la espera es tiempo en zona.
    assert _confirmed_ms((_facts(0, 130),)) == 100_000


# --- corte por el máximo con varios tramos ---------------------------------------------------


def test_a_segment_cut_by_the_maximum_keeps_its_end_and_the_close_subtracts_once() -> None:
    # Primer tramo cortado por el máximo (sigue): hasta su ``ended_at``, sin restar.
    open_episode = _facts(0, 900, continues=True)
    assert open_episode.input(()).last_seen_at == _s(900)
    assert open_episode.input(()).approximate is False
    assert _confirmed_ms((open_episode,), period=(0, 3600)) == 900_000
    # El segundo tramo cierra a los 1 000 s: el episodio entero resta la espera una sola vez.
    closed = _facts(0, 1000)
    assert closed.input(()).last_seen_at == _s(970)
    assert _confirmed_ms((closed,), period=(0, 3600)) == 970_000


# --- zona no observable al cierre ------------------------------------------------------------


def test_losing_the_coverage_at_the_close_does_not_subtract_and_is_approximate() -> None:
    # La línea observable termina a 0,4 s del cierre: el nodo cerró por perder la cobertura.
    facts = _facts(0, 60)
    ends = observable_ends(((_s(0), _s(60.4)),), cut=_s(3600))
    assert closes_unobservable(_s(60), ends)
    result = facts.input(ends)
    assert (result.last_seen_at, result.approximate) == (_s(60), True)
    assert _confirmed_ms((facts,), observable=((0, 60.4),)) == 60_000


def test_losing_the_coverage_out_of_the_tolerance_is_a_normal_close() -> None:
    facts = _facts(0, 60)
    later = observable_ends(((_s(0), _s(61.5)),), cut=_s(3600))
    assert not closes_unobservable(_s(60), later)
    assert facts.input(later).last_seen_at == _s(30)
    assert _confirmed_ms((facts,), observable=((0, 61.5),)) == 30_000
    # El borde exacto de la tolerancia todavía cuenta como cierre por pérdida de cobertura.
    border = observable_ends(((_s(0), _s(60) + CLOSE_TOLERANCE),), cut=_s(3600))
    assert facts.input(border).last_seen_at == _s(60)


def test_the_end_of_what_was_read_is_not_a_loss_of_coverage() -> None:
    # La línea observable «termina» en el fin del periodo (o ahora): eso no es perder cobertura.
    assert observable_ends(((_s(0), _s(60)),), cut=_s(60)) == ()
    assert observable_ends(((_s(0), _s(30)), (_s(30), _s(50))), cut=_s(60)) == (_s(50),)
    # Con un hueco entre dos tramos, la línea termina dos veces.
    assert observable_ends(((_s(40), _s(50)), (_s(0), _s(30))), cut=_s(60)) == (_s(30), _s(50))


def test_without_knowing_the_coverage_it_subtracts_and_marks_approximate() -> None:
    result = time_in_zone(
        started_at=_s(0),
        ended_at=_s(60),
        closing_wait_ms=30_000,
        continues_open=False,
        unobservable_at_close=None,
    )
    assert (result.last_seen_at, result.approximate) == (_s(30), True)


# --- espera según el catálogo ----------------------------------------------------------------


@pytest.mark.parametrize(("wait_ms", "expected_ms"), [(3_000, 57_000), (30_000, 30_000)])
def test_the_closing_wait_is_the_one_of_the_catalog_of_the_episode(
    wait_ms: int, expected_ms: int
) -> None:
    facts = _facts(0, 60, wait_ms=wait_ms)
    assert facts.input(()).last_seen_at == _s(60) - timedelta(milliseconds=wait_ms)
    assert _confirmed_ms((facts,)) == expected_ms


def test_without_a_catalog_or_with_a_wait_longer_than_the_episode_it_is_approximate() -> None:
    for facts in (_facts(0, 60, wait_ms=None), _facts(0, 20, wait_ms=30_000)):
        result = facts.input(())
        assert (result.last_seen_at, result.approximate) == (facts.ended_at, True)


# --- borde del periodo -----------------------------------------------------------------------


def test_an_episode_across_the_period_border_splits_its_time_in_zone() -> None:
    # En zona de los 3 500 s a los 3 700 s (cierre a los 3 730 s): 100 s en cada mes.
    facts = (_facts(3500, 3730),)
    first = _confirmed_ms(facts, period=(0, 3600), observable=((0, 7200),))
    second = _confirmed_ms(facts, period=(3600, 7200), observable=((0, 7200),))
    assert (first, second) == (100_000, 100_000)


def test_two_findings_of_the_same_segment_count_once() -> None:
    one = _facts(0, 90)
    other = _facts(0, 90, salt="/otro-estandar")
    assert _confirmed_ms((one, other)) == _confirmed_ms((one,)) == 60_000


def test_invalid_episodes_are_rejected() -> None:
    with pytest.raises(ValueError, match="termina antes"):
        time_in_zone(
            started_at=_s(10),
            ended_at=_s(0),
            closing_wait_ms=0,
            continues_open=False,
            unobservable_at_close=False,
        )
    with pytest.raises(ValueError, match="zona horaria"):
        time_in_zone(
            started_at=datetime(2026, 11, 3),  # noqa: DTZ001 - la marca sin zona es el caso
            ended_at=_s(0),
            closing_wait_ms=0,
            continues_open=False,
            unobservable_at_close=False,
        )


def test_an_episode_input_never_ends_its_time_in_zone_outside_the_episode() -> None:
    def episode(last_seen: float) -> EpisodeInput:
        return EpisodeInput(
            episode_id=uuid.uuid5(uuid.NAMESPACE_URL, "vigia/time-in-zone/bounds"),
            family="dwell",
            tier="tier_1",
            started_at=_s(10),
            ended_at=_s(40),
            last_seen_at=_s(last_seen),
            classification_outcome="confirmed",
        )

    assert episode(10).last_seen_at == _s(10)
    assert episode(40).last_seen_at == _s(40)
    for outside in (9, 41):
        with pytest.raises(ValueError, match="fuera del episodio"):
            episode(outside)
