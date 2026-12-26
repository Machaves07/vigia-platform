"""Minuto a minuto de una zona e indicadores por turno, día y mes (TASK-630; V3.3, V3.9 y V3.10;
BR-LAZ-06 y 122).

Las dos rutas exigen ``metrics.read`` (como ``/accreditation/metrics``), con el alcance de zona de
las métricas: una zona, área o planta inexistente, de otra organización o sin ninguna zona que la
sesión pueda leer responde ``not_found``, nunca ``forbidden`` (BR-NUC-09); un rol sin la clave,
``forbidden`` en la cadena. ``Cache-Control: no-store``. Son lecturas de datos de máquina: no
escriben en el expediente. Ningún nombre de persona, cuadrilla, supervisor ni turno: los turnos
salen como **franjas horarias** («06:00-14:00»), y el código interno (``T1``…) no sale.

- ``GET /zones/{zone_id}/minutes?from=&to=``: la serie por minuto en ``[from, to)`` (24 h como
  mucho; si no, ``period_too_long``), con los valores, las señales y las condiciones de cada minuto
  recibido. Los minutos sin dato **no** se rellenan: ``minutes_received`` frente a
  ``minutes_expected``. En una zona unipersonal, la serie sale sumada en ventanas del ancho de la
  zona (``aggregation_minutes``, BR-LAZ-06): ``from`` y ``to`` tienen que ser inicios de
  ventana (si no, ``invalid_request`` con ``fleet_minutes_window_not_aligned``) y una ventana
  que aún no ha terminado no se devuelve.
- ``GET /indicators/shifts?level=&id=&from=&to=&group_by=``: por cada turno, día o mes entre los
  días locales ``from`` y ``to`` (366 como mucho), la **exposición** (``in_zone``, A-154 E7: la
  serie única del tiempo en zona, la del indicador mensual, por estado y con su estado del
  periodo), lo **visto por la cámara con la máquina en marcha** al lado (``seen_running_ms``,
  otra magnitud), la disponibilidad de cada señal en marcha, sus caídas en marcha, cada condición
  y los minutos recibidos frente a los esperados, con el desglose del nivel inferior (organización
  → planta → área → zona). ``exposure_ms`` y ``controlled_exposure_ms`` (A-139) siguen, obsoletos,
  hasta que la consola deje de leerlos (E8). ``group_by=shift`` sin turnos configurados o sobre
  una zona unipersonal: ``invalid_request`` con su ``detail_code``.

El servicio vive en ``app.state`` con su propia clave (``ZONE_INDICATORS_STATE_KEY``), que deja la
unidad ``fleet``; sin él, ``internal_error``. La lógica está en
``fleet.application.zone_indicators`` y el cálculo en ``fleet.application.indicators``.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from vigia_platform.fleet.application.indicators import (
    GroupBy,
    IndicatorGroup,
    IndicatorLevel,
    InZone,
    InZoneStatus,
    MinutePoint,
    Totals,
)
from vigia_platform.fleet.application.zone_indicators import (
    CalendarDaysTooLong,
    IndicatorsRequestInvalid,
    SeriesNotAligned,
    SeriesPeriodTooLong,
    ShiftsHiddenForSingleOccupancy,
    ShiftsNotConfigured,
    ZoneIndicators,
)
from vigia_platform.fleet.detail_codes import FleetDetailCode
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store, parse_instant
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = [
    "INDICATORS_PATH",
    "MINUTES_PATH",
    "ZONE_INDICATORS_STATE_KEY",
    "IndicatorsOut",
    "MinuteSeriesOut",
    "zone_indicators_service",
    "zone_minutes_router",
]

ZONE_INDICATORS_STATE_KEY: Final = "vigia_fleet_zone_indicators"
MINUTES_PATH: Final = "/zones/{zone_id}/minutes"
INDICATORS_PATH: Final = "/indicators/shifts"
_READ: Final = PermissionKey.METRICS_READ.value
_NOT_CONFIGURED: Final = FleetDetailCode.INDICATORS_SHIFTS_NOT_CONFIGURED.value
_SINGLE_OCCUPANCY: Final = FleetDetailCode.INDICATORS_SINGLE_OCCUPANCY_SHIFT.value
_NOT_ALIGNED: Final = FleetDetailCode.MINUTES_WINDOW_NOT_ALIGNED.value
_CALENDAR_TOO_LONG: Final = FleetDetailCode.INDICATORS_CALENDAR_DAYS_TOO_LONG.value
_INSTANT_CHARS: Final = 40
_DAY_PATTERN: Final = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"

_log = get_logger("fleet.http")


def zone_indicators_service(request: Request) -> ZoneIndicators:
    """El servicio de la lectura; sin él, ``internal_error`` (nunca deja pasar)."""
    service = getattr(request.app.state, ZONE_INDICATORS_STATE_KEY, None)
    if not isinstance(service, ZoneIndicators):
        _log.error("las rutas del minuto y de los indicadores no tienen su servicio instalado")
        raise ApiError(ApiErrorCode.INTERNAL_ERROR)
    return service


Service = Annotated[ZoneIndicators, Depends(zone_indicators_service)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MinuteSignalOut(_Strict):
    signal_code: str
    value_at_close: str | None
    """``asserted``, ``deasserted`` o ``unknown`` al cerrar el minuto; ``null`` en una ventana."""
    asserted_ms: int
    invalid_ms: int
    changes: int
    asserted_running_ms: int
    deasserts_while_running: int


class MinuteConditionOut(_Strict):
    standard_id: uuid.UUID
    standard_version: int | None
    """``null`` en una ventana (suma de las versiones del estándar)."""
    true_ms: int
    entries: int


class MinutePointOut(_Strict):
    minute: str
    """Inicio del minuto (o de la ventana en una zona unipersonal)."""
    width_minutes: int
    minutes_received: int
    node_id: uuid.UUID | None
    """``null`` en una ventana agregada."""
    running_ms: int
    presence_ms: int
    presence_running_ms: int
    entries: int
    values: dict[str, float]
    signals: tuple[MinuteSignalOut, ...]
    conditions: tuple[MinuteConditionOut, ...]


class MinuteSeriesOut(_Strict):
    zone_id: uuid.UUID
    single_occupancy: bool
    aggregation_minutes: int
    """1, o el ancho de la ventana de la zona unipersonal (15 a 480)."""
    minutes_expected: int
    """Los minutos que empiezan en ``[from, to)`` y antes de ahora."""
    minutes_received: int
    """Los minutos distintos recibidos: los que faltan son huecos, no se rellenan."""
    points: tuple[MinutePointOut, ...]


class SignalIndicatorOut(_Strict):
    signal_code: str
    running_ms: int
    asserted_running_ms: int
    availability: float | None
    """``asserted_running_ms / running_ms``; ``null`` sin marcha (nunca 0 ni 100 %)."""
    deasserts_while_running: int


class ConditionIndicatorOut(_Strict):
    standard_id: uuid.UUID
    true_ms: int
    controlled_true_ms: int
    """La parte con el estándar en «Riesgo controlado» durante todo el periodo."""
    entries: int


class InZoneOut(_Strict):
    """La exposición del periodo desde la serie única del tiempo en zona (A-154, E7), la misma de
    Métricas y del indicador mensual, en milisegundos enteros. Sin cifras (``null``) si ``status``
    es ``not_computable`` (sin señal dura, D11: nunca 0) o ``unavailable`` (faltó un insumo)."""

    status: InZoneStatus
    in_progress: bool
    """El periodo aún no termina: «en curso, hasta ahora» (D9)."""
    confirmed_ms: int | None
    pending_ms: int | None
    """Por revisar: sin ninguna clasificación todavía."""
    controlled_ms: int | None
    """Riesgo controlado: aparte, nunca suma a los otros dos (D3)."""
    counted_ms: int | None
    """Lo que suma en la exposición: ``confirmed_ms + pending_ms``."""
    observable_ms: int | None
    """Lo observable desde el día desde el que cuenta la zona (D8); entre varias zonas, el de la
    que más tuvo."""
    ratio: float | None
    """``counted_ms / observable_ms`` (D8) de una sola zona; ``null`` sin cifras, sin nada
    observable, entre varias zonas («suma de las zonas», R-EXP-10) o en una zona unipersonal."""
    zones: int
    """De cuántas zonas es la cifra: con más de una, «suma de las zonas» (R-EXP-10)."""
    trial_ms: int | None = None
    """Lo que habría sumado antes del instante desde el que cuenta la zona (A-152), cortado por
    instante, el mismo pida el rango que pida: del ensayo, **no cuenta** ni entra en el porcentaje y
    sale aparte. 0 sin ensayo; ``null`` sin cifras."""


class TotalsOut(_Strict):
    minutes_expected: int
    minutes_received: int
    running_ms: int
    exposure_ms: int
    """Obsoleto (A-139): lo mismo que ``seen_running_ms``. La exposición es ``in_zone``."""
    controlled_exposure_ms: int
    """Obsoleto: Σ ``true_ms`` de los estándares en «Riesgo controlado» durante todo el periodo
    (duración de la condición). El riesgo controlado de la exposición: ``in_zone.controlled_ms``."""
    signals: tuple[SignalIndicatorOut, ...]
    conditions: tuple[ConditionIndicatorOut, ...]
    seen_running_ms: int
    """«Visto por la cámara con la máquina en marcha» (A-139; R-EXP-11): Σ ``presence_running_ms``,
    con las falsas alarmas y los trabajos autorizados. Otra magnitud, nunca la exposición."""
    in_zone: InZoneOut
    """La exposición (A-154, E7)."""


class PartOut(_Strict):
    level: IndicatorLevel
    id: uuid.UUID
    totals: TotalsOut


class IndicatorGroupOut(_Strict):
    period: str
    """``YYYY-MM-DD`` (turno y día: el día en que empieza el turno) o ``YYYY-MM`` (mes)."""
    shift_label: str | None
    """La franja horaria del turno («22:00-06:00») con ``group_by=shift``; si no, ``null``."""
    totals: TotalsOut
    parts: tuple[PartOut, ...]


class IndicatorsOut(_Strict):
    level: IndicatorLevel
    id: uuid.UUID
    group_by: GroupBy
    first_day: str
    """El día local ``from`` pedido."""
    last_day: str
    """El día local ``to`` pedido (incluido)."""
    day_basis: str
    """``shift`` (por ``shift_date``), ``calendar`` (día natural de la planta) o ``mixed``."""
    groups: tuple[IndicatorGroupOut, ...]
    counts_from: date | None = None
    """Si el periodo lo cruza, el día desde el que se suma: lo anterior es del ensayo (A-152)."""


def _in_zone(figures: InZone) -> InZoneOut:
    return InZoneOut(
        status=figures.status,
        in_progress=figures.in_progress,
        confirmed_ms=figures.confirmed_ms,
        pending_ms=figures.pending_ms,
        controlled_ms=figures.controlled_ms,
        counted_ms=figures.counted_ms,
        observable_ms=figures.observable_ms,
        ratio=figures.ratio,
        zones=figures.zones,
        trial_ms=figures.trial_ms,
    )


def _totals(totals: Totals) -> TotalsOut:
    return TotalsOut(
        minutes_expected=totals.minutes_expected,
        minutes_received=totals.minutes_received,
        running_ms=totals.running_ms,
        exposure_ms=totals.exposure_ms,
        controlled_exposure_ms=totals.controlled_exposure_ms,
        seen_running_ms=totals.seen_running_ms,
        in_zone=_in_zone(totals.in_zone),
        signals=tuple(
            SignalIndicatorOut(
                signal_code=signal.signal_code,
                running_ms=signal.running_ms,
                asserted_running_ms=signal.asserted_running_ms,
                availability=signal.availability,
                deasserts_while_running=signal.deasserts_while_running,
            )
            for signal in totals.signals
        ),
        conditions=tuple(
            ConditionIndicatorOut(
                standard_id=condition.standard_id,
                true_ms=condition.true_ms,
                controlled_true_ms=condition.controlled_true_ms,
                entries=condition.entries,
            )
            for condition in totals.conditions
        ),
    )


def _group(group: IndicatorGroup) -> IndicatorGroupOut:
    return IndicatorGroupOut(
        period=group.period,
        shift_label=group.shift_label,
        totals=_totals(group.totals),
        parts=tuple(
            PartOut(level=part.level, id=part.id, totals=_totals(part.totals))
            for part in group.parts
        ),
    )


def _point(point: MinutePoint) -> MinutePointOut:
    return MinutePointOut(
        minute=format_timestamp(point.minute),
        width_minutes=point.width_minutes,
        minutes_received=point.minutes_received,
        node_id=point.node_id,
        running_ms=point.running_ms,
        presence_ms=point.presence_ms,
        presence_running_ms=point.presence_running_ms,
        entries=point.entries,
        values=dict(point.values),
        signals=tuple(
            MinuteSignalOut(
                signal_code=signal.signal_code,
                value_at_close=signal.value_at_close,
                asserted_ms=signal.asserted_ms,
                invalid_ms=signal.invalid_ms,
                changes=signal.changes,
                asserted_running_ms=signal.asserted_running_ms,
                deasserts_while_running=signal.deasserts_while_running,
            )
            for signal in point.signals
        ),
        conditions=tuple(
            MinuteConditionOut(
                standard_id=condition.standard_id,
                standard_version=condition.standard_version,
                true_ms=condition.true_ms,
                entries=condition.entries,
            )
            for condition in point.conditions
        ),
    )


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(ApiErrorCode.INVALID_REQUEST) from None


def zone_minutes_router() -> APIRouter:
    router = APIRouter(tags=["flota"])

    @router.get(
        MINUTES_PATH,
        dependencies=[
            requires(_READ, detail_codes=(_NOT_ALIGNED,)),
            Depends(exact_query("from", "to")),
        ],
        summary="Minuto a minuto de la zona (24 h como mucho, con los huecos explícitos)",
    )
    async def zone_minutes(
        zone_id: uuid.UUID,
        request: Request,
        response: Response,
        service: Service,
        from_: Annotated[str, Query(alias="from", max_length=_INSTANT_CHARS)],
        to: Annotated[str, Query(max_length=_INSTANT_CHARS)],
    ) -> MinuteSeriesOut:
        no_store(response)
        start = parse_instant(from_)
        end = parse_instant(to)
        try:
            series = await service.minutes(request_context(request), zone_id, start, end)
        except IndicatorsRequestInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        except SeriesPeriodTooLong:
            raise ApiError(ApiErrorCode.PERIOD_TOO_LONG) from None
        except SeriesNotAligned:
            raise ApiError(ApiErrorCode.INVALID_REQUEST, detail_code=_NOT_ALIGNED) from None
        return MinuteSeriesOut(
            zone_id=series.zone_id,
            single_occupancy=series.single_occupancy,
            aggregation_minutes=series.aggregation_minutes,
            minutes_expected=series.minutes_expected,
            minutes_received=series.minutes_received,
            points=tuple(_point(point) for point in series.points),
        )

    @router.get(
        INDICATORS_PATH,
        dependencies=[
            requires(
                _READ,
                detail_codes=(_NOT_CONFIGURED, _SINGLE_OCCUPANCY, _CALENDAR_TOO_LONG),
            ),
            Depends(exact_query("level", "id", "from", "to", "group_by")),
        ],
        summary="Indicadores por turno, día o mes de la organización, una planta, un área o zona",
    )
    async def shift_indicators(
        request: Request,
        response: Response,
        service: Service,
        level: IndicatorLevel,
        id: uuid.UUID,
        group_by: GroupBy,
        from_: Annotated[str, Query(alias="from", pattern=_DAY_PATTERN)],
        to: Annotated[str, Query(pattern=_DAY_PATTERN)],
    ) -> IndicatorsOut:
        no_store(response)
        first_day = _day(from_)
        last_day = _day(to)
        try:
            report = await service.indicators(
                request_context(request),
                level=level,
                target_id=id,
                group_by=group_by,
                first_day=first_day,
                last_day=last_day,
            )
        except IndicatorsRequestInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        except SeriesPeriodTooLong:
            raise ApiError(ApiErrorCode.PERIOD_TOO_LONG) from None
        except ShiftsNotConfigured:
            raise ApiError(ApiErrorCode.INVALID_REQUEST, detail_code=_NOT_CONFIGURED) from None
        except CalendarDaysTooLong:
            raise ApiError(ApiErrorCode.INVALID_REQUEST, detail_code=_CALENDAR_TOO_LONG) from None
        except ShiftsHiddenForSingleOccupancy:
            raise ApiError(ApiErrorCode.INVALID_REQUEST, detail_code=_SINGLE_OCCUPANCY) from None
        return IndicatorsOut(
            level=report.level,
            id=report.target_id,
            group_by=report.group_by,
            first_day=report.first_day.isoformat(),
            last_day=report.last_day.isoformat(),
            day_basis=report.day_basis,
            groups=tuple(_group(group) for group in report.groups),
            counts_from=report.counts_from,
        )

    return router
