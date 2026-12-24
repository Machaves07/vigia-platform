"""``vigia-admin check-exposure-coherence``: ¿cuadra la exposición en toda la plataforma?
(A-154, E3; R-EXP-14).

``--from AAAA-MM-DD --to AAAA-MM-DD [--organization UUID] [--zone UUID] [--json]``. Por cada zona
(la pedida, las de la organización o las de todas las organizaciones activas) y cada día local
**cerrado** del rango, compara en milisegundos exactos la cifra de referencia (la serie única de
E2) con lo que la plataforma calcula o guarda hoy como exposición (``coherence.checks``).

- **Solo lee**: transacciones ``READ ONLY``, sin auditoría ni escrituras, con un único reloj
  (``coherence.reader``). Por eso no pide ``--operator`` (``platform_operator``): no cambia nada y
  no deja rastro, como una lectura de diagnóstico. Lee con el contexto de iteración de U-04 de cada
  organización, el mismo que ``recompute-exposure`` y la tarea del informe mensual.
- **Salida**: en español legible o, con ``--json``, un objeto JSON estable de una línea. Por cada
  discrepancia: zona, día (o mes), comprobación, vista, cifra esperada, cifra encontrada y
  diferencia en ms. Solo identificadores técnicos: nada de personas.
- **Códigos de salida**: 0 si todo cuadra; 1 si algo no cuadra (un fallo de producto); 2 si falta
  un insumo (zona sin datos, cobertura o compuerta no disponibles, ningún día cerrado) o el uso es
  incorrecto. Si hay discrepancias y además falta un insumo, sale 1. Un mes con su paquete mensual
  sellado se informa y no hace fallar la orden (BR-LAZ-102).
"""

from __future__ import annotations

import argparse
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, Final

from vigia_platform.accreditation.coherence.checks import (
    CHECK_NAMES,
    PENDING_NOTES,
    Check,
    Finding,
    ZoneResult,
)
from vigia_platform.accreditation.coherence.reader import (
    MAX_DAYS,
    CoherenceReport,
    check_coherence,
)
from vigia_platform.accreditation.exposure.service import EXPOSURE_FORMULA
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    AdminError,
    AdminRuntime,
    ExitCode,
    Streams,
    _emit,
    _require_provider,
    _uuid_argument,
)

__all__ = ["COMMAND", "add_parser", "render_text", "report_json", "run"]

COMMAND: Final = "check-exposure-coherence"

_DAY: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_RESULT: Final = {0: "coherent", 1: "incoherent", 2: "input_missing"}


