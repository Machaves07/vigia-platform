"""PR-LAZ-02: agregación temporal en zonas unipersonales (TASK-307; BR-LAZ-06 y 07;
PAT-LAZ-MAN-05).

- ``aggregate(ts, window_start, window_minutes)`` devuelve ``window_start`` más un múltiplo
  **exacto** de la ventana, nunca posterior a ``ts`` y a menos de una ventana de él; es
  idempotente, no depende de la zona horaria en que llega ``ts`` y coincide con el cubo de la
  proyección (``fold.aggregation_bucket``) sobre la misma cuadrícula. Fuera de [15, 480], una
  ventana que no es entera (también ``True``) o una marca sin zona horaria: ``ValueError``.
- Sobre las filas de ``findings_over_time``: con ``single_occupancy_zone = true`` **toda** marca
  del elemento de la bandeja (y de su vista HTTP) es múltiplo exacto del inicio de la ventana; con
  ``false``, la marca es la exacta (al milisegundo de la vista). La fila no cambia: la agregación
  es solo de presentación (el ``content_hash`` del registro no se toca: lo comprueba
  ``tests/integration/test_loop_inbox_routes.py`` contra el expediente real).
- Ampliada al **detalle** y al **historial** (TASK-342): sobre ``detail_inputs`` (todo lo que el
  servicio lee, con cada puerto respondiendo o no), las marcas de la respuesta HTTP son
  **exactamente** las del oráculo ``marks``, cada una presentada (en zona unipersonal, el inicio
  de su ventana; si no, la exacta al milisegundo): ninguna falta, ninguna sobra y ninguna sale
  sin agregar. Ningún campo de marca (``*_at``, ``since``, ``effective_*``) sale en otro formato.
  Lo leído no cambia y el ``content_hash`` de cada registro sale tal cual (contra el expediente
  real: ``tests/integration/test_loop_detail_routes.py``).
"""

from __future__ import annotations

import copy
import re
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.properties.laz.strategies.detail import (
    classification_rows,
    detail_inputs,
    history_marks,
    marks,
    review_resolution_rows,
)
from tests.properties.laz.strategies.inbox import (
    PrivacyZone,
    findings_over_time,
    instants,
    windows,
    zones_with_privacy,
)
from vigia_platform.loop.adapters.http.findings_routes import (
    detail_view,
    history_view,
    item_view,
)
from vigia_platform.loop.application.detail import classification_history, finding_detail
from vigia_platform.loop.application.inbox import inbox_item
from vigia_platform.loop.calendar.business_days import age_in_days
from vigia_platform.loop.domain.time_aggregation import (
    GRID_ORIGIN,
    MAX_WINDOW_MINUTES,
    MIN_WINDOW_MINUTES,
    aggregate,
    bucket_start,
    presented,
)
from vigia_platform.loop.projection.fold import aggregation_bucket
from vigia_platform.shared.signing.keys import format_timestamp


def _on_grid(moment: datetime, window: int, origin: datetime = GRID_ORIGIN) -> bool:
    return (moment - origin) % timedelta(minutes=window) == timedelta(0)


@given(instants(), instants(), windows())
def test_aggregate_is_the_exact_start_of_the_window_that_contains_the_mark(
    ts: datetime, window_start: datetime, window: int
) -> None:
    result = aggregate(ts, window_start, window)
    assert result.utcoffset() == timedelta(0)
    assert _on_grid(result, window, window_start)
    assert result <= ts < result + timedelta(minutes=window)
    assert aggregate(result, window_start, window) == result
    assert aggregate(ts.astimezone(UTC), window_start.astimezone(UTC), window) == result


@given(instants(), windows())
def test_the_default_grid_is_the_bucket_grid_of_the_projection(ts: datetime, window: int) -> None:
    assert aggregate(ts, window_minutes=window) == bucket_start(ts, window)
    assert bucket_start(ts, window) == aggregation_bucket(ts.astimezone(UTC), window)
    assert presented(ts, single_occupancy=True, window_minutes=window) == bucket_start(ts, window)
    assert presented(ts, single_occupancy=False, window_minutes=window) == ts


@given(
    instants(),
    st.one_of(
        st.integers(max_value=MIN_WINDOW_MINUTES - 1),
        st.integers(min_value=MAX_WINDOW_MINUTES + 1),
        st.just(True),
        st.floats(MIN_WINDOW_MINUTES, MAX_WINDOW_MINUTES),
    ),
)
def test_a_window_outside_15_to_480_minutes_is_rejected(ts: datetime, window: Any) -> None:
    with pytest.raises(ValueError, match="ventana"):
        aggregate(ts, GRID_ORIGIN, window)
    with pytest.raises(ValueError, match="ventana"):
        presented(ts, single_occupancy=True, window_minutes=window)


