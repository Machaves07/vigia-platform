"""Lo que la plataforma calcula o guarda hoy como exposición, leído **solo** en transacciones
``READ ONLY`` (A-154, E3; R-EXP-14).

``check_coherence`` arma, por zona, la evidencia de ``checks`` con el **mismo código** que sirve
cada vista, para que el comprobador mida lo que la plataforma enseña y no una copia:

- la referencia y el indicador recalculado: ``ExposureService.month_inputs`` (los insumos del
  indicador mensual y su serie única, ``loop.domain.zone_exposure``);
- lo guardado: ``ExposureRepository.stored`` (``accreditation.exposure_indicator``),
  ``MetricsRepository.stored`` (``program_metric_snapshot``) y los estados de
  ``accreditation.monthly_package``;
- Métricas: ``MeasuredQueries`` y ``measured.compute.day_report``, con la ventana y las franjas que
  usa ``MeasuredExposure``, y su exposición (A-154, E5) con los mismos meses de la serie
  (``measured.service.in_zone_month``); el resumen de la Semana y el Mes
  (``measured.summary.period_summary``) y los días con riesgo controlado del historial
  (``measured.in_zone.controlled_by_day``), con el mismo código que sus rutas;
- Proceso: ``ZoneMinuteQueries`` (turnos o día natural) con el mismo corte del ensayo
  (``zone_indicators.process_rows``), el mismo cierre de los periodos de una zona unipersonal
  (``indicators.closed_rows`` con ``CLOSED_GRACE``) y la misma exposición
  (``zone_indicators.series_month`` e ``indicators.with_in_zone`` sobre los insumos del mes) que la
  ruta (A-154, E7). Un día cuyo turno de noche aún no terminó no se da por cerrado;
- las listas del lazo: ``loop.adapters.postgres.list_facts.IN_ZONE_SQL`` y ``listed_in_zone``,
  el mismo código que la bandeja y el historial (A-154, E4), y la fila guardada de cada episodio
  (``loop.episode_time_in_zone``);
- el tiempo en zona de cada observación (A-153, el del detalle): ``EpisodeFacts.input``.

**Solo lee.** Toda transacción sale de ``ReadOnlyDatabase``: la de escritura de ``shared.db`` con
``SET TRANSACTION READ ONLY`` como primera sentencia tras fijar el alcance (cualquier ``INSERT``,
``UPDATE`` o ``DELETE`` falla en la base con ``read_only_sql_transaction``), y las lecturas
(``read`` y ``read_many``), que ya son ``READ ONLY``. La cobertura se lee con
``UnauditedCoverage``: la entrada ``coverage_read`` sería una escritura. No hay auditoría: es un
diagnóstico del operador, sin datos de personas en la salida. Las lecturas no comparten una sola
instantánea (cada sentencia ve lo confirmado al empezar): si la base cambia durante la corrida,
una discrepancia puede ser de carrera y se repite.

**Un solo reloj**: ``now`` se lee una vez del ``Clock`` inyectado y todo lo demás (servicios,
cierres de día y de ventana) recibe un reloj fijo en ese instante.
"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import Row
from sqlalchemy.sql import Executable

from vigia_platform.accreditation.coherence.checks import (
    DayEvidence,
    MonthEvidence,
    Observation,
    ShiftRow,
    SnapshotMonth,
    StoredMonth,
    ZoneEvidence,
    ZoneResult,
    check_zone,
    minutes_to_ms,
    percent_to_ms,
)
from vigia_platform.accreditation.export.timeline import TimelineCoverage
from vigia_platform.accreditation.exposure.repository import (
    EpisodeFacts,
    ExposureRepository,
    StoredExposure,
)
from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposurePeriodInvalid,
    ExposureService,
    MonthInputs,
)
from vigia_platform.accreditation.measured.compute import day_report
from vigia_platform.accreditation.measured.in_zone import ZoneInZone, controlled_by_day
from vigia_platform.accreditation.measured.repository import MeasuredQueries
from vigia_platform.accreditation.measured.repository import ZonePlace as MeasuredPlace
from vigia_platform.accreditation.measured.service import (
    band_starts_at,
    in_zone_month,
    windows_with_findings,
)
from vigia_platform.accreditation.measured.summary import (
    PeriodSummary,
    band_cuts,
    from_reports,
    period_summary,
)
from vigia_platform.accreditation.metrics.repository import MetricsRepository
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.catalog.domain.catalog_version import AGGREGATION_WINDOW_MAX
from vigia_platform.catalog.domain.ports import PortLimitExceeded, PortQueryInvalid
from vigia_platform.fleet.adapters.postgres.zone_minute_queries import ZoneMinuteQueries
from vigia_platform.fleet.application.indicators import (
    GroupBy,
    InZone,
    InZoneStatus,
    PeriodRow,
    SeriesMonth,
    Treatments,
    closed_rows,
    row_in_zone,
    with_in_zone,
)
from vigia_platform.fleet.application.indicators import totals as process_totals
from vigia_platform.fleet.application.zone_indicators import (
    CLOSED_GRACE,
    FALLBACK_WINDOW_MINUTES,
    process_rows,
    series_month,
    trial_cuts,
)
from vigia_platform.identity.authz.authorize import Authorizer, ResourceNotFound
from vigia_platform.ledger.application.coverage import UnauditedCoverage
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.loop.adapters.postgres.closing_wait import CLOSING_WAIT_JOIN
from vigia_platform.loop.adapters.postgres.list_facts import IN_ZONE_SQL, listed_in_zone
from vigia_platform.loop.calendar import month_bounds, period_of
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.domain.enums import MetricKey
from vigia_platform.loop.domain.episode_time_in_zone import StoredFigures, detail_figure
from vigia_platform.loop.domain.zone_exposure import state_of, to_ms
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import ReadRows, Transaction
from vigia_platform.shared.trial import trial_sql

__all__ = [
    "MAX_DAYS",
    "CoherenceReport",
    "MissingInput",
    "ReadOnlyDatabase",
    "check_coherence",
]

MAX_DAYS: Final = 366
"""Días como mucho en una corrida (un año): la historia de la compuerta no pasa de 366 días."""
_MINUTE: Final = timedelta(minutes=1)
_DAY: Final = timedelta(days=1)

_READ_ONLY: Final = text("SET TRANSACTION READ ONLY")
"""Tras el ``SET LOCAL`` del alcance: pasar a solo lectura se admite en cualquier momento."""
_ORGANIZATIONS: Final = text("SELECT organization_id FROM shared.vigia_active_organizations()")
_ZONES: Final = text(
    "SELECT z.zone_id, z.plant_id, z.created_at, z.counts_from, p.timezone FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " WHERE z.organization_id = :organization_id"
    " AND (CAST(:zone_id AS uuid) IS NULL OR z.zone_id = CAST(:zone_id AS uuid))"
    " ORDER BY p.code, z.code, z.zone_id"
)
_PACKAGES: Final = text(
    "SELECT to_char(period, 'YYYY-MM') AS period, state FROM accreditation.monthly_package"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id"
    " ORDER BY period, state"
)
_IS_TRIAL: Final = "COALESCE(p.finding_state_id IS NOT NULL AND @T@, false)".replace(
    "@T@", trial_sql("p")
)
"""¿Es del ensayo la observación (A-152, ``shared.trial``)? Sin fila de estado, no."""
_OBSERVATIONS: Final = text(
    "SELECT e.episode_id, e.family, e.tier, e.started_at, e.ended_at, e.continues_open,"
    " e.total_condition_duration_ms, p.finding_state_id, p.current_classification_outcome,"
    " w.closing_wait_ms, p.subject_kind, p.subject_id, p.single_occupancy_zone,"
    " @TRIAL@ AS trial, @IN_ZONE@ AS in_zone,"
    " (SELECT to_jsonb(t) FROM loop.episode_time_in_zone AS t"
    " WHERE t.organization_id = e.organization_id AND t.episode_id = e.episode_id)"
    " AS stored_in_zone"
    " FROM loop.episode AS e"
    " LEFT JOIN loop.finding_state AS p ON p.organization_id = e.organization_id"
    " AND p.plant_id = e.plant_id AND p.zone_id = e.zone_id AND p.subject_kind = 'finding'"
    " AND p.subject_id = e.episode_id"
    "@WAIT@"
    " WHERE e.organization_id = :organization_id AND e.plant_id = :plant_id"
    " AND e.zone_id = :zone_id AND e.started_at < :end AND e.ended_at > :start"
    " ORDER BY e.started_at, e.episode_id".replace("@IN_ZONE@", IN_ZONE_SQL)
    .replace("@WAIT@", CLOSING_WAIT_JOIN)
    .replace("@TRIAL@", _IS_TRIAL)
)
"""Todas las observaciones de la zona que tocan el rato (de cualquier familia y estado), con su
espera de cierre, la cifra que les dan las listas del lazo (``IN_ZONE_SQL``, alias ``p``) y su
fila de ``loop.episode_time_in_zone``."""

_PORT_DOWN: Final = (ResourceNotFound, PortQueryInvalid, PortLimitExceeded, LookupError)


@dataclass(frozen=True)
class _CheckTask:
    """Descriptor a demanda para el constructor de contexto existente; sin horario."""

    task_name: str = "exposure_coherence_check"
    unit: ActorUnit = ActorUnit.U04


class _FrozenClock:
    """El reloj de la corrida: ``now`` es siempre el mismo instante."""

    def __init__(self, clock: Clock, now: datetime) -> None:
        self._clock = clock
        self._now = now

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._clock.monotonic()

    def sleep(self, seconds: float) -> None:
        self._clock.sleep(seconds)


@repository
class ReadOnlyDatabase:
    """La base del comprobador: toda transacción que entrega es ``READ ONLY``."""

    def __init__(self, database: LedgerDatabase) -> None:
        self._database = database

    def __repr__(self) -> str:
        return "ReadOnlyDatabase()"

    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]:
        return self._transaction(context)

    @contextlib.asynccontextmanager
    async def _transaction(self, context: ScopeContext) -> AsyncIterator[Transaction]:
        async with self._database.transaction(context) as transaction:
            await transaction.execute(_READ_ONLY)
            yield transaction

    async def read(
        self,
        context: ScopeContext,
        statement: Executable,
        parameters: Mapping[str, Any] | None = None,
    ) -> Sequence[Row[Any]]:
        return await self._database.read(context, statement, parameters)

    async def read_many[T](
        self, context: ScopeContext, work: Callable[[ReadRows], Awaitable[T]]
    ) -> T:
        return await self._database.read_many(context, work)


class _Contexts(Protocol):
    def provider_audit_context(self) -> ScopeContext: ...

    def context_for_organization(self, task: Any, organization_id: uuid.UUID) -> ScopeContext: ...


@dataclass(frozen=True, slots=True)
class MissingInput:
    """Un insumo que falta (código de salida 2): la zona, el mes y su código."""

    organization_id: uuid.UUID | None
    zone_id: uuid.UUID | None
    period: str | None
    detail_code: str


@dataclass(slots=True)
class CoherenceReport:
    now: datetime
    first_day: date
    last_day: date
    zones: list[tuple[uuid.UUID, ZoneResult]] = field(default_factory=list)
    """Cada zona con su organización y su resultado."""
    missing: list[MissingInput] = field(default_factory=list)
    packages: list[tuple[uuid.UUID, str, str]] = field(default_factory=list)
    """``(zona, mes, estado)`` de cada paquete mensual de los meses leídos (se informan)."""

    @property
    def mismatches(self) -> int:
        return sum(1 for _, zone in self.zones for finding in zone.findings if not finding.sealed)

    @property
    def exit_code(self) -> int:
        """1 si algo no cuadra (manda: es un fallo de producto); si no, 2 si falta un insumo o no
        hubo ningún día cerrado que comprobar; 0 si todo cuadra."""
        if self.mismatches:
            return 1
        if self.missing:
            return 2
        return 0


def _uuid(value: Any) -> uuid.UUID:
    return uuid.UUID(str(value))


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str | bytes) else value


def _day_start(day: date, timezone: str) -> datetime:
    return datetime.combine(day, time(), tzinfo=ZoneInfo(timezone)).astimezone(UTC)


def _stored_month(stored: StoredExposure, inputs: MonthInputs) -> StoredMonth:
    period_ms = (inputs.end - inputs.start) // timedelta(milliseconds=1)
    return StoredMonth(
        status=stored.status,
        confirmed_ms=minutes_to_ms(stored.confirmed_minutes),
        pending_ms=minutes_to_ms(stored.pending_classification_minutes),
        observable_ms=percent_to_ms(stored.observable_coverage_percent, period_ms),
        buckets=tuple(
            (
                int(bucket["start_minute"]),
                int(bucket["width_minutes"]),
                int(bucket["confirmed_ms"]),
            )
            for bucket in stored.hourly_distribution
        ),
    )


@dataclass(frozen=True, slots=True)
class _Zone:
    organization_id: uuid.UUID
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    created_at: datetime
    timezone: str
    trial_until: date | None = None
    """El día desde el que cuenta la zona, haya llegado o no (A-152)."""

    @property
    def trial_before(self) -> datetime | None:
        """El instante del corte del ensayo, con la misma función que la ruta (``trial_cuts``)."""
        return trial_cuts([(self.zone_id, self.trial_until)], {self.zone_id: self.timezone}).get(
            self.zone_id
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Read:
    """Lo leído de Métricas, Proceso y las listas para los días de un mes."""

    window: int | None
    reports: Mapping[date, Any]
    process: Mapping[date, tuple[PeriodRow, ...]]
    observations: tuple[Row[Any], ...]
    open_days: frozenset[date] = frozenset()
    """Los días con un periodo de Proceso que aún no cerró (un turno de noche en curso)."""
    summary: PeriodSummary
    """El resumen de la Semana y el Mes de esos días (A-154, E5)."""
    controlled: Mapping[date, int | None]
    """El riesgo controlado de cada día como lo dan los días del historial (A-154, E5)."""


class _Checker:
    def __init__(
        self,
        database: LedgerDatabase,
        authorizer: Authorizer,
        contexts: _Contexts,
        clock: _FrozenClock,
        coverage: TimelineCoverage,
    ) -> None:
        self._database = ReadOnlyDatabase(database)
        self._contexts = contexts
        self._clock = clock
        self._now = clock.now()
        ports = catalog_query_ports(self._database)
        self._catalog = ports.catalog
        self._service = ExposureService(
            database=self._database,
            authorizer=authorizer,
            catalog=ports.catalog,
            gates=ports.gates,
            coverage=coverage,
            settings=PostgresLoopConfigurationRepository(self._database),
            clock=clock,
        )

    async def organizations(self) -> tuple[uuid.UUID, ...]:
        rows = await self._database.read(self._contexts.provider_audit_context(), _ORGANIZATIONS)
        return tuple(_uuid(row.organization_id) for row in rows)

    async def zones(
        self, organization_id: uuid.UUID, zone_id: uuid.UUID | None
    ) -> tuple[ScopeContext, tuple[_Zone, ...]]:
        context = self._contexts.context_for_organization(_CheckTask(), organization_id)
        rows = await self._database.read(
            context, _ZONES, {"organization_id": organization_id, "zone_id": zone_id}
        )
        return context, tuple(
            _Zone(
                organization_id,
                _uuid(row.zone_id),
                _uuid(row.plant_id),
                row.created_at,
                str(row.timezone),
                row.counts_from,
            )
            for row in rows
        )

    async def zone(
        self,
        context: ScopeContext,
        zone: _Zone,
        first_day: date,
        last_day: date,
        report: CoherenceReport,
    ) -> ZoneResult:
        months: list[MonthEvidence] = []
        names = sorted(
            {
                period_of(_day_start(first_day + index * _DAY, zone.timezone), zone.timezone)
                for index in range((last_day - first_day).days + 2)
            }
        )
        async with self._database.transaction(context) as transaction:
            packages = (
                await transaction.execute(
                    _PACKAGES, {"organization_id": zone.organization_id, "zone_id": zone.zone_id}
                )
            ).all()
        states: dict[str, list[str]] = {}
        for row in packages:
            states.setdefault(str(row.period), []).append(str(row.state))
        for name in names:
            month = await self._month(context, zone, name, tuple(states.get(name, ())), report)
            if month is not None:
                months.append(month)
                report.packages.extend((zone.zone_id, name, state) for state in month.packages)
        days: list[DayEvidence] = []
        observations: dict[uuid.UUID, Observation] = {}
        stored: dict[uuid.UUID, StoredFigures] = {}
        losses = tuple(sorted({loss for month in months for loss in month.inputs.losses}))
        # Unipersonal si Métricas o el indicador la agregan (BR-LAZ-06): con la mayor ventana.
        windows = [m.inputs.window_minutes for m in months if m.inputs.single_occupancy]
        # La serie de Métricas y del historial: los mismos meses que la referencia (A-154, E5).
        metrics_series = ZoneInZone(
            months=tuple(in_zone_month(month.inputs) for month in months),
            trial_before=zone.trial_before,
        )
        summaries: list[PeriodSummary] = []
        for month in months:
            wanted = [
                day
                for day in (
                    first_day + index * _DAY for index in range((last_day - first_day).days + 1)
                )
                if month.inputs.start <= _day_start(day, zone.timezone) < month.inputs.end
                and _day_start(day + _DAY, zone.timezone) <= self._now
                and _day_start(day + _DAY, zone.timezone) > zone.created_at
            ]
            if not wanted:
                continue
            series = tuple(series_month(m.inputs) for m in months)
            read = await self._days(context, zone, wanted, series, months, metrics_series)
            summaries.append(read.summary)
            if read.window is not None:
                windows.append(read.window)
            for row in read.observations:
                observation = _observation(row, losses)
                observations[observation.episode_id] = observation
                kept = StoredFigures.of(_json(row.stored_in_zone))
                if kept is not None:
                    stored[observation.episode_id] = kept
            listed = {
                _uuid(row.episode_id): listed_in_zone(dict(row._mapping))
                for row in read.observations
            }
            summarized = {found.day: found for found in read.summary.days}
            for day in wanted:
                if day in read.open_days:
                    continue  # un turno de noche aún en curso: el día no está cerrado en Proceso
                rows = read.process.get(day, ())
                in_zone = (
                    process_totals(rows, Treatments()).in_zone
                    if rows
                    else _without_rows(zone, day, series, self._now)
                )
                days.append(
                    DayEvidence(
                        day=day,
                        start=_day_start(day, zone.timezone),
                        end=_day_start(day + _DAY, zone.timezone),
                        metrics=read.reports[day],
                        summary=summarized.get(day),
                        controlled_history_ms=read.controlled.get(day),
                        process_ms=in_zone.counted_ms,
                        process_controlled_ms=in_zone.controlled_ms,
                        process_trial_ms=in_zone.trial_ms,
                        process_status=in_zone.status.value,
                        shifts=tuple(
                            ShiftRow(
                                start=row.start,
                                end=row.end,
                                counted_ms=row.in_zone.counted_ms,
                                controlled_ms=row.in_zone.controlled_ms,
                            )
                            for row in rows
                            if row.shift_label is not None
                        ),
                        listed=listed,
                    )
                )
        return check_zone(
            ZoneEvidence(
                organization_id=zone.organization_id,
                zone_id=zone.zone_id,
                timezone=zone.timezone,
                now=self._now,
                window_minutes=max(windows, default=None),
                months=tuple(months),
                days=tuple(days),
                observations=tuple(observations.values()),
                closed_grace=CLOSED_GRACE,
                stored=stored,
                trial_before=zone.trial_before,
                summaries=tuple(summaries),
            )
        )

    async def _month(
        self,
        context: ScopeContext,
        zone: _Zone,
        name: str,
        packages: tuple[str, ...],
        report: CoherenceReport,
    ) -> MonthEvidence | None:
        start, _ = month_bounds(zone.timezone, name)
        if start > self._now:
            return None
        try:
            inputs = await self._service.month_inputs(context, zone.zone_id, name)
        except ExposurePeriodInvalid:
            return None  # un mes anterior al alta de la zona
        except ExposureInputMissing as missing:
            report.missing.append(
                MissingInput(
                    zone.organization_id, zone.zone_id, name, str(missing.detail_code.value)
                )
            )
            return None
        async with self._database.transaction(context) as transaction:
            stored = await ExposureRepository().stored(
                transaction, zone_id=zone.zone_id, period=date.fromisoformat(f"{name}-01")
            )
            snapshot = await MetricsRepository().stored(
                transaction, zone_id=zone.zone_id, period=name, timezone=zone.timezone
            )
        exposure = (
            None
            if snapshot is None
            else next((v for v in snapshot.values if v.key is MetricKey.EXPOSURE), None)
        )
        return MonthEvidence(
            inputs=inputs,
            stored=None if stored is None else _stored_month(stored, inputs),
            snapshot=None
            if exposure is None
            else SnapshotMonth(
                status=str(exposure.status.value),
                confirmed_ms=None if exposure.value is None else minutes_to_ms(exposure.value),
            ),
            packages=packages,
        )

    async def _marks(self, context: ScopeContext, zone_id: uuid.UUID) -> dict[uuid.UUID, int]:
        """La ventana de la zona si hoy es unipersonal, como la lee Métricas (``_windows``)."""
        try:
            answers = await self._catalog.single_occupancy_many(context, (zone_id,))
        except _PORT_DOWN:
            return {zone_id: FALLBACK_WINDOW_MINUTES}
        return {
            answer.zone_id: answer.aggregation_window_minutes
            for answer in answers
            if answer.single_occupancy
        }

    async def _days(
        self,
        context: ScopeContext,
        zone: _Zone,
        days: Sequence[date],
        series: Sequence[SeriesMonth],
        months: Sequence[MonthEvidence],
        in_zone: ZoneInZone,
    ) -> _Read:
        first, last = days[0], days[-1]
        start, end = _day_start(first, zone.timezone), _day_start(last + _DAY, zone.timezone)
        marks = await self._marks(context, zone.zone_id)
        place = MeasuredPlace(zone.zone_id, zone.plant_id, None, zone.timezone, zone.created_at)
        plants = {zone.plant_id: zone.timezone}
        now = self._now

        async def work(rows: ReadRows) -> _Read:
            measured = MeasuredQueries(zone.organization_id)
            margin = AGGREGATION_WINDOW_MAX * _MINUTE
            found = await measured.observations(rows, [place], start - margin, end + margin, now)
            windows = windows_with_findings(marks, found, {zone.zone_id: (start, end)})
            window = windows.get(zone.zone_id)
            minutes = await measured.minutes(
                rows, {zone.zone_id: None}, {}, start, end + (window or 0) * _MINUTE
            )
            bands = (await measured.band_starts(rows, [zone.plant_id])).get(zone.plant_id, ())
            fleet = ZoneMinuteQueries(zone.organization_id)
            if zone.plant_id in await fleet.shift_plants(rows, plants, last):
                period_rows = await fleet.shift_rows(rows, plants, first, last, zone.zone_id)
            else:
                period_rows = await fleet.calendar_rows(
                    rows, plants, first, last, now, (), zone.zone_id
                )
            observations = tuple(
                await rows(
                    _OBSERVATIONS,
                    {
                        "organization_id": zone.organization_id,
                        "plant_id": zone.plant_id,
                        "zone_id": zone.zone_id,
                        "start": start,
                        "end": end,
                        "now": now,
                    },
                )
            )
            tz = ZoneInfo(zone.timezone)
            by_day: dict[date, list[Any]] = {}
            for minute in minutes.get(zone.zone_id, ()):
                by_day.setdefault(minute.minute.astimezone(tz).date(), []).append(minute)
            reports = {}
            for day in days:
                day_end = _day_start(day + _DAY, zone.timezone)
                of_day = by_day.get(day, [])
                if window is not None:
                    of_day = of_day + by_day.get(day + _DAY, [])
                reports[day] = day_report(
                    day=day,
                    zone=tz,
                    now=now,
                    created_at=zone.created_at,
                    minutes=of_day,
                    observations=found.get(zone.zone_id, ()),
                    band_starts=band_starts_at(bands, day_end),
                    active=(),
                    signals=(),
                    window_minutes=window,
                    closed_before=now - CLOSED_GRACE,
                    in_zone=in_zone,
                )
            # Proceso como lo sirve la ruta (A-154, E7): con su exposición, el ensayo cortado por
            # instante con el corte de la zona (el mismo pida el rango que pida) y, si la zona es
            # unipersonal, solo los días que cerraron con el margen de gracia.
            cut = zone.trial_before
            served = with_in_zone(
                process_rows(period_rows, frozenset({zone.zone_id})),
                {zone.zone_id: tuple(series)},
                now=now,
                closed_before=now - CLOSED_GRACE,
                trial_before={} if cut is None else {zone.zone_id: cut},
            )
            single = zone.zone_id in marks
            closed = closed_rows(served, GroupBy.DAY, plants, now - CLOSED_GRACE if single else now)
            summary = (
                from_reports(reports[day] for day in days)
                if window is not None
                else period_summary(
                    days=days,
                    zone=tz,
                    now=now,
                    created_at=zone.created_at,
                    slots=(),
                    presence=(),
                    observations=found.get(zone.zone_id, ()),
                    cuts=band_cuts(band_starts_at(bands, end)),
                    in_zone=in_zone,
                )
            )
            controlled = (
                {}
                if window is not None
                else controlled_by_day(
                    in_zone,
                    [
                        (day, _day_start(day, zone.timezone), _day_start(day + _DAY, zone.timezone))
                        for day in days
                    ],
                    now,
                )
            )
            process: dict[date, list[PeriodRow]] = {}
            for row in closed:
                process.setdefault(row.shift_date, []).append(row)
            return _Read(
                window=window,
                reports=reports,
                process={day: tuple(rows_) for day, rows_ in process.items()},
                observations=observations,
                open_days=frozenset(row.shift_date for row in served) - frozenset(process),
                summary=summary,
                controlled=controlled,
            )

        return await self._database.read_many(context, work)


_NO_ROWS: Final = InZone(
    status=InZoneStatus.COMPUTED, confirmed_ms=0, pending_ms=0, controlled_ms=0
)


def _without_rows(zone: _Zone, day: date, series: Sequence[SeriesMonth], now: datetime) -> InZone:
    """Un día sin ninguna fila de Proceso (una planta con turnos sin minutos): Proceso no da nada,
    que se lee 0, **salvo** que el día no sea calculable (sin señal dura) o falte un insumo:
    entonces su estado, sin cifra, como lo daría una fila (C10, D11)."""
    start, end = _day_start(day, zone.timezone), _day_start(day + _DAY, zone.timezone)
    probe = row_in_zone(start, end, series, now=now, closed_before=now - CLOSED_GRACE)
    if probe.status in (InZoneStatus.NOT_COMPUTABLE, InZoneStatus.UNAVAILABLE):
        return probe
    return replace(_NO_ROWS, trial_ms=0)


def _observation(row: Row[Any], losses: Sequence[datetime]) -> Observation:
    facts = EpisodeFacts(
        episode_id=_uuid(row.episode_id),
        family=str(row.family),
        tier=str(row.tier),
        started_at=row.started_at,
        ended_at=row.ended_at,
        continues_open=bool(row.continues_open),
        closing_wait_ms=None if row.closing_wait_ms is None else int(row.closing_wait_ms),
        condition_duration_ms=int(row.total_condition_duration_ms),
        classification_outcome=row.current_classification_outcome,
    )
    in_zone = facts.input(losses)
    return Observation(
        episode_id=facts.episode_id,
        finding_state_id=None if row.finding_state_id is None else _uuid(row.finding_state_id),
        family=facts.family,
        tier=facts.tier,
        state=state_of(facts.classification_outcome),
        entered_at=in_zone.started_at,
        last_seen_at=in_zone.last_seen_at,
        trial=bool(row.trial),
        detail_ms=detail_figure(
            to_ms(in_zone.last_seen_at) - to_ms(in_zone.started_at),
            single_occupancy=bool(row.single_occupancy_zone),
        ),
    )


async def check_coherence(
    *,
    database: LedgerDatabase,
    authorizer: Authorizer,
    contexts: _Contexts,
    clock: Clock,
    first_day: date,
    last_day: date,
    organization_id: uuid.UUID | None,
    zone_id: uuid.UUID | None,
) -> CoherenceReport:
    """La corrida entera: cada zona de la organización (o de todas las activas), o solo
    ``zone_id``, en los días locales cerrados de ``[first_day, last_day]``."""
    now = clock.now()
    now -= timedelta(microseconds=now.microsecond % 1000)
    frozen = _FrozenClock(clock, now)
    checker = _Checker(
        database,
        authorizer,
        contexts,
        frozen,
        UnauditedCoverage(database=ReadOnlyDatabase(database), clock=frozen),
    )
    report = CoherenceReport(now=now, first_day=first_day, last_day=last_day)
    organizations = (
        (organization_id,) if organization_id is not None else await checker.organizations()
    )
    for organization in organizations:
        context, zones = await checker.zones(organization, zone_id)
        if not zones:
            report.missing.append(MissingInput(organization, zone_id, None, "zone_not_found"))
            continue
        for zone in zones:
            try:
                result = await checker.zone(context, zone, first_day, last_day, report)
            except ResourceNotFound:
                report.missing.append(
                    MissingInput(organization, zone.zone_id, None, "zone_not_found")
                )
                continue
            report.zones.append((organization, result))
    if not any(result.days for _, result in report.zones):
        # Ningún día cerrado que comprobar en toda la corrida: falta el insumo, no «cuadra».
        report.missing.append(MissingInput(organization_id, zone_id, None, "no_closed_day"))
    return report
