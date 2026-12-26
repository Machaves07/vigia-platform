"""Las comprobaciones de ``vigia-admin check-exposure-coherence`` sin base (A-154, E3).

Con la evidencia armada a mano (los insumos del indicador, el día de Métricas calculado por
``measured.compute.day_report`` con los mismos meses de la serie, su resumen de
``measured.summary.period_summary``, los días con riesgo controlado del historial, el día y los
turnos de Proceso con el mismo código que la ruta, ``fleet.application.indicators.with_in_zone``
desde ``zone_indicators.series_month`` (A-154, E7), y las cifras de las listas), cada prueba rompe
**una**
vista y comprueba que la discrepancia nombra su comprobación, su vista, lo esperado, lo encontrado
y la diferencia en ms; y que la referencia no se mueve. Se comparan campos, nunca textos.

Solo datos sintéticos: identificadores fijos derivados de un espacio de nombres, sin reloj.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

from vigia_platform.accreditation.coherence.checks import (
    Check,
    DayEvidence,
    MonthEvidence,
    Observation,
    ShiftRow,
    SnapshotMonth,
    StoredMonth,
    Unit,
    View,
    ZoneEvidence,
    ZoneResult,
    check_zone,
    minutes_to_ms,
    percent_to_ms,
    same,
)
from vigia_platform.accreditation.coherence.reader import CoherenceReport, MissingInput
from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span
from vigia_platform.accreditation.exposure.service import MonthInputs
from vigia_platform.accreditation.measured.compute import (
    DEFAULT_BAND_STARTS,
    MinuteInput,
    ObservationInput,
    day_report,
)
from vigia_platform.accreditation.measured.in_zone import (
    InZoneHour,
    InZoneStatus,
    ZoneInZone,
    controlled_by_day,
)
from vigia_platform.accreditation.measured.service import in_zone_month
from vigia_platform.accreditation.measured.summary import band_cuts, from_reports, period_summary
from vigia_platform.fleet.application.indicators import PeriodRow, Treatments, with_in_zone
from vigia_platform.fleet.application.indicators import totals as process_totals
from vigia_platform.fleet.application.zone_indicators import series_month
from vigia_platform.loop.calendar import month_bounds
from vigia_platform.loop.domain.episode_time_in_zone import (
    RULE_VERSION,
    CountedStatus,
    ListedTimeInZone,
    StoredFigures,
)
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import (
    EpisodeState,
    StateTotals,
    by_episode,
    state_of,
)

TZ = "America/Bogota"
ZONE_INFO = ZoneInfo(TZ)
_NS = uuid.uuid5(uuid.NAMESPACE_URL, "vigia/exposure-coherence/unit")
ORGANIZATION = uuid.uuid5(_NS, "organization")
PLANT = uuid.uuid5(_NS, "plant")
ZONE = uuid.uuid5(_NS, "zone")
STANDARD = uuid.uuid5(_NS, "standard")
PERIOD = "2026-11"
START, END = month_bounds(TZ, PERIOD)
NOW = END + timedelta(hours=1)
DAY = date(2026, 11, 10)
WAIT = timedelta(seconds=3)
_MINUTE = timedelta(minutes=1)


def _local(day: date, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute, second), tzinfo=ZONE_INFO).astimezone(UTC)


def _id(name: str) -> uuid.UUID:
    return uuid.uuid5(_NS, name)


def _episode(
    name: str,
    entered: datetime,
    seconds: float,
    outcome: str | None = "confirmed",
    *,
    family: str = "coexistence",
) -> EpisodeInput:
    last_seen = entered + timedelta(seconds=seconds)
    return EpisodeInput(
        episode_id=_id(name),
        family=family,
        tier="tier_1",
        started_at=entered,
        ended_at=last_seen + WAIT,
        last_seen_at=last_seen,
        classification_outcome=outcome,
    )


def _month(
    episodes: Sequence[EpisodeInput],
    *,
    reason: str | None = None,
    single: bool = False,
    trial: frozenset[uuid.UUID] = frozenset(),
    now: datetime = NOW,
) -> MonthInputs:
    return MonthInputs(
        zone_id=ZONE,
        plant_id=PLANT,
        timezone=TZ,
        period=PERIOD,
        start=START,
        end=END,
        now=now,
        not_computable_reason_es=reason,
        episodes=tuple(episodes),
        observable=() if reason is not None else (Span(START, min(END, now)),),
        revoked=(),
        counts_from=None,
        counts_from_day=date(2026, 11, 1) if trial else None,
        trial_subjects=trial,
        losses=(),
        threshold_percent=80,
        single_occupancy=single,
        window_minutes=60,
    )


def _stored(inputs: MonthInputs, **changes: object) -> StoredMonth:
    figures = inputs.figures()
    assert figures.confirmed_ms is not None and figures.pending_ms is not None
    assert figures.observable_ms is not None
    values: dict[str, object] = {
        "status": figures.status.value,
        "confirmed_ms": figures.confirmed_ms,
        "pending_ms": figures.pending_ms,
        "observable_ms": figures.observable_ms,
        "buckets": tuple((b.start_minute, b.width_minutes, b.confirmed_ms) for b in figures.hourly),
    }
    values.update(changes)
    return StoredMonth(**values)  # type: ignore[arg-type]


def _seen(episodes: Iterable[EpisodeInput], change_ms: int = 0) -> list[MinuteInput]:
    """Lo visto en marcha (A-139) minuto a minuto igual al tiempo en zona, más ``change_ms`` en el
    primer minuto."""
    by_minute: dict[datetime, int] = {}
    for episode in episodes:
        cursor = episode.started_at
        while cursor < episode.last_seen_at:
            minute = cursor.replace(second=0, microsecond=0)
            end = min(episode.last_seen_at, minute + _MINUTE)
            by_minute[minute] = by_minute.get(minute, 0) + (end - cursor) // timedelta(
                milliseconds=1
            )
            cursor = end
    rows = []
    for index, (minute, presence) in enumerate(sorted(by_minute.items())):
        presence += change_ms if index == 0 else 0
        rows.append(
            MinuteInput(
                minute=minute,
                running_ms=60_000,
                presence_ms=presence,
                presence_running_ms=presence,
            )
        )
    return rows


def _observations(
    episodes: Iterable[EpisodeInput], trial: frozenset[uuid.UUID] = frozenset()
) -> list[ObservationInput]:
    return [
        ObservationInput(
            finding_state_id=_id(f"state-{e.episode_id}"),
            started_at=e.started_at,
            ended_at=e.ended_at,
            condition_ms=0,
            standard_id=STANDARD,
            standard_version=1,
            lifecycle_state="received",
            outcome=e.classification_outcome,
            episode_id=e.episode_id,
            family=e.family,
            tier=e.tier,
            closing_wait_ms=WAIT // timedelta(milliseconds=1),
            trial=e.episode_id in trial,
        )
        for e in episodes
    ]


def _zone_observations(episodes: Iterable[EpisodeInput]) -> tuple[Observation, ...]:
    return tuple(
        Observation(
            episode_id=e.episode_id,
            finding_state_id=_id(f"state-{e.episode_id}"),
            family=e.family,
            tier=e.tier,
            state=state_of(e.classification_outcome),
            entered_at=e.started_at,
            last_seen_at=e.last_seen_at,
        )
        for e in episodes
    )


def _process(
    month: MonthInputs,
    spans: Sequence[tuple[datetime, datetime]],
    window: int | None,
    trial_before: datetime | None = None,
) -> tuple[PeriodRow, ...]:
    """Las filas de Proceso de ``spans`` con su exposición, como la da la ruta (A-154, E7)."""
    shown = month if window is None else replace(month, window_minutes=window)
    rows = tuple(
        PeriodRow(
            plant_id=PLANT,
            area_id=None,
            zone_id=ZONE,
            shift_date=DAY,
            shift_label=None,
            start=start,
            end=end,
            minutes_expected=0,
            minutes_received=0,
            running_ms=0,
            presence_running_ms=0,
        )
        for start, end in spans
    )
    return with_in_zone(
        rows,
        {ZONE: (series_month(shown),)},
        now=NOW,
        closed_before=NOW - timedelta(hours=1),
        trial_before={} if trial_before is None else {ZONE: trial_before},
    )


def _evidence(
    month: MonthInputs,
    seen: Sequence[EpisodeInput],
    *,
    change_ms: int = 0,
    window: int | None = None,
    stored: StoredMonth | None = None,
    snapshot: SnapshotMonth | None = None,
    packages: tuple[str, ...] = (),
    shifts: tuple[tuple[datetime, datetime], ...] = (),
    shift_change_ms: int = 0,
    process_change_ms: int = 0,
    process_controlled_change_ms: int = 0,
    listed_change_ms: int = 0,
    listed_counted_change_ms: int = 0,
    rows: bool = False,
    row_counted_change_ms: int = 0,
    row_controlled_change_ms: int = 0,
    row_rule: str = RULE_VERSION,
    days: Sequence[date] = (DAY,),
    observed: Sequence[EpisodeInput] = (),
    process_ms: int | None = None,
    unlisted: Sequence[EpisodeInput] = (),
    stateless: Sequence[EpisodeInput] = (),
) -> ZoneEvidence:
    """La evidencia de la zona: lo visto en marcha de ``seen`` en sus minutos (más
    ``change_ms``), las observaciones de ``seen`` y ``observed`` (estas sin minutos), las listas
    con el tiempo en zona (sin ``unlisted``) y ``stateless`` como episodios sin fila de estado."""
    minutes = _seen(seen, change_ms)
    everyone = [*seen, *observed]
    measured = _observations((e for e in everyone if e not in stateless), month.trial_subjects)
    zone = ZoneInZone(months=(in_zone_month(month),))
    zone_observations = tuple(
        replace(o, finding_state_id=None)
        if any(o.episode_id == e.episode_id for e in stateless)
        else o
        for o in _zone_observations([*everyone, *stateless])
    )
    given = by_episode(month.series())
    listed = {
        e.episode_id: _NO_FIGURE
        if window is not None  # las listas no dan cifra en una unipersonal (IN_ZONE_SQL: NULL)
        else _listed(e, given, listed_change_ms, listed_counted_change_ms)
        for e in everyone
        if e not in unlisted
    }
    listed.update({e.episode_id: _NO_FIGURE for e in stateless})  # sin fila de estado: NULL
    kept = (
        {
            e.episode_id: _row(e, given, row_counted_change_ms, row_controlled_change_ms, row_rule)
            for e in everyone
        }
        if rows
        else {}
    )
    reports = [
        day_report(
            day=day,
            zone=ZONE_INFO,
            now=NOW,
            created_at=START - timedelta(days=30),
            minutes=minutes,
            observations=measured,
            window_minutes=window,
            closed_before=NOW - timedelta(hours=1),
            in_zone=zone,
        )
        for day in days
    ]
    summary = (
        from_reports(reports)
        if window is not None
        else period_summary(
            days=days,
            zone=ZONE_INFO,
            now=NOW,
            created_at=START - timedelta(days=30),
            slots=(),
            presence=(),
            observations=measured,
            cuts=band_cuts(DEFAULT_BAND_STARTS),
            in_zone=zone,
        )
    )
    evidences = []
    for index, (day, report) in enumerate(zip(days, reports, strict=True)):
        start, end = _local(day, 0), _local(day + timedelta(days=1), 0)
        spans = shifts if index == 0 and shifts else ((start, end),)
        rows = _process(month, spans, window)
        in_zone = process_totals(rows, Treatments()).in_zone
        counted = in_zone.counted_ms
        evidences.append(
            DayEvidence(
                day=day,
                start=start,
                end=end,
                metrics=report,
                process_ms=(
                    process_ms
                    if process_ms is not None and index == 0
                    else None
                    if counted is None
                    else counted + (process_change_ms if index == 0 else 0)
                ),
                process_controlled_ms=None
                if in_zone.controlled_ms is None
                else in_zone.controlled_ms + process_controlled_change_ms,
                process_status=in_zone.status.value,
                shifts=tuple(
                    ShiftRow(
                        start=row.start,
                        end=row.end,
                        counted_ms=(row.in_zone.counted_ms or 0) + shift_change_ms,
                        controlled_ms=row.in_zone.controlled_ms,
                    )
                    for row in rows
                )
                if index == 0 and shifts
                else (),
                listed=listed,
                summary=summary.days[index],
                controlled_history_ms=None
                if window is not None
                else controlled_by_day(zone, [(day, start, end)], NOW)[day],
            )
        )
    return ZoneEvidence(
        organization_id=ORGANIZATION,
        zone_id=ZONE,
        timezone=TZ,
        now=NOW,
        window_minutes=window,
        months=(MonthEvidence(inputs=month, stored=stored, snapshot=snapshot, packages=packages),),
        days=tuple(evidences),
        observations=zone_observations,
        closed_grace=timedelta(hours=1),
        stored=kept,
        summaries=(summary,),
    )


_NO_FIGURE = ListedTimeInZone(
    time_in_zone_ms=None,
    approximate=None,
    counted_ms=None,
    controlled_ms=None,
    status=None,
    uncovered_ms=None,
    shared_ms=None,
)


def _contribution(episode: EpisodeInput, given: object) -> tuple[int, int]:
    """Lo que aporta en la serie del mes: ``(suma, riesgo controlado)``."""
    assert isinstance(given, dict)
    amount = given.get(episode.episode_id)
    if amount is None:
        return 0, 0
    if state_of(episode.classification_outcome) is EpisodeState.CONTROLLED:
        return 0, amount.controlled_ms
    return amount.confirmed_ms + amount.pending_ms, 0


def _listed(
    episode: EpisodeInput, given: object, change_ms: int, counted_change_ms: int
) -> ListedTimeInZone:
    """Lo que darían las listas: su tiempo en zona y lo que aporta (más los cambios)."""
    counted, controlled = _contribution(episode, given)
    controlled_state = state_of(episode.classification_outcome) is EpisodeState.CONTROLLED
    return ListedTimeInZone(
        time_in_zone_ms=(episode.last_seen_at - episode.started_at) // timedelta(milliseconds=1)
        + change_ms,
        approximate=False,
        counted_ms=counted + counted_change_ms,
        controlled_ms=controlled,
        status=CountedStatus.CONTROLLED if controlled_state else CountedStatus.COUNTS,
        uncovered_ms=0,
        shared_ms=0,
    )


def _row(
    episode: EpisodeInput,
    given: object,
    counted_change_ms: int,
    controlled_change_ms: int,
    rule: str,
) -> StoredFigures:
    """La fila guardada de ``loop.episode_time_in_zone`` (más los cambios)."""
    counted, controlled = _contribution(episode, given)
    state = state_of(episode.classification_outcome)
    return StoredFigures(
        rule_version=rule,
        episode_ended_at=episode.ended_at,
        continues_open=False,
        state=state,
        entered_at=episode.started_at,
        last_seen_at=episode.last_seen_at,
        approximate=False,
        status=CountedStatus.CONTROLLED
        if state is EpisodeState.CONTROLLED
        else CountedStatus.COUNTS,
        own_counted_ms=counted + controlled,
        counted_ms=counted + counted_change_ms,
        controlled_ms=controlled + controlled_change_ms,
        trial=False,
        settled=True,
    )


def _failing(result: ZoneResult) -> set[Check]:
    return {finding.check for finding in result.findings if not finding.sealed}


EVENING = _episode("evening", _local(DAY, 21, 30, 10), 27)
"""27 s de tiempo en zona a las 21:30 de la planta (02:30 UTC del día siguiente)."""


def test_a_coherent_zone_has_no_finding_in_any_check() -> None:
    month = _month([EVENING])
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month), rows=True))
    assert result.findings == []
    (summary,) = result.days
    assert (summary.confirmed_ms, summary.pending_ms, summary.controlled_ms) == (27_000, 0, 0)
    assert summary.seen_running_ms == 27_000
    # Se compararon de verdad las vistas (no sale vacío por no mirar nada).
    for check in (
        Check.C1,
        Check.C2,
        Check.C3,
        Check.C5,
        Check.C6,
        Check.C7,
        Check.C8,
        Check.C13,
        Check.C14,
    ):
        assert result.tallies[check].compared > 0, check


def test_seen_running_a139_is_reported_apart_and_never_moves_the_exposure() -> None:
    """A-154, E5 y E7: lo visto en marcha que difiere ya no mueve la exposición de Métricas ni la
    de Proceso, que pliegan la serie: sale aparte, con su nombre."""
    month = _month([EVENING])
    result = check_zone(_evidence(month, [EVENING], change_ms=-100, stored=_stored(month)))
    day_findings = {
        (f.check, f.view, f.part): (f.expected, f.found, f.difference_ms) for f in result.findings
    }
    # Métricas (A-154, E5) y Proceso (A-154, E7) pliegan la serie: lo visto en marcha no los mueve.
    assert day_findings == {}
    (summary,) = result.days
    assert summary.confirmed_ms == 27_000
    assert summary.seen_running_ms == 26_900


def test_one_ms_of_pending_in_the_stored_month_is_a_mismatch_of_c1() -> None:
    month = _month([EVENING])
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month, pending_ms=1)))
    assert [
        (f.check, f.view, f.part, f.expected, f.found, f.difference_ms) for f in result.findings
    ] == [(Check.C1, View.MONTHLY, "pending", 0, 1, 1)]


def test_a_stale_hourly_distribution_fails_c8_only() -> None:
    month = _month([EVENING])
    stored = _stored(month)
    moved = tuple(
        (start, width, sum(b[2] for b in stored.buckets) if start == 0 else 0)
        for start, width, _ in stored.buckets
    )
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month, buckets=moved)))
    assert _failing(result) == {Check.C8}
    assert {f.part for f in result.findings} == {"cubo:0", "cubo:1260"}


def test_a_sealed_month_is_reported_and_does_not_fail() -> None:
    month = _month([EVENING])
    result = check_zone(
        _evidence(month, [EVENING], stored=_stored(month, pending_ms=1), packages=("sealed",))
    )
    assert [(f.check, f.sealed) for f in result.findings] == [(Check.C1, True)]
    assert result.tallies[Check.C1].sealed == 1
    assert result.tallies[Check.C1].mismatches == 0
    report = CoherenceReport(now=NOW, first_day=DAY, last_day=DAY, zones=[(ORGANIZATION, result)])
    assert report.exit_code == 0


def test_the_process_day_folds_the_series_and_never_sums_what_does_not_count() -> None:
    """A-154, E7: Proceso pliega la serie, así que las falsas alarmas no están en lo que suma (C14
    cuadra). Un Proceso que las sumara (40 s de más) sale en C14, leído de Proceso, y en C13."""
    false_alarm = _episode("false-alarm", _local(DAY, 10, 0, 5), 40, "false_positive")
    inside = _episode("false-alarm-inside", _local(DAY, 10, 0, 10), 20, "false_positive")
    month = _month([EVENING, false_alarm, inside])
    evidence = _evidence(month, [EVENING, false_alarm], observed=[inside], stored=_stored(month))
    result = check_zone(evidence)
    assert not [f for f in result.findings if f.view is View.PROCESS_DAY]
    assert result.tallies[Check.C14].compared >= 2
    (summary,) = result.days
    assert summary.confirmed_ms == 27_000
    assert summary.false_alarm_in_zone_ms == 40_000
    more = check_zone(
        _evidence(
            month,
            [EVENING, false_alarm],
            observed=[inside],
            stored=_stored(month),
            process_change_ms=40_000,
        )
    )
    findings = {(f.check, f.view, f.part): (f.expected, f.found) for f in more.findings}
    assert findings[(Check.C14, View.PROCESS_DAY, "de_mas_segun_proceso")] == (0, 40_000)
    assert findings[(Check.C13, View.PROCESS_DAY, "total")] == (27_000, 67_000)


def test_without_hard_signal_every_view_must_say_not_computable() -> None:
    month = _month([], reason="Sin señal dura declarada")
    stored = StoredMonth(
        status="computed", confirmed_ms=0, pending_ms=0, observable_ms=0, buckets=()
    )
    snapshot = SnapshotMonth(status="computed", confirmed_ms=0)
    result = check_zone(_evidence(month, [EVENING], stored=stored, snapshot=snapshot))
    findings = {(f.check, f.view, f.part): (f.expected, f.found, f.unit) for f in result.findings}
    # A-154, E5: el día de Métricas y su resumen ya dicen «no calculable» (D11).
    assert findings == {
        (Check.C10, View.MONTHLY, "status"): ("not_computable", "computed", Unit.STATUS),
        (Check.C10, View.SNAPSHOT, "status"): ("not_computable", "computed", Unit.STATUS),
    }
    # Métricas (A-154, E5) y Proceso (A-154, E7) dicen «no calculable», como el mensual (D11).
    (day,) = _evidence(month, [EVENING]).days
    assert (day.process_ms, day.process_status) == (None, "not_computable")
    (summary,) = result.days
    assert not summary.computable and summary.confirmed_ms is None
    # Un Proceso que diera una cifra sin señal dura sale en C10.
    shown = replace(_evidence(month, [EVENING]), days=(replace(day, process_ms=0),))
    findings = {(f.check, f.view): f.found for f in check_zone(shown).findings}
    assert findings[(Check.C10, View.PROCESS_DAY)] == 0


def test_a_single_occupancy_zone_never_gets_fine_grain_and_the_detail_is_measured() -> None:
    month = _month([EVENING], single=True)
    result = check_zone(_evidence(month, [EVENING], window=60, stored=_stored(month)))
    assert result.single_occupancy is True
    parts = {f.part for f in result.findings}
    assert not any(part.startswith(("episodio:", "hora:", "turno:", "cubo:")) for part in parts)
    findings = {(f.check, f.view, f.part): (f.expected, f.found, f.unit) for f in result.findings}
    # El detalle ya no da el tiempo en zona en una zona unipersonal (A-154, E7; D4).
    assert (Check.C12, View.DETAIL, "con_cifra") not in findings
    # Las listas no dan cifra por observación en una unipersonal: el comprobador las lee así.
    assert (Check.C12, View.LISTS, "con_cifra") not in findings
    # Métricas: observaciones y horas o franjas del día; su resumen; las listas; el detalle; los
    # cubos guardados.
    assert result.tallies[Check.C12].compared == 6
    # El aporte de cada episodio se mira, pero solo sale contado.
    assert result.tallies[Check.C6].compared == 1
    # Métricas (A-154, E5) y el detalle (E7) no dan nada fino: C12 cuadra.
    assert {f.view for f in result.findings if f.check is Check.C12} == set()
    # Un detalle que diera la cifra sale en C12.
    evidence = _evidence(month, [EVENING], window=60, stored=_stored(month))
    leaked = replace(
        evidence, observations=tuple(replace(o, detail_ms=27_000) for o in evidence.observations)
    )
    findings = {(f.check, f.view, f.part): f.found for f in check_zone(leaked).findings}
    assert findings[(Check.C12, View.DETAIL, "con_cifra")] == 1


def test_a_shift_of_process_against_the_reference_of_its_span() -> None:
    month = _month([EVENING])
    shift = (_local(DAY, 14), _local(DAY, 22))
    result = check_zone(
        _evidence(month, [EVENING], stored=_stored(month), shifts=(shift,), shift_change_ms=-1)
    )
    findings = {(f.check, f.view): (f.expected, f.found, f.difference_ms) for f in result.findings}
    assert findings[(Check.C4, View.PROCESS_SHIFTS)] == (27_000, 26_999, -1)


def test_the_list_against_the_time_in_zone_of_the_detail() -> None:
    month = _month([EVENING])
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month), listed_change_ms=-2))
    assert [(f.check, f.view, f.difference_ms) for f in result.findings] == [
        (Check.C7, View.LISTS, -2)
    ]


def test_the_snapshot_against_the_monthly_reference() -> None:
    month = _month([EVENING])
    snapshot = SnapshotMonth(status="computed", confirmed_ms=27_000 + 5)
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month), snapshot=snapshot))
    assert [(f.check, f.view, f.difference_ms) for f in result.findings] == [
        (Check.C9, View.SNAPSHOT, 5)
    ]


def test_a_trial_case_adds_nothing_in_metrics() -> None:
    """A-154, E5: Métricas pliega la serie del mes, que ya no tiene los casos del ensayo: el caso
    no suma ni en el día ni en lo que aporta (C11 cuadra, y se compara)."""
    trial = _episode("trial", _local(DAY, 9, 0, 1), 12)
    month = _month([EVENING], trial=frozenset({trial.episode_id}))
    result = check_zone(_evidence(month, [EVENING, trial], stored=_stored(month)))
    assert [f for f in result.findings if f.check is Check.C11] == []
    # Los casos del ensayo en Métricas; el ensayo por instante en Métricas, su resumen y Proceso.
    assert result.tallies[Check.C11].compared == 4
    (summary,) = result.days
    assert summary.confirmed_ms == 27_000


def test_the_exit_code_puts_a_mismatch_before_a_missing_input() -> None:
    month = _month([EVENING])
    failing = check_zone(_evidence(month, [EVENING], stored=_stored(month, pending_ms=1)))
    missing = MissingInput(ORGANIZATION, ZONE, PERIOD, "coverage_unavailable")
    assert CoherenceReport(NOW, DAY, DAY, [(ORGANIZATION, failing)], [missing]).exit_code == 1
    clean = check_zone(_evidence(month, [EVENING], stored=_stored(month)))
    assert CoherenceReport(NOW, DAY, DAY, [(ORGANIZATION, clean)], [missing]).exit_code == 2
    assert CoherenceReport(NOW, DAY, DAY, [(ORGANIZATION, clean)]).exit_code == 0


def test_same_never_tolerates_a_millisecond() -> None:
    assert same(27_000, 27_000)
    assert not same(27_000, 27_001)
    assert not same(27_000, 26_999)
    assert not same(0, None)


@given(st.integers(0, 31 * 24 * 3_600_000))
def test_stored_minutes_and_percent_go_back_to_the_exact_milliseconds(value: int) -> None:
    assert minutes_to_ms(value / 60_000) == value
    period_ms = 31 * 24 * 3_600_000
    assert percent_to_ms(value * 100 / period_ms, period_ms) == value


def test_a_month_in_progress_is_not_compared_with_what_is_stored() -> None:
    month = _month([EVENING], now=END - timedelta(days=1))
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month, pending_ms=1)))
    assert result.findings == []
    assert result.tallies[Check.C1].compared == 0
    assert result.tallies[Check.C8].compared == 0


def test_two_days_each_get_their_own_reference() -> None:
    morning = _episode("next-morning", _local(DAY + timedelta(days=1), 8, 0, 5), 15)
    month = _month([EVENING, morning])
    result = check_zone(
        _evidence(
            month,
            [EVENING, morning],
            stored=_stored(month),
            days=(DAY, DAY + timedelta(days=1)),
        )
    )
    assert result.findings == []
    assert [(d.day, d.confirmed_ms) for d in result.days] == [
        (DAY, 27_000),
        (DAY + timedelta(days=1), 15_000),
    ]


def _crossing_day(window: int) -> date:
    """Un día de noviembre cuya última ventana de ``window`` minutos de la cuadrícula empieza
    antes de la medianoche de la planta y termina después."""
    for offset in range(20):
        day = date(2026, 11, 2) + timedelta(days=offset)
        midnight = _local(day + timedelta(days=1), 0)
        if bucket_start(midnight, window) < midnight:
            return day
    raise AssertionError(f"ninguna ventana de {window} minutos cruza la medianoche")


def test_a_single_occupancy_window_is_of_the_day_it_starts() -> None:
    day = _crossing_day(45)
    after_midnight = _episode("after-midnight", _local(day + timedelta(days=1), 0, 0, 10), 20)
    later = _episode("later", _local(day + timedelta(days=1), 10, 0, 0), 30)
    month = _month([after_midnight, later], single=True)
    result = check_zone(
        _evidence(month, [after_midnight, later], window=45, days=(day,), stored=None)
    )
    # Métricas da el rato de después de medianoche al día en que empieza su ventana, y la
    # referencia de la zona unipersonal sigue la misma cuadrícula: cuadra.
    assert [f for f in result.findings if f.check is Check.C13] == []
    assert result.tallies[Check.C13].compared > 0
    (summary,) = result.days
    assert summary.confirmed_ms == 0  # por instante, el día no tiene nada


def test_stored_buckets_that_do_not_add_up_fail_c2() -> None:
    month = _month([EVENING])
    stored = _stored(month)
    bumped = tuple(
        (start, width, ms + 3 if start == 1260 else ms) for start, width, ms in stored.buckets
    )
    result = check_zone(_evidence(month, [EVENING], stored=_stored(month, buckets=bumped)))
    findings = {(f.check, f.part): (f.expected, f.found) for f in result.findings}
    assert findings == {
        (Check.C2, "suma_de_cubos"): (27_000, 27_003),
        (Check.C8, "cubo:1260"): (27_000, 27_003),
    }


def test_a_single_occupancy_month_with_buckets_of_two_widths_fails_c12() -> None:
    month = _month([EVENING], single=True)
    stored = _stored(month)
    mixed = ((0, 30, 0), *stored.buckets[1:])
    result = check_zone(
        _evidence(month, [EVENING], window=60, stored=_stored(month, buckets=mixed))
    )
    findings = {(f.check, f.view, f.part): (f.expected, f.found) for f in result.findings}
    assert findings[(Check.C12, View.MONTHLY, "ancho_de_cubos")] == (60, -1)


def test_the_process_day_of_a_plant_with_shifts_is_the_sum_of_its_shifts() -> None:
    morning = _episode("morning", _local(DAY, 10, 0, 5), 12)
    month = _month([EVENING, morning])
    shift = (_local(DAY, 14), _local(DAY, 22))
    result = check_zone(
        _evidence(month, [EVENING, morning], stored=_stored(month), shifts=(shift,))
    )
    assert result.findings == []
    assert result.tallies[Check.C4].compared == 1
    # El día de Proceso es el de su turno: lo de la mañana, fuera de él, no está.
    assert result.days[0].confirmed_ms == 27_000 + 12_000


def test_observations_without_state_or_out_of_the_lists_are_not_compared() -> None:
    stateless = _episode("stateless", _local(DAY, 11, 0, 0), 5)
    unlisted = _episode("unlisted", _local(DAY, 12, 0, 0), 6)
    month = _month([EVENING, unlisted])
    result = check_zone(
        _evidence(
            month,
            [EVENING, unlisted],
            unlisted=[unlisted],
            stateless=[stateless],
            stored=_stored(month),
        )
    )
    # Ninguna discrepancia de lista ni de Métricas por el caso sin estado ni por el que no sale
    # en las listas: solo se compara lo que la vista enseña.
    assert result.findings == []
    # EVENING: su tiempo en zona, lo que suma y su riesgo controlado en las listas y en Métricas;
    # unlisted, en Métricas.
    assert result.tallies[Check.C7].compared == 9


def test_controlled_risk_is_shown_apart_and_never_counts_in_process() -> None:
    """D3: el riesgo controlado no suma ni a confirmados ni a pendientes. Proceso (A-154, E7) lo da
    aparte: ni su día (C13) ni su turno (C4) lo suman, y su riesgo controlado es el de la
    referencia (C14). Uno que lo sumara, o que lo diera de otro tamaño, sale."""
    controlled = _episode("controlled", _local(DAY, 20, 0, 0), 15, "controlled_risk")
    month = _month([EVENING, controlled])
    shift = (_local(DAY, 14), _local(DAY, 22))
    evidence = _evidence(month, [EVENING, controlled], stored=_stored(month), shifts=(shift,))
    result = check_zone(evidence)
    assert result.findings == []
    assert (evidence.days[0].process_ms, evidence.days[0].process_controlled_ms) == (
        27_000,
        15_000,
    )
    (summary,) = result.days
    assert (summary.confirmed_ms, summary.controlled_ms) == (27_000, 15_000)
    assert result.tallies[Check.C3].mismatches == 0
    summed = check_zone(
        _evidence(
            month,
            [EVENING, controlled],
            stored=_stored(month),
            shifts=(shift,),
            shift_change_ms=15_000,
            process_change_ms=15_000,
            process_controlled_change_ms=-15_000,
        )
    )
    findings = {(f.check, f.view, f.part): (f.expected, f.found) for f in summed.findings}
    assert findings == {
        (Check.C13, View.PROCESS_DAY, "total"): (27_000, 42_000),
        (Check.C14, View.PROCESS_DAY, "de_mas_segun_proceso"): (0, 15_000),
        (Check.C14, View.PROCESS_DAY, "controlado_aparte"): (15_000, 0),
        (Check.C4, View.PROCESS_SHIFTS, f"turno:{shift[0].isoformat()}"): (27_000, 42_000),
    }


def test_a_single_occupancy_zone_counts_the_figures_of_the_lists_of_its_own_day() -> None:
    second = _episode("second-day", _local(DAY + timedelta(days=1), 9, 0, 0), 10)
    month = _month([EVENING, second], single=True)
    evidence = _evidence(month, [EVENING, second], window=60, days=(DAY, DAY + timedelta(days=1)))
    # Unas listas que, mal, dieran cifra en la zona unipersonal: cada día cuenta solo lo suyo.
    figures = {
        EVENING.episode_id: replace(_NO_FIGURE, time_in_zone_ms=27_000),
        second.episode_id: replace(_NO_FIGURE, time_in_zone_ms=10_000),
    }
    evidence = replace(evidence, days=tuple(replace(d, listed=figures) for d in evidence.days))
    result = check_zone(evidence)
    counted = {
        f.day: f.found for f in result.findings if (f.check, f.view) == (Check.C12, View.LISTS)
    }
    assert counted == {DAY: 1, DAY + timedelta(days=1): 1}


def test_what_the_list_says_an_observation_adds_against_the_reference() -> None:
    """A-154, E4: además del tiempo en zona, lo que la lista dice que aporta cada observación es lo
    que aporta en la referencia, al milisegundo."""
    month = _month([EVENING])
    result = check_zone(
        _evidence(month, [EVENING], stored=_stored(month), listed_counted_change_ms=-1)
    )
    assert [(f.check, f.view, f.part, f.difference_ms) for f in result.findings] == [
        (Check.C7, View.LISTS, f"aporte:{EVENING.episode_id}", -1)
    ]


def test_a_stored_row_with_another_rule_fails_c8() -> None:
    """R-EXP-13: la fila guardada con otra versión de la regla no cuadra (C8)."""
    month = _month([EVENING])
    result = check_zone(
        _evidence(month, [EVENING], stored=_stored(month), rows=True, row_rule="exposure-v2")
    )
    assert [(f.check, f.view, f.part, f.expected, f.found) for f in result.findings] == [
        (Check.C8, View.EPISODE_ROWS, f"regla:{EVENING.episode_id}", RULE_VERSION, "exposure-v2")
    ]


def test_a_stored_row_counts_controlled_risk_apart_c8() -> None:
    """D3: la fila guarda el riesgo controlado en ``controlled_ms`` y nunca en ``counted_ms``; si
    no, C8 lo dice por las dos columnas."""
    controlled = _episode("controlled-row", _local(DAY, 20, 0, 0), 15, "controlled_risk")
    month = _month([EVENING, controlled])
    evidence = _evidence(month, [EVENING, controlled], stored=_stored(month), rows=True)
    moved = dict(evidence.stored)
    moved[controlled.episode_id] = replace(
        moved[controlled.episode_id], counted_ms=15_000, controlled_ms=0
    )
    result = check_zone(replace(evidence, stored=moved))
    parts = {
        (f.part, f.expected, f.found)
        for f in result.findings
        if (f.check, f.view) == (Check.C8, View.EPISODE_ROWS)
    }
    assert parts == {
        (f"aporte:{controlled.episode_id}", 0, 15_000),
        (f"controlado:{controlled.episode_id}", 15_000, 0),
    }


def test_a_trial_case_adds_nothing_even_where_its_month_still_counts_it() -> None:
    """A-152: un caso del ensayo no aporta nada en ninguna lista, aunque la serie de su mes (el
    de antes de ``counts_from``, que el informe no genera) todavía lo cuente."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month))
    observations = tuple(replace(o, trial=True) for o in evidence.observations)
    listed = {
        key: replace(value, counted_ms=0, status=CountedStatus.TRIAL)
        for key, value in evidence.days[0].listed.items()
    }
    # Métricas lee la misma marca del ensayo (``shared.trial``): tampoco le da aporte.
    days = []
    for day in evidence.days:
        reports = tuple(
            replace(r, in_zone=replace(r.in_zone, counted_ms=0, status=CountedStatus.TRIAL))
            if r.in_zone is not None
            else r
            for r in day.metrics.observations
        )
        metrics = replace(day.metrics, observations=reports)
        days.append(replace(day, listed=listed, metrics=metrics))
    evidence = replace(evidence, observations=observations, days=tuple(days))
    result = check_zone(evidence)
    assert [f for f in result.findings if f.check is Check.C7] == []


