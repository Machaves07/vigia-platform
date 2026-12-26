"""``purge_episode_photos``: la foto del episodio se borra al vencer o al pasar a productivo.

TASK-573 (A-112, punto 4; QF5 ampliada). Diaria, a las 04:00 UTC, por organización (el
planificador de U-02 da a cada una su transacción y su contexto de iteración periódica; el
registro en la raíz es de ``fleet.registration``). En la transacción de la organización, con el
instante del ``Clock`` inyectado:

1. **retiradas** (``cause = productive``): **solo las de puesta en marcha** (``zone_mode =
   commissioning``) de las zonas cuya compuerta de uso se aprobó con la foto ya guardada (la zona
   pasó a ``productive``; ver ``episode_photo_queries``). La foto del hallazgo (``zone_mode =
   productive``, A-128) **nunca** se borra por este paso, aunque la compuerta se apruebe o se
   vuelva a aprobar después de recibirla;
2. **vencidas** (``cause = expired``), de puesta en marcha: las de ``expires_at <= now``. Una foto
   que cumple las dos cuenta como retirada (se borra en el paso 1);
3. **las del hallazgo** (R-3, A-148; ``cause = kept_long_enough``): las que cumplieron el plazo que
   les da **hoy** su caso (``photo_keeping``, la única cuenta). Aparte de las anteriores;
4. **los trozos originales cifrados** (contrato v1.8.0; ``fleet.episode_photo_reversal``,
   ``gob_0058``): a los **12 meses de ``frame_at``** (el mes de su llave), en la transacción de la
   organización y por lotes, como los pasos 1 y 2. Solo la fila de los trozos: la foto visible sigue
   su propio plazo. Los de una foto borrada antes se van con ella (borrado en cascada). Sin métrica
   propia: una línea de registro cuando borra alguno.

**El paso 3, sin frenar la consola ni la ingesta (O-96).** No corre en la transacción de la
organización: recorre, planta por planta y por
recepción, las fotos con más de un año en tramos de ``scan_size``, borra en
**transacciones propias y cortas** de a lo sumo ``batch_size`` y descansa ``pause`` segundos entre
una y otra. Cada una toma antes el candado de la proyección de la planta, vuelve a calcular el plazo
y solo entonces borra: si alguien estaba cambiando la respuesta, se decide con la nueva. Con cada
lote va, en la misma transacción, su constancia en la auditoría, una por caso. Para a los
``FINDINGS_BUDGET_S`` y sigue al día siguiente; lo vencido ya no se enseña mientras tanto.

**Ante la duda, se conserva.** Sin saber el estado del caso, o con la información de casos de su
planta en duda, la foto no se borra y la ejecución deja anotado cuántas hubo así y por qué
(``finding_photos_kept``, ``case_state_unknown`` o ``plant_cases_in_doubt``).

**Por lotes**: ``DELETE`` de a lo sumo ``batch_size`` filas que devuelve solo las que borró, hasta
que un lote sale corto o se llega a ``max_batches`` por causa y ejecución (lo que quede, en la
siguiente; la lectura ya no sirve una foto vencida ni retirada, así que la espera no la expone).

**Idempotente**: una ejecución repetida no encuentra nada; dos solapadas sobre la misma
organización se serializan en el candado de cada fila y la segunda no borra ni cuenta ninguna. La
métrica ``episode_photos_purged_total`` suma exactamente las filas borradas, por causa y
``zone_mode`` (listas cerradas); nunca por nodo ni por zona (NFR-GOB-13) y nunca con bytes.

**Frente a una ingesta simultánea**: el modo de una fila no cambia nunca (``vigia_app`` no tiene
``UPDATE``) y cada ``DELETE`` lo filtra en la misma sentencia; una foto que se confirma durante la
purga queda borrada (si es de puesta en marcha, retirada o vencida) o intacta, y una del hallazgo
nunca se borra por los pasos 1 y 2.

**Frente a una lectura simultánea** (MVCC de PostgreSQL): la lectura de la imagen es una sola
sentencia con su instantánea, que ve la fila entera o no la ve; el ``DELETE`` no espera a las
lecturas ni las bloquea. La petición recibe los bytes completos (y su ``episode_photo_read``
``success``) o ``not_found``, nunca una respuesta parcial.

**Lo que queda en disco.** PostgreSQL no tiene un ``secure_delete``: el ``DELETE`` deja la tupla
muerta (en el montón y, para imágenes de más de unos 2 KB, en la TOAST) con sus bytes hasta que
``VACUUM`` la poda y el espacio se reutiliza, y el WAL conserva el ``INSERT`` original hasta que se
recicla su segmento. ``gob_0043`` dispara la limpieza automática de la tabla y de su TOAST a partir
de 50 tuplas muertas, sin esperar al 20 % de la tabla; la copia diaria de la base guarda las fotos
de su día hasta su propia retención (A-112, «Consecuencias»). La purga no escribe en el expediente:
la foto nunca estuvo en la cadena (QF10).
"""

