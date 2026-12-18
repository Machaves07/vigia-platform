"""Control temporal de una acción y aprobación del uso sin acuerdo (A-143 y A-144; entrega 7, 7D).

Revisión laz_0054, aditiva: dos tablas nuevas y dos columnas con valor por defecto.

- ``loop.interim_control``: qué protege a las personas mientras llega la solución definitiva de una
  acción. Una fila por registro ``interim_control_recorded``: la primera de la acción no cita a
  ninguna y cada revisión cita a la anterior (``previous_control_id``). Los dos índices únicos hacen
  de ellas **una sola cadena** por acción: dos revisiones simultáneas no caben. La fila no se
  reescribe; lo único que ``vigia_app`` puede tocar es ``notified_at``, la marca con que la tarea
  diaria avisa **una vez** de la revisión que llegó a su fecha. El hallazgo, su estado y la fecha de
  la acción no cambian: por eso no toca ``loop.finding_state`` ni ``loop.corrective_action``.
- ``catalog.usage_approval_without_agreement`` (**solo anexar**): quién aprobó el uso de una
  zona sin acuerdo firmado, por qué y cuándo, con el acta de comisionamiento. La compuerta de
  uso la cita en ``record_id``; nunca se crea un acuerdo que no existe (A-144, punto 3).
- ``interim_control_review_default_days`` (15) e ``interim_control_review_max_days`` (30) en
  ``loop.plant_loop_configuration``: entre 1 y 30, y el primero no pasa del segundo.

**Candados.** No toca el expediente. ``ADD COLUMN`` con un valor por defecto constante no reescribe
la tabla, y las claves foráneas piden un candado breve en las tablas que citan. Con
``lock_timeout`` de 5 s, si un escritor a medias lo retiene la migración falla entera y se repite.

**Vuelta atrás.** El esquema solo se amplía, pero la imagen que lo usa guarda al arrancar tipos de
registro, eventos y una tarea nuevos, y la imagen anterior **no arranca** si encuentra uno que no
conoce (BR-NUC-52). Antes de instalarla se copia la base con la ingesta parada: volver atrás es
restaurar esa copia. ``MINIMUM_SCHEMA_VERSION`` sube a 54.
"""

from __future__ import annotations

from typing import Final

from alembic import op

from migrations.laz_policies import retention_tag, row_security

revision: str = "laz_0054"
down_revision: str | None = "nuc_0053"
branch_labels: None = None
depends_on: None = None

CONTROL: Final = "interim_control"
APPROVAL: Final = "usage_approval_without_agreement"
PROTECTIONS: Final = ("restricted_access", "work_only_when_stopped", "provisional_guard", "other")
"""Los valores de ``InterimProtection`` (una prueba exige que coincidan)."""
MISSING: Final = ("machine_stop", "purchase", "design", "permit", "other")
"""Los valores de ``DefinitiveSolutionMissing`` (una prueba exige que coincidan)."""
PARAMETERS: Final = (
    ("interim_control_review_default_days", 15),
    ("interim_control_review_max_days", 30),
)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _detail(column: str, kind: str) -> str:
    """El detalle se escribe si y solo si se eligió «Otro»."""
    return (
        f"CONSTRAINT {CONTROL}_{column}_length CHECK (char_length({column}) BETWEEN 5 AND 200),"
        f" CONSTRAINT {CONTROL}_{column}_iff_other"
        f" CHECK (({kind} = 'other') = ({column} IS NOT NULL))"
    )


_CONTROL: Final = (
    f"""
    CREATE TABLE loop.{CONTROL} (
        control_id uuid PRIMARY KEY,
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        zone_id uuid NOT NULL,
        subject_id uuid NOT NULL,
        action_id uuid NOT NULL,
        record_id uuid NOT NULL,
        previous_control_id uuid,
        protection text NOT NULL
            CONSTRAINT {CONTROL}_protection_values CHECK (protection IN ({_values(PROTECTIONS)})),
        protection_detail text,
        missing text NOT NULL
            CONSTRAINT {CONTROL}_missing_values CHECK (missing IN ({_values(MISSING)})),
        missing_detail text,
        evidence_entry_id uuid REFERENCES loop.action_evidence_entry (evidence_entry_id),
        verified_by jsonb NOT NULL
            CONSTRAINT {CONTROL}_verified_by_object CHECK (jsonb_typeof(verified_by) = 'object'),
        verified_at timestamptz NOT NULL,
        review_due_at timestamptz NOT NULL,
        notified_at timestamptz,
        {_detail("protection_detail", "protection")},
        {_detail("missing_detail", "missing")},
        CONSTRAINT {CONTROL}_review_after_verification CHECK (review_due_at > verified_at),
        CONSTRAINT {CONTROL}_notified_when_due CHECK (notified_at >= review_due_at),
        CONSTRAINT {CONTROL}_record_unique UNIQUE (organization_id, record_id),
        CONSTRAINT {CONTROL}_scope UNIQUE (organization_id, plant_id, action_id, control_id),
        CONSTRAINT {CONTROL}_zone_fkey FOREIGN KEY (organization_id, plant_id, zone_id)
            REFERENCES identity.zone (organization_id, plant_id, zone_id),
        CONSTRAINT {CONTROL}_action_fkey FOREIGN KEY (organization_id, plant_id, action_id)
            REFERENCES loop.corrective_action (organization_id, plant_id, action_id),
        CONSTRAINT {CONTROL}_previous_fkey
            FOREIGN KEY (organization_id, plant_id, action_id, previous_control_id)
            REFERENCES loop.{CONTROL} (organization_id, plant_id, action_id, control_id)
    )
    """,
    f"CREATE UNIQUE INDEX {CONTROL}_one_first ON loop.{CONTROL} (organization_id, action_id)"
    " WHERE previous_control_id IS NULL",
    f"CREATE UNIQUE INDEX {CONTROL}_one_next"
    f" ON loop.{CONTROL} (organization_id, previous_control_id)"
    " WHERE previous_control_id IS NOT NULL",
    f"CREATE INDEX {CONTROL}_review_due"
    f" ON loop.{CONTROL} (organization_id, plant_id, review_due_at) WHERE notified_at IS NULL",
    *row_security("loop", CONTROL, plant_column="plant_id", organization_only=False),
    f"GRANT SELECT, INSERT, UPDATE (notified_at) ON loop.{CONTROL} TO vigia_app",
    f"COMMENT ON TABLE loop.{CONTROL} IS 'Control temporal de una acción (A-143): qué protege"
    " mientras llega la solución definitiva, quién lo comprobó y cuándo se revisa; una fila por"
    " registro interim_control_recorded, encadenadas por acción; no cambia el estado ni la fecha;"
    " seguridad a nivel de fila forzada por organización y concesión de proveedor por planta;"
    f" retención: sin caducidad; {retention_tag('operational_state')}'",
)

