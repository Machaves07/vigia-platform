"""Ruta de Métricas por zona y día (A-139; A-154, E5; BR-APP-28, BR-LAZ-06 y 116 a 123).

``GET /accreditation/measured-exposure?from=AAAA-MM-DD&to=AAAA-MM-DD[&zone_id=…]``
(``metrics.read``, zona): de una zona, o de todas las que la sesión puede leer, agrupadas por nodo.

**La exposición** es ``in_zone`` (A-154, E5): el tiempo en zona plegado de la serie única, la misma
del indicador mensual, por estado (``confirmed_ms``, ``pending_ms`` y, aparte, ``controlled_ms``;
lo que suma es ``counted_ms``), con su estado (``computed``, ``partial``, ``not_computable`` o
``unavailable``), ``in_progress`` y el porcentaje sobre lo observable (``ratio``). Cada día trae
sus horas de pared, sus franjas y, en una zona unipersonal, solo sus ventanas cerradas; cada
observación, su tiempo en zona y lo que aporta (los campos de las listas del lazo). ``totals``,
``hours``, ``bands``, ``presence`` y ``moments`` son lo **visto por la cámara con la máquina en
marcha** (A-139, ``seen_running_ms``): otra magnitud, nunca la exposición. ``exposure_ms``
(A-139) sigue hasta que la consola deje de usarlo (E8).

- ``200``: por zona y día local, la exposición total con su desglose, los minutos con dato, la
  máquina (tramos en marcha, bajadas y velocidad), las señales de resguardo, los minutos con
  presencia, sus momentos y las observaciones del día en todos los estados. Las horas del día van en
  **minutos desde el inicio del día local** (``start``), y las sumas, en milisegundos: la consola
  solo las muestra;
- ``finding_state_id`` es ``null`` si la sesión no tiene ``findings.read`` en esa zona;
- una zona unipersonal sale agregada a su ventana: ``aggregation_minutes``, sin bajadas, señales,
  franjas ni el vínculo de cada minuto con su observación (BR-LAZ-06 y 122);
- ``400 period_too_long`` con más de 31 días (o de 62 zonas por día); ``400 invalid_request`` con
  un día mal escrito o ``to`` anterior a ``from``;
- ``404 not_found`` si la zona no existe o está fuera del alcance (nunca ``403``), y si la sesión
  no puede leer ninguna.

``Cache-Control: no-store``. Ningún nombre de persona, cuadrilla ni turno: las franjas son horas.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from vigia_platform.accreditation.adapters.http.services import (
    AccreditationHttp,
    accreditation_http,
    installed,
)
from vigia_platform.accreditation.measured.compute import (
    MEASURED_NOTICE_ES,
    Counts,
    DayReport,
    MinuteState,
    ObservationReport,
    Totals,
)
from vigia_platform.accreditation.measured.in_zone import (
    InZoneDay,
    InZoneFigures,
    InZoneHour,
    InZoneStatus,
)
from vigia_platform.accreditation.measured.service import (
    Machine,
    MeasuredPeriodInvalid,
    MeasuredPeriodTooLong,
    MeasuredReport,
    NodeReport,
    ZoneReport,
)
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.loop.domain.enums import CountedStatus
from vigia_platform.loop.domain.zone_exposure import StateTotals
from vigia_platform.shared.api.declarations import requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = [
    "MEASURED_PATH",
    "MeasuredCountsOut",
    "MeasuredExposureOut",
    "MeasuredInZoneHourOut",
    "MeasuredInZoneOut",
    "MeasuredInZoneSpanOut",
    "MeasuredNodeOut",
    "MeasuredTotalsOut",
    "measured_counts",
    "measured_date",
    "measured_in_zone",
    "measured_in_zone_hour",
    "measured_in_zone_states",
    "measured_node",
    "measured_router",
    "measured_totals",
    "measured_view",
]

MEASURED_PATH: Final = "/accreditation/measured-exposure"
_READ: Final = PermissionKey.METRICS_READ.value
_DAY_PATTERN: Final = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_FIRST_YEAR: Final = 1970
_LAST_YEAR: Final = 9000

Services = Annotated[AccreditationHttp, Depends(accreditation_http)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MeasuredTotalsOut(_Strict):
    """Lo **visto por la cámara con la máquina en marcha** (A-139; R-EXP-11), en milisegundos:
    otra magnitud, nunca la exposición (que es ``in_zone``, A-154). ``exposure_ms`` = confirmada +
    por revisar + riesgo controlado + sin observación; las falsas alarmas y los trabajos autorizados
    van aparte. ``exposure_ms`` y su desglose se retiran cuando la consola deje de usarlos (E8)."""

    minutes_expected: int
    minutes_received: int
    running_ms: int
    measured_ms: int
    """Todo lo medido con la máquina en marcha, con lo que no suma."""
    seen_running_ms: int = 0
    """«Visto por la cámara con la máquina en marcha»: lo mismo que ``measured_ms``, con el nombre
    que nunca se confunde con la exposición (A-154, R4)."""
    exposure_ms: int
    exposure_ratio: float | None
    """``exposure_ms / running_ms``; ``null`` sin marcha (nunca 0 ni 100 %)."""
    confirmed_ms: int
    pending_ms: int
    controlled_ms: int
    unobserved_ms: int
    false_alarm_ms: int
    authorized_ms: int
    stopped_presence_ms: int
    """Presencia con la máquina parada: no es exposición."""


class MeasuredInZoneOut(_Strict):
    """La exposición de un periodo desde la serie única del tiempo en zona (A-154, E5), en
    milisegundos enteros. Sin cifras (``null``) si ``status`` es ``not_computable`` (sin señal
    dura, D11: nunca 0) o ``unavailable`` (faltó un insumo)."""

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
    """Lo observable del periodo desde el día desde el que cuenta la zona (D8); en un nodo, el de
    la zona que más tuvo."""
    ratio: float | None
    """``counted_ms / observable_ms`` (D8); en un nodo se lee «hasta» y nunca pasa de 1;
    ``null`` sin cifras, sin nada observable o en una zona unipersonal."""
    trial_ms: int | None = None
    """Lo que habría sumado **antes** del instante desde el que cuenta la zona (A-152), haya
    llegado o no: del ensayo, no suma ni entra en lo observable ni en el porcentaje, igual que
    ``in_zone.trial_ms`` de Proceso (A-154, E7). 0 sin ensayo; ``null`` sin cifras."""


class MeasuredInZoneStatesOut(_Strict):
    confirmed_ms: int
    pending_ms: int
    controlled_ms: int
    counted_ms: int


class MeasuredInZoneHourOut(MeasuredInZoneStatesOut):
    """Una hora de pared de la planta (0 a 23). El día del atraso de hora, la que se repite sale
    una vez con lo de sus dos pasadas (R-EXP-9)."""

    hour: int


class MeasuredInZoneSpanOut(MeasuredInZoneStatesOut):
    """``[from, to)`` en minutos desde el inicio del día local (una ventana unipersonal puede
    terminar después del fin del día)."""

    from_: int = Field(serialization_alias="from")
    to: int


class MeasuredInZoneDayOut(MeasuredInZoneOut):
    hours: tuple[MeasuredInZoneHourOut, ...]
    """Las horas con algo; vacía en una zona unipersonal o sin cifras."""
    bands: tuple[MeasuredInZoneSpanOut, ...]
    """Las franjas del día; vacía en una zona unipersonal o sin cifras."""
    windows: tuple[MeasuredInZoneSpanOut, ...]
    """Solo en una zona unipersonal: sus ventanas cerradas que empiezan ese día (R-EXP-9)."""


class MeasuredCountsOut(_Strict):
    registered: int
    """Las observaciones sin contar las de riesgo controlado."""
    reviewed: int
    confirmed: int
    pending: int
    false_alarm: int
    authorized: int
    controlled: int


class MeasuredHourOut(_Strict):
    hour: int
    minutes_expected: int
    minutes_received: int
    running_ms: int
    exposure_ms: int
    confirmed_ms: int
    pending_ms: int
    controlled_ms: int
    unobserved_ms: int
    false_alarm_ms: int
    authorized_ms: int


class MeasuredSpanOut(_Strict):
    """``[from, to)`` en minutos desde el inicio del día local."""

    from_: int = Field(serialization_alias="from")
    to: int


class MeasuredBandOut(MeasuredSpanOut):
    exposure_ms: int


class MeasuredStopOut(_Strict):
    at: int
    duration_ms: int


class MeasuredPresenceOut(_Strict):
    at: int
    measured_ms: int
    entries: int
    state: MinuteState
    observation: int | None
    """Su posición en ``observations`` del mismo día."""


class MeasuredMomentOut(MeasuredSpanOut):
    measured_ms: int
    entries: int
    state: MinuteState
    observation: int | None


class MeasuredSpeedOut(_Strict):
    start: int
    step_minutes: int
    values: tuple[float | None, ...]
    running_mean: float | None


class MeasuredSignalOut(_Strict):
    signal_code: str
    asserted_ms: int
    valid_ms: int
    changes: int
    active: tuple[MeasuredSpanOut, ...]
    """Los tramos activos; solo en las señales de resguardo."""


class MeasuredObservationOut(_Strict):
    finding_state_id: uuid.UUID | None
    at: int
    started_at: str
    ended_at: str
    condition_ms: int
    exposure_ms: int | None
    """Lo visto en marcha en los minutos que le pertenecen (A-139); ``null`` en una zona
    unipersonal. No es su exposición: esa es ``time_in_zone_ms``."""
    state: MinuteState
    lifecycle_state: str
    closed: bool
    """¿La acción está cerrada con firma?"""
    standard_id: uuid.UUID
    standard_version: int
    time_in_zone_ms: int | None = None
    """Su tiempo en zona (A-153, A-154 R-EXP-8), el mismo de las listas y del detalle; ``null`` en
    una zona unipersonal (R-EXP-9) o si aún no se puede calcular."""
    time_in_zone_approximate: bool | None = None
    counted_ms: int | None = None
    """Lo que aporta a lo que suma (confirmado o por revisar); 0 si no suma; ``null`` si no es
    calculable o está por calcular."""
    controlled_ms: int | None = None
    """Lo que aporta como riesgo controlado, aparte (D3)."""
    counted_status: CountedStatus | None = None
    uncovered_ms: int | None = None
    """Lo de su tiempo en zona sin cobertura: «sin cobertura»."""
    shared_ms: int | None = None
    """Lo contado que se queda otra observación del mismo rato: «compartido»."""


class MeasuredDayOut(_Strict):
    day: str
    start: str
    minutes: int
    elapsed_minutes: int
    totals: MeasuredTotalsOut
    counts: MeasuredCountsOut
    active: tuple[MeasuredSpanOut, ...]
    """Cuándo estuvo activa la zona (montaje y uso aprobados)."""
    hours: tuple[MeasuredHourOut, ...]
    bands: tuple[MeasuredBandOut, ...]
    gaps: tuple[MeasuredSpanOut, ...]
    running: tuple[MeasuredSpanOut, ...]
    stops: tuple[MeasuredStopOut, ...]
    presence: tuple[MeasuredPresenceOut, ...]
    moments: tuple[MeasuredMomentOut, ...]
    exposure_moments: int
    longest_moment: int | None
    speed: MeasuredSpeedOut | None
    signals: tuple[MeasuredSignalOut, ...] | None
    """``null`` en un periodo de más de 7 días: no se leen."""
    observations: tuple[MeasuredObservationOut, ...]
    in_zone: MeasuredInZoneDayOut | None = None
    """La exposición del día (A-154, E5)."""


class MeasuredSpeedVariableOut(_Strict):
    code: str
    unit: str | None
    maximum: float | None


class MeasuredMachineOut(_Strict):
    threshold: float | None
    unit: str | None
    speed: MeasuredSpeedVariableOut | None


class MeasuredSignalDeclarationOut(_Strict):
    signal_code: str
    role: str
    description_es: str | None


class MeasuredZoneOut(_Strict):
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    node_id: uuid.UUID | None
    timezone: str
    single_occupancy: bool
    aggregation_minutes: int
    standard_es: str | None
    machine: MeasuredMachineOut | None
    signals: tuple[MeasuredSignalDeclarationOut, ...]
    totals: MeasuredTotalsOut
    counts: MeasuredCountsOut
    days: tuple[MeasuredDayOut, ...]
    in_zone: MeasuredInZoneOut | None = None
    """La exposición del periodo: sus días juntos (A-154, E5)."""
    counts_from: date | None = None
    """El día desde el que cuenta, si ya llegó (A-152): los anteriores son del ensayo."""


class MeasuredNodeOut(_Strict):
    """Las zonas de un nodo, sumadas. ``totals.running_ms`` es el mayor de las zonas y
    ``totals.exposure_ratio`` se lee «hasta»: con personas en dos zonas a la vez, cuenta en cada
    una. Los minutos son los de la zona con menos dato entre las que mandaron alguno. Las zonas sin
    nodo (``node_id`` nulo) no son la misma máquina: con más de una con datos, no hay porcentaje."""

    node_id: uuid.UUID | None
    zone_ids: tuple[uuid.UUID, ...]
    totals: MeasuredTotalsOut
    counts: MeasuredCountsOut
    top_zone_id: uuid.UUID | None
    top_zone_share: float | None
    in_zone: MeasuredInZoneOut | None = None
    """La exposición de sus zonas, rotulada «suma de las zonas» (R-EXP-10); ``ratio`` se lee
    «hasta»."""


class MeasuredExposureOut(_Strict):
    from_: str = Field(serialization_alias="from")
    to: str
    usage_notice_es: str
    """Texto fijo de BR-LAZ-123."""
    nodes: tuple[MeasuredNodeOut, ...]
    zones: tuple[MeasuredZoneOut, ...]


def measured_totals(totals: Totals, ratio: float | None) -> MeasuredTotalsOut:
    return MeasuredTotalsOut(
        minutes_expected=totals.minutes_expected,
        minutes_received=totals.minutes_received,
        running_ms=totals.running_ms,
        measured_ms=totals.measured_ms,
        exposure_ms=totals.exposure_ms,
        exposure_ratio=ratio,
        confirmed_ms=totals.confirmed_ms,
        pending_ms=totals.pending_ms,
        controlled_ms=totals.controlled_ms,
        unobserved_ms=totals.unobserved_ms,
        false_alarm_ms=totals.false_alarm_ms,
        authorized_ms=totals.authorized_ms,
        stopped_presence_ms=totals.stopped_presence_ms,
        seen_running_ms=totals.seen_running_ms,
    )


def measured_in_zone(
    figures: InZoneFigures | None, *, ratio: float | None = None, node: bool = False
) -> MeasuredInZoneOut | None:
    """La exposición de un periodo; en un nodo (``node``), con su porcentaje «hasta»."""
    if figures is None:
        return None
    return MeasuredInZoneOut(
        status=figures.status,
        in_progress=figures.in_progress,
        confirmed_ms=figures.confirmed_ms,
        pending_ms=figures.pending_ms,
        controlled_ms=figures.controlled_ms,
        counted_ms=figures.counted_ms,
        observable_ms=figures.observable_ms,
        ratio=ratio if node else figures.ratio,
        trial_ms=figures.trial_ms,
    )


def measured_in_zone_states(totals: StateTotals) -> dict[str, int]:
    return {
        "confirmed_ms": totals.confirmed_ms,
        "pending_ms": totals.pending_ms,
        "controlled_ms": totals.controlled_ms,
        "counted_ms": totals.confirmed_ms + totals.pending_ms,
    }


def measured_in_zone_hour(found: InZoneHour) -> MeasuredInZoneHourOut:
    return MeasuredInZoneHourOut(hour=found.hour, **measured_in_zone_states(found.totals))


def _in_zone_day(found: InZoneDay | None) -> MeasuredInZoneDayOut | None:
    head = measured_in_zone(None if found is None else found.figures)
    if found is None or head is None:
        return None
    return MeasuredInZoneDayOut(
        **head.model_dump(),
        hours=tuple(measured_in_zone_hour(hour) for hour in found.hours),
        bands=tuple(
            MeasuredInZoneSpanOut(
                from_=band.span[0], to=band.span[1], **measured_in_zone_states(band.totals)
            )
            for band in found.bands
        ),
        windows=tuple(
            MeasuredInZoneSpanOut(
                from_=window.span[0], to=window.span[1], **measured_in_zone_states(window.totals)
            )
            for window in found.windows
        ),
    )


def measured_counts(counts: Counts) -> MeasuredCountsOut:
    return MeasuredCountsOut(
        registered=counts.registered,
        reviewed=counts.reviewed,
        confirmed=counts.confirmed,
        pending=counts.pending,
        false_alarm=counts.false_alarm,
        authorized=counts.authorized,
        controlled=counts.controlled,
    )


def _spans(spans: tuple[tuple[int, int], ...]) -> tuple[MeasuredSpanOut, ...]:
    return tuple(MeasuredSpanOut(from_=low, to=high) for low, high in spans)


def _observation(found: ObservationReport) -> MeasuredObservationOut:
    in_zone = found.in_zone
    return MeasuredObservationOut(
        finding_state_id=found.finding_state_id,
        at=found.at,
        started_at=format_timestamp(found.started_at),
        ended_at=format_timestamp(found.ended_at),
        condition_ms=found.condition_ms,
        exposure_ms=found.exposure_ms,
        state=found.state,
        lifecycle_state=found.lifecycle_state,
        closed=found.closed,
        standard_id=found.standard_id,
        standard_version=found.standard_version,
        time_in_zone_ms=None if in_zone is None else in_zone.time_in_zone_ms,
        time_in_zone_approximate=None if in_zone is None else in_zone.approximate,
        counted_ms=None if in_zone is None else in_zone.counted_ms,
        controlled_ms=None if in_zone is None else in_zone.controlled_ms,
        counted_status=None if in_zone is None else in_zone.status,
        uncovered_ms=None if in_zone is None else in_zone.uncovered_ms,
        shared_ms=None if in_zone is None else in_zone.shared_ms,
    )


def _day(report: DayReport) -> MeasuredDayOut:
    return MeasuredDayOut(
        day=report.day.isoformat(),
        start=format_timestamp(report.start),
        minutes=report.minutes,
        elapsed_minutes=report.elapsed_minutes,
        totals=measured_totals(report.totals, report.totals.exposure_ratio),
        counts=measured_counts(report.counts),
        active=_spans(report.active),
        hours=tuple(
            MeasuredHourOut(
                hour=found.hour,
                minutes_expected=found.totals.minutes_expected,
                minutes_received=found.totals.minutes_received,
                running_ms=found.totals.running_ms,
                exposure_ms=found.totals.exposure_ms,
                confirmed_ms=found.totals.confirmed_ms,
                pending_ms=found.totals.pending_ms,
                controlled_ms=found.totals.controlled_ms,
                unobserved_ms=found.totals.unobserved_ms,
                false_alarm_ms=found.totals.false_alarm_ms,
                authorized_ms=found.totals.authorized_ms,
            )
            for found in report.hours
        ),
        bands=tuple(
            MeasuredBandOut(from_=band.span[0], to=band.span[1], exposure_ms=band.exposure_ms)
            for band in report.bands
        ),
        gaps=_spans(report.gaps),
        running=_spans(report.running),
        stops=tuple(
            MeasuredStopOut(at=stop.at, duration_ms=stop.duration_ms) for stop in report.stops
        ),
        presence=tuple(
            MeasuredPresenceOut(
                at=point.at,
                measured_ms=point.measured_ms,
                entries=point.entries,
                state=point.state,
                observation=point.observation,
            )
            for point in report.presence
        ),
        moments=tuple(
            MeasuredMomentOut(
                from_=moment.span[0],
                to=moment.span[1],
                measured_ms=moment.measured_ms,
                entries=moment.entries,
                state=moment.state,
                observation=moment.observation,
            )
            for moment in report.moments
        ),
        exposure_moments=report.exposure_moments,
        longest_moment=report.longest_moment,
        speed=None
        if report.speed is None
        else MeasuredSpeedOut(
            start=report.speed.start,
            step_minutes=report.speed.step_minutes,
            values=report.speed.values,
            running_mean=report.speed.running_mean,
        ),
        signals=None
        if report.signals is None
        else tuple(
            MeasuredSignalOut(
                signal_code=signal.signal_code,
                asserted_ms=signal.asserted_ms,
                valid_ms=signal.valid_ms,
                changes=signal.changes,
                active=_spans(signal.spans),
            )
            for signal in report.signals
        ),
        observations=tuple(_observation(found) for found in report.observations),
        in_zone=_in_zone_day(report.in_zone),
    )


def _machine(machine: Machine) -> MeasuredMachineOut:
    return MeasuredMachineOut(
        threshold=machine.threshold,
        unit=machine.unit,
        speed=None
        if machine.speed is None
        else MeasuredSpeedVariableOut(
            code=machine.speed.code, unit=machine.speed.unit, maximum=machine.speed.maximum
        ),
    )


def _zone(zone: ZoneReport) -> MeasuredZoneOut:
    return MeasuredZoneOut(
        zone_id=zone.place.zone_id,
        plant_id=zone.place.plant_id,
        node_id=zone.place.node_id,
        timezone=zone.place.timezone,
        single_occupancy=zone.single_occupancy,
        aggregation_minutes=zone.aggregation_minutes,
        standard_es=zone.standard_es,
        machine=None if zone.machine is None else _machine(zone.machine),
        signals=tuple(
            MeasuredSignalDeclarationOut(
                signal_code=signal.signal_code,
                role=signal.role,
                description_es=signal.description_es,
            )
            for signal in zone.signals
        ),
        totals=measured_totals(zone.totals, zone.totals.exposure_ratio),
        counts=measured_counts(zone.counts),
        days=tuple(_day(report) for report in zone.days),
        in_zone=measured_in_zone(zone.in_zone),
        counts_from=zone.place.counts_from,
    )


def measured_node(node: NodeReport) -> MeasuredNodeOut:
    """Las zonas de un nodo, sumadas (también en el resumen)."""
    return MeasuredNodeOut(
        node_id=node.node_id,
        zone_ids=node.zone_ids,
        totals=measured_totals(node.totals.totals, node.totals.exposure_ratio),
        counts=measured_counts(node.totals.counts),
        top_zone_id=None if node.totals.top_zone is None else node.zone_ids[node.totals.top_zone],
        top_zone_share=node.totals.top_share,
        in_zone=None
        if node.in_zone is None
        else measured_in_zone(node.in_zone.figures, ratio=node.in_zone.ratio, node=True),
    )


def measured_view(report: MeasuredReport) -> MeasuredExposureOut:
    return MeasuredExposureOut(
        from_=report.first_day.isoformat(),
        to=report.last_day.isoformat(),
        usage_notice_es=MEASURED_NOTICE_ES,
        nodes=tuple(measured_node(node) for node in report.nodes),
        zones=tuple(_zone(zone) for zone in report.zones),
    )


def _body(report: MeasuredReport) -> bytes:
    return measured_view(report).model_dump_json(by_alias=True).encode()


def measured_date(value: str) -> date:
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
    if not _FIRST_YEAR <= day.year <= _LAST_YEAR:
        # En los bordes del calendario, el día siguiente o su inicio en UTC no existen.
        raise ApiError(ApiErrorCode.INVALID_REQUEST)
    return day


def measured_router() -> APIRouter:
    router = APIRouter(tags=["acreditación"])

    @router.get(
        MEASURED_PATH,
        dependencies=[requires(_READ), Depends(exact_query("from", "to", "zone_id"))],
        response_model=MeasuredExposureOut,
        summary="Métricas por zona y día: la exposición (tiempo en zona) y lo visto en marcha",
    )
    async def get_measured_exposure(
        request: Request,
        services: Services,
        from_: Annotated[str, Query(alias="from", pattern=_DAY_PATTERN)],
        to: Annotated[str, Query(pattern=_DAY_PATTERN)],
        zone_id: uuid.UUID | None = None,
    ) -> Response:
        measured = installed(services.measured)
        try:
            report = await measured.report(
                request_context(request),
                first_day=measured_date(from_),
                last_day=measured_date(to),
                zone_id=zone_id,
            )
        except MeasuredPeriodInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        except MeasuredPeriodTooLong:
            raise ApiError(ApiErrorCode.PERIOD_TOO_LONG) from None
        # Un mes de dos zonas son 3 MB: montarlo y escribirlo tampoco ocupa el bucle de eventos.
        response = Response(await measured.pool.run(_body, report), media_type="application/json")
        no_store(response)
        return response

    return router