def test_one_millisecond_more_in_the_last_detection_of_the_row_fails_c8() -> None:
    """C8 sin tolerancia también en el tiempo en zona guardado: 1 ms más en ``last_seen_at``."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month), rows=True)
    moved = {
        key: replace(row, last_seen_at=row.last_seen_at + timedelta(milliseconds=1))
        for key, row in evidence.stored.items()
    }
    result = check_zone(replace(evidence, stored=moved))
    assert [(f.check, f.view, f.part, f.difference_ms) for f in result.findings] == [
        (Check.C8, View.EPISODE_ROWS, f"tiempo_en_zona:{EVENING.episode_id}", 1)
    ]


# --- Ronda de la revisión del #444 ------------------------------------------------------------


def test_the_trial_of_process_is_cut_by_the_zone_and_shown_apart() -> None:
    """B1 (A-152, una sola regla): con el corte de la zona en el día, lo anterior es del ensayo
    en Proceso (``trial_ms``) y en la referencia, y lo de después suma; C11 y C13 cuadran. Un
    Proceso que sumara el ensayo, o que lo diera de otro tamaño, sale en C13 o en C11."""
    morning = _episode("morning-trial", _local(DAY, 9, 0, 0), 12)
    month = _month([EVENING, morning])
    cut = _local(DAY, 12)
    evidence = _evidence(month, [EVENING, morning], stored=_stored(month))
    rows = _process(month, [(_local(DAY, 0), _local(DAY + timedelta(days=1), 0))], None, cut)
    in_zone = rows[0].in_zone
    assert (in_zone.counted_ms, in_zone.trial_ms) == (27_000, 12_000)
    (day,) = evidence.days
    day = replace(
        day,
        process_ms=in_zone.counted_ms,
        process_trial_ms=in_zone.trial_ms,
        process_controlled_ms=in_zone.controlled_ms,
    )
    cut_evidence = replace(evidence, days=(day,), trial_before=cut)
    result = check_zone(cut_evidence)
    assert not [f for f in result.findings if f.view is View.PROCESS_DAY]
    assert result.tallies[Check.C11].compared >= 1
    summed = check_zone(replace(cut_evidence, days=(replace(day, process_ms=39_000),)))
    found = {(f.check, f.part): (f.expected, f.found) for f in summed.findings}
    assert found[(Check.C13, "total")] == (27_000, 39_000)
    smaller = check_zone(replace(cut_evidence, days=(replace(day, process_trial_ms=0),)))
    found = {(f.check, f.view, f.part): (f.expected, f.found) for f in smaller.findings}
    assert found[(Check.C11, View.PROCESS_DAY, "ensayo")] == (12_000, 0)


def test_the_process_reference_of_a_single_occupancy_zone_waits_for_its_windows_to_close() -> None:
    """R-EXP-9 en la referencia de C13 (r17): una ventana de la cuadrícula que empieza en el día
    pero aún no cerró no está en Proceso, y tampoco en la referencia."""
    from vigia_platform.accreditation.coherence.checks import _process_reference

    late = _episode("late-window", _local(DAY, 23, 10, 0), 20)
    month = _month([late], single=True)
    series = month.series()
    day = (_local(DAY, 0), _local(DAY + timedelta(days=1), 0))
    base = _evidence(month, [late], window=480)
    opens = bucket_start(late.started_at, 480)
    assert day[0] <= opens < day[1]  # la ventana de 480 min empieza en el día
    still_open = replace(base, now=opens + timedelta(minutes=479), closed_grace=timedelta(0))
    counted, _ = _process_reference(series, [day], still_open)
    assert counted.confirmed_ms == 0
    closed = replace(base, now=opens + timedelta(minutes=480), closed_grace=timedelta(0))
    counted, _ = _process_reference(series, [day], closed)
    assert counted.confirmed_ms == 20_000


def test_a_stored_row_to_redo_is_not_compared_as_a_served_figure() -> None:
    """C8 y la reproducción de la revisión: una fila guardada con otra marca del ensayo (llegó el
    corte después de calcularla) la tiene por rehacer el trabajador y las listas la dicen «por
    calcular»; lo que aporta no se compara (no es un C8 falso). La regla y el tiempo en zona, sí."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month), rows=True)
    trial = replace(
        evidence, observations=tuple(replace(o, trial=True) for o in evidence.observations)
    )
    result = check_zone(trial)
    rows = [f for f in result.findings if f.view is View.EPISODE_ROWS]
    assert rows == []
    assert result.tallies[Check.C8].compared >= 2


