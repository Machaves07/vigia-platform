"""Cuántos años se conserva una foto, con **reloj fijo** (R-3, A-148): ``photo_keeping`` sola.

La misma expresión SQL que usan el borrado, la lectura y el expediente, sobre PostgreSQL real y tres
tablas con solo las columnas que mira: así cada fecha es la que se escribe aquí, sin reloj de nadie.
La planta está en Bogotá (UTC-5): su medianoche son las 05:00 UTC.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import Iterator, Sequence
from typing import Any, Final

import asyncpg
import pytest

from tests.integration.conftest import PostgresEndpoint
from vigia_platform.fleet.adapters.postgres.photo_keeping import (
    CLOSED_STATE,
    OPEN_STATES,
    SHORT_STATES,
    UNANSWERED_STATES,
    KeepRule,
    keeping,
)
from vigia_platform.loop.domain.enums import FindingLifecycleState

pytestmark = pytest.mark.integration

_SCHEMA: Final = """
CREATE SCHEMA loop; CREATE SCHEMA identity; CREATE SCHEMA ledger;
CREATE TABLE photo (organization_id uuid, photo_id uuid, episode_id uuid, record_id uuid,
    received_at timestamptz);
CREATE TABLE loop.finding_state (organization_id uuid, finding_state_id uuid, plant_id uuid,
    subject_kind text, subject_id uuid, lifecycle_state text, last_record_id uuid);
