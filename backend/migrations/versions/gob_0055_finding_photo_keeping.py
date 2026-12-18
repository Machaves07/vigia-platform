"""El plazo de las fotos del hallazgo sale de su caso (R-3, A-148).

Revisión gob_0055. Desde aquí la foto del hallazgo no guarda fecha de borrado: hasta cuándo se
conserva se calcula con el estado de su caso (``fleet.adapters.postgres.photo_keeping``).

- ``expires_at`` pasa a **nulo** en las fotos del hallazgo ya guardadas. Es lo que las pone bajo la
  regla nueva y, además, lo que impide que la imagen anterior las borre con el plazo viejo si hay
  que volver a ella. No se borra ni se cambia nada más: ni la imagen, ni su suma, ni las de puesta
  en marcha.
- ``episode_photo_findings_by_age`` ``(organization_id, plant_id, received_at, photo_id)``, solo
  las del hallazgo: el borrado diario las recorre por antigüedad y mira solo las de más de un año.

**Candados.** La tabla fuerza la seguridad por filas también a su dueño, así que se levanta para
esta corrección y se repone en la misma transacción: nadie ve la tabla sin ella. Es un candado
exclusivo breve (la imagen vive aparte, en la TOAST, y no se reescribe); con ``lock_timeout`` de 5
s, si un escritor a medias lo retiene la migración falla entera y se repite. Al final comprueba que
no quedó ninguna foto del hallazgo con fecha.

**Vuelta atrás.** Redesplegar la imagen anterior: arranca sobre este esquema y, sin fecha, no borra
ninguna de estas fotos. A las que reciba entonces les pondría el plazo en días de su configuración:
``VIGIA_FINDING_PHOTO_RETENTION_DAYS`` a ``0`` antes de arrancarla. ``MINIMUM_SCHEMA_VERSION`` sube
a 55.
"""

from __future__ import annotations

from typing import Final

from alembic import op

revision: str = "gob_0055"
down_revision: str | None = "laz_0054"
branch_labels: None = None
depends_on: None = None

_STATEMENTS: Final = (
    "SET LOCAL lock_timeout = '5s'",
    "ALTER TABLE fleet.episode_photo NO FORCE ROW LEVEL SECURITY",
    "UPDATE fleet.episode_photo SET expires_at = NULL"
    " WHERE zone_mode = 'productive' AND expires_at IS NOT NULL",
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT FROM fleet.episode_photo
                   WHERE zone_mode = 'productive' AND expires_at IS NOT NULL) THEN
            RAISE EXCEPTION 'quedan fotos del hallazgo con fecha de borrado';
        END IF;
    END
    $$
    """,
    "ALTER TABLE fleet.episode_photo FORCE ROW LEVEL SECURITY",
    """
    CREATE INDEX episode_photo_findings_by_age
        ON fleet.episode_photo (organization_id, plant_id, received_at, photo_id)
        WHERE zone_mode = 'productive'
    """,
    "COMMENT ON COLUMN fleet.episode_photo.expires_at IS 'Vencimiento: en commissioning, de 1 a 90"
    " días; en productive, nulo: se conserva según el estado de su caso (A-148)'",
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
