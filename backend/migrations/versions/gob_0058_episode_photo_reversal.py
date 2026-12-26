"""Trozos originales cifrados de la foto del episodio (contrato v1.8.0; difuminado reversible).

Revisión gob_0058, aditiva: una tabla nueva, hija de ``fleet.episode_photo``.

``fleet.episode_photo_reversal`` guarda, como **dato opaco**, los ``reversal_patches`` que el nodo
manda con la foto desde v1.8.0: el recorte original de cada zona difuminada, cifrado en el nodo con
la llave **pública** del mes (``reversion-AAAA-MM``) de la bóveda. La plataforma no tiene la llave
privada: nunca los abre, nunca los sirve (consola, expediente, exportación) y no entran en la
cadena, como la foto (QF10).

- Una fila por foto con trozos. Clave ``(organization_id, photo_id)`` y clave foránea a la foto
  **con borrado en cascada**: sin la foto visible el trozo no sirve para nada, así que la purga de
  la foto (vencimiento, paso a ``productive`` o plazo del caso) se lleva también sus trozos.
- ``patches``: los bytes del JSON canónico (RFC 8785) de la lista tal como llegó, de 1 a 8 trozos
  (``patch_count``); ``patches_sha256``: su suma. Tope de 256 KB: el peor caso del contrato
  (131 072 bytes de cifrado en base64 más los sobres) mide unos 183 KB.
- ``frame_at``: el instante del cuadro. El borrado diario quita los trozos **a los 12 meses de
  ``frame_at``** (``purge_episode_photos``): es el mes de la llave (regla r6 del contrato), y a los
  12 meses se destruye la llave de ese mes en la bóveda.
- Índice ``(organization_id, frame_at)`` para ese borrado, que recorre la organización entera por
  antigüedad. Es la excepción documentada a «todo índice no único de ``fleet`` empieza por
  ``(organization_id, plant_id)``»: ninguna lectura por planta usa esta tabla.
- ``FORCE ROW LEVEL SECURITY`` con ``organization_isolation`` y la RESTRICTIVE
  ``provider_concession_scope``, como la foto. ``vigia_app``: ``SELECT``, ``INSERT`` y ``DELETE``;
  nunca ``UPDATE``. La cascada la ejecuta la base como dueña de la tabla.
- Limpieza automática con 50 tuplas muertas, en la tabla y en su TOAST, como ``gob_0043``.

**Vuelta atrás.** Solo hacia adelante (NFR-NUC-14, ``MIG001``): ``downgrade`` no existe. La imagen
anterior no lee ni escribe esta tabla y arranca igual sobre este esquema; la cascada solo actúa al
borrar una foto con trozos. ``MINIMUM_SCHEMA_VERSION`` sube a 58: la ingesta de esta imagen escribe
la tabla.
"""

from __future__ import annotations

from typing import Final

from alembic import op

revision: str = "gob_0058"
down_revision: str | None = "laz_0057"
branch_labels: None = None
depends_on: None = None

TABLE: Final = "episode_photo_reversal"
"""Tabla nueva de ``fleet``."""

MAX_PATCHES: Final = 8
"""``vigia_contracts.reversal.MAX_PATCHES``."""
MAX_PATCHES_BYTES: Final = 262_144
"""Tope de ``patches`` (JSON canónico de la lista)."""
VACUUM_THRESHOLD: Final = 50
"""Tuplas muertas que disparan la limpieza automática de la tabla y de su TOAST."""

_STATEMENTS = (
    f"""
    CREATE TABLE fleet.episode_photo_reversal (
        organization_id uuid NOT NULL,
        photo_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        frame_at timestamptz NOT NULL,
        received_at timestamptz NOT NULL,
        patch_count smallint NOT NULL
            CONSTRAINT episode_photo_reversal_patch_count
            CHECK (patch_count BETWEEN 1 AND {MAX_PATCHES}),
        patches bytea NOT NULL
            CONSTRAINT episode_photo_reversal_patches_size
            CHECK (octet_length(patches) BETWEEN 2 AND {MAX_PATCHES_BYTES}),
        patches_sha256 text NOT NULL
            CONSTRAINT episode_photo_reversal_patches_sha256_format
            CHECK (patches_sha256 ~ '^[0-9a-f]{{64}}$'),
        CONSTRAINT episode_photo_reversal_pkey PRIMARY KEY (organization_id, photo_id),
        CONSTRAINT episode_photo_reversal_photo
            FOREIGN KEY (organization_id, photo_id)
            REFERENCES fleet.episode_photo (organization_id, photo_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX episode_photo_reversal_by_frame
        ON fleet.episode_photo_reversal (organization_id, frame_at)
    """,
    "ALTER TABLE fleet.episode_photo_reversal ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE fleet.episode_photo_reversal FORCE ROW LEVEL SECURITY",
    """
    CREATE POLICY organization_isolation ON fleet.episode_photo_reversal
        AS PERMISSIVE FOR ALL TO PUBLIC
        USING (organization_id = shared.vigia_current_organization())
        WITH CHECK (organization_id = shared.vigia_current_organization())
    """,
    """
    CREATE POLICY provider_concession_scope ON fleet.episode_photo_reversal
        AS RESTRICTIVE FOR ALL TO PUBLIC
        USING (identity.rls_provider_scope_allows(organization_id, plant_id))
        WITH CHECK (identity.rls_provider_scope_allows(organization_id, plant_id))
    """,
    "GRANT SELECT, INSERT, DELETE ON fleet.episode_photo_reversal TO vigia_app",
    f"""
    ALTER TABLE fleet.episode_photo_reversal SET (
        autovacuum_vacuum_scale_factor = 0,
        autovacuum_vacuum_threshold = {VACUUM_THRESHOLD},
        toast.autovacuum_vacuum_scale_factor = 0,
        toast.autovacuum_vacuum_threshold = {VACUUM_THRESHOLD}
    )
    """,
    "COMMENT ON TABLE fleet.episode_photo_reversal IS 'Trozos originales cifrados de la foto"
    " (reversal_patches, contrato v1.8.0): dato opaco que la plataforma nunca abre ni sirve; se"
    " borran con la foto o a los 12 meses de frame_at; seguridad a nivel de fila forzada por"
    " organización y concesión de proveedor'",
    "COMMENT ON COLUMN fleet.episode_photo_reversal.patches IS 'JSON canónico (RFC 8785) de la"
    " lista reversal_patches tal como llegó; cifrado con la pública del mes; nunca sale en"
    " registros, métricas, trazas ni lecturas'",
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE vigia_migrate")
    for statement in _STATEMENTS:
        op.execute(statement)
    op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se revierte redesplegando la imagen anterior."
    )
