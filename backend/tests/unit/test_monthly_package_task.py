"""``monthly_package``: desde cuándo se genera y qué hace un mes que falla (O-94).

Cada regla tiene su ejemplo y la mutación con nombre que la pone en rojo (``m_…``). Las fechas
esperadas van escritas. Sin E/S: la configuración, el repositorio y el compositor son dobles.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from tests.writer_support import unit_context
from vigia_platform.accreditation.monthly.repository import ZoneRef
from vigia_platform.accreditation.monthly.task import MonthlyPackageTask, _due_periods
from vigia_platform.shared.clock import SimulatedClock
from vigia_platform.shared.context import ActorKind, ActorUnit

BOGOTA = "America/Bogota"
ZONE = ZoneRef(
    organization_id=uuid.UUID(int=1), plant_id=uuid.UUID(int=2), zone_id=uuid.UUID(int=3)
)


def test_m_desde_la_operacion_no_month_before_the_zone_operates() -> None:
    """Sin ``first_period`` volverían los 36 meses hacia atrás, desde diciembre de 2023."""
    due = _due_periods(date(2027, 1, 1), 1, frozenset(), 36, first_period="2026-11")
    assert due == ["2026-11", "2026-12"]
    assert _due_periods(date(2027, 1, 1), 1, frozenset(), 36)[0] == "2024-01"


def test_m_diciembre_en_enero_december_2026_is_due_on_january_first() -> None:
    """Con ``monthly_package_generation_day = 1``, diciembre vence el 01-01-2027, no antes."""
    assert _due_periods(date(2026, 12, 31), 1, frozenset(), 36, first_period="2026-12") == []
    assert _due_periods(date(2027, 1, 1), 1, frozenset(), 36, first_period="2026-12") == ["2026-12"]


def test_m_dia_de_generacion_a_later_day_waits_for_it() -> None:
    due = _due_periods(date(2027, 1, 4), 5, frozenset(), 36, first_period="2026-11")
    assert due == ["2026-11"]
    assert _due_periods(date(2027, 1, 5), 5, frozenset(), 36, first_period="2026-11") == [
        "2026-11",
        "2026-12",
    ]


def test_the_month_of_the_activation_counts_even_if_it_started_late() -> None:
    """La zona que empezó a operar el 11 de noviembre tiene su paquete de noviembre."""
    due = _due_periods(date(2026, 12, 16), 1, frozenset({"2026-12"}), 36, first_period="2026-11")
    assert due == ["2026-11"]


# --- la tarea, con dobles ------------------------------------------------------------------------


@dataclass
class _Config:
    timezone: str = BOGOTA

    def value(self, name: str) -> int:
        return {
            "monthly_package_generation_day": 1,
            "sample_percent": 10,
            "sample_min": 1,
            "sample_max": 5,
        }[name]


@dataclass
class _Configs:
    async def current(self, transaction: Any, plant_id: uuid.UUID) -> _Config:
        return _Config()


@dataclass
class _Repository:
    since: datetime | None
    sealed: frozenset[str] = frozenset()

    async def zones_of_organization(self, transaction: Any) -> list[ZoneRef]:
        return [ZONE]

    async def operating_since(self, transaction: Any, zone_id: uuid.UUID) -> datetime | None:
        return self.since

    async def sealed_periods(self, transaction: Any, zone_id: uuid.UUID) -> frozenset[str]:
        return self.sealed


@dataclass
class _Composer:
    failing: frozenset[str] = frozenset()
    composed: list[str] = field(default_factory=list)

    async def compose_and_seal(
        self, context: Any, zone: ZoneRef, period: str, *args: Any, **more: Any
    ) -> None:
        self.composed.append(period)
        if period in self.failing:
            raise RuntimeError("fallo sintético")


@dataclass
class _Transaction:
    context: Any = field(
        default_factory=lambda: unit_context(
            ZONE.organization_id, ActorUnit.U04, kind=ActorKind.SYSTEM
        )
    )


def _run(repository: _Repository, composer: _Composer, now: datetime) -> None:
    task = MonthlyPackageTask(
        config=_Configs(),  # type: ignore[arg-type]
        repository=repository,  # type: ignore[arg-type]
        composer=composer,  # type: ignore[arg-type]
        clock=SimulatedClock(now),
    )
    asyncio.run(task.run(_Transaction()))  # type: ignore[arg-type]


_NEW_YEAR = datetime(2027, 1, 1, 14, tzinfo=UTC)


def test_m_sella_fuera_de_orden_the_next_month_waits_for_the_failed_one() -> None:
    """Si noviembre falla, diciembre no se compone en ese ciclo: tomaría sus compromisos de un
    noviembre sin sellar (BR-LAZ-102, PAT-LAZ-RES-05). Al día siguiente van los dos, en orden."""
    since = datetime(2026, 11, 11, 17, tzinfo=UTC)
    composer = _Composer(failing=frozenset({"2026-11"}))
    _run(_Repository(since=since), composer, _NEW_YEAR)
    assert composer.composed == ["2026-11"]
    again = _Composer()
    _run(_Repository(since=since), again, _NEW_YEAR)
    assert again.composed == ["2026-11", "2026-12"]


def test_m_zona_sin_activar_a_zone_never_approved_composes_nothing() -> None:
    composer = _Composer()
    _run(_Repository(since=None), composer, _NEW_YEAR)
    assert composer.composed == []


def test_m_hora_local_the_first_month_is_the_local_one() -> None:
    """La aprobación del 01-12 a las 03:00 UTC es aún el 30-11 en Bogotá: noviembre cuenta."""
    composer = _Composer()
    _run(_Repository(since=datetime(2026, 12, 1, 3, tzinfo=UTC)), composer, _NEW_YEAR)
    assert composer.composed == ["2026-11", "2026-12"]
