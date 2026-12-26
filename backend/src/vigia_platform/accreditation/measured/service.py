"""``MeasuredExposure``: la exposición medida por zona y día (A-139; BR-APP-28, BR-LAZ-06 y 116 a
123).

``GET /accreditation/measured-exposure?from=&to=[&zone_id=]`` con ``metrics.read`` y el alcance de
zona de las métricas. Son lecturas de datos de máquina agregados: no escriben en el expediente ni
en la auditoría (una denegación sí deja su ``authorization_denied``). Ningún paso lee la hora del
sistema: ``Clock`` inyectado.

1. ``[first_day, last_day]`` en días locales de cada planta, ``MAX_DAYS`` como mucho, y
   ``MAX_ZONE_DAYS`` entre todas las zonas pedidas (si no, ``MeasuredPeriodTooLong``);
2. con ``zone_id``, esa zona: inexistente, de otra organización o fuera de alcance responde
   ``ResourceNotFound`` (``not_found``, nunca ``forbidden``, BR-NUC-09). Sin ``zone_id``, las zonas
   que la sesión puede leer; sin ninguna, lo mismo;
3. el catálogo vigente al final de lo observado dice qué señal es la energía, con qué variable se
   lee la velocidad, qué señales son de resguardo o auxiliares y cómo se describen. Sin catálogo no
   hay velocidad, bajadas ni señales; las cifras no cambian. Las señales solo se leen hasta
   ``MAX_SIGNAL_DAYS`` días: en un periodo más largo son ``None``, nunca una lista vacía;
4. una zona **unipersonal**, o cuya marca no se puede leer, sale agregada a su ventana (BR-LAZ-06).
   También la que hoy no lo es y lo era al ocurrir alguna observación del periodo: se agrega toda
   la zona, no solo esa observación, y con la mayor de las ventanas;
5. **la exposición** (A-154, E5): los insumos de cada mes que tocan los días, con el mismo cálculo
   que el indicador mensual (``ExposureService.month_inputs``: cobertura de U-02, compuerta de uso
   de U-03, episodios con su tiempo en zona, corte del ensayo), con el reloj de la petición. Su
   serie se pliega en ``measured.in_zone``. La cobertura se lee con ``CoverageService``, que deja
   su entrada ``coverage_read`` por cada mes y zona (BR-NUC-59): la consola solo pide Métricas a
   demanda. Si falta un insumo, la exposición de la zona es ``unavailable`` y lo demás sale igual;
   un mes anterior al alta de la zona, o que aún no empieza, no tiene nada observable;
6. el cálculo, en ``measured.compute``, y los totales de las zonas de cada nodo. Corre en el pool
   de CPU del proceso (``pool``), como la respuesta: la misma API atiende a los nodos, y un mes de
   dos zonas son cientos de milisegundos.

Los identificadores de las observaciones solo salen de las zonas en que la sesión tiene
``findings.read``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo

from vigia_contracts.models.enumerations import SignalRole

from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposurePeriodInvalid,
    MonthInputs,
)
from vigia_platform.accreditation.exposure.time_in_zone_worker import months_of
from vigia_platform.accreditation.measured.compute import (
    DEFAULT_BAND_STARTS,
    MINUTE,
    RECEIVE_GRACE,
    Counts,
    DayReport,
    MinuteInput,
    NodeTotals,
    ObservationInput,
    SignalReport,
    Totals,
    day_report,
    node_totals,
)
from vigia_platform.accreditation.measured.in_zone import (
    InZoneFigures,
    InZoneMonth,
    NodeInZone,
    ZoneInZone,
    combine,
    node_in_zone,
)
from vigia_platform.accreditation.measured.repository import (
    MeasuredQueries,
    SignalDay,
    SignalTotal,
    ZonePlace,
    ZoneSlots,
)
from vigia_platform.accreditation.measured.summary import (
    PeriodSummary,
    band_cuts,
    from_reports,
    period_summary,
)
from vigia_platform.catalog.domain.catalog_version import (
    AGGREGATION_WINDOW_MAX,
    ZoneCatalogVersion,
)
from vigia_platform.catalog.domain.ports import (
    MAX_SINGLE_OCCUPANCY_ZONES,
    PortLimitExceeded,
    PortQueryInvalid,
    SingleOccupancy,
)
from vigia_platform.fleet.application.zone_indicators import (
    CLOSED_GRACE,
    FALLBACK_WINDOW_MINUTES,
    trial_cuts,
)
from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound, decide
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.loop.calendar import month_bounds, period_of
from vigia_platform.loop.domain.episode_time_in_zone import MonthPart
from vigia_platform.loop.domain.time_aggregation import widest_window
from vigia_platform.loop.domain.zone_exposure import Span, counted_instants
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.cpu_pool import CpuPool
from vigia_platform.shared.db import ReadRows

__all__ = [
    "CATALOG_READS_AT_ONCE",
    "MAX_DAYS",
    "MAX_SIGNAL_DAYS",
    "MAX_SUMMARY_ZONE_DAYS",
    "MAX_ZONE_DAYS",
    "Machine",
    "MeasuredExposure",
    "MeasuredPeriodInvalid",
    "MeasuredPeriodTooLong",
    "MeasuredReport",
    "MeasuredSummary",
    "NodeReport",
    "SignalDeclaration",
    "SignalSummary",
    "SpeedVariable",
    "ZoneReport",
    "ZoneSummary",
    "band_starts_at",
    "in_zone_month",
    "read_in_zone",
    "windows_with_findings",
]

MAX_DAYS: Final = 31
"""Un mes como mucho."""
MAX_ZONE_DAYS: Final = 62
"""Zonas por días en una petición: un mes de 2 zonas, o un día de 62."""
MAX_SIGNAL_DAYS: Final = 7
"""Las señales salen en un día o una semana. En un mes serían cientos de miles de filas por zona."""
CATALOG_READS_AT_ONCE: Final = 2
"""Lecturas del catálogo a la vez en el resumen: cada una toma una conexión del pool de personas
(5 por proceso, ``person_pool_size``) y hay que dejar sitio a las demás peticiones."""
MAX_SUMMARY_ZONE_DAYS: Final = 5 * MAX_DAYS
"""Un mes de 5 zonas, o una semana de 22. Medido (A-139, entrega 3): cada minuto leído pasa por la
seguridad a nivel de fila (unos 15 µs) y un mes de 5 zonas tarda de 4 a 5 s en el PC del ensayo;
con el doble se acercaría a los 10 s en que la consola deja de esperar una lectura. Con más, la
respuesta es ``period_too_long`` y la consola pide elegir menos zonas o menos días."""
_READ: Final = PermissionKey.METRICS_READ
_PORT_DOWN: Final = (ResourceNotFound, PortQueryInvalid, PortLimitExceeded, LookupError)
_SHOWN_ROLES: Final = (SignalRole.GUARD.value, SignalRole.AUXILIARY.value)
"""Las señales que salen con sus sumas; de las de resguardo, también sus tramos activos."""
MAX_OBSERVATION_MONTHS: Final = 4
"""Meses de más que se leen como mucho para la cifra de las observaciones de los días pedidos (un
episodio que cruza de mes arrastra el otro); las que tocan más quedan «por calcular»."""
_NO_THRESHOLD: Final = 100
"""El umbral de un mes sin insumos (anterior al alta o que aún no empieza) si no se leyó ningún
otro de la zona: nada es observable, así que el periodo es ``partial``, nunca un cero completo."""
_ZONE_NOT_FOUND: Final = "zone_not_found"

type _Bands = Sequence[tuple[datetime, tuple[time, ...]]]


class MeasuredPeriodInvalid(ValueError):
    """``to`` anterior a ``from``: ``invalid_request``."""


class MeasuredPeriodTooLong(ValueError):
    """Más de ``MAX_DAYS`` días, o de ``MAX_ZONE_DAYS`` entre todas las zonas."""


class MeasuredMonths(Protocol):
    """Lo que la lectura usa de ``ExposureService``: los insumos del indicador de un mes."""

    async def month_inputs(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: str,
        *,
        now: datetime | None = None,
    ) -> MonthInputs: ...


class MeasuredCatalog(Protocol):
    """Lo que la lectura usa de ``CatalogQueryPort`` (U-03)."""

    async def catalog_at(
        self, context: ScopeContext, zone_id: uuid.UUID, at: datetime
    ) -> ZoneCatalogVersion: ...

    async def single_occupancy_many(
        self, context: ScopeContext, zone_ids: Sequence[uuid.UUID], at: datetime | None = None
    ) -> tuple[SingleOccupancy, ...]: ...


@dataclass(frozen=True, slots=True)
class SpeedVariable:
    code: str
    unit: str | None
    maximum: float | None
    """El tope de la escala declarada en el catálogo."""


@dataclass(frozen=True, slots=True)
class Machine:
    """Cómo sabe la zona que la máquina está en marcha."""

    threshold: float | None
    """El valor a partir del cual está en marcha, si la señal sale de una lectura analógica."""
    unit: str | None
    speed: SpeedVariable | None


@dataclass(frozen=True, slots=True)
class SignalDeclaration:
    signal_code: str
    role: str
    description_es: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneReport:
    place: ZonePlace
    single_occupancy: bool
    aggregation_minutes: int
    """1, o el ancho de la ventana en una zona unipersonal."""
    standard_es: str | None
    """El primer estándar declarado de la zona: qué no debe pasar ahí."""
    machine: Machine | None
    signals: tuple[SignalDeclaration, ...]
    totals: Totals
    counts: Counts
    days: tuple[DayReport, ...]

    @property
    def in_zone(self) -> InZoneFigures | None:
        """La exposición del periodo: sus días juntos (A-154, E5)."""
        found = [day.in_zone.figures for day in self.days if day.in_zone is not None]
        return combine(found) if found and len(found) == len(self.days) else None


@dataclass(frozen=True, slots=True)
class NodeReport:
    node_id: uuid.UUID | None
    zone_ids: tuple[uuid.UUID, ...]
    totals: NodeTotals
    in_zone: NodeInZone | None = None
    """La suma de la exposición de sus zonas (R-EXP-10); ``None`` si a alguna le falta."""


@dataclass(frozen=True, slots=True)
class MeasuredReport:
    first_day: date
    last_day: date
    nodes: tuple[NodeReport, ...]
    zones: tuple[ZoneReport, ...]


@dataclass(frozen=True, slots=True)
class SignalSummary:
    """Lo único que se dice de una señal en una semana o un mes: nunca un porcentaje."""

    signal_code: str
    role: str
    description_es: str | None
    unchanged: bool
    """Marcó lo mismo en todo lo que tuvo lectura (y tuvo alguna)."""
    opened_running: bool
    """Una de resguardo que se abrió (dejó de estar afirmada) con la máquina en marcha."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ZoneSummary:
    place: ZonePlace
    single_occupancy: bool
    aggregation_minutes: int
    standard_es: str | None
    period: PeriodSummary
    signals: tuple[SignalSummary, ...] | None
    """``None`` en una zona unipersonal: sus señales llevan el minuto."""

    @property
    def totals(self) -> Totals:
        return self.period.totals

    @property
    def counts(self) -> Counts:
        return self.period.counts

    @property
    def in_zone(self) -> InZoneFigures | None:
        return self.period.in_zone


