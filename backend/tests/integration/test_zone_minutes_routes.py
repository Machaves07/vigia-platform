"""Minuto a minuto e indicadores por turno, día y mes contra PostgreSQL 16 (TASK-630; V3.3, V3.9,
V3.10; BR-LAZ-06 y 122).

La aplicación real (``create_app`` con la cadena fija y ``ContextAuthorizer``) con
``ZoneIndicators`` como ``vigia_app`` y ``PostgresCatalogQuery`` para la marca unipersonal. Las
filas del minuto, del resumen por turno y del tratamiento se siembran directamente (como
superusuario): esta tarea no depende del trabajador del resumen (TASK-618).

- **Huecos** (criterio 5): un día con 1 380 minutos recibidos devuelve 1 380 puntos, los huecos
  ausentes y ``minutes_received`` = 1 380 frente a 1 440 esperados; más de 24 h,
  ``period_too_long``.
- **Exposición controlada** (criterio 3): con el estándar 4 en ``controlled_risk`` desde el turno
  2, su ``true_ms`` cuenta en T2 y T3 y no en T1; el día es la suma de sus turnos y el mes la de
  sus días; los turnos salen como franjas («22:00-06:00»).
- **Área guardada** (criterio 2, ``m_area_actual_en_historico``): una zona que pasa a otra área no
  cambia el informe de la anterior.
- **Día sin turnos** (criterio 2): en una planta sin turnos, un minuto a las 23:59 y otro a las
  00:01 locales caen en días distintos; con ``group_by=shift``,
  ``fleet_indicators_shifts_not_configured``.
- **Disponibilidad** (criterio 4, ``m_disponibilidad_cero_sin_marcha``): sin marcha, ``null``.
- **Permisos y aislamiento** (criterio 6): sin ``metrics.read``, la cadena deniega con
  ``authorization_denied`` y ``not_found`` (BR-NUC-09: nunca ``forbidden``; la tarea decía 403);
  zona fuera de alcance o de otra organización, ``not_found``; un nivel área con una sesión de una
  sola zona ve solo esa zona.
- **Unipersonal** (criterio 7, ``m_turno_en_unipersonal``): ``group_by=shift`` responde 400 con
  ``fleet_indicators_single_occupancy_shift``; día y mes responden; la serie sale en ventanas.

Solo datos generados.
"""

from __future__ import annotations

import datetime as dt
import json
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.authz_support import Site
from tests.counts_from_support import any_day_counts
from tests.fleet_http_support import FleetStack, fleet_stack
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.catalog.adapters.postgres.catalog_query import PostgresCatalogQuery
from vigia_platform.fleet.adapters.http.zone_minutes import ZONE_INDICATORS_STATE_KEY
from vigia_platform.fleet.application.zone_indicators import ZoneIndicators
from vigia_platform.shared.context import Role, ScopeLevel

pytestmark = pytest.mark.integration

BOGOTA: Final = ZoneInfo("America/Bogota")
MINUTE: Final = dt.timedelta(minutes=1)
SHIFT: Final = dt.timedelta(hours=8)
P1: Final = uuid.UUID(int=0x501)
STANDARD_4: Final = uuid.UUID(int=0x504)
REASON: Final = "Tratamiento sintético del estándar"
Who = Any


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[FleetStack]:
    with fleet_stack(postgres_endpoint, "zone_minutes") as built:
        setattr(
            built.app.state,
            ZONE_INDICATORS_STATE_KEY,
            ZoneIndicators(
                database=built.database,
                authorizer=built.authz.authorizer,
                catalog=PostgresCatalogQuery(built.database),
                clock=built.authz.sessions.clock,
            ),
        )
        yield built


@dataclass(frozen=True)
class Place:
    site: Site
    plant: uuid.UUID
    zones: tuple[uuid.UUID, ...]
    area_a: uuid.UUID
    area_b: uuid.UUID
    node: uuid.UUID
    day: dt.date
    """Un día local ya pasado (hace diez días)."""

    @property
    def organization(self) -> uuid.UUID:
        return self.site.organization_id

    def day_start(self, day: dt.date | None = None) -> dt.datetime:
        moment = dt.datetime.combine(day or self.day, dt.time(), tzinfo=BOGOTA)
        return moment.astimezone(dt.UTC)


