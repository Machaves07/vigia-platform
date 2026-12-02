"""``loop.standard_treatment`` sobre PostgreSQL (TASK-619; tabla de ``laz_0050``).

Una fila por **versión** del tratamiento de un estándar de una zona, solo anexar (``vigia_app``:
``SELECT`` e ``INSERT``). Toda sentencia va en una ``Transaction`` abierta con un ``ScopeContext``:
la RLS limita a la organización y, bajo concesión, a la planta; cada sentencia nombra además la
organización del contexto (defensa en profundidad).

**Candado del tratamiento** (``lock``): ``pg_advisory_xact_lock`` sobre ``(organización, zona,
estándar)``, **exclusivo** para el cambio (``PUT``) y **compartido** para la clasificación del
hallazgo nuevo (el consumidor de la proyección y el motor de avisos). El cambio toma el suyo
antes de leer la versión vigente y de fijar ``effective_from`` (el reloj **de la base** después
del candado, ``next_effective_from``); el consumidor toma el compartido antes de leer las
versiones. Así un cambio y la llegada de un hallazgo simultáneos se ordenan: o el hallazgo ve la
versión nueva ya confirmada, o el cambio espera a que el hallazgo confirme y su
``effective_from`` queda después del ``received_at`` del hallazgo (que es anterior a su
proyección). Nunca una mezcla (criterio de concurrencia).

**Orden de candados**: este candado va **antes** de la cadena de la planta del expediente (la
toma el escritor al anexar) y antes de las filas de la proyección, en las dos vías.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.engine import Row

from vigia_platform.loop.domain.enums import StandardTreatment
from vigia_platform.loop.domain.treatment import TreatmentVersion
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction

__all__ = ["PostgresStandardTreatmentRepository", "StoredTreatment"]

_LOCK_EXCLUSIVE: Final = text(
    "SELECT pg_advisory_xact_lock(hashtextextended("
    "'standard_treatment|' || :organization_id || '|' || :zone_id || '|' || :standard_id, 0))"
)
_LOCK_SHARED: Final = text(
    "SELECT pg_advisory_xact_lock_shared(hashtextextended("
    "'standard_treatment|' || :organization_id || '|' || :zone_id || '|' || :standard_id, 0))"
)
_SELECT: Final = text(
    "SELECT organization_id, plant_id, zone_id, standard_id, version, treatment, effective_from,"
    " set_by, reason_es, record_id FROM loop.standard_treatment"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id"
    " AND standard_id = :standard_id ORDER BY version"
)
_SERVER_INSTANT: Final = text(
    "SELECT greatest(date_trunc('milliseconds', clock_timestamp()),"
    " coalesce((SELECT h.updated_at FROM ledger.chain_head AS h"
    " WHERE h.organization_id = :organization_id AND h.kind = 'ledger'"
    " AND h.plant_id = :plant_id), '-infinity'::timestamptz))"
    " + interval '1 millisecond'"
)
"""La marca que tendría ahora un registro de la cadena de la planta (el reloj de la base al
ejecutar la sentencia, no el del inicio de la transacción, y nunca antes de la cabeza de la
cadena, como hace el disparador del expediente), al milisegundo, más uno
(``next_effective_from``)."""
_INSERT: Final = text(
    "INSERT INTO loop.standard_treatment (organization_id, plant_id, zone_id, standard_id,"
    " version, treatment, effective_from, set_by, reason_es, record_id)"
    " VALUES (:organization_id, :plant_id, :zone_id, :standard_id, :version, :treatment,"
    " :effective_from, CAST(:set_by AS jsonb), :reason_es, :record_id)"
)


@dataclass(frozen=True, slots=True)
class StoredTreatment:
    """Una fila completa: la versión (``TreatmentVersion``) y quién la fijó, con su motivo."""

    organization_id: uuid.UUID
    plant_id: uuid.UUID
    current: TreatmentVersion
    set_by: Mapping[str, Any]
    reason_es: str


def _uuid(value: object) -> uuid.UUID:
    """asyncpg devuelve su propio tipo de UUID; el dominio exige ``uuid.UUID``."""
    return uuid.UUID(str(value))


def _object(value: Any) -> Mapping[str, Any]:
    document = value.decode() if isinstance(value, bytes) else value
    loaded = json.loads(document) if isinstance(document, str) else document
    if not isinstance(loaded, Mapping):
        raise ValueError("set_by no es un objeto")
    return loaded


def _stored(row: Row[Any]) -> StoredTreatment:
    return StoredTreatment(
        organization_id=_uuid(row.organization_id),
        plant_id=_uuid(row.plant_id),
        current=TreatmentVersion(
            zone_id=_uuid(row.zone_id),
            standard_id=_uuid(row.standard_id),
            version=int(row.version),
            treatment=StandardTreatment(row.treatment),
            effective_from=row.effective_from,
            record_id=_uuid(row.record_id),
        ),
        set_by=_object(row.set_by),
        reason_es=str(row.reason_es),
    )


def _key(transaction: Transaction, zone_id: uuid.UUID, standard_id: uuid.UUID) -> dict[str, Any]:
    return {
        "organization_id": str(transaction.context.organization_id),
        "zone_id": str(zone_id),
        "standard_id": str(standard_id),
    }


@repository
class PostgresStandardTreatmentRepository:
    """Candado, lectura y anexado de las versiones del tratamiento de un estándar."""

    def __repr__(self) -> str:
        return "PostgresStandardTreatmentRepository()"

    async def lock(
        self,
        transaction: Transaction,
        zone_id: uuid.UUID,
        standard_id: uuid.UUID,
        *,
        exclusive: bool,
    ) -> None:
        """El candado del tratamiento hasta el fin de la transacción (ver el módulo)."""
        statement = _LOCK_EXCLUSIVE if exclusive else _LOCK_SHARED
        await transaction.execute(statement, _key(transaction, zone_id, standard_id))

    async def next_effective_from(
        self, transaction: Transaction, plant_id: uuid.UUID, previous: datetime | None
    ) -> datetime:
        """El ``effective_from`` de una versión nueva, **con el candado exclusivo tomado**: la
        marca que la base daría ahora a un registro de la cadena de ``plant_id`` (el reloj de la
        base, nunca antes de la cabeza de la cadena: la misma regla que fija ``received_at``) más
        un milisegundo, y nunca antes de un milisegundo después de la versión anterior
        (``previous``).

        Así la versión queda estrictamente después de todo ``received_at`` que la cadena ya
        asignó: un hallazgo recibido antes de tomar el candado pudo proyectarse con la versión
        anterior mientras el cambio esperaba."""
        parameters = {
            "organization_id": transaction.context.organization_id,
            "plant_id": plant_id,
        }
        now: datetime = (await transaction.execute(_SERVER_INSTANT, parameters)).scalar_one()
        if previous is not None:
            now = max(now, previous + timedelta(milliseconds=1))
        return now

    async def versions(
        self, transaction: Transaction, zone_id: uuid.UUID, standard_id: uuid.UUID
    ) -> tuple[StoredTreatment, ...]:
        """Todas las versiones del estándar en la zona, de la primera a la última."""
        parameters = {
            "organization_id": transaction.context.organization_id,
            "zone_id": zone_id,
            "standard_id": standard_id,
        }
        rows = (await transaction.execute(_SELECT, parameters)).all()
        return tuple(_stored(row) for row in rows)

    async def insert(self, transaction: Transaction, stored: StoredTreatment) -> None:
        """Anexa una versión; siempre con el registro ``standard_treatment_set`` que la respalda."""
        if stored.organization_id != transaction.context.organization_id:
            raise ValueError("el tratamiento es de otra organización que la transacción")
        current = stored.current
        await transaction.execute(
            _INSERT,
            {
                "organization_id": stored.organization_id,
                "plant_id": stored.plant_id,
                "zone_id": current.zone_id,
                "standard_id": current.standard_id,
                "version": current.version,
                "treatment": current.treatment.value,
                "effective_from": current.effective_from,
                "set_by": json.dumps(dict(stored.set_by), ensure_ascii=False, sort_keys=True),
                "reason_es": stored.reason_es,
                "record_id": current.record_id,
            },
        )