@dataclass(frozen=True, slots=True)
class MeasuredSummary:
    first_day: date
    last_day: date
    nodes: tuple[NodeReport, ...]
    zones: tuple[ZoneSummary, ...]


class _Placed(Protocol):
    """Una zona con sus sumas del periodo: un informe o un resumen."""

    @property
    def place(self) -> ZonePlace: ...

    @property
    def totals(self) -> Totals: ...

    @property
    def counts(self) -> Counts: ...

    @property
    def in_zone(self) -> InZoneFigures | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class _Declared:
    """Lo que el cálculo toma del catálogo de una zona."""

    standard_es: str | None = None
    energy: tuple[str, ...] = ()
    machine: Machine | None = None
    signals: tuple[SignalDeclaration, ...] = ()

    @property
    def speed_code(self) -> str | None:
        if self.machine is None or self.machine.speed is None:
            return None
        return self.machine.speed.code


@dataclass(frozen=True, slots=True, kw_only=True)
class _Read:
    """Lo leído de la base, por zona (``bands``, por planta)."""

    minutes: Mapping[uuid.UUID, Sequence[MinuteInput]]
    observations: Mapping[uuid.UUID, Sequence[ObservationInput]]
    signals: Mapping[uuid.UUID, Sequence[SignalDay]] | None
    """``None`` si el periodo es demasiado largo para leerlas."""
    active: Mapping[uuid.UUID, Sequence[tuple[datetime, datetime]]]
    bands: Mapping[uuid.UUID, _Bands]
    windows: Mapping[uuid.UUID, int]
    """La ventana de cada zona que sale agregada, con las marcas de sus hallazgos."""


