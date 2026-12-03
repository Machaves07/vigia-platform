"""Tratamiento por estándar y «Riesgo controlado» (TASK-619), sin base.

- ``treatment_at``: la versión vigente en ``received_at`` (mayor ``effective_from`` que no lo
  supera; a igualdad, la mayor versión); una versión posterior **nunca** cuenta (vale para
  hallazgos nuevos). Mutación ``m_tratamiento_retroactivo`` (tomar la última versión sin mirar
  ``received_at``): la detecta la propiedad.
- La máquina de estados: T22 solo desde ``received`` y a ``controlled_risk``; ningún comando sale
  de ``controlled_risk``; una persona no clasifica como ``controlled_risk``.
- El pliegue: ``controlled_risk_classification`` deja el estado y el resultado propios, nunca
  ``discarded`` (mutación ``m_riesgo_como_descartado``).
- Esquemas persistidos: ``classification`` y ``late_segment_attached`` v1 siguen idénticos.

Solo datos sintéticos.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.laz_support import synthetic_row
from vigia_platform.loop.domain import lifecycle
from vigia_platform.loop.domain.enums import (
    HUMAN_CLASSIFICATION_OUTCOMES,
    ClassificationOutcome,
    FindingLifecycleState,
    StandardTreatment,
)
from vigia_platform.loop.domain.lifecycle import (
    Accepted,
    ApplyControlledRisk,
    Classify,
    LifecycleSnapshot,
    transition,
)
from vigia_platform.loop.domain.treatment import (
    DEFAULT_TREATMENT,
    TreatmentVersion,
    applies_controlled_risk,
    treatment_at,
)
from vigia_platform.loop.projection.fold import ProjectionInput, step
from vigia_platform.loop.record_types import LOOP_RECORD_TYPES
from vigia_platform.loop.record_types_frozen_v1_6 import (
    ClassificationOutcome as FrozenOutcome,
)
from vigia_platform.loop.record_types_frozen_v1_6 import (
    FindingLifecycleState as FrozenState,
)

S = FindingLifecycleState
ZONE = uuid.UUID("5a1f0c3e-7b2d-4e8f-9a6b-0c1d2e3f4a5b")
STANDARD = uuid.UUID("6b2a1d4f-8c3e-4f9a-8b7c-1d2e3f4a5b6c")
BASE = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def _version(version: int, treatment: StandardTreatment, at: datetime) -> TreatmentVersion:
    return TreatmentVersion(
        zone_id=ZONE,
        standard_id=STANDARD,
        version=version,
        treatment=treatment,
        effective_from=at,
        record_id=uuid.UUID(int=version),
    )


# --- treatment_at ---------------------------------------------------------------------------


def test_without_versions_the_default_is_the_action_plan() -> None:
    assert treatment_at((), BASE) is None
    assert DEFAULT_TREATMENT is StandardTreatment.ACTION_PLAN_REQUIRED
    assert applies_controlled_risk(None) is False


def test_a_change_only_applies_to_findings_received_from_then_on() -> None:
    change = _version(1, StandardTreatment.CONTROLLED_RISK, BASE)
    before = BASE - timedelta(milliseconds=1)
    assert treatment_at([change], before) is None
    assert treatment_at([change], BASE) == change
    assert applies_controlled_risk(treatment_at([change], BASE + timedelta(days=1)))


def test_the_latest_effective_version_wins_and_a_tie_goes_to_the_higher_version() -> None:
    first = _version(1, StandardTreatment.CONTROLLED_RISK, BASE)
    second = _version(2, StandardTreatment.ACTION_PLAN_REQUIRED, BASE + timedelta(hours=1))
    tied = _version(3, StandardTreatment.CONTROLLED_RISK, BASE + timedelta(hours=1))
    assert treatment_at([second, first], BASE + timedelta(minutes=30)) == first
    assert treatment_at([first, second], BASE + timedelta(hours=2)) == second
    assert treatment_at([tied, first, second], BASE + timedelta(hours=2)) == tied


def test_naive_instants_are_refused() -> None:
    with pytest.raises(ValueError, match="zona horaria"):
        treatment_at((), BASE.replace(tzinfo=None))
    with pytest.raises(ValueError, match="zona horaria"):
        _version(1, StandardTreatment.CONTROLLED_RISK, BASE.replace(tzinfo=None))
    with pytest.raises(ValueError, match=r"versi(ó|o)n"):
        _version(0, StandardTreatment.CONTROLLED_RISK, BASE)


_OFFSETS = st.lists(st.integers(-10_000, 10_000), min_size=0, max_size=8)


@given(_OFFSETS, st.integers(-10_000, 10_000), st.lists(st.booleans(), min_size=8, max_size=8))
def test_treatment_at_never_uses_a_later_version(
    offsets: list[int], received: int, controlled: list[bool]
) -> None:
    """Propiedad (``m_tratamiento_retroactivo``): la versión elegida es la de mayor
    ``effective_from`` que no supera ``received_at``; nunca una posterior."""
    versions = [
        _version(
            index + 1,
            StandardTreatment.CONTROLLED_RISK if controlled[index] else DEFAULT_TREATMENT,
            BASE + timedelta(seconds=offset),
        )
        for index, offset in enumerate(offsets)
    ]
    received_at = BASE + timedelta(seconds=received)
    chosen = treatment_at(versions, received_at)
    eligible = [v for v in versions if v.effective_from <= received_at]
    if not eligible:
        assert chosen is None
        return
    assert chosen is not None and chosen.effective_from <= received_at
    assert (chosen.effective_from, chosen.version) == max(
        (v.effective_from, v.version) for v in eligible
    )


def test_m_tratamiento_retroactivo_is_detected() -> None:
    """La mutación toma la última versión aunque entre en vigor después del hallazgo."""

    def retroactive(versions: list[TreatmentVersion], received_at: datetime) -> TreatmentVersion:
        return max(versions, key=lambda v: v.version)

    change = _version(1, StandardTreatment.CONTROLLED_RISK, BASE)
    received_before = BASE - timedelta(seconds=1)
    assert treatment_at([change], received_before) is None
    assert retroactive([change], received_before) == change  # la prueba de arriba lo rechaza


# --- máquina de estados ---------------------------------------------------------------------


def test_t22_only_from_received_and_controlled_risk_is_terminal() -> None:
    accepted = transition(LifecycleSnapshot(S.RECEIVED), ApplyControlledRisk())
    assert isinstance(accepted, Accepted)
    assert (accepted.transition.transition_id, accepted.state) == ("T22", S.CONTROLLED_RISK)
    for state in S:
        if state is S.RECEIVED:
            continue
        result = transition(LifecycleSnapshot(state), ApplyControlledRisk())
        assert not isinstance(result, Accepted), state
    assert not isinstance(transition(LifecycleSnapshot(None), ApplyControlledRisk()), Accepted)
    for outcome in HUMAN_CLASSIFICATION_OUTCOMES:
        command = Classify(outcome, True, BASE)
        assert not isinstance(transition(LifecycleSnapshot(S.CONTROLLED_RISK), command), Accepted)


def test_no_person_classifies_as_controlled_risk() -> None:
    assert ClassificationOutcome.CONTROLLED_RISK not in HUMAN_CLASSIFICATION_OUTCOMES
    for state in (S.RECEIVED, S.IN_REVIEW, S.OPEN):
        command = Classify(ClassificationOutcome.CONTROLLED_RISK, True, BASE)
        assert not isinstance(transition(LifecycleSnapshot(state), command), Accepted)


def test_t22_is_listed_with_its_record_and_no_event() -> None:
    row = lifecycle.TRANSITIONS["T22"]
    assert row.record_types == ("controlled_risk_classification",)
    assert row.events == ()
    assert row.permission_keys == ()


# --- pliegue ---------------------------------------------------------------------------------


def _controlled_item(row: object, at: datetime) -> ProjectionInput:
    finding = row
    assert dataclasses.is_dataclass(finding)
    return ProjectionInput(
        record_id=uuid.uuid4(),
        organization_id=finding.organization_id,  # type: ignore[attr-defined]
        plant_id=finding.plant_id,  # type: ignore[attr-defined]
        chain_sequence=10,
        record_type="controlled_risk_classification",
        received_at=at,
        document={
            "classification_id": str(uuid.uuid4()),
            "subject_kind": "finding",
            "subject_id": str(finding.subject_id),  # type: ignore[attr-defined]
            "anchor_record_id": str(finding.anchor_record_id),  # type: ignore[attr-defined]
            "outcome": "controlled_risk",
            "reason_category": "standard_treatment",
            "treatment": {
                "record_id": str(uuid.uuid4()),
                "version": 1,
                "treatment": "controlled_risk",
            },
            "standard": {"standard_id": str(STANDARD), "version": 1},
            "family": "coexistence",
            "zone_id": str(finding.zone_id),  # type: ignore[attr-defined]
            "received_at": "2026-12-02T12:00:00.000Z",
            "classified_by": "system",
            "classified_at": "2026-12-02T12:00:01.000Z",
        },
    )


def test_the_fold_leaves_its_own_terminal_state_never_discarded() -> None:
    """``m_riesgo_como_descartado``: si el pliegue lo mapeara a ``discarded`` esta prueba falla."""
    row = synthetic_row(uuid.uuid4(), uuid.uuid4(), ZONE, BASE)
    item = _controlled_item(row, BASE + timedelta(seconds=1))
    result = step(None, row, item)
    assert result.applied and result.transition_id == "T22"
    assert result.finding is not None
    assert result.finding.lifecycle_state == "controlled_risk" != "discarded"
    assert result.finding.current_classification_outcome == "controlled_risk"
    assert result.finding.current_reason_category == "standard_treatment"
    assert result.finding.classification_count == 1
    assert result.finding.due_at is None and result.finding.current_action_id is None
    # Idempotente: el mismo registro otra vez no cambia nada.
    again = step(None, result.finding, item)
    assert not again.applied and again.finding == result.finding


# --- esquemas persistidos ------------------------------------------------------------------


def test_frozen_lists_keep_the_values_persisted_before_task_619() -> None:
    assert [m.value for m in FrozenState] == [m.value for m in S if m is not S.CONTROLLED_RISK]
    assert [m.value for m in FrozenOutcome] == [
        m.value for m in ClassificationOutcome if m is not ClassificationOutcome.CONTROLLED_RISK
    ]
    versions = {(t.record_type, t.schema_version) for t in LOOP_RECORD_TYPES}
    assert ("late_segment_attached", 1) in versions and ("late_segment_attached", 2) in versions
    assert ("standard_treatment_set", 1) in versions
    assert ("controlled_risk_classification", 1) in versions