from __future__ import annotations

import asyncio
import enum
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Protocol

from vigia_platform.fleet.adapters.postgres.episode_photo_queries import (
    DeletedPhoto,
    PostgresEpisodePhotoQueries,
    PurgedPhoto,
    ScannedPhoto,
)
from vigia_platform.fleet.adapters.postgres.photo_keeping import KeepRule
from vigia_platform.fleet.domain.episode_photo import ZoneMode
from vigia_platform.ledger.application.audit_writer import AuditOperation, AuditWriter, ResourceRef
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ActorUnit, ScopeContext, repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.observability.metrics import PlatformMetrics, get_metrics
from vigia_platform.shared.outbox.registries import PeriodicTask, PeriodicTaskRegistry, Schedule

__all__ = [
    "FINDINGS_BATCH_SIZE",
    "FINDINGS_BUDGET_S",
    "FINDINGS_PAUSE_S",
    "FINDINGS_SCAN_SIZE",
    "MAX_BATCHES",
    "PURGE_BATCH_SIZE",
    "PURGE_EPISODE_PHOTOS",
    "PURGE_EPISODE_PHOTOS_SCHEDULE",
    "EpisodePhotoPurger",
    "FindingsReport",
    "PurgeCause",
    "PurgeReport",
    "PurgeRepository",
    "register_purge_episode_photos",
]

PURGE_EPISODE_PHOTOS: Final = "purge_episode_photos"
PURGE_EPISODE_PHOTOS_SCHEDULE: Final = Schedule.daily(hour=4)
"""Diaria a las 04:00 UTC (TASK-573), entre ``alert_expiring_certificates`` (03:00) y
``expire_walk_test_sessions`` (05:00)."""
PURGE_BATCH_SIZE: Final = 500
"""Fotos por lote ``[objetivo propio]``: unas 2,5 días de una zona con 200 episodios al día."""
MAX_BATCHES: Final = 40
"""Lotes por causa, organización y ejecución ``[objetivo propio]``: 20 000 fotos."""
FINDINGS_SCAN_SIZE: Final = 2000
"""Fotos del hallazgo que se miran por tramo; mirar no bloquea a nadie."""
FINDINGS_BATCH_SIZE: Final = 50
"""Fotos del hallazgo por transacción: mientras dura, en esa planta no se guarda ninguna respuesta.
Medido con 100 000 fotos y 30 000 vencidas, borrando con la consola, la ingesta y las respuestas en
marcha: con 200, guardar una respuesta pasaba de 37 a 289 ms en el p95; con 50, a 104."""
FINDINGS_PAUSE_S: Final = 0.2
FINDINGS_BUDGET_S: Final = 180.0
"""Por debajo de los 300 s que el planificador da a cada organización."""

_log = get_logger("fleet.episode_photo_purge")


class PurgeCause(enum.StrEnum):
    """Atributo ``cause`` de ``episode_photos_purged_total``."""

    EXPIRED = "expired"
    PRODUCTIVE = "productive"
    KEPT_LONG_ENOUGH = "kept_long_enough"


@dataclass(frozen=True, slots=True)
class PurgeReport:
    """Lo que borró una ejecución en una organización, por causa."""

    retired: tuple[uuid.UUID, ...] = field(default=())
    expired: tuple[uuid.UUID, ...] = field(default=())
    reversal_patches: tuple[uuid.UUID, ...] = field(default=())
    """Fotos a las que se les borraron los trozos originales cifrados (12 meses, v1.8.0)."""


