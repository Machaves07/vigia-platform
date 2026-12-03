"""Esquema del minuto y del resumen por turno (TASK-617; V3.9, V3.10; PAT-GOB-ESC-02, NFR-GOB-12).

Revisión gob_0049, aditiva y solo hacia adelante (NFR-NUC-14). Solo el esquema: la ingesta
(TASK-631), el resumen (TASK-618) y la lectura (TASK-630) se construyen encima.

**Minuto**, en formato estrecho para que una señal o una condición nueva no cambie la base:

- ``fleet.zone_minute``: una fila por (zona, nodo, minuto) con los tiempos del minuto
  (``running_ms``, ``presence_ms``, ``presence_running_ms``), las entradas, los valores analógicos
  (``values``, ``{código: número}``: dato numérico, no texto libre), la versión del catálogo, el
  latido que lo trajo y cuándo llegó;
- ``fleet.zone_minute_signal``: una fila por señal del minuto (``signal_id`` y su código en ese
  minuto, valor al cierre, tiempos y cambios);
- ``fleet.zone_minute_condition``: una fila por condición (estándar y versión) del minuto.

Clave única ``(zone_id, node_id, minute)`` (más la señal o la condición): la inserción idempotente
es ``ON CONFLICT DO NOTHING``. ``minute`` es múltiplo de 60 s; los tiempos van de 0 a 60 000 ms y
``presence_running_ms ≤ least(presence_ms, running_ms)``. Son de solo anexar (⛓): ``vigia_app``
inserta y lee; actualizar, borrar o vaciar falla. ``row_id`` (UUID que pone la aplicación) es la
clave de paginación del archivado.

**Turno**: ``fleet.zone_shift_summary`` (zona, fecha local de inicio del turno y turno, único
``(zone_id, shift_date, shift_code)``), ``fleet.zone_shift_signal`` y ``fleet.zone_shift_condition``
con los totales del turno. El resumen se recalcula (TASK-618): ``vigia_app`` inserta, lee y
actualiza los totales; nunca borra.

**``area_id``** en las seis (V3.10): el área de la zona **cuando se guardó** la fila, para que un
informe histórico no cambie si la zona pasa a otra área; nula si la zona no tenía área. Claves
foráneas compuestas a ``identity.zone``, ``identity.area`` (nuc_0048) y, en el minuto, a
``identity.node_identity``: la base garantiza que zona, área, nodo, planta y organización
concuerdan.

**Particiones mensuales** con partición por defecto: las del minuto por ``minute`` (UTC) y las del
turno por ``shift_date`` (la clave de partición tiene que formar parte de la clave única, y
``shift_start`` no lo está). Esta migración deja el mes en curso y los tres siguientes; la tarea
``create_partitions`` las mantiene con ``shared.vigia_create_zone_minute_month_partitions`` y lee
``default_partition_rows`` con ``shared.vigia_zone_minute_default_partition_rows`` (funciones
**nuevas**: las de nuc_0016, gob_0018, laz_0029 y laz_0030 no se tocan, para que la imagen N-1 siga
funcionando contra este esquema). Toda partición queda protegida
(``shared.vigia_protect_append_only_partition``).

**Retención** (V3.9, Q7 del dueño): las tres del minuto, 13 meses en línea por el archivado de
``heartbeat_history`` (``archive_audit_partitions`` y ``shared.archive.table_archive``): se
amplía la lista de tablas archivables de ``shared.vigia_attached_table_partition`` y
``shared.vigia_table_partition_keys`` (solo añade: la imagen N-1 sigue archivando sus tres). El
resumen por turno no vence en el piloto.

**Aislamiento**: ``FORCE ROW LEVEL SECURITY`` con las dos políticas de ``fleet.heartbeat_history``
(``organization_isolation`` y la RESTRICTIVE ``provider_concession_scope`` por planta).

``MINIMUM_SCHEMA_VERSION`` sube a 49: ``create_partitions`` llama a la función nueva y el
archivado recorre las tablas del minuto (las escriben y leen TASK-631, 618 y 630).
"""