def _place(stack: FleetStack, *, single: frozenset[int] = frozenset(), window: int = 60) -> Place:
    """Una organización con una planta de tres zonas: 0 y 1 en el área A, 2 sin área; un nodo y
    una versión del catálogo por zona (unipersonal las de ``single``)."""
    site = stack.site(plants=1, zones=3)
    plant = next(iter(site.plants))
    zones = site.plants[plant]
    now = stack.authz.now()
    areas = (uuid.uuid4(), uuid.uuid4())
    for area in areas:
        stack.execute(
            "INSERT INTO identity.area (area_id, organization_id, plant_id, code, name,"
            " created_at, created_by, updated_at, updated_by) VALUES ($1, $2, $3, $4,"
            " 'Área sintética', $5, $6, $5, $6)",
            area,
            site.organization_id,
            plant,
            f"AR-{secrets.token_hex(4).upper()}",
            now,
            stack.authz.operator_id,
        )
    for zone in zones[:2]:
        stack.execute("UPDATE identity.zone SET area_id = $2 WHERE zone_id = $1", zone, areas[0])
    node = uuid.uuid4()
    stack.execute(
        "INSERT INTO identity.node_identity (node_id, organization_id, plant_id, code, status,"
        " created_at) VALUES ($1, $2, $3, $4, 'enrolled', $5)",
        node,
        site.organization_id,
        plant,
        f"ND-{secrets.token_hex(6).upper()}",
        now - dt.timedelta(days=400),
    )
    for index, zone in enumerate(zones):
        stack.execute(
            "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
            " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
            " payload, envelope, single_occupancy, aggregation_window_minutes, ledger_record_id)"
            " VALUES ($1, $2, $3, 1, $4, $5, 'administrator', $6, ARRAY['standards'], '{}', '{}',"
            " $7, $8, $9)",
            site.organization_id,
            plant,
            zone,
            now - dt.timedelta(days=400),
            stack.authz.operator_id,
            "Catálogo sintético de la zona",
            index in single,
            window,
            uuid.uuid4(),
        )
    day = (now.astimezone(BOGOTA) - dt.timedelta(days=10)).date()
    return Place(site, plant, zones, areas[0], areas[1], node, day)


def _minutes(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    start: dt.datetime,
    end: dt.datetime,
    *,
    area: uuid.UUID | None,
    gap: tuple[dt.datetime, dt.datetime] | None = None,
    running_ms: int = 60_000,
    asserted_running_ms: int = 30_000,
) -> None:
    """Un minuto por minuto de ``[start, end)`` (salvo ``gap``), con la señal P1 y el estándar 4."""
    gap_start, gap_end = gap or (end, end)
    common = (
        place.organization,
        place.plant,
        area,
        zone,
        place.node,
        start,
        end,
        gap_start,
        gap_end,
    )
    series = (
        " FROM generate_series($6::timestamptz, $7::timestamptz - interval '1 minute',"
        " interval '1 minute') AS m WHERE NOT (m >= $8 AND m < $9)"
    )
    stack.execute(
        "INSERT INTO fleet.zone_minute (organization_id, plant_id, area_id, zone_id, node_id,"
        " minute, row_id, received_at, catalog_version, running_ms, presence_ms,"
        ' presence_running_ms, entries, "values", heartbeat_id)'
        " SELECT $1, $2, $3, $4, $5, m, gen_random_uuid(), m + interval '75 seconds', 1, $10,"
        " 30000, least(30000, $10), 1, '{\"VEL\": 120.5}', gen_random_uuid()" + series,
        *common,
        running_ms,
    )
    stack.execute(
        "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, area_id, zone_id,"
        " node_id, minute, row_id, received_at, signal_id, signal_code, value_at_close,"
        " asserted_ms, invalid_ms, changes, asserted_running_ms, deasserts_while_running)"
        " SELECT $1, $2, $3, $4, $5, m, gen_random_uuid(), m + interval '75 seconds', $10, 'P1',"
        " 'asserted', 40000, 0, 1, $11, 1" + series,
        *common,
        P1,
        asserted_running_ms,
    )
    stack.execute(
        "INSERT INTO fleet.zone_minute_condition (organization_id, plant_id, area_id, zone_id,"
        " node_id, minute, row_id, received_at, standard_id, standard_version, true_ms, entries)"
        " SELECT $1, $2, $3, $4, $5, m, gen_random_uuid(), m + interval '75 seconds', $10, 1,"
        " 5000, 1" + series,
        *common,
        STANDARD_4,
    )


