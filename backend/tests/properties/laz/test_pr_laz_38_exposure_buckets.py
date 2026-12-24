"""PR-LAZ-38: en una zona unipersonal los cubos de la distribución horaria tienen exactamente el
ancho de la ventana de agregación, y ningún cubo, etiqueta ni campo lleva nombre de turno, equipo
o grupo (TASK-322; BR-LAZ-122; PAT-LAZ-MAN-05; RF-PLA-19 salvaguarda (a)).

Sobre ``zones_with_privacy`` (las de PR-LAZ-02: unipersonal o no, ventanas de 15 a 480 con los
bordes y los divisores de la hora por delante) y episodios confirmados en instantes con cualquier
zona horaria y en plantas de varias zonas horarias (con cambio de hora y medias horas):

- unipersonal: cubos **todos** de la ventana, uno por ventana de la **cuadrícula única**
  (``GRID_ORIGIN``, la de ``occurred_at_bucket``; A-154 E4, R-EXP-9) con el minuto del día de la
  planta en que empieza; si no: 24 cubos de 60 minutos desde la medianoche local;
- cada rato cae en el cubo que contiene la hora local (de pared) **en que pasó** (A-154, D6): un
  episodio que cruza el borde de un cubo se reparte entre los dos, y los cubos suman lo confirmado;
- un cubo no tiene más campos que su inicio, su ancho y su cifra (ni en el cálculo, ni en la fila
  guardada, ni en la respuesta), y la ruta no acepta ni devuelve nada con nombre de persona,
  turno, equipo o grupo, ni otro parámetro que ``zone_id`` y ``period`` (sin desagregación).
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.routing import APIRoute
from hypothesis import given
from hypothesis import strategies as st

from tests.properties.laz.strategies.inbox import PrivacyZone, instants, zones_with_privacy
from tests.properties.laz.test_pr_laz_01_no_person_parameters import PERSON_WORDS, route_names
from vigia_platform.accreditation.adapters.http.exposure_routes import (
    ExposureHourlyBucketOut,
    exposure_router,
)
from vigia_platform.accreditation.exposure.compute import (
    EpisodeInput,
    HourlyBucket,
    Span,
    compute_exposure,
)
from vigia_platform.loop.domain.time_aggregation import bucket_start
from vigia_platform.loop.domain.zone_exposure import (
    EpisodeState,
    MinuteSlice,
    from_ms,
    hour_of_day,
    to_ms,
    window_of_day,
)

_TIMEZONES = st.sampled_from(
    ("America/Bogota", "Europe/Madrid", "Asia/Kolkata", "America/Santiago", "UTC")
)
GROUP_WORDS = frozenset({"group", "groups", "grupo", "grupos", "label", "labels", "etiqueta"})
"""BR-LAZ-122: ni grupo de trabajo; y ningún cubo lleva etiqueta (solo su inicio y su ancho)."""


def _wall_minute(moment: datetime, timezone: ZoneInfo) -> int:
    local = moment.astimezone(timezone)
    return local.hour * 60 + local.minute


def _minute(moment: datetime) -> datetime:
    """El minuto UTC que contiene ``moment``."""
    value = to_ms(moment)
    return from_ms(value - value % 60_000)


@st.composite
def slices(draw: st.DrawFn) -> list[MinuteSlice]:
    """Porciones confirmadas de la serie (A-154) en minutos cualesquiera."""
    return [
        MinuteSlice(
            minute_utc=_minute(moment),
            episode_id=uuid.UUID(int=index),
            state=EpisodeState.CONFIRMED,
            ms=amount,
        )
        for index, (moment, amount) in enumerate(
            draw(st.lists(st.tuples(instants(), st.integers(1, 60_000)), max_size=12))
        )
    ]


@given(zones_with_privacy(), _TIMEZONES, slices())
def test_pr_laz_38_buckets_have_exactly_the_window_width_in_single_occupancy_zones(
    zone: PrivacyZone, timezone_name: str, confirmed: list[MinuteSlice]
) -> None:
    timezone = ZoneInfo(timezone_name)
    if not zone.single_occupancy:
        buckets = hour_of_day(confirmed, timezone, 60)
        assert len(buckets) == 24
        assert sum(buckets) == sum(piece.ms for piece in confirmed)
        expected = [0] * len(buckets)
        for piece in confirmed:
            expected[_wall_minute(piece.minute_utc, timezone) // 60] += piece.ms
        assert list(buckets) == expected
        return
    width = zone.window_minutes
    if not confirmed:
        return
    first = min(piece.minute_utc for piece in confirmed)
    last = max(piece.minute_utc for piece in confirmed) + timedelta(minutes=1)
    found = dict(window_of_day(confirmed, timezone, width, Span(first, last)))
    assert sum(found.values()) == sum(piece.ms for piece in confirmed)
    # Cada porción, en la ventana de la cuadrícula única que contiene su instante.
    expected_windows: dict[int, int] = {}
    for piece in confirmed:
        key = _wall_minute(bucket_start(piece.minute_utc, width), timezone)
        expected_windows[key] = expected_windows.get(key, 0) + piece.ms
    assert {key: value for key, value in found.items() if value} == expected_windows


@given(zones_with_privacy(), _TIMEZONES, instants())
def test_pr_laz_38_the_indicator_uses_the_zone_window(
    zone: PrivacyZone, timezone_name: str, started_at: datetime
) -> None:
    episode = EpisodeInput(
        episode_id=uuid.uuid5(uuid.NAMESPACE_URL, "vigia/exposure/38"),
        family="dwell",
        tier="tier_1",
        started_at=started_at,
        ended_at=started_at + timedelta(minutes=5),
        last_seen_at=started_at + timedelta(minutes=5),
        condition_duration_ms=300_000,
        classification_outcome="confirmed",
    )
    result = compute_exposure(
        period=Span(started_at, episode.ended_at),
        episodes=(episode,),
        observable=(Span(started_at, episode.ended_at),),
        revoked=(),
        hard_signal=True,
        threshold_percent=80,
        timezone=ZoneInfo(timezone_name),
        single_occupancy=zone.single_occupancy,
        window_minutes=zone.window_minutes,
    )
    timezone = ZoneInfo(timezone_name)
    width = zone.window_minutes if zone.single_occupancy else 60
    buckets = result.hourly
    assert {bucket.width_minutes for bucket in buckets} == {width}
    if not zone.single_occupancy:
        assert [bucket.start_minute for bucket in buckets] == [i * 60 for i in range(24)]
    else:
        # La cuadrícula única: las ventanas que toca el periodo, por su minuto de inicio.
        starts = set()
        window = bucket_start(started_at, width)
        while window < episode.ended_at:
            starts.add(_wall_minute(window, timezone))
            window += timedelta(minutes=width)
        assert [bucket.start_minute for bucket in buckets] == sorted(starts)
    # Por instante (D6): cada trozo de minuto UTC del episodio, en el cubo de su instante.
    expected: dict[int, int] = {}
    moment = started_at
    while moment < episode.ended_at:
        step = min(episode.ended_at, _minute(moment) + timedelta(minutes=1))
        key = (
            _wall_minute(bucket_start(moment, width), timezone)
            if zone.single_occupancy
            else _wall_minute(moment, timezone) // 60 * 60
        )
        expected[key] = expected.get(key, 0) + to_ms(step) - to_ms(moment)
        moment = step
    assert {b.start_minute: b.confirmed_ms for b in buckets if b.confirmed_ms} == expected
    assert sum(expected.values()) == 300_000


def test_pr_laz_38_a_bucket_has_only_its_start_its_width_and_its_figure() -> None:
    assert [field.name for field in dataclasses.fields(HourlyBucket)] == [
        "start_minute",
        "width_minutes",
        "confirmed_ms",
    ]
    assert set(ExposureHourlyBucketOut.model_json_schema()["properties"]) == {
        "start_minute_of_day",
        "width_minutes",
        "confirmed_minutes",
    }


def test_pr_laz_38_the_route_has_no_shift_team_group_or_person_name_and_no_breakdown() -> None:
    (route,) = [
        route
        for route in exposure_router().routes
        if isinstance(route, APIRoute) and route.path == "/accreditation/exposure"
    ]
    names = list(route_names(route))
    assert {"zone_id", "period", "hourly_distribution", "start_minute_of_day"} <= {
        name for _, name in names
    }
    forbidden = PERSON_WORDS | GROUP_WORDS
    for place, name in names:
        words = set(name.lower().replace("-", "_").split("_"))
        assert not words & forbidden, (place, name)
    parameters = {param.name for param in route.dependant.query_params}
    assert parameters == {"zone_id", "period"}
