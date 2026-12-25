"""``vigia-admin backfill-episode-time-in-zone``: el relleno de ``loop.episode_time_in_zone`` para
lo ya guardado (A-154, E4).

El trabajador (``time_in_zone_worker``) rehace en cada pasada lo que cambió y lo que aún no se
asentó, pero no recorre lo antiguo de una vez. Esta orden recorre **todos los meses** de cada zona
de la organización (o solo ``--zone``), desde su alta hasta hoy, con el **mismo cálculo** que el
trabajador y que el indicador mensual, y escribe lo que falta o cambió.

- **Idempotente.** Correrla dos veces deja la tabla igual: la segunda dice 0 insertadas y 0
  reescritas. Una fila solo se reescribe si alguna cifra cambia, y un cálculo más viejo nunca pisa
  uno más reciente del trabajador (``EpisodeTimeInZoneStore.save``).
- **En seco** con ``--dry-run``: dice, zona a zona, cuántas filas insertaría, reescribiría o
  dejaría igual, sin escribir la tabla ni su entrada de auditoría. La lectura de la cobertura de
  cada mes sí deja su ``coverage_read``, como el cálculo normal.
- Antes de escribir dice lo que va a hacer y pide confirmación (``--yes`` en una tarea sin
  consola). Su rastro es la entrada ``episode_time_in_zone_backfilled`` en la auditoría de la
  proveedora, con el operador y las zonas, **antes** de escribir: si la auditoría falla, no se
  escribe nada.
- No escribe el expediente, ni la proyección del lazo, ni el indicador mensual, ni los paquetes
  sellados: solo la tabla derivada, que se puede recalcular entera.
- Si un mes de una zona no se puede leer (cobertura o compuerta), esa zona se informa con
  ``missing`` y no se escribe; las demás sí.

Los datos del cliente se leen con el contexto de iteración de U-04, como ``recompute-exposure``.
"""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text

