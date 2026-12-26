"""La exposición de Proceso desde la serie única contra PostgreSQL 16 (A-154, E7; R-EXP-4 a 10;
D3, D9, D11 y D12).

La aplicación real con ``ZoneIndicators`` y un ``ExposureService`` de prueba que da los insumos
del indicador mensual de cada zona (``MonthInputs``): así la prueba fija **la serie** y mira que la
ruta la corte por instante en los turnos de ``fleet.zone_shift_summary`` y la sume por niveles con
el contrato nuevo (``in_zone`` y ``seen_running_ms``), con un solo reloj.

- Un rato de 30 s que cruza las 14:00 deja 10 s en T1 y 20 s en T2 (por instante, D6); el riesgo
  controlado de T3 sale aparte y no suma (D3); la falsa alarma no se queda nada (R-EXP-4).
- Lo visto en marcha sale al lado, con su nombre, igual que antes (``exposure_ms`` obsoleto).
- Una zona sin señal dura es «no calculable» sin cifras (D11) y arrastra el área («suma de las
  zonas», R-EXP-10); una cuyo insumo falla, «sin dato» en la planta, sin cortar la respuesta.
- Todas las lecturas de los insumos llevan el mismo instante (un solo reloj).

Solo datos generados.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from typing import Any, Final

import pytest

from tests.fleet_http_support import FleetStack, fleet_stack
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_zone_minutes_routes import (
    BOGOTA,
    Place,
    _coordinator,
    _gachancipa_shifts,
    _indicators,
    _place,
    _shift,
    _shifts,
)
from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span
from vigia_platform.accreditation.exposure.service import ExposureInputMissing, MonthInputs
from vigia_platform.catalog.adapters.postgres.catalog_query import PostgresCatalogQuery
from vigia_platform.fleet.adapters.http.zone_minutes import ZONE_INDICATORS_STATE_KEY
from vigia_platform.fleet.application.zone_indicators import ZoneIndicators
from vigia_platform.loop.calendar import month_bounds
from vigia_platform.loop.detail_codes import LoopDetailCode
from vigia_platform.shared.context import ScopeContext

pytestmark = pytest.mark.integration

_SECOND: Final = dt.timedelta(seconds=1)


class _Exposure:
    """Los insumos del mensual de cada zona: episodios fijados por la prueba, todo observable."""

    def __init__(self) -> None:
        self.episodes: dict[uuid.UUID, tuple[EpisodeInput, ...]] = {}
        self.blind: set[uuid.UUID] = set()
        self.broken: set[uuid.UUID] = set()
        self.clocks: list[dt.datetime | None] = []
        self.timezone = "America/Bogota"

    async def month_inputs(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: str,
        *,
        now: dt.datetime | None = None,
    ) -> MonthInputs:
        self.clocks.append(now)
        if zone_id in self.broken:
            raise ExposureInputMissing(LoopDetailCode.GATE_STATE_UNAVAILABLE)
        assert now is not None
        start, end = month_bounds(self.timezone, period)
        blind = zone_id in self.blind
        return MonthInputs(
            zone_id=zone_id,
            plant_id=uuid.UUID(int=0),
            timezone=self.timezone,
            period=period,
            start=start,
            end=end,
            now=now,
            not_computable_reason_es="Sin señal dura declarada" if blind else None,
            episodes=() if blind else self.episodes.get(zone_id, ()),
            observable=() if blind else (Span(start, min(end, now)),),
            revoked=(),
            counts_from=None,
            counts_from_day=None,
            trial_subjects=frozenset(),
            losses=(),
            threshold_percent=80,
            single_occupancy=False,
            window_minutes=60,
        )


@pytest.fixture(scope="module")
def exposure() -> _Exposure:
    return _Exposure()


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint, exposure: _Exposure) -> Iterator[FleetStack]:
    with fleet_stack(postgres_endpoint, "process_in_zone") as built:
        setattr(
            built.app.state,
            ZONE_INDICATORS_STATE_KEY,
            ZoneIndicators(
                database=built.database,
                authorizer=built.authz.authorizer,
                catalog=PostgresCatalogQuery(built.database),
                clock=built.authz.sessions.clock,
                exposure=exposure,
            ),
        )
        yield built


def _local(place: Place, hour: int, minute: int = 0, second: int = 0) -> dt.datetime:
    moment = dt.datetime.combine(place.day, dt.time(hour, minute, second), tzinfo=BOGOTA)
    return moment.astimezone(dt.UTC)


def _episode(name: str, entered: dt.datetime, seconds: int, outcome: str | None) -> EpisodeInput:
    seen = entered + seconds * _SECOND
    return EpisodeInput(
        episode_id=uuid.uuid5(uuid.NAMESPACE_URL, f"vigia/process-in-zone/{name}"),
        family="coexistence",
        tier="tier_1",
        started_at=entered,
        ended_at=seen + 3 * _SECOND,
        last_seen_at=seen,
        classification_outcome=outcome,
    )


def _in_zone(totals: dict[str, Any]) -> tuple[Any, ...]:
    found = totals["in_zone"]
    return (
        found["status"],
        found["confirmed_ms"],
        found["pending_ms"],
        found["controlled_ms"],
        found["counted_ms"],
        found["zones"],
    )


def test_process_cuts_the_series_by_instant_and_keeps_the_seen_running_apart(
    stack: FleetStack, exposure: _Exposure
) -> None:
    place = _place(stack)
    zone = place.zones[0]
    _shifts(stack, place, zone, exposure=9_000)
    exposure.episodes[zone] = (
        _episode("crossing", _local(place, 13, 59, 50), 30, "confirmed"),
        _episode("false-alarm", _local(place, 13, 59, 40), 60, "false_positive"),
        _episode("controlled", _local(place, 23), 30, "controlled_risk"),
        _episode("pending", _local(place, 23, 0, 10), 5, None),
    )
    who = _coordinator(stack, place)
    exposure.clocks.clear()

    by_shift = _indicators(stack, who, "zone", zone, place, "shift")
    assert by_shift.status_code == 200, by_shift.text
    groups = by_shift.json()["groups"]
    assert [(g["shift_label"], _in_zone(g["totals"])) for g in groups] == [
        ("06:00-14:00", ("computed", 10_000, 0, 0, 10_000, 1)),
        ("14:00-22:00", ("computed", 20_000, 0, 0, 20_000, 1)),
        # El riesgo controlado se queda los 5 s del pendiente que solapa: va primero el que suma.
        ("22:00-06:00", ("computed", 0, 5_000, 25_000, 5_000, 1)),
    ]
    # Lo visto en marcha, al lado y con su nombre (y con el nombre de antes, obsoleto).
    assert [g["totals"]["seen_running_ms"] for g in groups] == [9_000, 9_000, 9_000]
    assert [g["totals"]["exposure_ms"] for g in groups] == [9_000, 9_000, 9_000]
    # Un solo reloj: todas las lecturas de los insumos con el mismo instante.
    assert exposure.clocks and len(set(exposure.clocks)) == 1

    (day,) = _indicators(stack, who, "zone", zone, place, "day").json()["groups"]
    assert _in_zone(day["totals"]) == ("computed", 30_000, 5_000, 25_000, 35_000, 1)
    assert day["totals"]["in_zone"]["in_progress"] is False
    observable = day["totals"]["in_zone"]["observable_ms"]
    assert observable == 24 * 3_600_000
    assert day["totals"]["in_zone"]["ratio"] == 35_000 / observable
    (month,) = _indicators(stack, who, "zone", zone, place, "month").json()["groups"]
    assert month["totals"]["in_zone"] == day["totals"]["in_zone"]


def test_without_hard_signal_or_an_input_the_exposure_has_no_figure_and_the_rest_is_served(
    stack: FleetStack, exposure: _Exposure
) -> None:
    place = _place(stack)
    counted, blind, broken = place.zones
    for zone in (counted, blind):
        _shifts(stack, place, zone, exposure=1_000)
    for code, start in _gachancipa_shifts(place.day):  # la zona sin área
        _shift(stack, place, broken, place.day, code, start, area=None, exposure=1_000, true_ms=0)
    exposure.episodes[counted] = (_episode("seen", _local(place, 10), 12, "confirmed"),)
    exposure.blind.add(blind)
    exposure.broken.add(broken)
    who = _coordinator(stack, place)

    (area,) = _indicators(stack, who, "area", place.area_a, place, "day").json()["groups"]
    # D11 y R-EXP-10: el área es la suma de sus zonas y una sin señal dura la deja sin cifra.
    assert _in_zone(area["totals"]) == ("not_computable", None, None, None, None, 2)
    parts = {part["id"]: _in_zone(part["totals"]) for part in area["parts"]}
    assert parts == {
        str(counted): ("computed", 12_000, 0, 0, 12_000, 1),
        str(blind): ("not_computable", None, None, None, None, 1),
    }
    # Lo de máquina se sirve igual.
    assert area["totals"]["seen_running_ms"] == 2 * 3_000

    response = _indicators(stack, who, "plant", place.plant, place, "day")
    assert response.status_code == 200, response.text
    (plant,) = response.json()["groups"]
    assert plant["totals"]["in_zone"]["status"] == "unavailable"
    assert plant["totals"]["in_zone"]["counted_ms"] is None
    by_id = {part["id"]: part["totals"]["in_zone"]["status"] for part in plant["parts"]}
    assert by_id == {str(place.area_a): "not_computable", str(broken): "unavailable"}
    assert plant["totals"]["seen_running_ms"] == 3 * 3_000
