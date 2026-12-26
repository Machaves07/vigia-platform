"""``ExposureService``: el indicador de exposición de una zona y un mes (TASK-322; LC-LAZ-28;
SUP-U05-31; PAT-LAZ-REN-01, REN-04 y MAN-05; BR-LAZ-118 a 123).

``read`` es la operación de la ruta: la zona tiene que existir en la organización del contexto y
el actor necesita ``exposure.read`` sobre ella (``Authorizer``: si no, ``ResourceNotFound``, como
una zona inexistente). ``indicator`` es ``ExposurePort``, para el paquete mensual (VIG-239): el
mismo cálculo sin la comprobación de permiso de una persona.

**Mes en curso por recálculo a demanda con resultado guardado** (PAT-LAZ-REN-01):

- el resultado se guarda en ``accreditation.exposure_indicator`` con ``inputs_digest``, que se
  compone de la zona, el periodo, el último ``chain_sequence`` de la planta y el punto de
  aplicación de la proyección del lazo (``repository.inputs``): una escritura nueva de la planta,
  o la proyección que la incorpora, lo hace caducar antes que el reloj;
- una petición **dentro de 15 minutos** con el mismo ``inputs_digest`` devuelve lo guardado sin
  recalcular; si no, se recalcula y se guarda (``recomputed_at``);
- un mes ya terminado se calcula una vez entero y queda **materializado** (``materialized_at`` ≥
  fin del periodo): se sirve sin recálculo y ningún valor del mes en curso lo sobrescribe
  (``repository.save``);
- en los dos casos, lo guardado solo se sirve si sus cubos tienen el ancho que exige **hoy** la
  privacidad de la zona: una zona que pasa a unipersonal nunca sirve cubos más finos que su
  ventana (PAT-LAZ-MAN-05), aunque su mes ya esté materializado;
- ``recompute`` (``vigia-admin recompute-exposure``) recalcula un mes aunque esté materializado:
  es como un mes guardado con una regla anterior pasa a la vigente (A-153).

**Ensayo** (A-152): los casos del ensayo (``period_cut``) no entran, y lo anterior al instante en
que la zona empieza a contar no es un instante contado (R-EXP-5). Como ese instante es siempre la
medianoche de un día 1, en un mes no aparta ningún instante: solo los casos.

**Tiempo en zona** (A-153): cada episodio entra con su intervalo en zona
(``repository.EpisodeFacts.input``), con la espera de cierre de su catálogo y las pérdidas de
cobertura de la línea del periodo (``loop.domain.time_in_zone.coverage_losses``) para saber si
cerró por perder la cobertura o salir de productivo. En un mes ya terminado, la línea se lee
también un poco más allá del fin (``_after_the_period``) para los episodios que cierran al borde:
los dos meses ven la misma última detección.

**Orden del cálculo**: la huella de entradas se lee **antes** que los insumos (una escritura entre
medias deja una huella vieja y la petición siguiente recalcula, nunca al revés). Después, la
señal dura (``CatalogQueryPort.catalog_at`` al final de lo observado del periodo): sin ninguna
señal no auxiliar declarada, ``not_computable`` sin cifras y **sin fila** (BR-LAZ-115: la fila no
admite cifras nulas y nunca se guarda un cero en su lugar). Con señal: la línea de tiempo de U-02
por tramos de 31 días (``export.timeline.zone_timeline``, la misma de la exportación), la
historia de la compuerta de uso de U-03 y los episodios de la proyección, y ``compute`` hace el
resto.

**Fallo cerrado**: sin línea de tiempo (zona que U-02 no ve, o que no es una partición),
``coverage_unavailable``; sin historia de la compuerta, ``gate_state_unavailable``; nada se
guarda. Si ``CatalogQueryPort.single_occupancy`` no responde, se agrega con la ventana por
defecto de la planta (PAT-LAZ-MAN-05: agregar de más es reversible, exponer de menos no). Un
fallo transitorio de la base sale tal cual.

Un solo reloj (retro 15): ``now`` sale del ``Clock`` inyectado, truncado al milisegundo como lo
guarda U-02, y de él salen el fin de lo observado, la frescura y las marcas guardadas.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo

from vigia_contracts.models.enumerations import GateStatus, SignalRole

from vigia_platform.accreditation.detail_codes import AccreditationDetailCode
from vigia_platform.accreditation.export.composer_port import ExportInputUnavailable
from vigia_platform.accreditation.export.timeline import (
    TimelineCoverage,
    ZoneTimeline,
    timeline_annotations,
    timeline_json,
    zone_timeline,
)
from vigia_platform.accreditation.exposure.compute import (
    EpisodeInput,
    ExposureFigures,
    HourlyBucket,
    Span,
    bucket_width,
    compute_exposure,
)
from vigia_platform.accreditation.exposure.indicator import (
    NO_CATALOG_REASON_ES,
    NO_HARD_SIGNAL_REASON_ES,
    USAGE_NOTICE_ES,
    ExposureIndicator,
    partial_reason_es,
)
from vigia_platform.accreditation.exposure.repository import (
    DigestInputs,
    EpisodeFacts,
    ExposureRepository,
    StoredExposure,
    ZonePlace,
)
from vigia_platform.accreditation.manifest.model import RevokedGate
from vigia_platform.accreditation.trial import TrialCut, period_cut
from vigia_platform.catalog.domain.catalog_version import ZoneCatalogVersion
from vigia_platform.catalog.domain.enums import GateKind
from vigia_platform.catalog.domain.gates import GateInterval
from vigia_platform.catalog.domain.ports import PortLimitExceeded, PortQueryInvalid, SingleOccupancy
from vigia_platform.identity.authz.authorize import Authorizer, Resource, ResourceNotFound
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.domain.coverage import CoverageInterval, CoverageState
from vigia_platform.loop.calendar import month_bounds
from vigia_platform.loop.config.parameters import LoopSettings
from vigia_platform.loop.detail_codes import LoopDetailCode, U04DetailCode
from vigia_platform.loop.domain.enums import ExposureStatus
from vigia_platform.loop.domain.time_in_zone import CLOSE_TOLERANCE, coverage_losses
from vigia_platform.loop.domain.zone_exposure import (
    RULE_VERSION,
    MinuteSlice,
    counted_instants,
    exposure_series,
)
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.ids import uuid7
from vigia_platform.shared.trial import trial_before

__all__ = [
    "EXPOSURE_FORMULA",
    "FRESHNESS",
    "HARD_SIGNAL_ROLES",
    "ExposureInputMissing",
    "ExposureMonthReported",
    "ExposurePeriodInvalid",
    "ExposureRecomputation",
    "ExposureService",
    "MonthInputs",
    "inputs_digest",
]

FRESHNESS: Final = timedelta(minutes=15)
"""Validez del resultado guardado del mes en curso (``[objetivo propio]``, respuesta 8)."""
HARD_SIGNAL_ROLES: Final = frozenset(
    {SignalRole.ENERGY.value, SignalRole.GUARD.value, SignalRole.START_COMMAND.value}
)
"""Una señal dura es una señal declarada no auxiliar: ``auxiliary`` nunca entra en un predicado
(U-01) y ``tier_1`` exige una señal no auxiliar válida (BR-CTR-05)."""
_FORMULA: Final = RULE_VERSION
"""Versión del cálculo dentro de ``inputs_digest``: cambiar ``compute`` cambia la huella.
``exposure-v2`` (A-153): el tiempo en zona, con unión por zona, en vez de la cota ``C - E`` de la
duración de la condición. ``exposure-v3`` (A-154, D6): el mensual pliega la serie única por minuto
(``loop.domain.zone_exposure``); los totales no cambian y la distribución horaria reparte cada
rato por el instante en que pasó, no por la hora de inicio del episodio. ``exposure-v4`` (A-154,
E4, R-EXP-9): en una zona unipersonal los cubos son las ventanas de la cuadrícula única
(``GRID_ORIGIN``, la de ``occurred_at_bucket``) y no ventanas desde la medianoche local; los
totales y las zonas que no son unipersonales no cambian. Con la huella nueva, el
mes en curso se recalcula en la petición siguiente; un mes ya materializado no se recalcula solo
(``recompute``)."""
EXPOSURE_FORMULA: Final = _FORMULA
"""La versión vigente de la regla (R-EXP-13), para quien la informa (el comprobador de E3)."""
_MS: Final = timedelta(milliseconds=1)
_READ: Final = PermissionKey.EXPOSURE_READ


@dataclass(frozen=True, slots=True)
class ExposureRecomputation:
    """``recompute``: lo que estaba guardado (``None`` si nada) y lo calculado de nuevo."""

    before: ExposureIndicator | None
    after: ExposureIndicator


@dataclass(frozen=True, slots=True, kw_only=True)
class MonthInputs:
    """Lo que entra en el indicador de un mes (``ExposureService.month_inputs``): el cálculo lo
    pliega con ``figures`` y la serie única de la que sale (A-154, R-EXP-6) es ``series``. El
    comprobador de coherencia (E3) parte de aquí para que su referencia y el indicador lean
    exactamente lo mismo."""

    zone_id: uuid.UUID
    plant_id: uuid.UUID
    timezone: str
    period: str
    start: datetime
    end: datetime
    now: datetime
    """El instante del cálculo: lo que aún no transcurrió no es observable."""
    not_computable_reason_es: str | None
    """Sin señal dura (o sin catálogo), el motivo; ``None`` si el mes es calculable."""
    episodes: tuple[EpisodeInput, ...]
    """Los que suman o pueden quedarse instantes, con su intervalo en zona, sin los del ensayo."""
    observable: tuple[Span, ...]
    revoked: tuple[Span, ...]
    counts_from: datetime | None
    """El instante desde el que cuenta la zona dentro del mes (A-152), si lo alcanza."""
    counts_from_day: date | None
    trial_subjects: frozenset[uuid.UUID]
    losses: tuple[datetime, ...]
    """Las pérdidas de cobertura con que se fijó la última detección (A-153)."""
    threshold_percent: int
    single_occupancy: bool
    window_minutes: int

    @property
    def span(self) -> Span:
        return Span(self.start, self.end)

    def figures(self) -> ExposureFigures:
        """El indicador del mes, con el mismo cálculo que se guarda."""
        return compute_exposure(
            period=self.span,
            episodes=self.episodes,
            observable=self.observable,
            revoked=self.revoked,
            counts_from=self.counts_from,
            hard_signal=self.not_computable_reason_es is None,
            threshold_percent=self.threshold_percent,
            timezone=ZoneInfo(self.timezone),
            single_occupancy=self.single_occupancy,
            window_minutes=self.window_minutes,
        )

    def counted(self) -> tuple[tuple[int, int], ...]:
        """Los instantes contados del mes (R-EXP-5), en milisegundos."""
        return counted_instants(
            self.observable, self.revoked, self.span, counts_from=self.counts_from
        )

    def series(self) -> tuple[MinuteSlice, ...]:
        """La serie del mes (R-EXP-4 y 6): la misma que pliega ``figures``. Vacía sin señal dura."""
        if self.not_computable_reason_es is not None:
            return ()
        return exposure_series(
            (episode.zone_episode() for episode in self.episodes), self.counted(), self.span
        )


class ExposureMonthReported(Exception):
    """``recompute`` con ``write``: el informe mensual del mes se está generando o ya está
    sellado, y su cifra no se toca (BR-LAZ-102)."""


class ExposurePeriodInvalid(Exception):
    """El periodo no es un mes ``AAAA-MM`` válido o aún no ha empezado: ``invalid_request``."""


class ExposureInputMissing(Exception):
    """Falta un insumo obligatorio de otra unidad: fallo cerrado con su ``detail_code``."""

    def __init__(self, detail_code: U04DetailCode) -> None:
        super().__init__(detail_code.value)
        self.detail_code = detail_code


class _Database(Protocol):
    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]: ...


class ExposureCatalog(Protocol):
    """Lo que el indicador usa de ``CatalogQueryPort`` (U-03)."""

    async def catalog_at(
        self, context: ScopeContext, zone_id: uuid.UUID, at: datetime
    ) -> ZoneCatalogVersion: ...

    async def single_occupancy(
        self, context: ScopeContext, zone_id: uuid.UUID, at: datetime | None = None
    ) -> SingleOccupancy: ...


class ExposureGates(Protocol):
    """Lo que el indicador usa de ``GateQueryPort`` (U-03)."""

    async def gate_history(
        self, context: ScopeContext, zone_id: uuid.UUID, start: datetime, end: datetime
    ) -> tuple[GateInterval, ...]: ...


class ExposureSettings(Protocol):
    """Los parámetros del lazo de la planta (``PostgresLoopConfigurationRepository``)."""

    async def settings_in(
        self, transaction: Transaction, plant_id: uuid.UUID
    ) -> tuple[LoopSettings, int | None]: ...


def inputs_digest(
    *, zone_id: uuid.UUID, period: str, inputs: DigestInputs, counts_from: date | None = None
) -> str:
    """La huella de entradas del cálculo (hex de 64). El ancho de los cubos no entra: lo comprueba
    ``_reusable`` contra lo guardado, también en un mes ya materializado."""
    document: dict[str, Any] = {
        "formula": _FORMULA,
        "zone_id": str(zone_id),
        "period": period,
        "ledger_sequence": inputs.ledger_sequence,
        "projection_sequence": inputs.projection_sequence,
        "projection_state": inputs.projection_state,
    }
    if counts_from is not None:
        document["counts_from"] = counts_from.isoformat()
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _floor_ms(moment: datetime) -> datetime:
    return moment - timedelta(microseconds=moment.microsecond % 1000)


def _stored_width(stored: StoredExposure) -> int | None:
    widths = {int(bucket["width_minutes"]) for bucket in stored.hourly_distribution}
    return widths.pop() if len(widths) == 1 else None


def _reusable(
    stored: StoredExposure, *, digest: str, width: int, now: datetime, period_end: datetime
) -> bool:
    """¿Se sirve lo guardado sin recalcular? Definitivo con el ancho vigente, o del mes en curso
    con la misma huella y dentro de su validez."""
    if _stored_width(stored) != width:
        return False
    if stored.materialized_at >= period_end:
        return True
    if stored.inputs_digest != digest:
        return False
    stamp = stored.recomputed_at if stored.recomputed_at is not None else stored.materialized_at
    return timedelta(0) <= now - stamp < FRESHNESS


@dataclass(frozen=True, slots=True)
class _Period:
    name: str
    start: datetime
    end: datetime

    @property
    def key(self) -> date:
        """La clave de la fila: el primer día del mes (``exposure_indicator_month``)."""
        return date.fromisoformat(f"{self.name}-01")


@repository
class ExposureService:
    """``ExposurePort`` sobre PostgreSQL y los puertos de U-02 y U-03."""

    def __init__(
        self,
        *,
        database: _Database,
        authorizer: Authorizer,
        catalog: ExposureCatalog,
        gates: ExposureGates,
        coverage: TimelineCoverage,
        settings: ExposureSettings,
        clock: Clock,
        repository: ExposureRepository | None = None,
    ) -> None:
        self._database = database
        self._authorizer = authorizer
        self._catalog = catalog
        self._gates = gates
        self._coverage = coverage
        self._settings = settings
        self._clock = clock
        self._repository = repository if repository is not None else ExposureRepository()

    def __repr__(self) -> str:
        return "ExposureService()"

    async def read(
        self, context: ScopeContext, *, zone_id: uuid.UUID, period: str
    ) -> ExposureIndicator:
        """``GET /accreditation/exposure``: ``exposure.read`` sobre la zona (SUP-U05-31)."""
        place = await self._place(context, zone_id)
        authorized = await self._authorizer.authorize(
            context, _READ, Resource.zone(context.organization_id, place.plant_id, zone_id)
        )
        return await self._indicator(authorized, zone_id, period, place)

    async def indicator(
        self, context: ScopeContext, zone_id: uuid.UUID, period: str
    ) -> ExposureIndicator:
        """``ExposurePort``: el indicador de ``period`` para el paquete mensual (VIG-239)."""
        place = await self._place(context, zone_id)
        return await self._indicator(context, zone_id, period, place)

    # --- pasos ---------------------------------------------------------------------------------

    async def _place(self, context: ScopeContext, zone_id: uuid.UUID) -> ZonePlace:
        async with self._database.transaction(context) as transaction:
            place = await self._repository.zone(transaction, zone_id)
        if place is None:
            raise ResourceNotFound()
        return place

    def _period(self, place: ZonePlace, period: str, now: datetime) -> _Period:
        try:
            start, end = month_bounds(place.timezone, period)
        except (ValueError, KeyError, OverflowError):
            raise ExposurePeriodInvalid() from None
        if start > now or end <= place.created_at:
            # Ni un mes que no empezó ni uno que terminó antes del alta de la zona: un ``GET``
            # nunca materializa meses en los que la zona no existía.
            raise ExposurePeriodInvalid()
        return _Period(period, start, end)

    async def recompute(
        self, context: ScopeContext, zone_id: uuid.UUID, period: str, *, write: bool
    ) -> ExposureRecomputation:
        """El indicador de ``period`` calculado de nuevo con la regla vigente, aunque esté
        materializado (``vigia-admin recompute-exposure``, A-153). Con ``write``, lo guarda y un
        mes terminado queda materializado otra vez; sin él, solo lo calcula. Sin permiso de
        persona: lo llama la orden de mantenimiento con el contexto de iteración de U-04."""
        place = await self._place(context, zone_id)
        bounds = self._period(place, period, _floor_ms(self._clock.now()))
        async with self._database.transaction(context) as transaction:
            before = await self._repository.stored(transaction, zone_id=zone_id, period=bounds.key)
        after = await self._indicator(context, zone_id, period, place, force=True, write=write)
        return ExposureRecomputation(
            before=None if before is None else _from_stored(before, bounds), after=after
        )

    async def _indicator(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period_name: str,
        place: ZonePlace,
        *,
        force: bool = False,
        write: bool = True,
    ) -> ExposureIndicator:
        now = _floor_ms(self._clock.now())
        period = self._period(place, period_name, now)
        definitive = period.end <= now
        async with self._database.transaction(context) as transaction:
            settings, _ = await self._settings.settings_in(transaction, place.plant_id)
            inputs = await self._repository.inputs(transaction, place.plant_id)
            stored = await self._repository.stored(transaction, zone_id=zone_id, period=period.key)
            cut = await period_cut(transaction, zone_id, end=period.end, now=now)
        single, window = await self._occupancy(context, zone_id, settings, stored)
        width = bucket_width(single_occupancy=single, window_minutes=window)
        digest = inputs_digest(
            zone_id=zone_id, period=period.name, inputs=inputs, counts_from=cut.counts_from
        )
        if (
            not force
            and stored is not None
            and _reusable(stored, digest=digest, width=width, now=now, period_end=period.end)
        ):
            return _from_stored(stored, period)
        reason = await self._no_hard_signal(context, zone_id, min(now, period.end) - _MS)
        if reason is not None:
            return _not_computable(context, place, zone_id, period, reason)
        month, timeline, gates = await self._gather(
            context, zone_id, place, period, settings, cut, single=single, window=window, now=now
        )
        threshold = month.threshold_percent
        figures = month.figures()
        coverage_percent = figures.observable_coverage_percent
        if coverage_percent is None:  # pragma: no cover - con señal dura siempre hay cifras
            raise RuntimeError("un indicador con señal dura sin cobertura")
        values: dict[str, Any] = {
            "exposure_id": uuid7(self._clock),
            "plant_id": place.plant_id,
            "zone_id": zone_id,
            "period": period.key,
            "status": figures.status.value,
            "confirmed_minutes": figures.confirmed_minutes,
            "pending_classification_minutes": figures.pending_classification_minutes,
            "observable_coverage_percent": coverage_percent,
            "coverage_timeline_ref": timeline_json(
                timeline,
                timeline_annotations(zone_id, period.start, period.end, (), gates),
            ),
            "hourly_distribution": [
                {
                    "start_minute": bucket.start_minute,
                    "width_minutes": bucket.width_minutes,
                    "confirmed_ms": bucket.confirmed_ms,
                }
                for bucket in figures.hourly
            ],
            "partial_reason_es": (
                partial_reason_es(coverage_percent, threshold)
                if figures.status is ExposureStatus.PARTIAL
                else None
            ),
            "usage_notice_es": USAGE_NOTICE_ES,
            "computed_at": now,
            "recomputed_at": None if definitive else now,
            "inputs_digest": digest,
        }
        if not write:
            return _from_stored(_unsaved(context, values), period)
        async with self._database.transaction(context) as transaction:
            saved = await self._repository.save(
                transaction,
                values=values,
                definitive=definitive,
                period_end=period.end,
                unless_reported=force,
            )
            if saved is None and force:
                # El recálculo no pisa un mes cuyo informe se está generando o ya está sellado
                # (BR-LAZ-102): la comprobación va en la misma sentencia que el guardado.
                raise ExposureMonthReported()
            if saved is None:
                saved = await self._repository.stored(
                    transaction, zone_id=zone_id, period=period.key
                )
        if saved is None:  # pragma: no cover - la fila existe: el INSERT chocó con ella
            raise RuntimeError("la fila del indicador desapareció entre dos sentencias")
        return _from_stored(saved, period)

    async def month_inputs(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: str,
        *,
        now: datetime | None = None,
    ) -> MonthInputs:
        """Los insumos del indicador de ``period`` tal como los lee el cálculo, sin guardar nada ni
        mirar lo guardado (A-154, E3: ``vigia-admin check-exposure-coherence`` arma con ellos la
        serie de referencia y el indicador recalculado; E5: Métricas y el historial pliegan esa
        misma serie). Sin permiso de persona, como ``recompute``: quien la llama ya autorizó la
        lectura. Sin señal dura, ``MonthInputs.not_computable_reason_es`` dice por qué y no hay
        episodios ni cobertura. ``now``: el reloj de quien llama (un solo reloj por lectura); sin
        él, el del servicio. Los mismos fallos que el cálculo: ``ResourceNotFound``,
        ``ExposurePeriodInvalid`` y ``ExposureInputMissing``."""
        place = await self._place(context, zone_id)
        now = _floor_ms(self._clock.now() if now is None else now)
        bounds = self._period(place, period, now)
        async with self._database.transaction(context) as transaction:
            settings, _ = await self._settings.settings_in(transaction, place.plant_id)
            stored = await self._repository.stored(transaction, zone_id=zone_id, period=bounds.key)
            cut = await period_cut(transaction, zone_id, end=bounds.end, now=now)
        single, window = await self._occupancy(context, zone_id, settings, stored)
        reason = await self._no_hard_signal(context, zone_id, min(now, bounds.end) - _MS)
        if reason is not None:
            return MonthInputs(
                zone_id=zone_id,
                plant_id=place.plant_id,
                timezone=place.timezone,
                period=bounds.name,
                start=bounds.start,
                end=bounds.end,
                now=now,
                not_computable_reason_es=reason,
                episodes=(),
                observable=(),
                revoked=(),
                counts_from=None,
                counts_from_day=cut.counts_from,
                trial_subjects=cut.subjects,
                losses=(),
                threshold_percent=settings["exposure_coverage_threshold_percent"],
                single_occupancy=single,
                window_minutes=window,
            )
        month, _, _ = await self._gather(
            context, zone_id, place, bounds, settings, cut, single=single, window=window, now=now
        )
        return month

    async def _gather(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        place: ZonePlace,
        period: _Period,
        settings: LoopSettings,
        cut: TrialCut,
        *,
        single: bool,
        window: int,
        now: datetime,
    ) -> tuple[MonthInputs, ZoneTimeline, tuple[RevokedGate, ...]]:
        """La línea de tiempo, la compuerta revocada y los episodios del periodo, como entran en
        ``compute_exposure`` (con señal dura)."""
        try:
            timeline = await zone_timeline(
                self._coverage, context, zone_id, period.start, period.end, now
            )
        except ExportInputUnavailable:
            raise ExposureInputMissing(AccreditationDetailCode.COVERAGE_UNAVAILABLE) from None
        gates = await self._revoked(context, zone_id, period)
        async with self._database.transaction(context) as transaction:
            episodes = await self._repository.episodes(
                transaction,
                plant_id=place.plant_id,
                zone_id=zone_id,
                period_start=period.start,
                period_end=period.end,
            )
        observable = tuple(
            Span(interval.starts_at, interval.ends_at)
            for interval in timeline.intervals
            if interval.state is CoverageState.OBSERVABLE
        )
        losses = coverage_losses(
            (
                *timeline.intervals,
                *await self._after_the_period(context, zone_id, period, episodes, now),
            )
        )
        month = MonthInputs(
            zone_id=zone_id,
            plant_id=place.plant_id,
            timezone=place.timezone,
            period=period.name,
            start=period.start,
            end=period.end,
            now=now,
            not_computable_reason_es=None,
            episodes=tuple(e.input(losses) for e in episodes if e.episode_id not in cut.subjects),
            observable=observable,
            revoked=tuple(Span(gate.since, gate.until or period.end) for gate in gates),
            counts_from=trial_before(cut.counts_from, place.timezone, now),
            counts_from_day=cut.counts_from,
            trial_subjects=cut.subjects,
            losses=losses,
            threshold_percent=settings["exposure_coverage_threshold_percent"],
            single_occupancy=single,
            window_minutes=window,
        )
        return month, timeline, gates

    async def _after_the_period(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        period: _Period,
        episodes: Sequence[EpisodeFacts],
        now: datetime,
    ) -> tuple[CoverageInterval, ...]:
        """La línea de tiempo justo después de un periodo ya terminado, solo para ver las pérdidas
        de cobertura de los episodios que cierran al borde (A-153): hasta ``period.end`` más la
        espera más larga de esos episodios y ``CLOSE_TOLERANCE``. Con ella, los dos meses ven la
        misma última detección de un episodio a caballo. Nada de ella entra en las cifras.

        Solo importan los que cierran después de ``period.end - CLOSE_TOLERANCE`` y cuya última
        detección, restada la espera, cae antes de ``period.end``: en los demás, la ventana no
        pasa del periodo o el periodo se cuenta entero hasta su fin con o sin la espera."""
        closes = [
            e.ended_at
            for e in episodes
            if period.end - CLOSE_TOLERANCE
            < e.ended_at
            < period.end + max((e.closing_wait_ms or 0) * _MS, CLOSE_TOLERANCE)
        ]
        if not closes or period.end >= now:
            return ()
        until = _floor_ms(min(now, max(closes) + CLOSE_TOLERANCE + _MS))
        try:
            after = await zone_timeline(self._coverage, context, zone_id, period.end, until, now)
        except ExportInputUnavailable:
            raise ExposureInputMissing(AccreditationDetailCode.COVERAGE_UNAVAILABLE) from None
        return tuple(after.intervals)

    async def _occupancy(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        settings: LoopSettings,
        stored: StoredExposure | None,
    ) -> tuple[bool, int]:
        """La marca unipersonal y la ventana de la zona. Si el puerto no responde, unipersonal con
        la ventana por defecto de la planta (PAT-LAZ-MAN-05) **o la de los cubos ya guardados, si
        es más ancha**: la caída del puerto nunca sirve cubos más finos que los que ya se
        servían."""
        try:
            answer = await self._catalog.single_occupancy(context, zone_id)
        except (ResourceNotFound, PortQueryInvalid, PortLimitExceeded, LookupError):
            window = settings["single_occupancy_default_window_minutes"]
            served = None if stored is None else _stored_width(stored)
            return True, window if served is None else max(window, served)
        return answer.single_occupancy, answer.aggregation_window_minutes

    async def _no_hard_signal(
        self, context: ScopeContext, zone_id: uuid.UUID, at: datetime
    ) -> str | None:
        """El motivo de ``not_computable``, o ``None`` si la zona declara alguna señal dura."""
        try:
            catalog = await self._catalog.catalog_at(context, zone_id, at)
        except ResourceNotFound:
            return NO_CATALOG_REASON_ES
        signals: Sequence[Mapping[str, Any]] = catalog.payload.get("signals") or ()
        if any(signal.get("role") in HARD_SIGNAL_ROLES for signal in signals):
            return None
        return NO_HARD_SIGNAL_REASON_ES

    async def _revoked(
        self, context: ScopeContext, zone_id: uuid.UUID, period: _Period
    ) -> tuple[RevokedGate, ...]:
        """Los intervalos de compuerta de uso revocada que tocan el periodo (respuesta 12)."""
        try:
            intervals = await self._gates.gate_history(context, zone_id, period.start, period.end)
        except (ResourceNotFound, PortQueryInvalid, PortLimitExceeded, LookupError):
            raise ExposureInputMissing(LoopDetailCode.GATE_STATE_UNAVAILABLE) from None
        if any(interval.zone_id != zone_id for interval in intervals):
            raise ExposureInputMissing(LoopDetailCode.GATE_STATE_UNAVAILABLE)
        return tuple(
            RevokedGate(
                zone_id=zone_id,
                since=interval.effective_from,
                until=interval.effective_until,
                reason_es=interval.reason_es,
                record_id=interval.record_id,
            )
            for interval in intervals
            if interval.gate is GateKind.USAGE and interval.status.value == GateStatus.REVOKED.value
        )


def _from_stored(stored: StoredExposure, period: _Period) -> ExposureIndicator:
    return ExposureIndicator(
        exposure_id=stored.exposure_id,
        organization_id=stored.organization_id,
        plant_id=stored.plant_id,
        zone_id=stored.zone_id,
        period=period.name,
        period_from=period.start,
        period_to=period.end,
        status=ExposureStatus(stored.status),
        confirmed_minutes=stored.confirmed_minutes,
        pending_classification_minutes=stored.pending_classification_minutes,
        observable_coverage_percent=stored.observable_coverage_percent,
        hourly_distribution=tuple(
            HourlyBucket(
                start_minute=int(bucket["start_minute"]),
                width_minutes=int(bucket["width_minutes"]),
                confirmed_ms=int(bucket["confirmed_ms"]),
            )
            for bucket in stored.hourly_distribution
        ),
        coverage_timeline=stored.coverage_timeline_ref,
        not_computable_reason_es=None,
        partial_reason_es=stored.partial_reason_es,
        usage_notice_es=stored.usage_notice_es,
        materialized_at=stored.materialized_at,
        recomputed_at=stored.recomputed_at,
        inputs_digest=stored.inputs_digest,
    )


def _unsaved(context: ScopeContext, values: Mapping[str, Any]) -> StoredExposure:
    """La fila que ``save`` escribiría con ``values``, sin escribirla (``recompute`` sin
    ``write``)."""
    return StoredExposure(
        exposure_id=values["exposure_id"],
        organization_id=context.organization_id,
        plant_id=values["plant_id"],
        zone_id=values["zone_id"],
        period=values["period"],
        status=values["status"],
        confirmed_minutes=values["confirmed_minutes"],
        pending_classification_minutes=values["pending_classification_minutes"],
        observable_coverage_percent=values["observable_coverage_percent"],
        coverage_timeline_ref=values["coverage_timeline_ref"],
        hourly_distribution=values["hourly_distribution"],
        partial_reason_es=values["partial_reason_es"],
        usage_notice_es=values["usage_notice_es"],
        materialized_at=values["computed_at"],
        recomputed_at=values["recomputed_at"],
        inputs_digest=values["inputs_digest"],
    )


def _not_computable(
    context: ScopeContext, place: ZonePlace, zone_id: uuid.UUID, period: _Period, reason: str
) -> ExposureIndicator:
    return ExposureIndicator(
        exposure_id=None,
        organization_id=context.organization_id,
        plant_id=place.plant_id,
        zone_id=zone_id,
        period=period.name,
        period_from=period.start,
        period_to=period.end,
        status=ExposureStatus.NOT_COMPUTABLE,
        confirmed_minutes=None,
        pending_classification_minutes=None,
        observable_coverage_percent=None,
        hourly_distribution=(),
        coverage_timeline=None,
        not_computable_reason_es=reason,
        partial_reason_es=None,
        usage_notice_es=USAGE_NOTICE_ES,
        materialized_at=None,
        recomputed_at=None,
        inputs_digest=None,
    )