from __future__ import annotations

from alembic import op

revision: str = "gob_0049"
down_revision: str | None = "nuc_0048"
branch_labels: None = None
depends_on: None = None

PARTITION_MONTHS_AHEAD = 3
"""Meses siguientes al actual que la migración deja creados (PAT-NUC-ESC-01)."""

MINUTE_TABLES = ("zone_minute", "zone_minute_signal", "zone_minute_condition")
"""Las tres del minuto, particionadas por ``minute`` y de solo anexar (⛓)."""
SHIFT_TABLES = ("zone_shift_summary", "zone_shift_signal", "zone_shift_condition")
"""Las tres del turno, particionadas por ``shift_date``."""
TABLES = (*MINUTE_TABLES, *SHIFT_TABLES)

PARTITIONED_TABLES: dict[str, str] = {
    **dict.fromkeys(MINUTE_TABLES, "minute"),
    **dict.fromkeys(SHIFT_TABLES, "shift_date"),
}
"""Tablas particionadas por mes y su columna de partición."""

SHIFT_UPDATABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "zone_shift_summary": (
        "area_id",
        "shift_start",
        "shift_end",
        "schedule_version",
        "minutes_expected",
        "minutes_received",
        "running_ms",
        "presence_ms",
        "presence_running_ms",
        "entries",
        "computed_at",
    ),
    "zone_shift_signal": (
        "area_id",
        "signal_code",
        "asserted_ms",
        "invalid_ms",
        "changes",
        "asserted_running_ms",
        "deasserts_while_running",
        "computed_at",
    ),
    "zone_shift_condition": ("area_id", "true_ms", "entries", "computed_at"),
}
"""Columnas que el recálculo del turno (TASK-618) puede actualizar: nunca la clave ni el lugar."""

ARCHIVED_ONLINE_MONTHS = 13
"""Meses en línea del minuto (V3.9, Q7 del dueño, 02-12)."""

_MS = "BETWEEN 0 AND 60000"
_SIGNAL_CODE = "'^[A-Z0-9-]{2,32}$'"
"""``Code`` del contrato (U-01): el código legible de la señal en ese minuto."""
_SHIFT_CODE = "'^[A-Z0-9-]{1,16}$'"
_SIGNAL_VALUE = "'asserted', 'deasserted', 'unknown'"
"""Valor de una señal del contrato (U-01)."""


def _place(table: str, *, node: bool) -> str:
    """Organización, planta, área y zona (y el nodo en el minuto), con sus claves foráneas."""
    node_column = "node_id uuid NOT NULL," if node else ""
    node_key = (
        f"CONSTRAINT {table}_node_fkey FOREIGN KEY (organization_id, plant_id, node_id)"
        " REFERENCES identity.node_identity (organization_id, plant_id, node_id),"
        if node
        else ""
    )
    return f"""
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        area_id uuid,
        zone_id uuid NOT NULL,
        {node_column}
        CONSTRAINT {table}_zone_fkey FOREIGN KEY (organization_id, plant_id, zone_id)
            REFERENCES identity.zone (organization_id, plant_id, zone_id),
        CONSTRAINT {table}_area_fkey FOREIGN KEY (organization_id, plant_id, area_id)
            REFERENCES identity.area (organization_id, plant_id, area_id),
        {node_key}
    """


def _minute(table: str) -> str:
    """El minuto (alineado a 60 s), la fila (``row_id``) y la llegada."""
    return f"""
        minute timestamptz NOT NULL
            CONSTRAINT {table}_minute_aligned CHECK (extract(epoch FROM minute) % 60 = 0),
        row_id uuid NOT NULL,
        received_at timestamptz NOT NULL,
    """


