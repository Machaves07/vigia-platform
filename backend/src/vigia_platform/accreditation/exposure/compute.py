"""Cálculo puro del indicador de exposición de una zona y un mes (TASK-322, A-153 y A-154;
BR-LAZ-17 y 118 a 122; PR-LAZ-36 a 38).

Módulo **puro**: sin FastAPI, sin SQLAlchemy, sin E/S y sin hora del sistema. ``service`` le pasa
lo que leyó (episodios de la proyección con su intervalo en zona, línea de tiempo de cobertura de
U-02, historia de la compuerta de uso de U-03 y la marca unipersonal del catálogo) y guarda lo que
devuelve.

**Un pliegue de la serie única** (A-154; R-EXP-6): el indicador no suma por su cuenta. Arma la
serie por minuto de la zona (``loop.domain.zone_exposure``) y la pliega. Ahí están la política de
qué suma (``coexistence`` y ``dwell`` con ``tier_1``; R-EXP-3), los instantes contados (lo
``observable`` del periodo, menos la compuerta de uso revocada y lo anterior a ``counts_from``;
R-EXP-5) y el dueño de cada instante (R-EXP-4). Cada episodio entra con su **tiempo en zona**
``[started_at, last_seen_at)`` (``loop.domain.time_in_zone``, A-153); la duración de la condición
queda como dato informativo del caso y no entra en la cifra.

Las cifras son las de A-153, sin cambios:

- **confirmados** (última clasificación ``confirmed``): la unión de sus intervalos en lo contado;
- **pendientes** (sin ninguna clasificación): aparte y sin lo ya confirmado; nunca se suman a los
  confirmados (BR-LAZ-119);
- la operación autorizada y la falsa alarma no cuentan.

Y una cifra **informativa** nueva, ``controlled_ms`` (D3): lo del riesgo controlado que no está ni
confirmado ni pendiente. No se guarda: la fila de ``accreditation.exposure_indicator`` no tiene
columna para ella (pendiente de la entrega E4).

**Estado** (BR-LAZ-120): sin señal dura declarada, ``not_computable`` y ninguna cifra (nunca cero,
BR-LAZ-115); con la cobertura observable del periodo bajo ``exposure_coverage_threshold_percent``,
``partial`` (la comparación es entera: ``observable·100 < umbral·periodo``); si no, ``computed``.
El periodo es el mes **entero**: lo que aún no transcurrió es tiempo no observado, así que el mes
en curso es ``partial`` hasta que su cobertura alcance el umbral (nunca un valor parcial presentado
como completo).

**Distribución horaria** (BR-LAZ-122, PAT-LAZ-MAN-05; D6, ``exposure-v3``): los milisegundos
confirmados de la serie por el cubo del reloj de la planta **en que pasaron**, no por la hora en
que empezó el episodio: un rato que cruza de hora se reparte entre las dos. Los cubos suman
exactamente los confirmados. Cubos de 60 minutos, contados desde la medianoche local; en una zona
unipersonal, del ancho **exacto** de su ventana de agregación (15 a 480) y en la **cuadrícula
única** (``GRID_ORIGIN``, ``exposure-v4``, A-154 E4, R-EXP-9): las mismas ventanas de
``occurred_at_bucket`` con que la lista y el detalle presentan el caso, cada una con el minuto del
día de la planta en que empieza (``zone_exposure.window_of_day``). Ningún cubo lleva nombre: solo
su minuto de inicio y su ancho, nunca un turno, un equipo ni un grupo.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from zoneinfo import ZoneInfo

from vigia_platform.loop.domain.enums import ExposureStatus
from vigia_platform.loop.domain.zone_exposure import (
    MINUTES_PER_DAY,
    Span,
    ZoneEpisode,
    counted_instants,
    exposure_series,
    hour_of_day,
    measure_ms,
    state_of,
    to_ms,
    totals,
    window_of_day,
)

__all__ = [
    "DEFAULT_BUCKET_MINUTES",
    "MINUTES_PER_DAY",
    "EpisodeInput",
    "ExposureFigures",
    "HourlyBucket",
    "Span",
    "bucket_width",
    "compute_exposure",
    "to_ms",
]

DEFAULT_BUCKET_MINUTES: Final = 60
"""Cubo de una zona que no es unipersonal: una hora."""

_MINUTE_MS: Final = 60_000


@dataclass(frozen=True, slots=True, kw_only=True)
class EpisodeInput:
    """Un episodio de la proyección con su intervalo en zona y la última clasificación de su
    hallazgo."""

    episode_id: uuid.UUID
    family: str
    tier: str
    started_at: datetime
    ended_at: datetime
    last_seen_at: datetime
    """Fin del intervalo en zona (``loop.domain.time_in_zone``): la última detección."""
    classification_outcome: str | None
    """``None``: sin clasificar todavía (pendiente)."""
    condition_duration_ms: int = 0
    """Informativo (A-153): no entra en la cifra."""

    def __post_init__(self) -> None:
        if not to_ms(self.started_at) <= to_ms(self.last_seen_at) <= to_ms(self.ended_at):
            raise ValueError("la última detección cae fuera del episodio")

    def zone_episode(self) -> ZoneEpisode:
        """El episodio como lo lee la serie: su estado y su intervalo en zona."""
        return ZoneEpisode(
            episode_id=self.episode_id,
            family=self.family,
            tier=self.tier,
            state=state_of(self.classification_outcome),
            entered_at=self.started_at,
            last_seen_at=self.last_seen_at,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class HourlyBucket:
    """Un cubo de la distribución horaria: su inicio (minuto del día local) y su ancho."""

    start_minute: int
    width_minutes: int
    confirmed_ms: int

    @property
    def confirmed_minutes(self) -> float:
        return self.confirmed_ms / _MINUTE_MS


@dataclass(frozen=True, slots=True, kw_only=True)
class ExposureFigures:
    """Las cifras, el estado y la distribución horaria de una zona y un periodo."""

    status: ExposureStatus
    period_ms: int
    threshold_percent: int
    confirmed_ms: int | None
    pending_ms: int | None
    observable_ms: int | None
    hourly: tuple[HourlyBucket, ...]
    controlled_ms: int | None = None
    """Informativo (D3): el riesgo controlado que no está confirmado ni pendiente. No se guarda."""

    @property
    def confirmed_minutes(self) -> float | None:
        return None if self.confirmed_ms is None else self.confirmed_ms / _MINUTE_MS

    @property
    def pending_classification_minutes(self) -> float | None:
        return None if self.pending_ms is None else self.pending_ms / _MINUTE_MS

    @property
    def observable_coverage_percent(self) -> float | None:
        if self.observable_ms is None:
            return None
        return self.observable_ms * 100 / self.period_ms


def bucket_width(*, single_occupancy: bool, window_minutes: int) -> int:
    """Ancho de los cubos: la ventana de agregación en una zona unipersonal; si no, una hora."""
    return window_minutes if single_occupancy else DEFAULT_BUCKET_MINUTES


def compute_exposure(
    *,
    period: Span,
    episodes: Iterable[EpisodeInput],
    observable: Iterable[Span],
    revoked: Iterable[Span],
    hard_signal: bool,
    threshold_percent: int,
    timezone: ZoneInfo,
    single_occupancy: bool,
    window_minutes: int,
    counts_from: datetime | None = None,
) -> ExposureFigures:
    """El indicador de ``period``: ``not_computable`` sin señal dura, ``partial`` bajo el umbral.
    ``counts_from``: el instante desde el que cuenta la zona (A-152), si el periodo lo alcanza."""
    if type(threshold_percent) is not int or not 0 <= threshold_percent <= 100:
        raise ValueError("el umbral de cobertura es un entero de 0 a 100")
    period_ms = to_ms(period.end) - to_ms(period.start)
    if period_ms <= 0:
        raise ValueError("el periodo no puede estar vacío")
    if not hard_signal:
        return ExposureFigures(
            status=ExposureStatus.NOT_COMPUTABLE,
            period_ms=period_ms,
            threshold_percent=threshold_percent,
            confirmed_ms=None,
            pending_ms=None,
            observable_ms=None,
            hourly=(),
        )
    observable = tuple(observable)
    counted = counted_instants(observable, revoked, period, counts_from=counts_from)
    # Lo observable desde ``counts_from`` (D8): el porcentaje es sobre lo que cuenta. Como el corte
    # es siempre una medianoche de día 1, en un mes no aparta nada; en un periodo que lo cruza, sí.
    observable_ms = measure_ms(counted_instants(observable, (), period, counts_from=counts_from))
    series = exposure_series((episode.zone_episode() for episode in episodes), counted, period)
    figures = totals(series)
    width = bucket_width(single_occupancy=single_occupancy, window_minutes=window_minutes)
    partial = observable_ms * 100 < threshold_percent * period_ms
    return ExposureFigures(
        status=ExposureStatus.PARTIAL if partial else ExposureStatus.COMPUTED,
        period_ms=period_ms,
        threshold_percent=threshold_percent,
        confirmed_ms=figures.confirmed_ms,
        pending_ms=figures.pending_ms,
        observable_ms=observable_ms,
        hourly=tuple(
            HourlyBucket(start_minute=start, width_minutes=width, confirmed_ms=amount)
            for start, amount in window_of_day(series, timezone, width, period)
        )
        if single_occupancy
        else tuple(
            HourlyBucket(start_minute=index * width, width_minutes=width, confirmed_ms=amount)
            for index, amount in enumerate(hour_of_day(series, timezone, width))
        ),
        controlled_ms=figures.controlled_ms,
    )