def test_the_borders_of_the_window_range_are_accepted() -> None:
    moment = datetime(2026, 10, 19, 23, 59, 59, 999999, tzinfo=UTC)
    assert aggregate(moment, GRID_ORIGIN, MIN_WINDOW_MINUTES) == datetime(
        2026, 10, 19, 23, 45, tzinfo=UTC
    )
    assert aggregate(moment, GRID_ORIGIN, MAX_WINDOW_MINUTES) == datetime(
        2026, 10, 19, 16, 0, tzinfo=UTC
    )
    # Justo en el inicio de una ventana, la marca es su propio inicio.
    start = datetime(2026, 10, 19, 16, 0, tzinfo=UTC)
    assert aggregate(start, GRID_ORIGIN, MAX_WINDOW_MINUTES) == start
    assert aggregate(start - timedelta(microseconds=1), GRID_ORIGIN, MAX_WINDOW_MINUTES) == (
        datetime(2026, 10, 19, 8, 0, tzinfo=UTC)
    )


def test_a_mark_without_time_zone_is_rejected() -> None:
    naive = datetime(2026, 10, 19, 10, 0)  # noqa: DTZ001 - la marca ingenua es la entrada inválida
    with pytest.raises(ValueError, match="zona horaria"):
        aggregate(naive, GRID_ORIGIN, 60)
    with pytest.raises(ValueError, match="zona horaria"):
        aggregate(datetime(2026, 10, 19, tzinfo=UTC), naive, 60)


def _marks(row: dict[str, Any]) -> list[tuple[str, datetime | None]]:
    """Las marcas reales de la fila, con el nombre de la marca que las presenta."""

    def instant(value: Any) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value)

    marks = [("occurred_at", instant(row["occurred_at_exact"])), ("due_at", instant(row["due_at"]))]
    if row["zone_agreement_revoked"]:
        marks.append(("since", instant(row["zone_agreement_revoked_at"])))
    return marks


def _shown(view: dict[str, Any], name: str) -> str | None:
    if name == "since":
        (notice,) = [n for n in view["notices"] if n["code"] == "agreement_revoked"]
        value: str | None = notice["since"]
        return value
    shown: str | None = view[name]
    return shown


@given(st.data(), zones_with_privacy())
def test_pr_laz_02_every_mark_of_an_item_is_aggregated_only_in_single_occupancy_zones(
    data: st.DataObject, zone: Any
) -> None:
    rows = data.draw(findings_over_time(zone))
    for row in rows:
        before = copy.deepcopy(row)
        item = inbox_item(row)
        view = item_view(item).model_dump(mode="json")
        assert row == before  # la fila (y el expediente) no cambia
        assert item.time_aggregated is zone.single_occupancy
        assert view["aggregation_window_minutes"] == (
            zone.window_minutes if zone.single_occupancy else None
        )
        for name, real in _marks(row):
            shown = _shown(view, name)
            if real is None:
                assert shown is None
                continue
            assert shown is not None
            moment = datetime.fromisoformat(shown)
            if zone.single_occupancy:
                assert _on_grid(moment, zone.window_minutes), (name, shown)
                assert moment <= real < moment + timedelta(minutes=zone.window_minutes)
            else:
                assert shown == format_timestamp(real.astimezone(UTC)), (name, shown)
        # A-141: ni los segundos de exposición ni el plazo acotan más que la ventana.
        assert view["exposure_ms"] == (None if zone.single_occupancy else row["exposure_ms"])
        if zone.single_occupancy and row["reception"] is not None:
            for name in ("started_at", "last_received_at"):
                window = bucket_start(
                    datetime.fromisoformat(row["reception"][name]), zone.window_minutes
                )
                for seconds in (0, zone.window_minutes * 60 - 1):
                    moment = window + timedelta(seconds=seconds)
                    anywhere = {**row["reception"], name: moment.isoformat()}
                    assert (
                        inbox_item({**row, "reception": anywhere}).answer_last_day
                        == item.answer_last_day
                    )
        # El cursor es el cubo de la proyección, nunca la marca exacta.
        assert item.cursor.occurred_at_bucket == datetime.fromisoformat(row["occurred_at_bucket"])