# --- A-154, E5: Métricas, su resumen y el historial desde la serie ----------------------------


def _with_day(evidence: ZoneEvidence, **changes: object) -> ZoneEvidence:
    """La evidencia con el primer día cambiado (``changes``: campos de ``DayEvidence``)."""
    return replace(evidence, days=(replace(evidence.days[0], **changes), *evidence.days[1:]))


def _bumped_day(evidence: ZoneEvidence, **changes: object) -> ZoneEvidence:
    """El día de Métricas con su exposición movida (``changes``: campos de ``InZoneFigures``)."""
    day = evidence.days[0]
    assert day.metrics.in_zone is not None
    zone_day = day.metrics.in_zone
    moved = replace(
        day.metrics, in_zone=replace(zone_day, figures=replace(zone_day.figures, **changes))
    )
    return _with_day(evidence, metrics=moved)


def test_one_millisecond_more_in_the_metrics_day_fails_c13_c2_and_c3() -> None:
    """La exposición del día de Métricas frente a la referencia, sin tolerancia: 1 ms más de
    confirmados lo nombran C13 (el día) y C2 y C3 (sus horas y sus franjas ya no suman el día)."""
    month = _month([EVENING])
    evidence = _bumped_day(_evidence(month, [EVENING], stored=_stored(month)), confirmed_ms=27_001)
    findings = {(f.check, f.view, f.part): f.difference_ms for f in check_zone(evidence).findings}
    assert findings == {
        (Check.C13, View.METRICS_DAY, "confirmed"): 1,
        (Check.C2, View.METRICS_DAY, "suma_de_horas:confirmed"): -1,
        (Check.C3, View.METRICS_DAY, "suma_de_franjas:confirmed"): -1,
    }


