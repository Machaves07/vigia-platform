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
- la zona dejó de ser observable **durante la espera o justo al cierre** (``closes_unobservable``):
  un cierre normal exige que la zona siga observable toda la espera. El nodo cierra al perder la
  cobertura (``not_observable`` en su capa) o al salir de productivo, que la plataforma ve como
  ``zone_not_active`` desde la hora de la compuerta, y el nodo lo aplica después, con su latido.
  Ahí no se resta y la cifra es **aproximada**;
- sin espera conocida (ninguna versión del catálogo regía en ``ended_at``), o con una espera más
  larga que el episodio (una versión distinta de la que tenía el nodo, en un cambio de catálogo):
  no se resta y la cifra es aproximada.

Si no se sabe si la zona era observable al cierre (``unobservable_at_close=None``: la cobertura no
respondió), se resta la espera, que es el caso normal, y la cifra se marca aproximada.

**Pérdida de cobertura** (``coverage_losses``): el fin de un tramo observable seguido de un tramo
que el nodo ve, ya sea ``not_observable`` de la capa del nodo o ``zone_not_active``. ``degraded``
no lo es: el nodo sigue observando y no cierra. Tampoco lo son la falta de comunicación (el nodo
sigue y cierra con su espera), lo que nunca se informó, el periodo aún sin transcurrir ni el fin de
lo leído.

**Ventana** (``closes_unobservable``): ``[ended_at - espera, ended_at + CLOSE_TOLERANCE]``. Una
pérdida antes de la ventana no cambia la cifra: la última detección ya cae después de ella y el
indicador solo cuenta lo observable. La tolerancia de 1 s cubre el ciclo del nodo y el redondeo al
milisegundo de un cierre por pérdida de cobertura, que el nodo hace en el mismo ciclo. Sin espera
conocida, la ventana es ``ended_at ± CLOSE_TOLERANCE``.

Los huecos dentro del episodio (persona tapada o que sale y vuelve antes de la espera) cuentan.

Módulo **puro**: sin base, sin reloj y sin marco. Lo usan el indicador de exposición
(``accreditation.exposure``) y el detalle del hallazgo (``loop.application.detail``).
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

__all__ = [
    "CLOSE_TOLERANCE",
    "CoverageSpan",
    "TimeInZone",
    "closes_unobservable",
    "coverage_losses",
    "time_in_zone",
]

CLOSE_TOLERANCE: Final = timedelta(seconds=1)
"""Margen después de ``ended_at`` (y antes, sin espera conocida) para tomar el cierre como causado
por la pérdida de cobertura."""

_MS: Final = timedelta(milliseconds=1)
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_OBSERVABLE: Final = "observable"
_NOT_OBSERVABLE: Final = "not_observable"
_NODE_LAYER: Final = "node_report"
_ZONE_NOT_ACTIVE: Final = "zone_not_active"


class CoverageSpan(Protocol):
    """Lo que se lee de un tramo de la línea de tiempo de U-02 (``CoverageInterval``)."""

    @property
    def starts_at(self) -> datetime: ...

    @property
    def ends_at(self) -> datetime: ...

    @property
    def state(self) -> str: ...

    @property
    def layer(self) -> str: ...

    @property
    def causes(self) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeInZone:
    """El intervalo en zona ``[entered_at, last_seen_at)`` de un episodio."""

    entered_at: datetime
    last_seen_at: datetime
    approximate: bool
    """No se pudo restar la espera de cierre con seguridad (ver el módulo)."""

    @property
    def time_in_zone_ms(self) -> int:
        """En la rejilla del milisegundo, la misma de la serie (``zone_exposure.to_ms``): la última
        detección y la entrada se truncan cada una a su milisegundo. Así lo que aporta el episodio
        a la serie nunca supera su tiempo en zona, también con marcas de submilisegundo (A-154)."""
        return (self.last_seen_at - _EPOCH) // _MS - (self.entered_at - _EPOCH) // _MS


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


def _is_loss(span: CoverageSpan) -> bool:
    """Un tramo que el nodo ve como pérdida de la zona: no observable en su capa, o zona no
    activa (fuera de productivo)."""
    if span.layer == _NODE_LAYER:
        return span.state == _NOT_OBSERVABLE
    return _ZONE_NOT_ACTIVE in span.causes


def coverage_losses(intervals: Iterable[CoverageSpan]) -> tuple[datetime, ...]:
    """Los instantes, en orden, en que la línea observable termina por una pérdida que el nodo
    ve: el fin de cada tramo observable (con los contiguos fusionados) seguido sin hueco de un
    tramo de pérdida (``_is_loss``)."""
    losses: list[datetime] = []
    run_end: datetime | None = None
    for span in sorted(
        (span for span in intervals if span.ends_at > span.starts_at), key=lambda s: s.starts_at
    ):
        if span.state == _OBSERVABLE:
            if run_end is not None and span.starts_at <= run_end:
                run_end = max(run_end, span.ends_at)
            else:
                run_end = span.ends_at
            continue
        if run_end is not None and span.starts_at == run_end and _is_loss(span):
            losses.append(run_end)
        run_end = None
    return tuple(losses)


def closes_unobservable(
    ended_at: datetime,
    losses: Sequence[datetime],
    *,
    closing_wait_ms: int | None,
    tolerance: timedelta = CLOSE_TOLERANCE,
) -> bool:
    """¿Hay una pérdida de cobertura (``coverage_losses``, en orden) en ``[ended_at - espera,
    ended_at + tolerance]``? Sin espera conocida, en ``ended_at ± tolerance``."""
    wait = tolerance if closing_wait_ms is None else max(closing_wait_ms * _MS, tolerance)
    index = bisect_left(losses, ended_at - wait)
    return index < len(losses) and losses[index] <= ended_at + tolerance