_TABLES = (
    f"""
    CREATE TABLE fleet.zone_minute (
        {_place("zone_minute", node=True)}
        {_minute("zone_minute")}
        catalog_version integer NOT NULL CONSTRAINT zone_minute_catalog_version CHECK
            (catalog_version >= 1),
        running_ms integer NOT NULL CONSTRAINT zone_minute_running_ms CHECK (running_ms {_MS}),
        presence_ms integer NOT NULL CONSTRAINT zone_minute_presence_ms CHECK (presence_ms {_MS}),
        presence_running_ms integer NOT NULL CONSTRAINT zone_minute_presence_running_ms CHECK
            (presence_running_ms {_MS}),
        entries integer NOT NULL CONSTRAINT zone_minute_entries CHECK (entries {_MS}),
        "values" jsonb NOT NULL CONSTRAINT zone_minute_values_object CHECK
            (jsonb_typeof("values") = 'object' AND fleet.jsonb_object_size("values") <= 64),
        heartbeat_id uuid NOT NULL,
        CONSTRAINT zone_minute_presence_running_coherent CHECK
            (presence_running_ms <= least(presence_ms, running_ms)),
        CONSTRAINT zone_minute_pkey PRIMARY KEY (row_id, minute),
        CONSTRAINT zone_minute_key UNIQUE (zone_id, node_id, minute)
    ) PARTITION BY RANGE (minute)
    """,
    f"""
    CREATE TABLE fleet.zone_minute_signal (
        {_place("zone_minute_signal", node=True)}
        {_minute("zone_minute_signal")}
        signal_id uuid NOT NULL,
        signal_code text NOT NULL CONSTRAINT zone_minute_signal_code_format CHECK
            (signal_code ~ {_SIGNAL_CODE}),
        value_at_close text NOT NULL CONSTRAINT zone_minute_signal_value_values CHECK
            (value_at_close IN ({_SIGNAL_VALUE})),
        asserted_ms integer NOT NULL CONSTRAINT zone_minute_signal_asserted_ms CHECK
            (asserted_ms {_MS}),
        invalid_ms integer NOT NULL CONSTRAINT zone_minute_signal_invalid_ms CHECK
            (invalid_ms {_MS}),
        changes integer NOT NULL CONSTRAINT zone_minute_signal_changes CHECK (changes {_MS}),
        asserted_running_ms integer NOT NULL CONSTRAINT zone_minute_signal_asserted_running_ms
            CHECK (asserted_running_ms {_MS} AND asserted_running_ms <= asserted_ms),
        deasserts_while_running integer NOT NULL
            CONSTRAINT zone_minute_signal_deasserts_while_running CHECK
                (deasserts_while_running {_MS}),
        CONSTRAINT zone_minute_signal_pkey PRIMARY KEY (row_id, minute),
        CONSTRAINT zone_minute_signal_key UNIQUE (zone_id, node_id, minute, signal_id)
    ) PARTITION BY RANGE (minute)
    """,
    f"""
    CREATE TABLE fleet.zone_minute_condition (
        {_place("zone_minute_condition", node=True)}
        {_minute("zone_minute_condition")}
        standard_id uuid NOT NULL,
        standard_version integer NOT NULL CONSTRAINT zone_minute_condition_standard_version
            CHECK (standard_version >= 1),
        true_ms integer NOT NULL CONSTRAINT zone_minute_condition_true_ms CHECK (true_ms {_MS}),
        entries integer NOT NULL CONSTRAINT zone_minute_condition_entries CHECK (entries {_MS}),
        CONSTRAINT zone_minute_condition_pkey PRIMARY KEY (row_id, minute),
        CONSTRAINT zone_minute_condition_key
            UNIQUE (zone_id, node_id, minute, standard_id, standard_version)
    ) PARTITION BY RANGE (minute)
    """,
    f"""
    CREATE TABLE fleet.zone_shift_summary (
        {_place("zone_shift_summary", node=False)}
        shift_date date NOT NULL,
        shift_code text NOT NULL CONSTRAINT zone_shift_summary_code_format CHECK
            (shift_code ~ {_SHIFT_CODE}),
        shift_start timestamptz NOT NULL,
        shift_end timestamptz NOT NULL,
        schedule_version integer NOT NULL CONSTRAINT zone_shift_summary_schedule_version CHECK
            (schedule_version >= 1),
        minutes_expected integer NOT NULL CONSTRAINT zone_shift_summary_minutes_expected CHECK
            (minutes_expected BETWEEN 1 AND 1440),
        minutes_received integer NOT NULL CONSTRAINT zone_shift_summary_minutes_received CHECK
            (minutes_received >= 0),
        running_ms bigint NOT NULL CONSTRAINT zone_shift_summary_running_ms CHECK
            (running_ms >= 0),
        presence_ms bigint NOT NULL CONSTRAINT zone_shift_summary_presence_ms CHECK
            (presence_ms >= 0),
        presence_running_ms bigint NOT NULL CONSTRAINT zone_shift_summary_presence_running_ms
            CHECK (presence_running_ms >= 0),
        entries bigint NOT NULL CONSTRAINT zone_shift_summary_entries CHECK (entries >= 0),
        computed_at timestamptz NOT NULL,
        CONSTRAINT zone_shift_summary_interval CHECK (shift_end > shift_start),
        CONSTRAINT zone_shift_summary_presence_running_coherent CHECK
            (presence_running_ms <= least(presence_ms, running_ms)),
        CONSTRAINT zone_shift_summary_pkey PRIMARY KEY (zone_id, shift_date, shift_code)
    ) PARTITION BY RANGE (shift_date)
    """,
    f"""
    CREATE TABLE fleet.zone_shift_signal (
        {_place("zone_shift_signal", node=False)}
        shift_date date NOT NULL,
        shift_code text NOT NULL CONSTRAINT zone_shift_signal_code_format CHECK
            (shift_code ~ {_SHIFT_CODE}),
        signal_id uuid NOT NULL,
        signal_code text NOT NULL CONSTRAINT zone_shift_signal_signal_code_format CHECK
            (signal_code ~ {_SIGNAL_CODE}),
        asserted_ms bigint NOT NULL CONSTRAINT zone_shift_signal_asserted_ms CHECK
            (asserted_ms >= 0),
        invalid_ms bigint NOT NULL CONSTRAINT zone_shift_signal_invalid_ms CHECK
            (invalid_ms >= 0),
        changes bigint NOT NULL CONSTRAINT zone_shift_signal_changes CHECK (changes >= 0),
        asserted_running_ms bigint NOT NULL CONSTRAINT zone_shift_signal_asserted_running_ms
            CHECK (asserted_running_ms >= 0 AND asserted_running_ms <= asserted_ms),
        deasserts_while_running bigint NOT NULL
            CONSTRAINT zone_shift_signal_deasserts_while_running CHECK
                (deasserts_while_running >= 0),
        computed_at timestamptz NOT NULL,
        CONSTRAINT zone_shift_signal_pkey
            PRIMARY KEY (zone_id, shift_date, shift_code, signal_id)
    ) PARTITION BY RANGE (shift_date)
    """,
    f"""
    CREATE TABLE fleet.zone_shift_condition (
        {_place("zone_shift_condition", node=False)}
        shift_date date NOT NULL,
        shift_code text NOT NULL CONSTRAINT zone_shift_condition_code_format CHECK
            (shift_code ~ {_SHIFT_CODE}),
        standard_id uuid NOT NULL,
        standard_version integer NOT NULL CONSTRAINT zone_shift_condition_standard_version
            CHECK (standard_version >= 1),
        true_ms bigint NOT NULL CONSTRAINT zone_shift_condition_true_ms CHECK (true_ms >= 0),
        entries bigint NOT NULL CONSTRAINT zone_shift_condition_entries CHECK (entries >= 0),
        computed_at timestamptz NOT NULL,
        CONSTRAINT zone_shift_condition_pkey
            PRIMARY KEY (zone_id, shift_date, shift_code, standard_id, standard_version)
    ) PARTITION BY RANGE (shift_date)
    """,
    # Lecturas por planta y periodo (TASK-630) y la búsqueda de la planta en el resumen.
    "CREATE INDEX zone_minute_scope ON fleet.zone_minute (organization_id, plant_id, minute)",
    """
    CREATE INDEX zone_shift_summary_scope
        ON fleet.zone_shift_summary (organization_id, plant_id, shift_date)
    """,
)