def test_the_status_of_the_metrics_day_is_the_one_of_the_monthly_rule() -> None:
    """R-EXP-7: el estado del día es el de la regla del indicador mensual (un día entero
    observable, ``computed``); otro estado lo nombra C13."""
    month = _month([EVENING])
    evidence = _bumped_day(
        _evidence(month, [EVENING], stored=_stored(month)), status=InZoneStatus.PARTIAL
    )
    findings = [
        (f.check, f.view, f.part, f.expected, f.found) for f in check_zone(evidence).findings
    ]
    assert findings == [(Check.C13, View.METRICS_DAY, "status", "computed", "partial")]


def test_the_summary_day_against_the_reference_c13() -> None:
    """p_resumen_igual_al_dia en el comprobador: el día del resumen de la Semana y el Mes frente a
    la referencia (C13, ``metricas_resumen``)."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month))
    day = evidence.days[0]
    assert day.summary is not None and day.summary.in_zone is not None
    moved = replace(day.summary, in_zone=replace(day.summary.in_zone, pending_ms=2))
    result = check_zone(_with_day(evidence, summary=moved))
    assert [(f.check, f.view, f.part, f.difference_ms) for f in result.findings] == [
        (Check.C13, View.METRICS_SUMMARY, "pending", 2)
    ]


def test_the_summary_hours_add_up_to_the_period_c2() -> None:
    """Las horas de pared del resumen suman el periodo, estado por estado (C2)."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month))
    (summary,) = evidence.summaries
    assert summary.in_zone_hours
    hours = tuple(
        replace(hour, totals=replace(hour.totals, confirmed_ms=hour.totals.confirmed_ms + 5))
        for hour in summary.in_zone_hours
    )
    result = check_zone(replace(evidence, summaries=(replace(summary, in_zone_hours=hours),)))
    assert [(f.check, f.view, f.part, f.difference_ms) for f in result.findings] == [
        (Check.C2, View.METRICS_SUMMARY, "suma_de_horas:confirmed", 5)
    ]


