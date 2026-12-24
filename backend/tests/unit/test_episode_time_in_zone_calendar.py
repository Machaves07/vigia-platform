"""Los meses que toca un episodio y los que recorre el relleno (A-154, E4), y las listas cerradas de
``laz_0057`` frente a las del dominio. Solo datos generados."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from vigia_platform.accreditation.exposure.time_in_zone_admin import months_since
from vigia_platform.accreditation.exposure.time_in_zone_worker import months_of
from vigia_platform.loop.domain.episode_time_in_zone import CountedStatus
from vigia_platform.loop.domain.zone_exposure import EpisodeState

_TZ = "America/Bogota"
_PLANT = ZoneInfo(_TZ)
_BACKEND = Path(__file__).resolve().parents[2]


def _migration() -> Any:
    path = _BACKEND / "migrations" / "versions" / "laz_0057_episode_time_in_zone.py"
    spec = importlib.util.spec_from_file_location("laz_0057_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_an_episode_touches_the_months_of_the_plant_it_crosses() -> None:
    new_year = datetime(2027, 1, 1, tzinfo=_PLANT)
    assert months_of(new_year - timedelta(minutes=5), new_year + timedelta(minutes=5), _TZ) == (
        "2026-12",
        "2027-01",
    )
    # Termina justo a medianoche: no toca el mes siguiente; vacío, el de su instante.
    assert months_of(new_year - timedelta(hours=1), new_year, _TZ) == ("2026-12",)
    assert months_of(new_year, new_year, _TZ) == ("2027-01",)
    # En UTC ya es enero; en la planta, aún diciembre.
    late = datetime(2026, 12, 31, 22, 0, tzinfo=_PLANT)
    assert months_of(late, late + timedelta(minutes=1), _TZ) == ("2026-12",)


def test_the_backfill_walks_every_month_from_the_zone_until_now() -> None:
    created = datetime(2026, 11, 15, 9, 0, tzinfo=_PLANT)
    now = datetime(2027, 2, 1, 0, 30, tzinfo=_PLANT)
    assert months_since(created, now, _TZ) == ("2026-11", "2026-12", "2027-01", "2027-02")
    assert months_since(created, created, _TZ) == ("2026-11",)


def test_the_closed_lists_of_the_migration_are_the_domain_values() -> None:
    migration = _migration()
    assert set(migration.STATES) == {state.value for state in EpisodeState}
    assert set(migration.STATUSES) == {status.value for status in CountedStatus}
