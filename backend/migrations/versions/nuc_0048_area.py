"""Nivel área: ``identity.area`` y ``identity.zone.area_id`` (TASK-620; V3.10 y § 6 del plan).

Revisión nuc_0048, aditiva y solo hacia adelante (NFR-NUC-14). La jerarquía pasa a ser
organización → planta → **área** → zona. El área es solo agrupación, no alcance de seguridad:
los permisos, las concesiones y el aislamiento siguen por organización, planta y zona.

- ``identity.area`` (organización, planta, código, nombre, estado y auditoría de alta y de último
  cambio): el ``code`` tiene la forma de los de planta y zona y es único en su planta; el nombre,
  de 1 a 120 como el de la zona; ``status`` ``active`` o ``retired``. La clave foránea compuesta
  ``(organization_id, plant_id)`` hace que la base garantice que el área es de una planta de su
  organización, y ``(organization_id, plant_id, area_id)`` única es la que referencia la zona.
- ``identity.zone.area_id``, nula: las zonas de hoy siguen sin área. Su clave foránea compuesta
  ``(organization_id, plant_id, area_id)`` hace que una zona solo pertenezca a un área de **su**
  planta (con ``area_id`` nula no se comprueba, ``MATCH SIMPLE``).
- Seguridad a nivel de fila **forzada** en ``identity.area`` con las dos políticas de las tablas
  con planta de ``nuc_0004``: ``organization_isolation`` (permisiva) y
  ``provider_concession_scope`` (restrictiva, con ``identity.rls_provider_scope_allows``). Un
  contexto de proveedor solo ve las áreas de la planta concedida.
- ``vigia_app``: ``SELECT`` e ``INSERT`` en ``identity.area``, ``UPDATE`` solo de ``name``,
  ``status``, ``updated_at`` y ``updated_by`` (el código, la planta y el alta no cambian), y
  ``UPDATE`` de ``area_id`` en ``identity.zone``. Nunca ``DELETE``: un área se retira.

``MINIMUM_SCHEMA_VERSION`` sube a 48: la imagen lee ``identity.area`` en ``GET /hierarchy``.
"""

from __future__ import annotations

from alembic import op

revision: str = "nuc_0048"
down_revision: str | None = "gob_0047"
branch_labels: None = None
depends_on: None = None

_CODE = "^[A-Z0-9-]{2,32}$"
"""La forma del código de planta y zona (``nuc_0004``)."""

_STATEMENTS = (
    f"""
    CREATE TABLE identity.area (
        area_id uuid PRIMARY KEY,
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        code text NOT NULL CONSTRAINT area_code_format CHECK (code ~ '{_CODE}'),
        name text NOT NULL CONSTRAINT area_name_length CHECK (char_length(name) BETWEEN 1 AND 120),
        status text NOT NULL DEFAULT 'active'
            CONSTRAINT area_status_values CHECK (status IN ('active', 'retired')),
        created_at timestamptz NOT NULL,
        created_by uuid NOT NULL REFERENCES identity.user_account (user_id),
        updated_at timestamptz NOT NULL,
        updated_by uuid NOT NULL REFERENCES identity.user_account (user_id),
        CONSTRAINT area_plant_fkey FOREIGN KEY (organization_id, plant_id)
            REFERENCES identity.plant (organization_id, plant_id),
        CONSTRAINT area_code_unique UNIQUE (plant_id, code),
        CONSTRAINT area_organization_plant_area UNIQUE (organization_id, plant_id, area_id),
        CONSTRAINT area_updated_not_before_created CHECK (updated_at >= created_at)
    )
    """,
    """
    ALTER TABLE identity.zone
        ADD COLUMN area_id uuid,
        ADD CONSTRAINT zone_area_fkey FOREIGN KEY (organization_id, plant_id, area_id)
            REFERENCES identity.area (organization_id, plant_id, area_id)
    """,
    "CREATE INDEX zone_area ON identity.zone (area_id) WHERE area_id IS NOT NULL",
    "ALTER TABLE identity.area ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE identity.area FORCE ROW LEVEL SECURITY",
    """
    CREATE POLICY organization_isolation ON identity.area AS PERMISSIVE FOR ALL TO PUBLIC
        USING (organization_id = shared.vigia_current_organization())
        WITH CHECK (organization_id = shared.vigia_current_organization())
    """,
    """
    CREATE POLICY provider_concession_scope ON identity.area AS RESTRICTIVE FOR ALL TO PUBLIC
        USING (identity.rls_provider_scope_allows(organization_id, plant_id))
        WITH CHECK (identity.rls_provider_scope_allows(organization_id, plant_id))
    """,
    "GRANT SELECT, INSERT ON identity.area TO vigia_app",
    "GRANT UPDATE (name, status, updated_at, updated_by) ON identity.area TO vigia_app",
    "GRANT UPDATE (area_id) ON identity.zone TO vigia_app",
    """
    COMMENT ON TABLE identity.area IS
        'Area (TASK-620, V3.10): agrupación de zonas de una planta, sin alcance de seguridad;'
        ' seguridad a nivel de fila forzada por organización'
    """,
    """
    COMMENT ON COLUMN identity.zone.area_id IS
        'Área de la zona en su misma planta (TASK-620); nula en las zonas sin área'
    """,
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
