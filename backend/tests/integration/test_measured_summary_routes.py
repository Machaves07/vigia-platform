"""El resumen de la exposición medida contra PostgreSQL 16 (A-139, entrega 3; BR-LAZ-06).

La misma aplicación y las mismas siembras que ``test_measured_exposure_routes``:

- **Cifras**: cada día del resumen coincide con el de ``GET /accreditation/measured-exposure``
  (minutos, marcha, exposición con su desglose y observaciones), y la zona y el nodo también;
- **Franjas**: las del horario de la planta, como horas, sin sus códigos; sin horario, de 6 h;
- **Señales**: solo si no cambió o si se abrió con la máquina en marcha;
- **Unipersonal**: sus días, sin horas, franjas ni señales;
- **Permisos y topes**: zona fuera de alcance, ``not_found``; 31 días;
- **Rendimiento** (``m_resumen_lento``): el mes de una zona en menos de 1 s en el PC del ensayo, y
  el de 5 zonas, con la seguridad a nivel de fila por minuto (ver su prueba).

Solo datos generados.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import statistics
import uuid
from typing import Any, Final

import httpx
import pytest
from vigia_contracts.clock import SystemClock

from tests.counts_from_support import any_day_counts
from tests.fleet_http_support import FleetStack
from tests.integration.test_measured_exposure_routes import (
    CATALOG,
    GUARD,
    RUN,
    Place,
    _coordinator,
    _minute,
    _observation,
    _place,
    _seeded,
    stack,
)
from vigia_platform.accreditation.measured import service as measured_service
from vigia_platform.shared.context import Role

pytestmark = pytest.mark.integration

__all__ = ["stack"]

PATH: Final = "/accreditation/measured-exposure/summary"
WALL_CLOCK: Final = SystemClock()
DETAIL: Final = "/accreditation/measured-exposure"
_DAY_FIELDS: Final = ("minutes", "elapsed_minutes", "totals", "counts")


def _get(
    stack: FleetStack,
    who: Any,
    first: dt.date,
    last: dt.date | None = None,
    zone: uuid.UUID | None = None,
    path: str = PATH,
) -> httpx.Response:
    params = {"from": first.isoformat(), "to": (last or first).isoformat()}
    if zone is not None:
        params["zone_id"] = str(zone)
    return stack.send(who, "GET", path, params=params)


def _schedule(
    stack: FleetStack, place: Place, *starts: str, version: int = 1, since: float = -100_000
) -> None:
    shifts = [
        {"code": f"TURNO-{chr(65 + index)}", "start_local": start, "end_local": end}
        for index, (start, end) in enumerate(zip(starts, (*starts[1:], starts[0]), strict=True))
    ]
    stack.execute(
        "INSERT INTO fleet.plant_shift_schedule (organization_id, plant_id, version, shifts,"
        " effective_from, set_by, reason_es, created_at) VALUES ($1, $2, $6, $3, $4, $5,"
        " 'Horario de turnos sintético de la planta', $4)",
        place.site.organization_id,
        place.plant,
        json.dumps(shifts),
        place.at(since),
        stack.authz.operator_id,
        version,
    )


def _same_days(summary: dict[str, Any], detail: dict[str, Any]) -> None:
    by_zone = {zone["zone_id"]: zone for zone in detail["zones"]}
    for zone in summary["zones"]:
        other = by_zone[zone["zone_id"]]
        assert zone["totals"] == other["totals"]
        assert zone["counts"] == other["counts"]
        for day, theirs in zip(zone["days"], other["days"], strict=True):
            assert day["day"] == theirs["day"]
            for field in _DAY_FIELDS:
                assert day[field] == theirs[field], (day["day"], field)
    assert summary["nodes"] == detail["nodes"]


def test_each_day_is_the_same_as_the_day_of_the_zone(stack: FleetStack) -> None:
    """``p_resumen_igual_al_dia`` contra la base: dos días, las tres zonas, con observaciones de
    todos los estados, una que cruza la medianoche y un minuto de cada lado."""
    place = _place(stack)
    zone, other, loose = place.zones
    _seeded(stack, place, zone)
    _minute(stack, place, zone, 1_439, 3_000)
    _minute(stack, place, zone, 1_440, 4_000)
    _observation(stack, place, zone, 1_438.5, 1_441.5, "confirmed", "open")
    _minute(stack, place, other, 800, 7_000)
    _observation(stack, place, other, 800.1, 800.5, "controlled_risk", "controlled_risk")
    _minute(stack, place, loose, 1_500, 2_000, running=30_000)
    _observation(stack, place, loose, 1_500.1, 1_500.4, "authorized_operation", "discarded")
    who = _coordinator(stack, place)
    last = place.day + dt.timedelta(days=1)

    summary = _get(stack, who, place.day, last)
    detail = _get(stack, who, place.day, last, path=DETAIL)

    assert summary.status_code == 200, summary.text
    assert summary.headers["cache-control"] == "no-store"
    _same_days(summary.json(), detail.json())
    served = {each["zone_id"]: each for each in summary.json()["zones"]}[str(zone)]
    assert served["totals"]["exposure_ms"] == 12_000 + 7_000
    assert (served["days_expected"], served["days_with_data"]) == (2, 2)
    assert "no es una meta ni mide el desempeño de nadie" in summary.json()["usage_notice_es"]
    for forbidden in ("presence", "moments", "observations", "finding_state_id", "stops", "speed"):
        assert f'"{forbidden}"' not in summary.text


def test_m_dudosa_sin_exposicion_a_doubtful_one_never_adds_exposure(stack: FleetStack) -> None:
    """7E (O-99): una dudosa no es una observación medida. Ni esperando ni confirmada cambia el
    tiempo ni los recuentos del día, aunque caiga dentro de una que sí lo está."""
    place = _place(stack)
    zone = place.zones[0]
    _seeded(stack, place, zone)
    who = _coordinator(stack, place)
    before = {
        path: _get(stack, who, place.day, zone=zone, path=path).json() for path in (PATH, DETAIL)
    }
    assert before[PATH]["zones"][0]["counts"]["registered"] > 0
    # La misma fila de una observación medida, pero de una detección: solo cambia de quién es.
    stack.execute(
        "INSERT INTO loop.finding_state SELECT (jsonb_populate_record(f, jsonb_build_object("
        "'finding_state_id', gen_random_uuid(), 'subject_kind', 'detection',"
        " 'lifecycle_state', 'in_review', 'current_classification_outcome', NULL,"
        " 'classification_count', 0))).*"
        " FROM loop.finding_state AS f WHERE f.zone_id = $1 LIMIT 1",
        zone,
    )
    for lifecycle in ("in_review", "open", "discarded"):
        changed = stack.fetch(
            "UPDATE loop.finding_state SET lifecycle_state = $2"
            " WHERE zone_id = $1 AND subject_kind = 'detection' RETURNING subject_id",
            zone,
            lifecycle,
        )
        assert len(changed) == 1
        for path, shown in before.items():
            assert _get(stack, who, place.day, zone=zone, path=path).json() == shown, path


def test_the_hours_and_the_bands_add_up_the_period(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _schedule(stack, place, "06:00", "14:00", "22:00")
    _minute(stack, place, zone, 2 * 60, 1_000)  # 02:00, de la franja que cruza la medianoche
    _minute(stack, place, zone, 7 * 60, 2_000)
    _minute(stack, place, zone, 9 * 60)  # una hora sin presencia: su lista viene nula
    _minute(stack, place, zone, 23 * 60 + 30, 4_000)
    _observation(stack, place, zone, 21 * 60 + 59, 22 * 60 + 30)
    response = _get(stack, _coordinator(stack, place), place.day, zone=zone)

    (served,) = response.json()["zones"]
    assert [(b["from"], b["to"], b["exposure_ms"]) for b in served["bands"]] == [
        ("06:00", "14:00", 2_000),
        ("14:00", "22:00", 0),
        ("22:00", "06:00", 5_000),
    ]
    assert [b["counts"]["pending"] for b in served["bands"]] == [0, 1, 0]
    assert [b["minutes_received"] for b in served["bands"]] == [2, 0, 2]
    assert {(h["hour"], h["exposure_ms"]) for h in served["hours"]} == {
        (2, 1_000),
        (7, 2_000),
        (9, 0),
        (23, 4_000),
    }
    assert served["bands"][0]["exposure_ratio"] == pytest.approx(2_000 / 120_000)
    assert "TURNO" not in response.text


def test_the_bands_of_the_period_are_those_of_the_schedule_in_force_at_its_end(
    stack: FleetStack,
) -> None:
    """``m_franjas_del_cierre``: si el horario cambia a mitad del periodo, las franjas de todo el
    periodo son las del horario que rige al terminar (así lo dice el resumen); el día de la zona
    sigue con el de cada día."""
    place = _place(stack)
    zone = place.zones[0]
    _schedule(stack, place, "06:00", "14:00", "22:00")
    _schedule(stack, place, "07:00", "19:00", version=2, since=1_440 + 600)
    _minute(stack, place, zone, 6 * 60 + 30, 1_000)
    _minute(stack, place, zone, 1_440 + 20 * 60, 2_000)
    who = _coordinator(stack, place)
    last = place.day + dt.timedelta(days=1)

    (served,) = _get(stack, who, place.day, last, zone=zone).json()["zones"]

    assert [(b["from"], b["to"], b["exposure_ms"]) for b in served["bands"]] == [
        ("07:00", "19:00", 0),
        ("19:00", "07:00", 3_000),
    ]
    first = _get(stack, who, place.day, zone=zone, path=DETAIL).json()["zones"][0]["days"][0]
    assert [band["from"] for band in first["bands"]] == [0, 360, 840, 1_320]


def test_without_a_schedule_the_bands_are_those_of_the_day(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 300, 1_000)
    (served,) = _get(stack, _coordinator(stack, place), place.day, zone=zone).json()["zones"]
    # Las del día de la zona sin horario: cuatro de seis horas.
    assert [(b["from"], b["to"], b["exposure_ms"]) for b in served["bands"]] == [
        ("00:00", "06:00", 1_000),
        ("06:00", "12:00", 0),
        ("12:00", "18:00", 0),
        ("18:00", "00:00", 0),
    ]


def _shift(
    stack: FleetStack,
    place: Place,
    zone: uuid.UUID,
    *,
    changes: int,
    asserted: int,
    opened: int = 0,
    received: int = 480,
) -> None:
    """El resumen de un turno (TASK-618) con la señal de resguardo de la zona."""
    common = (place.site.organization_id, place.plant, zone, place.day)
    stack.execute(
        "INSERT INTO fleet.zone_shift_summary (organization_id, plant_id, zone_id, shift_date,"
        " shift_code, shift_start, shift_end, schedule_version, minutes_expected,"
        " minutes_received, running_ms, presence_ms, presence_running_ms, entries, computed_at)"
        " VALUES ($1, $2, $3, $4, 'TURNO-A', $5, $6, 1, 480, $7, 0, 0, 0, 0, $6)",
        *common,
        place.at(360),
        place.at(840),
        received,
    )
    stack.execute(
        "INSERT INTO fleet.zone_shift_signal (organization_id, plant_id, zone_id, shift_date,"
        " shift_code, signal_id, signal_code, asserted_ms, invalid_ms, changes,"
        " asserted_running_ms, deasserts_while_running, computed_at)"
        " VALUES ($1, $2, $3, $4, 'TURNO-A', $5, 'GUARDA-1', $6, 0, $7, 0, $8, $9)",
        *common,
        GUARD,
        asserted,
        changes,
        opened,
        place.at(840),
    )


def test_a_signal_says_only_that_it_did_not_change_or_that_it_opened_running(
    stack: FleetStack,
) -> None:
    """``m_senal_quieta`` y ``m_abierta_en_marcha`` contra la base: del resumen por turno."""
    place = _place(stack)
    still, moved, opened = place.zones
    for zone in place.zones:
        _minute(stack, place, zone, 100)
    _shift(stack, place, still, changes=0, asserted=480 * 60_000)
    _shift(stack, place, moved, changes=3, asserted=60_000)
    _shift(stack, place, opened, changes=2, asserted=60_000, opened=1)
    body = _get(stack, _coordinator(stack, place), place.day).json()

    signals = {zone["zone_id"]: zone["signals"] for zone in body["zones"]}
    pairs = {
        zone: [(s["signal_code"], s["unchanged"], s["opened_running"]) for s in found]
        for zone, found in signals.items()
    }
    assert pairs[str(still)] == [("GUARDA-1", True, False)]
    assert pairs[str(moved)] == [("GUARDA-1", False, False)]
    assert pairs[str(opened)] == [("GUARDA-1", False, True)]
    assert signals[str(still)][0]["description_es"] == CATALOG["signals"][1]["description_es"]
    # Fuera del periodo no cuenta; sin resumen por turno, no se dice nada.
    after = _get(stack, _coordinator(stack, place), place.day + dt.timedelta(days=1)).json()
    assert all(zone["signals"] == [] for zone in after["zones"])


def test_a_single_occupancy_zone_comes_out_by_day_only(stack: FleetStack) -> None:
    place = _place(stack, single=True)
    zone = place.zones[0]
    _seeded(stack, place, zone)
    who = _coordinator(stack, place)

    summary = _get(stack, who, place.day, zone=zone).json()
    detail = _get(stack, who, place.day, zone=zone, path=DETAIL).json()

    (served,) = summary["zones"]
    assert (served["single_occupancy"], served["aggregation_minutes"]) == (True, 60)
    assert (served["hours"], served["bands"], served["signals"]) == (None, None, None)
    _same_days(summary, detail)
    assert served["totals"]["measured_ms"] == 17_000


def test_the_same_minute_from_two_nodes_is_one_minute(stack: FleetStack) -> None:
    """``m_dos_nodos``: el minuto se une antes de sumar: un recibido, con lo de los dos."""
    place = _place(stack)
    zone = place.zones[0]
    second = uuid.uuid4()
    stack.execute(
        "INSERT INTO identity.node_identity (node_id, organization_id, plant_id, code, status,"
        " created_at) VALUES ($1, $2, $3, $4, 'enrolled', $5)",
        second,
        place.site.organization_id,
        place.plant,
        f"ND-{second.hex[:12].upper()}",
        place.at(0),
    )
    _minute(stack, place, zone, 600, 10_000, running=20_000)
    _minute(stack, place, zone, 600, 4_000, running=30_000, node=second)
    _observation(stack, place, zone, 600.2, 600.8, "false_positive", "discarded")
    who = _coordinator(stack, place)
    summary = _get(stack, who, place.day, zone=zone).json()
    # Lo mismo que el día de la zona, que también une los dos nodos antes de sumar.
    _same_days(summary, _get(stack, who, place.day, zone=zone, path=DETAIL).json())
    totals = summary["zones"][0]["totals"]
    assert (totals["measured_ms"], totals["running_ms"], totals["minutes_received"]) == (
        14_000,
        50_000,
        1,
    )
    assert totals["false_alarm_ms"] == 14_000


def test_a_zone_out_of_scope_is_not_found_and_the_period_is_bounded(stack: FleetStack) -> None:
    place = _place(stack)
    who = _coordinator(stack, place, place.zones[1])
    assert [z["zone_id"] for z in _get(stack, who, place.day).json()["zones"]] == [
        str(place.zones[1])
    ]
    outside = _get(stack, who, place.day, zone=place.zones[0])
    assert (outside.status_code, outside.json()["code"]) == (404, "not_found")
    manager = stack.member(place.site, Role.PLANT_MANAGER)
    assert _get(stack, manager, place.day).status_code == 200
    month = _get(stack, who, place.day - dt.timedelta(days=30), place.day)
    too_long = _get(stack, who, place.day - dt.timedelta(days=31), place.day)
    assert len(month.json()["zones"][0]["days"]) == 31
    assert (too_long.status_code, too_long.json()["code"]) == (400, "period_too_long")
    backwards = _get(stack, who, place.day, place.day - dt.timedelta(days=1))
    assert (backwards.status_code, backwards.json()["code"]) == (400, "invalid_request")
    # Un mes de 5 zonas: lo que cabe con holgura antes de que la consola deje de esperar.
    assert measured_service.MAX_SUMMARY_ZONE_DAYS == 155


def test_too_many_zones_for_the_summary_is_period_too_long(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``m_tope_de_zonas``: el resumen admite más zonas que el día, pero no sin tope."""
    place = _place(stack)
    monkeypatch.setattr(measured_service, "MAX_SUMMARY_ZONE_DAYS", 3)
    who = _coordinator(stack, place)
    assert _get(stack, who, place.day).status_code == 200
    two_days = _get(stack, who, place.day - dt.timedelta(days=1), place.day)
    assert (two_days.status_code, two_days.json()["code"]) == (400, "period_too_long")


