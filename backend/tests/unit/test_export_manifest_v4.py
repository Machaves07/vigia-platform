"""Manifiesto 4 (entrega 7, 7D): qué respalda el uso de cada zona y qué abierto tiene un control.

- **Uso** (A-144): cada intervalo aprobado dice si hay acuerdo, si se aprobó sin acuerdo (con quién,
  cuándo y por qué) o si no consta. Lo que no consta nunca se lee como aprobado por alguien.
- **Control temporal** (A-143): cuenta el de la acción vigente de un hallazgo abierto o vencido; el
  control no lo cierra ni lo saca de los vencidos.
- El verificador que viaja en el paquete lo acepta y rechaza un manifiesto **firmado con la clave
  activa** que diga otra cosa.

Solo datos generados.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pytest

from tests.export_contents_support import Composed, compose_world
from tests.properties.laz.strategies.export import (
    BASE,
    DAY,
    ExportWorld,
    _Builder,
    job_world,
    world_context,
)
from tests.properties.laz.strategies.projection import _Ids, stamp
from tests.verifier_bundle_support import (
    ACTIVE_KEY,
    compose_to_directory,
    private_key,
    rewrite_volume,
    seal_world,
    volume_paths,
)
from vigia_platform.accreditation.export.composer_port import ExportJob
from vigia_platform.accreditation.export.volumes import MANIFEST_NAME, MANIFEST_SIGNATURE_NAME
from vigia_platform.accreditation.export_verifier import verify_export
from vigia_platform.accreditation.manifest.model import (
    INTERIM_CONTROL_NOTICE_ES,
    WITHOUT_AGREEMENT_NOTICE_ES,
)
from vigia_platform.accreditation.verifier_bundle import manifest_signature_payload
from vigia_platform.ledger.canonical import canonical_bytes_sync
from vigia_platform.loop.domain.enums import PackageForm
from vigia_platform.loop.projection.fold import ProjectionInput

ids = _Ids(uuid.UUID(int=0x7D))
ORGANIZATION: Final = ids.next()
PLANT: Final = ids.next()
ZONE: Final = ids.next()
ACTION: Final = ids.next()
OTHER_ACTION: Final = ids.next()
REASON: Final = "La planta decide empezar mientras se firma el acuerdo"

JOB: Final = ExportJob(
    export_id=ids.next(),
    organization_id=ORGANIZATION,
    plant_id=PLANT,
    zone_ids=(ZONE,),
    period_from=BASE,
    period_to=BASE + 5 * DAY,
    package_form=PackageForm.WITHOUT_CLIPS,
    requested_by={"user_id": str(uuid.UUID(int=0xB0)), "display_name": "P", "role_in_use": None},
    correlation_id=uuid.UUID(int=0xC2),
    attempt=1,
    generated_at=BASE + 8 * DAY,
    checkpoint_record_ids=(ids.next(),),
    context=world_context(ORGANIZATION),
)

Step = tuple[str, dict[str, Any]]


def _assign(action: uuid.UUID) -> Step:
    return "action_assigned", {
        "action_id": str(action),
        "action_type": "engineering",
        "assignee_user_id": str(uuid.UUID(int=99)),
        "due_at": stamp(BASE + 4 * DAY),
    }


def _control(action: uuid.UUID) -> Step:
    return "interim_control_recorded", {"action_id": str(action), "works_on_site": True}


OVERDUE: Final[Step] = (
    "action_overdue",
    {
        "action_id": str(ACTION),
        "days_overdue": 1,
        "declared_at": stamp(BASE + 4 * DAY),
        "escalation_level": "coordinator",
    },
)
CLOSURE: Final[Step] = (
    "closure",
    {
        "action_id": str(ACTION),
        "evidence_entry_ids": [str(uuid.UUID(int=0xE1))],
        "signer": {"professional_license": "LIC-0001"},
        "signed_at": stamp(BASE + 4 * DAY),
    },
)
REOPENING: Final[Step] = (
    "reopening",
    {"reason_text": "Motivo sintético de reapertura", "new_action_id": str(OTHER_ACTION)},
)


def world(*steps: Step, backing: str | None = None, single: bool = False) -> ExportWorld:
    """El mundo de ``JOB`` con un hallazgo confirmado, ``steps`` y el respaldo del uso."""
    base = job_world(JOB)
    (finding,) = [r for r in base.records if r.record_type == "finding_received"]
    subject = {
        "subject_kind": "finding",
        "subject_id": finding.document()["episode"]["episode_id"],
    }
    builder = _Builder(ids)

    def add(record_type: str, at: datetime, document: dict[str, Any], record: uuid.UUID) -> None:
        builder.add(
            ORGANIZATION,
            PLANT,
            ZONE,
            ProjectionInput(
                record_id=record,
                organization_id=ORGANIZATION,
                plant_id=PLANT,
                chain_sequence=0,
                record_type=record_type,
                received_at=at,
                document=document,
            ),
        )

    # ``job_world`` aprueba el uso mucho antes del periodo, con este identificador.
    usage = str(uuid.uuid5(ZONE, "usage0"))
    if backing == "agreement":
        users = [(role, str(uuid.uuid5(ZONE, role))) for role in ("plant_manager", "copasst")]
        add(
            "use_agreement_signed",
            BASE - 900 * DAY,
            {
                "agreement_id": usage,
                "zone_id": str(ZONE),
                "signatories": [{"role": role, "user_id": user} for role, user in users],
                "confirmations": [
                    {
                        "user_id": user,
                        "role_in_use": role,
                        "confirmed_at": stamp(BASE - 901 * DAY),
                        "origin": "in_app",
                    }
                    for role, user in users
                ],
            },
            ids.next(),
        )
    elif backing == "without_agreement":
        add(
            "usage_approved_without_agreement",
            BASE - 900 * DAY,
            {
                "approval_id": usage,
                "zone_id": str(ZONE),
                "reason_es": REASON,
                "commissioning_record_id": str(uuid.uuid5(ZONE, "acta")),
                "approved_by": str(uuid.UUID(int=0xA1)),
                "approved_at": stamp(BASE - 900 * DAY),
            },
            ids.next(),
        )
    add("finding_received", finding.received_at, finding.document(), finding.record_id)
    confirmed = {
        "outcome": "confirmed",
        "reason_category": "real_coexistence",
        "reinforced_reason": False,
        "classified_at": stamp(finding.received_at + timedelta(hours=1)),
    }
    sequence: tuple[Step, ...] = (("classification", confirmed), *steps) if steps else ()
    for index, (record_type, document) in enumerate(sequence, start=1):
        at = finding.received_at + timedelta(hours=index)
        add(record_type, at, {**subject, **document}, ids.next())
    records = builder.build(dict(base.markers), dict(base.blobs))
    return dataclasses.replace(
        base, records=records, occupancy={**base.occupancy, ZONE: (single, 60)}
    )


def _finding(composed: Composed) -> dict[str, Any]:
    (finding,) = composed.json(f"findings/zone-{ZONE}.json")["findings"]
    return dict(finding)


def _usage(manifest: dict[str, Any]) -> dict[str, Any]:
    (zone,) = manifest["zones"]
    (interval,) = [item for item in zone["gate_intervals"] if item["gate"] == "usage"]
    return dict(interval)


# --- uso ------------------------------------------------------------------------------------


def test_an_agreement_backs_the_usage_and_there_is_no_notice() -> None:
    manifest = compose_world(world(backing="agreement")).manifest
    assert _usage(manifest)["usage_basis"] == "agreement"
    assert manifest["zones"][0]["approvals_without_agreement"] == []
    assert "without_agreement_notice_es" not in manifest


def test_a_usage_without_agreement_says_who_when_and_why() -> None:
    manifest = compose_world(world(backing="without_agreement")).manifest
    interval = _usage(manifest)
    assert interval["usage_basis"] == "without_agreement"
    (approval,) = manifest["zones"][0]["approvals_without_agreement"]
    assert approval["approval_id"] == interval["record_id"]
    assert approval["reason_es"] == REASON
    assert approval["approved_by"] == str(uuid.UUID(int=0xA1))
    assert approval["approved_at"] == stamp(BASE - 900 * DAY)
    assert manifest["zones"][0]["agreements"] == []
    assert manifest["without_agreement_notice_es"] == WITHOUT_AGREEMENT_NOTICE_ES


def test_m_no_consta_a_usage_without_any_record_is_unrecorded_never_approved_by_someone() -> None:
    manifest = compose_world(world()).manifest
    assert _usage(manifest)["usage_basis"] == "unrecorded"
    assert manifest["zones"][0]["approvals_without_agreement"] == []
    assert manifest["without_agreement_notice_es"] == WITHOUT_AGREEMENT_NOTICE_ES


def test_only_the_usage_gate_has_a_basis() -> None:
    manifest = compose_world(world(backing="agreement")).manifest
    others = [i for i in manifest["zones"][0]["gate_intervals"] if i["gate"] != "usage"]
    assert others and all(item["usage_basis"] is None for item in others)


# --- control temporal -----------------------------------------------------------------------

CASES: Final = [
    # (pasos, estado, ¿cuenta el control?)
    ([_assign(ACTION)], "action_assigned", False),
    ([_assign(ACTION), _control(ACTION)], "action_assigned", True),
    # Vence igual: sigue entre los vencidos, con su control.
    ([_assign(ACTION), _control(ACTION), OVERDUE], "overdue", True),
    ([_assign(ACTION), _control(ACTION), CLOSURE], "closed", False),
    # Al reabrir hay una acción nueva: el control de la anterior no la cubre.
    ([_assign(ACTION), _control(ACTION), CLOSURE, REOPENING], "action_assigned", False),
    (
        [
            _assign(ACTION),
            _control(ACTION),
            CLOSURE,
            REOPENING,
            _assign(OTHER_ACTION),
            _control(OTHER_ACTION),
        ],
        "action_assigned",
        True,
    ),
]
CASE_IDS: Final = [
    "sin_control",
    "con_control",
    "vencida_con_control",
    "cerrada",
    "reabierta",
    "reabierta_con_control_nuevo",
]


@pytest.mark.parametrize("single", [False, True], ids=["con_contenido", "unipersonal"])
@pytest.mark.parametrize(("steps", "state", "controlled"), CASES, ids=CASE_IDS)
def test_m_control_de_otra_accion_only_the_live_action_counts_and_the_package_verifies(
    steps: list[Step], state: str, controlled: bool, single: bool, tmp_path: Path
) -> None:
    directory = tmp_path / "paquete"
    composed = compose_to_directory(seal_world(world(*steps, single=single)), directory)
    finding, manifest = _finding(composed), composed.manifest
    assert (finding["lifecycle_state"], finding["interim_control"]) == (state, controlled)
    overdue = state == "overdue"
    assert manifest["open_with_interim_control_count"] == int(controlled)
    assert manifest["overdue_with_interim_control_count"] == int(controlled and overdue)
    # El control no cambia ningún otro recuento: lo abierto sigue abierto y lo vencido, vencido.
    assert manifest["state_counts"][state] == 1
    expected = INTERIM_CONTROL_NOTICE_ES if controlled else None
    assert manifest.get("interim_control_notice_es") == expected
    report = verify_export(directory)
    assert report.failure is None, report.failure


# --- verificador ----------------------------------------------------------------------------


def _forged(composed: Composed, source: Path, target: Path, change: Callable[[Any], None]) -> Path:
    """El paquete con el manifiesto cambiado y **firmado con la clave activa**."""
    manifest = json.loads(json.dumps(composed.manifest))
    change(manifest)
    data = canonical_bytes_sync(manifest)
    payload = manifest_signature_payload(manifest, data)
    signature = base64.b64encode(private_key(ACTIVE_KEY).sign(canonical_bytes_sync(payload)))
    envelope = {"payload": payload, "key_id": ACTIVE_KEY, "signature": signature.decode("ascii")}
    changes: dict[str, bytes | None] = {
        MANIFEST_NAME: data,
        MANIFEST_SIGNATURE_NAME: canonical_bytes_sync(envelope),
    }
    target.mkdir()
    for volume in volume_paths(source):
        (target / volume.name).write_bytes(rewrite_volume(volume.read_bytes(), changes))
    return target


def _usage_interval(manifest: Any) -> Any:
    return next(i for i in manifest["zones"][0]["gate_intervals"] if i["gate"] == "usage")


def _says_agreement(manifest: Any) -> None:
    _usage_interval(manifest)["usage_basis"] = "agreement"
    del manifest["without_agreement_notice_es"]


def _says_approved(manifest: Any) -> None:
    _usage_interval(manifest)["usage_basis"] = "without_agreement"


def _without_basis(manifest: Any) -> None:
    _usage_interval(manifest)["usage_basis"] = None


def _without_notice(manifest: Any) -> None:
    del manifest["without_agreement_notice_es"]


def _approval_without_reason(manifest: Any) -> None:
    manifest["zones"][0]["approvals_without_agreement"][0]["reason_es"] = ""


def _no_approvals_list(manifest: Any) -> None:
    del manifest["zones"][0]["approvals_without_agreement"]


def _fewer_controls(manifest: Any) -> None:
    manifest["open_with_interim_control_count"] = 0


def _overdue_hidden_by_the_control(manifest: Any) -> None:
    manifest["overdue_with_interim_control_count"] = 0


FORGERIES: Final = [
    ("without_agreement", "dice_que_hay_acuerdo", _says_agreement),
    ("without_agreement", "sin_respaldo", _without_basis),
    ("without_agreement", "sin_aviso", _without_notice),
    ("without_agreement", "sin_motivo", _approval_without_reason),
    ("without_agreement", "sin_la_lista", _no_approvals_list),
    (None, "lo_que_no_consta_como_aprobado", _says_approved),
    (None, "lo_que_no_consta_como_acuerdo", _says_agreement),
    (None, "menos_controles", _fewer_controls),
    (None, "vencida_que_desaparece", _overdue_hidden_by_the_control),
]


@pytest.mark.parametrize(
    ("backing", "change"),
    [(backing, change) for backing, _, change in FORGERIES],
    ids=[name for _, name, _ in FORGERIES],
)
def test_the_verifier_rejects_a_signed_manifest_that_says_otherwise(
    backing: str | None, change: Callable[[Any], None], tmp_path: Path
) -> None:
    source = tmp_path / "paquete"
    steps = (_assign(ACTION), _control(ACTION), OVERDUE)
    composed = compose_to_directory(seal_world(world(*steps, backing=backing)), source)
    assert verify_export(source).failure is None
    failure = verify_export(_forged(composed, source, tmp_path / "alterado", change)).failure
    assert failure is not None
    assert failure.reason == "manifest_mismatch"
