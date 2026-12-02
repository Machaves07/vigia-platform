"""Alarmas de flota de una señal: ``signal_stuck`` y ``signal_unhealthy`` (TASK-629; V3.3).

Revisión gob_0052, aditiva y solo hacia adelante (NFR-NUC-14). Orden de la torre: nuc_0048 →
gob_0049 → laz_0050 (TASK-619) → gob_0051 (TASK-618) → gob_0052.

- ``fleet_alarm_kind`` admite dos clases nuevas en ``fleet.fleet_alarm`` y en
  ``fleet.open_fleet_alarm``: ``signal_stuck`` (una señal vigilada que no cambia en N h mientras la
  máquina para y arranca: posible cable cortado o puenteado) y ``signal_unhealthy`` (más del X %
  del último turno sin dato). Las ocho de gob_0018 no cambian.
- ``fleet_alarm.signal_code`` (nuevo, opcional, ``Code`` del contrato): el código de la señal. Lo
  llevan **siempre y solo** las dos clases de señal, que además llevan ``zone_id``
  (``fleet_alarm_signal_place``). Nunca un nombre ni texto libre.
- **La ranura** ``open_fleet_alarm`` pasa de ``(organization_id, alarm_kind, node_id)`` a
  ``(organization_id, alarm_kind, slot_key)``: ``slot_key`` es una columna generada que vale el
  ``node_id`` en las clases de nodo (la misma garantía de gob_0018: una abierta por clase y nodo)
  y ``zone_id/signal_code`` en las de señal (una abierta por clase, zona y señal, aunque varias
  señales de una zona las reporte el mismo nodo). La restricción conserva su nombre
  (``open_fleet_alarm_pkey``): ``AlarmAlreadyOpen`` la sigue reconociendo.
- Los disparadores ``open_alarm_slot`` y ``release_alarm_slot`` se reescriben con la clave nueva
  (mismo comportamiento: abrir ocupa la ranura libre o falla con ``unique_violation``; cerrar la
  libera una sola vez).

``MINIMUM_SCHEMA_VERSION`` sube a 52: ``evaluate_signal_alarms`` escribe ``signal_code`` y las
lecturas de alarmas lo leen.
"""

from __future__ import annotations

from alembic import op

revision: str = "gob_0052"
down_revision: str | None = "gob_0051"
branch_labels: None = None
depends_on: None = None

FLEET_ALARM_KINDS = (
    "'node_mute', 'queue_over_threshold', 'clock_drift', 'version_retiring',"
    " 'simulated_adapter_in_productive', 'certificate_expiring', 'camera_below_min_fps',"
    " 'orphan_clips_growing', 'signal_stuck', 'signal_unhealthy'"
)
"""``fleet_alarm_kind``: las ocho de nodo de gob_0018 y las dos de una señal."""
SIGNAL_KINDS = "'signal_stuck', 'signal_unhealthy'"
_SIGNAL_CODE = "'^[A-Z0-9-]{2,32}$'"
"""``Code`` del contrato (U-01), el de ``fleet.zone_minute_signal`` (gob_0049)."""

