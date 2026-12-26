"""El ensayo con una sola regla en Métricas y en Proceso (A-152; A-154, E5 y E7).

Con los mismos insumos del mes (``MonthInputs``) y el mismo corte de la zona
(``zone_indicators.trial_cuts``, la medianoche de ``counts_from`` en la hora de la planta, haya
llegado o no), Métricas (``measured.in_zone.period_figures``) y Proceso
(``fleet.application.indicators.row_in_zone``) dan la **misma** cifra que suma, el mismo ensayo
aparte (``trial_ms``), lo mismo observable y el mismo porcentaje: en un día entero del ensayo, en
el día del corte y en un rango que lo cruza. Solo datos sintéticos; reloj fijo.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

import pytest

from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span
from vigia_platform.accreditation.exposure.service import MonthInputs
from vigia_platform.accreditation.measured.in_zone import (
    InZoneFigures,
    ZoneInZone,
    combine,
    period_figures,
)
from vigia_platform.accreditation.measured.service import in_zone_month
from vigia_platform.fleet.application.indicators import InZone, row_in_zone
from vigia_platform.fleet.application.zone_indicators import series_month, trial_cuts
from vigia_platform.loop.calendar import month_bounds

TZ: Final = "America/Bogota"
ZONE_INFO: Final = ZoneInfo(TZ)
ZONE: Final = uuid.UUID(int=0x152)
PLANT: Final = uuid.UUID(int=0x153)
NOW: Final = datetime(2027, 1, 10, 12, tzinfo=UTC)
CUT_DAY: Final = date(2027, 1, 1)
_DAY = timedelta(days=1)


def _local(day: date, hour: int = 0, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE_INFO).astimezone(UTC)


def _episode(name: str, entered: datetime, seconds: int) -> EpisodeInput:
    last_seen = entered + timedelta(seconds=seconds)
    return EpisodeInput(
        episode_id=uuid.uuid5(ZONE, name),
        family="coexistence",
        tier="tier_1",
        started_at=entered,
        ended_at=last_seen + timedelta(seconds=2),
        last_seen_at=last_seen,
        classification_outcome="confirmed",
    )


def _month(period: str, episodes: list[EpisodeInput]) -> MonthInputs:
    start, end = month_bounds(TZ, period)
    return MonthInputs(
        zone_id=ZONE,
        plant_id=PLANT,
        timezone=TZ,
        period=period,
        start=start,
        end=end,
        now=NOW,
        not_computable_reason_es=None,
        episodes=tuple(episodes),
        observable=(Span(start, min(end, NOW)),),
        revoked=(),
        counts_from=None,
        counts_from_day=None,
        trial_subjects=frozenset(),
        losses=(),
        threshold_percent=80,
        single_occupancy=False,
        window_minutes=60,
    )


# Un caso el 31-12 por la tarde, otro que cruza la medianoche del corte y otro el 01-01.
MONTHS: Final = (
    _month(
        "2026-12",
        [
            _episode("tarde", _local(date(2026, 12, 31), 16, 13), 38),
            _episode("cruza", _local(CUT_DAY) - timedelta(seconds=20), 50),
        ],
    ),
    _month(
        "2027-01",
        [
            _episode("cruza", _local(CUT_DAY) - timedelta(seconds=20), 50),
            _episode("manana", _local(CUT_DAY, 9), 15),
        ],
    ),
)
CUT: Final = trial_cuts([(ZONE, CUT_DAY)], {ZONE: TZ})[ZONE]


def _metrics(start: datetime, end: datetime) -> InZoneFigures:
    zone = ZoneInZone(months=tuple(in_zone_month(m) for m in MONTHS), trial_before=CUT)
    days = []
    moment = start
    while moment < end:
        following = _local(moment.astimezone(ZONE_INFO).date() + _DAY)
        days.append(period_figures(zone, moment, following, NOW))
        moment = following
    return combine(days)


def _process(start: datetime, end: datetime) -> InZone:
    return row_in_zone(
        start,
        end,
        tuple(series_month(m) for m in MONTHS),
        now=NOW,
        closed_before=NOW,
        trial_before=CUT,
    )


@pytest.mark.parametrize(
    ("first", "last", "counted", "trial"),
    [
        # El 31-12 entero es del ensayo: no suma ni entra en lo observable, y sale aparte.
        (date(2026, 12, 31), date(2026, 12, 31), 0, 38_000 + 20_000),
        # El 01-01, desde el corte: lo de después de medianoche del que cruza y el de la mañana.
        (CUT_DAY, CUT_DAY, 30_000 + 15_000, 0),
        # Un rango que cruza el corte suma solo desde él (A-152, punto 3).
        (date(2026, 12, 30), date(2027, 1, 2), 30_000 + 15_000, 38_000 + 20_000),
    ],
)
def test_metrics_and_process_count_the_same_around_the_cut(
    first: date, last: date, counted: int, trial: int
) -> None:
    start, end = _local(first), _local(last + _DAY)
    metrics, process = _metrics(start, end), _process(start, end)
    assert (metrics.counted_ms, metrics.trial_ms) == (counted, trial)
    assert (process.counted_ms, process.trial_ms) == (counted, trial)
    assert metrics.observable_ms == process.observable_ms
    assert metrics.ratio == process.ratio
    assert metrics.controlled_ms == process.controlled_ms
