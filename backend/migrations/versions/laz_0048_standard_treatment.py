"""Tratamiento por estándar y «Riesgo controlado» (TASK-619; V3.1 y V3.2; BR-LAZ-13 a 17).

Revisión laz_0048: una tabla nueva y la ampliación de tres listas cerradas. La cadena numera las
tres unidades a la vez: es la siguiente libre sobre ``gob_0047``. Si otra tarea de M14 (TASK-620)
toma el mismo número antes, se renumera a la siguiente libre, como en ``laz_0044``.

- ``loop.standard_treatment`` (**solo anexar**): una fila por **versión** del tratamiento de un
  estándar de una zona (``action_plan_required`` o ``controlled_risk``), con ``effective_from``
  (el instante del servidor al guardar), quién lo cambió (``set_by``, la instantánea del registro),
  el motivo (``reason_es``, de 10 a 500) y el registro ``standard_treatment_set`` que la respalda.
  Sin ninguna fila, ``action_plan_required`` (lo de antes). La versión vigente para un hallazgo es
  la de mayor ``effective_from`` que no supera su ``received_at`` (``loop.domain.treatment``).
  ``vigia_app``: ``SELECT`` e ``INSERT``; ``UPDATE``, ``DELETE`` y ``TRUNCATE`` los rechaza
  ``shared.vigia_reject_mutation()`` (disparadores ``ENABLE ALWAYS``), como las demás tablas ⛓.
  Seguridad a nivel de fila forzada por organización y por concesión de proveedor por planta.
- ``controlled_risk`` en ``loop.finding_state.lifecycle_state``,
  ``previous_lifecycle_state`` y ``current_classification_outcome`` (la escribe el pliegue, T22) y
  en ``loop.classification.outcome`` y ``previous_outcome`` (la lista es la misma; ninguna persona
  la escribe: el registro del sistema es ``controlled_risk_classification``, no una fila de
  ``loop.classification``).
- ``finding_state_closed`` (el índice parcial del histórico, ``laz_0044``) se rehace con
  ``controlled_risk``: el histórico lo lista con su estado. ``CREATE INDEX`` sin ``CONCURRENTLY``,
  aceptado por lo mismo que en ``laz_0044`` (sin base en producción con datos).

Sobre una base existente, la imagen anterior arranca igual (NFR-NUC-14): nada que ella escribe
deja de cumplir las restricciones ampliadas. ``MINIMUM_SCHEMA_VERSION`` sube a 48: el consumidor
de la proyección lee ``loop.standard_treatment``.
"""

from __future__ import annotations

from typing import Final

from alembic import op

from migrations.laz_policies import retention_tag, row_security

revision: str = "laz_0048"
down_revision: str | None = "gob_0047"
branch_labels: None = None
depends_on: None = None

SCHEMA: Final = "loop"
TABLE: Final = "standard_treatment"
TREATMENTS: Final = ("action_plan_required", "controlled_risk")
"""Los valores de ``StandardTreatment`` (una prueba exige que coincidan)."""
LIFECYCLE_STATES: Final = (
    "received",
    "in_review",
    "discarded",
    "open",
    "action_assigned",
    "overdue",
    "closed",
    "unclosable",
    "suspended_by_reclassification",
    "controlled_risk",
)
"""Los valores de ``FindingLifecycleState`` (una prueba exige que coincidan)."""
CLASSIFICATION_OUTCOMES: Final = (
    "confirmed",
    "authorized_operation",
    "false_positive",
    "controlled_risk",
)
"""Los valores de ``ClassificationOutcome`` (una prueba exige que coincidan)."""
INDEX: Final = "finding_state_closed"
CLOSED_STATES: Final = ("closed", "discarded", "controlled_risk")
"""Los estados del índice (una prueba exige que coincidan con ``CLOSED_STATES`` del lazo)."""


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _check(table: str, constraint: str, column: str, values: tuple[str, ...]) -> list[str]:
    return [
        f"ALTER TABLE loop.{table} DROP CONSTRAINT {constraint}",
        f"ALTER TABLE loop.{table} ADD CONSTRAINT {constraint}"
        f" CHECK ({column} IN ({_values(values)}))",
    ]


