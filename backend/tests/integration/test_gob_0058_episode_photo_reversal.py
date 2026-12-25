"""``gob_0058`` (contrato v1.8.0): desde ``laz_0057``, sobre una base propia, con filas de la imagen
anterior.

- **Arriba**: crea ``fleet.episode_photo_reversal`` con sus columnas, su clave, la clave foránea a
  la foto con borrado en cascada, el índice del borrado a los 12 meses, la seguridad por filas
  forzada (también a su dueño) con las dos políticas y los permisos de ``vigia_app`` (``SELECT``,
  ``INSERT`` y ``DELETE``; nunca ``UPDATE``). Las fotos que ya estaban no cambian. Repetida, nada.
- **Restricciones**: de 1 a 8 trozos, suma en hexadecimal de 64 y ningún trozo sin su foto.
- **Abajo** (vuelta atrás): ``downgrade`` no existe (``MIG001``, NFR-NUC-14); se vuelve
  redesplegando la imagen anterior, y su ``INSERT`` de la foto y su purga siguen funcionando sobre
  el esquema nuevo. Al borrar una foto con trozos, los trozos se van con ella.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import importlib.util
import secrets
import uuid
from pathlib import Path
from typing import Any, Final

import asyncpg  # type: ignore[import-untyped]
import pytest

from tests.identity_db import MigratedDatabase
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_node_api_process_context import _admin, _alembic

pytestmark = pytest.mark.integration

PREVIOUS_HEAD: Final = "laz_0057"
NOW: Final = dt.datetime(2026, 12, 22, 9, 30, tzinfo=dt.UTC)
MIGRATION: Final = (
    Path(__file__).resolve().parents[2]
    / "migrations"
    / "versions"
    / "gob_0058_episode_photo_reversal.py"
)
_PHOTO: Final = (
    "INSERT INTO fleet.episode_photo (organization_id, photo_id, plant_id, zone_id, node_id,"
    " episode_id, segment_index, classified_as, family, standard_id, standard_version,"
    " max_confidence, started_at, ended_at, received_at, expires_at, image_absent_reason,"
    " canonical_sha256, platform_record_id, zone_mode, record_id, photo_index, photo_role)"
    " VALUES ($1, $2, $3, $4, $5, $6, 0, 'finding', 'coexistence', $7, 1, 0.9, $8, $8, $8, $9,"
    " 'frame_unavailable', $10, $11, 'commissioning', NULL, 0, 'peak')"
)
"""El ``INSERT`` de una foto como lo hace la imagen anterior (sin trozos)."""
_PREVIOUS_PURGE: Final = (
    "DELETE FROM fleet.episode_photo AS p WHERE p.organization_id = $1"
    " AND p.zone_mode = 'commissioning' AND p.expires_at <= $2 RETURNING p.photo_id"
)
_REVERSAL: Final = (
    "INSERT INTO fleet.episode_photo_reversal (organization_id, photo_id, plant_id, frame_at,"
    " received_at, patch_count, patches, patches_sha256) VALUES ($1, $2, $3, $4, $4, $5, $6, $7)"
)
CHECK_VIOLATION: Final = "23514"
FOREIGN_KEY_VIOLATION: Final = "23503"
INSUFFICIENT_PRIVILEGE: Final = "42501"


def _photo(organization: uuid.UUID, plant: uuid.UUID) -> list[Any]:
    photo_id = uuid.uuid4()
    return [
        organization,
        photo_id,
        plant,
        *(uuid.uuid4() for _ in range(4)),
        NOW,
        NOW + dt.timedelta(days=30),
        photo_id.hex * 2,
        uuid.uuid4(),
    ]


async def _run(migrated: MigratedDatabase, sql: str, *args: Any, role: str | None = None) -> Any:
    connection = await migrated.connect(role)
    try:
        return await connection.fetch(sql, *args)
    finally:
        await connection.close()


def _sqlstate(migrated: MigratedDatabase, sql: str, *args: Any, role: str | None = None) -> str:
    try:
        asyncio.run(_run(migrated, sql, *args, role=role))
    except asyncpg.PostgresError as error:
        return str(error.sqlstate)
    return "ok"


def test_gob_0058_adds_the_patches_table_and_the_previous_image_keeps_working(
    postgres_endpoint: PostgresEndpoint,
) -> None:
    name = f"vigia_gob_0058_{secrets.token_hex(4)}"
    asyncio.run(_admin(postgres_endpoint, f"CREATE DATABASE {name}"))
    migrated = MigratedDatabase(
        postgres_endpoint, name, secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    )
    organization, plant = uuid.uuid4(), uuid.uuid4()
    try:
        _alembic(migrated, PREVIOUS_HEAD)
        before_photo = _photo(organization, plant)
        asyncio.run(_run(migrated, _PHOTO, *before_photo))
        select = "SELECT * FROM fleet.episode_photo ORDER BY photo_id"
        before = [dict(r) for r in asyncio.run(_run(migrated, select))]
        _alembic(migrated, "head")
        _alembic(migrated, "head")  # repetida, nada
        assert [dict(r) for r in asyncio.run(_run(migrated, select))] == before

        # Arriba: la tabla, sus columnas, su seguridad y sus permisos.
        columns = {
            r["column_name"]: (r["data_type"], r["is_nullable"])
            for r in asyncio.run(
                _run(
                    migrated,
                    "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
                    " WHERE table_schema = 'fleet' AND table_name = 'episode_photo_reversal'",
                )
            )
        }
        assert columns == {
            "organization_id": ("uuid", "NO"),
            "photo_id": ("uuid", "NO"),
            "plant_id": ("uuid", "NO"),
            "frame_at": ("timestamp with time zone", "NO"),
            "received_at": ("timestamp with time zone", "NO"),
            "patch_count": ("smallint", "NO"),
            "patches": ("bytea", "NO"),
            "patches_sha256": ("text", "NO"),
        }
        (flags,) = asyncio.run(
            _run(
                migrated,
                "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) AS owner"
                " FROM pg_class WHERE oid = 'fleet.episode_photo_reversal'::regclass",
            )
        )
        assert (flags["relrowsecurity"], flags["relforcerowsecurity"], flags["owner"]) == (
            True,
            True,
            "vigia_migrate",
        )
        policies = {
            (r["policyname"], r["permissive"])
            for r in asyncio.run(
                _run(
                    migrated,
                    "SELECT policyname, permissive FROM pg_policies WHERE schemaname = 'fleet'"
                    " AND tablename = 'episode_photo_reversal'",
                )
            )
        }
        assert policies == {
            ("organization_isolation", "PERMISSIVE"),
            ("provider_concession_scope", "RESTRICTIVE"),
        }
        privileges = {
            privilege: asyncio.run(
                _run(
                    migrated,
                    "SELECT has_table_privilege('vigia_app', 'fleet.episode_photo_reversal', $1)"
                    " AS granted",
                    privilege,
                )
            )[0]["granted"]
            for privilege in ("SELECT", "INSERT", "DELETE", "UPDATE", "TRUNCATE")
        }
        assert privileges == {
            "SELECT": True,
            "INSERT": True,
            "DELETE": True,
            "UPDATE": False,
            "TRUNCATE": False,
        }
        (foreign,) = asyncio.run(
            _run(
                migrated,
                "SELECT confdeltype::text AS confdeltype, confrelid::regclass::text AS parent"
                " FROM pg_constraint"
                " WHERE conname = 'episode_photo_reversal_photo'",
            )
        )
        assert (foreign["confdeltype"], foreign["parent"]) == ("c", "fleet.episode_photo")
        (index,) = asyncio.run(
            _run(
                migrated,
                "SELECT array_agg(a.attname::text ORDER BY k.ordinality) AS columns"
                " FROM pg_index x"
                " CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(n, ordinality)"
                " JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.n"
                " WHERE x.indexrelid = to_regclass('fleet.episode_photo_reversal_by_frame')",
            )
        )
        assert index["columns"] == ["organization_id", "frame_at"]

        # Restricciones: de 1 a 8 trozos, una suma bien formada y siempre con su foto.
        patches = b'[{"region":{}}]'
        digest = hashlib.sha256(patches).hexdigest()
        photo_id = before_photo[1]
        for count, sha in ((0, digest), (9, digest), (1, "A" * 64)):
            assert (
                _sqlstate(
                    migrated, _REVERSAL, organization, photo_id, plant, NOW, count, patches, sha
                )
                == CHECK_VIOLATION
            ), (count, sha)
        assert (
            _sqlstate(
                migrated, _REVERSAL, organization, uuid.uuid4(), plant, NOW, 1, patches, digest
            )
            == FOREIGN_KEY_VIOLATION
        )
        asyncio.run(
            _run(migrated, _REVERSAL, organization, photo_id, plant, NOW, 1, patches, digest)
        )
        # vigia_app sin contexto no ve ninguna fila (seguridad forzada) ni puede cambiarlas.
        reversal = "SELECT * FROM fleet.episode_photo_reversal"
        assert asyncio.run(_run(migrated, reversal, role="vigia_app")) == []
        assert (
            _sqlstate(
                migrated,
                "UPDATE fleet.episode_photo_reversal SET patch_count = 2",
                role="vigia_app",
            )
            == INSUFFICIENT_PRIVILEGE
        )

        # Abajo: no hay downgrade; la imagen anterior sigue insertando y purgando sus fotos.
        spec = importlib.util.spec_from_file_location("gob_0058_under_test", MIGRATION)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert (module.revision, module.down_revision) == ("gob_0058", "laz_0057")
        with pytest.raises(NotImplementedError):
            module.downgrade()
        later_photo = _photo(organization, plant)
        asyncio.run(_run(migrated, _PHOTO, *later_photo))
        gone = asyncio.run(
            _run(migrated, _PREVIOUS_PURGE, organization, NOW + dt.timedelta(days=31))
        )
        assert {r["photo_id"] for r in gone} == {before_photo[1], later_photo[1]}
        # Los trozos de la foto purgada se fueron con ella (cascada).
        assert asyncio.run(_run(migrated, reversal)) == []
    finally:
        asyncio.run(_admin(postgres_endpoint, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
