"""Las definiciones de la exposición medida, una a una (A-139).

Cada definición del cálculo puro tiene aquí su ejemplo y la mutación con nombre que lo pone en rojo
(``m_…``). Los valores esperados van escritos, no salen de las constantes del módulo. Solo datos
generados.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import pytest

from vigia_platform.accreditation.measured.compute import (
    Counts,
    DayReport,
    MinuteInput,
    MinuteState,
    ObservationInput,
    SignalReport,
    Totals,
    band_spans,
    day_report,
    node_totals,
    owner,
)
from vigia_platform.accreditation.measured.service import (
    Machine,
    SpeedVariable,
    _from_catalog,
    band_starts_at,
)

BOGOTA: Final = ZoneInfo("America/Bogota")
DAY: Final = date(2026, 3, 10)
START: Final = datetime(2026, 3, 10, 5, tzinfo=UTC)
"""Las 00:00 de ``DAY`` en Bogotá."""
LONG_AGO: Final = START - timedelta(days=90)
AFTER: Final = START + timedelta(days=2)
STANDARD: Final = uuid.UUID(int=0x77)


def at(minute: float) -> datetime:
    """El instante a ``minute`` minutos de las 00:00 locales."""
    return START + timedelta(minutes=minute)


def minute(offset: int, presence: int = 0, *, running: int = 60_000, **more: Any) -> MinuteInput:
    return MinuteInput(
        minute=at(offset),
        running_ms=running,
        presence_ms=more.pop("inside", presence),
        presence_running_ms=presence,
        entries=more.pop("entries", 1 if presence else 0),
        **more,
    )


def seen(start: float, end: float, outcome: str | None = None, **more: Any) -> ObservationInput:
    return ObservationInput(
        finding_state_id=more.pop("key", uuid.UUID(int=int(start * 100) + 100_000)),
        started_at=at(start),
        ended_at=at(end),
        condition_ms=more.pop("condition_ms", 1_000),
        standard_id=STANDARD,
        standard_version=1,
        lifecycle_state=more.pop("lifecycle", "received"),
        outcome=outcome,
    )


def report(
    minutes: list[MinuteInput], observations: list[ObservationInput] | None = None, **more: Any
) -> DayReport:
    defaults: dict[str, Any] = {
        "day": DAY,
        "zone": BOGOTA,
        "now": AFTER,
        "created_at": LONG_AGO,
        "minutes": minutes,
        "observations": observations or [],
    }
    return day_report(**(defaults | more))


# --- A qué observación pertenece un minuto -------------------------------------------------------


def test_a_minute_belongs_to_the_episode_on_top_of_it() -> None:
    episodes = [seen(10.2, 10.9), seen(20.5, 21.5)]
    assert [owner(at(m), episodes) for m in (9, 10, 11, 19, 20, 21, 22)] == [
        None,
        0,
        None,
        None,
        1,
        1,
        None,
    ]


def test_the_one_that_is_not_controlled_risk_wins_even_if_it_is_farther() -> None:
    """``m_gana_la_controlada``: sin la prioridad, ganaría la de riesgo controlado, que cubre el
    centro del minuto."""
    episodes = [seen(9.0, 10.1), seen(10.3, 10.9, "controlled_risk")]
    assert owner(at(10), episodes) == 0


def test_among_equals_the_nearest_one_wins() -> None:
    """``m_gana_la_primera``: la segunda cubre el centro del minuto; la primera acaba antes."""
    episodes = [seen(9.0, 10.1), seen(10.3, 10.9)]
    assert owner(at(10), episodes) == 1
    both = [seen(8.0, 12.0), seen(10.4, 12.0)]
    assert owner(at(10), both) == 1


def test_an_episode_that_started_the_day_before_still_owns_its_minutes() -> None:
    found = report([minute(0, 5_000)], [seen(-1.0, 0.5, "false_positive")])
    assert found.totals.false_alarm_ms == 5_000
    assert found.observations == ()
    assert found.presence[0].observation is None


# --- Qué suma ------------------------------------------------------------------------------------


def _mixed() -> DayReport:
    return report(
        [
            minute(10, 1_000),
            minute(20, 2_000),
            minute(30, 4_000),
            minute(40, 8_000),
            minute(50, 16_000),
            minute(60, 32_000),
        ],
        [
            seen(10.1, 10.9, "confirmed"),
            seen(20.1, 20.9),
            seen(30.1, 30.9, "controlled_risk"),
            seen(40.1, 40.9, "false_positive"),
            seen(50.1, 50.9, "authorized_operation"),
        ],
    )


def test_false_alarms_and_authorized_work_stay_out_of_the_exposure() -> None:
    """``m_falsa_alarma_suma`` y ``m_autorizada_suma``."""
    totals = _mixed().totals
    assert totals.measured_ms == 63_000
    assert (totals.false_alarm_ms, totals.authorized_ms) == (8_000, 16_000)
    assert totals.exposure_ms == 39_000


def test_the_breakdown_adds_up_to_the_exposure() -> None:
    """``m_sin_observacion_fuera``: lo que nadie registró también es exposición."""
    totals = _mixed().totals
    assert totals.confirmed_ms == 1_000
    assert totals.pending_ms == 2_000
    assert totals.controlled_ms == 4_000
    assert totals.unobserved_ms == 32_000
    assert totals.exposure_ms == 1_000 + 2_000 + 4_000 + 32_000


def test_presence_with_the_machine_stopped_is_not_exposure() -> None:
    """``m_parada_cuenta``: usar ``presence_ms`` contaría los 50 s."""
    found = report([minute(10, 10_000, inside=60_000), minute(11, 0, inside=30_000, running=0)])
    assert found.totals.exposure_ms == 10_000
    assert found.totals.stopped_presence_ms == 80_000


def test_the_ratio_is_over_the_running_time_with_data() -> None:
    found = report([minute(10, 30_000, running=30_000), minute(11, 0, running=0), minute(12)])
    assert found.totals.running_ms == 90_000
    assert found.totals.exposure_ratio == pytest.approx(1 / 3)


def test_without_running_time_there_is_no_ratio() -> None:
    """``m_cero_sin_marcha``: nunca 0 ni 100 %."""
    assert report([minute(10, running=0)]).totals.exposure_ratio is None
    assert report([]).totals.exposure_ratio is None


def test_the_counts_leave_controlled_risk_apart() -> None:
    counts = _mixed().counts
    assert (counts.registered, counts.reviewed, counts.pending, counts.controlled) == (4, 3, 1, 1)


# --- Varias zonas de un nodo ---------------------------------------------------------------------


def test_the_node_adds_the_zones_over_the_longest_running_time() -> None:
    """``m_denominador_suma``: con la suma de las marchas daría la mitad."""
    first = Totals(confirmed_ms=10_000, running_ms=100_000, minutes_expected=10, minutes_received=9)
    second = Totals(controlled_ms=30_000, running_ms=80_000, minutes_expected=8, minutes_received=4)
    node = node_totals([(first, Counts(confirmed=1)), (second, Counts(controlled=2))])
    assert node.totals.exposure_ms == 40_000
    assert node.totals.running_ms == 100_000
    assert node.exposure_ratio == pytest.approx(0.4)
    assert (node.top_zone, node.top_share) == (1, pytest.approx(0.75))
    assert (node.totals.minutes_received, node.totals.minutes_expected) == (4, 8)
    assert (node.counts.registered, node.counts.controlled) == (1, 2)


def test_a_silent_zone_does_not_take_the_data_from_the_others() -> None:
    """``m_muda_manda``: una zona que no mandó nada pondría «Minutos con dato 0 %» al nodo."""
    heard = Totals(pending_ms=1_000, running_ms=9_000, minutes_expected=10, minutes_received=9)
    worse = Totals(running_ms=9_000, minutes_expected=10, minutes_received=8)
    silent = Totals(minutes_expected=10)
    node = node_totals([(heard, Counts()), (silent, Counts()), (worse, Counts())])
    assert (node.totals.minutes_received, node.totals.minutes_expected) == (8, 10)
    alone = node_totals([(silent, Counts()), (silent, Counts())])
    assert (alone.totals.minutes_received, alone.totals.minutes_expected) == (0, 10)


def test_zones_without_a_node_have_no_joint_ratio() -> None:
    """``m_sin_nodo_junto``: no son la misma máquina, así que su marcha no es un denominador común.
    Con una sola que mandó datos, el porcentaje es el suyo."""
    first = Totals(pending_ms=10_000, running_ms=100_000, minutes_expected=9, minutes_received=9)
    apart = node_totals([(first, Counts()), (first, Counts())], same_machine=False)
    assert (apart.exposure_ratio, apart.totals.exposure_ms) == (None, 20_000)
    assert apart.top_share == pytest.approx(0.5)
    silent = Totals(minutes_expected=9)
    one = node_totals([(first, Counts()), (silent, Counts())], same_machine=False)
    assert one.exposure_ratio == pytest.approx(0.1)


def test_the_node_ratio_never_goes_over_one_and_is_none_without_running_time() -> None:
    full = Totals(pending_ms=100_000, running_ms=100_000)
    assert node_totals([(full, Counts()), (full, Counts())]).exposure_ratio == 1.0
    empty = node_totals([(Totals(), Counts()), (Totals(), Counts())])
    assert (empty.exposure_ratio, empty.top_zone, empty.top_share) == (None, None, None)


# --- Minutos con dato, máquina y franjas ---------------------------------------------------------


def test_the_gaps_are_the_expected_minutes_that_did_not_arrive() -> None:
    found = report([minute(m) for m in range(1_440) if not 100 <= m < 130 and m != 700])
    assert (found.totals.minutes_expected, found.totals.minutes_received) == (1_440, 1_409)
    assert found.gaps == ((100, 130), (700, 701))
    assert found.running == ((0, 100), (130, 700), (701, 1_440))


def test_a_minute_is_expected_two_minutes_after_it_ends() -> None:
    """``m_minuto_en_curso``: el minuto que corre, o el que acaba de terminar, todavía no puede
    haber llegado: contarlo pondría un corte a diario, aunque no falte nada."""
    found = report([minute(m) for m in range(600)], now=at(602.9))
    assert (found.totals.minutes_expected, found.totals.minutes_received) == (600, 600)
    assert (found.elapsed_minutes, found.gaps) == (600, ())
    late = report([minute(m) for m in range(600)], now=at(603))
    assert (late.totals.minutes_expected, late.gaps) == (601, ((600, 601),))


def test_a_minute_that_arrived_early_never_goes_over_the_expected_ones() -> None:
    """``m_mas_de_cien``: el que llega dentro del margen cuenta como recibido y como esperado."""
    found = report([minute(0), minute(1), minute(3)], now=at(4.5))
    assert (found.totals.minutes_expected, found.totals.minutes_received) == (3, 3)
    assert (found.elapsed_minutes, found.gaps) == (4, ())
    assert sum(hour.totals.minutes_expected for hour in found.hours) == 3


def test_at_the_start_of_the_day_nothing_is_expected() -> None:
    """``m_medianoche_sin_datos``: a las 00:00 no hay ningún minuto que eche en falta."""
    for now in (0.0, 0.5, 2.9):
        found = report([], now=at(now))
        assert (found.totals.minutes_expected, found.elapsed_minutes, found.gaps) == (0, 0, ())


def test_the_day_before_its_zone_existed_has_passed_anyway() -> None:
    found = report([], created_at=at(1_500), now=AFTER)
    assert (found.totals.minutes_expected, found.elapsed_minutes) == (0, 1_440)


def test_nothing_is_expected_before_the_zone_existed() -> None:
    found = report([minute(600)], created_at=at(599.5), now=at(604))
    assert found.totals.minutes_expected == 2
    assert found.gaps == ((601, 602),)


def test_a_stop_is_a_fall_seen_while_running() -> None:
    """``m_parada_de_amanecida``: el día que amanece parado no es una bajada, y un arranque tras un
    hueco tampoco; una bajada de tres minutos es una."""
    found = report(
        [
            minute(0, running=0, stopped_ms=60_000),
            minute(1, stopped_ms=20_000),
            minute(2),
            minute(3, stopped_ms=10_000),
            minute(4, running=0, stopped_ms=60_000),
            minute(5, stopped_ms=5_000),
            minute(6),
            minute(9, stopped_ms=7_000),
            minute(10),
            minute(12, stopped_ms=3_000, fell=True),
        ]
    )
    assert [(stop.at, stop.duration_ms) for stop in found.stops] == [(3, 75_000), (12, 3_000)]


def test_a_minute_without_proof_continues_a_stop_but_never_starts_one() -> None:
    """``m_parada_sin_prueba``: el nodo volvió de un corte al final del minuto y aún sin lectura."""
    unproven = {"running": 0, "stopped_ms": 58_500, "stop_seen": False}
    alone = report([minute(0), minute(1, **unproven), minute(2)])
    assert alone.stops == ()
    inside = report([minute(0), minute(1, stopped_ms=10_000), minute(2, **unproven), minute(3)])
    assert [(stop.at, stop.duration_ms) for stop in inside.stops] == [(1, 68_500)]


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        # Ya estaba parada, el nodo cortó y volvió sin lectura: la bajada es la de antes.
        ([(0, None), (1, 60_000)], [(1, 60_000)]),
        # El día amanece parado y el primer minuto llega sin lectura.
        ([], []),
        # En marcha hasta el minuto sin lectura: se paró mientras tanto.
        ([(7, None)], [(9, 120_000)]),
    ],
)
def test_a_machine_already_stopped_does_not_fall_after_a_minute_without_reading(
    before: list[tuple[int, int | None]], expected: list[tuple[int, int]]
) -> None:
    """``m_bajada_inventada``: el minuto sin prueba no dice que la máquina estuviera en marcha."""
    found = report(
        [
            *(
                minute(at) if halt is None else minute(at, running=0, stopped_ms=halt)
                for at, halt in before
            ),
            minute(8, running=0, stopped_ms=58_500, stop_seen=False),
            minute(9, running=0, stopped_ms=60_000),
            minute(10, running=0, stopped_ms=60_000),
        ]
    )
    assert [(stop.at, stop.duration_ms) for stop in found.stops] == expected


def test_the_bands_cut_the_day_at_the_shift_starts_and_add_up() -> None:
    spans = band_spans((time(6), time(14), time(22)), DAY, BOGOTA)
    assert spans == ((0, 360), (360, 840), (840, 1_320), (1_320, 1_440))
    found = report(
        [minute(359, 1_000), minute(360, 2_000), minute(1_439, 4_000)],
        band_starts=(time(6), time(14), time(22)),
    )
    assert [band.exposure_ms for band in found.bands] == [1_000, 2_000, 0, 4_000]


def test_a_day_with_a_clock_change_keeps_its_length_and_its_hours() -> None:
    """El 8 de marzo de 2026 en Nueva York tiene 23 horas: no existe la de las 02."""
    zone = ZoneInfo("America/New_York")
    start = datetime(2026, 3, 8, 5, tzinfo=UTC)
    found = day_report(
        day=date(2026, 3, 8),
        zone=zone,
        now=AFTER,
        created_at=LONG_AGO,
        minutes=[
            MinuteInput(minute=start + timedelta(minutes=offset), running_ms=60_000)
            for offset in (119, 120)
        ],
        observations=[],
    )
    assert found.minutes == 1_380
    assert [hour.hour for hour in found.hours if hour.totals.minutes_received] == [1, 3]
    assert found.bands[0].span == (0, 300)


def test_the_speed_is_the_mean_of_every_five_minutes() -> None:
    found = report(
        [minute(0, speed=100.0), minute(4, speed=101.0), minute(10, running=0, speed=90.0)]
    )
    assert found.speed is not None
    assert (found.speed.start, found.speed.step_minutes) == (0, 5)
    assert found.speed.values == (100.5, None, 90.0)
    assert found.speed.running_mean == 100.5
    assert report([minute(0)]).speed is None


# --- Momentos y observaciones --------------------------------------------------------------------


def test_consecutive_minutes_of_the_same_observation_are_one_moment() -> None:
    found = report(
        [minute(10, 1_000), minute(11, 5_000), minute(12, 2_000), minute(30, 7_000)],
        [seen(10.1, 11.5), seen(12.1, 12.8, "false_positive")],
    )
    assert [(m.span, m.measured_ms, m.state) for m in found.moments] == [
        ((10, 12), 6_000, MinuteState.PENDING),
        ((12, 13), 2_000, MinuteState.FALSE_ALARM),
        ((30, 31), 7_000, MinuteState.UNOBSERVED),
    ]
    assert (found.exposure_moments, found.longest_moment) == (2, 2)


def test_the_longest_moment_is_never_a_false_alarm() -> None:
    """``m_mas_largo_falsa_alarma``."""
    found = report([minute(10, 50_000), minute(30, 1_000)], [seen(10.1, 10.9, "false_positive")])
    assert found.longest_moment == 1


def test_the_observations_of_the_day_come_in_every_state_and_in_order() -> None:
    found = report(
        [minute(30, 3_000), minute(31, 4_000)],
        [
            seen(30.2, 31.4, "confirmed", lifecycle="closed"),
            seen(5.0, 5.5),
            seen(1_441.0, 1_442.0),
            seen(-30.0, -29.0),
        ],
    )
    assert [(o.at, o.state, o.exposure_ms, o.closed) for o in found.observations] == [
        (5, MinuteState.PENDING, 0, False),
        (30, MinuteState.CONFIRMED, 7_000, True),
    ]
    assert [point.observation for point in found.presence] == [1, 1]


# --- Zona unipersonal ----------------------------------------------------------------------------


def _single(now: datetime = AFTER, **more: Any) -> DayReport:
    return report(
        [
            minute(5, 1_000, stopped_ms=100, fell=True, speed=10.0),
            minute(50, 2_000, speed=20.0),
            minute(61, 4_000),
            minute(130, 8_000),
        ],
        [seen(5.2, 5.9), seen(61.1, 61.8, "controlled_risk")],
        window_minutes=60,
        closed_before=now,
        now=now,
        signals=[SignalReport(signal_code="P1", asserted_ms=1, valid_ms=1, changes=1)],
        **more,
    )


def test_a_single_occupancy_zone_comes_out_in_its_windows() -> None:
    """``m_unipersonal_sin_agregar``: ninguna marca más fina que la ventana (BR-LAZ-06)."""
    found = _single()
    assert [(p.at, p.measured_ms, p.state, p.observation) for p in found.presence] == [
        (0, 1_000, MinuteState.PENDING, None),
        (0, 2_000, MinuteState.UNOBSERVED, None),
        (60, 4_000, MinuteState.CONTROLLED, None),
        (120, 8_000, MinuteState.UNOBSERVED, None),
    ]
    assert found.stops == ()
    assert found.signals == ()
    assert found.bands == ()
    assert {o.at for o in found.observations} == {0, 60}
    assert all(o.started_at.minute == 0 and o.exposure_ms is None for o in found.observations)
    assert found.speed is not None
    assert found.speed.values == (15.0,)


def test_an_open_window_is_not_served_yet() -> None:
    """``m_ventana_abierta``: pedirla mientras crece daría por diferencia el minuto."""
    found = _single(now=at(179.9))
    assert found.totals.measured_ms == 7_000
    assert (found.totals.minutes_expected, found.elapsed_minutes) == (120, 120)
    assert {p.at for p in found.presence} == {0, 60}


def test_a_window_belongs_to_the_day_in_which_it_starts() -> None:
    """Ventana de 480 minutos: en Bogotá empieza a las 03:00, 11:00 y 19:00 locales."""
    found = report(
        [minute(100, 1_000), minute(200, 2_000), minute(1_500, 4_000), minute(1_700, 8_000)],
        window_minutes=480,
        closed_before=AFTER,
    )
    assert [(p.at, p.measured_ms) for p in found.presence] == [(180, 2_000), (1_140, 4_000)]
    assert found.totals.minutes_expected == 3 * 480


# --- Lo que sale del catálogo --------------------------------------------------------------------


SPEED_SOURCE: Final = {"reader": "entrada", "channel": 0}


def _catalog() -> dict[str, Any]:
    return {
        "signals": [
            {"code": "AUX-1", "role": "auxiliary", "source": {"channel": 5}},
            {
                "code": "RUN",
                "role": "energy",
                "source": SPEED_SOURCE,
                "analog_threshold": {"asserted_above": 100.0, "unit": "m_per_min"},
            },
            {"code": "ARRANQUE", "role": "start_command", "source": {"channel": 6}},
            {"code": "GUARDA-1", "role": "guard", "description_es": "Resguardo sintético"},
        ],
        "standards": [{"declared_text": "Nadie dentro con la máquina en marcha."}],
        "process_context": {
            "variables": [
                {"code": "METROS", "kind": "analog", "source": {"reader": "entrada", "channel": 1}},
                {
                    "code": "VEL",
                    "kind": "analog",
                    "unit": "m_per_min",
                    "source": SPEED_SOURCE,
                    "scale": {"at_20_ma": 500.0},
                },
            ]
        },
    }


def test_the_speed_is_the_variable_that_reads_the_energy_source() -> None:
    """``m_primera_variable``: la primera variable analógica son los metros, no la velocidad."""
    declared = _from_catalog(_catalog())
    assert declared.machine == Machine(100.0, "m_per_min", SpeedVariable("VEL", "m_per_min", 500.0))
    assert declared.energy == ("RUN",)
    assert [signal.signal_code for signal in declared.signals] == ["GUARDA-1", "AUX-1"]
    assert declared.standard_es == "Nadie dentro con la máquina en marcha."


def test_a_zone_without_an_analog_reading_has_no_speed() -> None:
    payload = _catalog()
    del payload["signals"][1]["analog_threshold"]
    declared = _from_catalog(payload)
    assert declared.machine == Machine(None, None, None)
    assert declared.speed_code is None
    assert _from_catalog({}).machine is None


def test_the_bands_follow_the_schedule_in_force_at_the_end_of_the_day() -> None:
    first, second = (time(6),), (time(7),)
    versions = [(at(100), first), (at(1_440), second)]
    assert band_starts_at(versions, at(1_440)) == first
    assert band_starts_at(versions, at(1_441)) == second
    assert band_starts_at(versions, at(-10_000)) == first
    assert band_starts_at([], at(0)) == (time(0), time(6), time(12), time(18))