@dataclass(frozen=True, slots=True)
class FindingsReport:
    """Lo que hizo el paso 3 en una organización."""

    deleted: tuple[uuid.UUID, ...] = field(default=())
    unknown: int = 0
    """Se conservan porque no se sabe el estado de su caso."""
    held: int = 0
    """Vencidas que se conservan porque la información de casos de su planta está en duda."""
    finished: bool = True
    """``False`` si se agotó el tiempo: lo que quede, mañana."""


class PurgeRepository(Protocol):
    """Lo que la purga usa de ``PostgresEpisodePhotoQueries``."""

    async def purge_retired(
        self, transaction: Transaction, now: datetime, *, limit: int
    ) -> tuple[PurgedPhoto, ...]: ...

    async def purge_expired(
        self, transaction: Transaction, now: datetime, *, limit: int
    ) -> tuple[PurgedPhoto, ...]: ...

    async def purge_reversal_patches(
        self, transaction: Transaction, now: datetime, *, limit: int
    ) -> tuple[uuid.UUID, ...]: ...

    async def plants(self, transaction: Transaction) -> tuple[uuid.UUID, ...]: ...

    async def scan_findings(
        self,
        transaction: Transaction,
        now: datetime,
        *,
        plant_id: uuid.UUID,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[ScannedPhoto, ...]: ...

    async def delete_due(
        self, transaction: Transaction, now: datetime, photos: Sequence[ScannedPhoto]
    ) -> tuple[tuple[DeletedPhoto, ...], int]: ...


async def _in_batches[T](
    delete: Callable[[int], Awaitable[tuple[T, ...]]], batch_size: int, max_batches: int
) -> tuple[T, ...]:
    deleted: list[T] = []
    for _ in range(max_batches):
        batch = await delete(batch_size)
        deleted.extend(batch)
        if len(batch) < batch_size:
            break
    return tuple(deleted)


@repository
class EpisodePhotoPurger:
    """El manejador de ``purge_episode_photos`` para la transacción de una organización."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        clock: Clock,
        audit: AuditWriter,
        metrics: PlatformMetrics | None = None,
        batch_size: int = PURGE_BATCH_SIZE,
        max_batches: int = MAX_BATCHES,
        queries: PurgeRepository | None = None,
        scan_size: int = FINDINGS_SCAN_SIZE,
        findings_batch_size: int = FINDINGS_BATCH_SIZE,
        pause_s: float = FINDINGS_PAUSE_S,
        budget_s: float = FINDINGS_BUDGET_S,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("batch_size debe ser al menos 1")
        if type(max_batches) is not int or max_batches < 1:
            raise ValueError("max_batches debe ser al menos 1")
        self._queries = queries if queries is not None else PostgresEpisodePhotoQueries(database)
        self._database = database
        self._audit = audit
        self._scan_size = scan_size
        self._findings_batch_size = findings_batch_size
        self._pause_s = pause_s
        self._budget_s = budget_s
        self._sleep = sleep
        self._clock = clock
        self._metrics = metrics if metrics is not None else get_metrics()
        self._batch_size = batch_size
        self._max_batches = max_batches

    def __repr__(self) -> str:
        return "EpisodePhotoPurger()"

    async def purge(self, transaction: Transaction) -> PurgeReport:
        """Una pasada sobre la organización de ``transaction``."""
        # Sin redondear: ``expires_at`` sale del mismo reloj con toda su precisión.
        now = self._clock.now()
        queries = self._queries
        retired = await _in_batches(
            lambda limit: queries.purge_retired(transaction, now, limit=limit),
            self._batch_size,
            self._max_batches,
        )
        expired = await _in_batches(
            lambda limit: queries.purge_expired(transaction, now, limit=limit),
            self._batch_size,
            self._max_batches,
        )
        reversal = await _in_batches(
            lambda limit: queries.purge_reversal_patches(transaction, now, limit=limit),
            self._batch_size,
            self._max_batches,
        )
        if reversal:
            _log.info("trozos originales cifrados borrados a los 12 meses de su cuadro")
        counter = self._metrics.episode_photos_purged_total
        for cause, deleted in ((PurgeCause.PRODUCTIVE, retired), (PurgeCause.EXPIRED, expired)):
            by_mode = Counter(photo.zone_mode for photo in deleted)
            for mode in sorted(by_mode):
                counter.add(by_mode[mode], {"cause": cause.value, "zone_mode": mode.value})
        return PurgeReport(
            retired=tuple(photo.photo_id for photo in retired),
            expired=tuple(photo.photo_id for photo in expired),
            reversal_patches=reversal,
        )

    async def purge_findings(self, context: ScopeContext) -> FindingsReport:
        """El paso 3 en la organización de ``context``, en transacciones propias y cortas."""
        now, started = self._clock.now(), self._clock.monotonic()
        counter = self._metrics.episode_photos_purged_total
        deleted: list[uuid.UUID] = []
        unknown, held, finished = 0, 0, True
        async with self._database.transaction(context) as transaction:
            plants = await self._queries.plants(transaction)
        steps: list[tuple[uuid.UUID, tuple[datetime, uuid.UUID] | None]] = [
            (plant_id, None) for plant_id in reversed(plants)
        ]
        while steps:
            if self._clock.monotonic() - started > self._budget_s:
                finished = False
                _log.warning("borrado de fotos sin terminar: sigue mañana")
                break
            plant_id, after = steps.pop()
            async with self._database.transaction(context) as transaction:
                seen = await self._queries.scan_findings(
                    transaction, now, plant_id=plant_id, after=after, limit=self._scan_size
                )
            due = [photo for photo in seen if photo.due]
            unknown += sum(photo.rule is KeepRule.UNKNOWN for photo in seen)
            for start in range(0, len(due), self._findings_batch_size):
                batch = due[start : start + self._findings_batch_size]
                gone, kept = await self._delete(context, now, batch)
                held += kept
                if gone:
                    counter.add(
                        len(gone),
                        {
                            "cause": PurgeCause.KEPT_LONG_ENOUGH.value,
                            "zone_mode": ZoneMode.PRODUCTIVE.value,
                        },
                    )
                    deleted.extend(photo.photo_id for photo in gone)
                await self._sleep(self._pause_s)
            if len(seen) == self._scan_size:
                steps.append((plant_id, (seen[-1].received_at, seen[-1].photo_id)))
                await self._sleep(self._pause_s)
        for reason, count in (("case_state_unknown", unknown), ("plant_cases_in_doubt", held)):
            if count:
                await self._audit.append(
                    context,
                    AuditOperation.FINDING_PHOTOS_KEPT,
                    filters={"reason": reason},
                    result_count=count,
                )
        return FindingsReport(tuple(deleted), unknown, held, finished)

    async def _delete(
        self, context: ScopeContext, now: datetime, batch: Sequence[ScannedPhoto]
    ) -> tuple[tuple[DeletedPhoto, ...], int]:
        """Un lote con sus constancias: o las dos cosas o ninguna."""
        async with self._database.transaction(context) as transaction:
            gone, held = await self._queries.delete_due(transaction, now, batch)
            cases = Counter((p.case_id, p.plant_id, p.zone_id, p.rule) for p in gone)
            for (case_id, plant_id, zone_id, rule), count in sorted(cases.items()):
                await self._audit.append(
                    context,
                    AuditOperation.FINDING_PHOTOS_DELETED,
                    plant_id=plant_id,
                    zone_id=zone_id,
                    resource=ResourceRef("finding", case_id),
                    filters={"rule": rule.value},
                    result_count=count,
                    transaction=transaction,
                )
        return gone, held


def register_purge_episode_photos(
    registry: PeriodicTaskRegistry, purger: EpisodePhotoPurger
) -> PeriodicTask:
    """Registra ``purge_episode_photos`` diaria, por organización (lo llama la raíz)."""

    async def handler(transaction: Transaction) -> None:
        await purger.purge(transaction)
        await purger.purge_findings(transaction.context)

    return registry.register(
        PURGE_EPISODE_PHOTOS, PURGE_EPISODE_PHOTOS_SCHEDULE, handler, unit=ActorUnit.U03
    )