@dataclass(frozen=True, slots=True, kw_only=True)
class _SummaryRead:
    """Lo leído para el resumen, por zona: sumas de la base en las que no son unipersonales y los
    minutos, con su ventana, en las que sí."""

    slots: Mapping[uuid.UUID, ZoneSlots]
    minutes: Mapping[uuid.UUID, Sequence[MinuteInput]]
    observations: Mapping[uuid.UUID, Sequence[ObservationInput]]
    signals: Mapping[uuid.UUID, Sequence[SignalTotal]]
    cuts: Mapping[uuid.UUID, tuple[int, ...]]
    windows: Mapping[uuid.UUID, int]


def _day_start(day: date, timezone: str) -> datetime:
    return datetime.combine(day, time(), tzinfo=ZoneInfo(timezone)).astimezone(UTC)


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _machine(energy: Mapping[str, Any], variables: Sequence[Mapping[str, Any]]) -> Machine:
    """El umbral de marcha y la velocidad: la variable analógica que lee **la misma fuente** que la
    señal de energía, no la primera que aparezca."""
    threshold: Mapping[str, Any] = energy.get("analog_threshold") or {}
    source = energy.get("source")
    speed = next(
        (
            variable
            for variable in variables
            if threshold
            and source is not None
            and variable.get("kind") == "analog"
            and variable.get("source") == source
        ),
        None,
    )
    return Machine(
        threshold=_number(threshold.get("asserted_above")),
        unit=threshold.get("unit"),
        speed=None
        if speed is None
        else SpeedVariable(
            str(speed["code"]),
            speed.get("unit"),
            _number((speed.get("scale") or {}).get("at_20_ma")),
        ),
    )


def _from_catalog(payload: Mapping[str, Any]) -> _Declared:
    signals: Sequence[Mapping[str, Any]] = payload.get("signals") or ()
    standards: Sequence[Mapping[str, Any]] = payload.get("standards") or ()
    context: Mapping[str, Any] = payload.get("process_context") or {}
    energy = [signal for signal in signals if signal.get("role") == SignalRole.ENERGY.value]
    shown = [signal for signal in signals if signal.get("role") in _SHOWN_ROLES]
    return _Declared(
        standard_es=standards[0].get("declared_text") if standards else None,
        energy=tuple(str(signal["code"]) for signal in energy),
        machine=_machine(energy[0], context.get("variables") or ()) if energy else None,
        signals=tuple(
            SignalDeclaration(str(each["code"]), str(each["role"]), each.get("description_es"))
            for each in sorted(shown, key=lambda each: each["role"] != SignalRole.GUARD.value)
        ),
    )


