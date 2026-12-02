"""Horario de turnos por planta: ``fleet.plant_shift_schedule`` (TASK-618; V3.3, V3.9).

Revisión gob_0051, aditiva y solo hacia adelante (NFR-NUC-14). Orden de la torre: nuc_0048 →
gob_0049 → laz_0050 (TASK-619) → gob_0051; hasta fusionar #359, ``down_revision`` es gob_0049.

- ``fleet.plant_shift_schedule`` (⛓ solo anexar): una fila por versión del horario de la planta
  (``version`` 1, 2…), con los turnos (``shifts``: de 1 a 6 objetos ``{code, start_local,
  end_local}``, validados por la aplicación: cubren las 24 h sin huecos ni solapes), los dos
  umbrales de las alarmas de señales de TASK-629 (``signal_stuck_hours`` de 1 a 168, **24** por
  omisión; ``signal_invalid_percent`` de 1 a 100, **5** por omisión), desde cuándo rige
  (``effective_from``), quién y por qué (``set_by``, ``reason_es`` de 10 a 500) y cuándo se guardó.
  La vigente en un instante es la última con ``effective_from`` anterior o igual.
- Clave ``(organization_id, plant_id, version)`` y clave foránea a la planta de la organización.
- ``FORCE ROW LEVEL SECURITY`` con las dos políticas de las tablas de ``fleet``
  (``organization_isolation`` y la RESTRICTIVE ``provider_concession_scope`` por planta).
- ``vigia_app``: ``SELECT`` e ``INSERT``; actualizar, borrar o vaciar falla (disparadores
  ``ENABLE ALWAYS``).

``MINIMUM_SCHEMA_VERSION`` sube a 51: la tarea ``summarize_zone_shifts`` y las rutas del horario
leen y escriben esta tabla.
"""

from __future__ import annotations

from alembic import op

revision: str = "gob_0051"
down_revision: str | None = "gob_0049"
branch_labels: None = None
depends_on: None = None

TABLE = "plant_shift_schedule"

_STATEMENTS = (
    """
    CREATE TABLE fleet.plant_shift_schedule (
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        version integer NOT NULL CONSTRAINT plant_shift_schedule_version CHECK (version >= 1),
        shifts jsonb NOT NULL CONSTRAINT plant_shift_schedule_shifts CHECK (
            jsonb_typeof(shifts) = 'array'
            AND jsonb_array_length(shifts) BETWEEN 1 AND 6
        ),
        signal_stuck_hours integer NOT NULL DEFAULT 24
            CONSTRAINT plant_shift_schedule_signal_stuck_hours
                CHECK (signal_stuck_hours BETWEEN 1 AND 168),
        signal_invalid_percent integer NOT NULL DEFAULT 5
            CONSTRAINT plant_shift_schedule_signal_invalid_percent
                CHECK (signal_invalid_percent BETWEEN 1 AND 100),
        effective_from timestamptz NOT NULL,
        set_by uuid NOT NULL,
        reason_es text NOT NULL CONSTRAINT plant_shift_schedule_reason_length
            CHECK (char_length(reason_es) BETWEEN 10 AND 500),
        created_at timestamptz NOT NULL,
        CONSTRAINT plant_shift_schedule_pkey PRIMARY KEY (organization_id, plant_id, version),
        CONSTRAINT plant_shift_schedule_plant_fkey FOREIGN KEY (organization_id, plant_id)
            REFERENCES identity.plant (organization_id, plant_id)
    )
    """,
    "ALTER TABLE fleet.plant_shift_schedule ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE fleet.plant_shift_schedule FORCE ROW LEVEL SECURITY",
    """
    CREATE POLICY organization_isolation ON fleet.plant_shift_schedule
        AS PERMISSIVE FOR ALL TO PUBLIC
        USING (organization_id = shared.vigia_current_organization())
        WITH CHECK (organization_id = shared.vigia_current_organization())
    """,
    """
    CREATE POLICY provider_concession_scope ON fleet.plant_shift_schedule
        AS RESTRICTIVE FOR ALL TO PUBLIC
        USING (identity.rls_provider_scope_allows(organization_id, plant_id))
        WITH CHECK (identity.rls_provider_scope_allows(organization_id, plant_id))
    """,
    """
    CREATE TRIGGER append_only_update BEFORE UPDATE ON fleet.plant_shift_schedule
        FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()
    """,
    """
    CREATE TRIGGER append_only_delete BEFORE DELETE ON fleet.plant_shift_schedule
        FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()
    """,
    """
    CREATE TRIGGER append_only_no_truncate BEFORE TRUNCATE ON fleet.plant_shift_schedule
        FOR EACH STATEMENT EXECUTE FUNCTION shared.vigia_reject_mutation()
    """,
    "ALTER TABLE fleet.plant_shift_schedule ENABLE ALWAYS TRIGGER append_only_update",
    "ALTER TABLE fleet.plant_shift_schedule ENABLE ALWAYS TRIGGER append_only_delete",
    "ALTER TABLE fleet.plant_shift_schedule ENABLE ALWAYS TRIGGER append_only_no_truncate",
    "GRANT SELECT, INSERT ON fleet.plant_shift_schedule TO vigia_app",
    """
    COMMENT ON TABLE fleet.plant_shift_schedule IS
        'Horario de turnos de la planta por versión (TASK-618) ⛓ solo anexar; seguridad a nivel'
        ' de fila forzada por organización y concesión de proveedor'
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
