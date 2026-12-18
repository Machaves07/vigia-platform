"""``gob_0055`` (R-3, A-148): desde ``laz_0054``, sobre una base propia, con filas de la imagen
anterior.

- Quita la fecha **solo** a las fotos del hallazgo; las de puesta en marcha quedan como estaban, con
  todas sus columnas.
- La tabla sigue forzando la seguridad por filas, también a su dueño: ``vigia_app`` sin contexto no
  ve ninguna fila.
- Deja los dos índices: el de las fotos por planta y antigüedad y el de las constancias de borrado.
- **Vuelta atrás:** la purga de la imagen anterior, diez años después, ya no borra ninguna foto del
  hallazgo; ``downgrade`` no existe (se vuelve redesplegando la imagen anterior).
- Repetida, no cambia nada.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import secrets
import uuid
from typing import Any, Final

import pytest

from tests.identity_db import MigratedDatabase
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_node_api_process_context import _admin, _alembic

pytestmark = pytest.mark.integration

PREVIOUS_HEAD: Final = "laz_0054"
NOW: Final = dt.datetime(2026, 12, 17, 9, 30, tzinfo=dt.UTC)
DAY: Final = dt.timedelta(days=1)
_INSERT: Final = (
    "INSERT INTO fleet.episode_photo (organization_id, photo_id, plant_id, zone_id, node_id,"
    " episode_id, segment_index, classified_as, family, standard_id, standard_version,"
    " max_confidence, started_at, ended_at, received_at, expires_at, image_absent_reason,"
    " canonical_sha256, platform_record_id, zone_mode, record_id, photo_index, photo_role)"
    " VALUES ($1, $2, $3, $4, $5, $6, 0, 'finding', 'coexistence', $7, 1, 0.9, $8, $8, $8, $9,"
    " 'frame_unavailable', $10, $11, $12, $13, 0, 'peak')"
)
_PREVIOUS_PURGE: Final = (
    "DELETE FROM fleet.episode_photo AS p WHERE p.organization_id = $1 AND p.photo_id IN ("
    "SELECT q.photo_id FROM fleet.episode_photo AS q WHERE q.organization_id = $1"
    " AND q.expires_at <= $2 ORDER BY q.photo_id LIMIT 1000) AND p.expires_at <= $2"
    " RETURNING p.photo_id"
)
"""La purga de las vencidas de la imagen anterior, tal cual: ``expires_at <= now``, de los dos
modos."""


def _row(organization: uuid.UUID, mode: str, expires: dt.datetime | None) -> list[Any]:
    photo_id = uuid.uuid4()
    return [
        organization,
        photo_id,
        *(uuid.uuid4() for _ in range(5)),
        NOW,
        expires,
        photo_id.hex * 2,
        uuid.uuid4(),
        mode,
        uuid.uuid4() if mode == "productive" else None,
    ]


async def _fetch(migrated: MigratedDatabase, sql: str, *args: Any, role: str | None = None) -> Any:
    connection = await migrated.connect(role)
    try:
        return await connection.fetch(sql, *args)
    finally:
        await connection.close()


def test_gob_0055_frees_only_the_finding_photos_and_the_previous_image_deletes_none(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    name = f"vigia_gob_0055_{secrets.token_hex(4)}"
    asyncio.run(_admin(postgres_endpoint, f"CREATE DATABASE {name}"))
    migrated = MigratedDatabase(
        postgres_endpoint, name, secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    )
    organization = uuid.uuid4()
    try:
        _alembic(migrated, PREVIOUS_HEAD)
        rows = {
            "hallazgo con fecha": _row(organization, "productive", NOW + 30 * DAY),
            "hallazgo sin fecha": _row(organization, "productive", None),
            "puesta en marcha": _row(organization, "commissioning", NOW + 30 * DAY),
        }
        for row in rows.values():
            asyncio.run(_fetch(migrated, _INSERT, *row))
        select = "SELECT * FROM fleet.episode_photo ORDER BY photo_id"
        before = {r["photo_id"]: dict(r) for r in asyncio.run(_fetch(migrated, select))}
        _alembic(migrated, "head")
        _alembic(migrated, "head")  # repetida, nada
        after = {r["photo_id"]: dict(r) for r in asyncio.run(_fetch(migrated, select))}
        assert set(after) == set(before)
        for case, row in rows.items():
            old, new = before[row[1]], after[row[1]]
            changed = {key for key in old if old[key] != new[key]}
            assert changed == ({"expires_at"} if case == "hallazgo con fecha" else set()), case
            assert new["expires_at"] is None or new["zone_mode"] == "commissioning", case
        (flags,) = asyncio.run(
            _fetch(
                migrated,
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE oid = 'fleet.episode_photo'::regclass",
            )
        )
        assert (flags["relrowsecurity"], flags["relforcerowsecurity"]) == (True, True)
        assert asyncio.run(_fetch(migrated, select, role="vigia_app")) == []
        indexes = {
            r["indexrelid"]
            for r in asyncio.run(
                _fetch(
                    migrated,
                    "SELECT indexrelid::regclass::text FROM pg_index WHERE indexrelid IN ("
                    "to_regclass('fleet.episode_photo_findings_by_age'),"
                    " to_regclass('shared.audit_entry_finding_photos_deleted'))",
                )
            )
        }
        assert indexes == {
            "fleet.episode_photo_findings_by_age",
            "shared.audit_entry_finding_photos_deleted",
        }
        # Vuelta atrás: la imagen anterior, diez años después, solo borra la de puesta en marcha.
        later = NOW + 3653 * DAY
        gone = asyncio.run(_fetch(migrated, _PREVIOUS_PURGE, organization, later))
        assert {r["photo_id"] for r in gone} == {rows["puesta en marcha"][1]}
    finally:
        asyncio.run(_admin(postgres_endpoint, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
