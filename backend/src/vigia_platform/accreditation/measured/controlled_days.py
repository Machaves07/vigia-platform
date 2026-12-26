"""El riesgo controlado de los días del historial desde la serie única (A-154, E5; D3).

``ControlledDaysFromSeries`` es el ``ControlledExposure`` de ``loop.application.history``: para
una zona y unos días locales, los meses de la serie con el mismo cálculo que el indicador mensual
(``measured.service.read_in_zone``, ``ExposureService.month_inputs``) y, de cada día, lo que la
serie da como riesgo controlado, cortado por instante (``measured.in_zone.controlled_by_day``). Sin
señal dura o sin un insumo, ``None``: «sin dato», nunca 0 (D11).

Quien llama ya autorizó la lectura (``findings.read`` sobre la zona); la cobertura se lee con
``CoverageService``, que deja su entrada ``coverage_read`` por mes (BR-NUC-59). La serie de cada
mes se arma en el pool de CPU del proceso (``pool``), como en Métricas.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.measured.in_zone import controlled_by_day
from vigia_platform.accreditation.measured.service import MeasuredMonths, read_in_zone
from vigia_platform.loop.calendar import period_of
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.cpu_pool import CpuPool

__all__ = ["ControlledDaysFromSeries"]


def _day_start(day: date, timezone: str) -> datetime:
    return datetime.combine(day, time(), tzinfo=ZoneInfo(timezone)).astimezone(UTC)


@repository
class ControlledDaysFromSeries:
    """``ControlledExposure`` sobre ``ExposureService`` (ver el módulo)."""

    def __init__(self, exposure: MeasuredMonths, pool: CpuPool | None = None) -> None:
        self._exposure = exposure
        self._pool = pool
        """Sin pool (pruebas sin proceso), la serie se arma en el mismo hilo."""

    def __repr__(self) -> str:
        return "ControlledDaysFromSeries()"

    async def controlled_by_day(
        self,
        context: ScopeContext,
        *,
        zone_id: uuid.UUID,
        timezone: str,
        days: Sequence[date],
        now: datetime,
        trial_until: date | None = None,
    ) -> Mapping[date, int | None]:
        if not days:
            return {}
        spans = [
            (day, _day_start(day, timezone), _day_start(day + timedelta(days=1), timezone))
            for day in days
        ]
        zone = await read_in_zone(
            self._exposure,
            context,
            zone_id=zone_id,
            timezone=timezone,
            months=sorted({period_of(start, timezone) for _, start, _ in spans}),
            now=now,
            pool=self._pool,
            trial_until=trial_until,
        )
        if self._pool is None:
            return controlled_by_day(zone, spans, now)
        return await self._pool.run(controlled_by_day, zone, spans, now)
