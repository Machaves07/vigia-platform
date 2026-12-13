"""Propiedades de la exposición medida (A-139).

Para días generados (minutos con huecos, marcha parcial y presencia; episodios de cualquier estado
que se solapan, cruzan la medianoche o no tocan ningún minuto), con o sin ventana unipersonal:

- ``p_desglose_suma``: confirmada + por revisar + riesgo controlado + sin observación es la
  exposición, y con falsas alarmas y autorizadas, todo lo medido;
- ``p_conserva_lo_medido``: lo medido es la suma de ``presence_running_ms`` de los minutos del día,
  sea cual sea el reparto entre observaciones;
- ``p_horas_suman_el_dia`` y ``p_franjas_suman_el_dia``;
- ``p_sin_marcha_no_hay_exposicion``: un minuto parado no añade nada, y sin marcha no hay
  porcentaje; con ella, entre 0 y 1;
- ``p_falsa_alarma_y_autorizada_fuera``: clasificar una observación así baja la exposición en lo
  que medía, y ninguna otra cifra de lo medido cambia;
- ``p_puntos_y_momentos``: los puntos, los momentos y las observaciones suman lo mismo;
- ``p_unipersonal``: ninguna marca más fina que la ventana.

Solo datos generados; sin semillas ni ``max_examples`` propios (perfiles de ``conftest``).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.accreditation.measured.compute import (
    DayReport,
    MinuteInput,
    MinuteState,
    ObservationInput,
    Totals,
    day_report,
    node_totals,
)

BOGOTA: Final = ZoneInfo("America/Bogota")
DAY: Final = date(2026, 3, 10)
START: Final = datetime(2026, 3, 10, 5, tzinfo=UTC)
OUTCOMES: Final = (
    None,
    "confirmed",
    "false_positive",
    "authorized_operation",
    "controlled_risk",
)
EXCLUDED: Final = {MinuteState.FALSE_ALARM, MinuteState.AUTHORIZED}


@st.composite
def _minute(draw: st.DrawFn) -> MinuteInput:
    offset = draw(st.integers(0, 1_439))
    running = draw(st.sampled_from((0, 1, 30_000, 60_000)))
    inside = draw(st.integers(0, 60_000))
    return MinuteInput(
        minute=START + timedelta(minutes=offset),
        running_ms=running,
        presence_ms=inside,
        presence_running_ms=draw(st.integers(0, min(running, inside))),
        entries=draw(st.integers(0, 3)),
        stopped_ms=60_000 - running,
    )


@st.composite
def _observation(draw: st.DrawFn) -> ObservationInput:
    seconds = draw(st.integers(-600, 86_400 + 600))
    start = START + timedelta(seconds=seconds)
    return ObservationInput(
        finding_state_id=draw(st.uuids(version=4)),
        started_at=start,
        ended_at=start + timedelta(seconds=draw(st.integers(0, 900))),
        condition_ms=draw(st.integers(0, 60_000)),
        standard_id=uuid.UUID(int=7),
        standard_version=1,
        lifecycle_state="received",
        outcome=draw(st.sampled_from(OUTCOMES)),
    )


_MINUTES: Final = st.lists(_minute(), max_size=60, unique_by=lambda row: row.minute)
_OBSERVATIONS: Final = st.lists(_observation(), max_size=20)
_WINDOWS: Final = st.one_of(st.none(), st.integers(15, 480))


def _report(
    minutes: list[MinuteInput], observations: list[ObservationInput], window: int | None = None
) -> DayReport:
    later = START + timedelta(days=3)
    return day_report(
        day=DAY,
        zone=BOGOTA,
        now=later,
        created_at=START - timedelta(days=30),
        minutes=minutes,
        observations=observations,
        band_starts=(time(6), time(14), time(22)),
        window_minutes=window,
        closed_before=later,
    )


def _sum(items: Any) -> Totals:
    return sum(items, Totals())


@given(_MINUTES, _OBSERVATIONS, _WINDOWS)
def test_p_desglose_suma(
    minutes: list[MinuteInput], observations: list[ObservationInput], window: int | None
) -> None:
    totals = _report(minutes, observations, window).totals
    parts = (totals.confirmed_ms, totals.pending_ms, totals.controlled_ms, totals.unobserved_ms)
    assert all(part >= 0 for part in parts)
    assert sum(parts) == totals.exposure_ms
    assert totals.exposure_ms + totals.false_alarm_ms + totals.authorized_ms == totals.measured_ms


@given(_MINUTES, _OBSERVATIONS)
def test_p_conserva_lo_medido(
    minutes: list[MinuteInput], observations: list[ObservationInput]
) -> None:
    totals = _report(minutes, observations).totals
    assert totals.measured_ms == sum(row.presence_running_ms for row in minutes)
    assert totals.running_ms == sum(row.running_ms for row in minutes)
    assert totals.minutes_received == len(minutes)


@given(_MINUTES, _OBSERVATIONS, _WINDOWS)
def test_p_horas_y_franjas_suman_el_dia(
    minutes: list[MinuteInput], observations: list[ObservationInput], window: int | None
) -> None:
    found = _report(minutes, observations, window)
    assert _sum(hour.totals for hour in found.hours) == found.totals
    if window is None:
        assert sum(band.exposure_ms for band in found.bands) == found.totals.exposure_ms
        assert [band.span[0] for band in found.bands][1:] == [b.span[1] for b in found.bands][:-1]


@given(_MINUTES, _OBSERVATIONS)
def test_p_sin_marcha_no_hay_exposicion(
    minutes: list[MinuteInput], observations: list[ObservationInput]
) -> None:
    found = _report(minutes, observations)
    stopped = {
        (row.minute - START) // timedelta(minutes=1) for row in minutes if not row.running_ms
    }
    assert not stopped & {point.at for point in found.presence}
    share = found.totals.exposure_ratio
    if found.totals.running_ms == 0:
        assert share is None
    else:
        assert share is not None
        assert 0.0 <= share <= 1.0


@given(_MINUTES, _OBSERVATIONS, st.sampled_from(("false_positive", "authorized_operation")))
def test_p_falsa_alarma_y_autorizada_fuera(
    minutes: list[MinuteInput], observations: list[ObservationInput], outcome: str
) -> None:
    """Clasificar así **todas** las observaciones deja en la exposición solo lo que nadie
    registró, y lo medido no cambia."""
    before = _report(minutes, observations).totals
    after = _report(minutes, [replace(each, outcome=outcome) for each in observations]).totals
    assert after.measured_ms == before.measured_ms
    assert after.exposure_ms == after.unobserved_ms == before.unobserved_ms
    assert after.exposure_ms <= before.exposure_ms


@given(_MINUTES, _OBSERVATIONS, _WINDOWS)
def test_p_puntos_y_momentos_suman_lo_mismo(
    minutes: list[MinuteInput], observations: list[ObservationInput], window: int | None
) -> None:
    found = _report(minutes, observations, window)
    assert sum(point.measured_ms for point in found.presence) == found.totals.measured_ms
    assert sum(moment.measured_ms for moment in found.moments) == found.totals.measured_ms
    assert found.exposure_moments == sum(m.state not in EXCLUDED for m in found.moments)
    if window is None:
        own = {
            index: sum(p.measured_ms for p in found.presence if p.observation == index)
            for index in range(len(found.observations))
        }
        assert [o.exposure_ms for o in found.observations] == list(own.values())
        for point in found.presence:
            if point.observation is not None:
                assert found.observations[point.observation].state is point.state


@given(_MINUTES, _OBSERVATIONS, st.integers(15, 480))
def test_p_unipersonal_nada_mas_fino_que_la_ventana(
    minutes: list[MinuteInput], observations: list[ObservationInput], window: int
) -> None:
    found = _report(minutes, observations, window)
    width = timedelta(minutes=window)
    grid = datetime(1970, 1, 1, tzinfo=UTC)
    offsets = [p.at for p in found.presence] + [o.at for o in found.observations]
    for offset in offsets:
        assert (START + timedelta(minutes=offset) - grid) % width == timedelta(0)
    for observation in found.observations:
        assert (observation.started_at - grid) % width == timedelta(0)
        assert (observation.ended_at - grid) % width == timedelta(0)
        assert observation.exposure_ms is None
    assert not found.stops
    assert all(point.observation is None for point in found.presence)


@given(st.lists(st.tuples(_MINUTES, _OBSERVATIONS), min_size=1, max_size=3))
def test_p_el_nodo_suma_sus_zonas_sin_pasar_de_uno(
    zones: list[tuple[list[MinuteInput], list[ObservationInput]]],
) -> None:
    reports = [_report(minutes, observations) for minutes, observations in zones]
    node = node_totals([(found.totals, found.counts) for found in reports])
    assert node.totals.exposure_ms == sum(found.totals.exposure_ms for found in reports)
    assert node.totals.running_ms == max(found.totals.running_ms for found in reports)
    if node.exposure_ratio is None:
        assert node.totals.running_ms == 0
    else:
        assert 0.0 <= node.exposure_ratio <= 1.0
        # «Hasta»: nunca menos que el porcentaje de la zona de mayor marcha.
        longest = max(reports, key=lambda found: found.totals.running_ms).totals.exposure_ratio
        assert longest is not None
        assert node.exposure_ratio >= longest - 1e-12
