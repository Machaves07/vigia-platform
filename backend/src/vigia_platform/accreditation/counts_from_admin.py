"""``vigia-admin zone-counts-from``: desde qué día cuenta una zona (A-152; ``shared.trial``).

``--from AAAA-MM-DD`` la fija y ``--clear`` la quita; muestra la que había, pide confirmación y,
con ``--dry-run``, solo dice lo que haría. No escribe el expediente: ``counts_from`` es
configuración de la zona, y su rastro es la entrada ``zone_counts_from_changed`` en la auditoría de
la proveedora, con el operador, la fecha anterior y la nueva, **antes** de confirmar el cambio (como
``node_configuration_write``): si la auditoría falla, el cambio no ocurre.

**Un informe sellado manda** (BR-LAZ-102: no se rehace). La orden se niega si la zona ya tiene
sellado un mes igual o posterior al de la fecha nueva **o** al de la que había: ese mes se selló con
una fecha, y otra lo contradiría (un mes sellado que pasaría a ser del ensayo, o al revés). Con la
fecha todavía sin llegar no hay ninguno, y se corrige las veces que haga falta.

La tarea del informe mensual corre a las 04:00 UTC: la orden no se lanza mientras compone.
"""

from __future__ import annotations

import argparse
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    AdminError,
    AdminRuntime,
    ExitCode,
    Streams,
    _add_common,
    _add_operator,
    _confirm,
    _emit,
    _operator_context,
    _require_provider,
    _uuid_argument,
)
from vigia_platform.identity.authz.authorize import ResourceNotFound
from vigia_platform.ledger.application.audit_writer import AuditOperation, ResourceRef
from vigia_platform.shared.context import ActorUnit

__all__ = ["COMMAND", "add_parser", "run"]

COMMAND: Final = "zone-counts-from"

_LOCK_ZONE: Final = text(
    "SELECT plant_id, code, counts_from FROM identity.zone"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id FOR UPDATE"
)
_SEALED_SINCE: Final = text(
    "SELECT to_char(max(period), 'YYYY-MM') FROM accreditation.monthly_package"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id AND state = 'sealed'"
    " AND period >= date_trunc('month', CAST(:since AS date))"
)
_SET: Final = text(
    "UPDATE identity.zone SET counts_from = :counts_from"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id"
)


@dataclass(frozen=True)
class _CountsFromTask:
    """Descriptor a demanda para el constructor de contexto existente; sin horario."""

    task_name: str = "zone_counts_from"
    unit: ActorUnit = ActorUnit.U04


def _date_argument(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("debe ser un día AAAA-MM-DD") from None


def add_parser(commands: Any) -> None:
    """Registra ``zone-counts-from`` en el analizador de ``vigia-admin``."""
    parser = commands.add_parser(
        COMMAND,
        help="fija o quita el día desde el que cuenta una zona",
        description=(
            "Desde ese día, en la hora de la planta, lo anterior es del ensayo: se consulta, pero\n"
            "no está en pendientes, avisos, cifras ni informes. Hasta que llega no cambia nada.\n"
            "Se niega si ya hay un informe mensual sellado que la contradiga."
        ),
    )
    parser.add_argument("--organization", required=True, type=_uuid_argument, metavar="UUID")
    parser.add_argument("--zone", required=True, type=_uuid_argument, metavar="UUID")
    chosen = parser.add_mutually_exclusive_group(required=True)
    chosen.add_argument(
        "--from",
        dest="counts_from",
        type=_date_argument,
        metavar="AAAA-MM-DD",
        help="el primer día que cuenta, en la hora de la planta",
    )
    chosen.add_argument("--clear", action="store_true", help="quita la fecha: cuenta todo")
    _add_operator(parser)
    _add_common(parser, confirm=True)


async def _change(
    args: argparse.Namespace, runtime: AdminRuntime, operator: Any, *, write: bool
) -> dict[str, object]:
    """Comprueba y, con ``write``, cambia la fecha con su auditoría. Devuelve lo que había."""
    scope = {"organization_id": args.organization, "zone_id": args.zone}
    chosen: date | None = args.counts_from
    # Los datos del cliente, con el contexto de iteración de U-04, como la reconstrucción a demanda.
    context = runtime.contexts.context_for_organization(_CountsFromTask(), args.organization)
    async with runtime.database.transaction(context) as transaction:
        row = (await transaction.execute(_LOCK_ZONE, scope)).first()
        if row is None:
            raise ResourceNotFound()
        previous: date | None = row.counts_from
        known = [day for day in (previous, chosen) if day is not None]
        if known and previous != chosen:
            sealed = (
                await transaction.execute(_SEALED_SINCE, {**scope, "since": min(known)})
            ).scalar()
            if sealed is not None:
                raise AdminError(
                    "month_sealed",
                    f"el informe de {sealed} ya está sellado y esa fecha lo contradiría",
                    ExitCode.REJECTED,
                )
        output: dict[str, object] = {
            "organization_id": str(args.organization),
            "plant_id": str(uuid.UUID(str(row.plant_id))),
            "zone_id": str(args.zone),
            "zone_code": str(row.code),
            "previous": None if previous is None else previous.isoformat(),
            "counts_from": None if chosen is None else chosen.isoformat(),
            "changed": previous != chosen,
        }
        if write and previous != chosen:
            await transaction.execute(_SET, {**scope, "counts_from": chosen})
            await runtime.audit.append(
                operator,
                AuditOperation.ZONE_COUNTS_FROM_CHANGED,
                resource=ResourceRef("zone", args.zone),
                filters={
                    key: output[key]  # type: ignore[misc]
                    for key in ("organization_id", "plant_id", "zone_id", "previous", "counts_from")
                },
            )
    return output


async def run(
    args: argparse.Namespace, config: AdminConfig, runtime: AdminRuntime, streams: Streams
) -> None:
    _require_provider(config)
    operator = await _operator_context(args, runtime)
    output = await _change(args, runtime, operator, write=False)
    if not args.dry_run and output["changed"]:
        before, after = output["previous"] or "sin fecha", output["counts_from"] or "sin fecha"
        _confirm(
            args,
            streams,
            str(output["zone_code"]),
            f"cambiar desde qué día cuenta la zona {output['zone_code']}: {before} → {after}",
        )
        output = await _change(args, runtime, operator, write=True)
    _emit(streams, {"command": COMMAND, "dry_run": args.dry_run, **output})
