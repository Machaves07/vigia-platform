"""TASK-621: dos secuencias de 21 fotos (A-128 fase 2) en el mismo minuto y del mismo nodo no
chocan con el límite de ``POST episode-photos`` (120 por minuto con ráfaga 30, NFR-GOB-33).

El nodo encola cada secuencia entera al cerrar el tramo y su espaciador la envía seguida: una
secuencia de 21 cabe en la ráfaga de 30, y la siguiente, aunque llegue en el mismo minuto, encuentra
las fichas repuestas a 2 por segundo. Solo una avalancha de más de 30 seguidas se limita
(``rate_limited`` es reintentable: el nodo no pierde la foto). Reloj simulado; sin red ni base.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import pytest

from vigia_platform.node_api.limits import NODE_BUDGETS, NodeRateLimits
from vigia_platform.node_api.rejections import NodeRejection
from vigia_platform.shared.api.declarations import NodeRoute
from vigia_platform.shared.clock import SimulatedClock
from vigia_platform.shared.ratelimit import RateLimiter

_START = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.UTC)
_SEQUENCE = 21


def _admitted(limits: NodeRateLimits, node_id: uuid.UUID, count: int) -> int:
    admitted = 0
    for _ in range(count):
        try:
            asyncio.run(limits.admit(NodeRoute.EPISODE_PHOTO, node_id=node_id, address="10.0.0.9"))
        except NodeRejection:
            continue
        admitted += 1
    return admitted


@pytest.mark.parametrize("gap_seconds", [6, 15, 30])
def test_two_sequences_of_21_in_the_same_minute_are_never_rate_limited(gap_seconds: int) -> None:
    clock = SimulatedClock(_START)
    limits = NodeRateLimits(RateLimiter(clock))
    node_id = uuid.uuid4()
    assert _admitted(limits, node_id, _SEQUENCE) == _SEQUENCE
    clock.sleep(gap_seconds)
    assert _admitted(limits, node_id, _SEQUENCE) == _SEQUENCE


def test_the_budget_of_the_route_is_the_one_of_the_contract_note() -> None:
    budget = NODE_BUDGETS[NodeRoute.EPISODE_PHOTO].budget
    assert (budget.limit, budget.window_seconds, budget.burst) == (120, 60, 30)
    # Una secuencia entera cabe en la ráfaga; dos seguidas sin pausa, no (la ráfaga existe).
    clock = SimulatedClock(_START)
    limits = NodeRateLimits(RateLimiter(clock))
    assert _admitted(limits, uuid.uuid4(), 2 * _SEQUENCE) == 30