def test_the_summary_bands_add_up_to_the_period_c3() -> None:
    """Las franjas del resumen suman el periodo, estado por estado (C3)."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month))
    (summary,) = evidence.summaries
    assert summary.bands
    bands = tuple(replace(band, in_zone=StateTotals()) for band in summary.bands)
    result = check_zone(replace(evidence, summaries=(replace(summary, bands=bands),)))
    assert [(f.check, f.view, f.part, f.difference_ms) for f in result.findings] == [
        (Check.C3, View.METRICS_SUMMARY, "suma_de_franjas:confirmed", -27_000)
    ]


def test_the_observation_in_metrics_says_its_time_in_zone_and_what_it_adds_c7() -> None:
    """R-EXP-8: la cifra de la observación en Métricas es su tiempo en zona (no lo visto en marcha)
    y lo que aporta en la referencia; 1 ms menos en lo que aporta lo nombra C7."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], change_ms=-100, stored=_stored(month))
    day = evidence.days[0]
    (report,) = day.metrics.observations
    assert report.in_zone is not None
    assert (report.in_zone.time_in_zone_ms, report.in_zone.counted_ms) == (27_000, 27_000)
    assert report.exposure_ms == 26_900  # lo visto en marcha, aparte
    moved = replace(
        day.metrics,
        observations=(replace(report, in_zone=replace(report.in_zone, counted_ms=26_999)),),
    )
    result = check_zone(_with_day(evidence, metrics=moved))
    assert [
        (f.check, f.view, f.part, f.difference_ms) for f in result.findings if f.check is Check.C7
    ] == [(Check.C7, View.METRICS_OBSERVATIONS, f"aporte:{EVENING.episode_id}", -1)]


