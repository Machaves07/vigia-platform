"""El contrato de Métricas con la serie (A-154, E5): la ruta pinta lo que calcula el dominio.

La exposición del día (``in_zone``) y la cifra de cada observación son el tiempo en zona; lo
visto en marcha sale aparte, en ``seen_running_ms`` y en el ``exposure_ms`` de A-139. Se comparan
campos del JSON, nunca textos. Solo datos sintéticos.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.adapters.http import measured_routes
from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span
from vigia_platform.accreditation.exposure.service import MonthInputs
from vigia_platform.accreditation.measured.compute import MinuteInput, ObservationInput, day_report
from vigia_platform.accreditation.measured.in_zone import ZoneInZone
from vigia_platform.accreditation.measured.service import in_zone_month
from vigia_platform.loop.calendar import month_bounds

TZ = "America/Bogota"
ZONE_INFO = ZoneInfo(TZ)
DAY = date(2026, 11, 10)
NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
EPISODE = uuid.UUID(int=0xA154)


def _day(*, trial: bool = False) -> dict[str, Any]:
    entered = datetime.combine(DAY, time(16, 13, 5), tzinfo=ZONE_INFO).astimezone(UTC)
    last_seen = entered + timedelta(milliseconds=38_200)
    episode = EpisodeInput(
        episode_id=EPISODE,
        family="coexistence",
        tier="tier_1",
        started_at=entered,
        ended_at=last_seen + timedelta(seconds=30),
        last_seen_at=last_seen,
        classification_outcome="confirmed",
    )
    start, end = month_bounds(TZ, "2026-11")
    month = MonthInputs(
        zone_id=uuid.UUID(int=1),
        plant_id=uuid.UUID(int=2),
        timezone=TZ,
        period="2026-11",
        start=start,
        end=end,
        now=NOW,
        not_computable_reason_es=None,
        episodes=(episode,),
        observable=(Span(start, end),),
        revoked=(),
        counts_from=None,
        counts_from_day=None,
        trial_subjects=frozenset(),
        losses=(),
        threshold_percent=80,
        single_occupancy=False,
        window_minutes=60,
    )
    minute = entered.replace(second=0, microsecond=0)
    report = day_report(
        day=DAY,
        zone=ZONE_INFO,
        now=NOW,
        created_at=start - timedelta(days=30),
        minutes=[
            MinuteInput(
                minute=minute, running_ms=60_000, presence_ms=26_900, presence_running_ms=26_900
            )
        ],
        observations=[
            ObservationInput(
                finding_state_id=uuid.UUID(int=3),
                started_at=entered,
                ended_at=episode.ended_at,
                condition_ms=19_900,
                standard_id=uuid.UUID(int=4),
                standard_version=1,
                lifecycle_state="received",
                outcome="confirmed",
                episode_id=EPISODE,
                family="coexistence",
                tier="tier_1",
                closing_wait_ms=30_000,
                trial=trial,
            )
        ],
        in_zone=ZoneInZone(months=(in_zone_month(month),)),
    )
    out = measured_routes._day(report)
    loaded: dict[str, Any] = json.loads(out.model_dump_json(by_alias=True))
    return loaded


def test_the_day_says_the_time_in_zone_as_exposure_and_the_seen_running_apart() -> None:
    day = _day()
    in_zone = day["in_zone"]
    assert {
        key: in_zone[key]
        for key in (
            "status",
            "in_progress",
            "confirmed_ms",
            "pending_ms",
            "controlled_ms",
            "counted_ms",
        )
    } == {
        "status": "computed",
        "in_progress": False,
        "confirmed_ms": 38_200,
        "pending_ms": 0,
        "controlled_ms": 0,
        "counted_ms": 38_200,
    }
    assert in_zone["observable_ms"] == 24 * 3_600_000
    assert in_zone["ratio"] == 38_200 / (24 * 3_600_000)
    assert [hour["hour"] for hour in in_zone["hours"]] == [16]
    assert sum(band["counted_ms"] for band in in_zone["bands"]) == 38_200
    assert in_zone["windows"] == []
    # Lo visto en marcha, aparte y con su nombre.
    assert day["totals"]["seen_running_ms"] == 26_900
    assert day["totals"]["exposure_ms"] == 26_900


def test_the_observation_says_its_time_in_zone_not_what_was_seen_running() -> None:
    (observation,) = _day()["observations"]
    assert (observation["time_in_zone_ms"], observation["counted_ms"]) == (38_200, 38_200)
    assert (observation["controlled_ms"], observation["counted_status"]) == (0, "counts")
    assert (observation["uncovered_ms"], observation["shared_ms"]) == (0, 0)
    assert observation["time_in_zone_approximate"] is False
    assert observation["exposure_ms"] == 26_900


def test_a_trial_observation_keeps_its_time_in_zone_and_adds_nothing() -> None:
    """A-152 (revisión del PR 443, B1): la marca del ensayo de la lectura llega a la cifra de la
    observación: conserva su tiempo en zona y no aporta nada, ni en lo que suma ni en lo
    controlado."""
    (observation,) = _day(trial=True)["observations"]
    assert observation["counted_status"] == "trial"
    assert (observation["counted_ms"], observation["controlled_ms"]) == (0, 0)
    assert observation["time_in_zone_ms"] == 38_200
