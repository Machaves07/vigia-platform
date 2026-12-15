"""Propiedades del resumen de la exposición medida (A-139, entrega 3).

Para días generados (minutos con huecos, marcha parcial y presencia, a ambos lados de dos
medianoches; episodios de cualquier estado; la zona creada en cualquier momento y «ahora» en
cualquier punto de los días), el resumen sumado como lo suma la base (``_as_the_database``):

- ``p_resumen_igual_al_dia``: cada día tiene los mismos minutos esperados y recibidos, el mismo
  tiempo en marcha, la misma exposición con su desglose, las mismas observaciones por estado y el
  mismo transcurrido que ``day_report`` de los mismos minutos;
- ``p_horas_iguales_al_dia``: cada hora del periodo es la suma de esa hora en los días;
- ``p_franjas_suman_el_periodo``: las franjas suman lo recibido y la exposición del periodo, y sus
  observaciones son las del periodo; sus bordes se encadenan y la última cruza la medianoche si el
  primer corte no es 00:00;
- ``p_sin_marcha_no_hay_porcentaje``.

Solo datos generados; sin semillas ni ``max_examples`` propios (perfiles de ``conftest``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.accreditation.measured.compute import (
    MINUTE,
    RECEIVE_GRACE,
    Counts,
    DayReport,
    MinuteInput,
    ObservationInput,
    Totals,
    day_report,
)
from vigia_platform.accreditation.measured.summary import (
    PeriodSummary,
    PresenceInput,
    SlotInput,
    band_cuts,
    band_index,
    period_summary,
)

BOGOTA: Final = ZoneInfo("America/Bogota")
DAYS: Final = (date(2026, 3, 10), date(2026, 3, 11))
START: Final = datetime(2026, 3, 10, 5, tzinfo=UTC)
"""Las 00:00 del primer día en Bogotá."""
OUTCOMES: Final = (None, "confirmed", "false_positive", "authorized_operation", "controlled_risk")
CUTS: Final = st.lists(st.sampled_from((0, 360, 390, 840, 1320, 1439)), max_size=4).map(
    lambda found: band_cuts(time(cut // 60, cut % 60) for cut in found)
)


@st.composite
def _minute(draw: st.DrawFn) -> MinuteInput:
    offset = draw(st.integers(-30, 2 * 1_440 + 30))
    running = draw(st.sampled_from((0, 1, 30_000, 60_000)))
    inside = draw(st.integers(0, 60_000))
    return MinuteInput(
        minute=START + timedelta(minutes=offset),
        running_ms=running,
        presence_ms=inside,
        presence_running_ms=draw(st.integers(0, min(running, inside))),
        entries=draw(st.integers(0, 3)),
    )


@st.composite
def _observation(draw: st.DrawFn) -> ObservationInput:
    start = START + timedelta(seconds=draw(st.integers(-600, 2 * 86_400 + 600)))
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


_MINUTES: Final = st.lists(_minute(), max_size=80, unique_by=lambda row: row.minute)
_OBSERVATIONS: Final = st.lists(_observation(), max_size=20)
_MOMENTS: Final = st.integers(-1_440, 3 * 1_440).map(lambda m: START + timedelta(minutes=m))


def _as_the_database(
    minutes: list[MinuteInput], created_at: datetime, now: datetime, cuts: tuple[int, ...]
) -> tuple[list[SlotInput], list[PresenceInput]]:
    """Lo que devuelve ``_SLOTS``: por día, hora y franja locales, con los minutos con presencia."""
    late = now - RECEIVE_GRACE - MINUTE
    slots = []
    for row in minutes:
        local = row.minute.astimezone(BOGOTA)
        slots.append(
            SlotInput(
                day=local.date(),
                hour=local.hour,
                band=band_index(local.hour * 60 + local.minute, cuts),
                received=1,
                running_ms=row.running_ms,
                stopped_presence_ms=row.presence_ms - row.presence_running_ms,
                unexpected=int(row.minute < created_at or row.minute > late),
                last=row.minute,
            )
        )
    presence = [
        PresenceInput(row.minute, row.presence_running_ms)
        for row in minutes
        if row.presence_running_ms > 0
    ]
    return slots, presence


def _both(
    minutes: list[MinuteInput],
    observations: list[ObservationInput],
    created_at: datetime,
    now: datetime,
    cuts: tuple[int, ...],
) -> tuple[PeriodSummary, list[DayReport]]:
    slots, presence = _as_the_database(minutes, created_at, now, cuts)
    summary = period_summary(
        days=DAYS,
        zone=BOGOTA,
        now=now,
        created_at=created_at,
        slots=slots,
        presence=presence,
        observations=observations,
        cuts=cuts,
    )
    reports = [
        day_report(
            day=day,
            zone=BOGOTA,
            now=now,
            created_at=created_at,
            minutes=minutes,
            observations=observations,
        )
        for day in DAYS
    ]
    return summary, reports


@given(_MINUTES, _OBSERVATIONS, _MOMENTS, _MOMENTS, CUTS)
def test_p_resumen_igual_al_dia(
    minutes: list[MinuteInput],
    observations: list[ObservationInput],
    created_at: datetime,
    now: datetime,
    cuts: tuple[int, ...],
) -> None:
    summary, reports = _both(minutes, observations, created_at, now, cuts)
    for found, report in zip(summary.days, reports, strict=True):
        assert found.day == report.day
        assert found.minutes == report.minutes
        assert found.elapsed_minutes == report.elapsed_minutes
        assert found.totals == report.totals
        assert found.counts == report.counts
        assert found.totals.minutes_received <= found.totals.minutes_expected


@given(_MINUTES, _OBSERVATIONS, _MOMENTS, CUTS)
def test_p_horas_iguales_al_dia(
    minutes: list[MinuteInput],
    observations: list[ObservationInput],
    now: datetime,
    cuts: tuple[int, ...],
) -> None:
    summary, reports = _both(minutes, observations, START - timedelta(days=30), now, cuts)
    expected: dict[int, Totals] = {}
    for report in reports:
        for hour in report.hours:
            # El resumen no reparte los minutos esperados por hora.
            totals = Totals(
                **{
                    name: getattr(hour.totals, name)
                    for name in Totals.__dataclass_fields__
                    if name != "minutes_expected"
                }
            )
            expected[hour.hour] = expected.get(hour.hour, Totals()) + totals
    assert summary.hours is not None
    got = {hour.hour: hour.totals for hour in summary.hours}
    assert {hour: totals for hour, totals in got.items() if totals != Totals()} == {
        hour: totals for hour, totals in expected.items() if totals != Totals()
    }


@given(_MINUTES, _OBSERVATIONS, _MOMENTS, CUTS)
def test_p_franjas_suman_el_periodo(
    minutes: list[MinuteInput],
    observations: list[ObservationInput],
    now: datetime,
    cuts: tuple[int, ...],
) -> None:
    summary, _ = _both(minutes, observations, START - timedelta(days=30), now, cuts)
    assert summary.bands is not None
    bands = summary.bands
    assert len(bands) == len(cuts)
    total = sum((band.totals for band in bands), Totals())
    assert total.minutes_received == summary.totals.minutes_received
    assert total.running_ms == summary.totals.running_ms
    assert total.exposure_ms == summary.totals.exposure_ms
    assert total.measured_ms == summary.totals.measured_ms
    assert sum((band.counts for band in bands), Counts()) == summary.counts
    assert [band.end for band in bands][:-1] == [band.start for band in bands][1:]
    assert bands[-1].end == bands[0].start


@given(_MINUTES, _OBSERVATIONS, _MOMENTS, CUTS)
def test_p_sin_marcha_no_hay_porcentaje(
    minutes: list[MinuteInput],
    observations: list[ObservationInput],
    now: datetime,
    cuts: tuple[int, ...],
) -> None:
    summary, _ = _both(minutes, observations, START - timedelta(days=30), now, cuts)
    for day in summary.days:
        share = day.totals.exposure_ratio
        if day.totals.running_ms == 0:
            assert share is None
        else:
            assert share is not None
            assert 0.0 <= share <= 1.0