def test_the_controlled_days_of_the_history_against_the_reference_c14() -> None:
    """D3: el riesgo controlado del día del historial es el de la serie; 1 ms más lo nombra C14."""
    controlled = _episode("controlled-day", _local(DAY, 20, 0, 0), 15, "controlled_risk")
    month = _month([EVENING, controlled])
    evidence = _evidence(month, [EVENING, controlled], stored=_stored(month))
    assert evidence.days[0].controlled_history_ms == 15_000
    result = check_zone(_with_day(evidence, controlled_history_ms=15_001))
    assert [
        (f.check, f.view, f.part, f.difference_ms)
        for f in result.findings
        if f.view is View.CONTROLLED_DAYS
    ] == [(Check.C14, View.CONTROLLED_DAYS, "controlado", 1)]


def test_a_single_occupancy_day_in_metrics_has_no_hours_or_bands_c12() -> None:
    """R-EXP-9: en una zona unipersonal, Métricas solo da ventanas: unas horas las nombra C12."""
    month = _month([EVENING], single=True)
    evidence = _evidence(month, [EVENING], window=60, stored=_stored(month))
    day = evidence.days[0]
    assert day.metrics.in_zone is not None
    assert day.metrics.in_zone.hours == () and day.metrics.in_zone.windows != ()
    hours = (InZoneHour(21, StateTotals(confirmed_ms=27_000)),)
    moved = replace(day.metrics, in_zone=replace(day.metrics.in_zone, hours=hours))
    result = check_zone(_with_day(evidence, metrics=moved))
    findings = {(f.check, f.view, f.part): f.found for f in result.findings}
    assert findings[(Check.C12, View.METRICS_DAY, "horas_o_franjas")] == 1