def band_starts_at(versions: _Bands, end: datetime) -> tuple[time, ...]:
    """Las horas en que empiezan los turnos del día que termina en ``end``: la última versión que
    entró antes; en un día anterior a la primera, la primera. Sin horario, 4 franjas de 6 h."""
    if not versions:
        return DEFAULT_BAND_STARTS
    current = [starts for since, starts in versions if since < end]
    return current[-1] if current else versions[0][1]


def _signal_reports(
    declared: Sequence[SignalDeclaration], found: Sequence[SignalDay], day: date, start: datetime
) -> tuple[SignalReport, ...]:
    """Las señales declaradas con lectura ese día; los tramos, solo de las de resguardo."""
    of_day = {each.signal_code: each for each in found if each.day == day}
    return tuple(
        SignalReport(
            signal_code=each.signal_code,
            asserted_ms=each.asserted_ms,
            valid_ms=each.valid_ms,
            changes=each.changes,
            spans=tuple(
                ((since - start) // MINUTE, (until - start) // MINUTE + 1)
                for since, until in each.active
                if signal.role == SignalRole.GUARD.value
            ),
        )
        for signal in declared
        if (each := of_day.get(signal.signal_code)) is not None
    )


def in_zone_month(inputs: MonthInputs) -> InZoneMonth:
    """Un mes de la serie única tal como lo pliega el indicador mensual (A-154, E5)."""
    computable = inputs.not_computable_reason_es is None
    return InZoneMonth(
        part=MonthPart(
            span=inputs.span,
            computable=computable,
            counted=inputs.counted() if computable else (),
            series=inputs.series(),
            losses=inputs.losses,
        ),
        observable=counted_instants(
            inputs.observable, (), inputs.span, counts_from=inputs.counts_from
        )
        if computable
        else (),
        threshold_percent=inputs.threshold_percent,
    )


def _nothing_observable(timezone: str, name: str, threshold_percent: int) -> InZoneMonth:
    """Un mes sin insumos: anterior al alta de la zona o que aún no empieza."""
    start, end = month_bounds(timezone, name)
    return InZoneMonth(
        part=MonthPart(span=Span(start, end), computable=True, counted=(), series=(), losses=()),
        observable=(),
        threshold_percent=threshold_percent,
    )


async def read_in_zone(
    exposure: MeasuredMonths,
    context: ScopeContext,
    *,
    zone_id: uuid.UUID,
    timezone: str,
    months: Sequence[str],
    now: datetime,
    pool: CpuPool | None = None,
    trial_until: date | None = None,
) -> ZoneInZone:
    """Los meses ``months`` de la serie única de una zona, con el reloj ``now`` de la lectura. Si
    falta un insumo, ``missing`` dice cuál y no hay meses (ninguna cifra a medias). La serie de
    cada mes se arma en el pool de CPU (``pool``), como el cálculo del día: un mes de una zona con
    muchos episodios son decenas de milisegundos que no ocupan el bucle de eventos. Sin pool
    (pruebas sin proceso), en el mismo hilo. ``trial_until``: el día desde el que cuenta la zona,
    haya llegado o no; su instante (``trial_cuts``, la regla de Proceso) aparta lo del ensayo."""
    cut = trial_cuts([(zone_id, trial_until)], {zone_id: timezone}).get(zone_id)
    found: dict[str, InZoneMonth] = {}
    empty: list[str] = []
    for name in sorted(set(months)):
        try:
            inputs = await exposure.month_inputs(context, zone_id, name, now=now)
        except ExposurePeriodInvalid:
            empty.append(name)
            continue
        except ExposureInputMissing as missing:
            return ZoneInZone(months=(), missing=str(missing.detail_code.value), trial_before=cut)
        except ResourceNotFound:
            return ZoneInZone(months=(), missing=_ZONE_NOT_FOUND, trial_before=cut)
        found[name] = (
            in_zone_month(inputs) if pool is None else await pool.run(in_zone_month, inputs)
        )
    threshold = next((month.threshold_percent for month in found.values()), _NO_THRESHOLD)
    for name in empty:
        found[name] = _nothing_observable(timezone, name, threshold)
    return ZoneInZone(months=tuple(found[name] for name in sorted(found)), trial_before=cut)


def _day_months(days: Sequence[date], timezone: str, tail_minutes: int) -> set[str]:
    """Los meses de los días locales ``days`` y, si una ventana unipersonal puede pasar del último,
    el del final de esa ventana."""
    names = {period_of(_day_start(day, timezone), timezone) for day in days}
    if tail_minutes:
        last = _day_start(days[-1] + timedelta(days=1), timezone)
        names.add(period_of(last + (tail_minutes - 1) * MINUTE, timezone))
    return names


def windows_with_findings(
    marks: Mapping[uuid.UUID, int],
    observations: Mapping[uuid.UUID, Sequence[ObservationInput]],
    spans: Mapping[uuid.UUID, tuple[datetime, datetime]],
) -> dict[uuid.UUID, int]:
    """La ventana de cada zona: la de su marca de hoy o la de un hallazgo cuya ventana toca el
    periodo (``widest_window``), la mayor."""
    windows = dict(marks)
    for zone, found in observations.items():
        marked = (
            (each.started_at, each.ended_at, each.window_minutes)
            for each in found
            if each.window_minutes is not None
        )
        widest = widest_window(marked, *spans[zone])
        if widest is not None:
            windows[zone] = max(windows.get(zone, 0), widest)
    return windows


@repository
class MeasuredExposure:
    """``GET /accreditation/measured-exposure``."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        authorizer: Authorizer,
        catalog: MeasuredCatalog,
        exposure: MeasuredMonths,
        clock: Clock,
        pool: CpuPool,
    ) -> None:
        self._database = database
        self._authorizer = authorizer
        self._catalog = catalog
        self._exposure = exposure
        self._clock = clock
        self.pool = pool

    def __repr__(self) -> str:
        return "MeasuredExposure()"

    async def report(
        self,
        context: ScopeContext,
        *,
        first_day: date,
        last_day: date,
        zone_id: uuid.UUID | None = None,
    ) -> MeasuredReport:
        """La exposición medida de una zona, o de todas las que la sesión puede leer."""
        count = (last_day - first_day).days + 1
        if count < 1:
            raise MeasuredPeriodInvalid("to debe ser igual o posterior a from")
        if count > MAX_DAYS:
            raise MeasuredPeriodTooLong("31 días como mucho")
        queries = MeasuredQueries(context.organization_id)
        places = await self._places(context, queries, zone_id)
        if len(places) * count > MAX_ZONE_DAYS:
            raise MeasuredPeriodTooLong("demasiadas zonas para ese periodo")
        now = self._clock.now()
        days = tuple(first_day + timedelta(days=index) for index in range(count))
        after = last_day + timedelta(days=1)
        windows = await self._windows(context, [place.zone_id for place in places])
        declared: dict[uuid.UUID, _Declared] = {}
        for place in places:
            at = min(now, _day_start(after, place.timezone)) - MINUTE
            declared[place.zone_id] = await self._declared(context, place.zone_id, at)
        spans = {
            place.zone_id: (
                _day_start(first_day, place.timezone),
                _day_start(after, place.timezone),
            )
            for place in places
        }

        async def read(rows: ReadRows) -> _Read:
            return await self._read(
                rows, queries, places, declared, windows, spans, count <= MAX_SIGNAL_DAYS, now
            )

        found = await self._database.read_many(context, read)
        in_zone = await self._in_zone(
            context,
            places,
            {place.zone_id: _report_months(place, place.counted(days), found) for place in places},
            now,
        )
        zones = []
        for place in places:
            with_ids = self._can(context, PermissionKey.FINDINGS_READ, place)
            zones.append(
                await self.pool.run(
                    _zone,
                    place,
                    declared[place.zone_id],
                    found,
                    place.counted(days),
                    now,
                    in_zone[place.zone_id],
                    with_ids=with_ids,
                )
            )
        return MeasuredReport(first_day, last_day, _nodes(zones), tuple(zones))

    async def summary(
        self,
        context: ScopeContext,
        *,
        first_day: date,
        last_day: date,
        zone_ids: Sequence[uuid.UUID] | None = None,
    ) -> MeasuredSummary:
        """El resumen por día, hora y franja de esas zonas, o de todas las que la sesión puede
        leer: las mismas cifras que ``report``, sin minutos, señales al minuto ni
        observaciones."""
        count = (last_day - first_day).days + 1
        if count < 1:
            raise MeasuredPeriodInvalid("to debe ser igual o posterior a from")
        if count > MAX_DAYS:
            raise MeasuredPeriodTooLong("31 días como mucho")
        queries = MeasuredQueries(context.organization_id)
        chosen = None if zone_ids is None else tuple(dict.fromkeys(zone_ids))
        if chosen is not None and len(chosen) * count > MAX_SUMMARY_ZONE_DAYS:
            raise MeasuredPeriodTooLong("demasiadas zonas para ese periodo")
        places = await self._chosen(context, queries, chosen)
        if len(places) * count > MAX_SUMMARY_ZONE_DAYS:
            raise MeasuredPeriodTooLong("demasiadas zonas para ese periodo")
        now = self._clock.now()
        days = tuple(first_day + timedelta(days=index) for index in range(count))
        after = last_day + timedelta(days=1)
        windows = await self._windows(context, [place.zone_id for place in places])
        # Los catálogos de las zonas a la vez, como mucho ``CATALOG_READS_AT_ONCE`` juntos.
        # Aquí la petición no retiene ninguna conexión ni transacción: `_places` y `_windows` ya
        # devolvieron las suyas y la lectura de los minutos (`read_many`) empieza después. Así, cada
        # lectura espera al pool sin que nadie de esta petición se lo impida.
        gate = asyncio.Semaphore(CATALOG_READS_AT_ONCE)

        async def catalog_of(place: ZonePlace) -> _Declared:
            async with gate:
                at = min(now, _day_start(after, place.timezone)) - MINUTE
                return await self._declared(context, place.zone_id, at)

        found_catalogs = await asyncio.gather(*(catalog_of(place) for place in places))
        declared = {
            place.zone_id: catalog for place, catalog in zip(places, found_catalogs, strict=True)
        }
        spans = {
            place.zone_id: (
                _day_start(first_day, place.timezone),
                _day_start(after, place.timezone),
            )
            for place in places
        }

        async def read(rows: ReadRows) -> _SummaryRead:
            return await self._summary_read(
                rows, queries, places, declared, windows, spans, now, days
            )

        found = await self._database.read_many(context, read)
        in_zone = await self._in_zone(
            context,
            places,
            {
                place.zone_id: _day_months(
                    place.counted(days), place.timezone, found.windows.get(place.zone_id, 0)
                )
                for place in places
            },
            now,
        )
        zones = [
            await self.pool.run(
                _zone_summary,
                place,
                declared[place.zone_id],
                found,
                place.counted(days),
                now,
                in_zone[place.zone_id],
            )
            for place in places
        ]
        return MeasuredSummary(first_day, last_day, _nodes(zones), tuple(zones))

    # --- pasos -----------------------------------------------------------------------------------

    async def _places(
        self, context: ScopeContext, queries: MeasuredQueries, zone_id: uuid.UUID | None
    ) -> tuple[ZonePlace, ...]:
        """Las zonas que la sesión puede leer; sin ninguna, ``not_found`` auditado."""
        organization_id = context.organization_id

        async def places(rows: ReadRows) -> tuple[ZonePlace, ...]:
            return await queries.places(rows, self._clock.now(), zone_id)

        readable = tuple(
            place
            for place in await self._database.read_many(context, places)
            if self._can(context, _READ, place)
        )
        if not readable:
            # Inexistente, de otra organización o fuera de alcance: la misma respuesta.
            resource = (
                Resource.organization(organization_id)
                if zone_id is None
                else Resource(organization_id, "zone", zone_id)
            )
            await self._authorizer.deny(context, _READ, resource)
        return readable

    async def _chosen(
        self,
        context: ScopeContext,
        queries: MeasuredQueries,
        zone_ids: tuple[uuid.UUID, ...] | None,
    ) -> tuple[ZonePlace, ...]:
        """Las zonas pedidas, en su orden. Con una sola fuera del alcance, ``not_found`` para
        todas: nunca se sirve una parte como si fuera lo pedido."""
        if zone_ids is None or len(zone_ids) == 1:
            return await self._places(context, queries, None if zone_ids is None else zone_ids[0])
        readable = {place.zone_id: place for place in await self._places(context, queries, None)}
        for zone_id in zone_ids:
            if zone_id not in readable:
                await self._authorizer.deny(
                    context, _READ, Resource(context.organization_id, "zone", zone_id)
                )
        return tuple(readable[zone_id] for zone_id in zone_ids)

    def _can(self, context: ScopeContext, key: PermissionKey, place: ZonePlace) -> bool:
        return decide(
            context,
            key,
            Resource.zone(context.organization_id, place.plant_id, place.zone_id),
            provider_organization_id=self._authorizer.provider_organization_id,
        ).granted

    async def _windows(
        self, context: ScopeContext, zones: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """La ventana de cada zona unipersonal. Una marca que no se puede leer cuenta como
        unipersonal: agregar de más es reversible, exponer de menos no (PAT-LAZ-MAN-05)."""
        windows: dict[uuid.UUID, int] = {}
        for index in range(0, len(zones), MAX_SINGLE_OCCUPANCY_ZONES):
            batch = zones[index : index + MAX_SINGLE_OCCUPANCY_ZONES]
            try:
                answers = await self._catalog.single_occupancy_many(context, batch)
            except _PORT_DOWN:
                if len(batch) == 1:
                    windows[batch[0]] = FALLBACK_WINDOW_MINUTES
                else:
                    for zone in batch:
                        windows.update(await self._windows(context, (zone,)))
                continue
            windows.update(
                (answer.zone_id, answer.aggregation_window_minutes)
                for answer in answers
                if answer.single_occupancy
            )
        return windows

    async def _in_zone(
        self,
        context: ScopeContext,
        places: Sequence[ZonePlace],
        months: Mapping[uuid.UUID, set[str]],
        now: datetime,
    ) -> dict[uuid.UUID, ZoneInZone]:
        """Los meses de la serie única de cada zona, como mucho ``CATALOG_READS_AT_ONCE`` zonas a
        la vez: cada mes toma conexiones del pool de personas, como el catálogo."""
        gate = asyncio.Semaphore(CATALOG_READS_AT_ONCE)

        async def of(place: ZonePlace) -> ZoneInZone:
            async with gate:
                return await read_in_zone(
                    self._exposure,
                    context,
                    zone_id=place.zone_id,
                    timezone=place.timezone,
                    months=sorted(months[place.zone_id]),
                    now=now,
                    pool=self.pool,
                    trial_until=place.trial_until,
                )

        found = await asyncio.gather(*(of(place) for place in places))
        return {place.zone_id: zone for place, zone in zip(places, found, strict=True)}

    async def _declared(self, context: ScopeContext, zone_id: uuid.UUID, at: datetime) -> _Declared:
        try:
            catalog = await self._catalog.catalog_at(context, zone_id, at)
        except _PORT_DOWN:
            return _Declared()
        return _from_catalog(catalog.payload)

    async def _summary_read(
        self,
        rows: ReadRows,
        queries: MeasuredQueries,
        places: Sequence[ZonePlace],
        declared: Mapping[uuid.UUID, _Declared],
        marks: Mapping[uuid.UUID, int],
        spans: Mapping[uuid.UUID, tuple[datetime, datetime]],
        now: datetime,
        days: Sequence[date],
    ) -> _SummaryRead:
        start = min(since for since, _ in spans.values())
        last = max(until for _, until in spans.values())
        margin = AGGREGATION_WINDOW_MAX * MINUTE
        observations = await queries.observations(rows, places, start - margin, last + margin, now)
        windows = windows_with_findings(marks, observations, spans)
        single = [place for place in places if place.zone_id in windows]
        exact = [place for place in places if place.zone_id not in windows]
        bands = await queries.band_starts(
            rows, sorted({place.plant_id for place in exact}, key=str)
        )
        # Las franjas del periodo: el horario que rige al terminar, como horas y sin nombre.
        cuts = {
            place.zone_id: band_cuts(
                band_starts_at(bands.get(place.plant_id, ()), spans[place.zone_id][1])
            )
            for place in exact
        }
        minutes: Mapping[uuid.UUID, Sequence[MinuteInput]] = {}
        if single:
            # Una ventana unipersonal es del día en que empieza: se lee hasta que termina la última.
            end = max(spans[place.zone_id][1] + windows[place.zone_id] * MINUTE for place in single)
            minutes = await queries.minutes(
                rows, {place.zone_id: None for place in single}, {}, start, end
            )
        # Las señales salen sumadas de todo el periodo: cada zona, desde su primer día que cuenta.
        firsts = {place: place.counted(days)[0] for place in exact}
        signals: dict[uuid.UUID, Sequence[SignalTotal]] = {}
        for first_day in sorted(set(firsts.values())):
            signals |= await queries.signal_totals(
                rows,
                {
                    place.zone_id: [
                        signal.signal_code for signal in declared[place.zone_id].signals
                    ]
                    for place in exact
                    if firsts[place] == first_day
                },
                first_day,
                days[-1],
            )
        return _SummaryRead(
            slots=await queries.slots(rows, exact, cuts, start, last, now - RECEIVE_GRACE - MINUTE),
            minutes=minutes,
            observations=observations,
            signals=signals,
            cuts=cuts,
            windows=windows,
        )

    async def _read(
        self,
        rows: ReadRows,
        queries: MeasuredQueries,
        places: Sequence[ZonePlace],
        declared: Mapping[uuid.UUID, _Declared],
        marks: Mapping[uuid.UUID, int],
        spans: Mapping[uuid.UUID, tuple[datetime, datetime]],
        with_signals: bool,
        now: datetime,
    ) -> _Read:
        start = min(since for since, _ in spans.values())
        last = max(until for _, until in spans.values())
        # Primero las observaciones: sus marcas dicen qué zonas no pueden salir al minuto.
        # Se leen también las de una ventana antes y otra después: la suya puede tocar el periodo.
        margin = AGGREGATION_WINDOW_MAX * MINUTE
        observations = await queries.observations(rows, places, start - margin, last + margin, now)
        windows = windows_with_findings(marks, observations, spans)
        # Una ventana unipersonal es del día en que empieza: se lee hasta que termina la última.
        end = max(until + windows.get(zone, 0) * MINUTE for zone, (_, until) in spans.items())
        # De una zona unipersonal no se leen bajadas ni señales: llevan el minuto.
        exact = [place for place in places if place.zone_id not in windows]
        codes = {each.signal_code for place in exact for each in declared[place.zone_id].signals}
        return _Read(
            minutes=await queries.minutes(
                rows,
                {place.zone_id: declared[place.zone_id].speed_code for place in places},
                {place.zone_id: declared[place.zone_id].energy for place in exact},
                start,
                end,
            ),
            observations=observations,
            signals=await queries.signals(rows, exact, sorted(codes), start, end)
            if with_signals
            else None,
            active=await queries.active(rows, [place.zone_id for place in places], start, end),
            bands=await queries.band_starts(
                rows, sorted({place.plant_id for place in places}, key=str)
            ),
            windows=windows,
        )


def _zone(
    place: ZonePlace,
    declared: _Declared,
    found: _Read,
    days: Sequence[date],
    now: datetime,
    in_zone: ZoneInZone,
    *,
    with_ids: bool,
) -> ZoneReport:
    """El informe de una zona, sin E/S: corre en un hilo del pool."""
    zone = ZoneInfo(place.timezone)
    window = found.windows.get(place.zone_id)
    observations = found.observations.get(place.zone_id, ())
    if not with_ids:
        observations = [replace(each, finding_state_id=None) for each in observations]
    by_day: dict[date, list[MinuteInput]] = {}
    for minute in found.minutes.get(place.zone_id, ()):
        by_day.setdefault(minute.minute.astimezone(zone).date(), []).append(minute)
    reports = []
    for day in days:
        start = _day_start(day, place.timezone)
        end = _day_start(day + timedelta(days=1), place.timezone)
        minutes = by_day.get(day, [])
        if window is not None:
            # La última ventana del día puede terminar al día siguiente.
            minutes = minutes + by_day.get(day + timedelta(days=1), [])
        reports.append(
            day_report(
                day=day,
                zone=zone,
                now=now,
                created_at=place.created_at,
                minutes=minutes,
                observations=observations,
                band_starts=band_starts_at(found.bands.get(place.plant_id, ()), end),
                active=found.active.get(place.zone_id, ()),
                signals=None
                if found.signals is None
                else _signal_reports(
                    declared.signals, found.signals.get(place.zone_id, ()), day, start
                ),
                window_minutes=window,
                closed_before=now - CLOSED_GRACE,
                in_zone=in_zone,
            )
        )
    return ZoneReport(
        place=place,
        single_occupancy=window is not None,
        aggregation_minutes=window or 1,
        standard_es=declared.standard_es,
        machine=declared.machine,
        signals=() if window is not None else declared.signals,
        totals=sum((report.totals for report in reports), Totals()),
        counts=sum((report.counts for report in reports), Counts()),
        days=tuple(reports),
    )


def _signal_summaries(
    declared: Sequence[SignalDeclaration], found: Sequence[SignalTotal]
) -> tuple[SignalSummary, ...]:
    """Las señales declaradas con lectura en el periodo, en el orden del catálogo."""
    totals = {each.signal_code: each for each in found}
    return tuple(
        SignalSummary(
            signal_code=signal.signal_code,
            role=signal.role,
            description_es=signal.description_es,
            unchanged=each.changes == 0 and each.asserted_ms in (0, each.valid_ms),
            opened_running=signal.role == SignalRole.GUARD.value and each.opened_running,
        )
        for signal in declared
        if (each := totals.get(signal.signal_code)) is not None and each.valid_ms > 0
    )


def _report_months(place: ZonePlace, days: Sequence[date], found: _Read) -> set[str]:
    """Los meses de la serie que pide el día: los de los días, el del final de la última ventana
    unipersonal y los de las observaciones que se listan en ellos, para su cifra (como mucho
    ``MAX_OBSERVATION_MONTHS`` de más)."""
    window = found.windows.get(place.zone_id)
    names = _day_months(days, place.timezone, window or 0)
    if window is not None:
        return names  # sin cifra por observación (R-EXP-9)
    low = _day_start(days[0], place.timezone)
    high = _day_start(days[-1] + timedelta(days=1), place.timezone)
    extra: set[str] = set()
    for each in found.observations.get(place.zone_id, ()):
        if low <= each.started_at < high:
            extra.update(set(months_of(each.started_at, each.ended_at, place.timezone)) - names)
    return names | set(sorted(extra)[:MAX_OBSERVATION_MONTHS])


def _zone_summary(
    place: ZonePlace,
    declared: _Declared,
    found: _SummaryRead,
    days: Sequence[date],
    now: datetime,
    in_zone: ZoneInZone,
) -> ZoneSummary:
    """El resumen de una zona, sin E/S: corre en un hilo del pool."""
    zone = ZoneInfo(place.timezone)
    window = found.windows.get(place.zone_id)
    observations = found.observations.get(place.zone_id, ())
    signals: tuple[SignalSummary, ...] | None = None
    if window is None:
        slots = found.slots.get(place.zone_id, ZoneSlots([], []))
        period = period_summary(
            days=days,
            zone=zone,
            now=now,
            created_at=place.created_at,
            slots=slots.slots,
            presence=slots.presence,
            observations=observations,
            cuts=found.cuts.get(place.zone_id, (0,)),
            in_zone=in_zone,
        )
        signals = _signal_summaries(declared.signals, found.signals.get(place.zone_id, ()))
    else:
        by_day: dict[date, list[MinuteInput]] = {}
        for minute in found.minutes.get(place.zone_id, ()):
            by_day.setdefault(minute.minute.astimezone(zone).date(), []).append(minute)
        period = from_reports(
            day_report(
                day=day,
                zone=zone,
                now=now,
                created_at=place.created_at,
                minutes=by_day.get(day, []) + by_day.get(day + timedelta(days=1), []),
                observations=observations,
                signals=None,
                window_minutes=window,
                closed_before=now - CLOSED_GRACE,
                in_zone=in_zone,
            )
            for day in days
        )
    return ZoneSummary(
        place=place,
        single_occupancy=window is not None,
        aggregation_minutes=window or 1,
        standard_es=declared.standard_es,
        period=period,
        signals=signals,
    )


def _nodes(zones: Sequence[_Placed]) -> tuple[NodeReport, ...]:
    """Los nodos de ``zones``, en el orden de su primera zona; las zonas sin nodo, por planta."""
    grouped: dict[tuple[uuid.UUID, uuid.UUID | None], list[_Placed]] = {}
    for zone in zones:
        grouped.setdefault((zone.place.plant_id, zone.place.node_id), []).append(zone)
    return tuple(
        NodeReport(
            node_id,
            tuple(member.place.zone_id for member in members),
            node_totals(
                [(member.totals, member.counts) for member in members],
                same_machine=node_id is not None,
            ),
            _node_in_zone(members, same_machine=node_id is not None),
        )
        for (_, node_id), members in grouped.items()
    )


def _node_in_zone(members: Sequence[_Placed], *, same_machine: bool) -> NodeInZone | None:
    figures = [member.in_zone for member in members]
    if any(each is None for each in figures):
        return None
    return node_in_zone([each for each in figures if each is not None], same_machine=same_machine)