_STATEMENTS = (
    # Las clases: el CHECK del padre particionado se propaga a sus particiones.
    "ALTER TABLE fleet.fleet_alarm DROP CONSTRAINT fleet_alarm_kind_values",
    f"""
    ALTER TABLE fleet.fleet_alarm ADD CONSTRAINT fleet_alarm_kind_values
        CHECK (alarm_kind IN ({FLEET_ALARM_KINDS}))
    """,
    "ALTER TABLE fleet.open_fleet_alarm DROP CONSTRAINT open_fleet_alarm_kind_values",
    f"""
    ALTER TABLE fleet.open_fleet_alarm ADD CONSTRAINT open_fleet_alarm_kind_values
        CHECK (alarm_kind IN ({FLEET_ALARM_KINDS}))
    """,
    # El código de la señal en la alarma: siempre y solo en las dos clases de señal, con zona.
    f"""
    ALTER TABLE fleet.fleet_alarm ADD COLUMN signal_code text
        CONSTRAINT fleet_alarm_signal_code_format CHECK (signal_code ~ {_SIGNAL_CODE})
    """,
    f"""
    ALTER TABLE fleet.fleet_alarm ADD CONSTRAINT fleet_alarm_signal_place CHECK (
        (alarm_kind IN ({SIGNAL_KINDS})) = (signal_code IS NOT NULL)
        AND (signal_code IS NULL OR zone_id IS NOT NULL)
    )
    """,
    # La ranura: por nodo en las clases de nodo, por zona y señal en las de señal.
    "ALTER TABLE fleet.open_fleet_alarm ADD COLUMN zone_id uuid",
    f"""
    ALTER TABLE fleet.open_fleet_alarm ADD COLUMN signal_code text
        CONSTRAINT open_fleet_alarm_signal_code_format CHECK (signal_code ~ {_SIGNAL_CODE})
    """,
    f"""
    ALTER TABLE fleet.open_fleet_alarm ADD CONSTRAINT open_fleet_alarm_signal_place CHECK (
        (alarm_kind IN ({SIGNAL_KINDS})) = (signal_code IS NOT NULL AND zone_id IS NOT NULL)
    )
    """,
    """
    ALTER TABLE fleet.open_fleet_alarm ADD COLUMN slot_key text GENERATED ALWAYS AS (
        CASE WHEN signal_code IS NULL THEN node_id::text
            ELSE zone_id::text || '/' || signal_code END
    ) STORED
    """,
    "ALTER TABLE fleet.open_fleet_alarm DROP CONSTRAINT open_fleet_alarm_pkey",
    """
    ALTER TABLE fleet.open_fleet_alarm ADD CONSTRAINT open_fleet_alarm_pkey
        PRIMARY KEY (organization_id, alarm_kind, slot_key)
    """,
    """
    CREATE OR REPLACE FUNCTION fleet.open_alarm_slot() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog
    AS $$
    DECLARE
        taken integer;
    BEGIN
        IF NEW.cleared_at IS NOT NULL THEN
            RETURN NULL;
        END IF;
        INSERT INTO fleet.open_fleet_alarm AS slot
            (organization_id, plant_id, alarm_kind, node_id, zone_id, signal_code, alarm_id,
             raised_at)
        VALUES
            (NEW.organization_id, NEW.plant_id, NEW.alarm_kind, NEW.node_id,
             CASE WHEN NEW.signal_code IS NULL THEN NULL ELSE NEW.zone_id END,
             NEW.signal_code, NEW.alarm_id, NEW.raised_at)
        ON CONFLICT (organization_id, alarm_kind, slot_key) DO UPDATE
            SET plant_id = EXCLUDED.plant_id,
                node_id = EXCLUDED.node_id,
                alarm_id = EXCLUDED.alarm_id,
                raised_at = EXCLUDED.raised_at
            WHERE slot.alarm_id IS NULL;
        GET DIAGNOSTICS taken = ROW_COUNT;
        IF taken <> 1 THEN
            RAISE EXCEPTION USING
                ERRCODE = 'unique_violation',
                MESSAGE = format('ya hay una alarma %s abierta para el nodo %s',
                                 NEW.alarm_kind, NEW.node_id),
                CONSTRAINT = 'open_fleet_alarm_pkey';
        END IF;
        RETURN NULL;
    END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION fleet.release_alarm_slot() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog
    AS $$
    BEGIN
        IF OLD.cleared_at IS NULL AND NEW.cleared_at IS NOT NULL THEN
            UPDATE fleet.open_fleet_alarm
                SET alarm_id = NULL, raised_at = NULL
                WHERE organization_id = NEW.organization_id
                    AND alarm_kind = NEW.alarm_kind
                    AND alarm_id = NEW.alarm_id;
        END IF;
        RETURN NULL;
    END
    $$
    """,
    """
    COMMENT ON COLUMN fleet.fleet_alarm.signal_code IS
        'Código de la señal en signal_stuck y signal_unhealthy (TASK-629); nulo en las de nodo'
    """,
    """
    COMMENT ON COLUMN fleet.open_fleet_alarm.slot_key IS
        'Clave de la ranura: el nodo en las clases de nodo; zona/señal en las de señal (TASK-629)'
    """,
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE vigia_migrate")
    for statement in _STATEMENTS:
        op.execute(statement)
    op.execute("RESET ROLE")


def downgrade() -> None:
    """Solo hacia adelante (NFR-NUC-14). Redesplegar la imagen anterior **no basta**: una imagen
    previa a TASK-629 no conoce ``signal_stuck`` ni ``signal_unhealthy`` y falla al leer una fila
    de esas clases. Volver atrás exige restaurar la copia de la base además de la imagen (runbook
    ``u06-alta-nodo-integracion.md``, «Vuelta atrás»). Desde esta revisión las lecturas de
    alarmas filtran por las clases que la imagen conoce, así que las imágenes siguientes sí
    toleran clases nuevas."""
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): volver a una imagen anterior a TASK-629 exige"
        " restaurar la copia de la base además de la imagen."
    )
