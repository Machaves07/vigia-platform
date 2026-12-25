"""El tiempo en zona de cada episodio y lo que aporta a la serie única (A-154, E4).

Revisión laz_0057, **aditiva**: una tabla nueva, ``loop.episode_time_in_zone``. No toca ni
reescribe ninguna tabla existente, ni el expediente, ni la proyección del lazo.

Una fila por episodio, en milisegundos enteros (R-EXP-12: se redondea solo al mostrar), con la
versión de la regla con que se calculó (R-EXP-13). La escribe el trabajador
``episode_time_in_zone`` cada 15 minutos y la orden ``vigia-admin backfill-episode-time-in-zone``
(``accreditation.exposure.time_in_zone_worker``) con la **misma** función pura
(``loop.domain.episode_time_in_zone``); la leen las listas del lazo, el historial y el detalle.

**Columnas** (por qué está cada una):

- ``organization_id``, ``plant_id``, ``zone_id`` y ``episode_id``: la clave es
  ``(organization_id, episode_id)``, una fila por episodio; planta y zona, para la seguridad a
  nivel de fila por concesión de proveedor y para leer por zona y periodo.
- ``entered_at``, ``last_seen_at``, ``time_in_zone_ms`` y ``approximate``: el tiempo en zona de
  A-153 (de la primera a la última detección, sin la espera de cierre), la cifra de cada
  observación (R-EXP-8). ``time_in_zone_ms`` es exactamente ``last_seen_at - entered_at`` en la
  rejilla del milisegundo de la serie (cada marca truncada a su milisegundo; una restricción lo
  exige), así que con marcas de submilisegundo lo que aporta nunca lo supera; ``last_seen_at``
  nunca pasa de ``episode_ended_at``.
- ``state``, ``trial`` y ``counted_status``: con qué estado y si era del ensayo se calculó, y si
  suma: ``counts`` (confirmado o por revisar), ``controlled`` (riesgo controlado, aparte, D3),
  ``not_counted_state`` (falsa alarma u operación autorizada), ``not_counted_standard`` (familia o
  tier que no suman, D5), ``trial`` (A-152) o ``not_computable`` (sin señal dura, D11).
- ``own_counted_ms``: su intervalo en zona dentro de los instantes contados (lo observable, sin la
  compuerta revocada); ``counted_ms``: lo que **aporta** a la serie como confirmado o por
  revisar, lo único que suma; ``controlled_ms``: lo que aporta como riesgo controlado, que nunca
  suma. Las tres son nulas a la vez, y solo si ``not_computable`` (nunca 0 en su lugar), y
  ``counted_ms + controlled_ms ≤ own_counted_ms ≤ time_in_zone_ms``. La diferencia entre
  ``time_in_zone_ms`` y ``own_counted_ms`` es lo «sin cobertura»; entre ``own_counted_ms`` y lo
  que aporta, lo «compartido con otra observación».
- ``rule_version``, ``episode_ended_at`` y ``continues_open``: con qué regla y con qué último tramo
  se calculó. Si el episodio cambia (llega otro tramo) o la regla sube, la fila deja de servir y
  la lectura calcula al vuelo hasta que el trabajador la rehace.
- ``settled`` y ``computed_at``: ``settled`` si se calculó con todos sus meses ya terminados, como
  el indicador mensual materializado. Una fila sin asentar se rehace en cada pasada.

**Índices.** La clave primaria (la lectura por episodio de las listas y el detalle, y el
``ON CONFLICT`` del guardado); ``episode_time_in_zone_zone_entered`` por zona e inicio, para leer
una zona en un periodo (el comprobador y E5); y ``episode_time_in_zone_unsettled``, parcial, para
que el trabajador encuentre en cada pasada lo que aún no se asentó sin recorrer la tabla.

**Sin clave foránea a ``loop.episode``**: la reconstrucción de la proyección la reescribe desde su
tabla sombra y no debe depender de esta. Una fila sin episodio no la lee nadie.

``vigia_app``: ``SELECT``, ``INSERT`` y ``UPDATE`` de las columnas calculadas; nunca ``DELETE``
ni ``TRUNCATE``. Seguridad a nivel de fila forzada por organización y concesión por planta.

**Candados.** Solo crea objetos nuevos: la clave foránea a ``identity.zone`` pide un candado breve
en ella. Con ``lock_timeout`` de 5 s, si un escritor a medias lo retiene la migración falla entera
y se repite.

**Vuelta atrás.** Redesplegar la imagen anterior: arranca sobre este esquema y no conoce la
tabla, así que las listas vuelven a la cifra de antes. ``MINIMUM_SCHEMA_VERSION`` sube a 57: las
listas, el detalle y el trabajador de esta imagen la leen.
"""

from __future__ import annotations

from typing import Final

from alembic import op

from migrations.laz_policies import retention_tag, row_security

revision: str = "laz_0057"
down_revision: str | None = "gob_0056"
branch_labels: None = None
depends_on: None = None