def _day_argument(value: str) -> date:
    if _DAY.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("debe ser un día AAAA-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("no es una fecha válida") from None


def add_parser(commands: Any) -> None:
    """Registra ``check-exposure-coherence`` en el analizador de ``vigia-admin``."""
    parser = commands.add_parser(
        COMMAND,
        help="comprueba, solo leyendo, que la exposición cuadra en todas las vistas (A-154)",
        description=(
            "Compara en milisegundos exactos, por zona y día local cerrado, la exposición de\n"
            "referencia (la serie única) con lo que la plataforma calcula o guarda hoy. Solo\n"
            "lee: no escribe ni audita nada. Sale con 0 si todo cuadra, 1 si algo no cuadra y\n"
            "2 si falta un insumo."
        ),
    )
    parser.add_argument("--from", dest="first_day", required=True, type=_day_argument,
                        metavar="AAAA-MM-DD", help="primer día local")  # fmt: skip
    parser.add_argument("--to", dest="last_day", required=True, type=_day_argument,
                        metavar="AAAA-MM-DD", help="último día local (incluido)")  # fmt: skip
    parser.add_argument("--organization", type=_uuid_argument, metavar="UUID",
                        help="solo esa organización (por defecto, todas las activas)")  # fmt: skip
    parser.add_argument("--zone", type=_uuid_argument, metavar="UUID",
                        help="solo esa zona (pide --organization)")  # fmt: skip
    parser.add_argument("--json", action="store_true",
                        help="salida JSON estable en una línea")  # fmt: skip


def _check_rows(report: CoherenceReport) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for check in Check:
        compared = mismatches = sealed = 0
        closes: set[str] = set()
        for _, zone in report.zones:
            tally = zone.tallies[check]
            compared += tally.compared
            mismatches += tally.mismatches
            sealed += tally.sealed
            closes.update(
                f.closes_in
                for f in zone.findings
                if f.check is check and not f.sealed and f.closes_in is not None
            )
        if mismatches:
            status = "mismatch"
        elif compared:
            status = "ok"
        else:
            status = "not_applicable"
        rows.append(
            {
                "check": check.value,
                "name": CHECK_NAMES[check],
                "status": status,
                "compared": compared,
                "mismatches": mismatches,
                "sealed": sealed,
                "closes_in": sorted(closes),
                "pending": PENDING_NOTES.get(check),
            }
        )
    return rows


def _finding(organization_id: uuid.UUID, finding: Finding) -> dict[str, object]:
    return {
        "organization_id": str(organization_id),
        "zone_id": str(finding.zone_id),
        "day": None if finding.day is None else finding.day.isoformat(),
        "period": finding.period,
        "check": finding.check.value,
        "view": finding.view.value,
        "part": finding.part,
        "unit": finding.unit.value,
        "expected": finding.expected,
        "found": finding.found,
        "difference_ms": finding.difference_ms,
        "closes_in": finding.closes_in,
    }


def _zone(organization_id: uuid.UUID, zone: ZoneResult) -> dict[str, object]:
    return {
        "organization_id": str(organization_id),
        "zone_id": str(zone.zone_id),
        "single_occupancy": zone.single_occupancy,
        "days": [
            {
                "day": day.day.isoformat(),
                "computable": day.computable,
                "reference": None
                if not day.computable
                else {
                    "confirmed_ms": day.confirmed_ms,
                    "pending_ms": day.pending_ms,
                    "controlled_ms": day.controlled_ms,
                },
                "seen_running_ms": day.seen_running_ms,
                "not_counted": {
                    "controlled_ms": day.controlled_ms,
                    "false_alarm_in_zone_ms": day.false_alarm_in_zone_ms,
                    "authorized_in_zone_ms": day.authorized_in_zone_ms,
                    "not_counted_family_in_zone_ms": day.not_counted_family_in_zone_ms,
                },
            }
            for day in zone.days
        ],
    }


def report_json(report: CoherenceReport) -> dict[str, object]:
    """La salida de ``--json``: claves fijas, cifras en ms enteros, sin decimales."""
    code = report.exit_code
    findings = [(org, f) for org, zone in report.zones for f in zone.findings]
    return {
        "command": COMMAND,
        "rule": EXPOSURE_FORMULA,
        "clock": report.now.isoformat(timespec="milliseconds"),
        "from": report.first_day.isoformat(),
        "to": report.last_day.isoformat(),
        "result": _RESULT[code],
        "exit_code": code,
        "checks": _check_rows(report),
        "zones": [_zone(org, zone) for org, zone in report.zones],
        "discrepancies": [_finding(org, f) for org, f in findings if not f.sealed],
        "sealed": [_finding(org, f) for org, f in findings if f.sealed],
        "packages": [
            {"zone_id": str(zone_id), "period": period, "state": state}
            for zone_id, period, state in report.packages
        ],
        "missing_inputs": [
            {
                "organization_id": None if m.organization_id is None else str(m.organization_id),
                "zone_id": None if m.zone_id is None else str(m.zone_id),
                "period": m.period,
                "detail_code": m.detail_code,
            }
            for m in report.missing
        ],
    }


_STATUS_ES: Final = {"ok": "cuadra", "mismatch": "NO CUADRA", "not_applicable": "no aplica"}
_RESULT_ES: Final = {0: "todo cuadra", 1: "algo NO CUADRA", 2: "falta un insumo"}


def _figure(value: object, unit: str) -> str:
    if value is None:
        return "—"
    return f"{value} ms" if unit == "ms" and isinstance(value, int) else str(value)


def _line(item: Mapping[str, object]) -> str:
    where = item["day"] if item["day"] is not None else item["period"]
    unit = str(item["unit"])
    text = (
        f"  zona {item['zone_id']} · {where} · {item['check']} · {item['view']} · {item['part']}:"
        f" esperado {_figure(item['expected'], unit)}, encontrado {_figure(item['found'], unit)}"
    )
    if item["difference_ms"] is not None:
        text += f", diferencia {item['difference_ms']:+d} ms"
    if item["closes_in"] is not None:
        text += f" (lo cierra {item['closes_in']})"
    return text


def render_text(output: Mapping[str, Any]) -> str:
    """La misma salida, legible y en español."""
    code = int(output["exit_code"])
    lines = [
        f"Comprobador de exposición (A-154, regla {output['rule']}): del {output['from']} al"
        f" {output['to']}, reloj {output['clock']}.",
        f"Resultado: {_RESULT_ES[code]} (código {code}).",
        "",
        "Comprobaciones:",
    ]
    for row in output["checks"]:
        text = (
            f"  {row['check']:<4}{row['name']}: {_STATUS_ES[row['status']]}"
            f" ({row['mismatches']} de {row['compared']} no cuadran"
        )
        if row["sealed"]:
            text += f"; {row['sealed']} de meses sellados, solo informadas"
        text += ")"
        if row["closes_in"]:
            text += f"; lo cierra {', '.join(row['closes_in'])}"
        lines.append(text)
        if row["pending"]:
            lines.append(f"        {row['pending']}")
    sections: Sequence[tuple[str, str]] = (
        ("discrepancies", "Discrepancias"),
        ("sealed", "Meses sellados (se informan, no hacen fallar la orden)"),
    )
    for key, title in sections:
        if output[key]:
            lines += ["", f"{title}:", *(_line(item) for item in output[key])]
    if output["packages"]:
        lines += ["", "Paquetes mensuales de los meses leídos:"]
        lines += [
            f"  zona {item['zone_id']} · {item['period']} · {item['state']}"
            for item in output["packages"]
        ]
    if output["missing_inputs"]:
        lines += ["", "Insumos que faltan:"]
        lines += [
            f"  zona {item['zone_id'] or '—'} · {item['period'] or '—'} · {item['detail_code']}"
            for item in output["missing_inputs"]
        ]
    lines += ["", "Visto con la máquina en marcha (A-139), aparte de la exposición, por día:"]
    for zone in output["zones"]:
        for day in zone["days"]:
            lines.append(
                f"  zona {zone['zone_id']} · {day['day']} · visto en marcha"
                f" {day['seen_running_ms']} ms"
            )
    return "\n".join(lines) + "\n"


async def run(
    args: argparse.Namespace, config: AdminConfig, runtime: AdminRuntime, streams: Streams
) -> None:
    _require_provider(config)
    first_day, last_day = args.first_day, args.last_day
    if last_day < first_day:
        raise AdminError("invalid_request", "--to no puede ser anterior a --from", ExitCode.USAGE)
    if (last_day - first_day).days + 1 > MAX_DAYS:
        raise AdminError("invalid_request", f"{MAX_DAYS} días como mucho", ExitCode.USAGE)
    if args.zone is not None and args.organization is None:
        raise AdminError("invalid_request", "--zone pide --organization", ExitCode.USAGE)
    report = await check_coherence(
        database=runtime.database,  # type: ignore[arg-type]
        authorizer=runtime.authorizer,  # type: ignore[arg-type]
        contexts=runtime.contexts,
        clock=runtime.clock,
        first_day=first_day,
        last_day=last_day,
        organization_id=args.organization,
        zone_id=args.zone,
    )
    output = report_json(report)
    if args.json:
        _emit(streams, output)
    else:
        streams.stdout.write(render_text(output))
        streams.stdout.flush()
    code = report.exit_code
    if code == 1:
        raise AdminError(
            "exposure_incoherent",
            "la exposición no cuadra en alguna vista: ver las discrepancias",
            ExitCode.FAILURE,
        )
    if code == 2:
        raise AdminError(
            "exposure_input_missing", "falta un insumo para comprobar la exposición", ExitCode.USAGE
        )