def test_several_zones_come_in_one_read_and_never_by_halves(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O-101: ``zone_id`` repetido pide solo esas zonas, con las mismas cifras que cada una por su
    lado; ``m_zonas_a_medias``: con una fuera del alcance, ninguna; y ``m_tope_por_pedidas``: el
    tope cuenta las que se piden, no las que hay."""
    place = _place(stack)
    first, second, third = place.zones
    _seeded(stack, place, first)
    _minute(stack, place, third, 800, 7_000)
    who = _coordinator(stack, place)

    def several(reader: Any, *zones: uuid.UUID) -> httpx.Response:
        day = place.day.isoformat()
        params = [("from", day), ("to", day), *(("zone_id", str(zone)) for zone in zones)]
        return stack.send(reader, "GET", PATH, params=params)

    monkeypatch.setattr(measured_service, "MAX_SUMMARY_ZONE_DAYS", 2)
    assert _get(stack, who, place.day).json()["code"] == "period_too_long"  # son tres
    served = several(who, third, first, third)
    assert served.status_code == 200, served.text
    alone = [_get(stack, who, place.day, zone=zone).json()["zones"][0] for zone in (third, first)]
    assert served.json()["zones"] == alone
    assert several(who, first, second, third).json()["code"] == "period_too_long"
    missing = several(who, first, uuid.uuid4())
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    only = _coordinator(stack, place, second)
    outside = several(only, second, first)
    assert (outside.status_code, outside.json()["code"]) == (404, "not_found")


def test_the_catalogs_are_read_two_at_a_time(
    stack: FleetStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``m_catalogos_sin_tope``: las lecturas del catálogo van a la vez, pero nunca más de
    ``CATALOG_READS_AT_ONCE`` (2): el pool de personas es de 5 conexiones por proceso."""
    place = _place(stack)
    original = measured_service.MeasuredExposure._declared
    now = {"open": 0, "most": 0, "calls": 0}

    async def counted(self: Any, *args: Any) -> Any:
        now["open"] += 1
        now["calls"] += 1
        now["most"] = max(now["most"], now["open"])
        try:
            await asyncio.sleep(0.05)
            return await original(self, *args)
        finally:
            now["open"] -= 1

    monkeypatch.setattr(measured_service.MeasuredExposure, "_declared", counted)
    assert measured_service.CATALOG_READS_AT_ONCE == 2
    assert _get(stack, _coordinator(stack, place), place.day).status_code == 200
    assert (now["calls"], now["most"]) == (3, 2)


# --- rendimiento ---------------------------------------------------------------------------------

ZONES: Final = 5
DAYS: Final = 31


def _month_of_five_zones(stack: FleetStack) -> tuple[Any, dt.date, dt.date]:
    """Cinco zonas de un nodo con todos los minutos de 31 días, con presencia en uno de cada 40,
    sus dos señales y 20 observaciones por zona."""
    site = stack.site(plants=1, zones=ZONES)
    plant = next(iter(site.plants))
    zones = site.plants[plant]
    now = stack.authz.now()
    old = now - dt.timedelta(days=400)
    operator = stack.authz.operator_id
    node = uuid.uuid4()
    stack.execute("UPDATE identity.zone SET created_at = $2 WHERE plant_id = $1", plant, old)
    stack.execute(
        "INSERT INTO identity.node_identity (node_id, organization_id, plant_id, code, status,"
        " created_at) VALUES ($1, $2, $3, $4, 'enrolled', $5)",
        node,
        site.organization_id,
        plant,
        f"ND-{node.hex[:12].upper()}",
        old,
    )
    last = (now.astimezone(dt.UTC) - dt.timedelta(days=2)).date()
    first = last - dt.timedelta(days=DAYS - 1)
    start = dt.datetime.combine(first, dt.time(5), tzinfo=dt.UTC)
    place = Place(site, plant, tuple(zones), node, first)
    for zone in zones:
        common = (site.organization_id, plant, zone)
        stack.execute(
            "INSERT INTO identity.zone_node_assignment (assignment_id, organization_id,"
            " plant_id, zone_id, node_id, assigned_at, assigned_by)"
            " VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, $6)",
            *common,
            node,
            old,
            operator,
        )
        stack.execute(
            "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
            " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
            " payload, envelope, single_occupancy, aggregation_window_minutes, ledger_record_id)"
            " VALUES ($1, $2, $3, 1, $4, $5, 'administrator', 'Catálogo sintético de la zona',"
            " ARRAY['standards'], $6, '{}', false, 60, gen_random_uuid())",
            *common,
            old,
            operator,
            json.dumps(CATALOG),
        )
        stack.execute(
            "INSERT INTO fleet.zone_minute (organization_id, plant_id, zone_id, node_id, minute,"
            " row_id, received_at, catalog_version, running_ms, presence_ms, presence_running_ms,"
            ' entries, "values", heartbeat_id)'
            " SELECT $1, $2, $3, $4, CAST($5 AS timestamptz) + n * interval '1 minute',"
            " gen_random_uuid(),"
            " CAST($5 AS timestamptz) + n * interval '1 minute', 1, 60000, p, p, (p > 0)::int,"
            " '{\"VEL\": 120.0}', gen_random_uuid()"
            " FROM generate_series(0, $6 - 1) AS n,"
            " LATERAL (SELECT CASE WHEN n % 40 = 0 THEN 9000 ELSE 0 END AS p) AS q",
            *common,
            node,
            start,
            DAYS * 1_440,
        )
        for signal_id, code, value in ((RUN, "RUN", 60_000), (GUARD, "GUARDA-1", 0)):
            stack.execute(
                "INSERT INTO fleet.zone_minute_signal (organization_id, plant_id, zone_id,"
                " node_id, minute, row_id, received_at, signal_id, signal_code, value_at_close,"
                " asserted_ms, invalid_ms, changes, asserted_running_ms,"
                " deasserts_while_running)"
                " SELECT $1, $2, $3, $4, CAST($5 AS timestamptz) + n * interval '1 minute',"
                " gen_random_uuid(),"
                " CAST($5 AS timestamptz) + n * interval '1 minute', $7, $8,"
                " CASE WHEN $9 > 0 THEN 'asserted' ELSE 'deasserted' END, $9, 0, 0, 0, 0"
                " FROM generate_series(0, $6 - 1) AS n",
                *common,
                node,
                start,
                DAYS * 1_440,
                signal_id,
                code,
                value,
            )
        for index in range(20):
            offset = index * DAYS * 1_440 // 20
            _observation(stack, place, zone, offset + 0.2, offset + 3.5)
    return _coordinator(stack, place), first, last


@pytest.fixture(scope="module")
def month(stack: FleetStack) -> tuple[Any, dt.date, dt.date]:
    return _month_of_five_zones(stack)


def _timed(stack: FleetStack, who: Any, first: dt.date, last: dt.date, **more: Any) -> Any:
    """La mediana de tres lecturas, tras una primera con la caché de la base fría."""
    _get(stack, who, first, last, **more)
    timings, response = [], None
    for _ in range(3):
        began = WALL_CLOCK.monotonic()
        response = _get(stack, who, first, last, **more)
        timings.append(WALL_CLOCK.monotonic() - began)
    assert response is not None and response.status_code == 200, response
    return statistics.median(timings), response


def test_m_resumen_lento_the_month_of_a_zone_in_less_than_a_second(
    stack: FleetStack, month: tuple[Any, dt.date, dt.date]
) -> None:
    """``m_resumen_lento``: el mes de una zona con todos sus minutos (44 640), por debajo de 150 kB
    por zona y día y con las cifras del minuto a minuto. En el PC del ensayo tarda menos de 1 s
    (unos 950 ms con otro constructor a la vez); el suelo lo pone la seguridad a nivel de fila,
    unos 15 µs por minuto leído (670 ms en un mes). La guarda deja margen para el CI."""
    who, first, last = month
    zones = _get(stack, who, first, last).json()["zones"]
    zone_id = uuid.UUID(zones[0]["zone_id"])
    median, response = _timed(stack, who, first, last, zone=zone_id)
    print(f"\nresumen de una zona, 31 días: {median * 1000:.0f} ms, {len(response.content)} B")
    assert median < 1.5
    (served,) = response.json()["zones"]
    assert served["totals"]["minutes_received"] == DAYS * 1_440
    detail = _get(stack, who, first, last, zone=zone_id, path=DETAIL).json()["zones"][0]
    assert served["totals"] == detail["totals"]
    for day, theirs in zip(served["days"], detail["days"], strict=True):
        assert (day["totals"], day["counts"]) == (theirs["totals"], theirs["counts"])


def test_the_month_of_five_zones_reads_every_minute_once(
    stack: FleetStack, month: tuple[Any, dt.date, dt.date]
) -> None:
    """5 zonas por 31 días (223 200 minutos y el doble de filas de señales, que no se leen). Cada
    minuto pasa una vez por la seguridad a nivel de fila (unos 15 µs por fila en el PC del
    ensayo): el tiempo crece con las zonas. Es una guarda de regresión, no el objetivo de 1 s, que
    pide una tabla resumida por hora (decisión del dueño: sería una migración)."""
    who, first, last = month
    median, response = _timed(stack, who, first, last)
    print(f"\nresumen 5 zonas, 31 días: {median * 1000:.0f} ms, {len(response.content)} B")
    body = response.json()
    assert len(body["zones"]) == ZONES
    assert all(len(zone["days"]) == DAYS for zone in body["zones"])
    received = sum(zone["totals"]["minutes_received"] for zone in body["zones"])
    assert received == ZONES * DAYS * 1_440
    assert len(response.content) < ZONES * DAYS * 1_000
    assert median < 6.0


# --- del ensayo -----------------------------------------------------------------------------------


def _counts_from(stack: FleetStack, zone: uuid.UUID, day: dt.date | None) -> None:
    any_day_counts(stack.execute)
    stack.execute("UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1", zone, day)


def _a139(value: Any) -> Any:
    """``value`` sin la exposición de la serie (``in_zone*``, A-154 E5): lo de A-139."""
    if isinstance(value, dict):
        return {k: _a139(v) for k, v in value.items() if not str(k).startswith("in_zone")}
    if isinstance(value, list):
        return [_a139(v) for v in value]
    return value


def test_a_period_that_crosses_the_date_adds_up_only_from_it(stack: FleetStack) -> None:
    """«Cuenta desde» (A-152): tres días, y la zona cuenta desde el segundo. Sus sumas, sus horas,
    sus franjas, sus señales y sus observaciones son las de los dos últimos; la otra zona del mismo
    nodo, sin fecha, suma los tres. El minuto de las 23:59 es del ensayo y el de las 00:00, no."""
    place = _place(stack)
    dated, plain, _ = place.zones
    after, last = place.day + dt.timedelta(days=1), place.day + dt.timedelta(days=2)
    for zone in (dated, plain):
        _minute(stack, place, zone, 1_439, 1_000)
        _observation(stack, place, zone, 1_439, 1_439.4)
        _minute(stack, place, zone, 1_440, 2_000)
        _observation(stack, place, zone, 1_440.1, 1_440.5)
        _minute(stack, place, zone, 2 * 1_440 + 600, 4_000)
        # La señal solo se movió el día del ensayo.
        _shift(stack, place, zone, changes=3, asserted=60_000)
    who = _coordinator(stack, place)

    def read(path: str = PATH, first: dt.date = place.day, until: dt.date = last) -> dict[str, Any]:
        body = _get(stack, who, first, until, path=path).json()
        return {zone["zone_id"]: zone for zone in body["zones"]} | {"nodes": body["nodes"]}

    without = {path: read(path) for path in (PATH, DETAIL)}
    # Una fecha que todavía no llega no cambia ni una cifra de A-139, ni se dice. La exposición
    # (``in_zone``) sí aparta lo anterior a su instante, haya llegado o no (A-154, E5 y E7: la
    # regla de Proceso): todo el rato es del ensayo y no suma.
    _counts_from(stack, dated, stack.authz.now().date() + dt.timedelta(days=30))
    future = {path: read(path) for path in (PATH, DETAIL)}
    assert _a139(future) == _a139(without)
    for path in (PATH, DETAIL):
        exposure = future[path][str(dated)]["in_zone"]
        assert (exposure["counted_ms"], exposure["observable_ms"]) == (0, 0), path
    _counts_from(stack, dated, after)
    for path in (PATH, DETAIL):
        found = read(path)
        cut, whole = found[str(dated)], found[str(plain)]
        assert whole == without[path][str(plain)], path
        assert cut["counts_from"] == after.isoformat()
        assert [day["day"] for day in cut["days"]] == [after.isoformat(), last.isoformat()]
        assert cut["totals"]["exposure_ms"] == 2_000 + 4_000
        assert cut["totals"]["minutes_expected"] == 2 * 1_440
        assert cut["counts"]["pending"] == 1
        assert whole["totals"]["exposure_ms"] == 7_000 and whole["counts"]["pending"] == 2
        # Lo mismo que pedir solo los días que cuentan.
        alone = read(path, after)[str(dated)]
        assert {key: cut[key] for key in ("totals", "counts", "days")} == {
            key: alone[key] for key in ("totals", "counts", "days")
        }
    summary, alone = read()[str(dated)], read(PATH, after)[str(dated)]
    assert summary == alone
    assert sum(hour["exposure_ms"] for hour in summary["hours"]) == 6_000
    assert sum(band["exposure_ms"] for band in summary["bands"]) == 6_000
    assert summary["signals"] == [] and without[PATH][str(dated)]["signals"] != []


def test_a_period_before_the_date_is_seen_whole(stack: FleetStack) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _minute(stack, place, zone, 600, 1_000)
    _observation(stack, place, zone, 600.1, 600.5)
    who = _coordinator(stack, place)
    after = place.day + dt.timedelta(days=1)
    (before,) = _get(stack, who, place.day, zone=zone).json()["zones"]
    _counts_from(stack, zone, after)
    (found,) = _get(stack, who, place.day, zone=zone).json()["zones"]
    # Lo de A-139 se ve entero; la exposición aparta lo anterior al corte (A-154, E5 y E7).
    assert _a139(found) == _a139({**before, "counts_from": after.isoformat()})
    assert (found["in_zone"]["counted_ms"], found["in_zone"]["observable_ms"]) == (0, 0)
    assert found["totals"]["exposure_ms"] == 1_000 and found["counts"]["pending"] == 1
