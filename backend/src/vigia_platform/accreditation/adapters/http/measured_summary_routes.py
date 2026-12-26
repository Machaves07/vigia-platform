"""Ruta del resumen de la exposición medida: por día y por franja (A-139, entrega 3).

``GET /accreditation/measured-exposure/summary?from=AAAA-MM-DD&to=AAAA-MM-DD[&zone_id=…]``
(``metrics.read``, zona; ``zone_id`` se puede repetir): la Semana y el Mes de Métricas, y la
Reunión del mes, que pide solo las zonas en uso (O-101). Las mismas cifras que
``GET /accreditation/measured-exposure`` para los mismos días, sin lo que pesa:

- ``200``: por zona, cada día con su exposición total, su desglose y sus observaciones por estado;
  en todo el periodo, cada hora del día y cada franja (los turnos de la planta como horas, nunca con
  nombre, BR-LAZ-122) con su tiempo en marcha y su exposición, y de cada señal declarada solo si
  **no cambió** o si **se abrió con la máquina en marcha** (nunca un porcentaje). Sin minutos,
  tramos, bajadas, velocidad ni identificadores de observación;
- **la exposición** es ``in_zone`` (A-154, E5): la de cada día, igual a la del día de
  ``GET /accreditation/measured-exposure`` (``p_resumen_igual_al_dia``), la del periodo y, en
  ``in_zone_hours`` e ``in_zone_bands``, la de cada hora de pared y cada franja en todos los días,
  cortadas por instante. ``totals``, ``hours`` y ``bands`` son lo visto en marcha (A-139), otra
  magnitud;
- una zona unipersonal sale agregada a su ventana (BR-LAZ-06): sus días, con
  ``aggregation_minutes``, y sin horas, franjas ni señales (``null``);
- ``400 period_too_long`` con más de 31 días o de 155 zona-días (un mes de 5 zonas);
  ``400 invalid_request`` con un día mal escrito o ``to`` anterior a ``from``;
- ``404 not_found`` si alguna de las zonas pedidas no existe o está fuera del alcance (nunca
  ``403``), y si la sesión no puede leer ninguna.

``Cache-Control: no-store``. Ningún nombre de persona, cuadrilla ni turno.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from vigia_platform.accreditation.adapters.http.measured_routes import (
    MEASURED_PATH,
    MeasuredCountsOut,
    MeasuredInZoneHourOut,
    MeasuredInZoneOut,
    MeasuredInZoneStatesOut,
    MeasuredNodeOut,
    MeasuredTotalsOut,
    measured_counts,
    measured_date,
    measured_in_zone,
    measured_in_zone_hour,
    measured_in_zone_states,
    measured_node,
    measured_totals,
)
from vigia_platform.accreditation.adapters.http.services import (
    AccreditationHttp,
    accreditation_http,
    installed,
)
from vigia_platform.accreditation.measured.compute import MEASURED_NOTICE_ES, Totals, ratio
from vigia_platform.accreditation.measured.service import (
    MeasuredPeriodInvalid,
    MeasuredPeriodTooLong,
    MeasuredSummary,
    ZoneSummary,
)
from vigia_platform.accreditation.measured.summary import BandSummary, DaySummary, HourSummary
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context

__all__ = ["MEASURED_SUMMARY_PATH", "MeasuredSummaryOut", "measured_summary_router"]

MEASURED_SUMMARY_PATH: Final = f"{MEASURED_PATH}/summary"
_READ: Final = PermissionKey.METRICS_READ.value
_DAY_PATTERN: Final = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"

Services = Annotated[AccreditationHttp, Depends(accreditation_http)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MeasuredSummaryDayOut(_Strict):
    day: str
    minutes: int
    elapsed_minutes: int
    """Hasta dónde se espera algún dato: 0 en un día que aún no empieza."""
    totals: MeasuredTotalsOut
    counts: MeasuredCountsOut
    in_zone: MeasuredInZoneOut | None = None
    """La exposición del día (A-154, E5), la misma del día de Métricas."""


class MeasuredSummaryHourOut(_Strict):
    """Una hora local, sumada en todos los días del periodo."""

    hour: int
    minutes_received: int
    running_ms: int
    exposure_ms: int
    exposure_ratio: float | None


class MeasuredSummaryBandOut(_Strict):
    """Una franja del día (``HH:MM`` a ``HH:MM``; si ``to`` no es mayor, cruza la medianoche),
    sumada en todos los días del periodo. Las observaciones, por la franja de su inicio."""

    from_: str = Field(serialization_alias="from")
    to: str
    minutes_received: int
    running_ms: int
    exposure_ms: int
    exposure_ratio: float | None
    confirmed_ms: int
    pending_ms: int
    controlled_ms: int
    unobserved_ms: int
    false_alarm_ms: int
    authorized_ms: int
    counts: MeasuredCountsOut


class MeasuredSummaryInZoneBandOut(MeasuredInZoneStatesOut):
    """La exposición de una franja (``HH:MM`` a ``HH:MM``; si ``to`` no es mayor, cruza la
    medianoche) en todos los días del periodo, por instante (A-154, E5)."""

    from_: str = Field(serialization_alias="from")
    to: str


class MeasuredSummarySignalOut(_Strict):
    signal_code: str
    role: str
    description_es: str | None
    unchanged: bool
    """Marcó lo mismo en todo lo que tuvo lectura en el periodo."""
    opened_running: bool
    """De resguardo: se abrió con la máquina en marcha alguna vez en el periodo."""


class MeasuredSummaryZoneOut(_Strict):
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    node_id: uuid.UUID | None
    timezone: str
    single_occupancy: bool
    aggregation_minutes: int
    standard_es: str | None
    totals: MeasuredTotalsOut
    counts: MeasuredCountsOut
    days_expected: int
    """Los días del periodo en que se esperaba algún minuto."""
    days_with_data: int
    """Los días del periodo con algún minuto recibido."""
    days: tuple[MeasuredSummaryDayOut, ...]
    hours: tuple[MeasuredSummaryHourOut, ...] | None
    bands: tuple[MeasuredSummaryBandOut, ...] | None
    signals: tuple[MeasuredSummarySignalOut, ...] | None
    """``null`` en una zona unipersonal."""
    in_zone: MeasuredInZoneOut | None = None
    """La exposición del periodo: sus días juntos (A-154, E5)."""
    in_zone_hours: tuple[MeasuredInZoneHourOut, ...] | None = None
    """La exposición de cada hora de pared en todos los días; ``null`` en una zona unipersonal o
    sin cifras."""
    in_zone_bands: tuple[MeasuredSummaryInZoneBandOut, ...] | None = None
    """La exposición de cada franja en todos los días; ``null`` en una zona unipersonal o sin
    cifras."""
    counts_from: date | None = None
    """El día desde el que cuenta, si ya llegó (A-152). Los anteriores son del ensayo: si el periodo
    lo cruza, ni se suman ni van en ``days``; si es entero anterior, va completo."""


class MeasuredSummaryOut(_Strict):
    from_: str = Field(serialization_alias="from")
    to: str
    usage_notice_es: str
    """Texto fijo de BR-LAZ-123."""
    nodes: tuple[MeasuredNodeOut, ...]
    zones: tuple[MeasuredSummaryZoneOut, ...]


def _day(found: DaySummary) -> MeasuredSummaryDayOut:
    return MeasuredSummaryDayOut(
        day=found.day.isoformat(),
        minutes=found.minutes,
        elapsed_minutes=found.elapsed_minutes,
        totals=measured_totals(found.totals, found.totals.exposure_ratio),
        counts=measured_counts(found.counts),
        in_zone=measured_in_zone(found.in_zone),
    )


def _hour(found: HourSummary) -> MeasuredSummaryHourOut:
    totals = found.totals
    return MeasuredSummaryHourOut(
        hour=found.hour,
        minutes_received=totals.minutes_received,
        running_ms=totals.running_ms,
        exposure_ms=totals.exposure_ms,
        exposure_ratio=ratio(totals.exposure_ms, totals.running_ms),
    )


def _band(found: BandSummary) -> MeasuredSummaryBandOut:
    totals: Totals = found.totals
    return MeasuredSummaryBandOut(
        from_=f"{found.start:%H:%M}",
        to=f"{found.end:%H:%M}",
        minutes_received=totals.minutes_received,
        running_ms=totals.running_ms,
        exposure_ms=totals.exposure_ms,
        exposure_ratio=ratio(totals.exposure_ms, totals.running_ms),
        confirmed_ms=totals.confirmed_ms,
        pending_ms=totals.pending_ms,
        controlled_ms=totals.controlled_ms,
        unobserved_ms=totals.unobserved_ms,
        false_alarm_ms=totals.false_alarm_ms,
        authorized_ms=totals.authorized_ms,
        counts=measured_counts(found.counts),
    )


def _in_zone_bands(
    bands: tuple[BandSummary, ...] | None,
) -> tuple[MeasuredSummaryInZoneBandOut, ...] | None:
    if bands is None or any(band.in_zone is None for band in bands):
        return None
    return tuple(
        MeasuredSummaryInZoneBandOut(
            from_=f"{band.start:%H:%M}",
            to=f"{band.end:%H:%M}",
            **measured_in_zone_states(band.in_zone),
        )
        for band in bands
        if band.in_zone is not None
    )


def _zone(zone: ZoneSummary) -> MeasuredSummaryZoneOut:
    period = zone.period
    return MeasuredSummaryZoneOut(
        zone_id=zone.place.zone_id,
        plant_id=zone.place.plant_id,
        node_id=zone.place.node_id,
        timezone=zone.place.timezone,
        single_occupancy=zone.single_occupancy,
        aggregation_minutes=zone.aggregation_minutes,
        standard_es=zone.standard_es,
        totals=measured_totals(zone.totals, zone.totals.exposure_ratio),
        counts=measured_counts(zone.counts),
        days_expected=period.days_expected,
        days_with_data=period.days_with_data,
        days=tuple(_day(found) for found in period.days),
        hours=None if period.hours is None else tuple(_hour(found) for found in period.hours),
        bands=None if period.bands is None else tuple(_band(found) for found in period.bands),
        signals=None
        if zone.signals is None
        else tuple(
            MeasuredSummarySignalOut(
                signal_code=signal.signal_code,
                role=signal.role,
                description_es=signal.description_es,
                unchanged=signal.unchanged,
                opened_running=signal.opened_running,
            )
            for signal in zone.signals
        ),
        in_zone=measured_in_zone(zone.in_zone),
        in_zone_hours=None
        if period.in_zone_hours is None
        else tuple(measured_in_zone_hour(hour) for hour in period.in_zone_hours),
        in_zone_bands=_in_zone_bands(period.bands),
        counts_from=zone.place.counts_from,
    )


def measured_summary_view(report: MeasuredSummary) -> MeasuredSummaryOut:
    return MeasuredSummaryOut(
        from_=report.first_day.isoformat(),
        to=report.last_day.isoformat(),
        usage_notice_es=MEASURED_NOTICE_ES,
        nodes=tuple(measured_node(node) for node in report.nodes),
        zones=tuple(_zone(zone) for zone in report.zones),
    )


def _body(report: MeasuredSummary) -> bytes:
    return measured_summary_view(report).model_dump_json(by_alias=True).encode()


def measured_summary_router() -> APIRouter:
    router = APIRouter(tags=["acreditación"])

    @router.get(
        MEASURED_SUMMARY_PATH,
        dependencies=[requires(_READ), Depends(exact_query("from", "to", repeatable=("zone_id",)))],
        response_model=MeasuredSummaryOut,
        summary="Exposición medida por día, hora y franja: la semana o el mes, sin minutos",
    )
    async def get_measured_summary(
        request: Request,
        services: Services,
        from_: Annotated[str, Query(alias="from", pattern=_DAY_PATTERN)],
        to: Annotated[str, Query(pattern=_DAY_PATTERN)],
        zone_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    ) -> Response:
        measured = installed(services.measured)
        try:
            report = await measured.summary(
                request_context(request),
                first_day=measured_date(from_),
                last_day=measured_date(to),
                zone_ids=zone_id,
            )
        except MeasuredPeriodInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        except MeasuredPeriodTooLong:
            raise ApiError(ApiErrorCode.PERIOD_TOO_LONG) from None
        response = Response(await measured.pool.run(_body, report), media_type="application/json")
        no_store(response)
        return response

    return router
