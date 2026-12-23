"""``vigia-admin recompute-exposure``: el indicador de exposición guardado, con la regla vigente
(A-153; BR-LAZ-118; ``ExposureService.recompute``).

Un mes **en curso** se recalcula solo cuando cambia la regla (``_FORMULA`` entra en la huella), pero
un mes **terminado** queda materializado y se sirve tal cual: esta orden es la forma de pasarlo a
la regla nueva. Recalcula los meses guardados de la zona (o solo ``--period AAAA-MM``) leyendo la
historia entera, como el cálculo normal, y guarda el resultado: el mes terminado vuelve a quedar
materializado.

- **Un informe sellado manda** (BR-LAZ-102: no se rehace): un mes con informe mensual sellado o
  generándose (``sealed`` o ``generating``) no se recalcula y se dice; su cifra ya está, o va a
  estar, en el informe. La misma comprobación va **en la sentencia que guarda**
  (``ExposureRepository.save`` con ``unless_reported``): si el informe empieza entre la lectura y
  el guardado, el mes sale ``report_locked`` y su fila no cambia.
- Un mes que hoy no es calculable (sin señal dura o sin catálogo) sale ``not_computable``: no se
  guarda nada.
- Antes de confirmar dice, mes a mes, lo que había y lo que quedaría; con ``--dry-run`` solo eso.
- Su rastro es la entrada ``exposure_recomputed`` en la auditoría de la proveedora, con el
  operador, la zona y los meses que se van a escribir (y solo esos se recalculan otra vez),
  **antes** de escribir (como ``zone_counts_from_changed``): si la
  auditoría falla, no se recalcula nada.
- No escribe el expediente: el indicador es una proyección (``accreditation.exposure_indicator``)
  y su fila se sobrescribe con ``INSERT … ON CONFLICT DO UPDATE``; repetir la orden deja lo mismo.

Los datos del cliente se leen con el contexto de iteración de U-04, como la reconstrucción a demanda
y la tarea del informe mensual.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.accreditation.exposure.indicator import ExposureIndicator
from vigia_platform.accreditation.exposure.service import (
    ExposureInputMissing,
    ExposureMonthReported,
    ExposurePeriodInvalid,
    ExposureService,
)
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    AdminRuntime,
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
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.loop.domain.enums import ExposureStatus
from vigia_platform.shared.context import ActorUnit

__all__ = ["COMMAND", "add_parser", "run"]

COMMAND: Final = "recompute-exposure"

_MONTH: Final = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_ZONE: Final = text(
    "SELECT z.code FROM identity.zone AS z"
    " WHERE z.organization_id = :organization_id AND z.zone_id = :zone_id"
)
_STORED: Final = text(
    "SELECT to_char(period, 'YYYY-MM') AS period FROM accreditation.exposure_indicator"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id ORDER BY period"
)
_REPORTED: Final = text(
    "SELECT to_char(period, 'YYYY-MM') AS period, state FROM accreditation.monthly_package"
    " WHERE organization_id = :organization_id AND zone_id = :zone_id"
    " AND state IN ('generating', 'sealed')"
)
"""Los meses cuyo informe mensual se está generando o ya está sellado: no se recalculan."""


@dataclass(frozen=True)
class _RecomputeTask:
    """Descriptor a demanda para el constructor de contexto existente; sin horario."""

    task_name: str = "exposure_recompute"
    unit: ActorUnit = ActorUnit.U04


def _period_argument(value: str) -> str:
    if _MONTH.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("debe ser un mes AAAA-MM")
    return value


def add_parser(commands: Any) -> None:
    """Registra ``recompute-exposure`` en el analizador de ``vigia-admin``."""
    parser = commands.add_parser(
        COMMAND,
        help="recalcula con la regla vigente el indicador de exposición guardado de una zona",
        description=(
            "Recalcula los meses guardados del indicador de exposición de la zona (o solo\n"
            "--period) con la regla vigente y los guarda; un mes terminado vuelve a quedar\n"
            "materializado. Un mes con informe mensual sellado o generándose no se toca."
        ),
    )
    parser.add_argument("--organization", required=True, type=_uuid_argument, metavar="UUID")
    parser.add_argument("--zone", required=True, type=_uuid_argument, metavar="UUID")
    parser.add_argument(
        "--period",
        type=_period_argument,
        metavar="AAAA-MM",
        help="solo ese mes (por defecto, todos los meses guardados de la zona)",
    )
    _add_operator(parser)
    _add_common(parser, confirm=True)


def _service(runtime: AdminRuntime) -> ExposureService:
    """El mismo ``ExposureService`` que la tarea del informe mensual, sobre la base de la orden."""
    database: Any = runtime.database
    audit: Any = runtime.audit
    authorizer: Any = runtime.authorizer
    ports = catalog_query_ports(database)
    return ExposureService(
        database=database,
        authorizer=authorizer,
        catalog=ports.catalog,
        gates=ports.gates,
        coverage=CoverageService(database=database, audit=audit, clock=runtime.clock),
        settings=PostgresLoopConfigurationRepository(database),
        clock=runtime.clock,
    )


def _decimal(value: float | None, places: int) -> str | None:
    """La salida de ``vigia-admin`` no lleva números con decimales: van como texto fijo."""
    return None if value is None else f"{value:.{places}f}"


def _figures(indicator: ExposureIndicator | None) -> dict[str, object] | None:
    if indicator is None:
        return None
    return {
        "status": indicator.status.value,
        "confirmed_minutes": _decimal(indicator.confirmed_minutes, 3),
        "pending_classification_minutes": _decimal(indicator.pending_classification_minutes, 3),
        "observable_coverage_percent": _decimal(indicator.observable_coverage_percent, 2),
    }


async def _recompute(
    args: argparse.Namespace,
    runtime: AdminRuntime,
    service: ExposureService,
    *,
    write: bool,
    only: Sequence[str] | None = None,
) -> dict[str, object]:
    """Cada mes de la zona con lo que había y lo que queda (con ``write``, guardado). Con
    ``only``, solo esos meses (los auditados)."""
    scope = {"organization_id": args.organization, "zone_id": args.zone}
    context = runtime.contexts.context_for_organization(_RecomputeTask(), args.organization)
    async with runtime.database.transaction(context) as transaction:
        zone = (await transaction.execute(_ZONE, scope)).first()
        if zone is None:
            raise ResourceNotFound()
        stored = [str(row.period) for row in (await transaction.execute(_STORED, scope)).all()]
        reported = {
            str(row.period): str(row.state)
            for row in (await transaction.execute(_REPORTED, scope)).all()
        }
    if only is not None:
        periods = list(only)
    else:
        periods = [args.period] if args.period is not None else stored
    months: list[dict[str, object]] = []
    for period in periods:
        if period in reported:
            months.append({"period": period, "result": reported[period]})
            continue
        try:
            outcome = await service.recompute(context, args.zone, period, write=write)
        except ExposurePeriodInvalid:
            months.append({"period": period, "result": "invalid_period"})
            continue
        except ExposureMonthReported:
            months.append({"period": period, "result": "report_locked"})
            continue
        except ExposureInputMissing as missing:
            months.append(
                {
                    "period": period,
                    "result": "input_missing",
                    "detail_code": str(missing.detail_code.value),
                }
            )
            continue
        if outcome.after.status is ExposureStatus.NOT_COMPUTABLE:
            result = "not_computable"
        else:
            result = "recomputed" if write else "would_recompute"
        months.append(
            {
                "period": period,
                "result": result,
                "before": _figures(outcome.before),
                "after": _figures(outcome.after),
            }
        )
    return {
        "organization_id": str(args.organization),
        "zone_id": str(args.zone),
        "zone_code": str(zone.code),
        "months": months,
    }


async def run(
    args: argparse.Namespace, config: AdminConfig, runtime: AdminRuntime, streams: Streams
) -> None:
    _require_provider(config)
    operator = await _operator_context(args, runtime)
    service = _service(runtime)
    output = await _recompute(args, runtime, service, write=False)
    months: list[dict[str, Any]] = output["months"]  # type: ignore[assignment]
    due = [month["period"] for month in months if month["result"] == "would_recompute"]
    if not args.dry_run and due:
        _confirm(
            args,
            streams,
            str(output["zone_code"]),
            f"recalcular con la regla vigente el indicador de exposición de la zona"
            f" {output['zone_code']} en {', '.join(due)}",
        )
        await runtime.audit.append(
            operator,
            AuditOperation.EXPOSURE_RECOMPUTED,
            resource=ResourceRef("zone", args.zone),
            filters={
                "organization_id": str(args.organization),
                "zone_id": str(args.zone),
                "periods": due,
            },
        )
        written = await _recompute(args, runtime, service, write=True, only=due)
        done: dict[str, Any] = {
            month["period"]: month
            for month in written["months"]  # type: ignore[attr-defined]
        }
        output["months"] = [done.get(month["period"], month) for month in months]
    _emit(streams, {"command": COMMAND, "dry_run": args.dry_run, **output})