CREATE TABLE identity.plant (organization_id uuid, plant_id uuid, timezone text);
CREATE TABLE ledger.ledger_record (organization_id uuid, record_id uuid, received_at timestamptz);
"""
ORGANIZATION: Final = uuid.uuid4()
RECEIVED: Final = "2026-12-17T15:30:00Z"
Case = tuple[str, str | None]
"""``(estado, recepción de su último registro)``."""


def _at(moment: str) -> dt.datetime:
    return dt.datetime.fromisoformat(moment)


@pytest.fixture(scope="module")
def dsn(postgres_endpoint: PostgresEndpoint) -> Iterator[str]:
    name = f"photo_keeping_{uuid.uuid4().hex[:8]}"

    async def admin(sql: str, target: str) -> None:
        connection = await asyncpg.connect(target, timeout=60)
        try:
            await connection.execute(sql)
        finally:
            await connection.close()

    target = postgres_endpoint.dsn.rsplit("/", 1)[0] + f"/{name}"
    asyncio.run(admin(f"CREATE DATABASE {name}", postgres_endpoint.dsn))
    asyncio.run(admin(_SCHEMA, target))
    yield target
    asyncio.run(admin(f"DROP DATABASE {name} WITH (FORCE)", postgres_endpoint.dsn))


def _keeping(
    dsn: str,
    cases: Sequence[Case],
    *,
    received: str = RECEIVED,
    now: str = "2026-12-18T12:00:00Z",
    timezone: str | None = "America/Bogota",
    kinds: Sequence[str] = ("finding", "detection"),
) -> Any:
    photo, episode, record, plant = (uuid.uuid4() for _ in range(4))

    async def scenario() -> Any:
        connection = await asyncpg.connect(dsn, timeout=60)
        try:
            await connection.execute(
                "INSERT INTO photo VALUES ($1, $2, $3, $4, $5)",
                *(ORGANIZATION, photo, episode, record, _at(received)),
            )
            if timezone is not None:
                await connection.execute(
                    "INSERT INTO identity.plant VALUES ($1, $2, $3)", ORGANIZATION, plant, timezone
                )
            for (state, changed), kind in zip(cases, kinds, strict=False):
                last = uuid.uuid4()
                await connection.execute(
                    "INSERT INTO loop.finding_state VALUES ($1, $2, $3, $4, $5, $6, $7)",
                    *(ORGANIZATION, uuid.uuid4(), plant, kind),
                    *(episode if kind == "finding" else record, state, last),
                )
                if changed is not None:
                    await connection.execute(
                        "INSERT INTO ledger.ledger_record VALUES ($1, $2, $3)",
                        *(ORGANIZATION, last, _at(changed)),
                    )
            return await connection.fetchrow(
                "SELECT k.kept_until, k.kept_through, k.kept_rule FROM photo AS p"  # noqa: S608
                + keeping("p", "CAST($2 AS timestamptz)")
                + " WHERE p.photo_id = $1",
                *(photo, _at(now)),
            )
        finally:
            await connection.close()

    return asyncio.run(scenario())


def _said(row: Any) -> tuple[str | None, str | None, str]:
    """``(deja de conservarse, último día que se enseña, regla)``."""
    until, through = row["kept_until"], row["kept_through"]
    return (
        None if until is None else until.astimezone(dt.UTC).isoformat(),
        None if through is None else through.isoformat(),
        row["kept_rule"],
    )


def test_every_state_of_the_loop_has_its_term() -> None:
    """Un estado nuevo del lazo no entra callado: sin plazo aquí, sus fotos nunca se borrarían."""
    named = {*SHORT_STATES, *OPEN_STATES, *UNANSWERED_STATES, CLOSED_STATE}
    assert named == {state.value for state in FindingLifecycleState}


@pytest.mark.parametrize("state", [CLOSED_STATE, *OPEN_STATES])
def test_a_confirmed_one_keeps_its_photos_five_years(dsn: str, state: str) -> None:
    assert _said(_keeping(dsn, [(state, RECEIVED)])) == (
        "2031-12-18T05:00:00+00:00",
        "2031-12-17",
        KeepRule.CONFIRMED,
    )


@pytest.mark.parametrize("state", UNANSWERED_STATES)
def test_without_an_answer_five_years(dsn: str, state: str) -> None:
    assert _said(_keeping(dsn, [(state, RECEIVED)])) == (
        "2031-12-18T05:00:00+00:00",
        "2031-12-17",
        KeepRule.UNANSWERED,
    )


@pytest.mark.parametrize("state", SHORT_STATES)
def test_one_that_was_not_a_confirmed_risk_one_year(dsn: str, state: str) -> None:
    assert _said(_keeping(dsn, [(state, RECEIVED)])) == (
        "2027-12-18T05:00:00+00:00",
        "2027-12-17",
        KeepRule.NOT_CONFIRMED,
    )


@pytest.mark.parametrize(
    ("received", "one", "five"),
    [
        # 29 de febrero: un año después, hasta que acaba el 28; cinco después, también.
        ("2028-02-29T15:00:00Z", "2029-02-28", "2033-02-28"),
        ("2028-02-28T15:00:00Z", "2029-02-28", "2033-02-28"),
        # Un año que contiene un 29 de febrero son 366 días, no 365.
        ("2027-03-01T15:00:00Z", "2028-03-01", "2032-03-01"),
        # Las 03:00 UTC del 1 de enero son, en la planta, la noche del 31 de diciembre.
        ("2027-01-01T03:00:00Z", "2027-12-31", "2031-12-31"),
    ],
)
def test_calendar_years_in_the_time_of_the_plant(
    dsn: str, received: str, one: str, five: str
) -> None:
    short = _keeping(dsn, [("discarded", received)], received=received)
    long = _keeping(dsn, [("closed", received)], received=received)
    assert (short["kept_through"].isoformat(), long["kept_through"].isoformat()) == (one, five)
    for row in (short, long):
        night = dt.datetime.combine(row["kept_through"] + dt.timedelta(days=1), dt.time(5), dt.UTC)
        assert row["kept_until"] == night


@pytest.mark.parametrize("state", [*SHORT_STATES, CLOSED_STATE])
def test_no_change_leaves_less_than_thirty_days(dsn: str, state: str) -> None:
    """Cualquier cambio: descartar una confirmada o cerrar, ya cumplidos los 5 años."""
    assert _said(_keeping(dsn, [(state, "2032-03-10T20:00:00Z")], now="2032-03-10T21:00:00Z")) == (
        "2032-04-10T05:00:00+00:00",
        "2032-04-09",
        KeepRule.CONFIRMED if state == CLOSED_STATE else KeepRule.NOT_CONFIRMED,
    )


def test_the_thirty_days_never_shorten_a_longer_term(dsn: str) -> None:
    row = _keeping(dsn, [("discarded", "2026-12-20T15:00:00Z")])
    assert row["kept_through"].isoformat() == "2027-12-17"


@pytest.mark.parametrize("state", OPEN_STATES)
def test_an_open_one_past_five_years_waits_until_it_closes(dsn: str, state: str) -> None:
    before = _keeping(dsn, [(state, RECEIVED)], now="2031-12-18T04:59:59Z")
    after = _keeping(dsn, [(state, RECEIVED)], now="2031-12-18T05:00:00Z")
    assert _said(before)[1:] == ("2031-12-17", KeepRule.CONFIRMED)
    assert _said(after) == (None, None, KeepRule.WHILE_OPEN)


@pytest.mark.parametrize(
    ("cases", "timezone"),
    [
        ((), "America/Bogota"),
        ((("discarded", None),), "America/Bogota"),
        ((("un_estado_nuevo", RECEIVED),), "America/Bogota"),
        ((("discarded", RECEIVED),), None),
        ((("discarded", RECEIVED), ("un_estado_nuevo", RECEIVED)), "America/Bogota"),
    ],
    ids=["sin caso", "sin su último registro", "estado desconocido", "sin planta", "uno de dos"],
)
def test_when_the_case_is_not_known_the_photo_stays(
    dsn: str, cases: Sequence[Case], timezone: str | None
) -> None:
    row = _keeping(dsn, cases, timezone=timezone, now="2050-01-01T00:00:00Z")
    assert _said(row) == (None, None, KeepRule.UNKNOWN)


def test_a_photo_of_two_cases_keeps_the_longest_term(dsn: str) -> None:
    both = _keeping(dsn, [("discarded", RECEIVED), ("closed", RECEIVED)])
    assert _said(both) == ("2031-12-18T05:00:00+00:00", "2031-12-17", KeepRule.CONFIRMED)
    waiting = _keeping(
        dsn, [("discarded", RECEIVED), ("open", RECEIVED)], now="2040-01-01T00:00:00Z"
    )
    assert _said(waiting) == (None, None, KeepRule.WHILE_OPEN)