_ORGANIZATION_POLICY = """
CREATE POLICY organization_isolation ON fleet.{table} AS PERMISSIVE FOR ALL TO PUBLIC
    USING (organization_id = shared.vigia_current_organization())
    WITH CHECK (organization_id = shared.vigia_current_organization())
"""

_PROVIDER_POLICY = """
CREATE POLICY provider_concession_scope ON fleet.{table} AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (identity.rls_provider_scope_allows(organization_id, plant_id))
    WITH CHECK (identity.rls_provider_scope_allows(organization_id, plant_id))
"""


def _row_security() -> list[str]:
    statements: list[str] = []
    for table in TABLES:
        statements += [
            f"ALTER TABLE fleet.{table} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE fleet.{table} FORCE ROW LEVEL SECURITY",
            _ORGANIZATION_POLICY.format(table=table),
            _PROVIDER_POLICY.format(table=table),
        ]
    return statements


def _triggers() -> list[str]:
    """Solo anexar en las tres del minuto (como ``heartbeat_history``), antes de las particiones:
    las particiones nacen con sus clones."""
    statements: list[str] = []
    for table in MINUTE_TABLES:
        statements += [
            f"CREATE TRIGGER append_only_update BEFORE UPDATE ON fleet.{table}"
            " FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()",
            f"CREATE TRIGGER append_only_delete BEFORE DELETE ON fleet.{table}"
            " FOR EACH ROW EXECUTE FUNCTION shared.vigia_reject_mutation()",
            f"CREATE TRIGGER append_only_no_truncate BEFORE TRUNCATE ON fleet.{table}"
            " FOR EACH STATEMENT EXECUTE FUNCTION shared.vigia_reject_mutation()",
        ]
        for trigger in ("append_only_update", "append_only_delete", "append_only_no_truncate"):
            statements.append(f"ALTER TABLE fleet.{table} ENABLE ALWAYS TRIGGER {trigger}")
    return statements