def test_metrics_with_a_figure_where_there_is_no_hard_signal_fails_c10() -> None:
    """D11: sin señal dura, el día de Métricas que da una cifra lo nombra C10."""
    month = _month([], reason="Sin señal dura declarada")
    evidence = _bumped_day(
        _evidence(month, [EVENING]), status=InZoneStatus.COMPUTED, confirmed_ms=0
    )
    findings = {
        (f.check, f.view, f.part): (f.expected, f.found) for f in check_zone(evidence).findings
    }
    assert findings[(Check.C10, View.METRICS_DAY, "status")] == ("not_computable", "computed")
    assert (Check.C10, View.METRICS_SUMMARY, "status") not in findings


def test_a_partial_day_is_partial_in_metrics_and_in_the_reference() -> None:
    """R-EXP-7: con medio día observable, el día es ``partial`` con la regla del mensual, en la
    referencia y en Métricas: cuadra."""
    month = replace(_month([EVENING]), observable=(Span(START, _local(DAY, 12)),))
    evidence = _evidence(month, [EVENING])
    day = evidence.days[0]
    assert day.metrics.in_zone is not None
    assert day.metrics.in_zone.figures.status is InZoneStatus.PARTIAL
    result = check_zone(evidence)
    assert [f for f in result.findings if f.part == "status"] == []


