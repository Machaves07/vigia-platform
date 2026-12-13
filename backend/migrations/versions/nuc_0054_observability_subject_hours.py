"""Qué sujetos reportaron en cada hora de una zona (O-90): la cobertura de todos los sujetos.

Revisión nuc_0054, aditiva. ``GET /zones/{id}/coverage`` devuelve por defecto la capa del nodo de
**todos** los sujetos, y para eso necesita el último tramo de cada uno anterior al periodo. Con un
año de eventos en la zona releía la historia entera y el tope de la base la cortaba (503).

**Por qué no basta un índice** sobre ``content_json -> 'subject'``: bajo la seguridad a nivel de
fila una condición con ``->``, ``->>`` o la igualdad de ``jsonb`` no puede ser condición de índice
(no son ``LEAKPROOF``, y marcar una función así exige superusuario), y el sujeto no está en ninguna
columna del expediente. Tampoco vale un índice parcial por sujeto, como el de ``zone`` de
nuc_0053: las cámaras y las señales cambian con el catálogo.

``ledger.observability_subject_hour`` es ese índice, en columnas corrientes: una fila por zona,
sujeto y hora (UTC) en que empezó algún evento suyo, no una por evento. No guarda qué pasó: dice
**dónde mirar**, y la verdad se sigue leyendo del expediente.

- La llena un disparador ``AFTER INSERT`` del expediente, en la misma transacción que el registro,
  venga de donde venga. ``SECURITY DEFINER`` como ``vigia_chain_link``, porque ``vigia_app`` solo
  puede leerla; corre como ``vigia_migrate``, sujeto a la seguridad a nivel de fila (``FORCE``).
- ``subject`` es el texto de ``content_json -> 'subject'`` y ``hour``, la de ``occurred_at``, que en
  estos registros es el ``started_at`` del evento.
- Se puede reconstruir desde el expediente con la misma sentencia que la rellena aquí.

**Sin bloquear la ingesta.** Primero, en una transacción corta, la tabla y el disparador (la única
espera: ``CREATE TRIGGER`` pide un candado que un escritor a medias hace esperar; con
``lock_timeout`` falla a los 5 s en vez de dejar la ingesta en cola). Confirmado eso, todo registro
nuevo ya deja su fila y los anteriores se ven: se rellena con lo que había, una transacción por
organización y sin candados sobre el expediente. Si se corta, la base queda en nuc_0053, con todo
funcionando, y al repetir ``alembic upgrade head`` sigue: no crea lo creado y ``ON CONFLICT DO
NOTHING`` salta lo relleno.

``MINIMUM_SCHEMA_VERSION`` sube a 54: la imagen nueva lee la tabla. La anterior funciona igual
sobre este esquema (NFR-NUC-14). Vuelta atrás: redesplegar la imagen anterior; la tabla no estorba.
"""

from __future__ import annotations

from typing import Final

from alembic import op
from sqlalchemy import text

revision: str = "nuc_0054"
down_revision: str | None = "nuc_0053"
branch_labels: None = None
depends_on: None = None

TABLE: Final = "ledger.observability_subject_hour"