from vigia_platform.accreditation.exposure.service import ExposureService
from vigia_platform.accreditation.exposure.time_in_zone_worker import (
    EpisodeTimeInZoneWorker,
    ZoneFill,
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
from vigia_platform.loop.calendar import period_of
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository
from vigia_platform.shared.context import ActorUnit

__all__ = ["COMMAND", "add_parser", "months_since", "run"]

COMMAND: Final = "backfill-episode-time-in-zone"

_ZONES: Final = text(
    "SELECT z.zone_id, z.plant_id, z.code, z.created_at, p.timezone FROM identity.zone AS z"
    " JOIN identity.plant AS p ON p.organization_id = z.organization_id"
    " AND p.plant_id = z.plant_id"
    " WHERE z.organization_id = :organization_id"
    " AND (CAST(:zone_id AS uuid) IS NULL OR z.zone_id = CAST(:zone_id AS uuid))"
    " ORDER BY p.code, z.code, z.zone_id"
)


@dataclass(frozen=True)
class _BackfillTask:
    """Descriptor a demanda para el constructor de contexto existente; sin horario."""

    task_name: str = "episode_time_in_zone_backfill"
    unit: ActorUnit = ActorUnit.U04


@dataclass(frozen=True, slots=True)
class _Zone:
    zone_id: uuid.UUID
    plant_id: uuid.UUID
    code: str
    created_at: datetime
    timezone: str


def months_since(created_at: datetime, now: datetime, timezone: str) -> tuple[str, ...]:
    """Los meses ``AAAA-MM`` de la planta desde el del alta hasta el de ``now``, los dos
    incluidos."""
    first, last = period_of(created_at, timezone), period_of(now, timezone)
    year, month = map(int, first.split("-"))
    names: list[str] = []
    while (name := f"{year:04d}-{month:02d}") <= last:
        names.append(name)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return tuple(names)


def add_parser(commands: Any) -> None:
    """Registra ``backfill-episode-time-in-zone`` en el analizador de ``vigia-admin``."""
    parser = commands.add_parser(
        COMMAND,
        help="rellena el tiempo en zona guardado de cada episodio (A-154), idempotente",
        description=(
            "Calcula, con la regla vigente y el mismo cálculo que el indicador mensual, el\n"
            "tiempo en zona y lo que aporta cada episodio de las zonas de la organización (o\n"
            "solo --zone), desde su alta, y guarda lo que falta o cambió. Repetirla no cambia\n"
            "nada. Con --dry-run solo dice lo que haría."
        ),
    )
    parser.add_argument("--organization", required=True, type=_uuid_argument, metavar="UUID")
    parser.add_argument(
        "--zone",
        type=_uuid_argument,
        metavar="UUID",
        help="solo esa zona (por defecto, todas las de la organización)",
    )
    _add_operator(parser)
    _add_common(parser, confirm=True)


def _worker(runtime: AdminRuntime) -> EpisodeTimeInZoneWorker:
    """El mismo trabajador que la tarea periódica, con el mismo ``ExposureService`` que
    ``recompute-exposure``, sobre la base de la orden."""
    database: Any = runtime.database
    audit: Any = runtime.audit
    authorizer: Any = runtime.authorizer
    ports = catalog_query_ports(database)
    exposure = ExposureService(
        database=database,
        authorizer=authorizer,
        catalog=ports.catalog,
        gates=ports.gates,
        coverage=CoverageService(database=database, audit=audit, clock=runtime.clock),
        settings=PostgresLoopConfigurationRepository(database),
        clock=runtime.clock,
    )
    return EpisodeTimeInZoneWorker(database=database, exposure=exposure, clock=runtime.clock)


def _figures(fill: ZoneFill, zone: _Zone) -> dict[str, object]:
    return {
        "zone_id": str(zone.zone_id),
        "zone_code": zone.code,
        "months": list(fill.months),
        "episodes": fill.episodes,
        "inserted": fill.inserted,
        "updated": fill.updated,
        "unchanged": fill.unchanged,
        "missing": [{"period": period, "detail_code": code} for period, code in fill.missing],
    }


async def _fill(
    args: argparse.Namespace,
    runtime: AdminRuntime,
    worker: EpisodeTimeInZoneWorker,
    *,
    write: bool,
    only: Sequence[uuid.UUID] | None = None,
) -> list[tuple[_Zone, ZoneFill]]:
    context = runtime.contexts.context_for_organization(_BackfillTask(), args.organization)
    async with runtime.database.transaction(context) as transaction:
        rows = (
            await transaction.execute(
                _ZONES, {"organization_id": args.organization, "zone_id": args.zone}
            )
        ).all()
    zones = [
        _Zone(
            uuid.UUID(str(row.zone_id)),
            uuid.UUID(str(row.plant_id)),
            str(row.code),
            row.created_at,
            str(row.timezone),
        )
        for row in rows
    ]
    if not zones:
        raise ResourceNotFound()
    now = runtime.clock.now()
    done: list[tuple[_Zone, ZoneFill]] = []
    for zone in zones:
        if only is not None and zone.zone_id not in only:
            continue
        fill = await worker.fill(
            context,
            zone_id=zone.zone_id,
            plant_id=zone.plant_id,
            timezone=zone.timezone,
            months=months_since(zone.created_at, now, zone.timezone),
            write=write,
        )
        done.append((zone, fill))
    return done


async def run(
    args: argparse.Namespace, config: AdminConfig, runtime: AdminRuntime, streams: Streams
) -> None:
    _require_provider(config)
    operator = await _operator_context(args, runtime)
    worker = _worker(runtime)
    planned = await _fill(args, runtime, worker, write=False)
    due = [zone for zone, fill in planned if (fill.inserted or fill.updated) and not fill.missing]
    result = planned
    if not args.dry_run and due:
        codes = ", ".join(zone.code for zone in due)
        _confirm(
            args,
            streams,
            "rellenar",
            f"guardar el tiempo en zona de los episodios de {len(due)} zona(s) ({codes})",
        )
        await runtime.audit.append(
            operator,
            AuditOperation.EPISODE_TIME_IN_ZONE_BACKFILLED,
            resource=ResourceRef("zone", args.zone)
            if args.zone is not None
            else ResourceRef("organization", args.organization),
            filters={
                "organization_id": str(args.organization),
                "zone_id": None if args.zone is None else str(args.zone),
                "zones": [str(zone.zone_id) for zone in due],
            },
        )
        written = {
            zone.zone_id: fill
            for zone, fill in await _fill(
                args, runtime, worker, write=True, only=[zone.zone_id for zone in due]
            )
        }
        result = [(zone, written.get(zone.zone_id, fill)) for zone, fill in planned]
    _emit(
        streams,
        {
            "command": COMMAND,
            "dry_run": args.dry_run,
            "organization_id": str(args.organization),
            "zones": [_figures(fill, zone) for zone, fill in result],
        },
    )
