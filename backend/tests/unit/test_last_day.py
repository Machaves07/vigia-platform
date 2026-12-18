"""El día en que vence un plazo se calcula en un solo sitio (``loop.calendar.last_day``).

``business_deadline`` da el fin exclusivo, la medianoche siguiente: quien diga esa fecha dice un
día de más. «Soluciones en curso» tenía su propia cuenta y lo decía.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.loop.calendar import (
    BusinessCalendar,
    add_business_days,
    business_deadline,
    last_day,
    local_date,
)

SOURCE = Path(__file__).resolve().parents[2] / "src" / "vigia_platform"
START = datetime(2026, 1, 1, tzinfo=UTC)
ZONES = ("America/Bogota", "UTC", "America/New_York", "America/St_Johns", "Pacific/Kiritimati")
OWN_COUNT = re.compile(r"\bdue_at\.astimezone|due_at\w* - timedelta\(microseconds")


@given(
    instant=st.integers(0, 1_000 * 24 * 60).map(lambda n: START + timedelta(minutes=n)),
    days=st.integers(1, 60),
    zone=st.sampled_from(ZONES),
)
def test_m_un_dia_de_mas_the_day_told_is_the_last_business_day(
    instant: datetime, days: int, zone: str
) -> None:
    calendar = BusinessCalendar.default()
    deadline = business_deadline(instant, days, calendar, zone)
    told = last_day(deadline, zone)
    assert told == add_business_days(local_date(instant, zone), days, calendar)
    # Dentro del plazo todavía es ese día; un instante después, ya no.
    assert local_date(deadline, zone) == told + timedelta(days=1)


@pytest.mark.parametrize(
    ("deadline", "zone"),
    [
        ("2027-01-08T05:00:00+00:00", "America/Bogota"),
        ("2027-01-08T00:00:00+00:00", "UTC"),
        ("2027-01-07T10:00:00+00:00", "Pacific/Kiritimati"),
    ],
)
def test_the_seventh_is_told_as_the_seventh(deadline: str, zone: str) -> None:
    assert last_day(datetime.fromisoformat(deadline), zone) == date(2027, 1, 7)


def test_m_cuenta_propia_nobody_else_turns_a_deadline_into_a_day() -> None:
    own = [
        str(path.relative_to(SOURCE))
        for path in sorted(SOURCE.rglob("*.py"))
        if OWN_COUNT.search(path.read_text(encoding="utf-8"))
    ]
    assert own == []
