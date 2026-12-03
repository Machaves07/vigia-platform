"""El minuto del latido a las tres tablas del minuto contra PostgreSQL 16 real (TASK-631; V3.9).

Sobre ``tests/heartbeat_support.py`` (servicios reales, ``NodeApiGate`` real y la aplicación con la
cadena fija), con un catálogo sintético v2 por zona que declara señales, variables de
``process_context`` y estándares:

- **guardado**: 2 zonas por 3 minutos dejan 6 filas en ``zone_minute``, sus señales con el ``code``
  de esa versión y sus condiciones; los valores como ``{code: número}`` (sin el valor ausente);
  ``area_id`` el de la zona al guardarse (V3.10); ``heartbeat_id`` y ``received_at`` del latido;
  ``payload_summary`` solo con cuántos minutos traía;
- **idempotencia**: el mismo ``heartbeat_id`` o otro latido con los mismos minutos no añaden
  filas (``m_sin_on_conflict``: sin ``ON CONFLICT`` el reenvío idéntico falla); un reenvío con otro
  contenido se descarta con ``conflicting_resend`` y gana el primero (ni una señal nueva se
  cuela); dos latidos simultáneos con el mismo minuto dejan una fila y los dos responden 200;
- **zona no asignada** en el minuto (``m_sin_comprobar_asignacion``): no se guarda, cuenta
  ``zone_not_assigned`` y el latido responde como siempre; antes de la baja de la asignación sí;
- **catálogo**: un ``signal_id``, ``variable_id`` o estándar que no está en la versión citada, o
  una versión que no existe, descartan el minuto con ``catalog_mismatch``;
- **nodo revocado** entre la verificación previa y la transacción: responde ``revoked`` y no
  guarda ningún minuto, todos cuentan ``node_revoked`` (BR-GOB-66, G-1; ``m_sin_guarda_revocado``);
- **reloj adelantado**: un minuto cuyo fin pasa de ``received_at`` más la tolerancia de reloj de
  la ingesta (``min(|offset_ms|, 5 min)``) se descarta con ``clock_ahead``
  (``m_sin_reloj_adelantado``);
- **transacción**: un fallo inyectado al escribir el segundo minuto no deja nada del latido;
- **sin minutos**: un latido de 1.6.x no escribe minutos ni cambia ``payload_summary``;
- **métricas**: ``zone_minutes_ingested_total`` y ``zone_minutes_dropped_total{reason}`` sin nodo,
  zona ni valores (NFR-GOB-13, 25).

Solo datos generados (NFR-CTR-43). Reloj simulado desde la hora de la base (retro 14).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

import pytest

from tests.heartbeat_support import HeartbeatStack, NodeSite, heartbeat_stack
from tests.integration.conftest import PostgresEndpoint

pytestmark = pytest.mark.integration

MINUTE: Final = dt.timedelta(minutes=1)
TEMPERATURE: Final = "TEMP-1"
PRESSURE: Final = "PRES-1"


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[HeartbeatStack]:
    with heartbeat_stack(postgres_endpoint, "heartbeat_zone_minutes") as built:
        yield built


@pytest.fixture(autouse=True)
def _release_instances(stack: HeartbeatStack) -> Iterator[None]:
    yield
    stack.run(stack.release())


@dataclass(frozen=True)
class ZoneCodes:
    """Los identificadores que declara la versión 2 del catálogo de una zona."""

    energy: uuid.UUID
    guard: uuid.UUID
    temperature: uuid.UUID
    pressure: uuid.UUID
    standard: uuid.UUID


@dataclass(frozen=True)
class MinuteSite:
    site: NodeSite
    codes: dict[uuid.UUID, ZoneCodes]
    areas: dict[uuid.UUID, uuid.UUID | None]


def _area(stack: HeartbeatStack, site: NodeSite) -> uuid.UUID:
    area_id = uuid.uuid4()
    now = stack.now()
    stack.execute(
        "INSERT INTO identity.area (area_id, organization_id, plant_id, code, name, created_at,"
        " created_by, updated_at, updated_by) VALUES ($1, $2, $3, $4, 'Área sintética', $5, $6,"
        " $5, $6)",
        area_id,
        site.organization_id,
        site.plant_id,
        f"AR-{secrets.token_hex(6).upper()}",
        now,
        stack.authz.operator_id,
    )
    return area_id


def _set_area(stack: HeartbeatStack, zone: uuid.UUID, area_id: uuid.UUID | None) -> None:
    stack.execute("UPDATE identity.zone SET area_id = $2 WHERE zone_id = $1", zone, area_id)


def _minute_site(stack: HeartbeatStack, zones: int = 2) -> MinuteSite:
    """Nodo con ``zones`` zonas, la v2 del catálogo de cada una con sus códigos y la primera zona
    en un área (las demás sin área)."""
    site = stack.site(zones=zones)
    codes: dict[uuid.UUID, ZoneCodes] = {}
    for zone in site.zones:
        zone_codes = ZoneCodes(*(uuid.uuid4() for _ in range(5)))
        stack.publish_catalog(
            site.organization_id,
            site.plant_id,
            zone,
            site.cameras[zone],
            version=2,
            extra={
                "signals": [
                    {"signal_id": str(zone_codes.energy), "code": "ENERGIA", "role": "energy"},
                    {"signal_id": str(zone_codes.guard), "code": "GUARDA-P1", "role": "guard"},
                ],
                "standards": [{"standard_id": str(zone_codes.standard), "version": 1}],
                "process_context": {
                    "before_ms": 30_000,
                    "variables": [
                        {"variable_id": str(zone_codes.temperature), "code": TEMPERATURE},
                        {"variable_id": str(zone_codes.pressure), "code": PRESSURE},
                    ],
                },
            },
        )
        codes[zone] = zone_codes
    areas: dict[uuid.UUID, uuid.UUID | None] = dict.fromkeys(site.zones)
    first = site.zones[0]
    areas[first] = _area(stack, site)
    _set_area(stack, first, areas[first])
    return MinuteSite(site, codes, areas)


def _stamp(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:00.000Z")


def _closed_minutes(stack: HeartbeatStack, count: int, *, back: int = 0) -> list[dt.datetime]:
    """Los ``count`` minutos cerrados más recientes (``back`` minutos antes), del más antiguo."""
    now = stack.now().astimezone(dt.UTC).replace(second=0, microsecond=0)
    return [now - (back + count - index) * MINUTE for index in range(count)]


def _minute(
    zone: uuid.UUID, codes: ZoneCodes, at: dt.datetime, *, version: int = 2, running: int = 45_000
) -> dict[str, Any]:
    """Un ``ProcessMinute`` coherente (regla (11)) con dos señales, un estándar y dos valores
    (uno sin lectura válida)."""
    return {
        "zone_id": str(zone),
        "catalog_version": version,
        "minute": _stamp(at),
        "values": [
            {"variable_id": str(codes.temperature), "value": 61.5},
            {"variable_id": str(codes.pressure)},
        ],
        "signals": [
            {
                "signal_id": str(codes.energy),
                "value_at_close": "asserted",
                "asserted_ms": 40_000,
                "invalid_ms": 0,
                "changes": 2,
                "asserted_running_ms": 30_000,
                "deasserts_while_running": 1,
            },
            {
                "signal_id": str(codes.guard),
                "value_at_close": "deasserted",
                "asserted_ms": 10_000,
                "invalid_ms": 500,
                "changes": 4,
                "asserted_running_ms": 5_000,
                "deasserts_while_running": 2,
            },
        ],
        "running_ms": running,
        "presence_ms": 30_000,
        "presence_running_ms": 20_000,
        "entries": 3,
        "conditions": [
            {
                "standard_id": str(codes.standard),
                "standard_version": 1,
                "true_ms": 12_000,
                "entries": 1,
            }
        ],
    }


def _body(stack: HeartbeatStack, built: MinuteSite, minutes: list[dict[str, Any]]) -> Any:
    stack.tick()
    return stack.body(built.site, process_minutes=minutes)


def _post_ok(stack: HeartbeatStack, built: MinuteSite, body: Any, instance: Any = None) -> None:
    response = stack.post(built.site, body, instance)
    assert response.status_code == 200, response.text


_ROWS: Final = {
    "zone_minute": "SELECT * FROM fleet.zone_minute WHERE node_id = $1"
    " ORDER BY zone_id, minute, row_id",
    "zone_minute_signal": "SELECT * FROM fleet.zone_minute_signal WHERE node_id = $1"
    " ORDER BY zone_id, minute, row_id",
    "zone_minute_condition": "SELECT * FROM fleet.zone_minute_condition WHERE node_id = $1"
    " ORDER BY zone_id, minute, row_id",
}


def _rows(stack: HeartbeatStack, table: str, node: uuid.UUID) -> list[dict[str, Any]]:
    return [dict(row) for row in stack.fetch(_ROWS[table], node)]


def _minutes(stack: HeartbeatStack, node: uuid.UUID) -> list[dict[str, Any]]:
    return _rows(stack, "zone_minute", node)


def _metrics(stack: HeartbeatStack) -> tuple[Any, Any, Any]:
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    from vigia_platform.shared.observability.metrics import PlatformMetrics

    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    instance = stack.instance(metrics=PlatformMetrics(provider.get_meter("vigia_platform")))
    return reader, provider, instance


def _points(reader: Any) -> dict[str, list[Any]]:
    data = reader.get_metrics_data()
    points: dict[str, list[Any]] = {}
    if data is None:
        return points
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name.startswith("zone_minutes_"):
                    points[metric.name] = list(metric.data.data_points)
    return points


def _dropped(points: dict[str, list[Any]]) -> dict[str, int]:
    return {
        dict(point.attributes)["reason"]: point.value
        for point in points.get("zone_minutes_dropped_total", [])
    }


def _ingested(points: dict[str, list[Any]]) -> int:
    return sum(point.value for point in points.get("zone_minutes_ingested_total", []))


# --- Guardado ------------------------------------------------------------------------------------


def test_two_zones_by_three_minutes_leave_six_rows_with_their_codes_and_area(
    stack: HeartbeatStack,
) -> None:
    built = _minute_site(stack)
    site = built.site
    first, second = site.zones
    instants = _closed_minutes(stack, 3)
    minutes = [_minute(zone, built.codes[zone], at) for zone in site.zones for at in instants]
    body = _body(stack, built, minutes)
    _post_ok(stack, built, body)
    (history,) = stack.history(site.node_id)
    assert history["payload_summary"]["process_minutes"] == 6
    assert "values" not in json.dumps(history["payload_summary"])
    rows = _minutes(stack, site.node_id)
    assert len(rows) == 6
    for row in rows:
        assert row["heartbeat_id"] == uuid.UUID(body["heartbeat_id"])
        assert row["received_at"] == history["received_at"]
        assert row["catalog_version"] == 2
        assert row["area_id"] == built.areas[row["zone_id"]]
        assert json.loads(row["values"]) == {TEMPERATURE: 61.5}
        assert (row["running_ms"], row["presence_ms"], row["presence_running_ms"]) == (
            45_000,
            30_000,
            20_000,
        )
        assert row["organization_id"] == site.organization_id
        assert row["plant_id"] == site.plant_id
    assert {(row["zone_id"], row["minute"]) for row in rows} == {
        (zone, at) for zone in site.zones for at in instants
    }
    signals = _rows(stack, "zone_minute_signal", site.node_id)
    assert len(signals) == 12
    for row in signals:
        codes = built.codes[row["zone_id"]]
        assert (
            row["signal_code"]
            == {codes.energy: "ENERGIA", codes.guard: "GUARDA-P1"}[row["signal_id"]]
        )
        assert row["area_id"] == built.areas[row["zone_id"]]
    guard = [row for row in signals if row["signal_code"] == "GUARDA-P1"]
    assert {
        (r["value_at_close"], r["asserted_ms"], r["invalid_ms"], r["changes"]) for r in guard
    } == {("deasserted", 10_000, 500, 4)}
    conditions = _rows(stack, "zone_minute_condition", site.node_id)
    assert len(conditions) == 6
    assert {
        (row["standard_id"], row["standard_version"], row["true_ms"], row["entries"])
        for row in conditions
    } == {(built.codes[zone].standard, 1, 12_000, 1) for zone in (first, second)}

    # El área es la de la zona al guardarse (V3.10): moverla no reescribe lo guardado.
    moved = _area(stack, site)
    _set_area(stack, first, moved)
    stack.tick(60)
    (later,) = _closed_minutes(stack, 1)
    _post_ok(stack, built, _body(stack, built, [_minute(first, built.codes[first], later)]))
    areas = {
        (row["zone_id"], row["minute"]): row["area_id"] for row in _minutes(stack, site.node_id)
    }
    assert areas[(first, later)] == moved
    assert [area for (zone, at), area in areas.items() if zone == first and at != later] == [
        built.areas[first]
    ] * 3


# --- Idempotencia --------------------------------------------------------------------------------


def test_resending_the_same_minutes_adds_nothing(stack: HeartbeatStack) -> None:
    """Mismo ``heartbeat_id`` (duplicado del latido) u otro latido con los mismos minutos.

    ``m_sin_on_conflict``: el reenvío idéntico en otro latido pasa por la inserción; sin
    ``ON CONFLICT`` la clave única falla y el latido no respondería 200."""
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    minutes = [_minute(zone, built.codes[zone], at) for at in _closed_minutes(stack, 3)]
    body = _body(stack, built, minutes)
    _post_ok(stack, built, body)
    before = (
        _minutes(stack, site.node_id),
        _rows(stack, "zone_minute_signal", site.node_id),
        _rows(stack, "zone_minute_condition", site.node_id),
    )
    stack.tick()
    _post_ok(stack, built, body)  # el mismo heartbeat_id
    _post_ok(stack, built, _body(stack, built, minutes))  # otro latido, mismos minutos
    after = (
        _minutes(stack, site.node_id),
        _rows(stack, "zone_minute_signal", site.node_id),
        _rows(stack, "zone_minute_condition", site.node_id),
    )
    assert after == before
    assert len(after[0]) == 3
    assert {row["heartbeat_id"] for row in after[0]} == {uuid.UUID(body["heartbeat_id"])}
    assert len(stack.history(site.node_id)) == 2


def test_a_resend_with_other_content_is_dropped_and_the_first_wins(stack: HeartbeatStack) -> None:
    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    codes = built.codes[zone]
    (at, fresh) = _closed_minutes(stack, 2)
    original = _minute(zone, codes, at)
    _post_ok(stack, built, _body(stack, built, [original]), instance)
    before = (_minutes(stack, site.node_id), _rows(stack, "zone_minute_signal", site.node_id))
    changed = _minute(zone, codes, at, running=50_000)
    fewer = _minute(zone, codes, at)
    fewer["signals"] = fewer["signals"][:1]
    for resend in (changed, fewer):
        _post_ok(stack, built, _body(stack, built, [resend, _minute(zone, codes, fresh)]), instance)
    after_minutes = _minutes(stack, site.node_id)
    assert [row for row in after_minutes if row["minute"] == at] == before[0]
    assert [row["minute"] for row in after_minutes] == [at, fresh]
    assert [
        row for row in _rows(stack, "zone_minute_signal", site.node_id) if row["minute"] == at
    ] == before[1]
    points = _points(reader)
    assert _dropped(points) == {"conflicting_resend": 2}
    assert _ingested(points) == 2
    provider.shutdown()


def test_two_simultaneous_heartbeats_with_the_same_minute_leave_one_row(
    stack: HeartbeatStack,
) -> None:
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    (at,) = _closed_minutes(stack, 1)
    minute = _minute(zone, built.codes[zone], at)
    _post_ok(stack, built, _body(stack, built, []))  # el primer latido crea la fila del nodo
    first, second = stack.instance(), stack.instance()
    stack.tick()
    bodies = (
        stack.body(site, process_minutes=[minute]),
        stack.body(site, process_minutes=[minute]),
    )

    async def both() -> list[Any]:
        return list(
            await asyncio.gather(
                stack.send(site, bodies[0], first), stack.send(site, bodies[1], second)
            )
        )

    responses = stack.run(both())
    assert [response.status_code for response in responses] == [200, 200]
    rows = _minutes(stack, site.node_id)
    assert len(rows) == 1
    assert str(rows[0]["heartbeat_id"]) in {body["heartbeat_id"] for body in bodies}
    assert len(_rows(stack, "zone_minute_signal", site.node_id)) == 2
    assert len(_rows(stack, "zone_minute_condition", site.node_id)) == 1


# --- Zona no asignada ----------------------------------------------------------------------------


def test_a_minute_of_a_zone_not_assigned_in_that_instant_is_dropped_and_counted(
    stack: HeartbeatStack,
) -> None:
    """``m_sin_comprobar_asignacion``: sin la comprobación, la zona (de la misma planta y ya sin
    asignar) se guardaría."""
    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack)
    site = built.site
    kept, released = site.zones
    before_release, at_release, after_release = _closed_minutes(stack, 3)
    stack.execute(
        "UPDATE identity.zone_node_assignment SET unassigned_at = $3"
        " WHERE node_id = $1 AND zone_id = $2 AND unassigned_at IS NULL",
        site.node_id,
        released,
        at_release,
    )
    other = _minute_site(stack, zones=1)
    foreign = other.site.zones[0]
    minutes = [
        _minute(kept, built.codes[kept], after_release),
        _minute(released, built.codes[released], before_release),  # aún asignada: se guarda
        _minute(released, built.codes[released], at_release),  # [assigned_at, unassigned_at)
        _minute(released, built.codes[released], after_release),
        _minute(foreign, other.codes[foreign], after_release),  # de otro nodo
    ]
    body = _body(stack, built, minutes)
    body["zones"] = [entry for entry in body["zones"] if entry["zone_id"] == str(kept)]
    response = stack.post(site, body, instance)
    assert response.status_code == 200, response.text
    assert {entry["zone_id"] for entry in response.json()["catalog_versions_available"]} == {
        str(kept)
    }
    assert {(row["zone_id"], row["minute"]) for row in _minutes(stack, site.node_id)} == {
        (kept, after_release),
        (released, before_release),
    }
    assert _minutes(stack, other.site.node_id) == []
    (history,) = stack.history(site.node_id)
    assert history["payload_summary"]["process_minutes"] == 5
    points = _points(reader)
    assert _dropped(points) == {"zone_not_assigned": 3}
    assert _ingested(points) == 2
    provider.shutdown()


# --- Catálogo ------------------------------------------------------------------------------------


def test_an_identifier_outside_the_cited_catalog_version_drops_the_minute(
    stack: HeartbeatStack,
) -> None:
    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    codes = built.codes[zone]
    good, *rest = _closed_minutes(stack, 6)
    unknown_signal = _minute(zone, codes, rest[0])
    unknown_signal["signals"][0]["signal_id"] = str(uuid.uuid4())
    unknown_variable = _minute(zone, codes, rest[1])
    unknown_variable["values"][1]["variable_id"] = str(uuid.uuid4())
    other_standard_version = _minute(zone, codes, rest[2])
    other_standard_version["conditions"][0]["standard_version"] = 2
    version_without_signals = _minute(zone, codes, rest[3], version=1)  # la v1 no las declara
    missing_version = _minute(zone, codes, rest[4], version=9)
    minutes = [
        _minute(zone, codes, good),
        unknown_signal,
        unknown_variable,
        other_standard_version,
        version_without_signals,
        missing_version,
    ]
    _post_ok(stack, built, _body(stack, built, minutes), instance)
    assert [row["minute"] for row in _minutes(stack, site.node_id)] == [good]
    assert len(_rows(stack, "zone_minute_signal", site.node_id)) == 2
    points = _points(reader)
    assert _dropped(points) == {"catalog_mismatch": 5}
    assert _ingested(points) == 1
    provider.shutdown()


# --- Nodo revocado (BR-GOB-66, G-1) --------------------------------------------------------------


def test_a_node_revoked_before_the_transaction_stores_no_minute(stack: HeartbeatStack) -> None:
    """``m_sin_guarda_revocado``: sin la guarda, los minutos del nodo revocado se guardarían."""
    from vigia_contracts.models.enumerations import CompatibilityResult
    from vigia_contracts.models.heartbeat import Heartbeat

    from vigia_platform.identity.authz.context import PresentedNode
    from vigia_platform.node_api.certificate_profile import serial_hex

    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    minutes = [_minute(zone, built.codes[zone], at) for at in _closed_minutes(stack, 2)]
    body = _body(stack, built, minutes)

    async def revoke_in_between() -> Any:
        presented = PresentedNode(
            node_id=site.node_id,
            organization_id=site.organization_id,
            plant_id=site.plant_id,
            certificate_serial=serial_hex(site.certificate.serial_number),
        )
        node = await instance.gate.identity.resolve(presented, stack.uuid7())
        # La revocación confirma entre la verificación previa y la transacción del latido.
        await stack.authz.sessions.admin.execute(
            "UPDATE fleet.node_fleet_record SET revoked_at = $2,"
            " revocation_reason_es = 'Equipo retirado por mantenimiento' WHERE node_id = $1",
            site.node_id,
            stack.now(),
        )
        heartbeat = Heartbeat.model_validate_json(json.dumps(body))
        return await instance.service.accept(node, heartbeat, CompatibilityResult.ACCEPTED)

    reply = stack.run(revoke_in_between())
    assert json.loads(reply.content)["revoked"] is True
    assert len(stack.history(site.node_id)) == 1
    assert _minutes(stack, site.node_id) == []
    assert _rows(stack, "zone_minute_signal", site.node_id) == []
    assert _rows(stack, "zone_minute_condition", site.node_id) == []
    points = _points(reader)
    assert _dropped(points) == {"node_revoked": 2}
    assert _ingested(points) == 0
    provider.shutdown()


# --- Reloj adelantado ----------------------------------------------------------------------------


def test_a_minute_ending_after_reception_plus_the_clock_tolerance_is_dropped(
    stack: HeartbeatStack,
) -> None:
    """``m_sin_reloj_adelantado``: sin la comprobación, el minuto futuro quedaría fijado."""
    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    codes = built.codes[zone]
    (closed,) = _closed_minutes(stack, 1)
    current = closed + 2 * MINUTE  # el minuto siguiente al en curso: termina tras recibirse
    ahead = current + 10 * MINUTE
    # Desfase de 12 ms: tolerancia de 12 ms, el minuto siguiente no cabe.
    body = _body(stack, built, [_minute(zone, codes, closed), _minute(zone, codes, current)])
    _post_ok(stack, built, body, instance)
    assert [row["minute"] for row in _minutes(stack, site.node_id)] == [closed]
    # Desfase declarado de 5 min (la cota): el minuto siguiente cabe; 10 min después, no.
    stack.tick()
    late = stack.body(
        site,
        node_clock={"synchronized": True, "offset_ms": 300_000, "source": "ntp_local"},
        process_minutes=[_minute(zone, codes, current), _minute(zone, codes, ahead)],
    )
    _post_ok(stack, built, late, instance)
    assert [row["minute"] for row in _minutes(stack, site.node_id)] == [closed, current]
    points = _points(reader)
    assert _dropped(points) == {"clock_ahead": 2}
    assert _ingested(points) == 2
    provider.shutdown()


def test_a_minute_ending_exactly_at_reception_plus_the_tolerance_is_kept(
    stack: HeartbeatStack,
) -> None:
    """El borde es inclusivo: fin = ``received_at`` + tolerancia se guarda; el minuto siguiente,
    no (la mutación ``>`` → ``>=`` lo descartaría)."""
    from vigia_platform.shared.signing.keys import to_millisecond

    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    codes = built.codes[zone]
    stack.tick()
    received = to_millisecond(stack.now())
    edge = received.astimezone(dt.UTC).replace(second=0, microsecond=0) + MINUTE
    tolerance_ms = int((edge + MINUTE - received) / dt.timedelta(milliseconds=1))
    body = stack.body(
        site,
        node_clock={"synchronized": True, "offset_ms": tolerance_ms, "source": "ntp_local"},
        process_minutes=[_minute(zone, codes, edge), _minute(zone, codes, edge + MINUTE)],
    )
    _post_ok(stack, built, body, instance)
    (history,) = stack.history(site.node_id)
    assert history["received_at"] == received
    assert [row["minute"] for row in _minutes(stack, site.node_id)] == [edge]
    points = _points(reader)
    assert _dropped(points) == {"clock_ahead": 1}
    assert _ingested(points) == 1
    provider.shutdown()


# --- Transacción ---------------------------------------------------------------------------------


class InjectedFailure(Exception):
    """El fallo inyectado al escribir un minuto."""


class FailingSecondInsert:
    """La inserción real de TASK-617 que falla en el segundo minuto (el primero ya escrito)."""

    def __init__(self, stack: HeartbeatStack) -> None:
        from vigia_platform.fleet.adapters.postgres.zone_minute_store import (
            PostgresZoneMinuteStore,
        )

        self._store = PostgresZoneMinuteStore(clock=stack.authz.sessions.clock)
        self.calls = 0

    async def insert(self, transaction: Any, minute: Any) -> bool:
        self.calls += 1
        if self.calls == 2:
            raise InjectedFailure
        return await self._store.insert(transaction, minute)


def test_a_failing_minute_write_leaves_nothing_of_the_heartbeat(stack: HeartbeatStack) -> None:
    from vigia_contracts.models.enumerations import CompatibilityResult
    from vigia_contracts.models.heartbeat import Heartbeat

    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    _post_ok(stack, built, _body(stack, built, []))
    before = (stack.inventory(site.node_id), stack.history(site.node_id), stack.zones(site.node_id))
    failing = FailingSecondInsert(stack)
    instance = stack.instance(zone_minutes=failing)
    minutes = [_minute(zone, built.codes[zone], at) for at in _closed_minutes(stack, 2)]
    heartbeat = Heartbeat.model_validate_json(json.dumps(_body(stack, built, minutes)))
    node = stack.node_scope(site)
    with pytest.raises(InjectedFailure):
        stack.run(instance.service.accept(node, heartbeat, CompatibilityResult.ACCEPTED))
    assert failing.calls == 2
    assert _minutes(stack, site.node_id) == []
    assert _rows(stack, "zone_minute_signal", site.node_id) == []
    after = (stack.inventory(site.node_id), stack.history(site.node_id), stack.zones(site.node_id))
    assert after == before


# --- Latido sin minutos --------------------------------------------------------------------------


def test_a_heartbeat_without_minutes_keeps_its_summary_and_writes_no_minute(
    stack: HeartbeatStack,
) -> None:
    built = _minute_site(stack, zones=1)
    site = built.site
    stack.tick()
    _post_ok(stack, built, stack.body(site))  # 1.6.x: sin el campo
    _post_ok(stack, built, _body(stack, built, []))  # 1.7.0 con el bloque vacío
    old, empty = stack.history(site.node_id)
    assert "process_minutes" not in old["payload_summary"]
    assert empty["payload_summary"] == {**old["payload_summary"], "process_minutes": 0}
    assert _minutes(stack, site.node_id) == []


# --- Métricas ------------------------------------------------------------------------------------


def test_the_minute_metrics_carry_no_node_zone_nor_values(stack: HeartbeatStack) -> None:
    from opentelemetry.sdk.metrics.export import Histogram

    from vigia_platform.fleet.application.zone_minute_ingest import MinuteDropReason

    reader, provider, instance = _metrics(stack)
    built = _minute_site(stack, zones=1)
    site = built.site
    (zone,) = site.zones
    codes = built.codes[zone]
    first, second, third = _closed_minutes(stack, 3)
    mismatch = _minute(zone, codes, second)
    mismatch["signals"][0]["signal_id"] = str(uuid.uuid4())
    foreign = _minute_site(stack, zones=1)
    stray = foreign.site.zones[0]
    minutes = [_minute(zone, codes, first), mismatch, _minute(stray, foreign.codes[stray], third)]
    _post_ok(stack, built, _body(stack, built, minutes), instance)
    _post_ok(
        stack, built, _body(stack, built, [_minute(zone, codes, first, running=50_000)]), instance
    )
    data = reader.get_metrics_data()
    assert data is not None
    names: set[str] = set()
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if not metric.name.startswith("zone_minutes_"):
                    continue
                names.add(metric.name)
                assert not isinstance(metric.data, Histogram), metric.name
                for point in metric.data.data_points:
                    attributes = dict(point.attributes or {})
                    allowed = {"reason"} if metric.name == "zone_minutes_dropped_total" else set()
                    assert set(attributes) == allowed, (metric.name, attributes)
                    text = json.dumps(attributes)
                    for forbidden in (str(site.node_id), str(zone), str(stray), "61.5"):
                        assert forbidden not in text
    assert names == {"zone_minutes_ingested_total", "zone_minutes_dropped_total"}
    points = _points(reader)
    assert set(_dropped(points)) <= {reason.value for reason in MinuteDropReason}
    assert _dropped(points) == {
        "catalog_mismatch": 1,
        "zone_not_assigned": 1,
        "conflicting_resend": 1,
    }
    assert _ingested(points) == 1
    provider.shutdown()
