"""Las lecturas de la serie única para Métricas y el historial, sin base (A-154, E5).

- ``read_in_zone``: los meses con el mismo cálculo que el indicador mensual; un insumo que falta
  deja la zona sin ninguna cifra (``unavailable``), y un mes anterior al alta o que aún no empieza
  no tiene nada observable (``partial``, nunca un cero completo);
- los meses que pide Métricas: los de los días, el del final de la última ventana unipersonal y los
  de las observaciones que se listan;
- ``ControlledDaysFromSeries`` y ``ClosedFindingsService``: el riesgo controlado de cada día del
  historial es el de la serie, solo en zonas que no son unipersonales.

Solo datos sintéticos; reloj fijo.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import pytest

from tests.factories import make_context
from vigia_platform.accreditation.detail_codes import AccreditationDetailCode
from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span
from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposurePeriodInvalid,
    MonthInputs,
)
from vigia_platform.accreditation.measured import service as measured_service
from vigia_platform.accreditation.measured.compute import ObservationInput
from vigia_platform.accreditation.measured.controlled_days import ControlledDaysFromSeries
from vigia_platform.accreditation.measured.in_zone import (
    InZoneStatus,
    ZoneInZone,
    observation_figures,
    period_figures,
    single_day_in_zone,
)
from vigia_platform.accreditation.measured.repository import ZonePlace
from vigia_platform.accreditation.measured.service import read_in_zone
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.loop.application.history import ClosedFindingsService
from vigia_platform.loop.calendar import month_bounds
from vigia_platform.loop.domain.episode_time_in_zone import EpisodeFacts
from vigia_platform.loop.domain.zone_exposure import EpisodeState, to_ms

TZ: Final = "America/Bogota"
ZONE_INFO: Final = ZoneInfo(TZ)
ZONE: Final = uuid.UUID(int=0xE5)
PLANT: Final = uuid.UUID(int=0xE6)
NOW: Final = datetime(2026, 12, 20, 12, tzinfo=UTC)
_DAY = timedelta(days=1)


def _local(day: date, hour: int = 0, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE_INFO).astimezone(UTC)


def _inputs(period: str, episodes: Sequence[EpisodeInput] = (), threshold: int = 70) -> MonthInputs:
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
        observable=(Span(start, max(start, min(end, NOW))),),
        revoked=(),
        counts_from=None,
        counts_from_day=None,
        trial_subjects=frozenset(),
        losses=(),
        threshold_percent=threshold,
        single_occupancy=False,
        window_minutes=60,
    )


class _Exposure:
    """``month_inputs`` guionado: cada mes da sus insumos o lanza lo que se le diga."""

    def __init__(self, answers: Mapping[str, MonthInputs | Exception]) -> None:
        self.answers = answers
        self.asked: list[tuple[str, datetime | None]] = []

    async def month_inputs(
        self, context: Any, zone_id: uuid.UUID, period: str, *, now: datetime | None = None
    ) -> MonthInputs:
        self.asked.append((period, now))
        answer = self.answers[period]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _read(exposure: _Exposure, months: Sequence[str]) -> Any:
    return asyncio.run(
        read_in_zone(exposure, make_context(), zone_id=ZONE, timezone=TZ, months=months, now=NOW)
    )


def test_a_missing_input_leaves_the_zone_without_any_figure() -> None:
    exposure = _Exposure(
        {
            "2026-11": _inputs("2026-11"),
            "2026-12": ExposureInputMissing(AccreditationDetailCode.COVERAGE_UNAVAILABLE),
        }
    )
    zone = _read(exposure, ["2026-12", "2026-11"])
    assert (zone.months, zone.missing) == ((), "accreditation_coverage_unavailable")
    # Ni el mes que sí se leyó da cifras: nunca una parte como si fuera el todo.
    start = _local(date(2026, 11, 10))
    figures = period_figures(zone, start, start + _DAY, NOW)
    assert figures.status is InZoneStatus.UNAVAILABLE
    assert (figures.confirmed_ms, figures.counted_ms, figures.observable_ms) == (None, None, None)
    # Un solo reloj: el de la lectura.
    assert {now for _, now in exposure.asked} == {NOW}


def test_a_zone_that_cannot_be_found_is_unavailable() -> None:
    zone = _read(_Exposure({"2026-12": ResourceNotFound()}), ["2026-12"])
    assert (zone.months, zone.missing) == ((), "zone_not_found")


def test_a_month_before_the_zone_existed_has_nothing_observable() -> None:
    exposure = _Exposure(
        {"2026-11": ExposurePeriodInvalid(), "2026-12": _inputs("2026-12", threshold=70)}
    )
    zone = _read(exposure, ["2026-11", "2026-12"])
    assert zone.missing is None
    assert [month.part.span.start for month in zone.months] == [
        month_bounds(TZ, "2026-11")[0],
        month_bounds(TZ, "2026-12")[0],
    ]
    start = _local(date(2026, 11, 10))
    figures = period_figures(zone, start, start + _DAY, NOW)
    # Nada observable, con el umbral de la planta: parcial, nunca un cero completo.
    assert (figures.status, figures.counted_ms, figures.observable_ms) == (
        InZoneStatus.PARTIAL,
        0,
        0,
    )
    assert figures.threshold_percent == 70


def test_without_any_month_read_the_threshold_still_says_partial() -> None:
    zone = _read(_Exposure({"2027-01": ExposurePeriodInvalid()}), ["2027-01"])
    start = _local(date(2027, 1, 5))
    assert period_figures(zone, start, start + _DAY, NOW).status is InZoneStatus.PARTIAL


def test_the_months_of_a_single_occupancy_tail_and_of_the_listed_observations() -> None:
    last = date(2026, 11, 30)
    # La última ventana de 8 h del 30-11 termina el 01-12: se lee también diciembre.
    assert measured_service._day_months([last], TZ, 480) == {"2026-11", "2026-12"}
    assert measured_service._day_months([last], TZ, 0) == {"2026-11"}
    place = ZonePlace(ZONE, PLANT, None, TZ, _local(date(2026, 1, 1)))
    crossing = ObservationInput(
        finding_state_id=None,
        started_at=_local(last, 23, 59),
        ended_at=_local(last + _DAY, 0, 1),
        condition_ms=0,
        standard_id=uuid.UUID(int=7),
        standard_version=1,
        lifecycle_state="received",
        outcome=None,
    )
    # Una de otro día (del 31-10 al 01-11) no se lista el 30-11: su mes no se lee.
    earlier = dataclasses.replace(
        crossing,
        started_at=_local(date(2026, 10, 31), 23, 59),
        ended_at=_local(date(2026, 11, 1), 0, 1),
    )
    read: Any = measured_service._Read(
        minutes={},
        observations={ZONE: [earlier, crossing]},
        signals=None,
        active={},
        bands={},
        windows={},
    )
    assert measured_service._report_months(place, [last], read) == {"2026-11", "2026-12"}
    # En una zona unipersonal no hay cifra por observación: solo los días y su ventana.
    long = dataclasses.replace(crossing, started_at=_local(date(2026, 11, 10), 23))
    single = measured_service._Read(
        minutes={},
        observations={ZONE: [long]},
        signals=None,
        active={},
        bands={},
        windows={ZONE: 60},
    )
    assert measured_service._report_months(place, [date(2026, 11, 10)], single) == {"2026-11"}
    # Revisión del PR 443 (M14): la última ventana unipersonal de 8 h del 30-11 termina en
    # diciembre, y ese mes se lee también desde el día.
    wide = dataclasses.replace(single, windows={ZONE: 480})
    assert measured_service._report_months(place, [last], wide) == {"2026-11", "2026-12"}


def _controlled(day: date, hour: int, seconds: int) -> EpisodeInput:
    entered = _local(day, hour)
    return EpisodeInput(
        episode_id=uuid.uuid5(ZONE, f"{day}-{hour}"),
        family="coexistence",
        tier="tier_1",
        started_at=entered,
        ended_at=entered + timedelta(seconds=seconds + 2),
        last_seen_at=entered + timedelta(seconds=seconds),
        classification_outcome="controlled_risk",
    )


def test_the_controlled_days_are_the_series_cut_at_the_plant_midnight() -> None:
    """D3 y R-EXP-6: lo controlado de un caso que cruza la medianoche de la planta va a cada día
    por el instante en que pasó, no al día en que empezó."""
    first = date(2026, 12, 10)
    crossing = EpisodeInput(
        episode_id=uuid.UUID(int=0xC0),
        family="dwell",
        tier="tier_1",
        started_at=_local(first + _DAY) - timedelta(seconds=20),
        ended_at=_local(first + _DAY) + timedelta(seconds=32),
        last_seen_at=_local(first + _DAY) + timedelta(seconds=30),
        classification_outcome="controlled_risk",
    )
    exposure = _Exposure({"2026-12": _inputs("2026-12", [_controlled(first, 9, 15), crossing])})
    port = ControlledDaysFromSeries(exposure)
    found = asyncio.run(
        port.controlled_by_day(
            make_context(), zone_id=ZONE, timezone=TZ, days=[first, first + _DAY], now=NOW
        )
    )
    assert found == {first: 15_000 + 20_000, first + _DAY: 30_000}
    assert (
        asyncio.run(
            port.controlled_by_day(make_context(), zone_id=ZONE, timezone=TZ, days=[], now=NOW)
        )
        == {}
    )


class _Port:
    def __init__(self) -> None:
        self.asked: list[tuple[uuid.UUID, str, tuple[date, ...], datetime]] = []
        self.trial: list[date | None] = []

    async def controlled_by_day(
        self,
        context: Any,
        *,
        zone_id: uuid.UUID,
        timezone: str,
        days: Sequence[date],
        now: datetime,
        trial_until: date | None = None,
    ) -> Mapping[date, int | None]:
        self.asked.append((zone_id, timezone, tuple(days), now))
        self.trial.append(trial_until)
        return {day: day.day * 1000 for day in days}


def test_the_history_asks_the_series_only_for_zones_that_are_not_single_occupancy() -> None:
    other = uuid.UUID(int=0xE7)
    rows = [
        {
            "zone_id": str(ZONE),
            "timezone": TZ,
            "day": "2026-12-11",
            "single_occupancy": False,
            "counts_from": "2027-01-01",
        },
        {
            "zone_id": str(ZONE),
            "timezone": TZ,
            "day": "2026-12-10",
            "single_occupancy": False,
            "counts_from": "2027-01-01",
        },
        {"zone_id": str(other), "timezone": TZ, "day": "2026-12-10", "single_occupancy": True},
    ]
    port = _Port()
    service = ClosedFindingsService(
        database=None,  # type: ignore[arg-type]
        authorizer=None,  # type: ignore[arg-type]
        controlled=port,
    )
    found = asyncio.run(service._controlled_days(make_context(), rows, NOW))
    assert found == {(ZONE, date(2026, 12, 11)): 11_000, (ZONE, date(2026, 12, 10)): 10_000}
    assert port.asked == [(ZONE, TZ, (date(2026, 12, 10), date(2026, 12, 11)), NOW)]
    # El día desde el que cuenta la zona, haya llegado o no: aparta el ensayo como Proceso.
    assert port.trial == [date(2027, 1, 1)]
    # Sin el puerto (pruebas de las listas): «sin dato», nunca 0.
    plain = ClosedFindingsService(database=None, authorizer=None)  # type: ignore[arg-type]
    assert asyncio.run(plain._controlled_days(make_context(), rows, NOW)) == {}


def test_a_period_whose_months_were_not_read_has_no_figure() -> None:
    """Un periodo que pasa de los meses leídos no da una parte como si fuera el todo."""
    zone = _read(_Exposure({"2026-11": _inputs("2026-11")}), ["2026-11"])
    last = _local(date(2026, 11, 30))
    assert period_figures(zone, last, last + _DAY, NOW).status is InZoneStatus.COMPUTED
    crossing = period_figures(zone, last, last + 2 * _DAY, NOW)
    assert crossing.status is InZoneStatus.UNAVAILABLE
    assert crossing.counted_ms is None


def test_the_percentage_counts_from_the_day_the_zone_counts() -> None:
    """D8: lo observable del mes es desde ``counts_from``; antes, nada (la cifra no cambia)."""
    inputs = _inputs("2026-11")
    cut = _local(date(2026, 11, 15))
    month = measured_service.in_zone_month(
        dataclasses.replace(inputs, counts_from=cut, counts_from_day=date(2026, 11, 15))
    )
    start, _ = month_bounds(TZ, "2026-11")
    assert month.observable[0][0] == to_ms(cut)
    zone = ZoneInZone(months=(month,))
    before = period_figures(zone, _local(date(2026, 11, 10)), _local(date(2026, 11, 11)), NOW)
    assert (before.observable_ms, before.counted_ms) == (0, 0)
    assert start < cut


def test_months_with_a_gap_never_cover_a_period() -> None:
    """Noviembre y enero leídos, diciembre no: un periodo de los tres no tiene cifra."""
    exposure = _Exposure({"2026-11": _inputs("2026-11"), "2027-01": _inputs("2027-01")})
    zone = _read(exposure, ["2026-11", "2027-01"])
    start = _local(date(2026, 11, 30))
    end = _local(date(2027, 1, 2))
    assert period_figures(zone, start, end, NOW).status is InZoneStatus.UNAVAILABLE


def test_an_empty_period_is_an_error() -> None:
    zone = _read(_Exposure({"2026-11": _inputs("2026-11")}), ["2026-11"])
    start = _local(date(2026, 11, 10))
    with pytest.raises(ValueError, match="vacío"):
        period_figures(zone, start, start, NOW)


def test_a_single_occupancy_window_past_the_months_read_has_no_figure() -> None:
    """La última ventana de 8 h del 30-11 pasa a diciembre, que no se leyó: el día no da una parte
    como si fuera el todo."""
    zone = _read(_Exposure({"2026-11": _inputs("2026-11")}), ["2026-11"])
    last = date(2026, 11, 30)
    found = single_day_in_zone(
        zone,
        start=_local(last),
        end=_local(last + _DAY),
        window_minutes=480,
        closed_before=NOW,
        now=NOW,
    )
    assert found.figures.status is InZoneStatus.UNAVAILABLE
    assert (found.figures.counted_ms, found.windows) == (None, ())
    # Con diciembre leído, sí.
    both = _read(
        _Exposure({"2026-11": _inputs("2026-11"), "2026-12": _inputs("2026-12")}),
        ["2026-11", "2026-12"],
    )
    found = single_day_in_zone(
        both,
        start=_local(last),
        end=_local(last + _DAY),
        window_minutes=480,
        closed_before=NOW,
        now=NOW,
    )
    assert found.figures.status is InZoneStatus.COMPUTED


def test_an_observation_without_all_its_months_read_has_no_figure() -> None:
    """Revisión del PR 443 (M10): la cifra de una observación que cruza a un mes que no se leyó
    queda por calcular; nunca la parte de un mes como si fuera toda."""
    zone = _read(_Exposure({"2026-11": _inputs("2026-11")}), ["2026-11"])
    crossing = EpisodeFacts(
        episode_id=uuid.UUID(int=0xC1),
        family="coexistence",
        tier="tier_1",
        state=EpisodeState.CONFIRMED,
        trial=False,
        started_at=_local(date(2026, 11, 30), 23, 59),
        ended_at=_local(date(2026, 12, 1), 0, 1),
        continues_open=False,
        closing_wait_ms=2_000,
    )
    inside = dataclasses.replace(
        crossing,
        episode_id=uuid.UUID(int=0xC2),
        started_at=_local(date(2026, 11, 30), 12),
        ended_at=_local(date(2026, 11, 30), 12, 1),
    )
    found = observation_figures(zone, [crossing, inside])
    assert set(found) == {inside.episode_id}


def test_a_single_occupancy_window_before_the_cut_is_trial() -> None:
    """A-152 en una zona unipersonal (como Proceso): una ventana es del ensayo por su inicio. La
    que empieza antes del corte no suma y sale en ``trial_ms``; la de después, suma."""
    day = date(2026, 11, 10)
    before = EpisodeInput(
        episode_id=uuid.UUID(int=0xD1),
        family="coexistence",
        tier="tier_1",
        started_at=_local(day, 9, 10),
        ended_at=_local(day, 9, 10) + timedelta(seconds=22),
        last_seen_at=_local(day, 9, 10) + timedelta(seconds=20),
        classification_outcome="confirmed",
    )
    after = dataclasses.replace(
        before,
        episode_id=uuid.UUID(int=0xD2),
        started_at=_local(day, 15, 10),
        ended_at=_local(day, 15, 10) + timedelta(seconds=32),
        last_seen_at=_local(day, 15, 10) + timedelta(seconds=30),
    )
    zone = _read(_Exposure({"2026-11": _inputs("2026-11", [before, after])}), ["2026-11"])
    cut = dataclasses.replace(zone, trial_before=_local(day, 12))
    found = single_day_in_zone(
        cut,
        start=_local(day),
        end=_local(day + _DAY),
        window_minutes=60,
        closed_before=NOW,
        now=NOW,
    )
    assert (found.figures.counted_ms, found.figures.trial_ms) == (30_000, 20_000)
    assert sum(w.totals.confirmed_ms for w in found.windows) == 30_000