_APPROVAL: Final = (
    f"""
    CREATE TABLE catalog.{APPROVAL} (
        approval_id uuid PRIMARY KEY,
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        zone_id uuid NOT NULL,
        reason_es text NOT NULL
            CONSTRAINT {APPROVAL}_reason_length CHECK (char_length(reason_es) BETWEEN 10 AND 500),
        commissioning_record_id uuid NOT NULL
            REFERENCES catalog.commissioning_record (commissioning_record_id),
        approved_by uuid NOT NULL REFERENCES identity.user_account (user_id),
        approved_at timestamptz NOT NULL,
        ledger_record_id uuid NOT NULL,
        CONSTRAINT {APPROVAL}_record_unique UNIQUE (organization_id, ledger_record_id),
        CONSTRAINT {APPROVAL}_zone_fkey FOREIGN KEY (organization_id, plant_id, zone_id)
            REFERENCES identity.zone (organization_id, plant_id, zone_id)
    )
    """,
    f"CREATE INDEX {APPROVAL}_scope"
    f" ON catalog.{APPROVAL} (organization_id, plant_id, zone_id, approved_at DESC)",
    *row_security("catalog", APPROVAL, plant_column="plant_id", organization_only=False),
    f"CREATE TRIGGER append_only_update BEFORE UPDATE ON catalog.{APPROVAL}"
    " FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()",
    f"CREATE TRIGGER append_only_delete BEFORE DELETE ON catalog.{APPROVAL}"
    " FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()",
    f"CREATE TRIGGER append_only_no_truncate BEFORE TRUNCATE ON catalog.{APPROVAL}"
    " FOR EACH STATEMENT EXECUTE FUNCTION shared.vigia_reject_mutation()",
    f"ALTER TABLE catalog.{APPROVAL} ENABLE ALWAYS TRIGGER append_only_update",
    f"ALTER TABLE catalog.{APPROVAL} ENABLE ALWAYS TRIGGER append_only_delete",
    f"ALTER TABLE catalog.{APPROVAL} ENABLE ALWAYS TRIGGER append_only_no_truncate",
    f"GRANT SELECT, INSERT ON catalog.{APPROVAL} TO vigia_app",
    f"COMMENT ON TABLE catalog.{APPROVAL} IS 'Aprobación del uso de una zona sin acuerdo firmado"
    " (A-144, punto 3): quién, por qué y cuándo, con el acta cerrada que la respalda ⛓ solo"
    " anexar; seguridad a nivel de fila forzada por organización y concesión de proveedor'",
)

_CONFIGURATION: Final = (
    "ALTER TABLE loop.plant_loop_configuration "
    + ", ".join(
        f"ADD COLUMN {name} integer NOT NULL DEFAULT {default}"
        f" CONSTRAINT plant_loop_configuration_{name} CHECK ({name} BETWEEN 1 AND 30)"
        for name, default in PARAMETERS
    )
    + ", ADD CONSTRAINT plant_loop_configuration_interim_control_days"
    " CHECK (interim_control_review_default_days <= interim_control_review_max_days)",
    "GRANT UPDATE (interim_control_review_default_days, interim_control_review_max_days)"
    " ON loop.plant_loop_configuration TO vigia_app",
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE vigia_migrate")
    op.execute("SET LOCAL lock_timeout = '5s'")
    for statement in (*_CONTROL, *_APPROVAL, *_CONFIGURATION):
        op.execute(statement)
    op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se vuelve atrás restaurando la copia de la base que se"
        " hace antes de instalar la imagen que usa este esquema."
    )
