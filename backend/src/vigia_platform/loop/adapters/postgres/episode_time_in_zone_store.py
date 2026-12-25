"""``loop.episode_time_in_zone`` sobre PostgreSQL (A-154, E4; ``laz_0057``).

La fila de cada episodio con su tiempo en zona y lo que aporta a la serie única
(``loop.domain.episode_time_in_zone``). Aquí solo hay SQL; el cálculo lo hace el trabajador
(``accreditation.exposure.time_in_zone_worker``) con la misma función que el indicador mensual.

- ``dirty``: los episodios de la organización cuya fila **falta o no sirve**, por turnos entre
  zonas (el primero de cada zona, luego el segundo…): una zona cuyo insumo falta no ocupa toda la
  pasada y las demás avanzan. Son: calculada con otra
  regla (``RULE_VERSION``), con otro último tramo (``ended_at`` o ``continues_open`` distintos),
  con otro estado (la última clasificación cambió), con otra marca del ensayo (la fecha desde la
  que cuenta su zona llegó) o **sin asentar** (alguno de sus meses no había terminado al
  calcularla). Cambiar el estado de uno cambia también lo que aportan sus vecinos: el trabajador
  rehace el mes entero de su zona, no solo ese episodio.
- ``episodes``: todos los episodios de una zona que tocan un rato, de cualquier familia y estado,
  con su espera de cierre (``CLOSING_WAIT_JOIN``) y su marca del ensayo (``shared.trial``).
- ``stored`` y ``save``: lo guardado y el guardado. ``save`` es un ``INSERT … ON CONFLICT DO
  UPDATE`` que solo reescribe si **cambia algo** y si lo nuevo no es de un cálculo anterior al
  guardado (``computed_at``): repetir el cálculo deja la tabla igual, y dos escritores a la vez
  (el trabajador y el relleno) dejan una sola fila, la del cálculo más reciente, sin fallar.

Toda sentencia nombra la organización del contexto (defensa en profundidad sobre la RLS).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.loop.adapters.postgres.closing_wait import CLOSING_WAIT_JOIN
from vigia_platform.loop.domain.episode_time_in_zone import (
    RULE_VERSION,
    EpisodeFacts,
    EpisodeFigures,
    StoredFigures,
)
from vigia_platform.loop.domain.zone_exposure import state_of
from vigia_platform.shared.context import repository
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import counting_sql, trial_sql

__all__ = [
    "STATE_SQL",
    "DirtyEpisode",
    "EpisodeTimeInZoneStore",
    "Saved",
]

STATE_SQL: Final = (
    "CASE @OUTCOME@ WHEN 'confirmed' THEN 'confirmed' WHEN 'controlled_risk' THEN 'controlled'"
    " WHEN 'false_positive' THEN 'false_positive'"
    " WHEN 'authorized_operation' THEN 'authorized' ELSE 'pending' END"
)
"""``zone_exposure.state_of`` en SQL (una prueba exige que coincidan valor a valor)."""

_FINDING: Final = (
    " LEFT JOIN loop.finding_state AS f ON f.organization_id = e.organization_id"
    " AND f.plant_id = e.plant_id AND f.zone_id = e.zone_id AND f.subject_kind = 'finding'"
    " AND f.subject_id = e.episode_id"
)
_TRIAL: Final = "COALESCE(f.finding_state_id IS NOT NULL AND @TRIAL@, false)"

_DIRTY_SQL: Final = (
    (
        "SELECT d.zone_id, d.plant_id, d.started_at, d.ended_at, d.timezone FROM ("
        "SELECT e.zone_id, e.plant_id, e.started_at, e.ended_at, p.timezone,"
        " row_number() OVER (PARTITION BY e.zone_id ORDER BY e.started_at, e.episode_id)"
        " AS turn FROM loop.episode AS e@FINDING@"
        " JOIN identity.plant AS p ON p.organization_id = e.organization_id"
        " AND p.plant_id = e.plant_id"
        " LEFT JOIN loop.episode_time_in_zone AS t ON t.organization_id = e.organization_id"
        " AND t.episode_id = e.episode_id"
        " WHERE e.organization_id = :organization_id"
        " AND (CAST(:zone_id AS uuid) IS NULL OR e.zone_id = CAST(:zone_id AS uuid))"
        " AND (t.episode_id IS NULL OR t.rule_version <> :rule_version"
        " OR (NOT t.settled AND t.computed_at < :unsettled_before)"
        " OR t.episode_ended_at <> e.ended_at OR t.continues_open <> e.continues_open"
        " OR t.state <> @STATE@ OR t.trial <> @IS_TRIAL@)"
        ") AS d ORDER BY d.turn, d.zone_id LIMIT :limit"
    )
    .replace("@FINDING@", _FINDING)
    .replace("@STATE@", STATE_SQL.replace("@OUTCOME@", "f.current_classification_outcome"))
)
_DIRTY: Final = text(_DIRTY_SQL.replace("@IS_TRIAL@", _TRIAL.replace("@TRIAL@", trial_sql("f"))))
_DIRTY_NO_TRIAL: Final = text(_DIRTY_SQL.replace("@IS_TRIAL@", "false"))
"""Sin ninguna zona que cuente aún desde una fecha, ningún caso es del ensayo (``counting_sql``):
la sentencia no carga con el criterio."""
_COUNTING: Final = text(counting_sql())

_EPISODES_SQL: Final = (
    (
        "SELECT e.episode_id, e.family, e.tier, e.started_at, e.ended_at, e.continues_open,"
        " f.current_classification_outcome, w.closing_wait_ms, @IS_TRIAL@ AS trial"
        " FROM loop.episode AS e@FINDING@@WAIT@"
        " WHERE e.organization_id = :organization_id AND e.plant_id = :plant_id"
        " AND e.zone_id = :zone_id AND e.started_at < :end"
        " AND (e.ended_at > :start OR e.started_at >= :start)"
        " ORDER BY e.started_at, e.episode_id"
    )
    .replace("@FINDING@", _FINDING)
    .replace("@WAIT@", CLOSING_WAIT_JOIN)
)
_EPISODES: Final = text(
    _EPISODES_SQL.replace("@IS_TRIAL@", _TRIAL.replace("@TRIAL@", trial_sql("f")))
)
_EPISODES_NO_TRIAL: Final = text(_EPISODES_SQL.replace("@IS_TRIAL@", "false"))

_COLUMNS: Final = (
    "organization_id, plant_id, zone_id, episode_id, rule_version, episode_ended_at,"
    " continues_open, state, trial, entered_at, last_seen_at, time_in_zone_ms, approximate,"
    " counted_status, own_counted_ms, counted_ms, controlled_ms, settled, computed_at"
)
_VALUES: Final = ", ".join(f":{name.strip()}" for name in _COLUMNS.split(","))
_COMPUTED: Final = (
    "rule_version",
    "episode_ended_at",
    "continues_open",
    "state",
    "trial",
    "entered_at",
    "last_seen_at",
    "time_in_zone_ms",
    "approximate",
    "counted_status",
    "own_counted_ms",
    "counted_ms",
    "controlled_ms",
    "settled",
)
# Las columnas son constantes del módulo: ningún dato entra por formato (NFR-NUC-19).
_SAVE_SQL: Final = (
    f"INSERT INTO loop.episode_time_in_zone AS kept ({_COLUMNS}) VALUES ({_VALUES})"  # noqa: S608
    " ON CONFLICT (organization_id, episode_id) DO UPDATE SET "
    + ", ".join(f"{name} = EXCLUDED.{name}" for name in (*_COMPUTED, "computed_at"))
    + " WHERE kept.computed_at <= EXCLUDED.computed_at AND ("
    + ", ".join(f"kept.{name}" for name in _COMPUTED)
    + ") IS DISTINCT FROM ("
    + ", ".join(f"EXCLUDED.{name}" for name in _COMPUTED)
    + ") RETURNING (xmax = 0) AS inserted"
)
_SAVE: Final = text(_SAVE_SQL)
_STORED_SQL: Final = (
    f"SELECT episode_id, {', '.join(_COMPUTED)}, computed_at"  # noqa: S608
    " FROM loop.episode_time_in_zone"
    " WHERE organization_id = :organization_id AND episode_id = ANY(CAST(:episode_ids AS uuid[]))"
)
_STORED: Final = text(_STORED_SQL)


@dataclass(frozen=True, slots=True)
class DirtyEpisode:
    """Un episodio cuya fila falta o no sirve, con lo necesario para saber qué meses tocar."""

    zone_id: uuid.UUID
    plant_id: uuid.UUID
    timezone: str
    started_at: datetime
    ended_at: datetime


@dataclass(frozen=True, slots=True)
class Saved:
    """Cuántas filas se insertaron y cuántas se reescribieron (las demás no cambiaron)."""

    inserted: int = 0
    updated: int = 0


def _uuid(value: Any) -> uuid.UUID:
    return uuid.UUID(str(value))


@repository
class EpisodeTimeInZoneStore:
    """La tabla dentro de la transacción (con contexto) del llamador."""

    async def _counting(self, transaction: Transaction, now: datetime) -> bool:
        organization_id = transaction.context.organization_id
        row = (
            await transaction.execute(_COUNTING, {"organization_id": organization_id, "now": now})
        ).one()
        return bool(row[0])

    async def dirty(
        self,
        transaction: Transaction,
        *,
        now: datetime,
        limit: int,
        unsettled_before: datetime,
        zone_id: uuid.UUID | None = None,
    ) -> tuple[DirtyEpisode, ...]:
        """Los episodios cuya fila falta o no sirve (ver el módulo), por turnos entre zonas; una
        fila sin asentar, solo si se calculó antes de ``unsettled_before``."""
        statement = _DIRTY if await self._counting(transaction, now) else _DIRTY_NO_TRIAL
        rows = (
            await transaction.execute(
                statement,
                {
                    "organization_id": transaction.context.organization_id,
                    "zone_id": zone_id,
                    "rule_version": RULE_VERSION,
                    "unsettled_before": unsettled_before,
                    "now": now,
                    "limit": limit,
                },
            )
        ).all()
        return tuple(
            DirtyEpisode(
                _uuid(row.zone_id),
                _uuid(row.plant_id),
                str(row.timezone),
                row.started_at,
                row.ended_at,
            )
            for row in rows
        )

    async def episodes(
        self,
        transaction: Transaction,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        start: datetime,
        end: datetime,
        now: datetime,
    ) -> tuple[EpisodeFacts, ...]:
        """Los episodios de la zona que tocan ``[start, end)`` (``MonthPart.touches``)."""
        statement = _EPISODES if await self._counting(transaction, now) else _EPISODES_NO_TRIAL
        rows = (
            await transaction.execute(
                statement,
                {
                    "organization_id": transaction.context.organization_id,
                    "plant_id": plant_id,
                    "zone_id": zone_id,
                    "start": start,
                    "end": end,
                    "now": now,
                },
            )
        ).all()
        return tuple(
            EpisodeFacts(
                episode_id=_uuid(row.episode_id),
                family=str(row.family),
                tier=str(row.tier),
                state=state_of(row.current_classification_outcome),
                trial=bool(row.trial),
                started_at=row.started_at,
                ended_at=row.ended_at,
                continues_open=bool(row.continues_open),
                closing_wait_ms=None if row.closing_wait_ms is None else int(row.closing_wait_ms),
            )
            for row in rows
        )

    async def stored(
        self, transaction: Transaction, episode_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, StoredFigures]:
        rows = (
            await transaction.execute(
                _STORED,
                {
                    "organization_id": transaction.context.organization_id,
                    "episode_ids": [str(episode_id) for episode_id in episode_ids],
                },
            )
        ).all()
        found: dict[uuid.UUID, StoredFigures] = {}
        for row in rows:
            figures = StoredFigures.of(dict(row._mapping))
            if figures is not None:
                found[_uuid(row.episode_id)] = figures
        return found

    async def save(
        self,
        transaction: Transaction,
        *,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        figures: Sequence[EpisodeFigures],
        settled: Sequence[bool],
        computed_at: datetime,
    ) -> Saved:
        """Guarda cada fila (``settled`` va en el mismo orden que ``figures``)."""
        inserted = updated = 0
        for figure, is_settled in zip(figures, settled, strict=True):
            row = (
                await transaction.execute(
                    _SAVE,
                    {
                        "organization_id": transaction.context.organization_id,
                        "plant_id": plant_id,
                        "zone_id": zone_id,
                        "episode_id": figure.episode_id,
                        "rule_version": figure.rule_version,
                        "episode_ended_at": figure.episode_ended_at,
                        "continues_open": figure.continues_open,
                        "state": figure.state.value,
                        "trial": figure.trial,
                        "entered_at": figure.entered_at,
                        "last_seen_at": figure.last_seen_at,
                        "time_in_zone_ms": figure.time_in_zone_ms,
                        "approximate": figure.approximate,
                        "counted_status": figure.status.value,
                        "own_counted_ms": figure.own_counted_ms,
                        "counted_ms": figure.counted_ms,
                        "controlled_ms": figure.controlled_ms,
                        "settled": is_settled,
                        "computed_at": computed_at,
                    },
                )
            ).first()
            if row is None:
                continue
            if row.inserted:
                inserted += 1
            else:
                updated += 1
        return Saved(inserted, updated)