def test_a_single_occupancy_summary_with_hours_that_add_up_still_fails_c12() -> None:
    """Revisión del PR 443, B4: en una zona unipersonal, un resumen con horas y franjas que suman
    el periodo no cuadra igual: C12 se compara siempre (ninguna hora ni franja)."""
    month = _month([EVENING], single=True)
    evidence = _evidence(month, [EVENING], window=60, stored=_stored(month))
    (summary,) = evidence.summaries
    whole = summary.in_zone
    assert whole is not None and whole.single_occupancy
    hours = (InZoneHour(21, StateTotals(confirmed_ms=whole.confirmed_ms or 0)),)
    result = check_zone(replace(evidence, summaries=(replace(summary, in_zone_hours=hours),)))
    findings = {(f.check, f.view, f.part): (f.expected, f.found) for f in result.findings}
    assert findings[(Check.C12, View.METRICS_SUMMARY, "horas_o_franjas")] == (0, 1)
    assert result.tallies[Check.C2].mismatches == 0


def test_a_shared_zone_summary_without_hours_or_bands_fails_c2() -> None:
    """Una zona que no es unipersonal, con cifras, tiene que dar las horas y las franjas de su
    resumen: si faltan, C2 lo nombra (no se da por cuadrado lo que no se miró)."""
    month = _month([EVENING])
    evidence = _evidence(month, [EVENING], stored=_stored(month))
    (summary,) = evidence.summaries
    result = check_zone(replace(evidence, summaries=(replace(summary, in_zone_hours=None),)))
    findings = {(f.check, f.view, f.part): (f.expected, f.found) for f in result.findings}
    assert findings == {(Check.C2, View.METRICS_SUMMARY, "horas_y_franjas"): ("present", "missing")}
