"""Piezas de A-154, E7 sin base: la cifra del detalle en una zona unipersonal, el tiempo en zona
que cruza al asistente, los meses que lee Proceso y el estado de una fila.

- ``detail_figure``: el detalle da el tiempo en zona; en una zona unipersonal, ninguna cifra
  (R-EXP-9, D4).
- ``build_context``: el tiempo en zona del contexto congelado sale hacia el asistente, en su campo
  de la lista cerrada, y las instrucciones dicen que la exposición que se cita es esa.
- ``zone_months``: un mes que no empezó o anterior al alta no tiene nada (calculado y vacío); uno
  sin señal dura, «no calculable»; uno cuyo insumo falla, «sin dato»; todos con el mismo reloj.
- ``row_in_zone``: parcial bajo el umbral de cobertura y «en curso, hasta ahora».

Solo datos sintéticos.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.anthropic_support import ZONE_CONTEXT
from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span
from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposurePeriodInvalid,
    MonthInputs,
)
from vigia_platform.catalog.domain.ports import PortLimitExceeded, PortQueryInvalid
from vigia_platform.fleet.application.indicators import InZoneStatus, SeriesMonth, row_in_zone
from vigia_platform.fleet.application.zone_indicators import zone_months
from vigia_platform.loop.assistant.context import SYSTEM_INSTRUCTIONS_ES, build_context
from vigia_platform.loop.calendar import month_bounds
from vigia_platform.loop.detail_codes import LoopDetailCode
from vigia_platform.loop.domain.episode_time_in_zone import detail_figure
from vigia_platform.loop.domain.zone_exposure import to_ms
from vigia_platform.shared.context import ScopeContext

_TZ = "America/Bogota"
_ZONE = uuid.uuid5(uuid.NAMESPACE_URL, "vigia/a154-e7/zone")
_NOW = datetime(2026, 11, 20, 15, tzinfo=UTC)


def test_the_detail_gives_no_figure_in_a_single_occupancy_zone() -> None:
    assert detail_figure(38_200, single_occupancy=False) == 38_200
    assert detail_figure(38_200, single_occupancy=True) is None
    assert detail_figure(0, single_occupancy=False) == 0


def test_the_time_in_zone_crosses_to_the_assistant_in_its_closed_field() -> None:
    context = {
        **ZONE_CONTEXT,
        "episode_durations": {
            "time_in_zone_ms": 38_200,
            "time_in_zone_approximate": True,
            "episode_ms": 68_200,
            "condition_ms": 19_900,
            "single_occupancy": False,
        },
    }
    built = build_context(context, request_id=uuid.uuid4(), anchor_record_id=None)
    durations = built.context.finding.durations
    assert (durations.time_in_zone_ms, durations.episode_ms, durations.condition_ms) == (
        38_200,
        68_200,
        19_900,
    )
    dumped = built.context.model_dump(mode="json")["finding"]["durations"]
    # Lo demás del contexto (aproximado, unipersonal) no sale: lista cerrada.
    assert set(dumped) == {"time_in_zone_ms", "episode_ms", "condition_ms"}
    # Un contexto anterior a E7 sigue componiéndose, sin tiempo en zona.
    old = build_context(ZONE_CONTEXT, request_id=uuid.uuid4(), anchor_record_id=None)
    assert old.context.finding.durations.time_in_zone_ms is None
    assert "time_in_zone_ms" in SYSTEM_INSTRUCTIONS_ES
    assert "episode_ms incluye la espera de cierre" in SYSTEM_INSTRUCTIONS_ES


class _Exposure:
    def __init__(self, behaviour: dict[str, Any]) -> None:
        self.behaviour = behaviour
        self.clocks: list[datetime | None] = []

    async def month_inputs(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: str,
        *,
        now: datetime | None = None,
    ) -> MonthInputs:
        self.clocks.append(now)
        found = self.behaviour[period]
        if isinstance(found, Exception):
            raise found
        start, end = month_bounds(_TZ, period)
        return MonthInputs(
            zone_id=zone_id,
            plant_id=uuid.UUID(int=0),
            timezone=_TZ,
            period=period,
            start=start,
            end=end,
            now=_NOW,
            not_computable_reason_es=None if found == "computed" else "Sin señal dura",
            episodes=(
                EpisodeInput(
                    episode_id=uuid.UUID(int=7),
                    family="coexistence",
                    tier="tier_1",
                    started_at=start + timedelta(hours=10),
                    ended_at=start + timedelta(hours=10, seconds=33),
                    last_seen_at=start + timedelta(hours=10, seconds=30),
                    classification_outcome="confirmed",
                ),
            )
            if found == "computed"
            else (),
            observable=(Span(start, end),) if found == "computed" else (),
            revoked=(),
            counts_from=None,
            counts_from_day=None,
            trial_subjects=frozenset(),
            losses=(),
            threshold_percent=80,
            single_occupancy=False,
            window_minutes=60,
        )


@pytest.mark.parametrize(
    ("behaviour", "statuses"),
    [
        ({"2026-10": "computed", "2026-11": "computed"}, ["computed", "computed"]),
        ({"2026-10": ExposurePeriodInvalid(), "2026-11": "computed"}, ["computed", "computed"]),
        ({"2026-10": "blind", "2026-11": "computed"}, ["not_computable", "computed"]),
        (
            {
                "2026-10": ExposureInputMissing(LoopDetailCode.GATE_STATE_UNAVAILABLE),
                "2026-11": "computed",
            },
            ["unavailable", "computed"],
        ),
    ],
)
def test_the_months_of_process_with_one_clock(
    behaviour: dict[str, Any], statuses: list[str]
) -> None:
    exposure = _Exposure(behaviour)
    start = datetime(2026, 10, 31, 11, tzinfo=UTC)
    months = asyncio.run(
        zone_months(
            exposure,
            ScopeContext.__new__(ScopeContext),
            _ZONE,
            _TZ,
            start,
            start + timedelta(days=2),
            _NOW,
        )
    )
    assert [month.status.value for month in months] == statuses
    assert exposure.clocks == [_NOW, _NOW]
    # Un mes que no se pudo leer como «no empezó» queda calculado y vacío: no inventa nada.
    if isinstance(behaviour["2026-10"], ExposurePeriodInvalid):
        assert months[0].series == ()


def test_a_row_under_the_coverage_threshold_is_partial_and_one_not_ended_is_in_progress() -> None:
    start = datetime(2026, 11, 10, 11, tzinfo=UTC)
    end = start + timedelta(hours=8)
    half = SeriesMonth(
        start=start - timedelta(days=9),
        end=end + timedelta(days=20),
        status=InZoneStatus.COMPUTED,
        observable=((to_ms(start), to_ms(start + timedelta(hours=4))),),
        threshold_percent=80,
    )
    figure = row_in_zone(start, end, (half,), now=end, closed_before=end)
    assert (figure.status, figure.observable_ms, figure.counted_ms) == (
        InZoneStatus.PARTIAL,
        4 * 3_600_000,
        0,
    )
    assert figure.in_progress is False
    running = row_in_zone(start, end, (half,), now=end - timedelta(minutes=1), closed_before=end)
    assert running.in_progress is True


def test_between_zones_the_ratio_is_up_to_and_never_passes_one() -> None:
    """R-EXP-10 (una sola regla con Métricas, A-154 E5): entre varias zonas, la suma de las
    zonas y su porcentaje «hasta», sobre lo observable de la que más tuvo y nunca más de 1."""
    from dataclasses import replace

    from vigia_platform.fleet.application.indicators import InZone, PeriodRow, combine_in_zone

    start = datetime(2026, 11, 10, 11, tzinfo=UTC)
    end = start + timedelta(hours=8)
    seen = SeriesMonth(
        start=start - timedelta(days=9),
        end=end + timedelta(days=20),
        status=InZoneStatus.COMPUTED,
        observable=((to_ms(start), to_ms(end)),),
        threshold_percent=80,
    )

    def row(zone: int) -> PeriodRow:
        base = PeriodRow(
            plant_id=uuid.UUID(int=1),
            area_id=None,
            zone_id=uuid.UUID(int=zone),
            shift_date=start.date(),
            shift_label=None,
            start=start,
            end=end,
            minutes_expected=0,
            minutes_received=0,
            running_ms=0,
            presence_running_ms=0,
        )
        return replace(base, in_zone=row_in_zone(start, end, (seen,), now=end, closed_before=end))

    one = combine_in_zone([row(1)])
    two = combine_in_zone([row(1), row(2)])
    assert (one.zones, one.ratio) == (1, 0.0)
    assert (two.zones, two.ratio, two.counted_ms) == (2, 0.0, 0)
    # Dos zonas con 600 ms cada una sobre 1 000 ms observables: «hasta» 100 %, nunca 120 %.
    crowded = InZone(
        status=InZoneStatus.COMPUTED,
        confirmed_ms=1_200,
        pending_ms=0,
        observable_ms=1_000,
        zones=2,
    )
    assert crowded.ratio == 1.0
    assert replace(crowded, zones=1).ratio == 1.2
    assert replace(crowded, single_occupancy=True).ratio is None


# --- Ronda de la revisión del #444 ------------------------------------------------------------


def _month_row(start: datetime, end: datetime, zone: int = 1, **figures: Any) -> Any:
    from dataclasses import replace

    from vigia_platform.fleet.application.indicators import InZone, PeriodRow

    base = PeriodRow(
        plant_id=uuid.UUID(int=1),
        area_id=None,
        zone_id=uuid.UUID(int=zone),
        shift_date=start.date(),
        shift_label=None,
        start=start,
        end=end,
        minutes_expected=0,
        minutes_received=0,
        running_ms=0,
        presence_running_ms=0,
    )
    return replace(base, in_zone=InZone(**figures))


def test_the_zone_status_is_of_the_whole_period_not_the_worst_row() -> None:
    """R-EXP-7: «parcial» si lo observable del periodo **entero** queda bajo el umbral. Una fila
    parcial dentro de un día bien cubierto no deja el día parcial (r02)."""
    from vigia_platform.fleet.application.indicators import combine_in_zone

    start = datetime(2026, 11, 10, 11, tzinfo=UTC)
    full, short = 8 * 3_600_000, 3_600_000
    common = {"confirmed_ms": 0, "pending_ms": 0, "controlled_ms": 0, "threshold_percent": 80}
    rows = [
        _month_row(
            start,
            start + timedelta(hours=8),
            status=InZoneStatus.COMPUTED,
            observable_ms=full,
            period_ms=full,
            **common,
        ),
        _month_row(
            start + timedelta(hours=8),
            start + timedelta(hours=9),
            status=InZoneStatus.PARTIAL,
            observable_ms=0,
            period_ms=short,
            **common,
        ),
    ]
    assert combine_in_zone(rows).status is InZoneStatus.COMPUTED  # 8 de 9 h: 88 % ≥ 80 %
    assert combine_in_zone(rows[1:]).status is InZoneStatus.PARTIAL


def test_a_group_is_in_progress_if_any_zone_is() -> None:
    """D9 entre zonas (r10): con una zona aún en curso, el grupo es «en curso, hasta ahora»."""
    from vigia_platform.fleet.application.indicators import combine_in_zone

    start = datetime(2026, 11, 10, 11, tzinfo=UTC)
    common = {
        "status": InZoneStatus.COMPUTED,
        "confirmed_ms": 0,
        "pending_ms": 0,
        "controlled_ms": 0,
        "observable_ms": 0,
    }
    rows = [
        _month_row(start, start + timedelta(hours=8), zone=1, in_progress=False, **common),
        _month_row(start, start + timedelta(hours=8), zone=2, in_progress=True, **common),
    ]
    assert combine_in_zone(rows).in_progress is True


def test_a_period_in_progress_is_never_also_partial() -> None:
    """Lo que aún no pasó no es observable: un periodo en curso no lleva además «parcial»."""
    start = datetime(2026, 11, 10, 11, tzinfo=UTC)
    end = start + timedelta(hours=8)
    half = SeriesMonth(
        start=start - timedelta(days=9),
        end=end + timedelta(days=20),
        status=InZoneStatus.COMPUTED,
        observable=((to_ms(start), to_ms(start + timedelta(hours=2))),),
        threshold_percent=80,
    )
    running = row_in_zone(start, end, (half,), now=start + timedelta(hours=2), closed_before=end)
    assert (running.status, running.in_progress) == (InZoneStatus.COMPUTED, True)
    closed = row_in_zone(start, end, (half,), now=end, closed_before=end)
    assert closed.status is InZoneStatus.PARTIAL


def _inputs(**changes: Any) -> MonthInputs:
    from dataclasses import replace

    start, end = month_bounds(_TZ, "2026-11")
    base = MonthInputs(
        zone_id=_ZONE,
        plant_id=uuid.UUID(int=0),
        timezone=_TZ,
        period="2026-11",
        start=start,
        end=end,
        now=end + timedelta(days=2),
        not_computable_reason_es=None,
        episodes=(),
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
    return replace(base, **changes)


def test_the_observable_of_the_percentage_ignores_the_gate_and_starts_at_counts_from() -> None:
    """D8, como el mensual: lo observable del porcentaje es lo de U-02 desde ``counts_from``; la
    compuerta revocada no lo recorta (r05) y lo anterior a ``counts_from`` no entra (r06)."""
    from vigia_platform.fleet.application.zone_indicators import series_month

    plain = _inputs()
    start, end = plain.start, plain.end
    gate = Span(start + timedelta(days=3), start + timedelta(days=4))
    assert series_month(_inputs(revoked=(gate,))).observable == ((to_ms(start), to_ms(end)),)
    since = start + timedelta(days=10)
    assert series_month(_inputs(counts_from=since)).observable == ((to_ms(since), to_ms(end)),)


def test_a_single_occupancy_zone_also_reads_the_month_where_its_last_window_ends() -> None:
    """R-EXP-9 en el borde del mes (r08): la ventana que empieza en la última fila del mes acaba en
    el siguiente, y Proceso lee también ese mes; una zona que no es unipersonal, no."""
    from vigia_platform.fleet.application.zone_indicators import ZoneIndicators

    start, end = month_bounds(_TZ, "2026-11")
    exposure = _Exposure({"2026-11": "computed", "2026-12": "computed"})
    service = ZoneIndicators(
        database=None,  # type: ignore[arg-type]
        authorizer=None,  # type: ignore[arg-type]
        catalog=None,  # type: ignore[arg-type]
        clock=None,  # type: ignore[arg-type]
        exposure=exposure,
    )
    row = _month_row(end - timedelta(hours=8), end, status=InZoneStatus.COMPUTED)
    timezones = {row.plant_id: _TZ}
    context = ScopeContext.__new__(ScopeContext)
    single = asyncio.run(service._months(context, [row], timezones, frozenset({row.zone_id}), _NOW))
    assert [m.start for m in single[row.zone_id]] == [start, end]
    plain = asyncio.run(service._months(context, [row], timezones, frozenset(), _NOW))
    assert [m.start for m in plain[row.zone_id]] == [start]


@pytest.mark.parametrize(
    "error",
    [PortQueryInvalid("catálogo"), PortLimitExceeded("catalog_at", "1"), LookupError("catálogo")],
)
def test_a_catalog_that_does_not_answer_leaves_that_zone_without_data(error: Exception) -> None:
    """Un ``catalog_at`` que no responde no da 500 a todo Proceso: esa zona queda «sin dato»."""
    exposure = _Exposure({"2026-10": "computed", "2026-11": error})
    start = datetime(2026, 10, 31, 11, tzinfo=UTC)
    months = asyncio.run(
        zone_months(
            exposure,
            ScopeContext.__new__(ScopeContext),
            _ZONE,
            _TZ,
            start,
            start + timedelta(days=2),
            _NOW,
        )
    )
    assert [m.status for m in months] == [InZoneStatus.COMPUTED, InZoneStatus.UNAVAILABLE]


def test_a_day_without_rows_of_a_zone_without_hard_signal_is_not_computable_for_c10() -> None:
    """C10 en un día sin filas de Proceso: en una zona sin señal dura no se lee como 0 calculado
    (falso fallo), sino como «no calculable», igual que lo daría una fila."""
    from datetime import date

    from vigia_platform.accreditation.coherence.reader import _without_rows, _Zone

    zone = _Zone(uuid.UUID(int=1), _ZONE, uuid.UUID(int=2), _NOW - timedelta(days=90), _TZ)
    start, end = month_bounds(_TZ, "2026-11")
    blind = SeriesMonth(start=start, end=end, status=InZoneStatus.NOT_COMPUTABLE)
    seen = SeriesMonth(start=start, end=end, status=InZoneStatus.COMPUTED)
    day = date(2026, 11, 10)
    found = _without_rows(zone, day, (blind,), _NOW)
    assert (found.status, found.counted_ms) == (InZoneStatus.NOT_COMPUTABLE, None)
    found = _without_rows(zone, day, (seen,), _NOW)
    assert (found.status, found.counted_ms, found.trial_ms) == (InZoneStatus.COMPUTED, 0, 0)


def test_the_trial_cut_is_the_local_midnight_of_counts_from_whether_or_not_it_arrived() -> None:
    """A-152: el instante desde el que cuenta la zona es la medianoche de su ``counts_from`` en la
    hora de la planta (no en UTC), y vale aunque la fecha aún no haya llegado; sin fecha, nada."""
    from datetime import date

    from vigia_platform.fleet.application.zone_indicators import trial_cuts

    other = uuid.UUID(int=9)
    cuts = trial_cuts([(_ZONE, date(2027, 1, 1)), (other, None)], {_ZONE: _TZ, other: _TZ})
    assert cuts == {_ZONE: datetime(2027, 1, 1, 5, tzinfo=UTC)}  # 00:00 en Bogotá (-05:00)
