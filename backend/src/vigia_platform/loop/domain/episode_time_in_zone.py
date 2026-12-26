"""El tiempo en zona de cada episodio y lo que aporta a la serie única (A-154, E4; R-EXP-2, 3, 8
y 13; BR-LAZ-118).

Lo guarda ``loop.episode_time_in_zone`` (``laz_0057``), una fila por episodio, y lo leen las listas
del lazo, el historial y el detalle: **todos dan la misma cifra** porque salen de esta función y de
esa fila. Módulo **puro**: sin base, sin reloj y sin marco.

**Las cifras de un episodio** (``episode_figures``):

- ``time_in_zone_ms``: su **tiempo en zona** (A-153, ``loop.domain.time_in_zone``), de la primera
  a la última detección, sin la espera de cierre. Lo que muestra cada observación (R-EXP-8, D7);
- ``own_counted_ms``: ese intervalo dentro de los instantes contados de su zona (R-EXP-5: lo
  observable, sin la compuerta revocada ni lo anterior a ``counts_from``), sin quitarle lo que
  comparte con otros (``zone_exposure.own_counted_ms``). ``time_in_zone_ms - own_counted_ms`` es lo
  que quedó «sin cobertura»;
- ``counted_ms``: lo que **aporta** a la serie como confirmado o por revisar (R-EXP-4 y 6:
  ``zone_exposure.by_episode`` sobre la serie del indicador mensual, mes a mes). Es lo único que
  suma. ``own_counted_ms - counted_ms`` es lo «compartido con otra observación»;
- ``controlled_ms``: lo que aporta como **riesgo controlado** (D3). Se muestra aparte y **nunca**
  entra en ``counted_ms``.

**Si suma** (``CountedStatus``, por este orden): sin señal dura en **ningún** mes que toca, «no
calculable» y ninguna cifra de serie (``None``, nunca 0: D11). Un episodio a caballo de un mes con
señal dura y otro sin ella (M6, A-154 E7) aporta lo de su parte calculable, que es lo que tiene el
indicador mensual de ese mes; la parte sin señal dura queda en ``uncovered`` («sin cobertura»): no
es un instante contado. Del ensayo (A-152), no suma; de una
familia o un tier que no suman (R-EXP-3, D5), no suma; riesgo controlado, aparte; confirmado o por
revisar, suma; falsa alarma y operación autorizada, no suman. Lo que no suma conserva su tiempo en
zona y su ``own_counted_ms``, con ``counted_ms`` y ``controlled_ms`` a 0.

**Una sola cifra para listas y detalle** (``listed_time_in_zone`` y ``detail_time_in_zone``):

- la fila guardada manda si se calculó con la regla vigente (``RULE_VERSION``) y con el mismo
  ``ended_at`` y el mismo ``continues_open`` que el episodio tiene hoy (el último tramo no cambió);
- si falta o quedó vieja, el tiempo en zona se calcula **al vuelo con la misma función pura**
  (``time_in_zone``). La lista no lee la cobertura fila a fila: no sabe si la zona se perdió al
  cierre (``unobservable_at_close=None``), así que resta la espera y marca la cifra aproximada. El
  detalle sí la lee. Las dos cifras solo pueden diferir, hasta que el trabajador escribe la fila,
  si la zona se perdió durante la espera de cierre;
- lo que aporta (``counted_ms``) solo se toma de la fila si además el estado es el mismo: un
  cambio de clasificación cambia lo que aporta él **y** lo que aportan sus vecinos. Mientras el
  trabajador no la rehace, se dice «por calcular» (``counted_status=None``), salvo lo que no suma,
  que es 0 sin calcular nada;
- en una zona unipersonal (BR-LAZ-06, R-EXP-9) las listas no dan ninguna cifra por observación,
  y el detalle tampoco (``detail_figure``, A-154 E7).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from vigia_platform.loop.domain.enums import CountedStatus
from vigia_platform.loop.domain.time_in_zone import TimeInZone, closes_unobservable, time_in_zone
from vigia_platform.loop.domain.zone_exposure import (
    RULE_VERSION,
    EpisodeState,
    MinuteSlice,
    Span,
    StateTotals,
    ZoneEpisode,
    by_episode,
    counts,
    own_counted_ms,
    to_ms,
)

__all__ = [
    "NO_FIGURE",
    "RULE_VERSION",
    "CountedStatus",
    "EpisodeFacts",
    "EpisodeFigures",
    "ListedTimeInZone",
    "MonthPart",
    "StoredFigures",
    "counted_status",
    "detail_figure",
    "detail_time_in_zone",
    "episode_figures",
    "in_zone_of",
    "listed_time_in_zone",
]


def counted_status(
    *, family: str, tier: str, state: EpisodeState, trial: bool, computable: bool
) -> CountedStatus:
    """Si suma, en el orden del módulo."""
    if not computable:
        return CountedStatus.NOT_COMPUTABLE
    if trial:
        return CountedStatus.TRIAL
    if not counts(family, tier):
        return CountedStatus.NOT_COUNTED_STANDARD
    if state is EpisodeState.CONTROLLED:
        return CountedStatus.CONTROLLED
    if state in (EpisodeState.CONFIRMED, EpisodeState.PENDING):
        return CountedStatus.COUNTS
    return CountedStatus.NOT_COUNTED_STATE


@dataclass(frozen=True, slots=True, kw_only=True)
class EpisodeFacts:
    """Un episodio de la proyección (de cualquier familia y estado) antes de fijar su intervalo."""

    episode_id: uuid.UUID
    family: str
    tier: str
    state: EpisodeState
    trial: bool
    started_at: datetime
    ended_at: datetime
    continues_open: bool
    closing_wait_ms: int | None


def in_zone_of(facts: EpisodeFacts, unobservable_at_close: bool | None) -> TimeInZone:
    """El intervalo en zona del episodio (A-153), con la misma función que el detalle y el
    indicador mensual."""
    return time_in_zone(
        started_at=facts.started_at,
        ended_at=facts.ended_at,
        closing_wait_ms=facts.closing_wait_ms,
        continues_open=facts.continues_open,
        unobservable_at_close=unobservable_at_close,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class MonthPart:
    """Lo que se lee de un mes de la zona para las cifras de sus episodios: el mismo cálculo que
    el indicador mensual (``ExposureService.month_inputs``)."""

    span: Span
    computable: bool
    """Con señal dura (si no, el mes es «no calculable»)."""
    counted: Sequence[tuple[int, int]]
    """Los instantes contados del mes, normalizados (``MonthInputs.counted``)."""
    series: Sequence[MinuteSlice]
    """La serie del mes (``MonthInputs.series``): de ella sale lo que aporta cada episodio."""
    losses: Sequence[datetime]
    """Las pérdidas de cobertura del mes (``MonthInputs.losses``), en orden."""

    def touches(self, low: int, high: int) -> bool:
        """¿Toca el mes el intervalo ``[low, high)`` (en ms)? Uno vacío, si su instante cae en
        él."""
        start, end = to_ms(self.span.start), to_ms(self.span.end)
        if high <= low:
            return start <= low < end
        return low < end and high > start


@dataclass(frozen=True, slots=True, kw_only=True)
class EpisodeFigures:
    """Las cifras de un episodio, como las guarda ``loop.episode_time_in_zone``."""

    episode_id: uuid.UUID
    state: EpisodeState
    trial: bool
    episode_ended_at: datetime
    continues_open: bool
    entered_at: datetime
    last_seen_at: datetime
    approximate: bool
    status: CountedStatus
    own_counted_ms: int | None
    counted_ms: int | None
    controlled_ms: int | None
    rule_version: str = RULE_VERSION

    @property
    def time_in_zone_ms(self) -> int:
        return to_ms(self.last_seen_at) - to_ms(self.entered_at)


def episode_figures(
    episodes: Iterable[EpisodeFacts], months: Sequence[MonthPart]
) -> tuple[EpisodeFigures, ...]:
    """Las cifras de cada episodio con los meses de su zona que toca, en el orden de entrada.

    ``months`` tiene que traer **todos** los meses que toca cada episodio: lo que aporta un
    episodio a caballo es la suma de lo que aporta en cada uno. Un episodio que no toca ninguno
    es un error (no se adivina su cifra)."""
    given: dict[uuid.UUID, StateTotals] = {}
    for month in months:
        if month.computable:
            for episode_id, amount in by_episode(month.series).items():
                given[episode_id] = given.get(episode_id, StateTotals()) + amount
    result: list[EpisodeFigures] = []
    for facts in episodes:
        low, high = to_ms(facts.started_at), to_ms(facts.ended_at)
        touched = [month for month in months if month.touches(low, high)]
        if not touched:
            raise ValueError("faltan los meses del episodio")
        # M6: con señal dura en alguno de sus meses, lo de esos meses está en el mensual y es lo
        # que aporta; solo sin ninguna es «no calculable» (D11).
        computable = any(month.computable for month in touched)
        losses = sorted({loss for month in touched for loss in month.losses})
        in_zone = in_zone_of(
            facts,
            closes_unobservable(facts.ended_at, losses, closing_wait_ms=facts.closing_wait_ms)
            if computable
            else None,
        )
        status = counted_status(
            family=facts.family,
            tier=facts.tier,
            state=facts.state,
            trial=facts.trial,
            computable=computable,
        )
        own = counted = controlled = None
        if computable:
            episode = ZoneEpisode(
                episode_id=facts.episode_id,
                family=facts.family,
                tier=facts.tier,
                state=facts.state,
                entered_at=in_zone.entered_at,
                last_seen_at=in_zone.last_seen_at,
            )
            own = sum(
                own_counted_ms(episode, month.counted) for month in touched if month.computable
            )
            amount = given.get(facts.episode_id, StateTotals())
            counted = (
                amount.confirmed_ms + amount.pending_ms if status is CountedStatus.COUNTS else 0
            )
            controlled = amount.controlled_ms if status is CountedStatus.CONTROLLED else 0
        result.append(
            EpisodeFigures(
                episode_id=facts.episode_id,
                state=facts.state,
                trial=facts.trial,
                episode_ended_at=facts.ended_at,
                continues_open=facts.continues_open,
                entered_at=in_zone.entered_at,
                last_seen_at=in_zone.last_seen_at,
                approximate=in_zone.approximate,
                status=status,
                own_counted_ms=own,
                counted_ms=counted,
                controlled_ms=controlled,
            )
        )
    return tuple(result)


# --- Lectura: listas y detalle --------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredFigures:
    """Lo que se lee de la fila de ``loop.episode_time_in_zone``."""

    rule_version: str
    episode_ended_at: datetime
    continues_open: bool
    state: EpisodeState
    entered_at: datetime
    last_seen_at: datetime
    approximate: bool
    status: CountedStatus
    own_counted_ms: int | None
    counted_ms: int | None
    controlled_ms: int | None
    trial: bool
    settled: bool

    @classmethod
    def of(cls, row: Mapping[str, Any] | None) -> StoredFigures | None:
        """La fila tal como sale en ``jsonb`` (o con columnas), o ``None`` si no la hay."""
        if row is None:
            return None
        return cls(
            rule_version=str(row["rule_version"]),
            episode_ended_at=_instant(row["episode_ended_at"]),
            continues_open=bool(row["continues_open"]),
            state=EpisodeState(str(row["state"])),
            entered_at=_instant(row["entered_at"]),
            last_seen_at=_instant(row["last_seen_at"]),
            approximate=bool(row["approximate"]),
            status=CountedStatus(str(row["counted_status"])),
            own_counted_ms=_optional_int(row["own_counted_ms"]),
            counted_ms=_optional_int(row["counted_ms"]),
            controlled_ms=_optional_int(row["controlled_ms"]),
            trial=bool(row["trial"]),
            settled=bool(row["settled"]),
        )

    def same_interval(self, ended_at: datetime, continues_open: bool) -> bool:
        """¿Sirve su tiempo en zona? Calculada con la regla vigente y con el mismo último tramo
        que el episodio tiene hoy."""
        return (
            self.rule_version == RULE_VERSION
            and self.episode_ended_at == ended_at
            and self.continues_open == continues_open
        )

    def same_contribution(self, facts: EpisodeFacts) -> bool:
        """¿Sirve lo que aporta? Además, con el mismo estado y la misma marca del ensayo."""
        return (
            self.same_interval(facts.ended_at, facts.continues_open)
            and self.state is facts.state
            and self.trial == facts.trial
        )


def _instant(value: object) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.utcoffset() is None:
        raise ValueError("marca sin zona horaria")
    return moment


def _optional_int(value: object) -> int | None:
    return None if value is None else int(str(value))


@dataclass(frozen=True, slots=True, kw_only=True)
class ListedTimeInZone:
    """La cifra de una observación en una lista (R-EXP-8; contrato de A-154, R4)."""

    time_in_zone_ms: int | None
    approximate: bool | None
    counted_ms: int | None
    """Lo que aporta a lo que suma (confirmado o por revisar); 0 si no suma, también el riesgo
    controlado; ``None`` si no es calculable o está por calcular."""
    controlled_ms: int | None
    """Lo que aporta como riesgo controlado, que sale aparte y nunca suma (D3); 0 si no es
    riesgo controlado; ``None`` si no es calculable o está por calcular."""
    status: CountedStatus | None
    """``None``: por calcular (el trabajador aún no rehízo la fila)."""
    uncovered_ms: int | None
    """Lo del tiempo en zona que no es instante contado: «sin cobertura»."""
    shared_ms: int | None
    """Lo contado que se queda otra observación: «compartido con otra observación»."""


NO_FIGURE: Final = ListedTimeInZone(
    time_in_zone_ms=None,
    approximate=None,
    counted_ms=None,
    controlled_ms=None,
    status=None,
    uncovered_ms=None,
    shared_ms=None,
)
"""Sin cifra: una zona unipersonal (BR-LAZ-06) o una detección, que no tiene episodio."""
_NOT_COMPUTABLE: Final = CountedStatus.NOT_COMPUTABLE
_ZERO_STATUSES: Final = frozenset(
    {
        CountedStatus.NOT_COUNTED_STATE,
        CountedStatus.NOT_COUNTED_STANDARD,
        CountedStatus.TRIAL,
    }
)


def _interval(
    stored: StoredFigures | None,
    *,
    started_at: datetime,
    ended_at: datetime,
    continues_open: bool,
    closing_wait_ms: int | None,
    unobservable_at_close: bool | None,
) -> TimeInZone:
    if stored is not None and stored.same_interval(ended_at, continues_open):
        return TimeInZone(
            entered_at=stored.entered_at,
            last_seen_at=stored.last_seen_at,
            approximate=stored.approximate,
        )
    return time_in_zone(
        started_at=started_at,
        ended_at=ended_at,
        closing_wait_ms=closing_wait_ms,
        continues_open=continues_open,
        unobservable_at_close=unobservable_at_close,
    )


def listed_time_in_zone(
    stored: StoredFigures | None, facts: EpisodeFacts, *, single_occupancy: bool
) -> ListedTimeInZone:
    """La cifra de la observación en las listas: la fila si sirve; si no, al vuelo."""
    if single_occupancy:
        return NO_FIGURE
    in_zone = _interval(
        stored,
        started_at=facts.started_at,
        ended_at=facts.ended_at,
        continues_open=facts.continues_open,
        closing_wait_ms=facts.closing_wait_ms,
        unobservable_at_close=None,
    )
    tiz = in_zone.time_in_zone_ms
    counted: int | None
    controlled: int | None
    if stored is not None and stored.same_contribution(facts):
        status: CountedStatus | None = stored.status
        own = stored.own_counted_ms
        counted, controlled = stored.counted_ms, stored.controlled_ms
    elif (
        stored is not None
        and stored.same_interval(facts.ended_at, facts.continues_open)
        and stored.status is _NOT_COMPUTABLE
    ):
        # Sin señal dura no depende del estado: sigue sin cifra de serie (D11).
        status, own, counted, controlled = _NOT_COMPUTABLE, None, None, None
    else:
        known = counted_status(
            family=facts.family,
            tier=facts.tier,
            state=facts.state,
            trial=facts.trial,
            computable=True,
        )
        # Lo que no suma es 0 sin calcular nada; lo que suma, por calcular.
        status = known if known in _ZERO_STATUSES else None
        own = None
        counted = controlled = 0 if status is not None else None
    return ListedTimeInZone(
        time_in_zone_ms=tiz,
        approximate=in_zone.approximate,
        counted_ms=counted,
        controlled_ms=controlled,
        status=status,
        uncovered_ms=None if own is None else tiz - own,
        shared_ms=(
            own - counted - controlled
            if own is not None
            and counted is not None
            and controlled is not None
            and status in (CountedStatus.COUNTS, CountedStatus.CONTROLLED)
            else None
        ),
    )


def detail_figure(time_in_zone_ms: int, *, single_occupancy: bool) -> int | None:
    """La cifra que da el detalle de una observación: su tiempo en zona; en una zona unipersonal,
    ninguna (BR-LAZ-06, R-EXP-9, D4: ni en el detalle). El comprobador (C12) usa esta misma."""
    return None if single_occupancy else time_in_zone_ms


def detail_time_in_zone(
    stored: StoredFigures | None,
    *,
    started_at: datetime,
    ended_at: datetime,
    continues_open: bool,
    closing_wait_ms: int | None,
    unobservable_at_close: bool | None,
) -> TimeInZone:
    """El tiempo en zona del detalle: la fila si sirve (la misma que leen las listas); si no, al
    vuelo con la misma función y la cobertura del cierre, que el detalle sí lee."""
    return _interval(
        stored,
        started_at=started_at,
        ended_at=ended_at,
        continues_open=continues_open,
        closing_wait_ms=closing_wait_ms,
        unobservable_at_close=unobservable_at_close,
    )