def _in(tables: tuple[str, ...]) -> str:
    return ", ".join(f"'{table}'" for table in tables)


# Las particiones, después de los disparadores de la tabla padre: nacen con sus clones.
_MONTH_PARTITIONS = f"""
DO $$
DECLARE
    first_month CONSTANT date := date_trunc('month', now() AT TIME ZONE 'UTC')::date;
    month_start date;
    parent text;
    bound_from text;
    bound_to text;
BEGIN
    FOREACH parent IN ARRAY ARRAY[{_in(TABLES)}] LOOP
        EXECUTE format('CREATE TABLE fleet.%I PARTITION OF fleet.%I DEFAULT',
                       parent || '_default', parent);
        PERFORM shared.vigia_protect_append_only_partition(
            format('fleet.%I', parent || '_default')::regclass);
        FOR offset_months IN 0..{PARTITION_MONTHS_AHEAD} LOOP
            month_start := (first_month + make_interval(months => offset_months))::date;
            IF parent IN ({_in(MINUTE_TABLES)}) THEN
                bound_from := to_char(month_start, 'YYYY-MM-DD') || ' 00:00:00+00';
                bound_to := to_char((month_start + interval '1 month')::date, 'YYYY-MM-DD')
                    || ' 00:00:00+00';
            ELSE
                bound_from := to_char(month_start, 'YYYY-MM-DD');
                bound_to := to_char((month_start + interval '1 month')::date, 'YYYY-MM-DD');
            END IF;
            EXECUTE format(
                'CREATE TABLE fleet.%I PARTITION OF fleet.%I FOR VALUES FROM (%L) TO (%L)',
                parent || to_char(month_start, '"_"YYYY"_"MM'), parent, bound_from, bound_to);
            PERFORM shared.vigia_protect_append_only_partition(
                format('fleet.%I', parent || to_char(month_start, '"_"YYYY"_"MM'))::regclass);
        END LOOP;
    END LOOP;
END
$$
"""

