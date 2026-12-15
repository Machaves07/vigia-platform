"""Las definiciones del resumen de la exposición medida, una a una (A-139, entrega 3).

Cada definición tiene su ejemplo y la mutación con nombre que lo pone en rojo (``m_…``). Los
valores esperados van escritos. Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.measured.compute import ObservationInput
from vigia_platform.accreditation.measured.repository import SignalTotal
from vigia_platform.accreditation.measured.service import SignalDeclaration, _signal_summaries
from vigia_platform.accreditation.measured.summary import (
    PeriodSummary,
    PresenceInput,
    SlotInput,
    band_cuts,
    band_index,
    period_summary,
)

BOGOTA: Final = ZoneInfo("America/Bogota")
DAY: Final = date(2026, 3, 10)
START: Final = datetime(2026, 3, 10, 5, tzinfo=UTC)
"""Las 00:00 de ``DAY`` en Bogotá."""
LONG_AGO: Final = START - timedelta(days=90)
AFTER: Final = START + timedelta(days=2)
SHIFTS: Final = band_cuts((time(6), time(14), time(22)))


def at(minute: float) -> datetime:
    return START + timedelta(minutes=minute)


def slot(offset: int, *, running: int = 60_000, unexpected: int = 0, **more: Any) -> SlotInput:
    moment = at(offset)
    local = moment.astimezone(BOGOTA)
    return SlotInput(
        day=local.date(),
        hour=local.hour,
        band=band_index(local.hour * 60 + local.minute, more.pop("cuts", SHIFTS)),
        received=1,
        running_ms=running,
        stopped_presence_ms=0,
        unexpected=unexpected,
        last=moment,
    )


def seen(start: float, end: float, outcome: str | None = None) -> ObservationInput:
    return ObservationInput(
        finding_state_id=uuid.UUID(int=int(start * 100) + 1),
        started_at=at(start),
        ended_at=at(end),
        condition_ms=1_000,
        standard_id=uuid.UUID(int=7),
        standard_version=1,
        lifecycle_state="received",
        outcome=outcome,
    )


def summary(
    slots: list[SlotInput],
    presence: Sequence[tuple[float, int]] = (),
    observations: Sequence[ObservationInput] = (),
    **more: Any,
) -> PeriodSummary:
    defaults: dict[str, Any] = {
        "days": (DAY, DAY + timedelta(days=1)),
        "zone": BOGOTA,
        "now": AFTER,
        "created_at": LONG_AGO,
        "slots": slots,
        "presence": [PresenceInput(at(offset), ms) for offset, ms in presence],
        "observations": list(observations),
        "cuts": SHIFTS,
    }
    return period_summary(**(defaults | more))


def test_the_expected_minutes_count_those_that_arrived_out_of_time() -> None:
    """``m_esperados_sin_los_de_fuera``: un minuto llegado antes de crear la zona también se
    espera; sin él, habría más recibidos que esperados."""
    found = summary([slot(10, unexpected=1)], created_at=at(600))
    first = found.days[0].totals
    assert (first.minutes_expected, first.minutes_received) == (1_440 - 600 + 1, 1)


def test_a_day_that_has_not_begun_has_nothing_elapsed_nor_expected() -> None:
    """``m_transcurrido``: el día de mañana no ha empezado."""
    found = summary([], now=at(120))
    assert [day.elapsed_minutes for day in found.days] == [118, 0]
    assert [day.totals.minutes_expected for day in found.days] == [118, 0]


def test_the_night_band_crosses_midnight() -> None:
    """``m_franja_sin_medianoche``: las 02:00 son de la franja de 22:00 a 06:00, no de otra."""
    assert band_index(2 * 60, SHIFTS) == 2
    assert band_index(23 * 60, SHIFTS) == 2
    assert band_index(6 * 60, SHIFTS) == 0
    found = summary([slot(120), slot(23 * 60)])
    assert found.bands is not None
    assert [(f"{b.start:%H:%M}", f"{b.end:%H:%M}") for b in found.bands] == [
        ("06:00", "14:00"),
        ("14:00", "22:00"),
        ("22:00", "06:00"),
    ]
    assert [band.totals.minutes_received for band in found.bands] == [0, 0, 2]


def test_without_a_schedule_there_is_one_band_of_the_whole_day() -> None:
    assert band_cuts(()) == (0,)
    assert band_index(0, (0,)) == band_index(1_439, (0,)) == 0


def test_an_observation_counts_in_the_band_where_it_starts() -> None:
    """``m_observacion_por_su_inicio``: empezó a las 21:59 y acabó a las 22:30: es de la tarde."""
    found = summary([], observations=[seen(21 * 60 + 59, 22 * 60 + 30)])
    assert found.bands is not None
    assert [band.counts.pending for band in found.bands] == [0, 1, 0]


def test_each_minute_counts_with_its_observation() -> None:
    """``m_dueno_del_minuto``: el minuto de una falsa alarma no suma en la exposición."""
    found = summary(
        [slot(600), slot(700)],
        presence=[(600, 10_000), (700, 4_000)],
        observations=[seen(600.2, 600.8, "false_positive")],
    )
    totals = found.days[0].totals
    assert (totals.false_alarm_ms, totals.unobserved_ms, totals.exposure_ms) == (
        10_000,
        4_000,
        4_000,
    )
    assert found.days[0].counts.false_alarm == 1
    assert found.days[0].counts.registered == 1


def test_a_minute_is_of_its_local_day() -> None:
    """``m_dia_local``: las 23:30 de Bogotá ya son el día siguiente en UTC, pero son de ``DAY``."""
    found = summary([slot(23 * 60 + 30)], presence=[(23 * 60 + 30, 5_000)])
    assert [day.totals.exposure_ms for day in found.days] == [5_000, 0]
    assert found.hours is not None
    assert [(hour.hour, hour.totals.exposure_ms) for hour in found.hours] == [(23, 5_000)]


def test_without_running_there_is_no_ratio() -> None:
    """``m_sin_marcha_cero``: sin marcha no hay porcentaje, nunca 0 %."""
    found = summary([slot(10, running=0)])
    assert found.days[0].totals.exposure_ratio is None
    assert found.days[1].totals.exposure_ratio is None


def test_the_days_with_data_are_counted_apart_from_those_expected() -> None:
    """``m_dias_con_dato``: el segundo día se esperaba y no llegó nada."""
    found = summary([slot(10)])
    assert (found.days_expected, found.days_with_data) == (2, 1)


def _declared(role: str) -> list[SignalDeclaration]:
    return [SignalDeclaration("S-1", role, "Señal sintética")]


def test_a_signal_that_marked_the_same_all_the_time_did_not_change() -> None:
    """``m_senal_quieta``: sin cambios y siempre en lo mismo con lectura; con lectura a medias
    que cambia de valor, sí cambió aunque no conste ningún cambio."""
    still = _signal_summaries(_declared("guard"), [SignalTotal("S-1", 0, 0, 3_600_000, False)])
    assert [(each.unchanged, each.opened_running) for each in still] == [(True, False)]
    moved = _signal_summaries(_declared("guard"), [SignalTotal("S-1", 0, 5, 3_600_000, False)])
    assert [each.unchanged for each in moved] == [False]
    unread = _signal_summaries(_declared("guard"), [SignalTotal("S-1", 0, 0, 0, False)])
    assert unread == ()


def test_only_a_guard_opens_with_the_machine_running() -> None:
    """``m_abierta_en_marcha``: lo dice la de resguardo, nunca una auxiliar."""
    total = [SignalTotal("S-1", 4, 1_000, 3_600_000, True)]
    assert [each.opened_running for each in _signal_summaries(_declared("guard"), total)] == [True]
    assert [each.opened_running for each in _signal_summaries(_declared("auxiliary"), total)] == [
        False
    ]
