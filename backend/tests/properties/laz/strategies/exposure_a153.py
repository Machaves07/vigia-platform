"""La regla de A-153 tal como estaba en ``main`` (00d9640) antes de la serie única (A-154, E2).

Copia **congelada** del cálculo por intervalos de ``accreditation/exposure/compute.py``: la unión de
los confirmados y, aparte, la de los pendientes sin lo confirmado, recortadas a los instantes
contados (observable ∩ periodo, menos lo revocado). Sirve de oráculo independiente para probar que
la serie por minuto da **exactamente** los mismos totales de confirmados y pendientes que antes
(``p_serie_igual_al_indicador``): A-154 cambia de dónde salen las cifras, no cuánto valen. No se
toca al cambiar el código de producción.

Solo datos generados.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

__all__ = ["A153Totals", "a153_totals"]

_ORIGIN: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MS: Final = timedelta(milliseconds=1)
_COUNTED_FAMILIES: Final = frozenset({"coexistence", "dwell"})


@dataclass(frozen=True)
class A153Totals:
    confirmed_ms: int
    pending_ms: int
    contributions: tuple[tuple[uuid.UUID, int], ...]
    """Lo que aporta cada confirmado a la unión (el que empezó primero se queda lo compartido)."""


def _ms(moment: datetime) -> int:
    return (moment.astimezone(UTC) - _ORIGIN) // _MS


def _normalized(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(span for span in spans if span[1] > span[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _subtract(
    base: Sequence[tuple[int, int]], removed: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for start, end in base:
        cursor = start
        for cut_start, cut_end in removed:
            if cut_end <= cursor or cut_start >= end:
                continue
            if cut_start > cursor:
                result.append((cursor, cut_start))
            cursor = max(cursor, cut_end)
        if cursor < end:
            result.append((cursor, end))
    return result


def _intersect(
    first: Sequence[tuple[int, int]], second: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    i = j = 0
    while i < len(first) and j < len(second):
        low = max(first[i][0], second[j][0])
        high = min(first[i][1], second[j][1])
        if low < high:
            result.append((low, high))
        if first[i][1] < second[j][1]:
            i += 1
        else:
            j += 1
    return result


def _measure(spans: Iterable[tuple[int, int]]) -> int:
    return sum(end - start for start, end in spans)


def _overlap(low: int, high: int, counted: Sequence[tuple[int, int]]) -> int:
    return sum(
        max(0, min(high, end) - max(low, start))
        for start, end in counted
        if start < high and end > low
    )


def a153_totals(
    *,
    period: tuple[datetime, datetime],
    episodes: Iterable[tuple[uuid.UUID, str, str, str | None, datetime, datetime]],
    observable: Iterable[tuple[datetime, datetime]],
    revoked: Iterable[tuple[datetime, datetime]],
) -> A153Totals:
    """Confirmados y pendientes de A-153. ``episodes``: ``(episode_id, familia, tier, última
    clasificación, entrada, última detección)``."""
    low, high = _ms(period[0]), _ms(period[1])
    clipped = ((max(low, _ms(start)), min(high, _ms(end))) for start, end in observable)
    counted = _subtract(_normalized(clipped), _normalized((_ms(a), _ms(b)) for a, b in revoked))
    confirmed: list[tuple[int, int, uuid.UUID]] = []
    pending: list[tuple[int, int]] = []
    for episode_id, family, tier, outcome, entered, last_seen in episodes:
        if family not in _COUNTED_FAMILIES or tier != "tier_1":
            continue
        if outcome == "confirmed":
            confirmed.append((_ms(entered), _ms(last_seen), episode_id))
        elif outcome is None:
            pending.append((_ms(entered), _ms(last_seen)))
    contributions: list[tuple[uuid.UUID, int]] = []
    covered_until: int | None = None
    for start, end, episode_id in sorted(confirmed, key=lambda e: (e[0], e[2])):
        own = start if covered_until is None else max(start, covered_until)
        contributions.append((episode_id, _overlap(own, end, counted) if end > own else 0))
        covered_until = end if covered_until is None else max(covered_until, end)
    confirmed_union = _normalized((start, end) for start, end, _ in confirmed)
    pending_union = _normalized(pending)
    pending_ms = _measure(_intersect(pending_union, counted)) - _measure(
        _intersect(_intersect(pending_union, confirmed_union), counted)
    )
    return A153Totals(
        confirmed_ms=sum(amount for _, amount in contributions),
        pending_ms=pending_ms,
        contributions=tuple(contributions),
    )
