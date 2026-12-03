"""La clave que pide cada operación del tratamiento por estándar (TASK-623), con un autorizador
falso que la registra: leer (``treatment``) pide ``catalog.read``, como las demás lecturas del
catálogo, y cambiar (``change``) pide ``catalog.manage``.

El autorizador falso deniega después de registrar la clave: nada llega a la base ni al
expediente (los dobles de la base y del escritor fallan si se tocan). Solo datos generados.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from tests.writer_support import unit_context
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.loop.application.treatment import StandardTreatmentService
from vigia_platform.shared.context import ActorUnit, Role


@dataclass(frozen=True)
class _Declared:
    plant_id: uuid.UUID


class _Catalog:
    def __init__(self, plant_id: uuid.UUID) -> None:
        self.plant_id = plant_id

    async def standard_at(self, *_args: Any) -> _Declared:
        return _Declared(self.plant_id)


class _RecordingAuthorizer:
    """Registra la clave y el recurso pedidos y deniega (como sin permiso: ``not_found``)."""

    def __init__(self) -> None:
        self.keys: list[PermissionKey] = []

    async def authorize(self, _context: Any, key: PermissionKey, _resource: Any) -> Any:
        self.keys.append(key)
        raise ResourceNotFound()

    async def deny(self, *_args: Any) -> None:  # pragma: no cover - nunca bajo concesión aquí
        raise AssertionError("la prueba no usa concesión")


class _Untouchable:
    """La base, el escritor y el repositorio: la denegación llega antes de tocarlos."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"no debía usarse: {name}")


class _Clock:
    def now(self) -> datetime:
        return datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def _service(authorizer: _RecordingAuthorizer) -> StandardTreatmentService:
    untouchable: Any = _Untouchable()
    return StandardTreatmentService(
        repository=untouchable,
        database=untouchable,
        writer=untouchable,
        authorizer=authorizer,  # type: ignore[arg-type]
        catalog=_Catalog(uuid.uuid4()),  # type: ignore[arg-type]
        free_text=untouchable,
        clock=_Clock(),  # type: ignore[arg-type]
    )


def test_reading_asks_for_catalog_read_and_changing_for_catalog_manage() -> None:
    authorizer = _RecordingAuthorizer()
    service = _service(authorizer)
    context = unit_context(uuid.uuid4(), ActorUnit.U04, role=Role.COORDINATOR_SST)
    zone, standard = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(ResourceNotFound):
        asyncio.run(service.treatment(context, zone, standard))
    with pytest.raises(ResourceNotFound):
        asyncio.run(
            service.change(
                context,
                zone,
                standard,
                treatment="controlled_risk",
                reason="Peligro controlado acordado en el comité de seguridad",
            )
        )
    assert authorizer.keys == [PermissionKey.CATALOG_READ, PermissionKey.CATALOG_MANAGE]
