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
  de estado todavía, cuenta como por revisar: nunca se omite. Para su tiempo en zona (A-154, E5)
  traen también su familia, su tier, si su último tramo sigue, la espera de cierre del catálogo
  vigente al cierre (``CLOSING_WAIT_JOIN``) y si son del ensayo (``shared.trial``, a la hora de la
  lectura).
- ``active``: cuándo estuvo activa cada zona: montaje **y** uso aprobados (``productive``).

Para el resumen de la Semana y el Mes (``MeasuredExposure.summary``), sin minutos ni tramos:

- ``slots``: lo recibido ya sumado en la base por zona, día local, hora local y franja, con los
  minutos que tuvieron presencia en marcha uno a uno (son pocos: el resto del mes no sale);
- ``signal_totals``: por zona y señal, si cambió y si se abrió con la máquina en marcha en todo el
  periodo, sin tramos, desde el resumen por turno.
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
from vigia_platform.accreditation.measured.summary import PresenceInput, SlotInput
from vigia_platform.loop.adapters.postgres.closing_wait import CLOSING_WAIT_JOIN
from vigia_platform.loop.domain.enums import FindingLifecycleState, SubjectKind
from vigia_platform.shared.db import ReadRows
from vigia_platform.shared.trial import counts_from_sql, trial_sql

__all__ = ["MeasuredQueries", "SignalDay", "SignalTotal", "ZonePlace", "ZoneSlots"]

SLICE_ROWS: Final = 2_880
"""Minutos de cada lectura (los de dos zonas en un día): convertirlos ocupa menos de 20 ms."""
SUMMARY_SLICE_ROWS: Final = 7 * 1_440 * 5
"""Minutos que suma la base en cada sentencia del resumen (una semana de cinco zonas): entre una y
otra, la base y el bucle de eventos atienden a los nodos."""

