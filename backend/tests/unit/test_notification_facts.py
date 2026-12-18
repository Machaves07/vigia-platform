"""El hecho de un aviso, sin base: su hora, su ventana y lo que no se dice (entrega 7, 7A)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from vigia_platform.notifications.facts import ARRIVALS, Place, fact_of
from vigia_platform.notifications.observations import Observation

CREATED = datetime(2026, 3, 2, 14, 41, 7, tzinfo=UTC)
PLANT = Place(
    zone_id=uuid.uuid4(), name="Zona de prueba", timezone="America/Bogota", window_minutes=None
)
SINGLE = Place(
    zone_id=uuid.uuid4(), name="Zona de prueba", timezone="America/Bogota", window_minutes=60
)


def _observation(started_at: datetime, window: int | None = None) -> Observation:
    return Observation(
        finding_state_id=uuid.uuid4(),
        subject_kind="finding",
        subject_id=uuid.uuid4(),
        zone_id=uuid.uuid4(),
        lifecycle_state="received",
        day=started_at.date(),
        started_at=started_at,
        window_minutes=window,
        situation_es="Persona dentro con la máquina en marcha",
    )


def test_an_arrival_tells_when_it_happened_in_the_day_of_the_plant() -> None:
    # 03:10 en UTC del día 2 son las 22:10 del día 1 en la planta.
    fact = fact_of(
        "finding_received",
        {},
        CREATED,
        PLANT,
        _observation(datetime(2026, 3, 2, 3, 10, tzinfo=UTC)),
    )
    assert fact.at == datetime(2026, 3, 2, 3, 10, tzinfo=UTC)
    assert fact.day == date(2026, 3, 1)
    assert fact.received_at == CREATED


@pytest.mark.parametrize("event_name", sorted(ARRIVALS))
def test_m_aproxima_an_arrival_that_cannot_be_opened_has_no_time(event_name: str) -> None:
    fact = fact_of(event_name, {}, CREATED, PLANT, None)
    assert (fact.at, fact.day, fact.window_minutes) == (None, None, None)


@pytest.mark.parametrize("event_name", sorted(ARRIVALS))
def test_m_llegada_exacta_the_arrival_of_the_notice_does_not_give_the_time_away(
    event_name: str,
) -> None:
    """La zona es unipersonal hoy, o no se sabe nada de ella: nunca los segundos."""
    assert fact_of(event_name, {}, CREATED, SINGLE, None).received_at == CREATED.replace(
        minute=0, second=0
    )
    assert fact_of(event_name, {}, CREATED, None, None).received_at == CREATED.replace(
        hour=8, minute=0, second=0
    )


def test_what_is_done_in_a_single_occupancy_zone_tells_its_window_too() -> None:
    fact = fact_of(
        "finding_confirmed",
        {},
        CREATED,
        PLANT,
        _observation(datetime(2026, 3, 2, 14, 0, tzinfo=UTC), window=60),
    )
    assert fact.at == CREATED.replace(minute=0, second=0)
    assert fact.window_minutes == 60


def test_m_fin_exclusivo_an_overdue_action_is_told_by_its_last_day() -> None:
    """``due_at`` es la medianoche que sigue al último día: 05:00 UTC del 2 es el final del 1."""
    payload = {"due_at": "2026-03-02T05:00:00.000Z"}
    fact = fact_of("finding_overdue", payload, CREATED, PLANT, None)
    assert (fact.day, fact.at) == (date(2026, 3, 1), None)
    without = fact_of("finding_overdue", {"due_at": "mañana"}, CREATED, PLANT, None)
    assert (without.day, without.at) == (date(2026, 3, 2), CREATED)


def test_m_fecha_sin_zona_a_deadline_without_timezone_is_read_as_unknown() -> None:
    """Un plazo sin zona horaria no hace fallar la lectura: se dice como uno ilegible."""
    naive = fact_of("finding_overdue", {"due_at": "2026-03-05T12:00:00"}, CREATED, PLANT, None)
    unreadable = fact_of("finding_overdue", {"due_at": "mañana"}, CREATED, PLANT, None)
    assert (naive.day, naive.at) == (unreadable.day, unreadable.at)


def test_a_notice_of_the_organization_has_no_zone_and_keeps_its_time() -> None:
    fact = fact_of("concession_granted", {}, CREATED, None, None)
    assert (fact.zone_label, fact.timezone, fact.day, fact.at) == (None, None, None, CREATED)


def test_the_monthly_package_tells_its_month() -> None:
    payload = {"period": "2026-02"}
    assert fact_of("monthly_package_available", payload, CREATED, PLANT, None).period == "2026-02"
    assert fact_of("monthly_package_available", {"period": 2}, CREATED, PLANT, None).period is None


@pytest.mark.parametrize(
    ("event_name", "payload", "expected"),
    [
        ("gate_state_changed", {"status": "revoked"}, "revoked"),
        # Retirar un uso que se aprobó sin acuerdo es una retirada, no otra aprobación.
        (
            "gate_state_changed",
            {"status": "revoked", "usage_basis": "without_agreement"},
            "revoked",
        ),
        (
            "gate_state_changed",
            {"status": "approved", "usage_basis": "without_agreement"},
            "without_agreement",
        ),
        ("gate_state_changed", {"status": "approved", "usage_basis": None}, None),
        ("gate_state_changed", {"status": "approved"}, None),
        ("zone_activated", {"agreement_id": None, "approval_id": "a"}, "without_agreement"),
        ("zone_activated", {"agreement_id": "a", "approval_id": None}, None),
        # Los avisos de antes de A-144 siempre traían el acuerdo.
        ("zone_activated", {"agreement_id": "a"}, None),
        ("finding_received", {"status": "revoked"}, None),
    ],
)
def test_m_retirada_confundida_the_notice_tells_a_withdrawal_from_a_usage_without_agreement(
    event_name: str, payload: dict[str, object], expected: str | None
) -> None:
    moment = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    assert fact_of(event_name, payload, moment, None, None).gate_change == expected
