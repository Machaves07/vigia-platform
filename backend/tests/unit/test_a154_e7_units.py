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


def test_between_zones_the_ratio_is_not_given() -> None:
    """R-EXP-10: entre varias zonas, la suma de las zonas y sin porcentaje; de una sola, sí."""
    from dataclasses import replace

    from vigia_platform.fleet.application.indicators import PeriodRow, combine_in_zone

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
    assert (two.zones, two.ratio, two.counted_ms) == (2, None, 0)
