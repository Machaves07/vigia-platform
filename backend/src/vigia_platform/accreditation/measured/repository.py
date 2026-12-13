"""Lecturas de la exposición medida (A-139).

Solo ``SELECT``, dentro de la transacción ``READ ONLY`` del llamador (``Database.read_many``) y con
la seguridad a nivel de fila forzada por organización y concesión; además, toda sentencia nombra la
organización del contexto y las zonas que el servicio ya autorizó. No escribe en el expediente ni
en la auditoría: son datos de máquina agregados, como las métricas.

- ``places``: las zonas de la organización (o una), con su planta, su huso y su nodo de hoy.
- ``band_starts``: la hora local a la que empieza cada turno, por planta y versión del horario. El
  código del turno no se lee: de aquí solo salen horas (BR-LAZ-122).
- ``minutes``: los minutos recibidos, uno por zona y minuto; si lo mandaron dos nodos, sumados. La
  velocidad es el valor analógico que el catálogo de la zona declara con la lectura de su señal de
  energía. Con ellos, los minutos en que esa señal dijo «parada» en algún momento.
- ``signals``: por señal y día local, sus sumas y sus tramos activos, ya agrupados en la base: el
  minuto a minuto de las señales es lo que más pesa.
- ``observations``: los episodios de ``loop.episode`` que tocan el periodo, con la última
  clasificación de su hallazgo y, si la zona era unipersonal cuando ocurrió, su ventana. Sin fila
  de estado todavía, cuenta como por revisar: nunca se omite.
- ``active``: cuándo estuvo activa cada zona: montaje **y** uso aprobados (``productive``).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.accreditation.measured.compute import MinuteInput, ObservationInput
from vigia_platform.loop.domain.enums import FindingLifecycleState, SubjectKind
from vigia_platform.shared.db import ReadRows

__all__ = ["MeasuredQueries", "SignalDay", "ZonePlace"]

SLICE_ROWS: Final = 2_880
"""Minutos de cada lectura (los de dos zonas en un día): convertirlos ocupa menos de 20 ms."""

_PLACES: Final = text(
    "SELECT z.zone_id, z.plant_id, z.created_at, p.timezone, a.node_id"
    " FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " LEFT JOIN identity.zone_node_assignment AS a ON a.organization_id = z.organization_id"
    " AND a.zone_id = z.zone_id AND a.unassigned_at IS NULL"
    " WHERE z.organization_id = :organization_id"
    " AND (CAST(:zone_id AS uuid) IS NULL OR z.zone_id = CAST(:zone_id AS uuid))"
    " ORDER BY p.code, z.code, z.zone_id"
)
_SCHEDULES: Final = text(
    "SELECT plant_id, version, shifts, effective_from FROM fleet.plant_shift_schedule"
    " WHERE organization_id = :organization_id AND plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " ORDER BY plant_id, version"
)
_MINUTES: Final = text(
    "SELECT m.zone_id, m.minute, sum(m.running_ms) AS running_ms,"
    " sum(m.presence_ms) AS presence_ms,"
    " sum(m.presence_running_ms) AS presence_running_ms, sum(m.entries) AS entries,"
    ' avg(CAST(m."values" ->> q.speed_code AS double precision)) AS speed'
    " FROM unnest(CAST(:zone_ids AS uuid[]), CAST(:speed_codes AS text[]))"
    " AS q(zone_id, speed_code)"
    " JOIN fleet.zone_minute AS m ON m.zone_id = q.zone_id"
    " WHERE m.organization_id = :organization_id AND m.minute >= :start AND m.minute < :end"
    " GROUP BY m.zone_id, m.minute"
)
# Un cambio con el cierre en parada, o más de uno: la señal cayó dentro del minuto. La señal se
# filtra con una lista y no uniendo: así la base descarta las demás antes de evaluar la seguridad a
# nivel de fila, que es lo que más cuesta en un mes.
#
# Que falten segundos no prueba una parada: cuando el nodo corta y vuelve, el minuto llega a medias,
# sin ``invalid_ms``. La prueba es un cambio contado o que la señal terminara el minuto en parada.
# Sin ella, un minuto sin nada de marcha solo puede continuar una parada, no empezarla (``seen``).
_STOPPED: Final = text(
    "SELECT s.zone_id, s.signal_code, s.minute,"
    " max(60000 - s.invalid_ms - s.asserted_ms) AS stopped_ms,"
    " bool_or(s.changes > 1 OR (s.changes = 1 AND s.value_at_close = 'deasserted')) AS fell,"
    " bool_or(s.changes > 0 OR s.value_at_close = 'deasserted') AS seen"
    " FROM fleet.zone_minute_signal AS s"
    " WHERE s.organization_id = :organization_id"
    " AND s.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND s.signal_code = ANY(CAST(:signal_codes AS text[]))"
    " AND s.minute >= :start AND s.minute < :end AND s.asserted_ms + s.invalid_ms < 60000"
    " AND (s.changes > 0 OR s.value_at_close = 'deasserted' OR s.asserted_ms = 0)"
    " GROUP BY s.zone_id, s.signal_code, s.minute"
)
# Una sola pasada por las filas de las señales, que son las que más pesan: cada grupo es un tramo de
# minutos seguidos con la señal activa (islas: la diferencia entre el minuto y su posición es la
# misma) o lo inactivo del día. De un minuto a medias con la señal activa solo cuenta lo que llegó:
# si no, una señal quieta parecería haberse movido.
_SIGNALS: Final = text(
    "SELECT zone_id, signal_code, day, active, sum(asserted_ms) AS asserted_ms,"
    " sum(valid_ms) AS valid_ms, sum(changes) AS changes, min(minute) AS since,"
    " max(minute) AS until FROM ("
    " SELECT s.zone_id, s.signal_code, s.minute, s.asserted_ms,"
    " CASE WHEN s.changes = 0 AND s.value_at_close = 'asserted' AND s.asserted_ms > 0"
    " THEN s.asserted_ms ELSE 60000 - s.invalid_ms END AS valid_ms,"
    " s.changes, s.asserted_ms > 0 AS active, (s.minute AT TIME ZONE q.timezone)::date AS day,"
    " CASE WHEN s.asserted_ms > 0 THEN s.minute - interval '1 minute' * dense_rank()"
    " OVER (PARTITION BY s.zone_id, s.signal_code, s.asserted_ms > 0 ORDER BY s.minute) END"
    " AS island"
    " FROM unnest(CAST(:zone_ids AS uuid[]), CAST(:timezones AS text[])) AS q(zone_id, timezone)"
    " JOIN fleet.zone_minute_signal AS s ON s.zone_id = q.zone_id"
    " WHERE s.organization_id = :organization_id AND s.minute >= :start AND s.minute < :end"
    " AND s.signal_code = ANY(CAST(:signal_codes AS text[]))) AS minutes"
    " GROUP BY zone_id, signal_code, day, active, island ORDER BY zone_id, signal_code, since"
)
_OBSERVATIONS: Final = text(
    "SELECT e.zone_id, fs.finding_state_id, e.started_at, e.ended_at,"
    " e.total_condition_duration_ms, e.standard_id, e.standard_version, fs.lifecycle_state,"
    " fs.current_classification_outcome,"
    " CASE WHEN fs.single_occupancy_zone THEN fs.aggregation_window_minutes END"
    " AS window_minutes"
    " FROM loop.episode AS e"
    " LEFT JOIN loop.finding_state AS fs ON fs.organization_id = e.organization_id"
    " AND fs.plant_id = e.plant_id AND fs.zone_id = e.zone_id"
    " AND fs.subject_kind = :subject_kind AND fs.subject_id = e.episode_id"
    " WHERE e.organization_id = :organization_id AND e.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND e.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND e.started_at < :end AND (e.ended_at > :start OR e.started_at >= :start)"
    " ORDER BY e.started_at, e.episode_id"
)
_ACTIVE: Final = text(
    "SELECT u.zone_id, greatest(u.effective_from, m.effective_from) AS since,"
    " least(u.effective_until, m.effective_until) AS until"
    " FROM catalog.gate_state_history AS u"
    " JOIN catalog.gate_state_history AS m ON m.organization_id = u.organization_id"
    " AND m.zone_id = u.zone_id AND m.gate = 'mounting' AND m.status = 'approved'"
    " AND m.effective && u.effective"
    " WHERE u.organization_id = :organization_id AND u.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND u.gate = 'usage' AND u.status = 'approved'"
    " AND u.effective && tstzrange(:start, :end) ORDER BY u.zone_id, since"
)


@dataclass(frozen=True, slots=True)
class ZonePlace:
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    node_id: uuid.UUID | None
    """El nodo asignado hoy, como en ``GET /hierarchy``."""
    timezone: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SignalDay:
    """Una señal en un día local: sus sumas y sus tramos activos, ya recortados al día."""

    signal_code: str
    day: date
    asserted_ms: int
    valid_ms: int
    changes: int
    active: tuple[tuple[datetime, datetime], ...]
    """``[desde, hasta]``: el inicio del primer y del último minuto activo de cada tramo."""


def _uuid(value: Any) -> uuid.UUID:
    return uuid.UUID(str(value))


def _starts(value: Any) -> tuple[time, ...]:
    shifts = value if isinstance(value, list) else json.loads(value)
    return tuple(sorted({time.fromisoformat(str(shift["start_local"])) for shift in shifts}))


class MeasuredQueries:
    """Las lecturas de la exposición medida."""

    def __init__(self, organization_id: uuid.UUID) -> None:
        self._organization_id = organization_id

    def __repr__(self) -> str:
        return "MeasuredQueries()"

    def _scope(self, **parameters: Any) -> dict[str, Any]:
        return {"organization_id": self._organization_id, **parameters}

    async def places(
        self, rows: ReadRows, zone_id: uuid.UUID | None = None
    ) -> tuple[ZonePlace, ...]:
        found = await rows(_PLACES, self._scope(zone_id=zone_id))
        return tuple(
            ZonePlace(
                _uuid(row.zone_id),
                _uuid(row.plant_id),
                None if row.node_id is None else _uuid(row.node_id),
                str(row.timezone),
                row.created_at,
            )
            for row in found
        )

    async def band_starts(
        self, rows: ReadRows, plant_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[tuple[datetime, tuple[time, ...]]]]:
        """Por planta, sus horarios: desde cuándo rige cada uno y a qué horas empieza un turno."""
        result: dict[uuid.UUID, list[tuple[datetime, tuple[time, ...]]]] = {}
        for row in await rows(_SCHEDULES, self._scope(plant_ids=list(plant_ids))):
            result.setdefault(_uuid(row.plant_id), []).append(
                (row.effective_from, _starts(row.shifts))
            )
        return result

    async def minutes(
        self,
        rows: ReadRows,
        speed_codes: Mapping[uuid.UUID, str | None],
        energy_codes: Mapping[uuid.UUID, Sequence[str]],
        start: datetime,
        end: datetime,
    ) -> dict[uuid.UUID, list[MinuteInput]]:
        """Los minutos de las zonas de ``speed_codes`` en ``[start, end)``, leídos por tramos de
        ``SLICE_ROWS``: entre uno y otro, el bucle de eventos atiende a los demás."""
        result: dict[uuid.UUID, list[MinuteInput]] = {zone: [] for zone in speed_codes}
        step = timedelta(minutes=max(1, SLICE_ROWS // len(speed_codes)))
        since = start
        while since < end:
            until = min(end, since + step)
            await self._minutes(rows, speed_codes, energy_codes, since, until, result)
            since = until
        return result

    async def _minutes(
        self,
        rows: ReadRows,
        speed_codes: Mapping[uuid.UUID, str | None],
        energy_codes: Mapping[uuid.UUID, Sequence[str]],
        start: datetime,
        end: datetime,
        result: Mapping[uuid.UUID, list[MinuteInput]],
    ) -> None:
        zones = list(speed_codes)
        stopped: dict[tuple[str, datetime], tuple[int, bool, bool]] = {}
        energy = {(str(zone), code) for zone, codes in energy_codes.items() for code in codes}
        if energy:
            for row in await rows(
                _STOPPED,
                self._scope(
                    zone_ids=[zone for zone, codes in energy_codes.items() if codes],
                    signal_codes=sorted({code for _, code in energy}),
                    start=start,
                    end=end,
                ),
            ):
                zone = str(row.zone_id)
                if (zone, str(row.signal_code)) not in energy:
                    continue  # el mismo código en otra zona, con otro papel
                halt, fell, seen = stopped.get((zone, row.minute), (0, False, False))
                stopped[(zone, row.minute)] = (
                    max(halt, int(row.stopped_ms)),
                    fell or bool(row.fell),
                    seen or bool(row.seen),
                )
        by_text = {str(zone): result[zone] for zone in zones}
        for row in await rows(
            _MINUTES,
            self._scope(
                zone_ids=zones,
                speed_codes=[speed_codes[zone] for zone in zones],
                start=start,
                end=end,
            ),
        ):
            zone = str(row.zone_id)
            halt, fell, seen = stopped.get((zone, row.minute), (0, False, True))
            by_text[zone].append(
                MinuteInput(
                    minute=row.minute,
                    running_ms=int(row.running_ms),
                    presence_ms=int(row.presence_ms),
                    presence_running_ms=int(row.presence_running_ms),
                    entries=int(row.entries),
                    speed=None if row.speed is None else float(row.speed),
                    stopped_ms=halt,
                    fell=fell,
                    stop_seen=seen,
                )
            )

    async def signals(
        self,
        rows: ReadRows,
        places: Sequence[ZonePlace],
        codes: Sequence[str],
        start: datetime,
        end: datetime,
    ) -> dict[uuid.UUID, list[SignalDay]]:
        """Las señales ``codes`` de las zonas, por día local."""
        if not codes:
            return {}
        groups: dict[tuple[uuid.UUID, str, date], list[Any]] = {}
        for row in await rows(
            _SIGNALS,
            self._scope(
                zone_ids=[place.zone_id for place in places],
                timezones=[place.timezone for place in places],
                signal_codes=list(codes),
                start=start,
                end=end,
            ),
        ):
            key = (_uuid(row.zone_id), str(row.signal_code), row.day)
            groups.setdefault(key, []).append(row)
        result: dict[uuid.UUID, list[SignalDay]] = {}
        for (zone, code, day), found in groups.items():
            result.setdefault(zone, []).append(
                SignalDay(
                    signal_code=code,
                    day=day,
                    asserted_ms=sum(int(row.asserted_ms) for row in found),
                    valid_ms=sum(int(row.valid_ms) for row in found),
                    changes=sum(int(row.changes) for row in found),
                    active=tuple((row.since, row.until) for row in found if row.active),
                )
            )
        return result

    async def observations(
        self, rows: ReadRows, places: Sequence[ZonePlace], start: datetime, end: datetime
    ) -> dict[uuid.UUID, list[ObservationInput]]:
        """Los episodios de las zonas que tocan ``[start, end)``, con su última clasificación."""
        result: dict[uuid.UUID, list[ObservationInput]] = {}
        for row in await rows(
            _OBSERVATIONS,
            self._scope(
                plant_ids=sorted({place.plant_id for place in places}, key=str),
                zone_ids=[place.zone_id for place in places],
                subject_kind=SubjectKind.FINDING.value,
                start=start,
                end=end,
            ),
        ):
            state = row.lifecycle_state
            result.setdefault(_uuid(row.zone_id), []).append(
                ObservationInput(
                    finding_state_id=(
                        None if row.finding_state_id is None else _uuid(row.finding_state_id)
                    ),
                    started_at=row.started_at,
                    ended_at=row.ended_at,
                    condition_ms=int(row.total_condition_duration_ms),
                    standard_id=_uuid(row.standard_id),
                    standard_version=int(row.standard_version),
                    lifecycle_state=str(
                        FindingLifecycleState.RECEIVED.value if state is None else state
                    ),
                    outcome=row.current_classification_outcome,
                    window_minutes=row.window_minutes,
                )
            )
        return result

    async def active(
        self, rows: ReadRows, zone_ids: Sequence[uuid.UUID], start: datetime, end: datetime
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]:
        """Los tramos con montaje y uso aprobados; el que sigue abierto termina en ``end``."""
        result: dict[uuid.UUID, list[tuple[datetime, datetime]]] = {}
        for row in await rows(_ACTIVE, self._scope(zone_ids=list(zone_ids), start=start, end=end)):
            result.setdefault(_uuid(row.zone_id), []).append((row.since, row.until or end))
        return result
