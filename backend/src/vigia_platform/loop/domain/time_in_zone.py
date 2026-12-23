"""Tiempo en zona de un episodio (A-153; BR-LAZ-118): desde la primera hasta la última detección.

El nodo cierra un episodio cuando la persona lleva ``episode.grouping_window_ms`` (la **espera de
cierre** del catálogo de la zona) sin aparecer: ``ended_at`` incluye esa espera. La exposición del
episodio no la incluye, así que su intervalo en zona es ``[started_at, última detección)``, con la
última detección en ``ended_at - espera``. La espera es la del catálogo de la zona **vigente en
``ended_at``** (el nodo la compara con el catálogo del ciclo en que cierra), nunca un número fijo:
cambia con cada versión publicada del catálogo.

**Cierres sin espera** (``time_in_zone``):

- el último tramo del episodio sigue (``continues_open``: se cortó por el máximo de duración del
  tramo con la persona aún dentro): el intervalo llega hasta ``ended_at``. La espera se resta una
  sola vez, al cierre real del último tramo (la proyección ya junta los tramos en un episodio);
- la zona dejó de ser observable **justo al cierre** (``closes_unobservable``): el nodo cierra al
  perder la cobertura, sin esperar, y la última detección queda entre el último ciclo observado y
  ``ended_at``. No se resta y la cifra es **aproximada**;
- sin espera conocida (ninguna versión del catálogo regía en ``ended_at``), o con una espera más
  larga que el episodio (una versión distinta de la que tenía el nodo, en un cambio de catálogo):
  no se resta y la cifra es aproximada.

Si no se sabe si la zona era observable al cierre (``unobservable_at_close=None``: la cobertura no
respondió), se resta la espera, que es el caso normal, y la cifra se marca aproximada.

**Tolerancia** (``CLOSE_TOLERANCE``, 1 s): la línea observable «termina en el cierre» si su fin
cae a 1 s o menos de ``ended_at``. El nodo cierra el episodio y pasa a no observable en el mismo
ciclo (una fracción de segundo), y las dos marcas salen del reloj del nodo; 1 s cubre el ciclo y el
redondeo al milisegundo y es menor que la espera más corta que admite el catálogo
(``grouping_window_ms ≥ 1000``).

Los huecos dentro del episodio (persona tapada o que sale y vuelve antes de la espera) cuentan.

Módulo **puro**: sin base, sin reloj y sin marco. Lo usan el indicador de exposición
(``accreditation.exposure``) y el detalle del hallazgo (``loop.application.detail``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

__all__ = [
    "CLOSE_TOLERANCE",
    "TimeInZone",
    "closes_unobservable",
    "observable_ends",
    "time_in_zone",
]

CLOSE_TOLERANCE: Final = timedelta(seconds=1)
"""Distancia máxima entre ``ended_at`` y el fin de la línea observable para tomar el cierre como
causado por la pérdida de cobertura."""

_MS: Final = timedelta(milliseconds=1)


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeInZone:
    """El intervalo en zona ``[entered_at, last_seen_at)`` de un episodio."""

    entered_at: datetime
    last_seen_at: datetime
    approximate: bool
    """No se pudo restar la espera de cierre con seguridad (ver el módulo)."""

    @property
    def time_in_zone_ms(self) -> int:
        return (self.last_seen_at - self.entered_at) // _MS


def time_in_zone(
    *,
    started_at: datetime,
    ended_at: datetime,
    closing_wait_ms: int | None,
    continues_open: bool,
    unobservable_at_close: bool | None,
) -> TimeInZone:
    """El tiempo en zona del episodio ``[started_at, ended_at)`` (A-153).

    ``closing_wait_ms``: ``episode.grouping_window_ms`` del catálogo vigente en ``ended_at``
    (``None`` si no rige ninguno). ``unobservable_at_close``: ``closes_unobservable`` sobre la
    línea de cobertura, o ``None`` si no se pudo leer."""
    if started_at.utcoffset() is None or ended_at.utcoffset() is None:
        raise ValueError("marca sin zona horaria")
    if ended_at < started_at:
        raise ValueError("el episodio termina antes de empezar")
    whole = TimeInZone(entered_at=started_at, last_seen_at=ended_at, approximate=True)
    if continues_open:
        return TimeInZone(entered_at=started_at, last_seen_at=ended_at, approximate=False)
    if unobservable_at_close is True or closing_wait_ms is None or closing_wait_ms < 0:
        return whole
    last_seen = ended_at - closing_wait_ms * _MS
    if last_seen < started_at:
        return whole
    return TimeInZone(
        entered_at=started_at,
        last_seen_at=last_seen,
        approximate=unobservable_at_close is None,
    )


def observable_ends(
    observable: Iterable[tuple[datetime, datetime]], *, cut: datetime
) -> tuple[datetime, ...]:
    """Los instantes en que termina la línea observable (con sus tramos fusionados), sin los que
    caen en ``cut`` o después: ``cut`` es el fin de lo leído (el del periodo, o ahora), un borde de
    la lectura y no una pérdida de cobertura."""
    ends: list[datetime] = []
    last_end: datetime | None = None
    for start, end in sorted(span for span in observable if span[1] > span[0]):
        if last_end is not None and start <= last_end:
            last_end = max(last_end, end)
            continue
        if last_end is not None:
            ends.append(last_end)
        last_end = end
    if last_end is not None:
        ends.append(last_end)
    return tuple(end for end in ends if end < cut)


def closes_unobservable(
    ended_at: datetime,
    ends: Iterable[datetime],
    *,
    tolerance: timedelta = CLOSE_TOLERANCE,
) -> bool:
    """¿La línea observable termina a ``tolerance`` o menos de ``ended_at``?"""
    return any(abs(end - ended_at) <= tolerance for end in ends)