_SCHEMA: Final = (
    f"""
    CREATE TABLE {TABLE} (
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        zone_id uuid NOT NULL,
        subject text COLLATE "C" NOT NULL,
        hour timestamptz NOT NULL,
        CONSTRAINT observability_subject_hour_pkey
            PRIMARY KEY (organization_id, zone_id, subject, hour)
    )
    """,
    f"""
    COMMENT ON TABLE {TABLE} IS
        'Horas (UTC) en que empezó algún evento de observabilidad de cada sujeto de zona (O-90): '
        'dónde buscar en el expediente; derivada, la llena su disparador'
    """,
    f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY",
    f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY",
    f"""
    CREATE POLICY organization_isolation ON {TABLE}
        USING (organization_id = shared.vigia_current_organization())
        WITH CHECK (organization_id = shared.vigia_current_organization())
    """,
    f"""
    CREATE POLICY provider_concession_scope ON {TABLE} AS RESTRICTIVE FOR ALL TO PUBLIC
        USING (identity.rls_provider_scope_allows(organization_id, plant_id))
        WITH CHECK (identity.rls_provider_scope_allows(organization_id, plant_id))
    """,
    f"""
    CREATE TRIGGER observability_subject_hour_append_only_row
        BEFORE UPDATE OR DELETE ON {TABLE}
        FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()
    """,
    f"""
    CREATE TRIGGER observability_subject_hour_append_only_truncate
        BEFORE TRUNCATE ON {TABLE}
        FOR EACH STATEMENT EXECUTE FUNCTION shared.vigia_reject_mutation()
    """,
    f"ALTER TABLE {TABLE} ENABLE ALWAYS TRIGGER observability_subject_hour_append_only_row",
    f"ALTER TABLE {TABLE} ENABLE ALWAYS TRIGGER observability_subject_hour_append_only_truncate",
    f"GRANT SELECT ON {TABLE} TO vigia_app",
    f"""
    CREATE FUNCTION ledger.vigia_observability_subject_hour() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog
    AS $$
    BEGIN
        INSERT INTO {TABLE} (organization_id, plant_id, zone_id, subject, hour)
        VALUES (NEW.organization_id, NEW.plant_id, NEW.scope_zone_id,
                (NEW.content_json -> 'subject')::text,
                date_trunc('hour', NEW.occurred_at, 'UTC'))
        ON CONFLICT DO NOTHING;
        RETURN NULL;
    END
    $$
    """,  # noqa: S608 - solo constantes del módulo, sin entrada externa
    "REVOKE ALL ON FUNCTION ledger.vigia_observability_subject_hour() FROM PUBLIC",
    """
    CREATE TRIGGER ledger_record_observability_subject_hour
        AFTER INSERT ON ledger.ledger_record
        FOR EACH ROW
        WHEN (NEW.record_type = 'observability_event_received' AND NEW.scope_zone_id IS NOT NULL
            AND NEW.occurred_at IS NOT NULL AND NEW.content_json -> 'subject' IS NOT NULL)
        EXECUTE FUNCTION ledger.vigia_observability_subject_hour()
    """,
    "ALTER TABLE ledger.ledger_record"
    " ENABLE ALWAYS TRIGGER ledger_record_observability_subject_hour",
)

_FILL: Final = text(
    "INSERT INTO ledger.observability_subject_hour"
    " (organization_id, plant_id, zone_id, subject, hour)"
    " SELECT DISTINCT r.organization_id, r.plant_id, r.scope_zone_id,"
    " (r.content_json -> 'subject')::text, date_trunc('hour', r.occurred_at, 'UTC')"
    " FROM ledger.ledger_record AS r"
    " WHERE r.organization_id = :organization_id"
    " AND r.record_type = 'observability_event_received' AND r.scope_zone_id IS NOT NULL"
    " AND r.occurred_at IS NOT NULL AND r.content_json -> 'subject' IS NOT NULL"
    " ON CONFLICT DO NOTHING"
)

_SETTING: Final = text("SELECT set_config(:name, :value, false)")


def upgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(text("SELECT to_regclass('ledger.observability_subject_hour')")) is None:
        op.execute("SET LOCAL ROLE vigia_migrate")
        op.execute("SET LOCAL lock_timeout = '5s'")
        for statement in _SCHEMA:
            op.execute(statement)
        op.execute("RESET lock_timeout")
        op.execute("RESET ROLE")
    with op.get_context().autocommit_block():
        connection = op.get_bind()
        op.execute("SET ROLE vigia_migrate")
        op.execute("SET lock_timeout = '5s'")
        # La lista de organizaciones, con la política de nuc_0013: también las inactivas.
        connection.execute(_SETTING, {"name": "vigia.periodic_iteration", "value": "on"})
        organizations = connection.scalars(
            text("SELECT organization_id FROM identity.organization ORDER BY organization_id")
        ).all()
        connection.execute(_SETTING, {"name": "vigia.periodic_iteration", "value": ""})
        for organization_id in organizations:
            connection.execute(
                _SETTING, {"name": "vigia.organization_id", "value": str(organization_id)}
            )
            connection.execute(_FILL, {"organization_id": organization_id})
        connection.execute(_SETTING, {"name": "vigia.organization_id", "value": ""})
        op.execute("RESET lock_timeout")
        op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se revierte redesplegando la imagen anterior."
    )
