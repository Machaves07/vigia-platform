"""Desde cuándo cuenta una zona (A-152): ``identity.zone.counts_from``.

Revisión gob_0056, aditiva y solo hacia adelante (NFR-NUC-14). ``counts_from`` (fecha, puede faltar)
es el primer día, en la hora de la planta, en que lo que pasa en la zona cuenta; lo de antes es
«del ensayo» desde que ese día llega (``shared.trial``). Sin fecha, nada cambia: es como están todas
las zonas al migrar.

- ``zone_counts_from_first_day``: siempre un día 1. Una fecha a mitad de mes partiría un informe
  mensual, y uno sellado no se rehace.
- La columna es nula y sin valor por defecto: no reescribe la tabla. Con ``lock_timeout`` de 5 s, si
  una transacción a medias retiene la tabla la migración falla entera y se repite.
- ``vigia_app``: ``UPDATE`` de esa columna, y nada más (como ``name`` y ``area_id``). La usa
  ``vigia-admin zone-counts-from``; ninguna ruta la escribe. La lectura ya la da el ``SELECT`` de la
  tabla, con su seguridad a nivel de fila.

**Vuelta atrás.** Redesplegar la imagen anterior: arranca sobre este esquema y no conoce la columna,
así que lo del ensayo vuelve a contar mientras dure. ``MINIMUM_SCHEMA_VERSION`` sube a 56: las
listas, las tareas y las métricas de esta imagen leen la columna.
"""

from __future__ import annotations

from alembic import op

revision: str = "gob_0056"
down_revision: str | None = "gob_0055"
branch_labels: None = None
depends_on: None = None

_STATEMENTS = (
    "SET LOCAL lock_timeout = '5s'",
    "ALTER TABLE identity.zone ADD COLUMN counts_from date"
    " CONSTRAINT zone_counts_from_first_day CHECK (extract(day FROM counts_from) = 1)",
    "GRANT UPDATE (counts_from) ON identity.zone TO vigia_app",
    "COMMENT ON COLUMN identity.zone.counts_from IS 'Primer día, en la hora de la planta, en que"
    " cuenta lo que pasa en la zona; lo anterior es del ensayo (A-152). Nula: cuenta todo'",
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