_TABLE: Final = (
    f"""
    CREATE TABLE {SCHEMA}.{TABLE} (
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        zone_id uuid NOT NULL,
        standard_id uuid NOT NULL,
        version integer NOT NULL
            CONSTRAINT standard_treatment_version_positive CHECK (version >= 1),
        treatment text NOT NULL
            CONSTRAINT standard_treatment_treatment_values
                CHECK (treatment IN ({_values(TREATMENTS)})),
        effective_from timestamptz NOT NULL,
        set_by jsonb NOT NULL
            CONSTRAINT standard_treatment_set_by_object CHECK (jsonb_typeof(set_by) = 'object'),
        reason_es text NOT NULL
            CONSTRAINT standard_treatment_reason_length
                CHECK (char_length(reason_es) BETWEEN 10 AND 500),
        record_id uuid NOT NULL,
        CONSTRAINT standard_treatment_pkey
            PRIMARY KEY (organization_id, zone_id, standard_id, version),
        CONSTRAINT standard_treatment_record_unique UNIQUE (organization_id, record_id),
        CONSTRAINT standard_treatment_zone_fkey FOREIGN KEY (organization_id, plant_id, zone_id)
            REFERENCES identity.zone (organization_id, plant_id, zone_id)
    )
    """,
    *row_security(SCHEMA, TABLE, plant_column="plant_id", organization_only=False),
    f"CREATE TRIGGER append_only_update BEFORE UPDATE ON {SCHEMA}.{TABLE}"
    " FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()",
    f"CREATE TRIGGER append_only_delete BEFORE DELETE ON {SCHEMA}.{TABLE}"
    " FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()",
    f"CREATE TRIGGER append_only_no_truncate BEFORE TRUNCATE ON {SCHEMA}.{TABLE}"
    " FOR EACH STATEMENT EXECUTE FUNCTION shared.vigia_reject_mutation()",
    f"ALTER TABLE {SCHEMA}.{TABLE} ENABLE ALWAYS TRIGGER append_only_update",
    f"ALTER TABLE {SCHEMA}.{TABLE} ENABLE ALWAYS TRIGGER append_only_delete",
    f"ALTER TABLE {SCHEMA}.{TABLE} ENABLE ALWAYS TRIGGER append_only_no_truncate",
    f"GRANT SELECT, INSERT ON {SCHEMA}.{TABLE} TO vigia_app",
    f"COMMENT ON TABLE {SCHEMA}.{TABLE} IS 'Tratamiento de un estándar de una zona"
    " (action_plan_required o controlled_risk), una fila por versión, solo anexar (TASK-619):"
    " vale para los hallazgos recibidos desde effective_from; cada versión la respalda su registro"
    " standard_treatment_set; seguridad a nivel de fila forzada por organización y concesión de"
    f" proveedor por planta; retención: sin caducidad; {retention_tag('operational_state')}'",
)

_LISTS: Final = (
    *_check("finding_state", "finding_state_lifecycle_values", "lifecycle_state", LIFECYCLE_STATES),
    *_check(
        "finding_state",
        "finding_state_previous_lifecycle_values",
        "previous_lifecycle_state",
        LIFECYCLE_STATES,
    ),
    *_check(
        "finding_state",
        "finding_state_classification_outcome_values",
        "current_classification_outcome",
        CLASSIFICATION_OUTCOMES,
    ),
    *_check("classification", "classification_outcome_values", "outcome", CLASSIFICATION_OUTCOMES),
    *_check(
        "classification",
        "classification_previous_outcome_values",
        "previous_outcome",
        CLASSIFICATION_OUTCOMES,
    ),
)

_INDEX: Final = (
    f"DROP INDEX loop.{INDEX}",
    f"""
    CREATE INDEX {INDEX} ON loop.finding_state
        (organization_id, plant_id, zone_id, lifecycle_state, occurred_at_bucket DESC,
         finding_state_id)
        WHERE lifecycle_state IN ({_values(CLOSED_STATES)})
    """,
    f"COMMENT ON INDEX loop.{INDEX} IS"
    " 'Histórico de lo cerrado: closed, discarded y controlled_risk, en orden de cubo (TASK-586,"
    " TASK-619, PAT-LAZ-ESC-03)'",
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE vigia_migrate")
    for statement in (*_TABLE, *_LISTS, *_INDEX):
        op.execute(statement)
    op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se revierte redesplegando la imagen anterior."
    )
