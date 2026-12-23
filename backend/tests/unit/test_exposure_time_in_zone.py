"""El tiempo en zona de un episodio y su suma en el indicador de exposición (A-153; BR-LAZ-118).

Casos de la regla, uno a uno, sobre ``loop.domain.time_in_zone`` y
``accreditation.exposure.repository.EpisodeFacts.input`` (lo que el indicador usa por episodio) y
``compute_exposure``:

- cierre normal: la última detección es ``ended_at`` menos la espera de cierre, una sola vez;
- corte por el máximo con varios tramos: mientras el último tramo sigue no se resta nada; al
  cerrar, se resta una vez;
- zona perdida durante la espera o justo al cierre (``not_observable`` del nodo o
  ``zone_not_active``, hasta 1 s después): no se resta y es aproximada; antes de la espera, más
  tarde, por falta de comunicación o por ``degraded``, cierre normal;
- espera de 3 s frente a 30 s: manda la del catálogo del episodio;
- episodio que cruza el borde del periodo: cada mes cuenta su parte del intervalo en zona.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

import pytest

from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span, compute_exposure
from vigia_platform.accreditation.exposure.repository import EpisodeFacts
from vigia_platform.loop.domain.time_in_zone import (
    CLOSE_TOLERANCE,
    closes_unobservable,
    coverage_losses,
    time_in_zone,
)

_START = datetime(2026, 11, 3, 15, 0, tzinfo=UTC)
_BOGOTA = ZoneInfo("America/Bogota")


def _s(seconds: float) -> datetime:
    return _START + timedelta(seconds=seconds)


@dataclass(frozen=True)
class _Span:
    """Un tramo de la línea de tiempo con la forma de ``CoverageInterval``."""

    starts_at: datetime
    ends_at: datetime
    state: str
    layer: str
    causes: tuple[str, ...] = ()


_KINDS: Final = {
    "observable": ("observable", "node_report", ()),
    "lost": ("not_observable", "node_report", ("camera_offline",)),
    "inactive": ("not_observable", "platform_communication", ("zone_not_active",)),
    "mute": ("not_observable", "platform_communication", ("no_communication",)),
    "degraded": ("degraded", "node_report", ("camera_offline",)),
}


def _line(*spans: tuple[float, float, str]) -> tuple[_Span, ...]:
    return tuple(
        _Span(_s(a), _s(b), _KINDS[kind][0], _KINDS[kind][1], _KINDS[kind][2])
        for a, b, kind in spans
    )


_FULL: Final = ((0.0, 3600.0, "observable"),)


def _facts(
    started: float,
    ended: float,
    *,
    wait_ms: int | None = 30_000,
    continues: bool = False,
    outcome: str | None = "confirmed",
    salt: str = "",
    condition_ms: int = 1_000,
) -> EpisodeFacts:
    return EpisodeFacts(
        episode_id=uuid.uuid5(uuid.NAMESPACE_URL, f"vigia/time-in-zone/{started}/{ended}{salt}"),
        family="coexistence",
        tier="tier_1",
        started_at=_s(started),
        ended_at=_s(ended),
        continues_open=continues,
        closing_wait_ms=wait_ms,
        condition_duration_ms=condition_ms,
        classification_outcome=outcome,
    )


def _confirmed_ms(
    facts: tuple[EpisodeFacts, ...],
    *,
    period: tuple[float, float] = (0, 3600),
    line: tuple[tuple[float, float, str], ...] = _FULL,
) -> int:
    spans = _line(*line)
    losses = coverage_losses(spans)
    result = compute_exposure(
        period=Span(_s(period[0]), _s(period[1])),
        episodes=tuple(fact.input(losses) for fact in facts),
        observable=tuple(Span(s.starts_at, s.ends_at) for s in spans if s.state == "observable"),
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
    # 100 s en zona con solo 40 s de condición: la persona tapada o que salió y volvió antes de la
    # espera. El hueco es tiempo en zona, y la condición no cambia la cifra.
    gappy = _facts(0, 130, condition_ms=40_000)
    assert _confirmed_ms((gappy,)) == 100_000
    assert _confirmed_ms((_facts(0, 130, condition_ms=100_000),)) == 100_000


# --- corte por el máximo con varios tramos ---------------------------------------------------


def test_a_segment_cut_by_the_maximum_keeps_its_end_and_the_close_subtracts_once() -> None:
    # Primer tramo cortado por el máximo (sigue): hasta su ``ended_at``, sin restar.
    open_episode = _facts(0, 900, continues=True)
    assert open_episode.input(()).last_seen_at == _s(900)
    assert _confirmed_ms((open_episode,), period=(0, 3600)) == 900_000
    # El segundo tramo cierra a los 1 000 s: el episodio entero resta la espera una sola vez.
    closed = _facts(0, 1000)
    assert closed.input(()).last_seen_at == _s(970)
    assert _confirmed_ms((closed,), period=(0, 3600)) == 970_000


# --- zona perdida en la espera o al cierre ---------------------------------------------------


def test_losing_the_coverage_at_the_close_does_not_subtract_and_is_approximate() -> None:
    # La cámara se pierde a 0,4 s del cierre: el nodo cerró por perder la cobertura.
    facts = _facts(0, 60)
    line = ((0, 60.4, "observable"), (60.4, 3600, "lost"))
    losses = coverage_losses(_line(*line))
    assert losses == (_s(60.4),)
    assert closes_unobservable(_s(60), losses, closing_wait_ms=30_000)
    in_zone = time_in_zone(
        started_at=_s(0),
        ended_at=_s(60),
        closing_wait_ms=30_000,
        continues_open=False,
        unobservable_at_close=True,
    )
    assert (in_zone.last_seen_at, in_zone.approximate) == (_s(60), True)
    assert facts.input(losses).last_seen_at == _s(60)
    assert _confirmed_ms((facts,), line=line) == 60_000


def test_leaving_productive_during_the_wait_does_not_subtract() -> None:
    # La compuerta saca la zona de productivo a los 45 s, dentro de la espera de 30 s de un cierre
    # a los 60 s: la plataforma lo ve desde la hora de la compuerta y el nodo cierra después, con
    # su latido. Una espera completa no ocurrió: no se resta.
    facts = _facts(0, 60)
    line = ((0, 45, "observable"), (45, 3600, "inactive"))
    losses = coverage_losses(_line(*line))
    assert losses == (_s(45),)
    assert closes_unobservable(_s(60), losses, closing_wait_ms=30_000)
    assert facts.input(losses).last_seen_at == _s(60)
    # Se cuenta lo observable: hasta la compuerta, no los 30 s de antes de la espera.
    assert _confirmed_ms((facts,), line=line) == 45_000
    # Al borde inferior de la ventana (justo cuando empieza la espera) todavía cuenta.
    edge = coverage_losses(_line((0, 30, "observable"), (30, 3600, "inactive")))
    assert closes_unobservable(_s(60), edge, closing_wait_ms=30_000)


def test_a_loss_before_the_wait_or_after_the_tolerance_is_a_normal_close() -> None:
    facts = _facts(0, 60)
    before = coverage_losses(
        _line((0, 29, "observable"), (29, 40, "lost"), (40, 3600, "observable"))
    )
    assert not closes_unobservable(_s(60), before, closing_wait_ms=30_000)
    assert facts.input(before).last_seen_at == _s(30)
    later = coverage_losses(_line((0, 61.5, "observable"), (61.5, 3600, "lost")))
    assert not closes_unobservable(_s(60), later, closing_wait_ms=30_000)
    assert facts.input(later).last_seen_at == _s(30)
    assert _confirmed_ms((facts,), line=((0, 61.5, "observable"), (61.5, 3600, "lost"))) == 30_000
    # El borde exacto de la tolerancia todavía cuenta como cierre por pérdida de cobertura.
    border = coverage_losses(
        (
            _Span(_s(0), _s(60) + CLOSE_TOLERANCE, "observable", "node_report"),
            _Span(_s(60) + CLOSE_TOLERANCE, _s(3600), "not_observable", "node_report"),
        )
    )
    assert facts.input(border).last_seen_at == _s(60)


def test_no_communication_or_a_degraded_zone_is_not_a_loss_the_node_sees() -> None:
    # Sin latidos el nodo sigue y cierra con su espera; con la zona degradada, también.
    facts = _facts(0, 60)
    for kind in ("mute", "degraded"):
        line = ((0, 45, "observable"), (45, 3600, kind))
        assert coverage_losses(_line(*line)) == ()
        assert facts.input(coverage_losses(_line(*line))).last_seen_at == _s(30)
        assert _confirmed_ms((facts,), line=line) == 30_000


def test_the_end_of_what_was_read_is_not_a_loss_of_coverage() -> None:
    # La línea observable «termina» donde termina lo leído: sin tramo de pérdida, nada.
    assert coverage_losses(_line((0, 60, "observable"))) == ()
    contiguous = _line((0, 30, "observable"), (30, 50, "observable"), (50, 60, "lost"))
    assert coverage_losses(contiguous) == (_s(50),)
    # Con dos pérdidas, las dos y en orden, aunque los tramos lleguen desordenados.
    two = _line((40, 50, "observable"), (50, 60, "lost"), (0, 30, "observable"), (30, 40, "lost"))
    assert coverage_losses(two) == (_s(30), _s(50))
    # Dos tramos observables solapados son una sola línea, hasta el fin más tardío.
    nested = _line((0, 50, "observable"), (10, 20, "observable"), (50, 60, "lost"))
    assert coverage_losses(nested) == (_s(50),)
    # Un tramo de pérdida que no sigue a uno observable sin hueco no es el fin de la línea.
    assert coverage_losses(_line((0, 30, "observable"), (31, 40, "lost"))) == ()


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
        in_zone = time_in_zone(
            started_at=facts.started_at,
            ended_at=facts.ended_at,
            closing_wait_ms=facts.closing_wait_ms,
            continues_open=False,
            unobservable_at_close=False,
        )
        assert (in_zone.last_seen_at, in_zone.approximate) == (facts.ended_at, True)
        assert facts.input(()).last_seen_at == facts.ended_at


# --- borde del periodo -----------------------------------------------------------------------


def test_an_episode_across_the_period_border_splits_its_time_in_zone() -> None:
    # En zona de los 3 500 s a los 3 700 s (cierre a los 3 730 s): 100 s en cada mes.
    facts = (_facts(3500, 3730),)
    first = _confirmed_ms(facts, period=(0, 3600), line=((0, 7200, "observable"),))
    second = _confirmed_ms(facts, period=(3600, 7200), line=((0, 7200, "observable"),))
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