@given(st.data(), zones_with_privacy(), instants())
def test_in_a_single_occupancy_zone_the_age_says_only_days_counted_from_the_window_start(
    data: st.DataObject, zone: Any, now: datetime
) -> None:
    """A3: la antigüedad en zona unipersonal parte del inicio de la ventana y solo dice días: el
    minuto dentro de la ventana no la mueve, ni al cruzar la medianoche."""
    single = PrivacyZone(zone.zone_id, True, zone.window_minutes)
    row = data.draw(findings_over_time(single, max_size=1))[0]
    start = bucket_start(datetime.fromisoformat(row["occurred_at_exact"]), single.window_minutes)
    later = max(now, start + timedelta(minutes=single.window_minutes))
    ages = {
        inbox_item({**row, "occurred_at_exact": moment.isoformat()}, None, later).age_days
        for moment in (
            start,
            start + timedelta(seconds=1),
            start + timedelta(minutes=single.window_minutes) - timedelta(microseconds=1),
        )
    }
    assert ages == {age_in_days(start, later, row["timezone"])}, ages
    (age,) = ages
    assert type(age) is int and age >= 0


@given(st.data())
def test_the_day_to_answer_never_tells_on_which_side_of_midnight_it_was(
    data: st.DataObject,
) -> None:
    """A-141: la ventana de 00:00 a 08:00 UTC contiene la medianoche de Bogotá (05:00 UTC). El plazo
    en días hábiles cambia con el día de la recepción, así que diría en qué parte de ella fue."""
    zone = PrivacyZone(uuid.uuid4(), single_occupancy=True, window_minutes=480)
    (row,) = data.draw(findings_over_time(zone, max_size=1))
    days = set()
    for hour in (4, 6):
        moment = datetime(2026, 12, 2, hour, tzinfo=UTC).isoformat()
        reception = {"started_at": moment, "last_received_at": moment, "segments": 1}
        days.add(inbox_item({**row, "reception": reception}).answer_last_day)
    assert len(days) == 1 and None not in days


# --- el detalle y el historial (TASK-342) -------------------------------------------------------

_STAMP: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_MARK_KEYS: Final = re.compile(r"(_at|^since|^effective_from|^effective_until|_since)$")


def _leaves(value: Any, key: str = "") -> Iterator[tuple[str, Any]]:
    """``(clave, valor)`` de cada hoja de la respuesta JSON, recursivamente."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _leaves(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item, key)
    else:
        yield key, value


def _expected(real: list[datetime], zone: PrivacyZone) -> Counter[str]:
    return Counter(
        format_timestamp(
            presented(
                moment, single_occupancy=zone.single_occupancy, window_minutes=zone.window_minutes
            )
        )
        for moment in real
    )


def _assert_marks(view: dict[str, Any], real: list[datetime], zone: PrivacyZone) -> None:
    leaves = list(_leaves(view))
    for key, value in leaves:
        if _MARK_KEYS.search(key):
            assert value is None or _STAMP.fullmatch(value), (key, value)
    stamps = [value for _, value in leaves if isinstance(value, str) and _STAMP.fullmatch(value)]
    assert Counter(stamps) == _expected(real, zone)
    if zone.single_occupancy:
        for stamp in stamps:
            assert _on_grid(datetime.fromisoformat(stamp), zone.window_minutes), stamp


@given(st.data(), zones_with_privacy())
def test_pr_laz_02_every_mark_of_the_detail_is_aggregated_only_in_single_occupancy_zones(
    data: st.DataObject, zone: PrivacyZone
) -> None:
    inputs = data.draw(detail_inputs(zone))
    read = (inputs.subject, inputs.episode, inputs.classifications, inputs.actions)
    before = copy.deepcopy((*read, inputs.analyses))
    view = detail_view(finding_detail(inputs)).model_dump(mode="json")
    assert (*read, inputs.analyses) == before  # lo leído no cambia: solo es presentación
    assert view["time_aggregated"] is zone.single_occupancy
    assert view["aggregation_window_minutes"] == (
        zone.window_minutes if zone.single_occupancy else None
    )
    _assert_marks(view, marks(inputs), zone)
    assert [r["content_hash"] for r in view["records"]] == [r.content_hash for r in inputs.records]


@given(st.data(), zones_with_privacy())
def test_pr_laz_02_every_mark_of_the_history_is_aggregated_only_in_single_occupancy_zones(
    data: st.DataObject, zone: PrivacyZone
) -> None:
    (subject,) = data.draw(findings_over_time(zone, min_size=1, max_size=1))
    rows = data.draw(classification_rows())
    resolutions = data.draw(review_resolution_rows())
    before = copy.deepcopy((rows, resolutions))
    view = history_view(classification_history(subject, rows, resolutions)).model_dump(mode="json")
    assert (rows, resolutions) == before
    assert view["time_aggregated"] is zone.single_occupancy
    assert [c["sequence_in_subject"] for c in view["classifications"]] == [
        r["sequence_in_subject"] for r in rows
    ]
    # La resolución de la cola va aparte (VIG-359) y su marca también se agrega.
    assert [r["resolution_id"] for r in view["review_resolutions"]] == [
        r["resolution_id"] for r in resolutions
    ]
    _assert_marks(view, history_marks(rows, resolutions), zone)
