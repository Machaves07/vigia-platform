"""La foto del hallazgo para ``loop`` (TASK-589; A-128 §5 y §6): el puerto de lectura por registros.

``loop`` no lee SQL de ``fleet``: el detalle, la ficha de vida y la ruta de la imagen piden las
fotos por este puerto. ``FindingPhotos`` lo realiza sobre ``PostgresEpisodePhotoQueries`` con el
``Clock`` inyectado (el instante del vencimiento; ningún paso lee la hora del sistema).

- ``record_photos(context, plant_id=…, zone_id=…, keys=…)``: por cada tramo de un registro del
  hallazgo (``FindingPhotoKey``: el ``record_id`` **del nodo**, el ``finding_id`` o el
  ``detection_id`` del documento, su episodio y su tramo), sus fotos ``productive`` vivas en la
  planta y la zona del hallazgo, por ``photo_index``. Una foto ``commissioning``, de otro registro,
  de otra zona, de otro episodio o de otro tramo no sale. Solo metadatos: nunca bytes, suma,
  tamaño ni URL, y **sin auditoría propia** (la lectura que la contiene ya deja la suya).
- ``finding_image(transaction, photo_id, plant_id=…, zone_id=…, record_ids=…)``: la foto con sus
  bytes, solo si es ``productive``, está viva y es de uno de los registros del hallazgo
  (``record_ids`` son sus ``platform_record_id``), en la transacción del llamador (la de su
  auditoría).
- ``record_sequence(transaction, record_id, plant_id=…, zone_id=…, record_ids=…)``
  (TASK-621): las fotos de un registro del hallazgo con sus bytes, por ``photo_index`` y como
  mucho ``MAX_SEQUENCE_PHOTOS``, en la transacción del llamador.

``ExportPhotos`` es aparte: lo que ``accreditation`` lee para el paquete exportado (entrega 7, 7C).
Da también las vencidas y las que llegaron sin imagen, para que el manifiesto las declare, y el
instante lo pone el paquete, no el reloj.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol

from vigia_platform.fleet.adapters.postgres.episode_photo_queries import (
    ExportPhoto,
    FindingPhoto,
    FindingPhotoKey,
    PostgresEpisodePhotoQueries,
    SequencePhoto,
    StoredImage,
)
from vigia_platform.fleet.domain.episode_photo import (
    DEFAULT_FINDING_RETENTION_DAYS,
    check_finding_retention_days,
    finding_expires_at,
)
from vigia_platform.ledger.application.writer import LedgerDatabase
from vigia_platform.shared.clock import Clock
from vigia_platform.shared.context import ScopeContext, repository
from vigia_platform.shared.db import Transaction

__all__ = [
    "MAX_SEQUENCE_PHOTOS",
    "ExportPhoto",
    "ExportPhotos",
    "FindingPhoto",
    "FindingPhotoKey",
    "FindingPhotoPort",
    "FindingPhotos",
    "SequencePhoto",
    "StoredImage",
]

MAX_SEQUENCE_PHOTOS = 21
"""Fotos de un registro (tramo): la ``peak`` y 20 de ráfaga (``photo_index`` 0 a 20, A-128)."""


class FindingPhotoPort(Protocol):
    """Lo que ``loop`` usa de la foto del hallazgo."""

    def kept_until(self, received_at: datetime) -> datetime | None: ...

    async def record_photos(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        keys: Sequence[FindingPhotoKey],
    ) -> Mapping[FindingPhotoKey, tuple[FindingPhoto, ...]]: ...

    async def finding_image(
        self,
        transaction: Transaction,
        photo_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        record_ids: Sequence[uuid.UUID],
    ) -> StoredImage | None: ...

    async def record_sequence(
        self,
        transaction: Transaction,
        record_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        record_ids: Sequence[uuid.UUID],
    ) -> tuple[SequencePhoto, ...]: ...


@repository
class FindingPhotos:
    """``FindingPhotoPort`` sobre PostgreSQL con el reloj inyectado."""

    def __init__(
        self,
        *,
        database: LedgerDatabase,
        clock: Clock,
        queries: PostgresEpisodePhotoQueries | None = None,
        retention_days: int = DEFAULT_FINDING_RETENTION_DAYS,
    ) -> None:
        self._clock = clock
        self._retention_days = check_finding_retention_days(retention_days)
        self._queries = queries if queries is not None else PostgresEpisodePhotoQueries(database)

    def __repr__(self) -> str:
        return "FindingPhotos()"

    def kept_until(self, received_at: datetime) -> datetime | None:
        """Hasta cuándo se guarda la foto de un registro recibido en ``received_at``, con el plazo
        de ``VIGIA_FINDING_PHOTO_RETENTION_DAYS``; ``None`` si no vence. Borrada la foto no queda
        rastro de ella: el plazo es lo que dice si falta porque venció o porque no llegó (7E)."""
        return finding_expires_at(received_at, self._retention_days)

    async def record_photos(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        keys: Sequence[FindingPhotoKey],
    ) -> Mapping[FindingPhotoKey, tuple[FindingPhoto, ...]]:
        unique = tuple(dict.fromkeys(keys))
        if not unique:
            return {}
        return await self._queries.record_photos(
            context, plant_id=plant_id, zone_id=zone_id, keys=unique, now=self._clock.now()
        )

    async def finding_image(
        self,
        transaction: Transaction,
        photo_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        record_ids: Sequence[uuid.UUID],
    ) -> StoredImage | None:
        if not record_ids:
            return None
        return await self._queries.finding_image(
            transaction,
            photo_id,
            plant_id=plant_id,
            zone_id=zone_id,
            record_ids=tuple(record_ids),
            now=self._clock.now(),
        )

    async def record_sequence(
        self,
        transaction: Transaction,
        record_id: uuid.UUID,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        record_ids: Sequence[uuid.UUID],
    ) -> tuple[SequencePhoto, ...]:
        if record_id not in record_ids:
            return ()
        return await self._queries.record_sequence(
            transaction,
            record_id,
            plant_id=plant_id,
            zone_id=zone_id,
            record_ids=tuple(record_ids),
            now=self._clock.now(),
            limit=MAX_SEQUENCE_PHOTOS,
        )


@repository
class ExportPhotos:
    """Las fotos de los hallazgos de un paquete: primero lo declarado, por lotes; los bytes, de una
    en una."""

    def __init__(self, database: LedgerDatabase) -> None:
        self._queries = PostgresEpisodePhotoQueries(database)

    def __repr__(self) -> str:
        return "ExportPhotos()"

    async def declared(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        keys: Sequence[FindingPhotoKey],
        at: datetime,
    ) -> Mapping[FindingPhotoKey, tuple[ExportPhoto, ...]]:
        if not keys:
            return {}
        return await self._queries.export_photos(
            context, plant_id=plant_id, zone_id=zone_id, keys=keys, at=at
        )

    async def image(
        self,
        context: ScopeContext,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        photo_id: uuid.UUID,
    ) -> bytes | None:
        return await self._queries.export_image(
            context, plant_id=plant_id, zone_id=zone_id, photo_id=photo_id
        )