_ARCHIVABLE = (
    "'fleet.heartbeat_history', 'fleet.enrollment_attempt', 'fleet.fleet_alarm',"
    " 'fleet.zone_minute', 'fleet.zone_minute_signal', 'fleet.zone_minute_condition'"
)
"""Las tres de gob_0018 y las tres del minuto (13 meses en línea)."""

_PARTITION_FUNCTIONS = (
    """
    CREATE FUNCTION shared.vigia_create_zone_minute_month_partitions(
        first_month date, last_month date
    )
        RETURNS TABLE (parent text, partition text, month date, created boolean, blocked boolean)
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog
        SET lock_timeout = '5s'
    AS $$
    #variable_conflict use_variable
    DECLARE
        target record;
        current_month date;
        next_month date;
        partition_name text;
        has_rows boolean;
        by_minute boolean;
    BEGIN
        IF coalesce(pg_catalog.current_setting('vigia.actor_kind', true), '')
            NOT IN ('system', 'operator')
        THEN
            RAISE EXCEPTION 'solo el sistema o un operador crea particiones'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF first_month IS NULL OR last_month IS NULL
            OR first_month <> date_trunc('month', first_month)::date
            OR last_month <> date_trunc('month', last_month)::date
            OR last_month < first_month
            OR last_month > (first_month + interval '119 months')::date
        THEN
            RAISE EXCEPTION 'intervalo de meses no válido'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        -- El mismo candado que vigia_create_month_partitions: todas se serializan entre sí.
        PERFORM pg_catalog.pg_advisory_xact_lock(
            pg_catalog.hashtextextended('vigia_create_month_partitions', 0));
        FOR target IN
            SELECT * FROM (VALUES
                ('fleet', 'zone_minute', 'minute'),
                ('fleet', 'zone_minute_signal', 'minute'),
                ('fleet', 'zone_minute_condition', 'minute'),
                ('fleet', 'zone_shift_summary', 'shift_date'),
                ('fleet', 'zone_shift_signal', 'shift_date'),
                ('fleet', 'zone_shift_condition', 'shift_date')
            ) AS tables (schema_name, table_name, key_column)
        LOOP
            by_minute := target.key_column = 'minute';
            current_month := first_month;
            WHILE current_month <= last_month LOOP
                next_month := (current_month + interval '1 month')::date;
                partition_name := target.table_name || to_char(current_month, '"_"YYYY"_"MM');
                parent := target.schema_name || '.' || target.table_name;
                partition := target.schema_name || '.' || partition_name;
                month := current_month;
                created := false;
                blocked := false;
                IF to_regclass(format('%I.%I', target.schema_name, partition_name)) IS NULL THEN
                    IF by_minute THEN
                        EXECUTE format(
                            'SELECT EXISTS (SELECT 1 FROM %I.%I WHERE %I >= $1 AND %I < $2)',
                            target.schema_name, target.table_name || '_default',
                            target.key_column, target.key_column)
                            INTO has_rows
                            USING (current_month::timestamp AT TIME ZONE 'UTC'),
                                (next_month::timestamp AT TIME ZONE 'UTC');
                    ELSE
                        EXECUTE format(
                            'SELECT EXISTS (SELECT 1 FROM %I.%I WHERE %I >= $1 AND %I < $2)',
                            target.schema_name, target.table_name || '_default',
                            target.key_column, target.key_column)
                            INTO has_rows USING current_month, next_month;
                    END IF;
                    IF has_rows THEN
                        blocked := true;
                    ELSE
                        BEGIN
                            IF by_minute THEN
                                EXECUTE format(
                                    'CREATE TABLE %I.%I PARTITION OF %I.%I'
                                    ' FOR VALUES FROM (%L) TO (%L)',
                                    target.schema_name, partition_name,
                                    target.schema_name, target.table_name,
                                    (current_month::timestamp AT TIME ZONE 'UTC'),
                                    (next_month::timestamp AT TIME ZONE 'UTC'));
                            ELSE
                                EXECUTE format(
                                    'CREATE TABLE %I.%I PARTITION OF %I.%I'
                                    ' FOR VALUES FROM (%L) TO (%L)',
                                    target.schema_name, partition_name,
                                    target.schema_name, target.table_name,
                                    current_month, next_month);
                            END IF;
                            PERFORM shared.vigia_protect_append_only_partition(
                                format('%I.%I', target.schema_name, partition_name)::regclass);
                            created := true;
                        EXCEPTION WHEN duplicate_table THEN
                            created := false;
                        END;
                    END IF;
                END IF;
                RETURN NEXT;
                current_month := next_month;
            END LOOP;
        END LOOP;
    END
    $$
    """,
    """
    COMMENT ON FUNCTION shared.vigia_create_zone_minute_month_partitions(date, date) IS
        'Particiones mensuales que falten de las tablas del minuto (por minute, UTC) y del turno '
        '(por shift_date), protegidas; salta el mes con filas en la partición por defecto '
        '(TASK-617)'
    """,
    """
    CREATE FUNCTION shared.vigia_zone_minute_default_partition_rows()
        RETURNS TABLE (parent text, row_count bigint)
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog
    AS $$
    BEGIN
        IF coalesce(pg_catalog.current_setting('vigia.actor_kind', true), '')
            NOT IN ('system', 'operator')
        THEN
            RAISE EXCEPTION 'solo el sistema o un operador lee la partición por defecto'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN QUERY
            SELECT 'fleet.zone_minute', count(*) FROM fleet.zone_minute_default
            UNION ALL
            SELECT 'fleet.zone_minute_signal', count(*) FROM fleet.zone_minute_signal_default
            UNION ALL
            SELECT 'fleet.zone_minute_condition', count(*)
                FROM fleet.zone_minute_condition_default
            UNION ALL
            SELECT 'fleet.zone_shift_summary', count(*) FROM fleet.zone_shift_summary_default
            UNION ALL
            SELECT 'fleet.zone_shift_signal', count(*) FROM fleet.zone_shift_signal_default
            UNION ALL
            SELECT 'fleet.zone_shift_condition', count(*)
                FROM fleet.zone_shift_condition_default;
    END
    $$
    """,
    """
    COMMENT ON FUNCTION shared.vigia_zone_minute_default_partition_rows() IS
        'Filas de cada partición por defecto del minuto y del turno (default_partition_rows, '
        'TASK-617)'
    """,
    # El archivado de gob_0018, ampliado a las tres del minuto. Mismo cuerpo, misma firma y mismos
    # privilegios (CREATE OR REPLACE los conserva); solo crece la lista: la imagen N-1 sigue
    # archivando sus tres tablas igual.
    f"""
    CREATE OR REPLACE FUNCTION shared.vigia_attached_table_partition(
        table_name text, partition_name text
    )
        RETURNS regclass
        LANGUAGE plpgsql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog
    AS $$
    DECLARE
        found regclass;
    BEGIN
        IF table_name IS NULL OR table_name NOT IN ({_ARCHIVABLE}) THEN
            RAISE EXCEPTION 'tabla no archivable' USING ERRCODE = 'invalid_parameter_value';
        END IF;
        IF partition_name IS NULL OR partition_name !~ (
            '^' || pg_catalog.split_part(table_name, '.', 2) || '_[0-9]{{4}}_(0[1-9]|1[0-2])$'
        ) THEN
            RAISE EXCEPTION 'nombre de partición no válido'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        SELECT inheritance.inhrelid::regclass INTO found
            FROM pg_inherits AS inheritance
            JOIN pg_class AS child ON child.oid = inheritance.inhrelid
            WHERE inheritance.inhparent = table_name::regclass
                AND child.relname = partition_name;
        IF found IS NULL THEN
            RAISE EXCEPTION 'la partición no está adjunta' USING ERRCODE = 'undefined_table';
        END IF;
        RETURN found;
    END
    $$
    """,  # noqa: S608 - solo constantes del módulo, sin entrada externa
    """
    CREATE OR REPLACE FUNCTION shared.vigia_table_partition_keys(
        table_name text, OUT id_column text, OUT at_column text, OUT open_predicate text
    )
        LANGUAGE sql
        IMMUTABLE
        SET search_path = pg_catalog
    AS $$
        SELECT keys.id_column, keys.at_column, keys.open_predicate
        FROM (VALUES
            ('fleet.heartbeat_history', 'heartbeat_id', 'received_at', 'false'),
            ('fleet.enrollment_attempt', 'attempt_id', 'attempted_at', 'false'),
            ('fleet.fleet_alarm', 'alarm_id', 'raised_at', 'cleared_at IS NULL'),
            ('fleet.zone_minute', 'row_id', 'minute', 'false'),
            ('fleet.zone_minute_signal', 'row_id', 'minute', 'false'),
            ('fleet.zone_minute_condition', 'row_id', 'minute', 'false')
        ) AS keys (table_name, id_column, at_column, open_predicate)
        WHERE keys.table_name = vigia_table_partition_keys.table_name
    $$
    """,
)

