"""Lo que un periodo de la acreditación deja fuera por ser del ensayo (A-152; ``shared.trial``).

Las métricas, la exposición y el informe mensual leen la historia entera y **filtran al contar**: el
pliegue necesita el contexto completo. ``period_cut`` dice, para una zona y un periodo:

- ``counts_from``: el día desde el que cuenta la zona, si el periodo llega más allá de él. Un
  periodo entero anterior **no se corta** (``NO_CUT``): se ve tal como fue. Como es siempre un día
  1, ningún mes queda partido: del que se corta solo se apartan casos;
- ``subjects``: los casos del ensayo de la zona, que no cuentan en ninguna cifra del periodo.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from sqlalchemy import text

from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import trial_before, trial_sql

__all__ = ["NO_CUT", "TrialCut", "period_cut"]

_ZONE: Final = text(
    "SELECT z.counts_from, p.timezone FROM identity.zone AS z JOIN identity.plant AS p"
    " ON p.organization_id = z.organization_id AND p.plant_id = z.plant_id"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id"
)
_SUBJECTS: Final = text(
    "SELECT f.subject_id FROM loop.finding_state AS f"
    " WHERE f.organization_id = :organization_id AND f.zone_id = :zone_id"
    " AND f.occurred_at_bucket < CAST(:since AS timestamptz)"
    " AND @TRIAL@".replace("@TRIAL@", trial_sql("f", before="CAST(:since AS timestamptz)"))
)
"""El prefiltro por cubo no cambia nada (el cubo nunca pasa del instante exacto y la ventana es de
15 minutos o más) y deja fuera, por partición e índice, lo posterior al corte."""


@dataclass(frozen=True, slots=True)
class TrialCut:
    counts_from: date | None
    subjects: frozenset[uuid.UUID]


NO_CUT: Final = TrialCut(None, frozenset())


async def period_cut(
    transaction: Transaction, zone_id: uuid.UUID, *, end: datetime, now: datetime
) -> TrialCut:
    """El corte del periodo que termina en ``end``, visto a la hora ``now``."""
    scope = {"organization_id": transaction.context.organization_id, "zone_id": zone_id}
    row = (await transaction.execute(_ZONE, scope)).first()
    since = None if row is None else trial_before(row.counts_from, str(row.timezone), now)
    if row is None or since is None or end <= since:
        return NO_CUT
    rows = (await transaction.execute(_SUBJECTS, {**scope, "since": since})).all()
    subjects = frozenset(uuid.UUID(str(found.subject_id)) for found in rows)
    return TrialCut(row.counts_from, subjects)
