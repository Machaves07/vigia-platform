"""«Riesgo controlado» fuera de la carga del coordinador (TASK-619), sin base.

- **Exposición de U-04** (BR-LAZ-118): un episodio ``controlled_risk`` no suma como confirmado ni
  como pendiente de clasificar (``accreditation/exposure/compute.py``).
- **Sin aviso de hallazgo nuevo**: ``notification_engine`` no deja ningún aviso para un
  ``finding_received`` cuyo estándar tiene ``controlled_risk`` vigente en el ``received_at`` **del
  registro** (no el de la carga); con el tratamiento posterior al hallazgo, sí sigue (llega a la
  identidad); si el sujeto ya existe, manda su estado. La mutación ``m_avisa_riesgo_controlado``
  (dejar pasar el evento) la detecta la primera prueba.
- **Adopción**: los dos tipos nuevos no son actividad de la zona (``NOT_LOOP_ACTIVITY``).
- **Detalle**: el tratamiento aplicado es la versión guardada que cita el registro
  ``controlled_risk_classification``, no una recalculada al leer.

Solo datos sintéticos.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from tests.writer_support import unit_context
from vigia_platform.accreditation.adoption.counter import (
    LOOP_ACTIVITY_BY_RECORD_TYPE,
    NOT_LOOP_ACTIVITY,
)
from vigia_platform.accreditation.exposure.compute import EpisodeInput, Span, compute_exposure
from vigia_platform.loop.adapters.postgres.treatment_repository import StoredTreatment
from vigia_platform.loop.application.detail import applied_treatment
from vigia_platform.loop.domain.enums import StandardTreatment
from vigia_platform.loop.domain.treatment import TreatmentVersion
from vigia_platform.notifications.engine import NotificationEngine
from vigia_platform.shared.context import ActorKind, ActorUnit
from vigia_platform.shared.outbox.publish import OutboxEvent

START = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 12, 1, tzinfo=UTC)
ZONE = uuid.UUID("7c3b2e5a-9d4f-4a1b-8c2d-3e4f5a6b7c8d")
STANDARD = uuid.UUID("8d4c3f6b-ae5a-4b2c-9d3e-4f5a6b7c8d9e")
ORGANIZATION = uuid.UUID("9e5d4a7c-bf6b-4c3d-8e4f-5a6b7c8d9eaf")
PLANT = uuid.UUID("0f6e5b8d-c07c-4d4e-9f50-6b7c8d9eaf0b")
EPISODE = uuid.UUID("1a7f6c9e-d18d-4e5f-8a61-7c8d9eaf0b1c")
RECORD = uuid.UUID("2b8a7d0f-e29e-4f60-9b72-8d9eaf0b1c2d")


# --- exposición ---------------------------------------------------------------------------------


def _episode(outcome: str | None) -> EpisodeInput:
    started = START + timedelta(days=3)
    return EpisodeInput(
        episode_id=uuid.uuid4(),
        family="coexistence",
        tier="tier_1",
        started_at=started,
        ended_at=started + timedelta(minutes=10),
        last_seen_at=started + timedelta(minutes=10),
        condition_duration_ms=10 * 60_000,
        classification_outcome=outcome,
    )


def _figures(outcome: str | None) -> tuple[int | None, int | None]:
    figures = compute_exposure(
        period=Span(START, END),
        episodes=[_episode(outcome)],
        observable=[Span(START, END)],
        revoked=[],
        hard_signal=True,
        threshold_percent=80,
        timezone=ZoneInfo("America/Bogota"),
        single_occupancy=False,
        window_minutes=60,
    )
    return figures.confirmed_ms, figures.pending_ms


def test_exposure_never_counts_a_controlled_risk_episode() -> None:
    assert _figures("confirmed") == (10 * 60_000, 0)
    assert _figures(None) == (0, 10 * 60_000)
    assert _figures("controlled_risk") == (0, 0)
    assert _figures("authorized_operation") == (0, 0)


# --- adopción -----------------------------------------------------------------------------------


def test_the_new_record_types_are_not_zone_activity() -> None:
    for record_type in ("standard_treatment_set", "controlled_risk_classification"):
        assert record_type in NOT_LOOP_ACTIVITY
        assert record_type not in LOOP_ACTIVITY_BY_RECORD_TYPE


# --- detalle ------------------------------------------------------------------------------------


def _version(number: int, effective_from: datetime) -> TreatmentVersion:
    return TreatmentVersion(
        zone_id=ZONE,
        standard_id=STANDARD,
        version=number,
        treatment=StandardTreatment.CONTROLLED_RISK,
        effective_from=effective_from,
        record_id=uuid.uuid4(),
    )


def test_the_detail_shows_the_version_its_record_cites() -> None:
    """El detalle lee la versión guardada que cita ``controlled_risk_classification``, nunca la
    recalcula: aquí ``treatment_at`` daría la 2, pero el registro aplicó la 1."""
    received = START + timedelta(days=2)
    first = _version(1, received - timedelta(hours=2))
    second = _version(2, received - timedelta(hours=1))
    controlled = {"lifecycle_state": "controlled_risk"}
    cited = {"record_id": str(first.record_id), "version": 1, "treatment": "controlled_risk"}
    view = applied_treatment(controlled, cited, (first, second))
    assert view is not None
    assert (view.version, view.record_id, view.effective_from) == (
        1,
        first.record_id,
        first.effective_from,
    )
    assert applied_treatment({"lifecycle_state": "received"}, cited, (first, second)) is None
    assert applied_treatment(controlled, None, (first, second)) is None
    assert applied_treatment(controlled, cited, (second,)) is None


# --- notification_engine ------------------------------------------------------------------------


class _Treatments:
    def __init__(self, versions: list[StoredTreatment]) -> None:
        self.versions_seen: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.locks: list[bool] = []
        self._versions = versions

    async def lock(
        self, transaction: Any, zone_id: uuid.UUID, standard_id: uuid.UUID, *, exclusive: bool
    ) -> None:
        self.locks.append(exclusive)

    async def versions(
        self, transaction: Any, zone_id: uuid.UUID, standard_id: uuid.UUID
    ) -> tuple[StoredTreatment, ...]:
        self.versions_seen.append((zone_id, standard_id))
        return tuple(self._versions)


class _Reached(Exception):
    """El motor pasó el filtro y fue a buscar destinatarios."""


class _Directory:
    def __getattr__(self, name: str) -> Any:
        raise _Reached(name)


class _Row:
    def __init__(self, state: str) -> None:
        self.lifecycle_state = state


class _Result:
    def __init__(self, row: _Row | None) -> None:
        self._row = row

    def first(self) -> _Row | None:
        return self._row


class _Transaction:
    """Responde la consulta del estado del sujeto (``subject_state``: ``None`` si la proyección
    todavía no lo creó); cualquier otra sentencia es ir a buscar destinatarios."""

    def __init__(self, subject_state: str | None = None) -> None:
        self.context = unit_context(ORGANIZATION, ActorUnit.U04, kind=ActorKind.SYSTEM)
        self._subject_state = subject_state
        self.subjects_read: list[dict[str, Any]] = []

    async def execute(self, statement: Any, parameters: Any = None) -> Any:
        if "loop.finding_state" in str(statement):
            self.subjects_read.append(dict(parameters))
            state = self._subject_state
            return _Result(None if state is None else _Row(state))
        raise _Reached("execute")


@dataclass(frozen=True)
class _View:
    """Lo que el motor lee de ``LedgerRecordView``: la planta, la recepción y el documento."""

    plant_id: uuid.UUID
    received_at: datetime

    def document(self) -> Any:
        return {
            "zone_id": str(ZONE),
            "standard": {"standard_id": str(STANDARD), "version": 1},
            "episode": {"episode_id": str(EPISODE), "segment_index": 0},
        }


class _Records:
    def __init__(self, received_at: datetime) -> None:
        self.received_at = received_at
        self.read: list[tuple[uuid.UUID, tuple[str, ...] | None]] = []

    async def get(
        self,
        context: Any,
        record_id: uuid.UUID,
        *,
        record_types: tuple[str, ...] | None = None,
    ) -> _View:
        self.read.append((record_id, record_types))
        return _View(PLANT, self.received_at)


def _stored(effective_from: datetime) -> StoredTreatment:
    return StoredTreatment(
        organization_id=ORGANIZATION,
        plant_id=PLANT,
        current=TreatmentVersion(
            zone_id=ZONE,
            standard_id=STANDARD,
            version=1,
            treatment=StandardTreatment.CONTROLLED_RISK,
            effective_from=effective_from,
            record_id=uuid.uuid4(),
        ),
        set_by={
            "user_id": str(uuid.uuid4()),
            "display_name": "Adm",
            "role_in_use": "administrator",
        },
        reason_es="Peligro controlado acordado en el comité",
    )


def _engine(treatments: _Treatments, records: _Records) -> NotificationEngine:
    nothing: Any = _Directory()
    return NotificationEngine(
        directory=nothing,
        records=records,  # type: ignore[arg-type]
        contexts=nothing,
        database=nothing,
        senders=nothing,
        free_text=nothing,
        clock=nothing,
        provider_organization_id=uuid.uuid4(),
        treatments=treatments,  # type: ignore[arg-type]
    )


def _event(received_at: datetime) -> OutboxEvent:
    """``received_at`` es el de la **carga**; el del registro lo da ``_Records``."""
    return OutboxEvent(
        event_id=uuid.uuid4(),
        organization_id=ORGANIZATION,
        plant_id=PLANT,
        event_name="finding_received",
        partition_key="p",
        ledger_sequence=1,
        payload={
            "zone_id": str(ZONE),
            "node_id": str(uuid.uuid4()),
            "platform_record_id": str(RECORD),
            "finding_id": str(EPISODE),
            "received_at": received_at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "family": "coexistence",
            "tier": "tier_1",
            "standard": {"standard_id": str(STANDARD), "version": 1},
        },
        correlation_id=uuid.uuid4(),
        created_at=received_at,
    )


def _process(
    engine: NotificationEngine, event: OutboxEvent, transaction: _Transaction | None = None
) -> Any:
    import asyncio

    return asyncio.run(
        engine.process(event, transaction or _Transaction())  # type: ignore[arg-type]
    )


def test_a_controlled_risk_finding_leaves_no_new_finding_notice() -> None:
    """``m_avisa_riesgo_controlado``: sin el filtro el motor iría a buscar destinatarios."""
    received = START + timedelta(days=1)
    treatments = _Treatments([_stored(received - timedelta(hours=1))])
    records = _Records(received)
    transaction = _Transaction()
    assert _process(_engine(treatments, records), _event(received), transaction) == 0
    assert records.read == [(RECORD, ("finding_received",))]
    assert transaction.subjects_read == [
        {"organization_id": ORGANIZATION, "plant_id": PLANT, "subject_id": EPISODE}
    ]
    assert treatments.versions_seen == [(ZONE, STANDARD)]
    assert treatments.locks == [False]


def test_a_treatment_set_after_the_finding_does_not_silence_it() -> None:
    received = START + timedelta(days=1)
    treatments = _Treatments([_stored(received + timedelta(seconds=1))])
    with pytest.raises(_Reached):
        _process(_engine(treatments, _Records(received)), _event(received))
    without = _Treatments([])
    with pytest.raises(_Reached):
        _process(_engine(without, _Records(received)), _event(received))


def test_the_engine_decides_with_the_received_at_of_the_record_not_of_the_payload() -> None:
    """B4: la proyección decide con el ``received_at`` del registro; el motor también. Con la
    carga anterior al tratamiento y el registro posterior no avisa, y al revés sí. La mutación
    «decidir con la carga» rompe las dos mitades."""
    effective = START + timedelta(days=1)
    treatments = _Treatments([_stored(effective)])
    early, late = effective - timedelta(seconds=5), effective + timedelta(seconds=5)
    assert _process(_engine(treatments, _Records(late)), _event(early)) == 0
    with pytest.raises(_Reached):
        _process(_engine(treatments, _Records(early)), _event(late))


def test_an_existing_subject_decides_by_its_state() -> None:
    """B4: si el sujeto ya existe (otro tramo o la propia proyección), manda su estado: en
    «Riesgo controlado» no avisa aunque no haya tratamiento que lo diga; en otro estado avisa
    aunque el tratamiento vigente en este tramo diga ``controlled_risk``."""
    received = START + timedelta(days=1)
    nothing = _Treatments([])
    controlled = _Transaction(subject_state="controlled_risk")
    assert _process(_engine(nothing, _Records(received)), _event(received), controlled) == 0
    assert nothing.versions_seen == []
    applies = _Treatments([_stored(received - timedelta(hours=1))])
    with pytest.raises(_Reached):
        _process(_engine(applies, _Records(received)), _event(received), _Transaction("received"))
    assert applies.versions_seen == []
