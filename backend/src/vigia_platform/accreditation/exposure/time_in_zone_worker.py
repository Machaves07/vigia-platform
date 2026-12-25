"""El trabajador que llena ``loop.episode_time_in_zone`` (A-154, E4; R-EXP-6, 8 y 13).

Para cada episodio guarda su tiempo en zona y lo que aporta a la serie única con **el mismo
cálculo que el indicador mensual**: los insumos de cada mes salen de
``ExposureService.month_inputs`` (cobertura de U-02, compuerta de uso de U-03, episodios, corte del
ensayo y espera de cierre) y la serie es ``MonthInputs.series``. Las cifras de cada episodio las
pliega la función pura ``loop.domain.episode_time_in_zone.episode_figures``; aquí solo se lee, se
agrupa y se guarda.

**Cuándo se rehace una fila** (``EpisodeTimeInZoneStore.dirty``): si falta, si cambió la regla, el
último tramo del episodio, su estado o su marca del ensayo, o si aún no está asentada y se calculó
hace más de ``UNSETTLED_REFRESH``. Una fila se asienta cuando se calcula con todos sus meses ya
terminados, como el indicador mensual materializado: después solo la cambia un cambio del propio
episodio o de un vecino, o el relleno (``vigia-admin backfill-episode-time-in-zone``).

**Por mes entero y por zona.** Lo que aporta un episodio depende de los demás de su zona: un
cambio de clasificación de uno cambia lo de sus vecinos. Por eso se rehace el mes (o los meses) de
la zona que toca un episodio sucio, con todos sus episodios. Un episodio que cruza de mes arrastra
el otro mes (``_months``): lo que aporta es la suma de los dos.

**Idempotente.** Repetir el cálculo con los mismos insumos deja la tabla igual
(``EpisodeTimeInZoneStore.save`` no reescribe lo que no cambia), y un cálculo más viejo nunca pisa
uno más reciente.

**Fallos.** Si falta un insumo de un mes (cobertura o compuerta), la zona se salta en esta pasada y
se dice en el registro; las listas siguen calculando al vuelo el tiempo en zona y dicen «por
calcular» lo que aporta. Ninguna fila queda a medias: cada zona se guarda en una transacción.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, Protocol

from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposurePeriodInvalid,
    MonthInputs,
)
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.loop.adapters.postgres.episode_time_in_zone_store import (
    DirtyEpisode,
    EpisodeTimeInZoneStore,
    Saved,
)
from vigia_platform.loop.calendar import period_of
from vigia_platform.loop.domain.episode_time_in_zone import (
    EpisodeFacts,
    EpisodeFigures,
    MonthPart,
    StoredFigures,
    episode_figures,
)
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.outbox.registries import PeriodicTaskRegistry, Schedule

__all__ = [
    "BATCH",
    "SCHEDULE",
    "TASK_NAME",
    "UNSETTLED_REFRESH",
    "EpisodeTimeInZoneWorker",
    "ZoneFill",
    "register_episode_time_in_zone",
]

TASK_NAME: Final = "episode_time_in_zone"
SCHEDULE: Final = Schedule.every(15 * 60)
"""Cada 15 minutos, como la frescura del indicador del mes en curso."""
BATCH: Final = 2_000
"""Episodios sucios que mira una pasada como mucho; lo demás queda para la siguiente."""
UNSETTLED_REFRESH: Final = timedelta(hours=1)
"""Cada cuánto se rehace una fila sin asentar si nada del episodio cambió (la cobertura y la
compuerta del mes en curso siguen llegando). Cada cálculo lee la cobertura y deja su entrada
``coverage_read``: por eso no en cada pasada."""
_MAX_MONTHS: Final = 24
"""Meses de una zona que se leen juntos como mucho (un episodio no dura tanto)."""
_MICROSECOND: Final = timedelta(microseconds=1)

_log = get_logger("accreditation.exposure.time_in_zone")


class _Exposure(Protocol):
    async def month_inputs(
        self, context: ScopeContext, zone_id: uuid.UUID, period: str
    ) -> MonthInputs: ...


class _Database(Protocol):
    def transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]: ...


@dataclass(slots=True)
class ZoneFill:
    """Lo que hizo (o haría, en seco) el cálculo de una zona."""

    zone_id: uuid.UUID
    months: list[str] = field(default_factory=list)
    episodes: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    missing: list[tuple[str, str]] = field(default_factory=list)
    """``(mes, detail_code)`` de cada mes que no se pudo leer: la zona no se guardó."""
    seen: set[uuid.UUID] = field(default_factory=set)
    """Los episodios ya calculados (uno a caballo de dos meses se cuenta una vez)."""

    def add(self, other: ZoneFill) -> None:
        self.months.extend(month for month in other.months if month not in self.months)
        self.episodes += other.episodes
        self.inserted += other.inserted
        self.updated += other.updated
        self.unchanged += other.unchanged
        self.missing.extend(other.missing)
        self.seen |= other.seen


def _floor_ms(moment: datetime) -> datetime:
    return moment - timedelta(microseconds=moment.microsecond % 1000)


def months_of(started_at: datetime, ended_at: datetime, timezone: str) -> tuple[str, ...]:
    """Los meses ``AAAA-MM`` de la planta que toca ``[started_at, ended_at)`` (uno vacío, el de
    su instante)."""
    last = max(started_at, ended_at - _MICROSECOND)
    first_name, last_name = period_of(started_at, timezone), period_of(last, timezone)
    year, month = map(int, first_name.split("-"))
    names: list[str] = []
    while (name := f"{year:04d}-{month:02d}") <= last_name:
        names.append(name)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return tuple(names)


def _part(inputs: MonthInputs) -> MonthPart:
    computable = inputs.not_computable_reason_es is None
    return MonthPart(
        span=inputs.span,
        computable=computable,
        counted=inputs.counted() if computable else (),
        series=inputs.series(),
        losses=inputs.losses,
    )


def _same(stored: StoredFigures, figure: EpisodeFigures, settled: bool) -> bool:
    """¿Guardaría lo mismo? Todas las columnas calculadas, menos ``computed_at``."""
    return (
        stored.rule_version == figure.rule_version
        and stored.episode_ended_at == figure.episode_ended_at
        and stored.continues_open == figure.continues_open
        and stored.state is figure.state
        and stored.entered_at == figure.entered_at
        and stored.last_seen_at == figure.last_seen_at
        and stored.approximate == figure.approximate
        and stored.status is figure.status
        and stored.own_counted_ms == figure.own_counted_ms
        and stored.counted_ms == figure.counted_ms
        and stored.controlled_ms == figure.controlled_ms
        and stored.trial == figure.trial
        and stored.settled == settled
    )


@repository
class EpisodeTimeInZoneWorker:
    """El trabajador periódico (``run``) y el relleno (``fill``), con el mismo cálculo."""

    def __init__(
        self,
        *,
        database: _Database,
        exposure: _Exposure,
        clock: Clock,
        store: EpisodeTimeInZoneStore | None = None,
    ) -> None:
        self._database = database
        self._exposure = exposure
        self._clock = clock
        self._store = store or EpisodeTimeInZoneStore()

    def __repr__(self) -> str:
        return "EpisodeTimeInZoneWorker()"

    def _transaction(
        self, context: ScopeContext
    ) -> contextlib.AbstractAsyncContextManager[Transaction]:
        return self._database.transaction(context)

    async def run(self, transaction: Transaction) -> None:
        """La pasada periódica de una organización: rehace las zonas con episodios sucios."""
        await self.refresh(transaction.context)

    async def refresh(
        self, context: ScopeContext, *, zone_id: uuid.UUID | None = None, limit: int = BATCH
    ) -> tuple[ZoneFill, ...]:
        now = _floor_ms(self._clock.now())
        async with self._transaction(context) as transaction:
            dirty = await self._store.dirty(
                transaction,
                now=now,
                limit=limit,
                zone_id=zone_id,
                unsettled_before=now - UNSETTLED_REFRESH,
            )
        filled: list[ZoneFill] = []
        for zone, (plant_id, timezone, months) in _zones(dirty).items():
            fill = await self._zone(context, zone, plant_id, timezone, months, now=now, write=True)
            if fill.missing:
                _log.warning(
                    "tiempo en zona sin calcular: falta un insumo",
                    extra={"zone_id": str(zone), "missing": [code for _, code in fill.missing]},
                )
            filled.append(fill)
        return tuple(filled)

    async def fill(
        self,
        context: ScopeContext,
        *,
        zone_id: uuid.UUID,
        plant_id: uuid.UUID,
        timezone: str,
        months: Sequence[str],
        write: bool,
    ) -> ZoneFill:
        """El relleno de ``months`` de una zona, mes a mes (con ``write=False``, en seco: lo que
        haría, sin escribir)."""
        now = _floor_ms(self._clock.now())
        total = ZoneFill(zone_id=zone_id)
        for month in months:
            total.add(
                await self._zone(
                    context,
                    zone_id,
                    plant_id,
                    timezone,
                    {month},
                    now=now,
                    write=write,
                    skip=frozenset(total.seen),
                )
            )
        return total

    async def _zone(
        self,
        context: ScopeContext,
        zone_id: uuid.UUID,
        plant_id: uuid.UUID,
        timezone: str,
        wanted: Iterable[str],
        *,
        now: datetime,
        write: bool,
        skip: frozenset[uuid.UUID] = frozenset(),
    ) -> ZoneFill:
        fill = ZoneFill(zone_id=zone_id)
        inputs: dict[str, MonthInputs] = {}
        tried: set[str] = set()
        pending = set(wanted)
        episodes: tuple[EpisodeFacts, ...] = ()
        while pending and len(tried) < _MAX_MONTHS:
            for name in sorted(pending)[: _MAX_MONTHS - len(tried)]:
                tried.add(name)
                try:
                    inputs[name] = await self._exposure.month_inputs(context, zone_id, name)
                except ExposurePeriodInvalid:
                    continue  # un mes anterior al alta de la zona: ningún episodio cae en él
                except ExposureInputMissing as missing:
                    fill.missing.append((name, str(missing.detail_code.value)))
                except ResourceNotFound:
                    fill.missing.append((name, "zone_not_found"))
            if fill.missing or not inputs:
                return fill
            async with self._transaction(context) as transaction:
                episodes = await self._store.episodes(
                    transaction,
                    plant_id=plant_id,
                    zone_id=zone_id,
                    start=min(month.start for month in inputs.values()),
                    end=max(month.end for month in inputs.values()),
                    now=now,
                )
            # Un episodio a caballo arrastra el otro mes: lo que aporta es la suma de los dos.
            pending = {
                name for e in episodes for name in months_of(e.started_at, e.ended_at, timezone)
            } - tried
        parts = {name: _part(month) for name, month in inputs.items()}
        complete = [
            e
            for e in episodes
            if e.episode_id not in skip
            and all(name in parts for name in months_of(e.started_at, e.ended_at, timezone))
        ]
        figures = episode_figures(complete, tuple(parts.values()))
        settled = [
            all(inputs[name].end <= now for name in months_of(e.started_at, e.ended_at, timezone))
            for e in complete
        ]
        fill.months = sorted(inputs)
        fill.episodes = len(figures)
        fill.seen = {figure.episode_id for figure in figures}
        async with self._transaction(context) as transaction:
            stored = await self._store.stored(transaction, [f.episode_id for f in figures])
            changed = [
                (figure, is_settled)
                for figure, is_settled in zip(figures, settled, strict=True)
                if figure.episode_id not in stored
                or not _same(stored[figure.episode_id], figure, is_settled)
            ]
            fill.unchanged = len(figures) - len(changed)
            if not write:
                fill.inserted = sum(1 for figure, _ in changed if figure.episode_id not in stored)
                fill.updated = len(changed) - fill.inserted
                return fill
            saved: Saved = await self._store.save(
                transaction,
                plant_id=plant_id,
                zone_id=zone_id,
                figures=[figure for figure, _ in changed],
                settled=[is_settled for _, is_settled in changed],
                computed_at=now,
            )
        fill.inserted, fill.updated = saved.inserted, saved.updated
        fill.unchanged = len(figures) - saved.inserted - saved.updated
        return fill


def _zones(
    dirty: Iterable[DirtyEpisode],
) -> Mapping[uuid.UUID, tuple[uuid.UUID, str, set[str]]]:
    """Los meses de cada zona que tocan sus episodios sucios."""
    zones: dict[uuid.UUID, tuple[uuid.UUID, str, set[str]]] = {}
    for episode in dirty:
        _, _, months = zones.setdefault(
            episode.zone_id, (episode.plant_id, episode.timezone, set())
        )
        months.update(months_of(episode.started_at, episode.ended_at, episode.timezone))
    return zones


def register_episode_time_in_zone(
    registry: PeriodicTaskRegistry, worker: EpisodeTimeInZoneWorker
) -> None:
    registry.register(TASK_NAME, SCHEDULE, worker.run, unit=ActorUnit.U04)
