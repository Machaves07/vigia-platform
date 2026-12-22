"""El expediente de una base desechable, sellado con el reloj inyectado de la prueba.

El disparador de la cadena y los valores por defecto usan ``clock_timestamp()``; aquí leen una copia
del ``Clock`` simulado. Se conservan la exclusión, las secuencias, los hashes y la RLS: no se
reescribe ninguna recepción ni se desactiva *append-only*. Al salir todo queda como estaba.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

__all__ = ["ledger_clock"]

_DEFAULTS = (("ledger.ledger_record", "received_at"), ("shared.audit_entry", "occurred_at"))


@contextmanager
def ledger_clock(
    execute: Callable[..., Any], fetch: Callable[..., Any], now: datetime
) -> Iterator[Callable[[datetime], None]]:
    """Mientras dura, la base sella con la hora fijada; entrega cómo cambiarla."""

    def set_defaults(source: str) -> None:
        for table, column in _DEFAULTS:
            execute(
                f"ALTER TABLE {table} ALTER COLUMN {column}"
                f" SET DEFAULT date_trunc('milliseconds', {source})"
            )

    def set_now(moment: datetime) -> None:
        execute("UPDATE ledger.metrics_test_clock SET at=$1", moment)

    (row,) = fetch("SELECT pg_get_functiondef('ledger.vigia_chain_link()'::regprocedure)")
    original = row[0]
    assert "clock_timestamp()" in original
    execute("CREATE TABLE ledger.metrics_test_clock (at timestamptz NOT NULL)")
    execute("INSERT INTO ledger.metrics_test_clock VALUES ($1)", now)
    execute(
        "CREATE FUNCTION ledger.metrics_test_now() RETURNS timestamptz LANGUAGE sql"
        " STABLE SECURITY DEFINER SET search_path=pg_catalog"
        " AS 'SELECT at FROM ledger.metrics_test_clock'"
    )
    execute(original.replace("clock_timestamp()", "ledger.metrics_test_now()"))
    set_defaults("ledger.metrics_test_now()")
    try:
        yield set_now
    finally:
        execute(original)
        set_defaults("clock_timestamp()")
        execute("DROP FUNCTION ledger.metrics_test_now()")
        execute("DROP TABLE ledger.metrics_test_clock")
