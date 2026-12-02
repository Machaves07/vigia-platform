"""«Riesgo controlado» fuera de la carga del coordinador (TASK-619), sin base.

- **Exposición de U-04** (BR-LAZ-118): un episodio ``controlled_risk`` no suma como confirmado ni
  como pendiente de clasificar (``accreditation/exposure/compute.py``).
- **Sin aviso de hallazgo nuevo**: ``notification_engine`` no deja ningún aviso para un
  ``finding_received`` cuyo estándar tiene ``controlled_risk`` vigente en su ``received_at``; con
  el tratamiento posterior al hallazgo, sí sigue (llega a la identidad). La mutación
  ``m_avisa_riesgo_controlado`` (dejar pasar el evento) la detecta la primera prueba.
- **Adopción**: los dos tipos nuevos no son actividad de la zona (``NOT_LOOP_ACTIVITY``).

Solo datos sintéticos.
"""

from __future__ import annotations

import uuid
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


# --- exposición ---------------------------------------------------------------------------------


def _episode(outcome: str | None) -> EpisodeInput:
    started = START + timedelta(days=3)
    return EpisodeInput(
        episode_id=uuid.uuid4(),
        family="coexistence",
        tier="tier_1",
        started_at=started,
        ended_at=started + timedelta(minutes=10),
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


class _Transaction:
    def __init__(self) -> None:
        self.context = unit_context(ORGANIZATION, ActorUnit.U04, kind=ActorKind.SYSTEM)

    async def execute(self, statement: Any, parameters: Any = None) -> Any:
        raise _Reached("execute")


def _stored(effective_from: datetime) -> StoredTreatment:
    return StoredTreatment(
        organization_id=ORGANIZATION,
        plant_id=uuid.uuid4(),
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


def _engine(treatments: _Treatments) -> NotificationEngine:
    nothing: Any = _Directory()
    return NotificationEngine(
        directory=nothing,
        records=nothing,
        contexts=nothing,
        database=nothing,
        senders=nothing,
        free_text=nothing,
        clock=nothing,
        provider_organization_id=uuid.uuid4(),
        treatments=treatments,  # type: ignore[arg-type]
    )


def _event(received_at: datetime) -> OutboxEvent:
    return OutboxEvent(
        event_id=uuid.uuid4(),
        organization_id=ORGANIZATION,
        plant_id=uuid.uuid4(),
        event_name="finding_received",
        partition_key="p",
        ledger_sequence=1,
        payload={
            "zone_id": str(ZONE),
            "node_id": str(uuid.uuid4()),
            "platform_record_id": str(uuid.uuid4()),
            "finding_id": str(uuid.uuid4()),
            "received_at": received_at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "family": "coexistence",
            "tier": "tier_1",
            "standard": {"standard_id": str(STANDARD), "version": 1},
        },
        correlation_id=uuid.uuid4(),
        created_at=received_at,
    )


def _process(engine: NotificationEngine, event: OutboxEvent) -> Any:
    import asyncio

    return asyncio.run(engine.process(event, _Transaction()))  # type: ignore[arg-type]


def test_a_controlled_risk_finding_leaves_no_new_finding_notice() -> None:
    """``m_avisa_riesgo_controlado``: sin el filtro el motor iría a buscar destinatarios."""
    received = START + timedelta(days=1)
    treatments = _Treatments([_stored(received - timedelta(hours=1))])
    assert _process(_engine(treatments), _event(received)) == 0
    assert treatments.versions_seen == [(ZONE, STANDARD)]
    assert treatments.locks == [False]


def test_a_treatment_set_after_the_finding_does_not_silence_it() -> None:
    received = START + timedelta(days=1)
    treatments = _Treatments([_stored(received + timedelta(seconds=1))])
    with pytest.raises(_Reached):
        _process(_engine(treatments), _event(received))
    without = _Treatments([])
    with pytest.raises(_Reached):
        _process(_engine(without), _event(received))
