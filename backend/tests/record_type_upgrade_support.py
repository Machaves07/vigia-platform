"""La tabla ``ledger.record_type`` que dejaba vigia-platform ``f64df12`` (contrato v1.1.0; VIG-457).

``tests/fixtures/record_types/ledger_record_type_f64df12.json`` son las 58 filas que persiste el
arranque de ``f64df12`` (``record_type_registry(registered_units()).latest()`` →
``CompiledType.to_persisted()``, generadas desde ese commit): solo esquemas, rutas y nombres de
eventos, ningún dato. Es la base de las pruebas de actualización: el código actual tiene que
arrancar sobre ella sin ``RegistryStartupError`` (BR-NUC-52).

``UPGRADED_TYPES`` es el oráculo, escrito a mano: los tipos cuyo esquema cambió de ``f64df12`` a
``main`` (contratos v1.4.0 y v1.5.0, vigia-platform#316 y #317, y v1.6.0, TASK-593) y la versión
que los escribe ahora.

``ledger_record_type_18981b6.json`` es la misma tabla con vigia-platform ``18981b6`` (contrato
v1.5.0), la que dejó la plataforma de integración antes de adoptar v1.6.0; ``V1_6_UPGRADED_TYPES``
es su oráculo: los tres tipos cuyo esquema amplía v1.6.0 (TASK-593; ``catalog_version_published``
llega a la 4 con ``process_context`` en ``changed_fields``, TASK-594).

``catalog_version_published_v3_f5b8d59.json`` es la fila de la versión 3 que persistía
vigia-platform ``f5b8d59`` (TASK-593, contrato v1.6.0) antes de que TASK-594 subiera el tipo a la 4.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from vigia_platform.ledger.registry import PersistedRecordType

__all__ = [
    "F64DF12_COMMIT",
    "F64DF12_FIXTURE",
    "LATER_UPGRADED_TYPES",
    "NEW_TYPES",
    "UPGRADED_TYPES",
    "V1_5_COMMIT",
    "V1_5_FIXTURE",
    "V1_6_UPGRADED_TYPES",
    "f64df12_document",
    "f64df12_rows",
    "persisted_row",
    "v1_5_document",
    "v1_5_rows",
]

F64DF12_FIXTURE: Final = (
    Path(__file__).parent / "fixtures" / "record_types" / "ledger_record_type_f64df12.json"
)
F64DF12_COMMIT: Final = "f64df12ad91deb1e6457fa5d4db4afe15290a99c"

UPGRADED_TYPES: Final = {
    "catalog_version_published": 5,
    "ingest_rejected": 2,
    "finding_received": 2,
    "detection_for_review_received": 2,
}
"""Tipo → versión que lo escribe ahora; en ``f64df12`` los cuatro estaban en la 1."""

NEW_TYPES: Final = {
    "area_created": 1,
    "area_renamed": 1,
    "area_retired": 1,
    "zone_area_assigned": 1,
    "plant_renamed": 1,
    "zone_renamed": 1,
    "plant_shift_schedule_set": 1,
    "standard_treatment_set": 1,
    "controlled_risk_classification": 1,
    "interim_control_recorded": 1,
    "usage_approved_without_agreement": 1,
}
"""Tipo → versión de los tipos que **no existían** ni en ``f64df12`` ni en ``18981b6``: nacen en
su versión 1 al sincronizar (el nivel área y el cambio de nombre de TASK-620; el tratamiento por
estándar y «Riesgo controlado» de TASK-619; el horario de turnos de TASK-618; el control temporal y
el uso aprobado sin acuerdo de A-143 y A-144). No son subidas de versión: no van en
``UPGRADED_TYPES`` ni en ``V1_6_UPGRADED_TYPES``, y ninguna fila persistida cambia por ellos."""

LATER_UPGRADED_TYPES: Final = {
    "audit_partition_archived": 4,
    "late_segment_attached": 2,
    "monthly_package_produced": 2,
    "walk_test_result": 3,
}
"""Tipo → versión de las subidas **posteriores** a v1.6.0, que valen sobre las dos tablas
(``f64df12`` y ``18981b6`` tenían los dos tipos en la 3 y en la 1): ``audit_partition_archived``
v4 admite las particiones de las tres tablas del minuto (TASK-617, gob_0049) y
``late_segment_attached`` v2, ``controlled_risk`` en ``episode_state_at_arrival`` (TASK-619,
laz_0050; su versión 1 sigue con la lista congelada). ``walk_test_result`` v3 (estaba en la 2)
dice con qué se verificó el difuminado y el origen de las repeticiones (A-133).
``monthly_package_produced`` v2 añade lo que seguía abierto al cierre del mes (A-143). Solo
amplían; van aparte de ``UPGRADED_TYPES`` y ``V1_6_UPGRADED_TYPES``, que fijan además los modelos
congelados de su subida."""

V1_5_FIXTURE: Final = F64DF12_FIXTURE.with_name("ledger_record_type_18981b6.json")
V1_5_COMMIT: Final = "18981b64c94cb68a3b03d66b11babe9f8db0e808"

V1_6_UPGRADED_TYPES: Final = {
    "catalog_version_published": 5,
    "finding_received": 2,
    "detection_for_review_received": 2,
}
"""Tipo → versión que lo escribe con v1.6.0; con ``18981b6`` estaban en la 2, la 1 y la 1."""


def f64df12_document() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(F64DF12_FIXTURE.read_text(encoding="utf-8"))
    return document


def persisted_row(row: dict[str, Any]) -> PersistedRecordType:
    return PersistedRecordType(
        record_type=row["record_type"],
        writer_unit=row["writer_unit"],
        chain_level=row["chain_level"],
        schema_version=row["schema_version"],
        content_schema=row["content_schema"],
        source_key_path=row["source_key_path"],
        free_text_paths=tuple(row["free_text_paths"]),
        evidence_paths=tuple(row["evidence_paths"]),
        label_rule=None if row["label_rule"] is None else dict(row["label_rule"]),
        outbox_events=tuple(row["outbox_events"]),
        chain_follows_scope=row["chain_follows_scope"],
    )


def f64df12_rows() -> dict[str, PersistedRecordType]:
    """Las filas de la tabla, por tipo."""
    return {row["record_type"]: persisted_row(row) for row in f64df12_document()["rows"]}


def v1_5_document() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(V1_5_FIXTURE.read_text(encoding="utf-8"))
    return document


def v1_5_rows() -> dict[str, PersistedRecordType]:
    """Las filas de la tabla de ``18981b6`` (contrato v1.5.0), por tipo."""
    return {row["record_type"]: persisted_row(row) for row in v1_5_document()["rows"]}
