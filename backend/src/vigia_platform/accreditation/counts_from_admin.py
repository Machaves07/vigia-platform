"""``vigia-admin zone-counts-from``: desde qué día cuenta una zona (A-152; ``shared.trial``).

``--from AAAA-MM-DD`` la fija y ``--clear`` la quita; muestra la que había, pide confirmación y,
con ``--dry-run``, solo dice lo que haría. No escribe el expediente: ``counts_from`` es
configuración de la zona, y su rastro es la entrada ``zone_counts_from_changed`` en la auditoría de
la proveedora, con el operador, la fecha anterior y la nueva, **antes** de confirmar el cambio (como
``node_configuration_write``): si la auditoría falla, el cambio no ocurre.

**Siempre un día 1** (también lo exige la base): los informes son por meses enteros.

**Un informe sellado manda** (BR-LAZ-102: no se rehace). La orden se niega si la zona ya tiene
sellado un mes igual o posterior al de la fecha nueva **o** al de la que había: ese mes se selló con
una fecha, y otra lo contradiría (un mes sellado que pasaría a ser del ensayo, o al revés). Con la
fecha todavía sin llegar no hay ninguno, y se corrige las veces que haga falta.

**Lo que se sellaría** (``will_seal``): adelantar o quitar la fecha deja pendientes meses que ella
apartaba, y la próxima pasada del informe mensual los sella. Antes de confirmar se dicen uno a uno,
con la misma cuenta que hace esa pasada (``monthly.task.due_periods``). Quitar o retrasar una fecha
que ya llegó exige además ``--clear-started``: los casos reales desde la que había volverían al
ensayo, y la orden dice cuántos.

La tarea del informe mensual corre a las 04:00 UTC: la orden no se lanza mientras compone.
"""

from __future__ import annotations

import argparse
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import text

from vigia_platform.accreditation.monthly.repository import MonthlyPackageRepository, ZoneRef
from vigia_platform.accreditation.monthly.task import MONTHLY_PACKAGE_SCHEDULE, due_periods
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
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.shared.context import ActorUnit
from vigia_platform.shared.db import Transaction
from vigia_platform.shared.trial import trial_before, trial_sql

__all__ = ["COMMAND", "add_parser", "run"]

COMMAND: Final = "zone-counts-from"

_LOCK_ZONE: Final = text(
    "SELECT z.plant_id, z.code, z.counts_from, p.timezone FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id AND p.plant_id = z.plant_id"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id FOR UPDATE OF z"
)
_SEALED_SINCE: Final = text(
    "SELECT to_char(max(period), 'YYYY-MM') FROM accreditation.monthly_package"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id AND state = 'sealed'"
    " AND period >= date_trunc('month', CAST(:since AS date))"
)
_LEAVING: Final = text(
    "SELECT count(*) FROM loop.finding_state AS f"
    " WHERE f.organization_id = :organization_id AND f.zone_id = :zone_id"
    " AND @LATER@ AND NOT @EARLIER@".replace(
        "@LATER@", trial_sql("f", before="CAST(:later AS timestamptz)")
    ).replace("@EARLIER@", trial_sql("f", before="CAST(:earlier AS timestamptz)"))
)
"""Los casos que cuentan con la fecha que había y serían del ensayo con la nueva, más tarde."""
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
        day = date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("debe ser un día AAAA-MM-DD") from None
    if day.day != 1:
        raise argparse.ArgumentTypeError("debe ser el día 1 de un mes")
    return day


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
        help="el primer día que cuenta, en la hora de la planta; siempre un día 1",
    )
    chosen.add_argument("--clear", action="store_true", help="quita la fecha: cuenta todo")
    parser.add_argument(
        "--clear-started",
        action="store_true",
        help="quita o retrasa también una fecha que ya llegó (los casos de entre las dos fechas"
        " vuelven al ensayo)",
    )
    _add_operator(parser)
    _add_common(parser, confirm=True)


def _start(day: date, timezone: str) -> datetime:
    """El instante en que empieza ``day`` en la planta."""
    return datetime.combine(day, time(), tzinfo=ZoneInfo(timezone)).astimezone(UTC)


async def _will_seal(
    transaction: Transaction, runtime: AdminRuntime, previous: ZoneRef, chosen: ZoneRef
) -> list[str]:
    """Los meses que la próxima pasada del informe mensual sellaría **por** el cambio."""
    now = runtime.clock.now()
    run = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        seconds=MONTHLY_PACKAGE_SCHEDULE.offset_seconds
    )
    if run <= now:
        run += timedelta(days=1)
    database: Any = runtime.database
    config = PostgresLoopConfigurationRepository(database)
    plant_config = await config.current(transaction, chosen.plant_id)
    if plant_config is None:
        return []
    repository = MonthlyPackageRepository(database=database)
    before = await due_periods(transaction, previous, plant_config, repository, run)
    after = await due_periods(transaction, chosen, plant_config, repository, run)
    return [period for period in after if period not in before]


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
        plant_id = uuid.UUID(str(row.plant_id))
        timezone = str(row.timezone)
        since = trial_before(previous, timezone, runtime.clock.now())
        later = since is not None and chosen is not None and chosen > previous  # type: ignore[operator]
        leaving = 0
        if since is not None and chosen is not None and later:
            parameters = {**scope, "earlier": since, "later": _start(chosen, timezone)}
            leaving = int((await transaction.execute(_LEAVING, parameters)).scalar() or 0)
        dropping = (chosen is None or later) and since is not None
        if dropping and not args.clear_started and not args.dry_run:
            what = (
                "quitarla devuelve el ensayo a las cifras"
                if chosen is None
                else f"retrasarla devuelve al ensayo {leaving} casos que ya cuentan"
            )
            raise AdminError(
                "already_counting",
                f"la zona ya cuenta desde esa fecha: {what}; si es lo que quieres, añade"
                " --clear-started",
                ExitCode.REJECTED,
            )
        place: dict[str, Any] = {**scope, "plant_id": plant_id}
        output: dict[str, object] = {
            "organization_id": str(args.organization),
            "plant_id": str(plant_id),
            "zone_id": str(args.zone),
            "zone_code": str(row.code),
            "previous": None if previous is None else previous.isoformat(),
            "counts_from": None if chosen is None else chosen.isoformat(),
            "changed": previous != chosen,
            "stop_counting": leaving,
            "will_seal": await _will_seal(
                transaction,
                runtime,
                ZoneRef(**place, counts_from=previous),
                ZoneRef(**place, counts_from=chosen),
            ),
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
    if output["will_seal"]:
        months = ", ".join(map(str, output["will_seal"]))  # type: ignore[call-overload]
        streams.stderr.write(
            f"Con este cambio, la próxima pasada del informe mensual sella: {months}."
            " Un informe sellado no se rehace.\n"
        )
    if output["stop_counting"]:
        streams.stderr.write(
            f"Con este cambio, {output['stop_counting']} casos que ya cuentan vuelven al ensayo:"
            " dejan Pendientes, los avisos y las cifras.\n"
        )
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