_ENTITIES = {
    "zone_minute": "Minuto de la zona por nodo (V3.9)",
    "zone_minute_signal": "Señal del minuto de la zona por nodo (V3.9)",
    "zone_minute_condition": "Condición del minuto de la zona por nodo (V3.9)",
    "zone_shift_summary": "Resumen del turno de la zona (V3.9)",
    "zone_shift_signal": "Señal del turno de la zona (V3.9)",
    "zone_shift_condition": "Condición del turno de la zona (V3.9)",
}


def _grants() -> list[str]:
    statements: list[str] = []
    for signature in (
        "shared.vigia_create_zone_minute_month_partitions(date, date)",
        "shared.vigia_zone_minute_default_partition_rows()",
    ):
        statements += [
            f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC",
            f"GRANT EXECUTE ON FUNCTION {signature} TO vigia_app",
        ]
    for table in MINUTE_TABLES:
        statements.append(f"GRANT SELECT, INSERT ON fleet.{table} TO vigia_app")
    for table, columns in SHIFT_UPDATABLE_COLUMNS.items():
        statements += [
            f"GRANT SELECT, INSERT ON fleet.{table} TO vigia_app",
            f"GRANT UPDATE ({', '.join(columns)}) ON fleet.{table} TO vigia_app",
        ]
    return statements


def _comments() -> list[str]:
    statements = []
    for table in TABLES:
        retention = (
            f"⛓ solo anexar; {ARCHIVED_ONLINE_MONTHS} meses en línea por archivado"
            if table in MINUTE_TABLES
            else "sin vencimiento en el piloto"
        )
        statements.append(
            f"COMMENT ON TABLE fleet.{table} IS '{_ENTITIES[table]}; {retention}; seguridad a"
            " nivel de fila forzada por organización y concesión de proveedor'"
        )
    statements.append(
        "COMMENT ON COLUMN fleet.zone_minute.area_id IS 'Área de la zona cuando se guardó el"
        " minuto (V3.10): no cambia si la zona pasa a otra área'"
    )
    return statements


def upgrade() -> None:
    op.execute("SET LOCAL ROLE vigia_migrate")
    for statement in (
        *_TABLES,
        *_row_security(),
        *_triggers(),
        _MONTH_PARTITIONS,
        *_PARTITION_FUNCTIONS,
        *_grants(),
        *_comments(),
    ):
        op.execute(statement)
    op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se revierte redesplegando la imagen anterior."
    )
