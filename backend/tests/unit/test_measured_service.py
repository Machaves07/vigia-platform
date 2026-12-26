"""La marca unipersonal de la exposición medida, con fallo cerrado (A-139; PAT-LAZ-MAN-05)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Final

import pytest

from tests.factories import make_context
from vigia_platform.accreditation.measured.service import MeasuredExposure
from vigia_platform.catalog.domain.ports import MAX_SINGLE_OCCUPANCY_ZONES, PortLimitExceeded
from vigia_platform.identity.authz.authorize import ResourceNotFound

SINGLE: Final = uuid.UUID(int=1)
SHARED: Final = uuid.UUID(int=2)
UNREADABLE: Final = uuid.UUID(int=3)


class _Catalog:
    """Una zona que no se puede leer hace fallar la consulta entera, como el puerto real."""

    def __init__(self) -> None:
        self.calls: list[int] = []

    async def single_occupancy_many(
        self, context: Any, zone_ids: Sequence[uuid.UUID], at: datetime | None = None
    ) -> tuple[Any, ...]:
        self.calls.append(len(zone_ids))
        if len(zone_ids) > MAX_SINGLE_OCCUPANCY_ZONES:
            raise PortLimitExceeded("single_occupancy_many", "50 zonas")
        if UNREADABLE in zone_ids:
            raise ResourceNotFound()
        return tuple(
            SimpleNamespace(
                zone_id=zone, single_occupancy=zone == SINGLE, aggregation_window_minutes=45
            )
            for zone in zone_ids
        )


def _windows(catalog: _Catalog, zones: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    service = MeasuredExposure(
        database=None,  # type: ignore[arg-type]
        authorizer=None,  # type: ignore[arg-type]
        catalog=catalog,  # type: ignore[arg-type]
        exposure=None,  # type: ignore[arg-type]
        clock=SimpleNamespace(now=lambda: datetime(2026, 3, 10, tzinfo=UTC)),  # type: ignore[arg-type]
        pool=None,  # type: ignore[arg-type]
    )
    return asyncio.run(service._windows(make_context(), zones))


def test_a_zone_whose_mark_cannot_be_read_counts_as_single_occupancy() -> None:
    """``m_marca_ilegible_abierta``: agregar de más es reversible, exponer de menos no. Las demás
    zonas de la misma consulta no cambian."""
    assert _windows(_Catalog(), [SINGLE, SHARED, UNREADABLE]) == {SINGLE: 45, UNREADABLE: 60}


@pytest.mark.parametrize("count", [50, 51, 120])
def test_the_marks_are_read_in_batches_the_port_admits(count: int) -> None:
    catalog = _Catalog()
    zones = [uuid.UUID(int=1_000 + index) for index in range(count)]
    assert _windows(catalog, zones) == {}
    assert sum(catalog.calls) == count
    assert max(catalog.calls) <= 50