TABLE: Final = "episode_time_in_zone"
STATES: Final = ("confirmed", "pending", "controlled", "false_positive", "authorized")
"""Los valores de ``EpisodeState`` (una prueba exige que coincidan)."""
STATUSES: Final = (
    "counts",
    "controlled",
    "not_counted_state",
    "not_counted_standard",
    "trial",
    "not_computable",
)
"""Los valores de ``CountedStatus`` (una prueba exige que coincidan)."""
COMPUTED_COLUMNS: Final = (
    "rule_version",
    "episode_ended_at",
    "continues_open",
    "state",
    "trial",
    "entered_at",
    "last_seen_at",
    "time_in_zone_ms",
    "approximate",
    "counted_status",
    "own_counted_ms",
    "counted_ms",
    "controlled_ms",
    "settled",
    "computed_at",
)
"""Las columnas que el trabajador reescribe (el ``UPDATE`` de ``vigia_app``)."""


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


_TABLE: Final = (
    f"""
    CREATE TABLE loop.{TABLE} (
        organization_id uuid NOT NULL,
        plant_id uuid NOT NULL,
        zone_id uuid NOT NULL,
        episode_id uuid NOT NULL,
        rule_version text NOT NULL
            CONSTRAINT {TABLE}_rule_version CHECK (rule_version ~ '^exposure-v[0-9]+$'),
        episode_ended_at timestamptz NOT NULL,
        continues_open boolean NOT NULL,
        state text NOT NULL CONSTRAINT {TABLE}_state_values CHECK (state IN ({_values(STATES)})),
        trial boolean NOT NULL,
        entered_at timestamptz NOT NULL,
        last_seen_at timestamptz NOT NULL,
        time_in_zone_ms bigint NOT NULL,
        approximate boolean NOT NULL,
        counted_status text NOT NULL
            CONSTRAINT {TABLE}_counted_status_values
            CHECK (counted_status IN ({_values(STATUSES)})),
        own_counted_ms bigint,
        counted_ms bigint,
        controlled_ms bigint,
        settled boolean NOT NULL,
        computed_at timestamptz NOT NULL,
        CONSTRAINT {TABLE}_pkey PRIMARY KEY (organization_id, episode_id),
        CONSTRAINT {TABLE}_interval
            CHECK (entered_at <= last_seen_at AND last_seen_at <= episode_ended_at),
        CONSTRAINT {TABLE}_time_in_zone_exact CHECK (
            time_in_zone_ms = floor(extract(epoch FROM last_seen_at) * 1000)
            - floor(extract(epoch FROM entered_at) * 1000)
        ),
        CONSTRAINT {TABLE}_series_all_or_none CHECK (
            (own_counted_ms IS NULL) = (counted_status = 'not_computable')
            AND (counted_ms IS NULL) = (counted_status = 'not_computable')
            AND (controlled_ms IS NULL) = (counted_status = 'not_computable')
        ),
        CONSTRAINT {TABLE}_series_bounded CHECK (
            counted_ms >= 0 AND controlled_ms >= 0
            AND counted_ms + controlled_ms <= own_counted_ms
            AND own_counted_ms <= time_in_zone_ms
        ),
        CONSTRAINT {TABLE}_counted_only_when_counts
            CHECK (counted_ms = 0 OR counted_status = 'counts'),
        CONSTRAINT {TABLE}_controlled_only_when_controlled
            CHECK (controlled_ms = 0 OR counted_status = 'controlled'),
        CONSTRAINT {TABLE}_status_state CHECK (
            (counted_status <> 'counts' OR state IN ('confirmed', 'pending'))
            AND (counted_status <> 'controlled' OR state = 'controlled')
            AND (counted_status <> 'not_counted_state'
                 OR state IN ('false_positive', 'authorized'))
            AND (counted_status <> 'trial' OR trial)
        ),
        CONSTRAINT {TABLE}_zone_fkey FOREIGN KEY (organization_id, plant_id, zone_id)
            REFERENCES identity.zone (organization_id, plant_id, zone_id)
    )
    """,
    f"CREATE INDEX {TABLE}_zone_entered"
    f" ON loop.{TABLE} (organization_id, plant_id, zone_id, entered_at)",
    f"CREATE INDEX {TABLE}_unsettled ON loop.{TABLE} (organization_id, plant_id, zone_id)"
    " WHERE NOT settled",
    *row_security("loop", TABLE, plant_column="plant_id", organization_only=False),
    f"GRANT SELECT, INSERT, UPDATE ({', '.join(COMPUTED_COLUMNS)}) ON loop.{TABLE} TO vigia_app",
    f"COMMENT ON TABLE loop.{TABLE} IS 'Tiempo en zona de cada episodio y lo que aporta a la"
    " serie única de exposición (A-154, E4), en milisegundos enteros y con la versión de la regla;"
    " la calcula el trabajador episode_time_in_zone con la misma función que el indicador mensual"
    " y la leen las listas, el historial y el detalle; se recalcula entera desde la proyección y la"
    " cobertura; seguridad a nivel de fila forzada por organización y concesión de proveedor por"
    f" planta; retención: sin caducidad; {retention_tag('ledger_projection')}'",
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE vigia_migrate")
    op.execute("SET LOCAL lock_timeout = '5s'")
    for statement in _TABLE:
        op.execute(statement)
    op.execute("RESET ROLE")


def downgrade() -> None:
    raise NotImplementedError(
        "Solo hacia adelante (NFR-NUC-14): se revierte redesplegando la imagen anterior."
    )
