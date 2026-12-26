"""Lectura del minuto a minuto de una zona y de los indicadores por turno, día y mes (TASK-630;
V3.3, V3.9 y V3.10; BR-LAZ-06 y 122).

Las dos operaciones exigen ``metrics.read`` (en la matriz, coordinador SST y gerente de planta),
con el alcance de zona de las métricas (SCR-13). Son lecturas de datos de máquina agregados: no
escriben en el expediente ni en la auditoría (una denegación sí deja su ``authorization_denied``).
Ningún paso lee la hora del sistema: ``Clock`` inyectado.

**Serie por minuto** (``minutes``, ``GET /zones/{zone_id}/minutes``):

1. ``[start, end)`` de como mucho 24 h (si no, ``SeriesPeriodTooLong``; vacío o al revés,
   ``IndicatorsRequestInvalid``);
2. la zona en la organización del contexto (seguridad a nivel de fila) y ``metrics.read`` sobre
   ella; si no, ``authorization_denied`` y ``ResourceNotFound`` (``not_found``, nunca
   ``forbidden``, BR-NUC-09), también para una zona inexistente o de otra organización;
3. los minutos recibidos, uno por minuto y nodo; los que faltan **no** se rellenan (huecos
   explícitos): ``minutes_received`` frente a ``minutes_expected`` (los minutos que empiezan en el
   intervalo y antes de ahora);
4. en una zona **unipersonal** (``CatalogQueryPort.single_occupancy``), la serie se entrega sumada
   en ventanas del ancho de la zona (BR-LAZ-06): ``start`` y ``end`` tienen que ser inicios de
   ventana (si no, ``SeriesNotAligned``: con un intervalo libre, restar dos peticiones daría
   cualquier minuto) y una ventana que no terminó al menos ``CLOSED_GRACE`` antes de ahora no se
   devuelve. Si el puerto no
   responde, se agrega con ``FALLBACK_WINDOW_MINUTES``: agregar de más es reversible, exponer de
   menos no (PAT-LAZ-MAN-05). También la que hoy no lo es y lo era al ocurrir algún hallazgo cuya
   ventana toca los **días locales** del intervalo, con la mayor de las ventanas: la misma regla
   (``widest_window``) que
   ``GET /accreditation/measured-exposure``. Por días y no por el intervalo: los minutos de al
   lado, al detalle, dirían por diferencia el del hallazgo.

**Indicadores** (``indicators``, ``GET /indicators/shifts``): ``level`` (organización, planta,
área o zona) e ``id``, ``[first_day, last_day]`` en días locales (366 como mucho) y ``group_by``:

1. el nivel en la organización del contexto; ``organization`` solo con la propia. Una zona exige
   ``metrics.read`` sobre ella; los demás niveles, sobre **alguna** de sus zonas, y solo cuentan
   las zonas que la sesión puede leer (un coordinador de una zona que pide su área ve solo esa
   zona). Sin ninguna, ``not_found`` auditado;
2. con ``group_by = shift``, en una zona unipersonal (o cuya marca no se puede leer)
   ``ShiftsHiddenForSingleOccupancy`` (400 con ``fleet_indicators_single_occupancy_shift``): solo
   día y mes (Q3 del dueño, 02-12; BR-LAZ-122). Si entre las zonas pedidas hay una unipersonal,
   tampoco sale ningún día ni mes que no terminara al menos ``CLOSED_GRACE`` antes de ahora
   (``indicators.closed_rows``, BR-LAZ-06); las demás zonas no cambian;
3. con turnos configurados en la planta (un horario que rige antes del fin del periodo), las
   filas de ``fleet.zone_shift_summary`` por ``shift_date``; sin turnos, el **día natural** en
   la hora de la planta desde los minutos, con una fila por zona legible y día aunque no llegara
   ningún minuto (``minutes_received = 0``), ``group_by = day`` de 31 días como mucho
   (``CalendarDaysTooLong``) y ``group_by = shift`` es ``ShiftsNotConfigured`` (400 con
   ``fleet_indicators_shifts_not_configured``). En el camino de turnos, un turno sin minutos
   no tiene fila (el resumen de TASK-618 no la escribe);
4. **la exposición** (A-154, E7): por cada zona, los meses que tocan sus filas con **los mismos
   insumos que el indicador mensual** (``ExposureService.month_inputs``, con el mismo reloj de la
   lectura; ``series_month``) y, fila a fila, su serie cortada por instante
   (``indicators.with_in_zone``). Así siguen sus reglas: lo no
   observable fuera, la falsa alarma y el trabajo autorizado sin ningún instante, el riesgo
   controlado aparte y, en una zona unipersonal, solo ventanas cerradas. Un mes sin señal dura deja
   las filas que toca «no calculable»; uno cuyo insumo no se pudo leer, «sin dato»
   (``unavailable``): lo demás de la fila (minutos, marcha, señales) se sirve igual. La cobertura
   se lee con ``CoverageService`` y deja su ``coverage_read``, como el mensual (BR-NUC-59);
5. la agregación y los cocientes, en ``fleet.application.indicators``.

**El ensayo** (A-152), con una sola regla, la misma pida el rango que pida: lo anterior al instante
desde el que cuenta cada zona (``trial_cuts``: la medianoche de su ``counts_from`` en la hora de la
planta, haya llegado o no) no suma ni entra en el porcentaje y sale aparte (``in_zone.trial_ms``).
Si el rango **cruza** la fecha, los días anteriores no se suman (A-152, punto 3, también lo de
máquina) y ``counts_from`` del informe lo dice; un periodo entero anterior se ve completo, con su
exposición en ``trial_ms``. Lo que suma no cambia con el rango.

``process_rows``, ``trial_cuts`` y ``closed_rows`` son los mismos que usa el comprobador de
coherencia (``accreditation.coherence.reader``) para leer Proceso como lo sirve esta lectura.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, NoReturn, Protocol
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposurePeriodInvalid,
    MonthInputs,
)
from vigia_platform.accreditation.exposure.time_in_zone_worker import months_of
from vigia_platform.catalog.domain.ports import (
    PortLimitExceeded,
    PortQueryInvalid,
    SingleOccupancy,
)
from vigia_platform.fleet.adapters.postgres.zone_minute_queries import (
    PlantPlace,
    ZoneMinuteQueries,
    ZonePlace,
    ZoneRow,
)
from vigia_platform.fleet.application.indicators import (
    GroupBy,
    IndicatorGroup,
    IndicatorLevel,
    InZoneStatus,
    MinutePoint,
    PeriodRow,
    SeriesMonth,
    Treatments,
    aggregate,
    aligned,
    bucketed,
    calendar_day_bounds,
    closed_rows,
    expected_minutes,
    select,
    with_in_zone,
)
from vigia_platform.identity.authz.authorize import Resource, ResourceNotFound, decide
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.loop.calendar import month_bounds
from vigia_platform.loop.domain.time_aggregation import MAX_WINDOW_MINUTES
from vigia_platform.loop.domain.zone_exposure import counted_instants
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import ReadRows

__all__ = [
    "CLOSED_GRACE",
    "FALLBACK_WINDOW_MINUTES",
    "MAX_CALENDAR_DAYS",
    "MAX_DAYS",
    "MAX_SERIES",
    "CalendarDaysTooLong",
    "IndicatorReport",
    "IndicatorsRequestInvalid",
    "MinuteSeries",
    "SeriesNotAligned",
    "SeriesPeriodTooLong",
    "ShiftsHiddenForSingleOccupancy",
    "ShiftsNotConfigured",
    "ZoneIndicators",
    "process_rows",
    "series_month",
    "trial_cuts",
    "zone_months",
]

MAX_SERIES: Final = timedelta(hours=24)
"""La serie por minuto, de un día como mucho."""
MAX_DAYS: Final = 366
"""Los indicadores, de un año como mucho."""
MAX_CALENDAR_DAYS: Final = 31
"""Por día natural (planta sin turnos, sumado desde los minutos), un mes como mucho."""
CLOSED_GRACE: Final = timedelta(hours=1)
"""Margen de gracia de una zona unipersonal (BR-LAZ-06): un periodo (ventana, turno, día o mes)
se sirve solo si terminó al menos esto antes de ahora, para que los datos que llegan tarde no lo
cambien después de servido (la diferencia daría lo ocurrido en ese rato)."""
FALLBACK_WINDOW_MINUTES: Final = 60
"""Ventana con la que se agrega si la marca unipersonal no se puede leer (fallo cerrado)."""
OCCUPANCY_BATCH: Final = 50
"""Zonas por consulta de ``single_occupancy_many`` (su tope)."""
_KEY: Final = PermissionKey.METRICS_READ
_AREA_KIND: Final = "area"


class IndicatorsRequestInvalid(ValueError):
    """Intervalo vacío o al revés: ``invalid_request``."""


class SeriesPeriodTooLong(ValueError):
    """Más de 24 h de serie o más de 366 días de indicadores: ``period_too_long``."""


class SeriesNotAligned(ValueError):
    """Serie de una zona unipersonal con ``from`` o ``to`` fuera de la cuadrícula de su ventana."""


class CalendarDaysTooLong(ValueError):
    """``group_by = day`` por día natural de más de ``MAX_CALENDAR_DAYS`` días."""


class ShiftsNotConfigured(Exception):
    """``group_by = shift`` en una planta sin turnos configurados."""


class ShiftsHiddenForSingleOccupancy(Exception):
    """``group_by = shift`` sobre una zona unipersonal: solo día y mes (BR-LAZ-122, Q3)."""


class IndicatorsAuthorizer(Protocol):
    """``identity.authz.authorize.Authorizer``."""

    @property
    def provider_organization_id(self) -> uuid.UUID: ...

    async def authorize(
        self, context: ScopeContext, key: PermissionKey | str, resource: Resource
    ) -> ScopeContext: ...

    async def deny(
        self, context: ScopeContext, key: PermissionKey | str, resource: Resource
    ) -> NoReturn: ...


class OccupancyCatalog(Protocol):
    """Lo que la lectura usa de ``CatalogQueryPort`` (U-03)."""

    async def single_occupancy(
        self, context: ScopeContext, zone_id: uuid.UUID, at: datetime | None = None
    ) -> SingleOccupancy: ...

    async def single_occupancy_many(
        self, context: ScopeContext, zone_ids: Sequence[uuid.UUID], at: datetime | None = None
    ) -> tuple[SingleOccupancy, ...]: ...


_PORT_DOWN: Final = (ResourceNotFound, PortQueryInvalid, PortLimitExceeded, LookupError)
"""Lo que hace que la marca unipersonal no se pueda leer: se agrega por defecto."""


class ExposureInputs(Protocol):
    """Lo que la lectura usa de ``ExposureService``: los insumos del indicador mensual."""

    async def month_inputs(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: str,
        *,
        now: datetime | None = None,
    ) -> MonthInputs: ...


def series_month(inputs: MonthInputs) -> SeriesMonth:
    """Un mes del indicador mensual como lo pliega Proceso: su serie, lo observable desde
    ``counts_from`` (D8) y su ventana si es unipersonal."""
    window = inputs.window_minutes if inputs.single_occupancy else None
    if inputs.not_computable_reason_es is not None:
        return SeriesMonth(
            start=inputs.start,
            end=inputs.end,
            status=InZoneStatus.NOT_COMPUTABLE,
            window_minutes=window,
        )
    return SeriesMonth(
        start=inputs.start,
        end=inputs.end,
        status=InZoneStatus.COMPUTED,
        series=inputs.series(),
        observable=counted_instants(
            inputs.observable, (), inputs.span, counts_from=inputs.counts_from
        ),
        threshold_percent=inputs.threshold_percent,
        window_minutes=window,
    )


async def zone_months(
    exposure: ExposureInputs,
    context: ScopeContext,
    zone_id: uuid.UUID,
    timezone: str,
    start: datetime,
    end: datetime,
    now: datetime,
) -> tuple[SeriesMonth, ...]:
    """Los meses de la planta que toca ``[start, end)``, cada uno con los insumos del indicador
    mensual. Un mes que aún no empezó o anterior al alta de la zona no tiene nada; uno cuyo insumo
    falta, ``unavailable``."""
    found: list[SeriesMonth] = []
    for name in months_of(start, end, timezone):
        try:
            found.append(series_month(await exposure.month_inputs(context, zone_id, name, now=now)))
        except ExposurePeriodInvalid:
            first, last = month_bounds(timezone, name)
            found.append(SeriesMonth(start=first, end=last, status=InZoneStatus.COMPUTED))
        except (ExposureInputMissing, *_PORT_DOWN):
            # Sin cobertura, compuerta o catálogo (``catalog_at`` que no responde): la zona queda
            # «sin dato» y la respuesta sigue para las demás.
            first, last = month_bounds(timezone, name)
            found.append(SeriesMonth(start=first, end=last, status=InZoneStatus.UNAVAILABLE))
    return tuple(found)


def trial_cuts(
    zones: Iterable[tuple[uuid.UUID, date | None]], timezone_of: Mapping[uuid.UUID, str]
) -> dict[uuid.UUID, datetime]:
    """El instante desde el que cuenta cada zona con fecha (A-152): la medianoche de su
    ``counts_from`` en la hora de su planta, **haya llegado o no**. ``zones``: ``(zona, fecha)``;
    ``timezone_of``: el huso de cada zona."""
    return {
        zone_id: calendar_day_bounds(day, timezone_of[zone_id])[0]
        for zone_id, day in zones
        if day is not None
    }


def process_rows(
    rows: Iterable[PeriodRow],
    zones: frozenset[uuid.UUID],
    starts: Mapping[uuid.UUID, date] | None = None,
) -> tuple[PeriodRow, ...]:
    """Las filas de ``zones`` que Proceso sirve. ``starts`` (A-152, punto 3): si el rango pedido
    **cruza** el día desde el que cuenta una zona, sus días anteriores no se suman (lo de máquina
    tampoco); un periodo entero anterior se ve completo. La exposición no depende de esto: la corta
    ``trial_cuts`` por instante, pida el rango que pida."""
    cut = starts or {}
    return tuple(
        row
        for row in rows
        if row.zone_id in zones and row.shift_date >= cut.get(row.zone_id, row.shift_date)
    )


@dataclass(frozen=True, slots=True)
class MinuteSeries:
    zone_id: uuid.UUID
    single_occupancy: bool
    aggregation_minutes: int
    """1, o el ancho de la ventana en una zona unipersonal."""
    minutes_expected: int
    minutes_received: int
    points: tuple[MinutePoint, ...]


@dataclass(frozen=True, slots=True)
class IndicatorReport:
    level: IndicatorLevel
    target_id: uuid.UUID
    group_by: GroupBy
    first_day: date
    last_day: date
    day_basis: str
    """``shift`` (días por ``shift_date``), ``calendar`` (días naturales) o ``mixed``."""
    groups: tuple[IndicatorGroup, ...]
    counts_from: date | None = None
    """El día desde el que se suma alguna de sus zonas, si cae dentro del periodo: lo anterior es
    del ensayo y no está en ``groups`` (``shared.trial``). Con varias, el último."""


@dataclass(frozen=True, slots=True)
class _Scope:
    plants: tuple[PlantPlace, ...]
    zones: tuple[ZoneRow, ...]
    """Las zonas del nivel: las candidatas a leer."""
    resource: Resource


def _local_days(start: datetime, end: datetime, timezone: str) -> tuple[datetime, datetime]:
    """Los días locales enteros que toca ``[start, end)``."""
    zone = ZoneInfo(timezone)
    last = end - timedelta(microseconds=1)
    return (
        calendar_day_bounds(start.astimezone(zone).date(), timezone)[0],
        calendar_day_bounds(last.astimezone(zone).date(), timezone)[1],
    )


@repository
class ZoneIndicators:
    """``GET /zones/{zone_id}/minutes`` y ``GET /indicators/shifts``."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        authorizer: IndicatorsAuthorizer,
        catalog: OccupancyCatalog,
        clock: Clock,
        exposure: ExposureInputs | None = None,
    ) -> None:
        self._database = database
        self._authorizer = authorizer
        self._catalog = catalog
        self._clock = clock
        self._exposure = exposure

    def __repr__(self) -> str:
        return "ZoneIndicators()"

    # --- Serie por minuto ------------------------------------------------------------------------

    async def minutes(
        self, context: ScopeContext, zone_id: uuid.UUID, start: datetime, end: datetime
    ) -> MinuteSeries:
        """Los minutos recibidos de la zona en ``[start, end)`` (ver el módulo)."""
        if end <= start:
            raise IndicatorsRequestInvalid("to debe ser posterior a from")
        if end - start > MAX_SERIES:
            raise SeriesPeriodTooLong("la serie por minuto es de 24 h como mucho")
        queries = ZoneMinuteQueries(context.organization_id)

        async def place_of(rows: ReadRows) -> ZonePlace | None:
            return await queries.zone(rows, zone_id)

        place = await self._database.read_many(context, place_of)
        if place is None:
            # Inexistente o de otra organización: la misma respuesta, auditada.
            await self._authorizer.deny(
                context, _KEY, Resource(context.organization_id, "zone", zone_id)
            )
        authorized = await self._authorizer.authorize(
            context, _KEY, Resource.zone(context.organization_id, place.plant_id, zone_id)
        )
        single, window = await self._occupancy(authorized, zone_id)
        first, last = _local_days(start, end, place.timezone)

        async def marked(rows: ReadRows) -> int | None:
            return await queries.marked_window(rows, place, first, last)

        widest = await self._database.read_many(authorized, marked)
        if widest is not None:
            single, window = True, max(widest, window if single else 0)
        if single and not (aligned(start, window) and aligned(end, window)):
            # BR-LAZ-06: con un intervalo libre, restar dos peticiones daría cualquier minuto.
            raise SeriesNotAligned("from y to deben ser inicios de la ventana de la zona")

        async def read(rows: ReadRows) -> tuple[MinutePoint, ...]:
            return await queries.minutes(rows, zone_id, start, end)

        points = await self._database.read_many(authorized, read)
        now = self._clock.now()
        if single:
            points = bucketed(points, window, now - CLOSED_GRACE)
            received = sum(point.minutes_received for point in points)
        else:
            received = len({point.minute for point in points})
        return MinuteSeries(
            zone_id=zone_id,
            single_occupancy=single,
            aggregation_minutes=window if single else 1,
            minutes_expected=expected_minutes(start, end, now),
            minutes_received=received,
            points=points,
        )

    async def _occupancy(self, context: ScopeContext, zone_id: uuid.UUID) -> tuple[bool, int]:
        """La marca unipersonal y la ventana; sin respuesta, unipersonal con la de reserva."""
        try:
            answer = await self._catalog.single_occupancy(context, zone_id)
        except _PORT_DOWN:
            return True, FALLBACK_WINDOW_MINUTES
        return answer.single_occupancy, answer.aggregation_window_minutes

    async def _single_zones(
        self, context: ScopeContext, zone_ids: Iterable[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """Las zonas unipersonales, o cuya marca no se puede leer, de ``zone_ids``."""
        ordered = sorted(set(zone_ids), key=str)
        single: set[uuid.UUID] = set()
        for index in range(0, len(ordered), OCCUPANCY_BATCH):
            batch = ordered[index : index + OCCUPANCY_BATCH]
            try:
                answers = await self._catalog.single_occupancy_many(context, batch)
            except _PORT_DOWN:
                for zone_id in batch:
                    if (await self._occupancy(context, zone_id))[0]:
                        single.add(zone_id)
                continue
            single.update(answer.zone_id for answer in answers if answer.single_occupancy)
        return frozenset(single)

    # --- Indicadores -----------------------------------------------------------------------------

    async def indicators(
        self,
        context: ScopeContext,
        *,
        level: IndicatorLevel,
        target_id: uuid.UUID,
        group_by: GroupBy,
        first_day: date,
        last_day: date,
    ) -> IndicatorReport:
        """Los indicadores de ``target_id`` en ``level`` por ``group_by`` (ver el módulo)."""
        if last_day < first_day:
            raise IndicatorsRequestInvalid("to debe ser igual o posterior a from")
        if (last_day - first_day).days + 1 > MAX_DAYS:
            raise SeriesPeriodTooLong("los indicadores son de 366 días como mucho")
        organization_id = context.organization_id
        queries = ZoneMinuteQueries(organization_id)
        scope = await self._scope(context, queries, level, target_id)
        readable = await self._readable(context, level, scope)
        if (
            group_by is GroupBy.SHIFT
            and level is IndicatorLevel.ZONE
            and await self._single_zones(context, (target_id,))
        ):
            raise ShiftsHiddenForSingleOccupancy()
        zones = frozenset(zone.zone_id for zone in readable)
        timezones = {
            plant.plant_id: plant.timezone
            for plant in scope.plants
            if any(plant.plant_id == zone.plant_id for zone in readable)
        }
        days = (last_day - first_day).days + 1
        zone_filter = target_id if level is IndicatorLevel.ZONE else None
        # Las que empiezan a contar dentro del periodo: sus días anteriores no se suman.
        starts = {
            zone.zone_id: zone.counts_from
            for zone in readable
            if zone.counts_from is not None and first_day < zone.counts_from <= last_day
        }
        now = self._clock.now()

        async def read(rows: ReadRows) -> tuple[frozenset[uuid.UUID], tuple[PeriodRow, ...]]:
            with_shifts = await queries.shift_plants(rows, timezones, last_day)
            if group_by is GroupBy.SHIFT and with_shifts != frozenset(timezones):
                raise ShiftsNotConfigured()
            calendar = {plant: tz for plant, tz in timezones.items() if plant not in with_shifts}
            if group_by is GroupBy.DAY and calendar and days > MAX_CALENDAR_DAYS:
                raise CalendarDaysTooLong("por día natural, 31 días como mucho")
            found = (
                *await queries.shift_rows(
                    rows,
                    {plant: tz for plant, tz in timezones.items() if plant in with_shifts},
                    first_day,
                    last_day,
                    zone_filter,
                ),
                *await queries.calendar_rows(
                    rows,
                    calendar,
                    first_day,
                    last_day,
                    now,
                    readable,
                    zone_filter,
                ),
            )
            return with_shifts, select(process_rows(found, zones, starts), level, target_id)

        with_shifts, selected = await self._database.read_many(context, read)
        single = await self._single_zones(context, (row.zone_id for row in selected))
        if single and group_by is GroupBy.SHIFT:
            raise ShiftsHiddenForSingleOccupancy()
        if single:
            # BR-LAZ-06: con una zona unipersonal dentro, ningún periodo en curso ni recién
            # cerrado (restar dos peticiones daría lo ocurrido minuto a minuto).
            selected = closed_rows(selected, group_by, timezones, now - CLOSED_GRACE)

        async def treatments_of(rows: ReadRows) -> Treatments:
            return Treatments(await queries.treatments(rows, (row.zone_id for row in selected)))

        treatments = await self._database.read_many(context, treatments_of)
        months = await self._months(context, selected, timezones, single, now)
        plant_of = {zone.zone_id: zone.plant_id for zone in readable}
        cuts = trial_cuts(
            ((zone.zone_id, zone.trial_until) for zone in readable),
            {
                zone_id: timezones[plant]
                for zone_id, plant in plant_of.items()
                if plant in timezones
            },
        )
        selected = with_in_zone(
            selected, months, now=now, closed_before=now - CLOSED_GRACE, trial_before=cuts
        )
        return IndicatorReport(
            level=level,
            target_id=target_id,
            group_by=group_by,
            first_day=first_day,
            last_day=last_day,
            day_basis=_day_basis(with_shifts, frozenset(timezones)),
            groups=aggregate(
                selected,
                level=level,
                target_id=target_id,
                group_by=group_by,
                treatments=treatments,
            ),
            counts_from=max(starts.values(), default=None),
        )

    async def _months(
        self,
        context: ScopeContext,
        rows: Sequence[PeriodRow],
        timezones: Mapping[uuid.UUID, str],
        single: frozenset[uuid.UUID],
        now: datetime,
    ) -> dict[uuid.UUID, tuple[SeriesMonth, ...]]:
        """Los meses de cada zona que tocan sus filas (``zone_months``); sin el servicio de la
        exposición, ninguno (las filas quedan ``unavailable``). En una zona unipersonal, también
        el mes en que termina la ventana más ancha que empieza en su última fila."""
        if self._exposure is None:
            return {}
        spans: dict[uuid.UUID, tuple[str, datetime, datetime]] = {}
        for row in rows:
            timezone, start, end = spans.get(
                row.zone_id, (timezones[row.plant_id], row.start, row.end)
            )
            spans[row.zone_id] = (timezone, min(start, row.start), max(end, row.end))
        months: dict[uuid.UUID, tuple[SeriesMonth, ...]] = {}
        for zone_id, (timezone, start, end) in sorted(spans.items(), key=lambda i: str(i[0])):
            if zone_id in single:
                end += timedelta(minutes=MAX_WINDOW_MINUTES)
            months[zone_id] = await zone_months(
                self._exposure, context, zone_id, timezone, start, end, now
            )
        return months

    async def _scope(
        self,
        context: ScopeContext,
        queries: ZoneMinuteQueries,
        level: IndicatorLevel,
        target_id: uuid.UUID,
    ) -> _Scope:
        """El nivel pedido en la organización del contexto; si no existe, ``ResourceNotFound``."""
        organization_id = context.organization_id
        now = self._clock.now()

        async def resolve(rows: ReadRows) -> _Scope | None:
            if level is IndicatorLevel.ORGANIZATION:
                if target_id != organization_id:
                    return None
                return _Scope(
                    await queries.plants(rows),
                    await queries.zones(rows, now),
                    Resource.organization(organization_id),
                )
            if level is IndicatorLevel.ZONE:
                found = await queries.zones(rows, now, zone_id=target_id)
                if not found:
                    return None
                zone = found[0]
                return _Scope(
                    await queries.plants(rows, zone.plant_id),
                    found,
                    Resource.zone(organization_id, zone.plant_id, zone.zone_id),
                )
            plant_id = target_id
            if level is IndicatorLevel.AREA:
                area_plant = await queries.area(rows, target_id)
                if area_plant is None:
                    return None
                plant_id = area_plant
            plants = await queries.plants(rows, plant_id)
            if not plants:
                return None
            resource = (
                Resource.plant(organization_id, plant_id)
                if level is IndicatorLevel.PLANT
                else Resource(organization_id, _AREA_KIND, target_id, plant_id=plant_id)
            )
            return _Scope(plants, await queries.zones(rows, now, plant_id), resource)

        scope = await self._database.read_many(context, resolve)
        if scope is None:
            # Inexistente o de otra organización: la misma respuesta, auditada.
            resource = (
                Resource.organization(target_id)
                if level is IndicatorLevel.ORGANIZATION
                else Resource(organization_id, level.value, target_id)
            )
            await self._authorizer.deny(context, _KEY, resource)
        return scope

    async def _readable(
        self, context: ScopeContext, level: IndicatorLevel, scope: _Scope
    ) -> tuple[ZoneRow, ...]:
        """Las zonas del nivel que la sesión puede leer; sin ninguna, ``not_found`` auditado."""
        if level is IndicatorLevel.ZONE:
            await self._authorizer.authorize(context, _KEY, scope.resource)
            return scope.zones
        provider = self._authorizer.provider_organization_id
        readable = tuple(
            zone
            for zone in scope.zones
            if decide(
                context,
                _KEY,
                Resource.zone(context.organization_id, zone.plant_id, zone.zone_id),
                provider_organization_id=provider,
            ).granted
        )
        if not readable:
            await self._authorizer.deny(context, _KEY, scope.resource)
        return readable


def _day_basis(with_shifts: frozenset[uuid.UUID], plants: frozenset[uuid.UUID]) -> str:
    if with_shifts == plants:
        return "shift"
    if not with_shifts:
        return "calendar"
    return "mixed"
