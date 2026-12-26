"""Lecturas del minuto y del resumen por turno para la API de indicadores (TASK-630; gob_0049,
laz_0050; V3.9 y V3.10).

Solo ``SELECT``, dentro de la transacción ``READ ONLY`` del llamador (``Database.read_many``) y con
la seguridad a nivel de fila forzada por organización y concesión: una fila de otra organización
no se ve nunca. No escribe en el expediente ni en la auditoría (datos de máquina agregados, como
las métricas). No edita ``zone_minute_store.py`` (TASK-617) ni depende del código del resumen
(TASK-618): lee las tablas tal como las definen gob_0049 y gob_0051.

- ``zone``, ``area``, ``plants`` y ``zones``: el lugar y la hora de cada planta.
- ``shift_plants``: las plantas con turnos configurados: alguna versión de su horario
  (``fleet.plant_shift_schedule``, TASK-618) rige antes del fin del último día pedido.
- ``shift_rows``: una fila por turno de ``fleet.zone_shift_summary`` con sus señales y condiciones
  sumadas por código y por estándar; el área es la **guardada** en el resumen.
- ``calendar_rows``: sin turnos, una fila por zona y **día natural** en la hora de la planta,
  sumada desde los minutos (el área, la del último minuto del día, como el resumen de TASK-618).
- ``treatments``: las versiones de ``loop.standard_treatment`` de las zonas (TASK-619).
- ``minutes``: los minutos recibidos de una zona en ``[start, end)``, sin rellenar los huecos.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.fleet.application.indicators import (
    ConditionTotals,
    MinuteCondition,
    MinutePoint,
    MinuteSignal,
    PeriodRow,
    SignalTotals,
    TreatmentChange,
    calendar_day_bounds,
    expected_minutes,
    shift_label,
)
from vigia_platform.loop.domain.enums import StandardTreatment, SubjectKind
from vigia_platform.loop.domain.time_aggregation import MAX_WINDOW_MINUTES, widest_window
from vigia_platform.shared.db import ReadRows
from vigia_platform.shared.trial import counts_from_sql

__all__ = ["PlantPlace", "ZoneMinuteQueries", "ZonePlace", "ZoneRow"]

_ZONE: Final = text(
    "SELECT z.plant_id, z.zone_id, p.timezone FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id"
)
_AREA: Final = text(
    "SELECT plant_id FROM identity.area"
    " WHERE organization_id = :organization_id AND area_id = :area_id"
)
_PLANTS: Final = text(
    "SELECT plant_id, timezone FROM identity.plant WHERE organization_id = :organization_id"
    " AND (CAST(:plant_id AS uuid) IS NULL OR plant_id = CAST(:plant_id AS uuid))"
)
_ZONES: Final = text(
    "SELECT plant_id, zone_id, area_id, created_at, @COUNTS_FROM@ AS counts_from,"
    " counts_from AS trial_until"
    " FROM identity.zone WHERE organization_id = :organization_id"
    " AND (CAST(:plant_id AS uuid) IS NULL OR plant_id = CAST(:plant_id AS uuid))"
    " AND (CAST(:zone_id AS uuid) IS NULL OR zone_id = CAST(:zone_id AS uuid))".replace(
        "@COUNTS_FROM@", counts_from_sql("zone")
    )
)
# Turnos configurados: alguna versión del horario de la planta (gob_0051, TASK-618) rige antes
# del fin del último día pedido (``until``, en la hora de cada planta).
_SHIFT_PLANTS: Final = text(
    "SELECT q.plant_id FROM unnest(CAST(:plant_ids AS uuid[]), CAST(:untils AS timestamptz[]))"
    " AS q(plant_id, until)"
    " WHERE EXISTS (SELECT 1 FROM fleet.plant_shift_schedule AS s"
    " WHERE s.organization_id = :organization_id AND s.plant_id = q.plant_id"
    " AND s.effective_from < q.until)"
)
_SHIFT_SUMMARY: Final = text(
    "SELECT plant_id, area_id, zone_id, shift_date, shift_code, shift_start, shift_end,"
    " minutes_expected, minutes_received, running_ms, presence_running_ms"
    " FROM fleet.zone_shift_summary WHERE organization_id = :organization_id"
    " AND plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND shift_date >= :first_day AND shift_date <= :last_day"
    " AND (CAST(:zone_id AS uuid) IS NULL OR zone_id = CAST(:zone_id AS uuid))"
)
_SHIFT_SIGNALS: Final = text(
    "SELECT zone_id, shift_date, shift_code, signal_code, sum(asserted_running_ms) AS asserted,"
    " sum(deasserts_while_running) AS deasserts FROM fleet.zone_shift_signal"
    " WHERE organization_id = :organization_id AND plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND shift_date >= :first_day AND shift_date <= :last_day"
    " AND (CAST(:zone_id AS uuid) IS NULL OR zone_id = CAST(:zone_id AS uuid))"
    " GROUP BY zone_id, shift_date, shift_code, signal_code"
)
_SHIFT_CONDITIONS: Final = text(
    "SELECT zone_id, shift_date, shift_code, standard_id, sum(true_ms) AS true_ms,"
    " sum(entries) AS entries FROM fleet.zone_shift_condition"
    " WHERE organization_id = :organization_id AND plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND shift_date >= :first_day AND shift_date <= :last_day"
    " AND (CAST(:zone_id AS uuid) IS NULL OR zone_id = CAST(:zone_id AS uuid))"
    " GROUP BY zone_id, shift_date, shift_code, standard_id"
)
# Día natural: la fecha local del minuto en la hora de su planta. ``start``/``end`` acotan en UTC
# (cubren todos los husos de las plantas pedidas) y el día se filtra después.
_CALENDAR_MINUTES: Final = text(
    "SELECT m.plant_id, (array_agg(m.area_id ORDER BY m.minute DESC))[1] AS area_id, m.zone_id,"
    " (m.minute AT TIME ZONE p.timezone)::date AS day, count(DISTINCT m.minute) AS received,"
    " sum(m.running_ms) AS running_ms, sum(m.presence_running_ms) AS presence_running_ms"
    " FROM fleet.zone_minute AS m JOIN identity.plant AS p"
    " ON p.organization_id = m.organization_id AND p.plant_id = m.plant_id"
    " WHERE m.organization_id = :organization_id AND m.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND m.minute >= :start AND m.minute < :end"
    " AND (CAST(:zone_id AS uuid) IS NULL OR m.zone_id = CAST(:zone_id AS uuid))"
    " GROUP BY m.plant_id, m.zone_id, day"
)
_CALENDAR_SIGNALS: Final = text(
    "SELECT s.zone_id, (s.minute AT TIME ZONE p.timezone)::date AS day, s.signal_code,"
    " sum(s.asserted_running_ms) AS asserted, sum(s.deasserts_while_running) AS deasserts"
    " FROM fleet.zone_minute_signal AS s JOIN identity.plant AS p"
    " ON p.organization_id = s.organization_id AND p.plant_id = s.plant_id"
    " WHERE s.organization_id = :organization_id AND s.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND s.minute >= :start AND s.minute < :end"
    " AND (CAST(:zone_id AS uuid) IS NULL OR s.zone_id = CAST(:zone_id AS uuid))"
    " GROUP BY s.zone_id, day, s.signal_code"
)
_CALENDAR_CONDITIONS: Final = text(
    "SELECT c.zone_id, (c.minute AT TIME ZONE p.timezone)::date AS day, c.standard_id,"
    " sum(c.true_ms) AS true_ms, sum(c.entries) AS entries"
    " FROM fleet.zone_minute_condition AS c JOIN identity.plant AS p"
    " ON p.organization_id = c.organization_id AND p.plant_id = c.plant_id"
    " WHERE c.organization_id = :organization_id AND c.plant_id = ANY(CAST(:plant_ids AS uuid[]))"
    " AND c.minute >= :start AND c.minute < :end"
    " AND (CAST(:zone_id AS uuid) IS NULL OR c.zone_id = CAST(:zone_id AS uuid))"
    " GROUP BY c.zone_id, day, c.standard_id"
)
_TREATMENTS: Final = text(
    "SELECT zone_id, standard_id, version, treatment, effective_from FROM loop.standard_treatment"
    " WHERE organization_id = :organization_id AND zone_id = ANY(CAST(:zone_ids AS uuid[]))"
)
# Los hallazgos marcados de una ventana (la mayor) antes y después: la suya puede tocar el periodo.
_MARKED: Final = text(
    "SELECT e.started_at, e.ended_at, fs.aggregation_window_minutes AS window_minutes"
    " FROM loop.episode AS e"
    " JOIN loop.finding_state AS fs ON fs.organization_id = e.organization_id"
    " AND fs.plant_id = e.plant_id AND fs.zone_id = e.zone_id"
    " AND fs.subject_kind = :subject_kind AND fs.subject_id = e.episode_id"
    " WHERE e.organization_id = :organization_id AND e.plant_id = :plant_id"
    " AND e.zone_id = :zone_id AND fs.single_occupancy_zone"
    " AND e.started_at < :end AND (e.ended_at > :start OR e.started_at >= :start)"
)
_MINUTES: Final = text(
    'SELECT node_id, minute, running_ms, presence_ms, presence_running_ms, entries, "values"'
    " FROM fleet.zone_minute WHERE organization_id = :organization_id AND zone_id = :zone_id"
    " AND minute >= :start AND minute < :end ORDER BY minute, node_id"
)
_MINUTE_SIGNALS: Final = text(
    "SELECT node_id, minute, signal_code, value_at_close, asserted_ms, invalid_ms, changes,"
    " asserted_running_ms, deasserts_while_running FROM fleet.zone_minute_signal"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id"
    " AND minute >= :start AND minute < :end ORDER BY minute, node_id, signal_code"
)
_MINUTE_CONDITIONS: Final = text(
    "SELECT node_id, minute, standard_id, standard_version, true_ms, entries"
    " FROM fleet.zone_minute_condition WHERE organization_id = :organization_id"
    " AND zone_id = :zone_id AND minute >= :start AND minute < :end"
    " ORDER BY minute, node_id, standard_id, standard_version"
)


@dataclass(frozen=True, slots=True)
class ZonePlace:
    plant_id: uuid.UUID
    zone_id: uuid.UUID
    timezone: str


@dataclass(frozen=True, slots=True)
class PlantPlace:
    plant_id: uuid.UUID
    timezone: str


@dataclass(frozen=True, slots=True)
class ZoneRow:
    """Una zona de la organización: su planta, su área **actual** y su alta."""

    plant_id: uuid.UUID
    zone_id: uuid.UUID
    area_id: uuid.UUID | None
    created_at: datetime
    counts_from: date | None = None
    """El día desde el que cuenta, si ya llegó (``shared.trial``)."""
    trial_until: date | None = None
    """El día desde el que cuenta, **haya llegado o no**: lo anterior es del ensayo (A-152)."""


def _uuid(value: Any) -> uuid.UUID:
    return uuid.UUID(str(value))


def _ids(values: Iterable[uuid.UUID]) -> list[uuid.UUID]:
    return sorted(set(values), key=str)


class ZoneMinuteQueries:
    """Las lecturas de TASK-630; cada método, una o tres sentencias en la transacción dada."""

    def __init__(self, organization_id: uuid.UUID) -> None:
        self._organization_id = organization_id

    def __repr__(self) -> str:
        return "ZoneMinuteQueries()"

    def _scope(self, **parameters: Any) -> dict[str, Any]:
        return {"organization_id": self._organization_id, **parameters}

    async def zone(self, rows: ReadRows, zone_id: uuid.UUID) -> ZonePlace | None:
        found = await rows(_ZONE, self._scope(zone_id=zone_id))
        if not found:
            return None
        row = found[0]
        return ZonePlace(_uuid(row.plant_id), _uuid(row.zone_id), str(row.timezone))

    async def marked_window(
        self, rows: ReadRows, place: ZonePlace, start: datetime, end: datetime
    ) -> int | None:
        """La mayor ventana de los hallazgos que se marcaron unipersonales al ocurrir y cuya
        ventana toca ``[start, end)`` (``widest_window``), o ``None`` si no hay ninguno."""
        margin = timedelta(minutes=MAX_WINDOW_MINUTES)
        found = await rows(
            _MARKED,
            self._scope(
                plant_id=place.plant_id,
                zone_id=place.zone_id,
                subject_kind=SubjectKind.FINDING.value,
                start=start - margin,
                end=end + margin,
            ),
        )
        return widest_window(
            ((row.started_at, row.ended_at, row.window_minutes) for row in found), start, end
        )

    async def area(self, rows: ReadRows, area_id: uuid.UUID) -> uuid.UUID | None:
        """La planta del área, o ``None`` si no existe en la organización."""
        found = await rows(_AREA, self._scope(area_id=area_id))
        return _uuid(found[0].plant_id) if found else None

    async def plants(
        self, rows: ReadRows, plant_id: uuid.UUID | None = None
    ) -> tuple[PlantPlace, ...]:
        found = await rows(_PLANTS, self._scope(plant_id=plant_id))
        return tuple(PlantPlace(_uuid(row.plant_id), str(row.timezone)) for row in found)

    async def zones(
        self,
        rows: ReadRows,
        now: datetime,
        plant_id: uuid.UUID | None = None,
        zone_id: uuid.UUID | None = None,
    ) -> tuple[ZoneRow, ...]:
        """Las zonas de la organización (o de la planta, o una sola)."""
        found = await rows(_ZONES, self._scope(plant_id=plant_id, zone_id=zone_id, now=now))
        return tuple(
            ZoneRow(
                _uuid(row.plant_id),
                _uuid(row.zone_id),
                None if row.area_id is None else _uuid(row.area_id),
                row.created_at,
                row.counts_from,
                row.trial_until,
            )
            for row in found
        )

    async def shift_plants(
        self, rows: ReadRows, plants: Mapping[uuid.UUID, str], last_day: date
    ) -> frozenset[uuid.UUID]:
        """Las plantas de ``plants`` (``{plant_id: huso}``) con un horario de turnos que rige
        antes de terminar ``last_day`` en su hora (``fleet.plant_shift_schedule``)."""
        ordered = _ids(plants)
        untils = [calendar_day_bounds(last_day, plants[plant])[1] for plant in ordered]
        found = await rows(_SHIFT_PLANTS, self._scope(plant_ids=ordered, untils=untils))
        return frozenset(_uuid(row.plant_id) for row in found)

    async def shift_rows(
        self,
        rows: ReadRows,
        plants: Mapping[uuid.UUID, str],
        first_day: date,
        last_day: date,
        zone_id: uuid.UUID | None = None,
    ) -> tuple[PeriodRow, ...]:
        """Los turnos de ``plants`` (``{plant_id: huso}``) con ``shift_date`` entre los dos días."""
        if not plants:
            return ()
        parameters = self._scope(
            plant_ids=_ids(plants),
            first_day=first_day,
            last_day=last_day,
            zone_id=zone_id,
        )
        summaries = await rows(_SHIFT_SUMMARY, parameters)
        signals = _grouped_signals(
            await rows(_SHIFT_SIGNALS, parameters), lambda r: (r.shift_date, r.shift_code)
        )
        conditions = _grouped_conditions(
            await rows(_SHIFT_CONDITIONS, parameters), lambda r: (r.shift_date, r.shift_code)
        )
        result = []
        for row in summaries:
            key = (_uuid(row.zone_id), (row.shift_date, row.shift_code))
            plant_id = _uuid(row.plant_id)
            result.append(
                PeriodRow(
                    plant_id=plant_id,
                    area_id=None if row.area_id is None else _uuid(row.area_id),
                    zone_id=_uuid(row.zone_id),
                    shift_date=row.shift_date,
                    shift_label=shift_label(row.shift_start, row.shift_end, plants[plant_id]),
                    start=row.shift_start,
                    end=row.shift_end,
                    minutes_expected=int(row.minutes_expected),
                    minutes_received=int(row.minutes_received),
                    running_ms=int(row.running_ms),
                    presence_running_ms=int(row.presence_running_ms),
                    signals=signals.get(key, ()),
                    conditions=conditions.get(key, ()),
                )
            )
        return tuple(result)

    async def calendar_rows(
        self,
        rows: ReadRows,
        plants: Mapping[uuid.UUID, str],
        first_day: date,
        last_day: date,
        now: datetime,
        zones: Sequence[ZoneRow],
        zone_id: uuid.UUID | None = None,
    ) -> tuple[PeriodRow, ...]:
        """Sin turnos: una fila por zona y día natural de ``plants`` entre los dos días.

        Cada zona de ``zones`` (las legibles de esas plantas) tiene una fila por día ya empezado
        y posterior a su alta, **también sin ningún minuto**: ``minutes_received = 0`` frente al
        esperado completo, con el área actual de la zona (no hay fila guardada que diga otra)."""
        if not plants:
            return ()
        bounds = [calendar_day_bounds(first_day, tz)[0] for tz in plants.values()]
        ends = [calendar_day_bounds(last_day, tz)[1] for tz in plants.values()]
        parameters = self._scope(
            plant_ids=_ids(plants), start=min(bounds), end=max(ends), zone_id=zone_id
        )
        minutes = await rows(_CALENDAR_MINUTES, parameters)
        signals = _grouped_signals(await rows(_CALENDAR_SIGNALS, parameters), lambda r: r.day)
        conditions = _grouped_conditions(
            await rows(_CALENDAR_CONDITIONS, parameters), lambda r: r.day
        )
        created = {zone.zone_id: zone.created_at for zone in zones}
        result = []
        seen: set[tuple[uuid.UUID, date]] = set()
        for row in minutes:
            day: date = row.day
            if not first_day <= day <= last_day:
                continue
            plant_id = _uuid(row.plant_id)
            start, end = calendar_day_bounds(day, plants[plant_id])
            key = (_uuid(row.zone_id), day)
            seen.add(key)
            since = max(start, created.get(key[0], start))
            result.append(
                PeriodRow(
                    plant_id=plant_id,
                    area_id=None if row.area_id is None else _uuid(row.area_id),
                    zone_id=key[0],
                    shift_date=day,
                    shift_label=None,
                    start=start,
                    end=end,
                    minutes_expected=expected_minutes(since, end, now),
                    minutes_received=int(row.received),
                    running_ms=int(row.running_ms),
                    presence_running_ms=int(row.presence_running_ms),
                    signals=signals.get(key, ()),
                    conditions=conditions.get(key, ()),
                )
            )
        for zone in zones:
            if zone.plant_id not in plants or zone_id not in (None, zone.zone_id):
                continue
            for offset in range((last_day - first_day).days + 1):
                day = first_day + timedelta(days=offset)
                start, end = calendar_day_bounds(day, plants[zone.plant_id])
                if (zone.zone_id, day) in seen or start >= now or end <= zone.created_at:
                    continue
                result.append(
                    PeriodRow(
                        plant_id=zone.plant_id,
                        area_id=zone.area_id,
                        zone_id=zone.zone_id,
                        shift_date=day,
                        shift_label=None,
                        start=start,
                        end=end,
                        minutes_expected=expected_minutes(max(start, zone.created_at), end, now),
                        minutes_received=0,
                        running_ms=0,
                        presence_running_ms=0,
                    )
                )
        return tuple(result)

    async def treatments(
        self, rows: ReadRows, zone_ids: Iterable[uuid.UUID]
    ) -> tuple[TreatmentChange, ...]:
        zones = _ids(zone_ids)
        if not zones:
            return ()
        found = await rows(_TREATMENTS, self._scope(zone_ids=zones))
        return tuple(
            TreatmentChange(
                zone_id=_uuid(row.zone_id),
                standard_id=_uuid(row.standard_id),
                version=int(row.version),
                effective_from=row.effective_from,
                controlled=row.treatment == StandardTreatment.CONTROLLED_RISK.value,
            )
            for row in found
        )

    async def minutes(
        self, rows: ReadRows, zone_id: uuid.UUID, start: datetime, end: datetime
    ) -> tuple[MinutePoint, ...]:
        """Los minutos recibidos de la zona en ``[start, end)``, uno por minuto y nodo."""
        parameters = self._scope(zone_id=zone_id, start=start, end=end)
        points = await rows(_MINUTES, parameters)
        signals: dict[tuple[uuid.UUID, datetime], list[MinuteSignal]] = {}
        for row in await rows(_MINUTE_SIGNALS, parameters):
            signals.setdefault((_uuid(row.node_id), row.minute), []).append(
                MinuteSignal(
                    signal_code=str(row.signal_code),
                    value_at_close=str(row.value_at_close),
                    asserted_ms=int(row.asserted_ms),
                    invalid_ms=int(row.invalid_ms),
                    changes=int(row.changes),
                    asserted_running_ms=int(row.asserted_running_ms),
                    deasserts_while_running=int(row.deasserts_while_running),
                )
            )
        conditions: dict[tuple[uuid.UUID, datetime], list[MinuteCondition]] = {}
        for row in await rows(_MINUTE_CONDITIONS, parameters):
            conditions.setdefault((_uuid(row.node_id), row.minute), []).append(
                MinuteCondition(
                    standard_id=_uuid(row.standard_id),
                    standard_version=int(row.standard_version),
                    true_ms=int(row.true_ms),
                    entries=int(row.entries),
                )
            )
        result = []
        for row in points:
            key = (_uuid(row.node_id), row.minute)
            values = row.values if isinstance(row.values, Mapping) else {}
            result.append(
                MinutePoint(
                    minute=row.minute,
                    width_minutes=1,
                    minutes_received=1,
                    node_id=key[0],
                    running_ms=int(row.running_ms),
                    presence_ms=int(row.presence_ms),
                    presence_running_ms=int(row.presence_running_ms),
                    entries=int(row.entries),
                    values={str(code): float(value) for code, value in sorted(values.items())},
                    signals=tuple(signals.get(key, ())),
                    conditions=tuple(conditions.get(key, ())),
                )
            )
        return tuple(result)


def _grouped_signals(
    found: Sequence[Any], period: Any
) -> dict[tuple[uuid.UUID, Any], tuple[SignalTotals, ...]]:
    grouped: dict[tuple[uuid.UUID, Any], list[SignalTotals]] = {}
    for row in found:
        grouped.setdefault((_uuid(row.zone_id), period(row)), []).append(
            SignalTotals(str(row.signal_code), int(row.asserted), int(row.deasserts))
        )
    return {
        key: tuple(sorted(value, key=lambda s: s.signal_code)) for key, value in grouped.items()
    }


def _grouped_conditions(
    found: Sequence[Any], period: Any
) -> dict[tuple[uuid.UUID, Any], tuple[ConditionTotals, ...]]:
    grouped: dict[tuple[uuid.UUID, Any], list[ConditionTotals]] = {}
    for row in found:
        grouped.setdefault((_uuid(row.zone_id), period(row)), []).append(
            ConditionTotals(_uuid(row.standard_id), int(row.true_ms), int(row.entries))
        )
    return {
        key: tuple(sorted(value, key=lambda c: str(c.standard_id)))
        for key, value in grouped.items()
    }