def _shift(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    shift_date: dt.date,
    code: str,
    start: dt.datetime,
    *,
    area: uuid.UUID | None,
    exposure: int,
    true_ms: int,
) -> None:
    """Una fila del resumen por turno (y su señal y su condición), como la escribe TASK-618."""
    place_args = (place.organization, place.plant, area, zone, shift_date, code)
    stack.execute(
        "INSERT INTO fleet.zone_shift_summary (organization_id, plant_id, area_id, zone_id,"
        " shift_date, shift_code, shift_start, shift_end, schedule_version, minutes_expected,"
        " minutes_received, running_ms, presence_ms, presence_running_ms, entries, computed_at)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 1, 480, 470, 28000000, $9, $9, 3, $8)",
        *place_args,
        start,
        start + SHIFT,
        exposure,
    )
    stack.execute(
        "INSERT INTO fleet.zone_shift_signal (organization_id, plant_id, area_id, zone_id,"
        " shift_date, shift_code, signal_id, signal_code, asserted_ms, invalid_ms, changes,"
        " asserted_running_ms, deasserts_while_running, computed_at)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, 'P1', 21000000, 0, 4, 21000000, 2, $8)",
        *place_args,
        P1,
        start + SHIFT,
    )
    stack.execute(
        "INSERT INTO fleet.zone_shift_condition (organization_id, plant_id, area_id, zone_id,"
        " shift_date, shift_code, standard_id, standard_version, true_ms, entries, computed_at)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, 1, $8, 2, $9)",
        *place_args,
        STANDARD_4,
        true_ms,
        start + SHIFT,
    )


def _treatment(
    stack: FleetStack, place: Place, zone: uuid.UUID, at: dt.datetime, treatment: str
) -> None:
    (version,) = stack.fetch(
        "SELECT coalesce(max(version), 0) + 1 AS v FROM loop.standard_treatment"
        " WHERE zone_id = $1 AND standard_id = $2",
        zone,
        STANDARD_4,
    )
    stack.execute(
        "INSERT INTO loop.standard_treatment (organization_id, plant_id, zone_id, standard_id,"
        " version, treatment, effective_from, set_by, reason_es, record_id)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
        place.organization,
        place.plant,
        zone,
        STANDARD_4,
        version["v"],
        treatment,
        at,
        json.dumps({"role": "administrator"}),
        REASON,
        uuid.uuid4(),
    )


def _gachancipa_shifts(day: dt.date) -> list[tuple[str, dt.datetime]]:
    """T1 de 06:00 a 14:00, T2 de 14:00 a 22:00 y T3 de 22:00 a 06:00 (hora de Colombia)."""
    start = dt.datetime.combine(day, dt.time(6), tzinfo=BOGOTA).astimezone(dt.UTC)
    return [("T1", start), ("T2", start + SHIFT), ("T3", start + 2 * SHIFT)]


