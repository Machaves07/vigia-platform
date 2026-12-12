"""Índices parciales del expediente para la cobertura y las métricas por periodo (O-83).

Revisión nuc_0053, aditiva: solo dos índices sobre ``ledger.ledger_record``. Con 217 000 eventos de
observabilidad en una zona (casi todos de ``signal_reader``), ``GET /accreditation/metrics`` tardaba
más de 30 s y ``GET /accreditation/exposure``, 10 s: las dos leían la historia entera.

- ``ledger_record_zone_observability`` ``(organization_id, scope_zone_id, occurred_at)``, solo los
  ``observability_event_received`` de sujeto ``zone``: los únicos que componen el estado de
  cobertura (``ledger.application.coverage``). Bajo la seguridad a nivel de fila un filtro sobre
  ``content_json`` no puede ser condición de índice (``->>`` no es ``LEAKPROOF``), pero el
  predicado de un índice parcial sí se aprovecha: las sentencias lo repiten literal.
- ``ledger_record_zone_facts`` ``(organization_id, scope_zone_id, record_type)``, todos los
  registros salvo los de observabilidad: los hechos del lazo que pliega ``accreditation.metrics``
  (los de la zona y, sin zona, la configuración de su planta) y los cambios de compuerta de la
  cobertura. ``ledger_record_zone_type_occurred`` no sirve: excluye los de ``occurred_at`` nulo,
  que el expediente admite.

No hay proyección nueva que rellenar ni reconstruir: un índice siempre está al día con el
expediente, que sigue siendo la única verdad, y se rehace con ``REINDEX INDEX CONCURRENTLY``.

**Sin bloquear la ingesta.** El expediente ya tiene datos, así que se sigue el método que dejó
escrito gob_0028: ``CREATE INDEX … ON ONLY`` en la tabla padre (solo catálogo), ``CREATE INDEX
CONCURRENTLY`` en cada partición y ``ALTER INDEX … ATTACH PARTITION``. ``CONCURRENTLY`` no puede ir
en una transacción: este eslabón corre en ``autocommit_block``, que confirma antes los anteriores.
Si se corta a medias, la base queda en la revisión anterior, con todo funcionando, y al repetir
``alembic upgrade head`` sigue donde estaba: conserva los índices terminados y rehace los que
``CONCURRENTLY`` dejó inválidos. Una partición creada mientras tanto nace con sus índices. Los dos
pasos cortos (el índice de la tabla padre y cada ``ATTACH``) sí piden un candado que un escritor a
medias puede hacer esperar, y mientras esperan paran a los demás: con ``lock_timeout`` fallan a los
5 s en vez de dejar la ingesta en cola. ``CONCURRENTLY`` espera sin estorbar, y va sin ese tope.

La imagen anterior no nota nada: arranca igual sobre este esquema (NFR-NUC-14). La nueva da el mismo
resultado sin ellos, más despacio, así que ``MINIMUM_SCHEMA_VERSION`` no sube. Vuelta atrás:
redesplegar la imagen anterior; los índices no estorban.
"""

from __future__ import annotations

from typing import Final

from alembic import op
from sqlalchemy import text

revision: str = "nuc_0053"
down_revision: str | None = "gob_0052"
branch_labels: None = None
depends_on: None = None

INDEXES: Final = (
    (
        "zone_observability",
        "(organization_id, scope_zone_id, occurred_at)"
        " WHERE record_type = 'observability_event_received'"
        " AND content_json -> 'subject' ->> 'kind' = 'zone'",
        "Eventos de observabilidad de sujeto zone, por inicio: la cobertura por periodo (O-83)",
    ),
    (
        "zone_facts",
        "(organization_id, scope_zone_id, record_type)"
        " WHERE record_type <> 'observability_event_received'",
        "Registros que no son de observabilidad, por zona y tipo: las métricas del mes (O-83)",
    ),
)
"""``(sufijo, columnas y predicado, comentario)`` de cada índice ``ledger_record_<sufijo>``."""

_PARTITIONS: Final = text(
    "SELECT c.relname, i.indisvalid"
    " FROM pg_inherits AS h JOIN pg_class AS c ON c.oid = h.inhrelid"
    " LEFT JOIN (pg_index AS i JOIN pg_class AS x ON x.oid = i.indexrelid)"
    " ON i.indrelid = c.oid AND x.relname = c.relname || '_' || CAST(:suffix AS text)"
    " WHERE h.inhparent = CAST('ledger.ledger_record' AS regclass)"
    " AND NOT EXISTS (SELECT FROM pg_index AS own JOIN pg_inherits AS a ON a.inhrelid ="
    " own.indexrelid WHERE own.indrelid = c.oid"
    " AND a.inhparent = to_regclass('ledger.ledger_record_' || CAST(:suffix AS text)))"
    " ORDER BY c.relname"
)
"""Las particiones sin el índice adjunto, con el que hubiera dejado un intento previo."""


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("SET ROLE vigia_migrate")
        op.execute("SET lock_timeout = '5s'")
        for suffix, definition, comment in INDEXES:
            parent = f"ledger_record_{suffix}"
            op.execute(
                f"CREATE INDEX IF NOT EXISTS {parent} ON ONLY ledger.ledger_record {definition}"
            )
            for partition, valid in op.get_bind().execute(_PARTITIONS, {"suffix": suffix}).all():
                name = f"{partition}_{suffix}"
                if valid is not True:
                    op.execute("SET lock_timeout = 0")
                    if valid is False:
                        op.execute(f"DROP INDEX CONCURRENTLY ledger.{name}")
                    op.execute(
                        f"CREATE INDEX CONCURRENTLY {name} ON ledger.{partition} {definition}"
                    )
                    op.execute("SET lock_timeout = '5s'")
                op.execute(f"ALTER INDEX ledger.{parent} ATTACH PARTITION ledger.{name}")
            op.execute(f"COMMENT ON INDEX ledger.{parent} IS '{comment}'")
        op.execute("RESET lock_timeout")
        op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se revierte redesplegando la imagen anterior."
    )
