"""Poner a una zona su «cuenta desde» en las pruebas (A-152; ``shared.trial``)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

__all__ = ["count_everything", "count_from_tomorrow"]


def count_from_tomorrow(execute: Callable[..., Any], zone_id: uuid.UUID, now: datetime) -> None:
    """La zona cuenta desde mañana, en la hora de su planta: lo de hoy será del ensayo."""
    execute(
        "UPDATE identity.zone AS z SET counts_from = ($2 AT TIME ZONE p.timezone)::date + 1"
        " FROM identity.plant AS p WHERE p.plant_id = z.plant_id AND z.zone_id = $1",
        zone_id,
        now,
    )


def count_everything(execute: Callable[..., Any], zone_id: uuid.UUID) -> None:
    execute("UPDATE identity.zone SET counts_from = NULL WHERE zone_id = $1", zone_id)