_PLACES: Final = text(
    "SELECT z.zone_id, z.plant_id, z.created_at, p.timezone, a.node_id,"
    " @COUNTS_FROM@ AS counts_from, z.counts_from AS trial_until"
    " FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " LEFT JOIN identity.zone_node_assignment AS a ON a.organization_id = z.organization_id"
    " AND a.zone_id = z.zone_id AND a.unassigned_at IS NULL"
    " WHERE z.organization_id = :organization_id"
    " AND (CAST(:zone_id AS uuid) IS NULL OR z.zone_id = CAST(:zone_id AS uuid))"
    " ORDER BY p.code, z.code, z.zone_id".replace("@COUNTS_FROM@", counts_from_sql("z"))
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
# El resumen: cada minuto se une primero (dos nodos, un minuto) y después se suma por hora local y
# franja. La franja es ``width_bucket`` del minuto del día sobre los cortes de su planta (0: antes
# del primero, la que cruza la medianoche). Un minuto llegado antes de existir la zona, o que aún
# está de camino (``late``), cuenta también como esperado. Los minutos con presencia en marcha
# salen en dos listas paralelas: son los únicos que se reparten entre observaciones.
_SLOTS: Final = text(
    "SELECT m.zone_id, (m.minute AT TIME ZONE q.timezone)::date AS day,"
    " CAST(extract(hour FROM m.minute AT TIME ZONE q.timezone) AS integer) AS hour,"
    " width_bucket(CAST(extract(hour FROM m.minute AT TIME ZONE q.timezone) * 60"
    " + extract(minute FROM m.minute AT TIME ZONE q.timezone) AS integer),"
    " CAST(q.cuts AS integer[])) AS band,"
    " count(*) AS received, sum(m.running_ms) AS running_ms,"
    " sum(m.stopped_presence_ms) AS stopped_presence_ms,"
    " count(*) FILTER (WHERE m.minute < q.created_at OR m.minute > :late) AS unexpected,"
    " max(m.minute) AS last,"
    " array_agg(m.minute ORDER BY m.minute) FILTER (WHERE m.presence_running_ms > 0)"
    " AS presence_minutes,"
    " array_agg(m.presence_running_ms ORDER BY m.minute) FILTER (WHERE m.presence_running_ms > 0)"
    " AS presence_ms"
    " FROM (SELECT zone_id, minute, sum(running_ms) AS running_ms,"
    " sum(presence_ms - presence_running_ms) AS stopped_presence_ms,"
    " sum(presence_running_ms) AS presence_running_ms FROM fleet.zone_minute"
    " WHERE organization_id = :organization_id AND plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND minute >= :start AND minute < :end GROUP BY zone_id, minute) AS m"
    " JOIN unnest(CAST(:zone_ids AS uuid[]), CAST(:timezones AS text[]),"
    " CAST(:created AS timestamptz[]), CAST(:cuts AS text[]))"
    " AS q(zone_id, timezone, created_at, cuts) ON q.zone_id = m.zone_id"
    " GROUP BY m.zone_id, day, hour, band"
)
# Las señales del periodo, sin tramos: ¿se movió alguna vez?, ¿se abrió con la máquina en marcha?
# Salen del resumen por turno (TASK-618), no del minuto: en un mes, el minuto a minuto de las
# señales son cientos de miles de filas, y cada una pasa por la seguridad a nivel de fila. La
# lectura válida de un turno es lo recibido menos lo inválido; un minuto llegado a medias la deja
# por encima de lo afirmado, y entonces no se dice que la señal no cambió (nunca de más).
_SIGNAL_TOTALS: Final = text(
    "SELECT g.zone_id, g.signal_code, sum(g.changes) AS changes,"
    " sum(g.asserted_ms) AS asserted_ms,"
    " sum(CAST(t.minutes_received AS bigint) * 60000 - g.invalid_ms) AS valid_ms,"
    " bool_or(g.deasserts_while_running > 0) AS opened_running"
    " FROM fleet.zone_shift_signal AS g JOIN fleet.zone_shift_summary AS t"
    " ON t.organization_id = g.organization_id AND t.zone_id = g.zone_id"
    " AND t.shift_date = g.shift_date AND t.shift_code = g.shift_code"
    " WHERE g.organization_id = :organization_id AND g.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND g.signal_code = ANY(CAST(:signal_codes AS text[]))"
    " AND g.shift_date >= :first_day AND g.shift_date <= :last_day"
    " AND t.shift_date >= :first_day AND t.shift_date <= :last_day"
    " GROUP BY g.zone_id, g.signal_code"
)
_IS_TRIAL: Final = "COALESCE(fs.finding_state_id IS NOT NULL AND @T@, false)".replace(
    "@T@", trial_sql("fs")
)
"""¿Es del ensayo el caso (A-152, ``shared.trial``)? Sin fila de estado, no."""
_OBSERVATIONS: Final = text(
    "SELECT e.zone_id, e.episode_id, e.family, e.tier, e.continues_open, w.closing_wait_ms,"
    " fs.finding_state_id, e.started_at, e.ended_at,"
    " e.total_condition_duration_ms, e.standard_id, e.standard_version, fs.lifecycle_state,"
    " fs.current_classification_outcome,"
    " CASE WHEN fs.single_occupancy_zone THEN fs.aggregation_window_minutes END"
    " AS window_minutes, @TRIAL@ AS trial"
    " FROM loop.episode AS e"
    " LEFT JOIN loop.finding_state AS fs ON fs.organization_id = e.organization_id"
    " AND fs.plant_id = e.plant_id AND fs.zone_id = e.zone_id"
    " AND fs.subject_kind = :subject_kind AND fs.subject_id = e.episode_id"
    "@WAIT@"
    " WHERE e.organization_id = :organization_id AND e.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND e.zone_id = ANY(CAST(:zone_ids AS uuid[]))"
    " AND e.started_at < :end AND (e.ended_at > :start OR e.started_at >= :start)"
    " ORDER BY e.started_at, e.episode_id".replace("@WAIT@", CLOSING_WAIT_JOIN).replace(
        "@TRIAL@", _IS_TRIAL
    )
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
    counts_from: date | None = None
    """El día desde el que cuenta, si ya llegó (``shared.trial``)."""
    trial_until: date | None = None
    """El día desde el que cuenta, **haya llegado o no**: la exposición corta por su instante lo
    del ensayo, como Proceso (A-154, E7; ``zone_indicators.trial_cuts``)."""

    def counted(self, days: Sequence[date]) -> tuple[date, ...]:
        """De ``days``, los que se suman: si el periodo cruza el día desde el que cuenta la zona,
        desde él. Un periodo entero anterior se ve entero."""
        since = self.counts_from
        return tuple(day for day in days if since is None or day >= since) or tuple(days)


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


@dataclass(frozen=True, slots=True)
class SignalTotal:
    """Una señal en todo el periodo: sus sumas, sin tramos."""

    signal_code: str
    changes: int
    asserted_ms: int
    valid_ms: int
    opened_running: bool
    """¿Pasó a «sin afirmar» (abierta) alguna vez con la máquina en marcha?"""


@dataclass(frozen=True, slots=True)
class ZoneSlots:
    """Lo recibido de una zona para el resumen."""

    slots: list[SlotInput]
    presence: list[PresenceInput]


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
        self, rows: ReadRows, now: datetime, zone_id: uuid.UUID | None = None
    ) -> tuple[ZonePlace, ...]:
        found = await rows(_PLACES, self._scope(zone_id=zone_id, now=now))
        return tuple(
            ZonePlace(
                _uuid(row.zone_id),
                _uuid(row.plant_id),
                None if row.node_id is None else _uuid(row.node_id),
                str(row.timezone),
                row.created_at,
                row.counts_from,
                row.trial_until,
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
        self,
        rows: ReadRows,
        places: Sequence[ZonePlace],
        start: datetime,
        end: datetime,
        now: datetime,
    ) -> dict[uuid.UUID, list[ObservationInput]]:
        """Los episodios de las zonas que tocan ``[start, end)``, con su última clasificación; lo
        del ensayo, visto a la hora ``now``."""
        result: dict[uuid.UUID, list[ObservationInput]] = {}
        for row in await rows(
            _OBSERVATIONS,
            self._scope(
                plant_ids=sorted({place.plant_id for place in places}, key=str),
                zone_ids=[place.zone_id for place in places],
                subject_kind=SubjectKind.FINDING.value,
                start=start,
                end=end,
                now=now,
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
                    episode_id=_uuid(row.episode_id),
                    family=str(row.family),
                    tier=str(row.tier),
                    continues_open=bool(row.continues_open),
                    closing_wait_ms=None
                    if row.closing_wait_ms is None
                    else int(row.closing_wait_ms),
                    trial=bool(row.trial),
                )
            )
        return result

    async def slots(
        self,
        rows: ReadRows,
        places: Sequence[ZonePlace],
        cuts: Mapping[uuid.UUID, Sequence[int]],
        start: datetime,
        end: datetime,
        late: datetime,
    ) -> dict[uuid.UUID, ZoneSlots]:
        """Lo recibido de ``places`` en ``[start, end)``, sumado por día, hora y franja (``cuts``,
        por zona), en tramos de ``SUMMARY_SLICE_ROWS`` minutos. ``late``: después de ese instante,
        un minuto aún está de camino."""
        result = {place.zone_id: ZoneSlots([], []) for place in places}
        if not places:
            return result
        parameters = self._scope(
            plant_ids=sorted({place.plant_id for place in places}, key=str),
            zone_ids=[place.zone_id for place in places],
            timezones=[place.timezone for place in places],
            created=[place.created_at for place in places],
            cuts=[
                "{" + ",".join(str(cut) for cut in cuts[place.zone_id]) + "}" for place in places
            ],
            late=late,
        )
        step = timedelta(minutes=max(1_440, SUMMARY_SLICE_ROWS // len(places)))
        since = start
        while since < end:
            until = min(end, since + step)
            for row in await rows(_SLOTS, {**parameters, "start": since, "end": until}):
                zone = _uuid(row.zone_id)
                found = result[zone]
                found.slots.append(
                    SlotInput(
                        day=row.day,
                        hour=int(row.hour),
                        band=(int(row.band) - 1) % len(cuts[zone]),
                        received=int(row.received),
                        running_ms=int(row.running_ms),
                        stopped_presence_ms=int(row.stopped_presence_ms),
                        unexpected=int(row.unexpected),
                        last=row.last,
                    )
                )
                if row.presence_minutes is not None:
                    found.presence.extend(
                        PresenceInput(moment, int(measured))
                        for moment, measured in zip(
                            row.presence_minutes, row.presence_ms, strict=True
                        )
                    )
            since = until
        return result

    async def signal_totals(
        self,
        rows: ReadRows,
        codes: Mapping[uuid.UUID, Sequence[str]],
        first_day: date,
        last_day: date,
    ) -> dict[uuid.UUID, list[SignalTotal]]:
        """Las señales ``codes`` de cada zona en los turnos que empiezan en ``[first_day,
        last_day]``, sin tramos. Sin resumen por turno (una planta sin horario), ninguna."""
        zones = [zone for zone, found in codes.items() if found]
        if not zones:
            return {}
        wanted = {(zone, code) for zone in zones for code in codes[zone]}
        result: dict[uuid.UUID, list[SignalTotal]] = {}
        for row in await rows(
            _SIGNAL_TOTALS,
            self._scope(
                zone_ids=zones,
                signal_codes=sorted({code for _, code in wanted}),
                first_day=first_day,
                last_day=last_day,
            ),
        ):
            zone, code = _uuid(row.zone_id), str(row.signal_code)
            if (zone, code) not in wanted:
                continue  # el mismo código en otra zona, sin declararse en esta
            result.setdefault(zone, []).append(
                SignalTotal(
                    code,
                    int(row.changes),
                    int(row.asserted_ms),
                    int(row.valid_ms),
                    bool(row.opened_running),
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