def _schedule(stack: FleetStack, place: Place, effective_from: dt.datetime) -> None:
    """La versión 1 del horario de Gachancipá de la planta (gob_0051, TASK-618), si no la tiene."""
    stack.execute(
        "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
        " effective_from, set_by, reason_es, created_at) VALUES ($1, $2, 1, $3, $4, $5, $6, $4)"
        " ON CONFLICT DO NOTHING",
        place.organization,
        place.plant,
        json.dumps(
            [
                {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
                {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
                {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
            ]
        ),
        effective_from,
        stack.authz.operator_id,
        "Horario de turnos sintético de la planta",
    )


def _shifts(
    stack: FleetStack, place: Place, zone: uuid.UUID, *, exposure: int, true_ms: int = 0
) -> list[tuple[str, dt.datetime]]:
    """Los tres turnos de Gachancipá del día de ``place`` para ``zone``, guardados en el área A,
    con el horario de la planta vigente desde mucho antes."""
    _schedule(stack, place, place.day_start() - dt.timedelta(days=400))
    shifts = _gachancipa_shifts(place.day)
    for code, start in shifts:
        _shift(
            stack,
            place,
            zone,
            place.day,
            code,
            start,
            area=place.area_a,
            exposure=exposure,
            true_ms=true_ms,
        )
    return shifts


def _indicators(
    stack: FleetStack,
    who: Who,
    level: str,
    target: uuid.UUID,
    place: Place,
    group_by: str,
    first: dt.date | None = None,
    last: dt.date | None = None,
) -> httpx.Response:
    params = {
        "level": level,
        "id": str(target),
        "group_by": group_by,
        "from": (first or place.day).isoformat(),
        "to": (last or first or place.day).isoformat(),
    }
    return stack.send(who, "GET", "/indicators/shifts", params=params)


def _series(
    stack: FleetStack, who: Who, zone: uuid.UUID, start: dt.datetime, end: dt.datetime
) -> httpx.Response:
    params = {"from": start.isoformat(), "to": end.isoformat()}
    return stack.send(who, "GET", f"/zones/{zone}/minutes", params=params)


def _coordinator(stack: FleetStack, place: Place, zone: uuid.UUID | None = None) -> Who:
    if zone is None:
        return stack.member(place.site, Role.COORDINATOR_SST)
    return stack.member(place.site, Role.COORDINATOR_SST, ScopeLevel.ZONE, zone)


# --- Serie por minuto ---------------------------------------------------------------------------


def test_a_day_with_1380_minutes_returns_1380_points_and_leaves_the_gaps_absent(
    stack: FleetStack,
) -> None:
    place = _place(stack)
    zone = place.zones[0]
    start = place.day_start()
    end = start + dt.timedelta(days=1)
    gap = (start + dt.timedelta(hours=10), start + dt.timedelta(hours=11))
    _minutes(stack, place, zone, start, end, area=place.area_a, gap=gap)

    response = _series(stack, _coordinator(stack, place), zone, start, end)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (body["minutes_expected"], body["minutes_received"]) == (1_440, 1_380)
    assert (body["single_occupancy"], body["aggregation_minutes"]) == (False, 1)
    assert len(body["points"]) == 1_380
    served = {dt.datetime.fromisoformat(p["minute"]) for p in body["points"]}
    assert not any(gap[0] <= moment < gap[1] for moment in served)
    first = body["points"][0]
    assert first["minute"].startswith(start.strftime("%Y-%m-%dT%H:%M:00"))
    assert (first["width_minutes"], first["node_id"]) == (1, str(place.node))
    assert first["values"] == {"VEL": 120.5}
    assert first["signals"] == [
        {
            "signal_code": "P1",
            "value_at_close": "asserted",
            "asserted_ms": 40_000,
            "invalid_ms": 0,
            "changes": 1,
            "asserted_running_ms": 30_000,
            "deasserts_while_running": 1,
        }
    ]
    assert first["conditions"] == [
        {"standard_id": str(STANDARD_4), "standard_version": 1, "true_ms": 5_000, "entries": 1}
    ]


def test_more_than_a_day_of_series_is_period_too_long_and_an_empty_one_is_invalid(
    stack: FleetStack,
) -> None:
    place = _place(stack)
    who = _coordinator(stack, place)
    start = place.day_start()

    too_long = _series(stack, who, place.zones[0], start, start + dt.timedelta(days=1, minutes=1))
    empty = _series(stack, who, place.zones[0], start, start)

    assert (too_long.status_code, too_long.json()["code"]) == (400, "period_too_long")
    assert (empty.status_code, empty.json()["code"]) == (400, "invalid_request")


def test_a_single_occupancy_series_comes_in_windows_of_the_zone(stack: FleetStack) -> None:
    place = _place(stack, single=frozenset({0}), window=120)
    zone = place.zones[0]
    start = place.day_start()  # 05:00Z: no es inicio de una ventana de 120 min
    _minutes(stack, place, zone, start, start + dt.timedelta(hours=5), area=place.area_a)
    who = _coordinator(stack, place)
    window_start = start - dt.timedelta(hours=1)  # 04:00Z, inicio de ventana

    response = _series(stack, who, zone, window_start, window_start + dt.timedelta(hours=6))
    # m_serie_unipersonal_sin_alinear: un intervalo libre dejaría restar dos peticiones.
    for unaligned in (
        _series(stack, who, zone, start, start + dt.timedelta(hours=5)),
        _series(stack, who, zone, window_start, window_start + dt.timedelta(minutes=127)),
        _series(stack, who, zone, start + dt.timedelta(minutes=7), start + MINUTE * 8),
    ):
        assert (unaligned.status_code, unaligned.json()["detail_code"]) == (
            400,
            "fleet_minutes_window_not_aligned",
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["single_occupancy"], body["aggregation_minutes"]) == (True, 120)
    assert body["minutes_received"] == 300
    windows = body["points"]
    assert all(p["width_minutes"] == 120 and p["node_id"] is None for p in windows)
    assert sum(p["minutes_received"] for p in windows) == 300
    grid = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
    for point in windows:
        moment = dt.datetime.fromisoformat(point["minute"])
        assert (moment - grid) % dt.timedelta(minutes=120) == dt.timedelta(0)
        assert all(s["value_at_close"] is None for s in point["signals"])


# --- Indicadores --------------------------------------------------------------------------------


def test_controlled_exposure_counts_from_the_second_shift_and_the_day_adds_its_shifts(
    stack: FleetStack,
) -> None:
    place = _place(stack)
    zone = place.zones[0]
    shifts = _shifts(stack, place, zone, exposure=9_000, true_ms=7_000)
    _treatment(stack, place, zone, shifts[1][1], "controlled_risk")
    who = _coordinator(stack, place)

    by_shift = _indicators(stack, who, "zone", zone, place, "shift")
    by_day = _indicators(stack, who, "zone", zone, place, "day")
    by_month = _indicators(stack, who, "zone", zone, place, "month")

    assert by_shift.status_code == 200, by_shift.text
    assert by_shift.headers["cache-control"] == "no-store"
    groups = by_shift.json()["groups"]
    assert [(g["shift_label"], g["totals"]["controlled_exposure_ms"]) for g in groups] == [
        ("06:00-14:00", 0),
        ("14:00-22:00", 7_000),
        ("22:00-06:00", 7_000),
    ]
    assert by_shift.json()["day_basis"] == "shift"
    assert "T1" not in by_shift.text
    (day,) = by_day.json()["groups"]
    assert (day["period"], day["shift_label"]) == (place.day.isoformat(), None)
    totals = day["totals"]
    assert (totals["exposure_ms"], totals["controlled_exposure_ms"]) == (27_000, 14_000)
    assert (totals["minutes_expected"], totals["minutes_received"]) == (1_440, 1_410)
    (p1,) = totals["signals"]
    assert p1["availability"] == 21_000_000 * 3 / (28_000_000 * 3)
    assert p1["deasserts_while_running"] == 6
    (month,) = by_month.json()["groups"]
    assert month["period"] == f"{place.day:%Y-%m}"
    assert month["totals"] == totals


def test_an_area_report_does_not_change_when_the_zone_moves_to_another_area(
    stack: FleetStack,
) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _shifts(stack, place, zone, exposure=1_000)
    who = _coordinator(stack, place)
    before = _indicators(stack, who, "area", place.area_a, place, "day").json()

    stack.execute("UPDATE identity.zone SET area_id = $2 WHERE zone_id = $1", zone, place.area_b)
    after_a = _indicators(stack, who, "area", place.area_a, place, "day").json()
    after_b = _indicators(stack, who, "area", place.area_b, place, "day").json()

    assert before["groups"][0]["totals"]["exposure_ms"] == 3_000
    assert after_a["groups"] == before["groups"]
    assert after_b["groups"] == []
    plant = _indicators(stack, who, "plant", place.plant, place, "day").json()
    assert [(p["level"], p["id"]) for p in plant["groups"][0]["parts"]] == [
        ("area", str(place.area_a))
    ]


def test_without_shifts_the_day_is_the_calendar_day_of_the_plant(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[2]
    next_day = place.day + dt.timedelta(days=1)
    late = place.day_start(next_day) - MINUTE  # 23:59 local
    early = place.day_start(next_day) + MINUTE  # 00:01 local del día siguiente
    _minutes(
        stack, place, zone, late, late + MINUTE, area=None, running_ms=0, asserted_running_ms=0
    )
    _minutes(stack, place, zone, early, early + MINUTE, area=None)
    third_day = next_day + dt.timedelta(days=1)
    # Un horario que empieza a regir después del intervalo pedido no hace que la planta «tenga
    # turnos» en él (m_turnos_fuera_de_la_ventana).
    _schedule(stack, place, place.day_start(third_day + dt.timedelta(days=2)))
    who = _coordinator(stack, place)

    days = _indicators(stack, who, "plant", place.plant, place, "day", place.day, next_day)
    shifts = _indicators(stack, who, "plant", place.plant, place, "shift", place.day, next_day)
    one_zone = _indicators(stack, who, "zone", zone, place, "day", place.day, third_day)

    assert days.status_code == 200, days.text
    body = days.json()
    assert body["day_basis"] == "calendar"
    assert [(g["period"], g["totals"]["minutes_received"]) for g in body["groups"]] == [
        (place.day.isoformat(), 1),
        (next_day.isoformat(), 1),
    ]
    # Las tres zonas cuentan cada día, también las que no mandaron ningún minuto.
    assert body["groups"][0]["totals"]["minutes_expected"] == 3 * 1_440
    # m_disponibilidad_cero_sin_marcha: el minuto sin marcha no da 0 ni 100 %.
    assert [s["availability"] for s in body["groups"][0]["totals"]["signals"]] == [None]
    assert [s["availability"] for s in body["groups"][1]["totals"]["signals"]] == [0.5]
    parts = body["groups"][0]["parts"]
    assert [(p["level"], p["id"]) for p in parts] == [
        ("area", str(place.area_a)),
        ("zone", str(zone)),
    ]
    assert (parts[0]["totals"]["minutes_received"], parts[0]["totals"]["minutes_expected"]) == (
        0,
        2 * 1_440,
    )
    # Un día sin minutos sale con 0 recibidos frente al esperado completo (m_dia_vacio_desaparece).
    assert one_zone.status_code == 200, one_zone.text
    assert [
        (g["period"], g["totals"]["minutes_received"], g["totals"]["minutes_expected"])
        for g in one_zone.json()["groups"]
    ] == [
        (place.day.isoformat(), 1, 1_440),
        (next_day.isoformat(), 1, 1_440),
        (third_day.isoformat(), 0, 1_440),
    ]
    assert (shifts.status_code, shifts.json()["detail_code"]) == (
        400,
        "fleet_indicators_shifts_not_configured",
    )
    # Por día natural, 31 días como mucho (m_dia_natural_sin_tope); por mes, sí.
    first = place.day - dt.timedelta(days=31)
    too_long = _indicators(stack, who, "plant", place.plant, place, "day", first, place.day)
    monthly = _indicators(stack, who, "plant", place.plant, place, "month", first, place.day)
    assert (too_long.status_code, too_long.json()["detail_code"]) == (
        400,
        "fleet_indicators_calendar_days_too_long",
    )
    assert monthly.status_code == 200, monthly.text


def test_single_occupancy_zones_answer_only_by_day_and_month(stack: FleetStack) -> None:
    place = _place(stack, single=frozenset({1}))
    lone = place.zones[1]
    _shifts(stack, place, lone, exposure=500)
    who = _coordinator(stack, place)

    by_shift = _indicators(stack, who, "zone", lone, place, "shift")
    by_area = _indicators(stack, who, "area", place.area_a, place, "shift")
    by_day = _indicators(stack, who, "zone", lone, place, "day")
    by_month = _indicators(stack, who, "zone", lone, place, "month")

    # m_turno_en_unipersonal: permitir group_by=shift lo deja pasar.
    for refused in (by_shift, by_area):
        assert (refused.status_code, refused.json()["detail_code"]) == (
            400,
            "fleet_indicators_single_occupancy_shift",
        )
    assert by_day.status_code == by_month.status_code == 200
    assert by_day.json()["groups"][0]["totals"]["exposure_ms"] == 1_500


# --- Permisos y aislamiento ---------------------------------------------------------------------


def test_permissions_scope_and_other_organizations(stack: FleetStack) -> None:
    place = _place(stack)
    other = _place(stack)
    _shifts(stack, place, place.zones[0], exposure=100)
    _shifts(stack, place, place.zones[1], exposure=20)
    start = place.day_start()
    administrator = stack.member(place.site, Role.ADMINISTRATOR)
    one_zone = _coordinator(stack, place, place.zones[1])
    whole = _coordinator(stack, place)

    # Sin metrics.read: la cadena deniega auditado y responde not_found, nunca forbidden
    # (BR-NUC-09, ``shared.api.middleware.authorization``).
    denied = len(stack.audit(place.organization, "authorization_denied"))
    for refused in (
        _series(stack, administrator, place.zones[0], start, start + SHIFT),
        _indicators(stack, administrator, "zone", place.zones[0], place, "day"),
    ):
        assert (refused.status_code, refused.json()["code"]) == (404, "not_found")
    assert len(stack.audit(place.organization, "authorization_denied")) == denied + 2
    # Fuera del alcance de la sesión o de otra organización: not_found, como uno inexistente, y
    # cada denegación auditada (m_inexistente_sin_auditoria).
    denied = len(stack.audit(place.organization, "authorization_denied"))
    missing = uuid.uuid4()
    for who, zone in ((one_zone, place.zones[0]), (whole, other.zones[0]), (whole, missing)):
        assert _series(stack, who, zone, start, start + SHIFT).json()["code"] == "not_found"
        assert _indicators(stack, who, "zone", zone, place, "day").json()["code"] == "not_found"
    for level, target in (
        ("organization", other.organization),
        ("plant", other.plant),
        ("area", other.area_a),
        ("area", missing),
    ):
        refused = _indicators(stack, whole, level, target, place, "day")
        assert (refused.status_code, refused.json()["code"]) == (404, "not_found"), level
    assert len(stack.audit(place.organization, "authorization_denied")) == denied + 10
    # El nivel área con una sesión de una sola zona: solo esa zona.
    area = _indicators(stack, one_zone, "area", place.area_a, place, "day").json()
    (group,) = area["groups"]
    assert group["totals"]["exposure_ms"] == 60
    assert [p["id"] for p in group["parts"]] == [str(place.zones[1])]
    organization = _indicators(stack, whole, "organization", place.organization, place, "day")
    assert organization.json()["groups"][0]["totals"]["exposure_ms"] == 360


# --- Periodos cerrados en zona unipersonal (BR-LAZ-06) -------------------------------------------


def test_single_occupancy_periods_are_served_only_once_closed_with_a_grace(
    stack: FleetStack,
) -> None:
    """Una zona unipersonal (y la planta que la contiene) no sirve el día ni el mes en curso, ni
    el día cerrado hace menos de una hora; las zonas con varias personas no cambian."""
    place = _place(stack, single=frozenset({0}))
    lone, crowded = place.zones[0], place.zones[2]
    clock = stack.authz.sessions.clock
    original = clock.now()
    today = original.astimezone(BOGOTA).date()
    # Un minuto de hoy (ya pasado) y otro de hace cinco días, en la zona unipersonal y en otra.
    for zone, area in ((lone, place.area_a), (crowded, None)):
        for moment in (
            max(original - dt.timedelta(minutes=30), place.day_start(today)),
            original - dt.timedelta(days=5),
        ):
            minute = moment.replace(second=0, microsecond=0)
            _minutes(stack, place, zone, minute, minute + MINUTE, area=area)
    tomorrow = today + dt.timedelta(days=1)
    midnight = place.day_start(tomorrow)  # fin de hoy en la hora de la planta
    first = today - dt.timedelta(days=6)
    try:
        # Medianoche y media: hoy cerró hace 30 min; mañana está en curso.
        clock.set(midnight + dt.timedelta(minutes=30))
        who = _coordinator(stack, place)
        soon = _indicators(stack, who, "zone", lone, place, "day", first, tomorrow).json()
        plant = _indicators(stack, who, "plant", place.plant, place, "day", first, tomorrow)
        crowded_now = _indicators(stack, who, "zone", crowded, place, "day", first, tomorrow)
        months = _indicators(stack, who, "zone", lone, place, "month", first, tomorrow).json()
        # Una hora y cinco minutos después de medianoche (sesión nueva: la otra caducó por
        # inactividad): hoy ya sale.
        clock.set(midnight + dt.timedelta(minutes=65))
        who = _coordinator(stack, place)
        later = _indicators(stack, who, "zone", lone, place, "day", first, tomorrow).json()
    finally:
        clock.set(original + dt.timedelta(minutes=1))

    def periods(body: dict[str, Any]) -> list[str]:
        return [group["period"] for group in body["groups"]]

    # m_dia_en_curso_unipersonal: ni mañana (en curso) ni hoy (cerrado hace 30 min).
    assert today.isoformat() not in periods(soon)
    assert tomorrow.isoformat() not in periods(soon)
    assert (today - dt.timedelta(days=5)).isoformat() in periods(soon)
    assert today.isoformat() not in periods(plant.json())
    # m_sin_margen_de_gracia: cerrado hace más de una hora, sí; mañana sigue en curso.
    assert today.isoformat() in periods(later)
    assert tomorrow.isoformat() not in periods(later)
    # El mes en curso (el de mañana) no sale; uno ya cerrado, sí.
    assert f"{tomorrow:%Y-%m}" not in periods(months)
    closed_months = {
        f"{day:%Y-%m}"
        for day in (first + dt.timedelta(days=n) for n in range((tomorrow - first).days + 1))
        if place.day_start(dt.date(day.year + day.month // 12, day.month % 12 + 1, 1))
        <= midnight + dt.timedelta(minutes=30) - dt.timedelta(hours=1)
    }
    assert set(periods(months)) == closed_months
    # Una zona con varias personas sirve también el día en curso.
    assert crowded_now.status_code == 200, crowded_now.text
    assert {today.isoformat(), tomorrow.isoformat()} <= set(periods(crowded_now.json()))


def test_the_indicators_add_up_only_from_the_date_the_zone_counts(stack: FleetStack) -> None:
    """«Cuenta desde» (A-152): por turno y por día natural, los anteriores no se suman; un periodo
    entero anterior se ve completo. La otra zona del área no cambia."""
    who_place = _place(stack)
    dated, plain, _ = who_place.zones
    day, after = who_place.day, who_place.day + dt.timedelta(days=1)
    start = who_place.day_start(after)
    for zone in (dated, plain):
        _minutes(
            stack,
            who_place,
            zone,
            start - dt.timedelta(minutes=10),
            start + dt.timedelta(minutes=5),
            area=who_place.area_a,
        )
    who = _coordinator(stack, who_place)

    def received(first: dt.date, last: dt.date) -> tuple[int, str | None]:
        response = _indicators(
            stack, who, "area", who_place.area_a, who_place, "month", first, last
        )
        assert response.status_code == 200, response.text
        body = response.json()
        total = sum(group["totals"]["minutes_received"] for group in body["groups"])
        return total, body["counts_from"]

    assert received(day, after) == (30, None)
    any_day_counts(stack.execute)
    stack.execute("UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1", dated, after)
    assert received(day, after) == (15 + 5, after.isoformat())
    assert received(day, day) == (20, None)
    assert received(after, after) == (10, None)
