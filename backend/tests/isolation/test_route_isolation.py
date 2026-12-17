"""PR-NUC-01: dos organizaciones sobre el catálogo completo de rutas (TASK-139, bloqueante).

TASK-139 (BR-NUC-09, 37, 38; NFR-NUC-22 y 47; PAT-NUC-SEG-01). La aplicación real (``create_app``
con la cadena fija de middleware y **todas** las unidades de ``platform_units()``: ``identity``,
``ledger`` y ``platform``) contra PostgreSQL 16 real como ``vigia_app``, con los servicios reales
de cada ruta y ``ContextAuthorizer`` con su ``provider_query``.

**Catálogo de casos** (``CASES``): cada método y plantilla registrados en la aplicación tiene su
caso, con el tipo de aislamiento que le corresponde:

- ``RESOURCE``: la ruta nombra un recurso (en la ruta, la consulta o el cuerpo). Con el contexto
  de A y el identificador **conocido** de un recurso de B responde exactamente lo mismo que con un
  identificador inexistente (estado y cuerpo, salvo ``correlation_id``): ``not_found``, nunca
  ``forbidden`` (BR-NUC-09);
- ``OWN``: la ruta no nombra recurso; actúa sobre la organización del contexto. Con el contexto de
  A no muestra ningún identificador de B;
- ``SESSION``: solo la persona de la sesión (``authenticated``);
- ``PROVIDER_ONLY``: solo la proveedora (``platform.*``, ``/provider/concessions``): desde A,
  igual que inexistente;
- ``PUBLIC``: sin sesión no hay organización de contexto; el caso dice por qué;
- ``NODE``: ruta del contrato (``node_route``, A-51; TASK-206): con el certificado de un nodo de A
  y un recurso de B responde ``node_zone_mismatch`` o ``not_found``. ``uncovered`` también exige
  su caso.

En todos los casos con sesión, ninguna petición de A cambia una sola fila de B (huella de cada
tabla con ``organization_id`` calculada como superusuario) ni devuelve un identificador de B.

**Cobertura del catálogo** (criterio 2): ``uncovered`` compara las rutas declaradas con
``CASES`` y falla **nombrando** cada ruta sin caso; ``test_a_route_without_case_is_named`` lo
comprueba con una ruta sonda. Corre sin base (``build_openapi_app``), así que la canalización la
ejecuta también en el trabajo sin integración.

**Bajo concesión** (PR-NUC-01, segunda mitad; BR-NUC-37, 38): un instalador del proveedor con una
concesión vigente sobre B hace la misma petición con los identificadores de B: responde el
recurso si y solo si la clave de la ruta está en la columna ``provider_installer``; si no, igual
que inexistente. Cada petición que la ruta autoriza deja **exactamente un** ``provider_query``
(visible en ``GET /concessions/{id}/queries`` del cliente) y, en las rutas que leen o escriben
datos del cliente, su entrada de auditoría normal (BR-NUC-38). Con una concesión de **una
planta**, los recursos de la otra planta responden igual que inexistentes.

``/provider/concessions`` (``concessions.grant``, que sí está en la columna) responde
``not_found`` bajo concesión por diseño: una concesión no se concede ni se lista desde el
contexto de otra (A-46). Es la única excepción y está en ``PROVIDER_SIDE_ONLY``.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import BaseRoute

from tests.api_support import World
from tests.authz_support import Site
from tests.episode_photo_support import jpeg
from tests.examples.test_admin_routes import UnusedPasswords
from tests.examples.test_ledger_routes import CLIP, StubEvidenceStorage
from tests.factories import uuid7
from tests.fleet_support import RootObjects, root_bundle
from tests.hierarchy_support import (
    LINK_BASE,
    FakeActivationPasswords,
    FakeActivationSecondFactor,
    new_code,
    new_email,
)
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_coverage_port import COVERAGE_TYPES
from tests.isolation.laz_cases import (
    LAZ_CASES,
    LAZ_DENIED_UNDER_CONCESSION,
    LAZ_EVENT_REGISTRARS,
    LAZ_OWN_BUSINESS_RESPONSES,
    LazServices,
    laz_state,
)
from tests.isolation.laz_resources import seed_laz_resources
from tests.isolation.m14_cases import M14_CASES, seed_m14_resources
from tests.isolation.route_cases import Call, Case, Ids, Kind
from tests.ledger_database import evidence_values, insert_evidence, set_organization
from tests.live_view_support import LIVE_VIEW_URL, LiveViewEnvironment, live_view_environment
from tests.loop_actions_support import production_free_text
from tests.middleware_support import UnlimitedRateLimiter
from tests.second_factor_support import FakeKms
from tests.session_support import ORIGIN_KEY
from tests.signing_support import ENVIRONMENT
from tests.writer_support import save_record_types, unit_context
from vigia_platform.accreditation.record_types import register_accreditation_record_types
from vigia_platform.catalog.adapters.http import CATALOG_STATE_KEY, CatalogHttp
from vigia_platform.catalog.adapters.postgres.admission_repository import (
    PostgresAdmissionRepository,
)
from vigia_platform.catalog.adapters.postgres.agreement_repository import (
    PostgresAgreementRepository,
)
from vigia_platform.catalog.adapters.postgres.catalog_repository import (
    PostgresCatalogRepository,
)
from vigia_platform.catalog.adapters.postgres.commissioning_record_repository import (
    PostgresCommissioningRecordRepository,
)
from vigia_platform.catalog.adapters.postgres.gate_repository import PostgresGateRepository
from vigia_platform.catalog.adapters.postgres.occlusion_repository import (
    PostgresOcclusionRepository,
)
from vigia_platform.catalog.adapters.postgres.plant_policy_repository import (
    PostgresPlantPolicyRepository,
)
from vigia_platform.catalog.adapters.postgres.regression_repository import (
    PostgresRegressionRepository,
)
from vigia_platform.catalog.adapters.postgres.scope_record_repository import (
    PostgresScopeRecordRepository,
)
from vigia_platform.catalog.adapters.postgres.usage_approval_repository import (
    PostgresUsageApprovalRepository,
)
from vigia_platform.catalog.adapters.postgres.walk_test_repository import (
    PostgresWalkTestRepository,
)
from vigia_platform.catalog.adapters.rendering import RecordDocumentRenderer
from vigia_platform.catalog.adapters.s3.documents import DocumentObjectStore
from vigia_platform.catalog.application.admission import ADMISSION_RECORD_TYPE, AdmissionService
from vigia_platform.catalog.application.agreements import AgreementService
from vigia_platform.catalog.application.close_record import CloseRecordService
from vigia_platform.catalog.application.documents import DocumentService
from vigia_platform.catalog.application.exposure import ExposureService
from vigia_platform.catalog.application.gates import GateService
from vigia_platform.catalog.application.occlusion import OcclusionService
from vigia_platform.catalog.application.plant_policy import (
    PLANT_POLICY_SIGNED,
    PlantPolicyService,
)
from vigia_platform.catalog.application.publication import (
    PUBLISHED_RECORD_TYPE,
    RETIRED_RECORD_TYPE,
    SINGLE_OCCUPANCY_RECORD_TYPE,
    CatalogPublicationService,
)
from vigia_platform.catalog.application.regression import MARKED_RECORD_TYPE, RegressionService
from vigia_platform.catalog.application.regression_rerun import RegressionRerunService
from vigia_platform.catalog.application.scope_record import (
    MOUNTING_GATE_RECORD,
    ScopeRecordService,
)
from vigia_platform.catalog.application.signatory_policy import SignatoryPolicyService
from vigia_platform.catalog.application.transparency import TransparencyService
from vigia_platform.catalog.application.usage_without_agreement import (
    UsageWithoutAgreementService,
)
from vigia_platform.catalog.application.walk_test import WalkTestService
from vigia_platform.catalog.application.zone_standing import ZoneStandingService
from vigia_platform.catalog.record_types import CATALOG_RECORD_TYPES
from vigia_platform.fleet.adapters.http import FLEET_STATE_KEY, FleetHttp
from vigia_platform.fleet.adapters.postgres.commissioning_queries import (
    PostgresCommissioningQueries,
)
from vigia_platform.fleet.adapters.postgres.node_fleet_store import PostgresNodeFleetStore
from vigia_platform.fleet.adapters.s3.clip_storage import ClipObjectStore
from vigia_platform.fleet.application.clip_confirmation import CommissioningClips
from vigia_platform.fleet.application.common import FleetDependencies
from vigia_platform.fleet.application.enrollment_codes import BundleRoots, EnrollmentCodeService
from vigia_platform.fleet.application.episode_photo_read import EpisodePhotoReader
from vigia_platform.fleet.application.fleet_alarms import FleetAlarms
from vigia_platform.fleet.application.fleet_thresholds import FleetThresholdsService
from vigia_platform.fleet.application.inventory_read import FleetInventory
from vigia_platform.fleet.application.node_declaration import NodeDeclarationService
from vigia_platform.fleet.application.node_revocation import NodeRevocationService
from vigia_platform.fleet.application.target_versions import TargetVersionService
from vigia_platform.fleet.events import register_fleet_event_types
from vigia_platform.fleet.record_types import register_fleet_record_types
from vigia_platform.identity.adapters.authz_store import LedgerProviderQueryLedger
from vigia_platform.identity.adapters.concession_store import PostgresConcessionStore
from vigia_platform.identity.adapters.http import IdentityHttp
from vigia_platform.identity.adapters.second_factor_store import PostgresSecondFactorStore
from vigia_platform.identity.adapters.session_store import PostgresSessionStore
from vigia_platform.identity.application.common import IdentityDependencies
from vigia_platform.identity.application.concessions import ConcessionService
from vigia_platform.identity.application.hierarchy import HierarchyService
from vigia_platform.identity.application.invitations import (
    EmailSenderRegistry,
    InvitationService,
)
from vigia_platform.identity.application.me import MeService
from vigia_platform.identity.application.organization import OrganizationSettingsService
from vigia_platform.identity.application.password_change import PasswordChangeService
from vigia_platform.identity.application.privacy_notice import PrivacyNoticeService
from vigia_platform.identity.application.roles import RoleService
from vigia_platform.identity.application.users import SecondFactorResetService, UserService
from vigia_platform.identity.auth.login import LoginService
from vigia_platform.identity.auth.passwords import VerifyResult
from vigia_platform.identity.auth.second_factor import SecondFactorService
from vigia_platform.identity.auth.sessions import SESSION_COOKIE_NAME, SessionCookie, SessionService
from vigia_platform.identity.authz.matrix import permissions_of
from vigia_platform.ledger.adapters.checkpoint_store import SqlCheckpointStore
from vigia_platform.ledger.adapters.http import LedgerHttp
from vigia_platform.ledger.adapters.integrity_store import SqlIntegrityResults
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.ledger.application.evidence_read import EvidenceService
from vigia_platform.ledger.application.integrity_requests import IntegrityRequests
from vigia_platform.ledger.application.labels import LabelService
from vigia_platform.ledger.application.reader import LectorExpediente
from vigia_platform.ledger.application.writer import EscritorExpediente, Receipt
from vigia_platform.ledger.chain.checkpoints import CheckpointService
from vigia_platform.ledger.evidence import EvidenceVerifier
from vigia_platform.ledger.record_types.u02 import U02_RECORD_TYPES
from vigia_platform.ledger.registry import RecordTypeRegistry
from vigia_platform.loop.events import register_loop_event_types
from vigia_platform.loop.record_types import register_loop_record_types
from vigia_platform.node_api.router import node_router
from vigia_platform.node_api.versioning import VersionPolicy
from vigia_platform.shared.adapters.http import PlatformHttp
from vigia_platform.shared.api.app import build_openapi_app
from vigia_platform.shared.api.declarations import (
    NodeRoute,
    check_routes,
    iter_declared_routes,
    requires,
)
from vigia_platform.shared.api.errors import DetailCodeRegistry
from vigia_platform.shared.api.middleware import ContextAuthorizer
from vigia_platform.shared.context import ActorKind, ActorUnit, Role, ScopeLevel
from vigia_platform.shared.cpu_pool import CpuPool
from vigia_platform.shared.crypto import EnvelopeCipher
from vigia_platform.shared.outbox.publish import Outbox
from vigia_platform.shared.outbox.registries import OutboxCatalog
from vigia_platform.shared.outbox.replay import DeadLetterReplay
from vigia_platform.shared.outbox.store import SqlOutboxCatalogStore
from vigia_platform.shared.outbox.u02_events import register_u02_event_types
from vigia_platform.shared.signing.service import SigningService
from vigia_platform.shared.storage import ObjectHead, PresignedRequest

STATIC: Final = Path(__file__).resolve().parents[1] / "fixtures" / "static"
ORIGIN: Final = "https://app.vigia.test"
SAME_ORIGIN: Final = {"Sec-Fetch-Site": "same-origin"}
CONCESSION_HEADER: Final = "X-Vigia-Concession"
REASON: Final = "Mantenimiento sintético del nodo de la línea 2"
T0: Final = datetime(2026, 9, 28, 0, 0, tzinfo=UTC)
HOUR: Final = timedelta(hours=1)
REQUEST_SPACING_SECONDS: Final = 0.1
"""Reloj simulado entre dos peticiones: dos fichas del origen y una de la sesión por petición."""
NBSP: Final = chr(0x00A0)
ZERO_WIDTH_SPACE: Final = chr(0x200B)
_CSR_PLACEHOLDER: Final = (
    "-----BEGIN CERTIFICATE REQUEST-----\nAAAA\n-----END CERTIFICATE REQUEST-----\n"
)
"""Forma de una CSR para los casos del alta y la rotación (VIG-151); nunca una clave."""
INSTALLER_KEYS: Final = frozenset(key.value for key in permissions_of(Role.PROVIDER_INSTALLER))
"""La columna ``provider_installer`` de la matriz (BR-NUC-37)."""
ADMISSION_TYPES: Final = tuple(
    d
    for d in CATALOG_RECORD_TYPES
    if d.record_type
    in (
        ADMISSION_RECORD_TYPE,
        MOUNTING_GATE_RECORD,
        PLANT_POLICY_SIGNED,
        PUBLISHED_RECORD_TYPE,
        RETIRED_RECORD_TYPE,
        SINGLE_OCCUPANCY_RECORD_TYPE,
        MARKED_RECORD_TYPE,
    )
)
"""Los tipos que escriben las rutas del catálogo; ``gate_state_changed`` ya lo trae
``COVERAGE_TYPES`` (la versión de prueba con la que se siembran las compuertas de U-02)."""
DOCUMENT: Final = b"%PDF-1.7 acta de alcance sintetica"


def _document_ref(ids: Ids, kind: str = "blur_check_capture") -> dict[str, Any]:
    """Una referencia bien formada que no corresponde a ninguna concesión (``invalid_request``)."""
    document_id = uuid7()
    return {
        "document_id": str(document_id),
        "storage_key": f"org/{ids.organization}/plant/{ids.plant}/documents/{document_id}.pdf",
        "sha256": hashlib.sha256(DOCUMENT + kind.encode()).hexdigest(),
        "content_type": "application/pdf",
        "size_bytes": len(DOCUMENT),
    }


class StubDocumentStorage:
    """``vigia-evidence`` para ``POST /documents``: la clave nueva no tiene objeto y la URL es
    sintética (el almacén real, en ``test_catalog_documents_localstack``)."""

    async def head_object(self, key: str) -> ObjectHead | None:
        return None

    async def presign_put(
        self,
        key: str,
        content_type: str,
        checksum_sha256: str,
        required_headers: Mapping[str, str],
        ttl: timedelta = timedelta(minutes=15),
    ) -> PresignedRequest:
        return PresignedRequest(
            "PUT",
            f"https://almacen.vigia.test/{key}?X-Amz-Expires=900",
            {"content-type": content_type, "x-amz-checksum-sha256": checksum_sha256},
            T0 + ttl,
        )


def fleet_http(deps: FleetDependencies, provider_organization_id: uuid.UUID) -> FleetHttp:
    """Los servicios de las rutas de identidad del nodo (VIG-147) con una raíz de prueba, el
    listado de clips de comisionamiento (VIG-152) y el inventario y los umbrales (VIG-159)."""
    return FleetHttp(
        inventory=FleetInventory(
            database=deps.database,
            authorizer=deps.authorizer,
            audit=deps.audit,
            clock=deps.clock,
            provider_organization_id=provider_organization_id,
        ),
        thresholds=FleetThresholdsService(
            database=deps.database,
            authorizer=deps.authorizer,
            audit=deps.audit,
            clock=deps.clock,
        ),
        alarms=FleetAlarms(
            database=deps.database,
            authorizer=deps.authorizer,
            audit=deps.audit,
            provider_organization_id=provider_organization_id,
        ),
        declarations=NodeDeclarationService(deps),
        enrollment_codes=EnrollmentCodeService(
            deps, roots=BundleRoots(RootObjects(root_bundle(1)))
        ),
        revocations=NodeRevocationService(deps),
        commissioning_clips=CommissioningClips(
            database=deps.database,
            authorizer=deps.authorizer,
            audit=deps.audit,
            clock=deps.clock,
        ),
        target_versions=TargetVersionService(
            database=deps.database,
            writer=deps.writer,
            authorizer=deps.authorizer,
            audit=deps.audit,
            clock=deps.clock,
            policy=VersionPolicy(),
        ),
        # TASK-573 (A-112): los episodios de la sombra de SCR-06 (commissioning.run).
        episode_photos=EpisodePhotoReader(
            database=deps.database,
            authorizer=deps.authorizer,
            audit=deps.audit,
            clock=deps.clock,
        ),
    )


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="milliseconds") + "Z"


# --- Catálogo de casos ------------------------------------------------------------------------


def _assignment(ids: Ids) -> list[dict[str, str]]:
    return [{"role": "coordinator_sst", "scope_level": "plant", "scope_id": str(ids.plant)}]


def _standard_body() -> dict[str, Any]:
    return {
        "family": "coexistence",
        "title_es": "Coexistencia en la celda",
        "declared_text": "Nadie permanece en la celda mientras la máquina está energizada.",
        "predicate": {
            "all_of": [{"presence": True}, {"signal_role": "energy", "value": "asserted"}],
            "min_duration_ms": 0,
        },
        "reason_es": REASON,
    }


def _camera_body(camera_id: uuid.UUID) -> dict[str, Any]:
    return {
        "camera_id": str(camera_id),
        "code": "CM-1",
        "role_in_zone": "primary",
        "declared_min_fps": 5.0,
        "stream_reference": "cam-1",
    }


def _coverage_period() -> dict[str, str]:
    return {"from": _stamp(T0), "to": _stamp(T0 + HOUR)}


_PUBLIC_WHY = "sin sesión no hay organización de contexto"

_U02_U03_CASES: Final[dict[tuple[str, str], Case]] = {
    # --- Públicas (``unauthenticated``) ---
    ("GET", "/health/live"): Case(Kind.PUBLIC, why=_PUBLIC_WHY),
    ("GET", "/health/ready"): Case(Kind.PUBLIC, why=_PUBLIC_WHY),
    ("GET", "/.well-known/vigia-checkpoint-keys"): Case(Kind.PUBLIC, why="claves públicas"),
    ("GET", "/.well-known/vigia-verifier"): Case(Kind.PUBLIC, why="hash del verificador"),
    ("POST", "/auth/login"): Case(Kind.PUBLIC, why="credenciales, no identificadores"),
    ("POST", "/auth/second-factor"): Case(Kind.PUBLIC, why="sesión pendiente propia"),
    ("POST", "/auth/second-factor/enroll"): Case(Kind.PUBLIC, why="sesión pendiente propia"),
    ("POST", "/auth/logout"): Case(Kind.PUBLIC, why="cierra la sesión de la cookie"),
    ("POST", "/invitations/{token}/accept"): Case(
        Kind.PUBLIC, why="el token es un secreto de un solo uso, no un identificador"
    ),
    ("GET", "/assets/{asset_path:path}"): Case(Kind.PUBLIC, why="estáticos"),
    ("HEAD", "/assets/{asset_path:path}"): Case(Kind.PUBLIC, why="estáticos"),
    ("GET", "/version.json"): Case(Kind.PUBLIC, why="estáticos"),
    ("HEAD", "/version.json"): Case(Kind.PUBLIC, why="estáticos"),
    ("GET", "/robots.txt"): Case(Kind.PUBLIC, why="estáticos"),
    ("HEAD", "/robots.txt"): Case(Kind.PUBLIC, why="estáticos"),
    ("GET", "/{screen_path:path}"): Case(Kind.PUBLIC, why="pantallas de la aplicación"),
    ("HEAD", "/{screen_path:path}"): Case(Kind.PUBLIC, why="pantallas de la aplicación"),
    # --- Sesión (``authenticated``): solo la persona de la sesión ---
    ("GET", "/me"): Case(Kind.SESSION, lambda i: Call("GET", "/me")),
    ("GET", "/auth/sessions"): Case(Kind.SESSION, lambda i: Call("GET", "/auth/sessions")),
    ("POST", "/auth/sessions/close-others"): Case(
        Kind.SESSION, lambda i: Call("POST", "/auth/sessions/close-others")
    ),
    ("POST", "/auth/password"): Case(
        Kind.SESSION,
        lambda i: Call(
            "POST",
            "/auth/password",
            json={"current_password": "actual-sintetica", "new_password": "nueva-sintetica-1"},
        ),
    ),
    ("POST", "/privacy-notice/accept"): Case(
        Kind.SESSION,
        lambda i: Call("POST", "/privacy-notice/accept", json={"notice_version": "2026-09"}),
    ),
    # --- identity ---
    ("GET", "/users"): Case(Kind.OWN, lambda i: Call("GET", "/users")),
    ("POST", "/users"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            "/users",
            json={
                "email": new_email("aislamiento"),
                "display_name": "Persona sintética",
                "assignments": _assignment(i),
            },
        ),
    ),
    ("POST", "/users/{user_id}/deactivate"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/users/{i.user}/deactivate")
    ),
    ("POST", "/users/{user_id}/reactivate"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/users/{i.user}/reactivate", json={"assignments": _assignment(i)}),
    ),
    ("PATCH", "/users/{user_id}"): Case(
        Kind.RESOURCE,
        lambda i: Call("PATCH", f"/users/{i.user}", json={"display_name": "Nombre sintético"}),
    ),
    ("POST", "/users/{user_id}/second-factor/reset"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/users/{i.user}/second-factor/reset")
    ),
    ("POST", "/users/{user_id}/roles"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/users/{i.user}/roles", json=_assignment(i)[0]),
    ),
    ("DELETE", "/users/{user_id}/roles/{assignment_id}"): Case(
        Kind.RESOURCE, lambda i: Call("DELETE", f"/users/{i.user}/roles/{i.assignment}")
    ),
    ("GET", "/hierarchy"): Case(Kind.OWN, lambda i: Call("GET", "/hierarchy")),
    ("POST", "/plants"): Case(
        Kind.OWN,
        lambda i: Call(
            "POST",
            "/plants",
            json={
                "code": new_code("PL"),
                "name": "Planta sintética",
                "country": "CO",
                "data_region": "us-east-1",
                "timezone": "America/Bogota",
            },
        ),
    ),
    ("POST", "/plants/{plant_id}/zones"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/plants/{i.plant}/zones",
            json={"code": new_code("ZN"), "name": "Zona sintética"},
        ),
    ),
    ("GET", "/organization/settings"): Case(
        Kind.OWN, lambda i: Call("GET", "/organization/settings")
    ),
    ("PATCH", "/organization/settings"): Case(
        Kind.OWN,
        lambda i: Call("PATCH", "/organization/settings", json={"concession_default_days": 7}),
    ),
    ("GET", "/concessions"): Case(
        Kind.RESOURCE, lambda i: Call("GET", "/concessions", params={"plant_id": str(i.plant)})
    ),
    ("GET", "/concessions/{concession_id}/queries"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/concessions/{i.concession}/queries")
    ),
    ("POST", "/concessions/{concession_id}/revoke"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/concessions/{i.concession}/revoke")
    ),
    ("POST", "/provider/concessions"): Case(
        Kind.PROVIDER_ONLY,
        lambda i: Call(
            "POST",
            "/provider/concessions",
            json={
                "client_organization_id": str(i.organization),
                "scope_level": "plant",
                "scope_id": str(i.plant),
                "reason": REASON,
            },
        ),
    ),
    ("GET", "/provider/concessions"): Case(
        Kind.PROVIDER_ONLY, lambda i: Call("GET", "/provider/concessions")
    ),
    # --- ledger ---
    ("GET", "/ledger/records"): Case(
        Kind.RESOURCE, lambda i: Call("GET", "/ledger/records", params={"plant_id": str(i.plant)})
    ),
    ("GET", "/ledger/records/{record_id}"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/ledger/records/{i.record}")
    ),
    ("GET", "/audit/entries"): Case(
        Kind.RESOURCE,
        lambda i: Call("GET", "/audit/entries", params={"plant_id": str(i.plant)}),
        own_trail=True,
    ),
    ("POST", "/evidence/{evidence_id}/read-url"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/evidence/{i.evidence}/read-url")
    ),
    ("GET", "/labels"): Case(
        Kind.RESOURCE,
        lambda i: Call("GET", "/labels", params={**_coverage_period(), "zone_id": str(i.zone)}),
    ),
    ("GET", "/zones/{zone_id}/coverage"): Case(
        Kind.RESOURCE,
        lambda i: Call("GET", f"/zones/{i.zone}/coverage", params=_coverage_period()),
    ),
    ("GET", "/zones/{zone_id}/coverage/at"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "GET", f"/zones/{i.zone}/coverage/at", params={"instant": _stamp(T0 + HOUR / 2)}
        ),
    ),
    ("POST", "/integrity/verify"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST", "/integrity/verify", json={"kind": "ledger", "plant_id": str(i.plant)}
        ),
    ),
    ("GET", "/integrity/results"): Case(Kind.OWN, lambda i: Call("GET", "/integrity/results")),
    ("GET", "/integrity/checkpoints"): Case(
        Kind.OWN, lambda i: Call("GET", "/integrity/checkpoints")
    ),
    ("POST", "/zones/{zone_id}/live-view-token"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/zones/{i.zone}/live-view-token")
    ),
    # --- catalog (U-03; el aislamiento exhaustivo de U-03 es de VIG-165) ---
    ("POST", "/plants/{plant_id}/admissions"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/plants/{i.plant}/admissions",
            json={
                "family": "coexistence",
                "answers": {"standard": True, "remedy": True, "subject": True},
            },
        ),
    ),
    ("GET", "/plants/{plant_id}/admissions"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/plants/{i.plant}/admissions")
    ),
    ("POST", "/documents"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            "/documents",
            json={
                "plant_id": str(i.plant),
                "kind": "scope_record",
                "content_type": "application/pdf",
                "size_bytes": len(DOCUMENT),
                "sha256": hashlib.sha256(DOCUMENT).hexdigest(),
            },
        ),
    ),
    # --- fleet (U-03, VIG-147; el aislamiento exhaustivo de U-03 es de VIG-165). En este orden,
    # cada pasada bajo concesión deja el nodo listo para la siguiente: la zona se asigna y se
    # retira, el código se reemite (o re-alta desde revoked) y la revocación lo deja revocado.
    ("POST", "/plants/{plant_id}/nodes"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST", f"/plants/{i.plant}/nodes", json={"code": new_code("ND"), "zone_ids": []}
        ),
    ),
    ("POST", "/nodes/{node_id}/zones"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/nodes/{i.node}/zones", json={"zone_id": str(i.spare_zone)}),
    ),
    ("POST", "/nodes/{node_id}/zones/{zone_id}/unassignment"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/nodes/{i.node}/zones/{i.spare_zone}/unassignment",
            json={"reason_es": REASON},
        ),
    ),
    ("POST", "/nodes/{node_id}/enrollment-codes"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/nodes/{i.node}/enrollment-codes")
    ),
    ("GET", "/nodes/{node_id}/enrollment-attempts"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/nodes/{i.node}/enrollment-attempts")
    ),
    ("POST", "/nodes/{node_id}/revocation"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/nodes/{i.node}/revocation", json={"reason_es": REASON}),
    ),
    ("POST", "/nodes/{node_id}/decommission"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/nodes/{i.retired_node}/decommission", json={"reason_es": REASON}),
    ),
    # VIG-159: inventario (sin identificador, de la organización del contexto) y umbrales por
    # planta; el aislamiento exhaustivo de U-03 es de VIG-165.
    ("GET", "/fleet/nodes"): Case(Kind.OWN, lambda i: Call("GET", "/fleet/nodes")),
    ("GET", "/fleet/nodes/{node_id}"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/fleet/nodes/{i.node}")
    ),
    ("PUT", "/plants/{plant_id}/fleet-thresholds"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/plants/{i.plant}/fleet-thresholds",
            json={
                "queue_pending_threshold": 50,
                "queue_age_threshold_minutes": 15,
                "clock_drift_threshold_ms": 2_000,
            },
        ),
    ),
    ("GET", "/plants/{plant_id}/fleet-thresholds"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/plants/{i.plant}/fleet-thresholds")
    ),
    # VIG-162: la planta del cuerpo es la del alcance; un nodo de otra planta u organización
    # responde not_found (tests/integration/test_fleet_target_versions.py).
    ("POST", "/fleet/target-versions"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            "/fleet/target-versions",
            json={
                "plant_id": str(i.plant),
                "node_ids": [str(i.node)],
                "target_version": "1.0.0",
                "maintenance_window": {
                    "from": "2026-10-10T02:00:00.000Z",
                    "to": "2026-10-10T04:00:00.000Z",
                },
            },
        ),
    ),
    # VIG-161: alarmas de flota; con la planta de B como filtro, igual que inexistente.
    ("GET", "/fleet/alarms"): Case(
        Kind.RESOURCE, lambda i: Call("GET", "/fleet/alarms", params={"plant_id": str(i.plant)})
    ),
    ("GET", "/zones/{zone_id}/gates"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/gates")
    ),
    # --- Rutas del contrato (``node_route``; TASK-223): con el certificado de un nodo de A, la
    # organización, la planta, el nodo o la zona de B responden ``node_zone_mismatch``. Sus pruebas
    # con base están en tests/integration/test_fleet_heartbeat.py y
    # test_fleet_zone_catalog_route.py; la cobertura exhaustiva de U-03 la completa TASK-228
    # (VIG-165).
    ("POST", "/api/nodes/heartbeats"): Case(
        Kind.NODE,
        lambda i: Call(
            "POST",
            "/api/nodes/heartbeats",
            json={
                "organization_id": str(i.organization),
                "plant_id": str(i.plant),
                "node_id": str(i.node),
            },
        ),
    ),
    ("GET", "/api/nodes/zones/{zone_id}/catalog"): Case(
        Kind.NODE, lambda i: Call("GET", f"/api/nodes/zones/{i.zone}/catalog")
    ),
    # VIG-162: la organización, la planta o el nodo de B en el cuerpo → node_zone_mismatch antes
    # del esquema (tests/integration/test_fleet_target_versions.py).
    ("POST", "/api/nodes/update-results"): Case(
        Kind.NODE,
        lambda i: Call(
            "POST",
            "/api/nodes/update-results",
            json={
                "organization_id": str(i.organization),
                "plant_id": str(i.plant),
                "node_id": str(i.node),
            },
        ),
    ),
    ("POST", "/zones/{zone_id}/gates/mounting/scope-record"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/zones/{i.zone}/gates/mounting/scope-record",
            json={
                "scope_text_es": "Se observa la celda de prensado durante el turno",
                "cameras": [
                    {
                        "camera_id": str(i.label),
                        "framing_description_es": "Encuadre cenital de la celda",
                        "reference_marker": True,
                    }
                ],
                "blur_verification": {"declared": True, "capture_document_ref": _document_ref(i)},
            },
        ),
    ),
    ("POST", "/zones/{zone_id}/gates/usage/approval-without-agreement"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/zones/{i.zone}/gates/usage/approval-without-agreement",
            json={"reason_es": REASON},
        ),
    ),
    ("POST", "/zones/{zone_id}/gates/{gate}/revocation"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST", f"/zones/{i.zone}/gates/mounting/revocation", json={"reason_es": REASON}
        ),
    ),
    ("POST", "/plants/{plant_id}/policy"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/plants/{i.plant}/policy",
            json={
                "version": 1,
                "signed_at": _stamp(T0),
                "signed_by_display_name": "Gerencia de la planta",
                "legal_opinion_reference": "Concepto jurídico CJ-1",
                "criteria_summary_es": "Resumen sintético de los criterios",
                "document_ref": _document_ref(i, "plant_policy"),
            },
        ),
    ),
    ("GET", "/plants/{plant_id}/policy"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/plants/{i.plant}/policy")
    ),
    # VIG-148: catálogo de la zona, estándares, parámetros y regresión (la zona de cada
    # organización tiene su versión 1, ``Isolation.catalog``).
    ("GET", "/zones/{zone_id}/catalog"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/catalog")
    ),
    ("GET", "/zones/{zone_id}/catalog/versions"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/catalog/versions")
    ),
    ("GET", "/zones/{zone_id}/catalog/versions/{catalog_version}"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/catalog/versions/1")
    ),
    ("PUT", "/zones/{zone_id}/catalog/single-occupancy"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/zones/{i.zone}/catalog/single-occupancy",
            json={"single_occupancy": True, "reason_es": REASON},
        ),
    ),
    ("POST", "/zones/{zone_id}/standards"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/zones/{i.zone}/standards", json=_standard_body()),
    ),
    ("POST", "/zones/{zone_id}/standards/{standard_id}/versions"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/zones/{i.zone}/standards/{i.label}/versions",
            json={"changes": {"title_es": "Coexistencia revisada"}, "reason_es": REASON},
        ),
    ),
    ("POST", "/zones/{zone_id}/standards/{standard_id}/retirement"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/zones/{i.zone}/standards/{i.label}/retirement",
            json={"reason_es": REASON, "effective_from": _stamp(T0)},
        ),
    ),
    ("PUT", "/zones/{zone_id}/cameras"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/zones/{i.zone}/cameras",
            json={"cameras": [_camera_body(i.label)], "reason_es": REASON},
        ),
    ),
    # O-70: la referencia guardada de cada cámara, con el mismo permiso que su escritura.
    ("GET", "/zones/{zone_id}/cameras"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/cameras")
    ),
    ("PUT", "/zones/{zone_id}/minimum-coverage"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/zones/{i.zone}/minimum-coverage",
            json={"required_count": 1, "required_camera_ids": [], "reason_es": REASON},
        ),
    ),
    ("PUT", "/zones/{zone_id}/signals"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT", f"/zones/{i.zone}/signals", json={"signals": [], "reason_es": REASON}
        ),
    ),
    ("PUT", "/zones/{zone_id}/process-context"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/zones/{i.zone}/process-context",
            json={"before_ms": 30_000, "variables": [], "reason_es": REASON},
        ),
    ),
    ("PUT", "/zones/{zone_id}/thresholds"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/zones/{i.zone}/thresholds",
            json={"review": 0.4, "publication": 0.8, "reason_es": REASON},
        ),
    ),
    ("PUT", "/zones/{zone_id}/windows"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT", f"/zones/{i.zone}/windows", json={"episode": {}, "reason_es": REASON}
        ),
    ),
    # A-141 (R-13): las zonas del alcance de la sesión, sin identificador: nunca las de B.
    ("GET", "/zones/standing"): Case(Kind.OWN, lambda i: Call("GET", "/zones/standing")),
    ("GET", "/zones/{zone_id}/regression"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/regression")
    ),
    ("POST", "/zones/{zone_id}/framing-recaptures"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/zones/{i.zone}/framing-recaptures",
            json={"camera_id": str(i.label), "captured_at": _stamp(T0), "reason_es": REASON},
        ),
    ),
    # VIG-149: política de firmantes, acuerdo de uso (la zona de cada organización tiene uno
    # pendiente, ``Isolation.agreement``) y transparencia.
    ("PUT", "/plants/{plant_id}/signatory-policy"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "PUT",
            f"/plants/{i.plant}/signatory-policy",
            json={"required_roles": ["coordinator_sst", "copasst"], "minimum": 3},
        ),
    ),
    ("GET", "/plants/{plant_id}/signatory-policy"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/plants/{i.plant}/signatory-policy")
    ),
    ("POST", "/zones/{zone_id}/use-agreements"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/zones/{i.zone}/use-agreements",
            json={
                "signatories": [
                    {"role": "coordinator_sst", "user_id": str(i.user)},
                    {"role": "copasst", "user_id": str(i.label)},
                    {"role": "plant_manager", "user_id": str(i.event)},
                ]
            },
        ),
    ),
    ("POST", "/use-agreements/{agreement_id}/confirmations"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/use-agreements/{i.agreement}/confirmations")
    ),
    ("POST", "/use-agreements/{agreement_id}/approval"): Case(
        Kind.RESOURCE, lambda i: Call("POST", f"/use-agreements/{i.agreement}/approval")
    ),
    ("GET", "/zones/{zone_id}/transparency"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/transparency")
    ),
    # VIG-150: sesión de walk-test (la zona de cada organización tiene una en curso,
    # ``Isolation.walk_test``, con un paso abierto).
    ("POST", "/zones/{zone_id}/walk-tests"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/zones/{i.zone}/walk-tests", json={"passes_per_cell": 3}),
    ),
    ("GET", "/zones/{zone_id}/walk-tests/current"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/walk-tests/current")
    ),
    ("POST", "/walk-tests/{session_id}/steps"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/walk-tests/{i.walk_test}/steps",
            json={"step_kind": "framing", "responsible_user_id": str(i.label)},
        ),
    ),
    ("POST", "/walk-tests/{session_id}/steps/{step_id}/close"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/walk-tests/{i.walk_test}/steps/{i.step}/close",
            # Una corrección sin marcas no cierra nada: el caso se puede repetir.
            json={"correction": {"reason_es": REASON}},
        ),
    ),
    ("POST", "/walk-tests/{session_id}/passes"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/walk-tests/{i.walk_test}/passes",
            json={"row_id": str(i.label), "result": "detected"},
        ),
    ),
    ("POST", "/walk-tests/{session_id}/reopen"): Case(
        Kind.RESOURCE,
        lambda i: Call("POST", f"/walk-tests/{i.walk_test}/reopen", json={"reason_es": REASON}),
    ),
    # VIG-154: prueba de oclusión de una cámara en la sesión de walk-test.
    ("POST", "/walk-tests/{session_id}/occlusion-tests"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/walk-tests/{i.walk_test}/occlusion-tests",
            json={
                "camera_id": str(i.label),
                "started_at": _stamp(T0),
                "ended_at": _stamp(T0 + timedelta(seconds=20)),
            },
        ),
    ),
    # VIG-158: acta de comisionamiento, muestras de exposición y reejecución por regresión.
    ("POST", "/walk-tests/{session_id}/close"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/walk-tests/{i.walk_test}/close",
            json={
                "signatures": [{"user_id": str(i.user)}],
                "installer_measurements": {"beacon_latency_ms_p95": 180, "baselines": []},
            },
        ),
    ),
    ("POST", "/walk-tests/{session_id}/exposure-samples"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST",
            f"/walk-tests/{i.walk_test}/exposure-samples",
            json={
                "pass_id": str(i.label),
                "fetched_at": _stamp(T0),
                "displayed_at": _stamp(T0 + timedelta(milliseconds=120)),
            },
        ),
    ),
    ("GET", "/commissioning-records/{record_id}"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/commissioning-records/{i.commissioning_record}")
    ),
    # VIG-160: el documento legible del acta, con el mismo alcance que el acta estructurada.
    ("GET", "/commissioning-records/{record_id}/document"): Case(
        Kind.RESOURCE,
        lambda i: Call("GET", f"/commissioning-records/{i.commissioning_record}/document"),
    ),
    ("POST", "/zones/{zone_id}/walk-tests/regression-rerun"): Case(
        Kind.RESOURCE,
        lambda i: Call(
            "POST", f"/zones/{i.zone}/walk-tests/regression-rerun", json={"passes_per_cell": 3}
        ),
    ),
    # --- fleet (VIG-152) ---
    ("GET", "/zones/{zone_id}/commissioning-clips"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.zone}/commissioning-clips")
    ),
    # TASK-573 (A-112): los episodios de la sombra, solo con commissioning.run; la zona de los
    # episodios sigue en commissioning (la de los recursos de U-04 ya está en productive).
    ("GET", "/zones/{zone_id}/episode-photos"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/zones/{i.episode_zone}/episode-photos")
    ),
    ("GET", "/episode-photos/{photo_id}/image"): Case(
        Kind.RESOURCE, lambda i: Call("GET", f"/episode-photos/{i.episode_photo}/image")
    ),
    # --- Rutas del contrato (VIG-152): con el certificado de un nodo de A, la zona o el clip de
    # B responden node_zone_mismatch (tests/integration/test_fleet_clip_uploads_localstack.py).
    ("POST", "/api/nodes/clip-uploads"): Case(
        Kind.NODE,
        lambda i: Call(
            "POST",
            "/api/nodes/clip-uploads",
            json={
                "clip_id": str(i.record),
                "camera_id": str(i.label),
                "zone_id": str(i.zone),
                "media_kind": "video",
                "content_type": "video/mp4",
                "sha256": "ab" * 32,
                "size_bytes": 1024,
                "duration_ms": 10_000,
                "purpose": "verification",
            },
        ),
    ),
    ("POST", "/api/nodes/clip-uploads/{clip_id}/confirmation"): Case(
        Kind.NODE, lambda i: Call("POST", f"/api/nodes/clip-uploads/{i.record}/confirmation")
    ),
    # --- Rutas de la ingesta (VIG-156): con el certificado de un nodo de A, la organización,
    # la planta, el nodo o la zona de B responden node_zone_mismatch antes del esquema, y una zona
    # de B nunca entra en ingest_rejected (tests/integration/test_fleet_ingest.py).
    **{
        ("POST", f"/api/nodes/{path}"): Case(
            Kind.NODE,
            lambda i, path=path: Call(
                "POST",
                f"/api/nodes/{path}",
                json={
                    "organization_id": str(i.organization),
                    "plant_id": str(i.plant),
                    "zone_id": str(i.zone),
                    "node_id": str(i.node),
                },
            ),
        )
        # TASK-572 (A-112): la foto del episodio, con la misma guarda antes del esquema.
        for path in ("findings", "detection-reviews", "observability-events", "episode-photos")
    },
    # VIG-151: el alta no lleva certificado; un código o una CSR (nombre común) de un nodo de B
    # nunca dan una credencial de B ni de A: enrollment_code_invalid o schema_invalid
    # (tests/integration/test_fleet_enrollment_flow.py). La rotación, con el certificado de A y el
    # node_id de B en el cuerpo, es schema_invalid en node_id.
    ("POST", "/api/nodes/enrollment"): Case(
        Kind.NODE,
        lambda i: Call(
            "POST",
            "/api/nodes/enrollment",
            json={
                "enrollment_code": "ABCDEFGHJKLM",
                "key_algorithm": "ecdsa_p256",
                "certificate_signing_request": _CSR_PLACEHOLDER,
                "server_certificate_signing_request": _CSR_PLACEHOLDER,
                "software_version": "1.4.0",
                "contract_version": "1.0.0",
                "hardware_fingerprint": "ab" * 32,
                "requested_at": "2026-10-05T12:00:00.000Z",
            },
        ),
    ),
    ("POST", "/api/nodes/credential-rotations"): Case(
        Kind.NODE,
        lambda i: Call(
            "POST",
            "/api/nodes/credential-rotations",
            json={
                "node_id": str(i.node),
                "certificate_signing_request": _CSR_PLACEHOLDER,
                "server_certificate_signing_request": _CSR_PLACEHOLDER,
                "requested_at": "2026-10-05T12:00:00.000Z",
            },
        ),
    ),
    # --- platform ---
    ("POST", "/platform/dead-letter/{event_id}/{consumer}/replay"): Case(
        Kind.PROVIDER_ONLY,
        lambda i: Call("POST", f"/platform/dead-letter/{i.event}/notifications/replay"),
    ),
    ("POST", "/platform/keys/{purpose}/rotate"): Case(
        Kind.PROVIDER_ONLY, lambda i: Call("POST", "/platform/keys/checkpoint/rotate")
    ),
}
"""Los casos de U-02 y U-03."""

CASES: Final[dict[tuple[str, str], Case]] = {
    **_U02_U03_CASES,
    **dict(LAZ_CASES),
    **dict(M14_CASES),
}
"""Un caso por método y plantilla registrados (``uncovered`` lo exige). Los de U-04 viven en
``laz_cases.py`` (TASK-302); TASK-327 amplía el mundo y las comprobaciones compartidas, sin
modificar los casos de U-02/U-03. Los de M14 viven en ``m14_cases.py`` (TASK-620), con su siembra
en ``seed_m14_resources``: las demás tareas de M14 solo editan ese manifiesto."""

STRICT_NOT_FOUND: Final = frozenset(dict(LAZ_CASES)) | frozenset(dict(M14_CASES))
"""Rutas cuyo recurso ajeno responde exactamente ``not_found`` (U-04 y M14)."""


def test_the_u04_and_m14_cases_neither_repeat_nor_replace_a_route() -> None:
    keys = [key for key, _ in LAZ_CASES]
    m14 = [key for key, _ in M14_CASES]
    assert len(set(keys)) == len(keys)
    assert len(set(m14)) == len(m14)
    assert not set(keys) & set(_U02_U03_CASES)
    assert not set(m14) & (set(_U02_U03_CASES) | set(keys))
    assert len(CASES) == len(_U02_U03_CASES) + len(keys) + len(m14)


PROVIDER_SIDE_ONLY: Final = frozenset(
    {("POST", "/provider/concessions"), ("GET", "/provider/concessions")}
)
"""Clave de la columna, pero solo desde la proveedora sin concesión (A-46): bajo concesión,
``not_found`` tras su ``provider_query``."""

DENIED_UNDER_CONCESSION: Final = (
    frozenset({("POST", "/use-agreements/{agreement_id}/confirmations")})
    | LAZ_DENIED_UNDER_CONCESSION
)
"""La ruta se declara con ``transparency.read`` (en la columna), pero el servicio nunca deja
confirmar bajo concesión (BR-GOB-27, G-9; VIG-149): ``not_found`` tras su ``provider_query``,
con ``authorization_denied`` en la auditoría del cliente. Las de U-04 vienen de ``laz_cases.py``
(VIG-205)."""

STATEFUL_WRITES: Final[Mapping[tuple[str, str], str]] = {
    # La zona de B no tiene catálogo: los encuadres no son sus cámaras.
    ("POST", "/zones/{zone_id}/gates/mounting/scope-record"): "invalid_request",
    # La compuerta de montaje de B está pending: no hay nada que revocar.
    ("POST", "/zones/{zone_id}/gates/{gate}/revocation"): "conflict",
    # A-144: el montaje de B está pending: mounting_gate_pending.
    ("POST", "/zones/{zone_id}/gates/usage/approval-without-agreement"): "conflict",
    # El document_ref no corresponde a ninguna concesión de B.
    ("POST", "/plants/{plant_id}/policy"): "invalid_request",
    # La cámara del caso no es de la versión 1 sembrada en la zona de B (VIG-148).
    ("POST", "/zones/{zone_id}/framing-recaptures"): "invalid_request",
    # La planta de B no tiene política de firmantes: signatory_role_not_in_policy (VIG-149).
    ("POST", "/zones/{zone_id}/use-agreements"): "invalid_request",
    # El montaje de B está pending: mounting_gate_pending, la primera guarda (VIG-149).
    ("POST", "/use-agreements/{agreement_id}/approval"): "conflict",
    # VIG-150. El montaje de B está pending: mounting_gate_pending.
    ("POST", "/zones/{zone_id}/walk-tests"): "conflict",
    # El responsable del caso no es ningún usuario con alcance sobre la zona: el paso no se abre
    # (el instalador y los usuarios con alcance sí; ver la integración) y el caso se repite igual.
    ("POST", "/walk-tests/{session_id}/steps"): "invalid_request",
    # Corrección sin marcas: invalid_request, y el paso sigue abierto para la siguiente vuelta.
    ("POST", "/walk-tests/{session_id}/steps/{step_id}/close"): "invalid_request",
    # La fila del caso no está en la matriz (vacía) de la sesión de B.
    ("POST", "/walk-tests/{session_id}/passes"): "invalid_request",
    # La sesión de B está en curso: solo se reabre una incomplete.
    ("POST", "/walk-tests/{session_id}/reopen"): "conflict",
    # VIG-154. La cámara del caso no es del catálogo de la sesión de B: nada se escribe.
    ("POST", "/walk-tests/{session_id}/occlusion-tests"): "invalid_request",
    # VIG-158. La sesión de B tiene un paso abierto: steps_still_open, la primera guarda.
    ("POST", "/walk-tests/{session_id}/close"): "conflict",
    # El pase del caso no es de la sesión de B: catalog_pass_not_found.
    ("POST", "/walk-tests/{session_id}/exposure-samples"): "invalid_request",
    # La zona de B no tiene regresión pending: conflict sin detail_code.
    ("POST", "/zones/{zone_id}/walk-tests/regression-rerun"): "conflict",
}
"""Escrituras de la columna cuyo éxito depende del estado del recurso (VIG-146): un caso estático
no puede repetirlas con éxito (un acta exige catálogo, nodo y documentos subidos; una revocación,
una compuerta aprobada; una política, la versión siguiente). Bajo concesión basta que la ruta
autorice y llegue al negocio: el código de negocio de la tabla, nunca ``not_found``. El camino
completo del instalador bajo concesión está en ``tests/integration/test_catalog_gates.py`` y
``test_catalog_plant_policy.py``."""


def declared(routes: Sequence[BaseRoute]) -> dict[tuple[str, str], Any]:
    """Cada método y plantilla de ``routes`` con su declaración.

    Solo rutas de FastAPI: la documentación que añade ``build_openapi_app`` (``/docs``,
    ``/openapi.json``) no es una ruta de la aplicación, y ``check_routes`` no deja arrancar una
    aplicación con una ruta de otra clase.
    """
    found: dict[tuple[str, str], Any] = {}
    for route in iter_declared_routes(routes):
        if not route.is_api_route and not route.navigation_only:
            continue
        for method in route.methods:
            found[(method, route.path)] = route.declarations[0] if route.declarations else None
    return found


def uncovered(routes: Sequence[BaseRoute]) -> list[str]:
    """``MÉTODO /plantilla`` de cada ruta registrada sin caso de aislamiento en ``CASES``."""
    return sorted(f"{method} {path}" for method, path in set(declared(routes)) - set(CASES))


def _permission(app_routes: Sequence[BaseRoute], key: tuple[str, str]) -> str | None:
    declaration = declared(app_routes)[key]
    permission: str | None = declaration.permission
    return permission


# --- Cobertura del catálogo (sin base) -----------------------------------------------------------


def test_every_registered_route_has_its_isolation_case() -> None:
    missing = uncovered(build_openapi_app().routes)
    assert not missing, f"rutas sin caso de aislamiento en tests/isolation: {missing}"


def test_a_route_without_case_is_named() -> None:
    # Una ruta nueva (p. ej. de U-03) sin su caso: la verificación la nombra.
    async def probe(probe_id: uuid.UUID) -> dict[str, str]:  # pragma: no cover - no se llama
        return {}

    sonda = APIRoute(
        "/sonda/{probe_id}",
        probe,
        methods=["GET"],
        dependencies=[requires("hierarchy.read")],
    )
    routes = [*build_openapi_app().routes, sonda]
    assert uncovered(routes) == ["GET /sonda/{probe_id}"]
    with pytest.raises(AssertionError, match=r"GET /sonda/\{probe_id\}"):
        missing = uncovered(routes)
        assert not missing, f"rutas sin caso de aislamiento en tests/isolation: {missing}"


def test_contract_routes_are_in_the_catalog_and_need_their_case() -> None:
    # TASK-206: iter_declared_routes incluye las rutas declaradas con NodeRoute, así que
    # ``uncovered`` exige un caso por ruta del contrato (otra organización → node_zone_mismatch
    # o not_found) igual que por ruta de personas.
    # Desde VIG-162 (el resultado de actualización) se publican las diez y cada una tiene su caso;
    # sin el suyo, la ruta se nombra.
    contract = node_router(tuple(NodeRoute)).routes
    found = declared(contract)
    assert len(found) == len(NodeRoute)
    assert all(declaration.node is not None for declaration in found.values())
    assert set(found) <= set(declared(build_openapi_app().routes))
    assert uncovered(build_openapi_app().routes) == []
    without = {key: case for key, case in CASES.items() if key[1] != NodeRoute.UPDATE_RESULT.path}
    missing = sorted(f"{m} {p}" for m, p in set(declared(contract)) - set(without))
    assert missing == ["POST /api/nodes/update-results"]


def test_a_route_under_api_nodes_without_declaration_is_named_and_does_not_start() -> None:
    async def probe() -> dict[str, str]:  # pragma: no cover - no se llama
        return {}

    sonda = APIRoute("/api/nodes/sonda", probe, methods=["GET"])
    routes = [*build_openapi_app().routes, sonda]
    assert uncovered(routes) == ["GET /api/nodes/sonda"]
    registry = DetailCodeRegistry()
    registry.seal()
    problems = check_routes(routes, frozenset(), registry, docs_enabled=True)
    assert any("no declara node_route" in problem for problem in problems), problems


def test_cases_name_only_registered_routes_and_match_their_declaration() -> None:
    # Un caso de una ruta que ya no existe tampoco pasa: el catálogo no se queda viejo.
    routes = build_openapi_app().routes
    registered = declared(routes)
    stale = sorted(
        f"{method} {path}"
        for method, path in set(CASES) - set(registered)
        if path != "/{screen_path:path}"  # solo con un directorio de estáticos (fixture)
    )
    assert not stale, stale
    for key, case in CASES.items():
        if key not in registered:
            continue
        declaration = registered[key]
        if case.kind is Kind.PUBLIC:
            assert declaration.unauthenticated is not None, key
        elif case.kind is Kind.SESSION:
            assert declaration.session is not None, key
        elif case.kind is Kind.NODE:
            assert declaration.node is not None and case.call is not None, key
        else:
            assert declaration.permission is not None, key
            assert case.call is not None, key
        assert case.call is not None or case.why, key


U03_MODULES: Final = ("vigia_platform.catalog.", "vigia_platform.fleet.")
"""Los módulos de las rutas de personas de U-03 (``catalog`` y ``fleet``; TASK-228)."""
U03_NAMED: Final = frozenset(
    {
        ("POST", "/documents"),
        ("GET", "/zones/{zone_id}/commissioning-clips"),
        ("GET", "/zones/{zone_id}/transparency"),
        ("PUT", "/zones/{zone_id}/cameras"),
        ("PUT", "/zones/{zone_id}/minimum-coverage"),
        ("PUT", "/zones/{zone_id}/signals"),
        ("PUT", "/zones/{zone_id}/thresholds"),
        ("PUT", "/zones/{zone_id}/windows"),
        ("GET", "/commissioning-records/{record_id}/document"),
    }
)
"""Las rutas que TASK-228 nombra y que existen en ``main`` (el documento del acta, desde
VIG-160)."""


def u03_person_routes(routes: Sequence[BaseRoute]) -> set[tuple[str, str]]:
    """``(método, plantilla)`` de cada ruta de personas de ``catalog`` y ``fleet`` registrada."""
    found: set[tuple[str, str]] = set()
    for route in iter_declared_routes(routes):
        original = route.route
        if not isinstance(original, APIRoute):
            continue
        if not original.endpoint.__module__.startswith(U03_MODULES):
            continue
        if any(declaration.node is not None for declaration in route.declarations):
            continue
        found.update((method, route.path) for method in route.methods)
    return found


def test_every_u03_person_route_is_a_resource_or_own_case() -> None:
    # TASK-228: cada ruta de personas de U-03 (SCR-04, 05, 06, 07 y 16 más v1.5) tiene su caso
    # con identificador (RESOURCE) o de la organización del contexto (OWN), con su llamada.
    routes = u03_person_routes(build_openapi_app().routes)
    assert routes >= U03_NAMED, sorted(U03_NAMED - routes)
    assert len(routes) >= 48, len(routes)  # las de main el 2026-10-06; solo crece
    wrong = sorted(
        f"{method} {path}"
        for method, path in routes
        if (method, path) not in CASES
        or CASES[(method, path)].kind not in (Kind.RESOURCE, Kind.OWN)
        or CASES[(method, path)].call is None
    )
    assert not wrong, wrong


# --- Entorno ------------------------------------------------------------------------------------


class RejectingPasswords(UnusedPasswords):
    """La contraseña actual nunca coincide; cuenta las verificaciones."""

    def __init__(self) -> None:
        self.verified = 0

    async def verify(self, password: str, encoded: str) -> Any:
        self.verified += 1
        return VerifyResult(ok=False, needs_rehash=False)


@dataclass
class Organization:
    site: Site
    ids: Ids
    other_plant: Ids
    """Los mismos tipos de recurso en la segunda planta (para la concesión de una planta)."""
    sibling: Ids
    """Recursos U-04 reales en la zona hermana de la primera planta."""


class SwitchableProviderQueries:
    """``LedgerProviderQueryLedger`` que puede fallar a voluntad (A-48: fallo cerrado)."""

    def __init__(self, inner: LedgerProviderQueryLedger) -> None:
        self._inner = inner
        self.failing = False

    async def write_provider_query(
        self, context: Any, content: Mapping[str, str], plant_id: uuid.UUID | None
    ) -> None:
        if self.failing:
            raise RuntimeError("provider_query no disponible (sonda de A-48)")
        await self._inner.write_provider_query(context, content, plant_id)


@dataclass
class Isolation:
    env: LiveViewEnvironment
    client: httpx.AsyncClient
    app: Any
    writer: EscritorExpediente
    passwords: RejectingPasswords
    queries: SwitchableProviderQueries
    a: Organization = field(init=False)
    b: Organization = field(init=False)

    @property
    def authz(self) -> Any:
        return self.env.authz

    def run(self, awaitable: Any) -> Any:
        return self.env.run(awaitable)

    def fetch(self, sql: str, *args: Any) -> list[Any]:
        return self.env.fetch(sql, *args)

    def send(
        self, call: Call, cookie: SessionCookie, concession: uuid.UUID | None = None
    ) -> httpx.Response:
        # Dos peticiones reales nunca comparten el instante (la retirada de una zona exige
        # ``unassigned_at > assigned_at``, VIG-147), y la separación repone en los cubos del
        # límite de tasa más de lo que gasta cada petición (origen 20 por segundo, sesión 10,
        # NFR-NUC-25): con un milisegundo, el módulo agotaba las 1 200 del origen (VIG-217).
        self.env.clock.advance(REQUEST_SPACING_SECONDS)
        headers = dict(SAME_ORIGIN)
        headers["Cookie"] = f"{SESSION_COOKIE_NAME}={cookie.value}"
        if concession is not None:
            headers[CONCESSION_HEADER] = str(concession)
        response: httpx.Response = self.run(
            self.client.request(
                call.method, call.path, params=call.params, json=call.json, headers=headers
            )
        )
        return response

    # --- Altas ------------------------------------------------------------------------------

    def gate(self, site: Site, plant_id: uuid.UUID, zone_id: uuid.UUID) -> uuid.UUID:
        context = unit_context(site.organization_id, ActorUnit.U03, kind=ActorKind.SYSTEM)
        receipt = self.run(
            self.writer.write(
                context,
                "gate_state_changed",
                {
                    "zone_id": str(zone_id),
                    "plant_id": str(plant_id),
                    "gate": "use",
                    "status": "approved",
                    "resulting_mode": "productive",
                },
                occurred_at=T0,
            )
        )
        assert isinstance(receipt, Receipt), receipt
        return receipt.record_id

    def evidence(self, site: Site, plant_id: uuid.UUID, zone_id: uuid.UUID) -> uuid.UUID:
        record_id = self.gate(site, plant_id, zone_id)
        values = evidence_values(site.organization_id, plant_id, record_id, T0)
        values.update(
            zone_id=zone_id,
            storage_key=f"org/{site.organization_id}/plant/{plant_id}/zone/{zone_id}/clip.mp4",
            sha256=hashlib.sha256(CLIP).hexdigest(),
            size_bytes=len(CLIP),
        )
        admin = self.authz.sessions.admin

        async def insert() -> None:
            async with admin.transaction():
                await set_organization(admin, site.organization_id)
                await insert_evidence(admin, values)

        self.run(insert())
        evidence_id: uuid.UUID = values["evidence_id"]
        return evidence_id

    def label(self, site: Site, plant_id: uuid.UUID, zone_id: uuid.UUID) -> uuid.UUID:
        label_id = uuid7()
        self.env.execute(
            "INSERT INTO ledger.label (label_id, organization_id, plant_id, zone_id,"
            " source_record_id, subject_record_id, family, outcome, reason_category, labeled_at,"
            " labeled_by) VALUES ($1, $2, $3, $4, $5, $6, 'ppe_helmet', 'confirmed',"
            " 'observed', $7, $8)",
            label_id,
            site.organization_id,
            plant_id,
            zone_id,
            uuid7(),
            uuid7(),
            T0 + HOUR / 4,
            json.dumps({"kind": "user", "role": "coordinator_sst"}),
        )
        return label_id

    def dead_letter(self, organization_id: uuid.UUID, plant_id: uuid.UUID) -> uuid.UUID:
        event_id = uuid7()
        self.env.execute(
            "INSERT INTO shared.outbox_event (event_id, organization_id, plant_id, event_name,"
            " payload, correlation_id, created_at) VALUES ($1, $2, $3, 'security_alert', $4, $5,"
            " $6)",
            event_id,
            organization_id,
            plant_id,
            json.dumps({"alert_kind": "context_absent_attempt"}),
            uuid7(),
            self.authz.now(),
        )
        return event_id

    def catalog(
        self, site: Site, plant_id: uuid.UUID, zone_id: uuid.UUID, user_id: uuid.UUID
    ) -> None:
        """La versión 1 del catálogo de la zona (fila sintética: las rutas de lectura la leen tal
        cual; la publicación real está en ``tests/integration/test_catalog_routes.py``)."""
        payload = {
            "zone_id": str(zone_id),
            "version": 1,
            "cameras": [{"camera_id": str(uuid7()), "code": "CM-1"}],
            "standards": [],
        }
        self.env.execute(
            "INSERT INTO catalog.zone_catalog_version (organization_id, plant_id, zone_id,"
            " catalog_version, issued_at, issued_by, role_in_use, reason_es, changed_fields,"
            " payload, envelope, single_occupancy, aggregation_window_minutes, ledger_record_id)"
            " VALUES ($1, $2, $3, 1, $4, $5, 'administrator', $6, '{standards}', $7, $8, false,"
            " 60, $9)",
            site.organization_id,
            plant_id,
            zone_id,
            T0,
            user_id,
            REASON,
            json.dumps(payload),
            json.dumps({"payload": payload, "signature": "sintética"}),
            uuid7(),
        )

    def agreement(
        self, site: Site, plant_id: uuid.UUID, zone_id: uuid.UUID, user_id: uuid.UUID
    ) -> uuid.UUID:
        """Un acuerdo de uso ``pending_signatures`` de la zona (fila sintética; el alta real está
        en ``tests/integration/test_catalog_agreements.py``)."""
        agreement_id = uuid7()
        signatories = [
            {"role": role, "user_id": str(uuid7())}
            for role in ("coordinator_sst", "plant_manager", "copasst")
        ]
        self.env.execute(
            "INSERT INTO catalog.use_agreement (agreement_id, organization_id, plant_id, zone_id,"
            " signatories, created_by, created_at) VALUES ($1, $2, $3, $4, $5, $6, $7)",
            agreement_id,
            site.organization_id,
            plant_id,
            zone_id,
            json.dumps(signatories),
            user_id,
            T0,
        )
        return agreement_id

    def walk_test(
        self,
        site: Site,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        node_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Una sesión ``in_progress`` de la zona, sin filas, y un paso abierto (filas sintéticas;
        el flujo real está en ``tests/integration/test_catalog_walk_test.py``). Sus marcas son de
        la hora del reloj, así que no vence durante la prueba."""
        session_id, step_id = uuid7(), uuid7()
        now = self.authz.now()
        self.env.execute(
            "INSERT INTO catalog.walk_test_session (session_id, organization_id, plant_id, zone_id,"
            " node_id, catalog_version, kind, status, passes_per_cell, matrix_rows, started_at,"
            " last_activity_at) VALUES ($1, $2, $3, $4, $5, 1, 'initial', 'in_progress', 3, '[]',"
            " $6, $6)",
            session_id,
            site.organization_id,
            plant_id,
            zone_id,
            node_id,
            now,
        )
        self.env.execute(
            "INSERT INTO catalog.walk_test_step (step_id, organization_id, plant_id, session_id,"
            " step_kind, responsible_user_id, started_at) VALUES ($1, $2, $3, $4, 'framing', $5,"
            " $6)",
            step_id,
            site.organization_id,
            plant_id,
            session_id,
            user_id,
            now,
        )
        return session_id, step_id

    def commissioning_record(
        self,
        site: Site,
        plant_id: uuid.UUID,
        zone_id: uuid.UUID,
        node_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> uuid.UUID:
        """Un acta cerrada de la zona, con su sesión ``closed`` (filas sintéticas con la forma del
        acta; el cierre real está en ``tests/integration/test_catalog_close_record.py``)."""
        session_id, record_id = uuid7(), uuid7()
        self.env.execute(
            "INSERT INTO catalog.walk_test_session (session_id, organization_id, plant_id, zone_id,"
            " node_id, catalog_version, kind, status, passes_per_cell, matrix_rows, started_at,"
            " last_activity_at, closed_at, commissioning_record_id) VALUES ($1, $2, $3, $4, $5, 1,"
            " 'initial', 'closed', 3, '[]', $6, $6, $6, $7)",
            session_id,
            site.organization_id,
            plant_id,
            zone_id,
            node_id,
            T0,
            record_id,
        )
        latency = {
            "node_tranche": {
                "median_ms": None,
                "p95_ms": 180,
                "max_ms": None,
                "repetitions": None,
                "measured_by": "installer",
            },
            "platform_tranche": None,
            "exposure_tranche": None,
            "served_tranche": None,
            "not_measured": ["platform_tranche", "exposure_tranche", "served_tranche"],
            "indicative_sum_median_ms": None,
            "indicative_sum_p95_ms": 180,
            "indicative": True,
            "repetitions_counted": 100,
        }
        signature = {
            "user_id": str(user_id),
            "role_in_use": "coordinator_sst",
            "signed_at": _stamp(T0),
        }
        self.env.execute(
            "INSERT INTO catalog.commissioning_record (commissioning_record_id, organization_id,"
            " plant_id, zone_id, session_id, catalog_version, matrix_results,"
            " false_negatives_total, false_alarm_rate_observed, false_alarm_threshold, latency,"
            " installer_measurements, cameras_measured, occlusion_summary, total_hours,"
            " steps_summary, signatures, closed_at, ledger_record_id)"
            " VALUES ($1, $2, $3, $4, $5, 1, '[]', 0, 0, 0, $6, $7, '[]', '[]', 0, '[]', $8, $9,"
            " $10)",
            record_id,
            site.organization_id,
            plant_id,
            zone_id,
            session_id,
            json.dumps(latency),
            json.dumps({"beacon_latency_ms_p95": 180, "baselines": []}),
            json.dumps([signature]),
            T0,
            uuid7(),
        )
        return record_id

    def episode_photo(
        self, organization_id: uuid.UUID, plant_id: uuid.UUID
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Una zona nueva en ``commissioning`` con un episodio de la sombra con imagen sintética
        (TASK-573): ``(zona, foto)``."""
        zone_id, photo_id = uuid7(), uuid7()
        self.authz.add_zone(organization_id, plant_id, zone_id)
        data = jpeg(scan=photo_id.bytes)
        now = self.authz.now()
        self.env.execute(
            "INSERT INTO fleet.episode_photo (organization_id, photo_id, plant_id, zone_id,"
            " node_id, episode_id, segment_index, classified_as, family, standard_id,"
            " standard_version, max_confidence, started_at, ended_at, received_at, expires_at,"
            " camera_id, frame_at, width, height, size_bytes, sha256, blur_params_version, image,"
            " image_absent_reason, canonical_sha256, platform_record_id) VALUES ($1, $2, $3, $4,"
            " $5, $6, 0, 'finding', 'coexistence', $7, 1, 0.9, $8, $8, $8,"
            " $8::timestamptz + interval '30 days', $9, $8, 320, 240, $10, $11, 'blur-v1', $12,"
            " NULL, $13, $14)",
            organization_id,
            photo_id,
            plant_id,
            zone_id,
            uuid7(),
            uuid7(),
            uuid7(),
            now,
            uuid7(),
            len(data),
            hashlib.sha256(data).hexdigest(),
            data,
            hashlib.sha256(photo_id.bytes).hexdigest(),
            uuid7(),
        )
        return zone_id, photo_id

    def resources(self, site: Site, plant_index: int) -> Ids:
        """Un recurso de cada tipo en la planta ``plant_index`` de ``site`` (filas reales)."""
        authz = self.authz
        organization_id = site.organization_id
        plant_id = list(site.plants)[plant_index]
        zone_id = site.plants[plant_id][0]
        node_id = self.env.add_node(organization_id, plant_id, url=LIVE_VIEW_URL)
        self.env.assign_node(organization_id, plant_id, zone_id, node_id)
        user_id = authz.add_user(organization_id)
        assignment_id = authz.assign(
            organization_id, user_id, Role.COORDINATOR_SST, ScopeLevel.PLANT, plant_id
        )
        concession_id = authz.add_concession(
            organization_id,
            authz.add_provider_user(),
            level=ScopeLevel.PLANT,
            scope_id=plant_id,
            granted_at=authz.now() - HOUR,
        )
        evidence_id = self.evidence(site, plant_id, zone_id)
        (record,) = self.fetch(
            "SELECT record_id FROM ledger.evidence WHERE evidence_id = $1", evidence_id
        )
        label_id = self.label(site, plant_id, zone_id)
        spare_zone = uuid7()
        authz.add_zone(organization_id, plant_id, spare_zone)
        fleet_node = self.fleet_node(organization_id, plant_id, user_id, revoked=False)
        retired_node = self.fleet_node(organization_id, plant_id, user_id, revoked=True)
        self.catalog(site, plant_id, zone_id, user_id)
        walk_test_id, step_id = self.walk_test(site, plant_id, zone_id, node_id, user_id)
        episode_zone, episode_photo = self.episode_photo(organization_id, plant_id)
        laz = seed_laz_resources(
            self,
            Ids(
                organization=organization_id,
                plant=plant_id,
                zone=zone_id,
                user=user_id,
                assignment=assignment_id,
                concession=concession_id,
                record=record["record_id"],
                evidence=evidence_id,
                event=self.dead_letter(organization_id, plant_id),
                label=label_id,
                node=fleet_node,
                spare_zone=spare_zone,
                retired_node=retired_node,
                agreement=self.agreement(site, plant_id, zone_id, user_id),
                walk_test=walk_test_id,
                step=step_id,
                commissioning_record=self.commissioning_record(
                    site, plant_id, zone_id, node_id, user_id
                ),
                episode_zone=episode_zone,
                episode_photo=episode_photo,
            ),
        )
        return seed_m14_resources(self, laz)

    def fleet_node(
        self, organization_id: uuid.UUID, plant_id: uuid.UUID, user_id: uuid.UUID, *, revoked: bool
    ) -> uuid.UUID:
        """Un nodo con ficha de flota: ``declared``, o ``revoked`` con su motivo."""
        node_id = self.env.add_node(
            organization_id, plant_id, status="revoked" if revoked else "declared"
        )
        self.env.execute(
            "INSERT INTO fleet.node_fleet_record (node_id, organization_id, plant_id, declared_at,"
            " declared_by, revoked_at, revocation_reason_es) VALUES ($1, $2, $3, $4, $5,"
            " CASE WHEN $6::boolean THEN $4::timestamptz END,"
            " CASE WHEN $6::boolean THEN $7 END)",
            node_id,
            organization_id,
            plant_id,
            T0,
            user_id,
            revoked,
            REASON,
        )
        return node_id

    def organization(self) -> Organization:
        site = self.authz.add_site(plants=2, zones_per_plant=1)
        own, other = self.resources(site, 0), self.resources(site, 1)
        self.gate(site, own.plant, own.spare_zone)
        self.catalog(site, own.plant, own.spare_zone, own.user)
        sibling = seed_laz_resources(
            self,
            replace(
                Ids.missing(),
                organization=own.organization,
                plant=own.plant,
                zone=own.spare_zone,
                user=own.user,
                node=own.node,
            ),
        )
        return Organization(site, own, other, sibling)

    # --- Personas ---------------------------------------------------------------------------

    def person(self, organization_id: uuid.UUID, *roles: Role) -> tuple[uuid.UUID, SessionCookie]:
        """Una persona con ``roles`` de nivel organización y su sesión."""
        user_id = self.authz.add_user(organization_id)
        for role in roles:
            self.authz.assign(organization_id, user_id, role)
        cookie: SessionCookie = self.authz.open_session(organization_id, user_id)
        return user_id, cookie

    def member(self, organization_id: uuid.UUID, *roles: Role) -> SessionCookie:
        return self.person(organization_id, *roles)[1]

    def installer(self) -> tuple[uuid.UUID, SessionCookie]:
        user_id = self.authz.add_provider_user()
        cookie = self.authz.open_session(self.authz.provider_organization_id, user_id)
        return user_id, cookie

    # --- Huellas ------------------------------------------------------------------------------

    def fingerprint(self, organization_id: uuid.UUID) -> dict[str, str]:
        """Huella de cada tabla con ``organization_id`` (filas de la organización, superusuario)."""
        tables = self.fetch(
            "SELECT DISTINCT n.nspname || '.' || c.relname AS name"
            " FROM pg_catalog.pg_attribute AS a"
            " JOIN pg_catalog.pg_class AS c ON c.oid = a.attrelid"
            " JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace"
            " WHERE n.nspname IN ('identity', 'ledger', 'shared', 'catalog', 'fleet',"
            " 'loop', 'accreditation', 'notifications')"
            " AND a.attname = 'organization_id' AND NOT a.attisdropped"
            " AND c.relkind IN ('r', 'p') AND NOT c.relispartition"
        )
        prints: dict[str, str] = {}
        for row in tables:
            name = row["name"]
            (digest,) = self.fetch(
                "SELECT count(*)::text || ':' || coalesce(md5(string_agg(to_jsonb(t)::text,"  # noqa: S608
                f" '|' ORDER BY to_jsonb(t)::text)), '') AS d FROM {name} AS t"
                " WHERE organization_id = $1",
                organization_id,
            )
            prints[name] = digest["d"]
        return prints

    def provider_queries(self, organization_id: uuid.UUID, concession_id: uuid.UUID) -> list[Any]:
        return [
            json.loads(row["content_json"])
            for row in self.fetch(
                "SELECT content_json FROM ledger.ledger_record WHERE organization_id = $1"
                " AND record_type = 'provider_query' ORDER BY chain_sequence",
                organization_id,
            )
            if json.loads(row["content_json"])["concession_id"] == str(concession_id)
        ]

    def concession_audit(self, organization_id: uuid.UUID, concession_id: uuid.UUID) -> list[Any]:
        return self.fetch(
            "SELECT operation, outcome FROM shared.audit_entry WHERE organization_id = $1"
            " AND actor_concession_id = $2 ORDER BY chain_sequence",
            organization_id,
            concession_id,
        )

    def audit_operations(self, organization_id: uuid.UUID, operation: str) -> int:
        (row,) = self.fetch(
            "SELECT count(*) AS n FROM shared.audit_entry WHERE organization_id = $1"
            " AND operation = $2",
            organization_id,
            operation,
        )
        return int(row["n"])


@pytest.fixture(scope="module")
def isolation(postgres_endpoint: PostgresEndpoint) -> Iterator[Isolation]:
    # La RLS de las concesiones compara la vigencia con la hora de la base (nuc_0009): el reloj
    # simulado arranca en ella antes del alta de las claves de firma, que así no caducan (VIG-135).
    with live_view_environment(postgres_endpoint, "route_isolation", at_database_time=True) as env:
        authz = env.authz
        sessions = authz.sessions
        registry = RecordTypeRegistry()
        # Los tipos que escriben las rutas de la flota (VIG-147) mandan sobre las versiones de
        # prueba de la cobertura (``node_communication_state_changed``).
        fleet_types = RecordTypeRegistry()
        register_fleet_record_types(fleet_types)
        fleet_names = {compiled.record_type for compiled in fleet_types.latest()}
        for definition in (
            *U02_RECORD_TYPES,
            *(d for d in COVERAGE_TYPES if d.record_type not in fleet_names),
            *ADMISSION_TYPES,
            # Todas las versiones, en orden (``ingest_rejected`` está en la 1 y la 2, VIG-457).
            *(compiled.definition for compiled in fleet_types.all_versions()),
        ):
            registry.register(definition)
        register_loop_record_types(registry)
        register_accreditation_record_types(registry)
        # Los eventos de la revocación y la baja de un nodo (VIG-147), además de los de U-02.
        events = OutboxCatalog()
        register_u02_event_types(events.event_types)
        register_fleet_event_types(events.event_types)
        register_loop_event_types(events.event_types)
        # Los eventos que publican las rutas de U-04 (laz_cases.py, desde TASK-317).
        for register_laz_events in LAZ_EVENT_REGISTRARS:
            register_laz_events(events.event_types)

        async def synchronize() -> None:
            system = unit_context(uuid.uuid4(), ActorUnit.U02, kind=ActorKind.SYSTEM)
            async with sessions.database.transaction(system) as transaction:
                await save_record_types(transaction, registry)
                await events.synchronize(SqlOutboxCatalogStore(transaction), sessions.clock)
            registry.seal()

        env.run(synchronize())
        storage = StubEvidenceStorage()
        free_text = production_free_text()
        writer = EscritorExpediente(
            database=sessions.database,
            registry=registry,
            free_text=free_text,
            evidence=EvidenceVerifier(storage, env.clock),
            outbox=Outbox(events, env.clock),
            clock=env.clock,
        )
        provider = authz.provider_organization_id
        deps = IdentityDependencies(
            database=sessions.database,
            writer=writer,
            audit=sessions.audit,
            outbox=sessions.outbox,
            authorizer=authz.authorizer,
            free_text=free_text,
            clock=sessions.clock,
            provider_organization_id=provider,
        )
        pool = CpuPool(sessions.clock, max_workers=1)
        store = PostgresSessionStore(sessions.database, sessions.audit, sessions.outbox)
        second_factor = SecondFactorService(
            PostgresSecondFactorStore(sessions.database, sessions.audit),
            EnvelopeCipher(FakeKms(), "alias/vigia-secrets", sessions.clock),
            pool,
            sessions.clock,
        )
        passwords = RejectingPasswords()
        identity = IdentityHttp(
            login=LoginService(
                store=store,
                sessions=store,
                passwords=UnusedPasswords(),
                second_factor=second_factor,
                contexts=authz.contexts,
                clock=sessions.clock,
                provider_organization_id=provider,
                origin_key=ORIGIN_KEY,
            ),
            sessions=SessionService(store, authz.contexts, sessions.clock),
            invitations=InvitationService(
                deps,
                contexts=authz.contexts,
                passwords=FakeActivationPasswords(),
                second_factor=FakeActivationSecondFactor(),
            ),
            privacy_notice=PrivacyNoticeService(deps),
            passwords=PasswordChangeService(
                database=sessions.database,
                audit=sessions.audit,
                passwords=passwords,
                throttle=store,
                contexts=authz.contexts,
                clock=sessions.clock,
            ),
            me=MeService(
                sessions.database, contexts=authz.contexts, provider_organization_id=provider
            ),
            provider_organization_id=provider,
            users=UserService(deps, senders=EmailSenderRegistry(), link_base=LINK_BASE),
            roles=RoleService(deps),
            second_factor_reset=SecondFactorResetService(deps, second_factor),
            hierarchy=HierarchyService(deps),
            organization=OrganizationSettingsService(deps),
            concessions=ConcessionService(
                store=PostgresConcessionStore(database=sessions.database, audit=sessions.audit),
                writer=writer,
                authorizer=authz.authorizer,
                contexts=authz.contexts,
                clock=sessions.clock,
            ),
        )
        signing = SigningService(
            provider_organization_id=provider,
            store=env.store,
            secrets=env.secrets,
            events=env.events,
            clock=env.clock,
            environment=ENVIRONMENT,
        )
        env.run(signing.start())
        checkpoints = CheckpointService(
            store=SqlCheckpointStore(
                database=sessions.database,
                writer=writer,
                audit=sessions.audit,
                outbox=sessions.outbox,
            ),
            signer=signing,
            clock=env.clock,
        )
        ledger = LedgerHttp(
            reader=LectorExpediente(database=sessions.database, audit=sessions.audit),
            evidence=EvidenceService(
                database=sessions.database, audit=sessions.audit, storage=storage
            ),
            labels=LabelService(database=sessions.database, audit=sessions.audit),
            coverage=CoverageService(database=sessions.database, audit=sessions.audit),
            integrity_results=SqlIntegrityResults(database=sessions.database),
            integrity_requests=IntegrityRequests(
                database=sessions.database, outbox=sessions.outbox, clock=env.clock
            ),
            checkpoints=checkpoints,
            live_view=env.service(),
            authorizer=authz.authorizer,
            provider_organization_id=provider,
        )
        platform = PlatformHttp(
            signing=signing,
            dead_letter=DeadLetterReplay(
                database=sessions.database,
                authorizer=authz.authorizer,
                audit=sessions.audit,
                clock=env.clock,
            ),
            operators=authz.contexts,
            authorizer=authz.authorizer,
            audit=sessions.audit,
            provider_organization_id=provider,
        )
        queries = SwitchableProviderQueries(LedgerProviderQueryLedger(writer))
        documents = DocumentService(
            database=sessions.database,
            audit=sessions.audit,
            authorizer=authz.authorizer,
            store=DocumentObjectStore(StubDocumentStorage()),
            clock=env.clock,
        )
        catalog_repository = PostgresCatalogRepository(sessions.database)
        policy_repository = PostgresPlantPolicyRepository(sessions.database)
        agreement_repository = PostgresAgreementRepository()
        gates = GateService(
            repository=PostgresGateRepository(sessions.database),
            catalog=catalog_repository,
            agreements=agreement_repository,
            database=sessions.database,
            writer=writer,
            authorizer=authz.authorizer,
            audit=sessions.audit,
            free_text=free_text,
            signer=signing,
            clock=env.clock,
        )
        occlusions = OcclusionService(
            repository=PostgresOcclusionRepository(),
            sessions=PostgresWalkTestRepository(),
            catalog=catalog_repository,
            gates=gates,
            reader=LectorExpediente(database=sessions.database, audit=sessions.audit),
            database=sessions.database,
            writer=writer,
            free_text=free_text,
            clock=sessions.clock,
        )
        admissions = AdmissionService(
            repository=PostgresAdmissionRepository(sessions.database),
            database=sessions.database,
            writer=writer,
            authorizer=authz.authorizer,
            audit=sessions.audit,
            free_text=free_text,
            clock=sessions.clock,
        )
        regression = RegressionService(
            repository=PostgresRegressionRepository(sessions.database),
            catalog=catalog_repository,
            database=sessions.database,
            writer=writer,
            authorizer=authz.authorizer,
            audit=sessions.audit,
            free_text=free_text,
            clock=sessions.clock,
        )
        publication = CatalogPublicationService(
            repository=catalog_repository,
            database=sessions.database,
            writer=writer,
            authorizer=authz.authorizer,
            audit=sessions.audit,
            free_text=free_text,
            admissions=admissions,
            signer=signing,
            clock=sessions.clock,
            regression_marker=regression,
        )
        walk_tests = WalkTestService(
            repository=PostgresWalkTestRepository(),
            catalog=catalog_repository,
            gates=gates,
            nodes=HierarchyService(deps),
            identity=HierarchyService(deps, lookups=authz.contexts),
            database=sessions.database,
            writer=writer,
            audit=sessions.audit,
            free_text=free_text,
            clock=sessions.clock,
            occlusions=occlusions,
        )
        # VIG-158: el acta, sus muestras y la reejecución; el depósito responde head_object.
        commissioning_records = PostgresCommissioningRecordRepository()
        records = CloseRecordService(
            repository=commissioning_records,
            sessions=PostgresWalkTestRepository(),
            occlusion_tests=PostgresOcclusionRepository(),
            occlusions=occlusions,
            regressions=PostgresRegressionRepository(sessions.database),
            catalog=catalog_repository,
            fleet=PostgresCommissioningQueries(),
            clips=ClipObjectStore(storage),  # type: ignore[arg-type]
            gates=gates,
            identity=HierarchyService(deps, lookups=authz.contexts),
            database=sessions.database,
            writer=writer,
            audit=sessions.audit,
            free_text=free_text,
            clock=sessions.clock,
        )
        exposures = ExposureService(
            repository=commissioning_records,
            sessions=PostgresWalkTestRepository(),
            gates=gates,
            database=sessions.database,
            clock=sessions.clock,
        )
        reruns = RegressionRerunService(
            walk_tests=walk_tests,
            regressions=PostgresRegressionRepository(sessions.database),
            database=sessions.database,
        )
        app = World(clock=sessions.clock).app(
            units=None,
            permissions=None,
            runtime={
                # La tasa no es el asunto de este archivo (lo es de test_rate_limit.py): el
                # catálogo completo, con el reloj simulado avanzando 1 ms por petición, pasa del
                # cubo por origen en un solo minuto simulado (VIG-223, al sumar rutas de U-04).
                "rate_limiter": UnlimitedRateLimiter(),
                "sessions": authz.contexts,
                "authorizer": ContextAuthorizer(
                    audit=authz.audit,
                    provider_organization_id=provider,
                    provider_queries=queries,
                    clock=sessions.clock,
                ),
                "identity": identity,
                "ledger": ledger,
                "platform": platform,
                "state": {
                    CATALOG_STATE_KEY: CatalogHttp(
                        admissions=admissions,
                        catalog=publication,
                        regression=regression,
                        documents=documents,
                        gates=gates,
                        scope_records=ScopeRecordService(
                            gates=gates,
                            records=PostgresScopeRecordRepository(sessions.database),
                            catalog=catalog_repository,
                            policies=policy_repository,
                            documents=documents,
                            nodes=HierarchyService(deps),
                            writer=writer,
                            free_text=free_text,
                        ),
                        plant_policies=PlantPolicyService(
                            repository=policy_repository,
                            documents=documents,
                            database=sessions.database,
                            writer=writer,
                            authorizer=authz.authorizer,
                            audit=sessions.audit,
                            free_text=free_text,
                            clock=sessions.clock,
                        ),
                        signatory_policies=SignatoryPolicyService(
                            repository=agreement_repository,
                            plants=policy_repository,
                            database=sessions.database,
                            authorizer=authz.authorizer,
                            audit=sessions.audit,
                            clock=sessions.clock,
                        ),
                        agreements=AgreementService(
                            repository=agreement_repository,
                            gates=gates,
                            documents=documents,
                            identity=HierarchyService(deps, lookups=authz.contexts),
                            database=sessions.database,
                            writer=writer,
                            authorizer=authz.authorizer,
                            clock=sessions.clock,
                        ),
                        usage_without_agreement=UsageWithoutAgreementService(  # A-144
                            repository=PostgresUsageApprovalRepository(),
                            agreements=agreement_repository,
                            gates=gates,
                            writer=writer,
                            clock=sessions.clock,
                        ),
                        transparency=TransparencyService(
                            repository=agreement_repository,
                            gates=gates,
                            catalog=catalog_repository,
                            database=sessions.database,
                            audit=sessions.audit,
                        ),
                        zone_standing=ZoneStandingService(
                            database=sessions.database,
                            authorizer=authz.authorizer,
                            audit=sessions.audit,
                            clock=sessions.clock,
                        ),
                        walk_tests=walk_tests,
                        occlusions=occlusions,
                        records=records,
                        exposures=exposures,
                        regression_reruns=reruns,
                        record_documents=RecordDocumentRenderer(pool=pool),
                    ),
                    FLEET_STATE_KEY: fleet_http(
                        FleetDependencies(
                            database=sessions.database,
                            writer=writer,
                            audit=sessions.audit,
                            authorizer=authz.authorizer,
                            free_text=free_text,
                            clock=sessions.clock,
                            identity=HierarchyService(deps),
                            nodes=PostgresNodeFleetStore(sessions.database),
                        ),
                        authz.provider_organization_id,
                    ),
                    # Los servicios de las rutas de U-04 (laz_cases.py, desde TASK-317).
                    **laz_state(
                        LazServices(
                            database=sessions.database,
                            authorizer=authz.authorizer,
                            audit=sessions.audit,
                            outbox=Outbox(events, env.clock),
                            clock=sessions.clock,
                            writer=writer,
                            free_text=free_text,
                        )
                    ),
                },
            },
            static_dir=STATIC,
            public_origin=ORIGIN,
        )
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=30.0
        )
        world = Isolation(env, client, app, writer, passwords, queries)
        try:
            world.a = world.organization()
            world.b = world.organization()
            yield world
        finally:
            env.run(client.aclose())
            pool.shutdown()


def _comparable(response: httpx.Response, own_trail_of: uuid.UUID | None = None) -> tuple[int, Any]:
    """Estado y cuerpo, sin ``correlation_id`` (lo único que cambia entre dos peticiones).

    Con ``own_trail_of``, sin las entradas de auditoría de esa persona (``Case.own_trail``).
    """
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text
    if isinstance(body, dict):
        body = {k: v for k, v in body.items() if k != "correlation_id"}
        if own_trail_of is not None and isinstance(body.get("items"), list):
            body["items"] = [
                item
                for item in body["items"]
                if not (isinstance(item, dict) and item["actor"]["id"] == str(own_trail_of))
            ]
    return response.status_code, body


def _mentions(
    response: httpx.Response, ids: Ids, own_trail_of: uuid.UUID | None = None
) -> list[str]:
    text = json.dumps(_comparable(response, own_trail_of)[1])
    return [str(value) for value in ids.values() if str(value) in text]


def _with_key(isolation: Isolation, kinds: set[Kind]) -> list[tuple[tuple[str, str], Case]]:
    return [
        (key, case)
        for key, case in CASES.items()
        if case.kind in kinds and key in declared(isolation.app.routes)
    ]


def _call(case: Case, ids: Ids) -> Call:
    assert case.call is not None
    return case.call(ids)


def _code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("code") if isinstance(body, dict) else None


# --- PR-NUC-01: el contexto de A contra los recursos de B ---------------------------------------


@pytest.mark.integration
def test_the_fixture_app_registers_exactly_the_cataloged_routes(isolation: Isolation) -> None:
    # La aplicación de la prueba es la de producción: mismas rutas que el catálogo, ninguna menos.
    assert uncovered(isolation.app.routes) == []
    assert set(declared(isolation.app.routes)) == set(CASES)


@pytest.mark.integration
def test_laz_resource_cases_reach_existing_owned_resources(isolation: Isolation) -> None:
    """Antivacuidad: cada recurso conocido de A/B existe también para su dueño.

    Las escrituras dependientes del estado pueden llegar a un rechazo de negocio explícito,
    nunca se acepta un 404, un error de esquema genérico ni un fallo de infraestructura.
    """
    failures = []
    for organization in (isolation.a, isolation.b):
        for ids in (organization.ids, organization.sibling, organization.other_plant):
            for role in (Role.ADMINISTRATOR, Role.COORDINATOR_SST):
                isolation.authz.assign(ids.organization, ids.user, role)
            cookie = isolation.authz.open_session(ids.organization, ids.user)
            for key, case in LAZ_CASES:
                if case.kind is not Kind.RESOURCE:
                    continue
                response = isolation.send(_call(case, ids), cookie)
                expected = LAZ_OWN_BUSINESS_RESPONSES.get(key)
                if expected is not None:
                    body = response.json()
                    actual = (response.status_code, body.get("code"), body.get("detail_code"))
                    if actual != expected:
                        failures.append(f"{key}: {actual} != {expected}")
                    if "/exports/" in key[1]:
                        assert body.get("export_state") == "requested", response.text
                elif not 200 <= response.status_code < 300:
                    failures.append(f"{key}: {response.status_code} {response.text}")
    assert not failures, "\n".join(failures)


@pytest.mark.integration
def test_pr_nuc_01_a_known_resource_of_b_answers_exactly_like_a_missing_one(
    isolation: Isolation,
) -> None:
    a, b = isolation.a, isolation.b
    actor_id, actor = isolation.person(
        a.site.organization_id, Role.ADMINISTRATOR, Role.COORDINATOR_SST
    )
    failures: list[str] = []
    for (method, path), case in _with_key(isolation, {Kind.RESOURCE, Kind.PROVIDER_ONLY}):
        trail = actor_id if case.own_trail else None
        before = isolation.fingerprint(b.ids.organization)
        foreign = isolation.send(_call(case, b.ids), actor)
        missing = isolation.send(_call(case, Ids.missing()), actor)
        changed = sorted(
            name
            for name, digest in isolation.fingerprint(b.ids.organization).items()
            if before[name] != digest
        )
        route = f"{method} {path}"
        if _comparable(foreign, trail) != _comparable(missing, trail):
            failures.append(f"{route}: {_comparable(foreign)} != {_comparable(missing)}")
        if foreign.status_code == 403 or _code(foreign) == "forbidden":
            failures.append(f"{route}: forbidden revela que el recurso existe")
        if (method, path) in STRICT_NOT_FOUND and _code(foreign) != "not_found":
            failures.append(f"{route}: recurso ajeno sin not_found: {foreign.text}")
        if _mentions(foreign, b.ids, trail):
            failures.append(f"{route}: devuelve identificadores de B {_mentions(foreign, b.ids)}")
        if changed:
            failures.append(f"{route}: cambió filas de B en {changed}")
    assert not failures, "\n".join(failures)


@pytest.mark.integration
def test_pr_nuc_01_routes_without_identifier_never_show_or_touch_b(isolation: Isolation) -> None:
    a, b = isolation.a, isolation.b
    actor = isolation.member(a.site.organization_id, Role.ADMINISTRATOR, Role.COORDINATOR_SST)
    failures: list[str] = []
    for (method, path), case in _with_key(isolation, {Kind.OWN, Kind.SESSION}):
        before = isolation.fingerprint(b.ids.organization)
        response = isolation.send(_call(case, a.ids), actor)
        changed = sorted(
            name
            for name, digest in isolation.fingerprint(b.ids.organization).items()
            if before[name] != digest
        )
        route = f"{method} {path}"
        if response.status_code >= 500:
            failures.append(f"{route}: {response.status_code} {response.text}")
        for ids in (b.ids, b.other_plant):
            if _mentions(response, ids):
                failures.append(
                    f"{route}: devuelve identificadores de B {_mentions(response, ids)}"
                )
        if changed:
            failures.append(f"{route}: cambió filas de B en {changed}")
    assert not failures, "\n".join(failures)


@pytest.mark.integration
def test_the_own_routes_do_show_the_organizations_own_resources(isolation: Isolation) -> None:
    # Sin esto, «no muestra nada de B» lo cumpliría también una ruta que no muestra nada.
    a = isolation.a
    actor = isolation.member(a.site.organization_id, Role.ADMINISTRATOR, Role.COORDINATOR_SST)
    users = isolation.send(Call("GET", "/users", params={"limit": "200"}), actor)
    assert users.status_code == 200, users.text
    assert str(a.ids.user) in users.text and str(a.other_plant.user) in users.text
    hierarchy = isolation.send(Call("GET", "/hierarchy"), actor)
    assert str(a.ids.plant) in hierarchy.text and str(a.other_plant.zone) in hierarchy.text
    record = isolation.send(Call("GET", f"/ledger/records/{a.ids.record}"), actor)
    assert record.status_code == 200, record.text
    concessions = isolation.send(Call("GET", "/concessions"), actor)
    assert str(a.ids.concession) in concessions.text


# --- PR-NUC-01 bajo concesión (BR-NUC-37, 38) ---------------------------------------------------


@dataclass
class Observed:
    response: httpx.Response
    queries: list[Any]
    audit: list[Any]


def _observe(
    isolation: Isolation, call: Call, cookie: SessionCookie, concession: uuid.UUID
) -> Observed:
    client = isolation.b.ids.organization
    queries = len(isolation.provider_queries(client, concession))
    audit = len(isolation.concession_audit(client, concession))
    response = isolation.send(call, cookie, concession)
    return Observed(
        response,
        isolation.provider_queries(client, concession)[queries:],
        isolation.concession_audit(client, concession)[audit:],
    )


@pytest.mark.integration
@pytest.mark.parametrize("level", [ScopeLevel.ORGANIZATION, ScopeLevel.PLANT])
def test_pr_nuc_01_under_concession_the_provider_installer_column_decides(
    isolation: Isolation, level: ScopeLevel
) -> None:
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(
        b.ids.organization,
        installer,
        level=level,
        scope_id=b.ids.plant if level is ScopeLevel.PLANT else None,
        granted_at=authz.now() - HOUR,
    )
    # Lo propio de la otra planta (la organización es la misma y sí puede aparecer).
    other_plant = replace(b.other_plant, organization=uuid7())
    failures: list[str] = []
    allowed_routes: list[str] = []
    for (method, path), case in _with_key(isolation, {Kind.RESOURCE, Kind.OWN, Kind.PROVIDER_ONLY}):
        route = f"{method} {path}"
        permission = _permission(isolation.app.routes, (method, path))
        in_column = permission in INSTALLER_KEYS
        expected_queries = 1 if in_column else 0
        own = _observe(isolation, _call(case, b.ids), cookie, concession)
        missing = _observe(isolation, _call(case, Ids.missing()), cookie, concession)
        for name, seen in (("propio", own), ("inexistente", missing)):
            documents = [(q["method"], q["resource"]) for q in seen.queries]
            if documents != [(method, path)] * expected_queries:
                failures.append(f"{route} ({name}): provider_query {documents}")
        denied_by_service = (method, path) in DENIED_UNDER_CONCESSION
        if in_column and (method, path) not in PROVIDER_SIDE_ONLY and not denied_by_service:
            allowed_routes.append(route)
            stateful = STATEFUL_WRITES.get((method, path))
            if stateful is not None:
                # Autorizó y llegó al negocio (no se escribe nada, así que no hay auditoría).
                if _code(own.response) != stateful:
                    failures.append(f"{route}: en la columna y responde {own.response.text}")
            elif not 200 <= own.response.status_code < 300:
                failures.append(f"{route}: en la columna y responde {own.response.text}")
            if stateful is None and not own.audit:
                failures.append(f"{route}: sin auditoría normal de la petición del proveedor")
            if case.kind is Kind.RESOURCE and _code(missing.response) != "not_found":
                failures.append(f"{route}: inexistente responde {missing.response.text}")
            if level is ScopeLevel.PLANT:
                # La otra planta del cliente: igual que inexistente (o ausente del listado).
                other = _observe(isolation, _call(case, b.other_plant), cookie, concession)
                if case.kind is Kind.RESOURCE and _comparable(other.response) != _comparable(
                    missing.response
                ):
                    failures.append(f"{route}: otra planta {_comparable(other.response)}")
                if _mentions(other.response, other_plant) or _mentions(own.response, other_plant):
                    failures.append(f"{route}: muestra la otra planta")
        else:
            if _comparable(own.response) != _comparable(missing.response):
                failures.append(
                    f"{route}: {_comparable(own.response)} != {_comparable(missing.response)}"
                )
            if _code(own.response) != "not_found":
                failures.append(f"{route}: fuera de la columna responde {own.response.text}")
            denied = not in_column or denied_by_service
            if denied and "authorization_denied" not in {e["operation"] for e in own.audit}:
                # La denegación (por ruta o del servicio) queda en la auditoría del cliente.
                failures.append(f"{route}: denegación sin auditar {own.audit}")
    assert not failures, "\n".join(failures)
    # Las rutas de la columna que existen hoy: si una desaparece, la prueba ya no las prueba.
    assert set(allowed_routes) == {
        "POST /documents",
        "GET /hierarchy",
        "GET /zones/{zone_id}/coverage",
        "GET /zones/{zone_id}/coverage/at",
        "POST /zones/{zone_id}/live-view-token",
        "GET /plants/{plant_id}/admissions",
        "POST /plants/{plant_id}/nodes",
        "POST /nodes/{node_id}/zones",
        "POST /nodes/{node_id}/zones/{zone_id}/unassignment",
        "POST /nodes/{node_id}/enrollment-codes",
        "GET /nodes/{node_id}/enrollment-attempts",
        "POST /nodes/{node_id}/revocation",
        "POST /nodes/{node_id}/decommission",
        "GET /fleet/nodes",
        "GET /fleet/nodes/{node_id}",
        "PUT /plants/{plant_id}/fleet-thresholds",
        "GET /plants/{plant_id}/fleet-thresholds",
        "POST /fleet/target-versions",
        "GET /fleet/alarms",
        "GET /zones/{zone_id}/gates",
        "POST /zones/{zone_id}/gates/mounting/scope-record",
        "POST /zones/{zone_id}/gates/{gate}/revocation",
        "POST /zones/{zone_id}/gates/usage/approval-without-agreement",
        "POST /plants/{plant_id}/policy",
        "GET /plants/{plant_id}/policy",
        "GET /zones/{zone_id}/catalog",
        "GET /zones/{zone_id}/catalog/versions",
        "GET /zones/{zone_id}/catalog/versions/{catalog_version}",
        "GET /zones/standing",
        "GET /zones/{zone_id}/regression",
        "POST /zones/{zone_id}/framing-recaptures",
        "PUT /plants/{plant_id}/signatory-policy",
        "GET /plants/{plant_id}/signatory-policy",
        "POST /zones/{zone_id}/use-agreements",
        "POST /use-agreements/{agreement_id}/approval",
        "GET /zones/{zone_id}/transparency",
        "POST /zones/{zone_id}/walk-tests",
        "GET /zones/{zone_id}/walk-tests/current",
        "POST /walk-tests/{session_id}/steps",
        "POST /walk-tests/{session_id}/steps/{step_id}/close",
        "POST /walk-tests/{session_id}/passes",
        "POST /walk-tests/{session_id}/reopen",
        "POST /walk-tests/{session_id}/occlusion-tests",
        "POST /walk-tests/{session_id}/close",
        "POST /walk-tests/{session_id}/exposure-samples",
        "GET /commissioning-records/{record_id}",
        "GET /commissioning-records/{record_id}/document",
        "POST /zones/{zone_id}/walk-tests/regression-rerun",
        "GET /zones/{zone_id}/commissioning-clips",
        "GET /zones/{zone_id}/episode-photos",
        "GET /episode-photos/{photo_id}/image",
    }
    # Ningún acceso del proveedor es invisible para el cliente (BR-NUC-41): cada provider_query
    # está en GET /concessions/{id}/queries.
    client_admin = isolation.member(b.ids.organization, Role.ADMINISTRATOR)
    listed: list[Any] = []
    params: dict[str, str] = {}
    while True:
        page = isolation.send(
            Call("GET", f"/concessions/{concession}/queries", params), client_admin
        )
        assert page.status_code == 200, page.text
        body = page.json()
        listed += body["queries"]
        if body["next_after"] is None:
            break
        params = {"after": body["next_after"]}
    recorded = isolation.provider_queries(b.ids.organization, concession)
    assert [(q["method"], q["resource"]) for q in listed] == [
        (q["method"], q["resource"]) for q in recorded
    ]
    assert recorded


@pytest.mark.integration
def test_br_nuc_38_a_hierarchy_read_under_concession_is_audited(isolation: Isolation) -> None:
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(b.ids.organization, installer, granted_at=authz.now() - HOUR)
    seen = _observe(isolation, Call("GET", "/hierarchy"), cookie, concession)
    assert seen.response.status_code == 200, seen.response.text
    assert len(seen.queries) == 1
    # Su entrada de auditoría normal (VIG-135), en la cadena del cliente y con su concesión.
    assert [(e["operation"], e["outcome"]) for e in seen.audit] == [("hierarchy_read", "success")]
    # La lectura de un miembro del cliente, sin concesión, no se audita (no es de BR-NUC-38).
    member = isolation.member(b.ids.organization, Role.ADMINISTRATOR)
    before = isolation.audit_operations(b.ids.organization, "hierarchy_read")
    assert isolation.send(Call("GET", "/hierarchy"), member).status_code == 200
    assert isolation.audit_operations(b.ids.organization, "hierarchy_read") == before


@pytest.mark.integration
def test_after_revocation_no_route_answers_the_provider(isolation: Isolation) -> None:
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(b.ids.organization, installer, granted_at=authz.now() - HOUR)
    coverage = CASES[("GET", "/zones/{zone_id}/coverage")]
    assert isolation.send(_call(coverage, b.ids), cookie, concession).status_code == 200
    authz.revoke_concession(concession, authz.now())
    for (method, path), case in _with_key(isolation, {Kind.RESOURCE, Kind.OWN}):
        response = isolation.send(_call(case, b.ids), cookie, concession)
        assert _code(response) in ("not_found", "unauthenticated"), (method, path, response.text)
        assert not _mentions(response, b.ids), (method, path)


# --- U-03/U-04 (TASK-228/327): planta y zona, concesión vencida y A-48 -------------------------


def _scoped(isolation: Isolation, level: ScopeLevel, scope_id: uuid.UUID) -> SessionCookie:
    """Una persona de A con administración y coordinación SST solo en ``scope_id``."""
    organization_id = isolation.a.site.organization_id
    user = isolation.authz.add_user(organization_id)
    for role in (Role.ADMINISTRATOR, Role.COORDINATOR_SST):
        isolation.authz.assign(organization_id, user, role, level, scope_id)
    cookie: SessionCookie = isolation.authz.open_session(organization_id, user)
    return cookie


def _u03_cases(isolation: Isolation, kinds: set[Kind]) -> list[tuple[tuple[str, str], Case]]:
    u03 = u03_person_routes(isolation.app.routes)
    return [(key, case) for key, case in _with_key(isolation, kinds) if key in u03]


def _u03_and_laz_cases(
    isolation: Isolation, kinds: set[Kind]
) -> list[tuple[tuple[str, str], Case]]:
    """Mantiene los casos de U-03 y ejercita también todo el catálogo de U-04 (TASK-327)."""
    return [
        *_u03_cases(isolation, kinds),
        *((key, case) for key, case in LAZ_CASES if case.kind in kinds),
    ]


@pytest.mark.integration
def test_pr_gob_12_a_plant_or_zone_scope_never_reaches_the_rest_of_its_organization(
    isolation: Isolation,
) -> None:
    a = isolation.a
    plant = _scoped(isolation, ScopeLevel.PLANT, a.ids.plant)
    zone = _scoped(isolation, ScopeLevel.ZONE, a.ids.zone)
    # La zona hermana también contiene todo el grafo U-04, no identificadores inexistentes.
    sibling = a.sibling
    hidden: dict[str, tuple[SessionCookie, list[tuple[Ids, Ids]]]] = {
        "planta": (plant, [(a.other_plant, Ids.missing())]),
        "zona": (
            zone,
            [(a.other_plant, Ids.missing()), (sibling, Ids.missing())],
        ),
    }
    failures: list[str] = []
    cases = _u03_and_laz_cases(isolation, {Kind.RESOURCE})
    assert len(cases) >= 40
    for (method, path), case in cases:
        route = f"{method} {path}"
        for label, (cookie, pairs) in hidden.items():
            for outside, absent in pairs:
                seen = isolation.send(_call(case, outside), cookie)
                missing = isolation.send(_call(case, absent), cookie)
                if (
                    path == "/accreditation/monthly-packages/{plant_id}/{period}/download"
                    and outside.plant == a.ids.plant
                ):
                    # Lista por planta: la zona hermana no es un filtro de esta petición.
                    # Debe servir solo el paquete de la zona propia, jamás el de la hermana.
                    if seen.status_code != 200:
                        failures.append(f"{route} ({label}): {seen.text}")
                    elif {item["zone_id"] for item in seen.json()["zones"]} != {str(a.ids.zone)}:
                        failures.append(f"{route} ({label}): devuelve otra zona: {seen.text}")
                    continue
                if _comparable(seen) != _comparable(missing):
                    failures.append(f"{route} ({label}): {_comparable(seen)} != "
                                    f"{_comparable(missing)}")  # fmt: skip
                if seen.status_code == 403 or _code(seen) == "forbidden":
                    failures.append(f"{route} ({label}): forbidden")
                if (method, path) in dict(LAZ_CASES) and _code(seen) != "not_found":
                    failures.append(f"{route} ({label}): sin not_found: {seen.text}")
                leaked = [
                    value
                    for value in (outside.plant, outside.zone, outside.node, outside.agreement)
                    if str(value) in seen.text
                ]
                if leaked:
                    failures.append(f"{route} ({label}): muestra {leaked}")
    assert not failures, "\n".join(failures)
    # La prueba no pasa por un alcance que no ve nada: lo propio sí se lee.
    for cookie in (plant, zone):
        for path in (
            f"/zones/{a.ids.zone}/gates",
            f"/zones/{a.ids.zone}/catalog",
            f"/zones/{a.ids.zone}/transparency",
        ):
            response = isolation.send(Call("GET", path), cookie)
            assert response.status_code == 200, (path, response.text)
    fleet_node = isolation.send(Call("GET", f"/fleet/nodes/{a.ids.node}"), plant)
    assert fleet_node.status_code == 200, fleet_node.text
    # SUP-U05-41: el alcance propio sí llega a la decisión de disponibilidad, aun sin paquete
    # sellado; no se arregla el aislamiento devolviendo not_found para todas las plantas.
    for cookie in (plant, zone):
        response = isolation.send(
            Call("GET", f"/accreditation/monthly-packages/{a.ids.plant}/2026-01/download"), cookie
        )
        assert response.status_code == 409, response.text
        assert response.json()["detail_code"] == "accreditation_monthly_package_not_available"


@pytest.mark.integration
def test_laz_monthly_download_uses_only_scopes_with_the_read_permission(
    isolation: Isolation,
) -> None:
    """Administración en B no amplía la lectura del coordinador de A (misma organización)."""
    authz, a = isolation.authz, isolation.a
    user = authz.add_user(a.ids.organization)
    authz.assign(a.ids.organization, user, Role.COORDINATOR_SST, ScopeLevel.PLANT, a.ids.plant)
    authz.assign(
        a.ids.organization, user, Role.ADMINISTRATOR, ScopeLevel.PLANT, a.other_plant.plant
    )
    cookie = authz.open_session(a.ids.organization, user)
    outside = isolation.send(
        Call("GET", f"/accreditation/monthly-packages/{a.other_plant.plant}/2026-01/download"),
        cookie,
    )
    absent = isolation.send(
        Call("GET", f"/accreditation/monthly-packages/{uuid7()}/2026-01/download"), cookie
    )
    assert _comparable(outside) == _comparable(absent)
    assert _code(outside) == "not_found"


@pytest.mark.integration
def test_laz_own_routes_do_not_return_resources_outside_plant_or_zone_scope(
    isolation: Isolation,
) -> None:
    """Vocabulario y preferencias son propios de organización/actor, no recursos de otra zona."""
    a = isolation.a
    foreign_before = isolation.fingerprint(isolation.b.ids.organization)
    for cookie in (
        _scoped(isolation, ScopeLevel.PLANT, a.ids.plant),
        _scoped(isolation, ScopeLevel.ZONE, a.ids.zone),
    ):
        for key, case in LAZ_CASES:
            if case.kind is Kind.OWN:
                response = isolation.send(_call(case, a.other_plant), cookie)
                assert not _mentions(response, a.other_plant), (key, response.text)
                assert response.status_code != 403, (key, response.text)
    assert isolation.fingerprint(isolation.b.ids.organization) == foreign_before


@pytest.mark.integration
def test_an_expired_concession_answers_like_a_missing_resource_on_every_u03_route(
    isolation: Isolation,
) -> None:
    # Vencida pero todavía ``active`` (la tarea de vencimiento aún no pasó): ni la aplicación ni
    # la base la aceptan (A-46).
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(
        b.ids.organization,
        installer,
        granted_at=authz.now() - timedelta(days=10),
        duration=timedelta(days=2),
    )
    before = isolation.fingerprint(b.ids.organization)
    failures: list[str] = []
    for (method, path), case in _u03_and_laz_cases(isolation, {Kind.RESOURCE, Kind.OWN}):
        route = f"{method} {path}"
        own = isolation.send(_call(case, b.ids), cookie, concession)
        missing = isolation.send(_call(case, Ids.missing()), cookie, concession)
        if _comparable(own) != _comparable(missing):
            failures.append(f"{route}: {_comparable(own)} != {_comparable(missing)}")
        if _code(own) not in ("not_found", "unauthenticated"):
            failures.append(f"{route}: {own.status_code} {own.text}")
        if _mentions(own, b.ids) or _mentions(own, b.other_plant):
            failures.append(f"{route}: devuelve identificadores de B")
    assert not failures, "\n".join(failures)
    changed = [
        name
        for name, digest in isolation.fingerprint(b.ids.organization).items()
        if before[name] != digest
    ]
    assert changed == [], changed
    assert isolation.provider_queries(b.ids.organization, concession) == []


@pytest.mark.integration
def test_a_48_the_provider_query_is_written_before_the_u03_route_runs(
    isolation: Isolation,
) -> None:
    # Fallo cerrado (A-48): si el provider_query no se puede escribir, la ruta no corre. Ninguna
    # ruta de U-03 de la columna escribe nada en B (ni su auditoría normal ni su negocio).
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(b.ids.organization, installer, granted_at=authz.now() - HOUR)
    allowed = [
        (key, case)
        for key, case in _u03_cases(isolation, {Kind.RESOURCE, Kind.OWN})
        if _permission(isolation.app.routes, key) in INSTALLER_KEYS
        and key not in DENIED_UNDER_CONCESSION
    ]
    assert len(allowed) >= 35
    before = isolation.fingerprint(b.ids.organization)
    isolation.queries.failing = True
    try:
        failures = []
        for (method, path), case in allowed:
            response = isolation.send(_call(case, b.ids), cookie, concession)
            if 200 <= response.status_code < 300:
                failures.append(f"{method} {path}: corrió sin su provider_query")
    finally:
        isolation.queries.failing = False
    assert not failures, "\n".join(failures)
    changed = [
        name
        for name, digest in isolation.fingerprint(b.ids.organization).items()
        if before[name] != digest
    ]
    assert changed == [], changed
    # Con el registro disponible, la misma lectura sí corre y deja su provider_query y su
    # auditoría normal (la prueba no pasa por una ruta que nunca corre).
    seen = _observe(isolation, Call("GET", f"/fleet/nodes/{b.ids.node}"), cookie, concession)
    assert seen.response.status_code == 200, seen.response.text
    assert [(q["method"], q["resource"]) for q in seen.queries] == [
        ("GET", "/fleet/nodes/{node_id}")
    ]
    assert seen.audit


@pytest.mark.integration
def test_a_48_every_laz_route_records_before_execution_and_fails_closed(
    isolation: Isolation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Las claves denegadas no ejecutan la ruta. A-48 se prueba además tras abrir solo el rol.

    La sonda de endpoint no ejecuta negocio: observa el registro ya confirmado antes de entrar.
    Abrir el rol exclusivamente en esta prueba permite verificar el fallo cerrado de las 42
    rutas, incluso las que hoy no pasan la matriz del instalador. No amplía permisos reales.
    """
    from vigia_platform.shared.api.middleware import authorization

    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(b.ids.organization, installer, granted_at=authz.now() - HOUR)
    routes = {
        (method, str(context.path)): context
        for context in iter_route_contexts(isolation.app.routes)
        if isinstance(context.original_route, APIRoute)
        for method in context.methods
    }
    for key, case in LAZ_CASES:
        seen = _observe(isolation, _call(case, b.ids), cookie, concession)
        assert _code(seen.response) == "not_found", (key, seen.response.text)
        expected = [key] if _permission(isolation.app.routes, key) in INSTALLER_KEYS else []
        assert [(q["method"], q["resource"]) for q in seen.queries] == expected, key

    monkeypatch.setattr(
        authorization, "route_role", lambda *args, **kwargs: Role.PROVIDER_INSTALLER
    )
    committed: list[tuple[str, str]] = []
    write_query = isolation.queries.write_provider_query

    async def record(context: Any, content: Mapping[str, str], plant_id: uuid.UUID | None) -> None:
        await write_query(context, content, plant_id)
        committed.append((content["method"], content["resource"]))

    monkeypatch.setattr(isolation.queries, "write_provider_query", record)
    for key, case in LAZ_CASES:
        entered: list[bool] = []
        before = len(isolation.provider_queries(b.ids.organization, concession))
        committed.clear()

        async def endpoint_probe(
            _key: tuple[str, str] = key, _entered: list[bool] = entered, **kwargs: Any
        ) -> dict[str, bool]:
            assert committed == [_key]
            _entered.append(True)
            return {"probe": True}

        with monkeypatch.context() as patcher:
            patcher.setattr(routes[key].dependant, "call", endpoint_probe)
            # Al escribir el rastro, llega al endpoint sonda, independientemente de su esquema
            # de respuesta (puede rechazar la respuesta sintética después de observarla).
            response = isolation.send(_call(case, b.ids), cookie, concession)
            assert entered == [True], (key, response.text)
            assert len(isolation.provider_queries(b.ids.organization, concession)) == before + 1
            entered.clear()
            committed.clear()
            isolation.queries.failing = True
            try:
                response = isolation.send(_call(case, b.ids), cookie, concession)
                assert response.status_code >= 500, (key, response.text)
                assert entered == [], key
            finally:
                isolation.queries.failing = False


# --- Seguimientos de VIG-86: etiquetas de dos organizaciones y dos plantas -----------------------


@pytest.mark.integration
def test_labels_of_two_organizations_and_two_plants(isolation: Isolation) -> None:
    a, b, authz = isolation.a, isolation.b, isolation.authz
    period = Call("GET", "/labels", _coverage_period())
    organization_wide = isolation.member(a.site.organization_id, Role.COORDINATOR_SST)
    response = isolation.send(period, organization_wide)
    assert response.status_code == 200, response.text
    assert str(a.ids.label) in response.text and str(a.other_plant.label) in response.text
    assert not _mentions(response, b.ids) and not _mentions(response, b.other_plant)
    # Un coordinador de la planta 0: solo la etiqueta de su planta.
    user = authz.add_user(a.site.organization_id)
    authz.assign(a.site.organization_id, user, Role.COORDINATOR_SST, ScopeLevel.PLANT, a.ids.plant)
    plant_only = authz.open_session(a.site.organization_id, user)
    response = isolation.send(period, plant_only)
    assert response.status_code == 200, response.text
    assert str(a.ids.label) in response.text
    assert str(a.other_plant.label) not in response.text
    # La zona de la otra planta, igual que una inexistente.
    other_zone = isolation.send(
        Call("GET", "/labels", {**_coverage_period(), "zone_id": str(a.other_plant.zone)}),
        plant_only,
    )
    missing_zone = isolation.send(
        Call("GET", "/labels", {**_coverage_period(), "zone_id": str(uuid7())}), plant_only
    )
    assert _comparable(other_zone) == _comparable(missing_zone)
    # El proveedor con concesión de la planta 0 de B: labels.read no está en su columna.
    installer, cookie = isolation.installer()
    concession = authz.add_concession(
        b.ids.organization,
        installer,
        level=ScopeLevel.PLANT,
        scope_id=b.ids.plant,
        granted_at=authz.now() - HOUR,
    )
    seen = _observe(isolation, period, cookie, concession)
    assert _code(seen.response) == "not_found" and seen.queries == []


# --- Seguimientos de VIG-83: roles fuera del alcance por HTTP -----------------------------------


@pytest.mark.integration
def test_a_plant_administrator_neither_assigns_nor_removes_in_another_plant(
    isolation: Isolation,
) -> None:
    a, authz = isolation.a, isolation.authz
    organization_id = a.site.organization_id
    user = authz.add_user(organization_id)
    authz.assign(organization_id, user, Role.ADMINISTRATOR, ScopeLevel.PLANT, a.ids.plant)
    plant_admin = authz.open_session(organization_id, user)
    target = authz.add_user(organization_id)
    other_plant = Call(
        "POST",
        f"/users/{target}/roles",
        json={"role": "copasst", "scope_level": "plant", "scope_id": str(a.other_plant.plant)},
    )
    missing_plant = replace(other_plant, json={**other_plant.json, "scope_id": str(uuid7())})
    assigned = isolation.send(other_plant, plant_admin)
    assert _comparable(assigned) == _comparable(isolation.send(missing_plant, plant_admin))
    assert _code(assigned) == "not_found"
    assert not isolation.fetch("SELECT 1 FROM identity.role_assignment WHERE user_id = $1", target)
    # Retirar la asignación de la otra planta: igual que una inexistente, y sigue vigente.
    remove = Call("DELETE", f"/users/{a.other_plant.user}/roles/{a.other_plant.assignment}")
    removed = isolation.send(remove, plant_admin)
    missing = isolation.send(
        Call("DELETE", f"/users/{a.other_plant.user}/roles/{uuid7()}"), plant_admin
    )
    assert _comparable(removed) == _comparable(missing) and _code(removed) == "not_found"
    (row,) = isolation.fetch(
        "SELECT removed_at FROM identity.role_assignment WHERE assignment_id = $1",
        a.other_plant.assignment,
    )
    assert row["removed_at"] is None
    # La asignación de otra persona por la ruta de una tercera: tampoco existe.
    organization_admin = isolation.member(organization_id, Role.ADMINISTRATOR)
    crossed = isolation.send(
        Call("DELETE", f"/users/{a.ids.user}/roles/{a.other_plant.assignment}"),
        organization_admin,
    )
    assert _code(crossed) == "not_found"
    (row,) = isolation.fetch(
        "SELECT removed_at FROM identity.role_assignment WHERE assignment_id = $1",
        a.other_plant.assignment,
    )
    assert row["removed_at"] is None


# --- Seguimientos de VIG-82: rutas de sesión bajo concesión -------------------------------------


@pytest.mark.integration
def test_me_under_concession_shows_the_concession_and_only_the_installer_column(
    isolation: Isolation,
) -> None:
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(
        b.ids.organization,
        installer,
        level=ScopeLevel.PLANT,
        scope_id=b.ids.plant,
        granted_at=authz.now() - HOUR,
    )
    response = isolation.send(Call("GET", "/me"), cookie, concession)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["concession_id"] == str(concession)
    assert set(body["effective_permissions"]) <= INSTALLER_KEYS
    assert not _mentions(response, b.other_plant)
    assert str(b.ids.user) not in response.text


@pytest.mark.integration
def test_me_under_concession_signs_with_the_provider_license_only(isolation: Isolation) -> None:
    """Aditivo de U-05 (TASK-402): bajo concesión, ``GET /me`` del proveedor da **su** licencia y
    su segundo factor (es su firma), nunca los de una persona del cliente."""
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    authz.execute(
        "UPDATE identity.user_account SET professional_license = $2 WHERE user_id = $1",
        installer,
        "LIC-PROVEEDOR-0001",
    )
    (client,) = isolation.fetch(
        "SELECT professional_license, second_factor_enrolled_at FROM identity.user_account"
        " WHERE user_id = $1",
        b.ids.user,
    )
    authz.execute(
        "UPDATE identity.user_account SET professional_license = $2,"
        " second_factor_enrolled_at = $3 WHERE user_id = $1",
        b.ids.user,
        "LIC-CLIENTE-0002",
        authz.now(),
    )
    try:
        concession = authz.add_concession(
            b.ids.organization,
            installer,
            level=ScopeLevel.PLANT,
            scope_id=b.ids.plant,
            granted_at=authz.now() - HOUR,
        )
        response = isolation.send(Call("GET", "/me"), cookie, concession)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["concession_id"] == str(concession)
        assert body["user"]["user_id"] == str(installer)
        assert body["professional_license"] == "LIC-PROVEEDOR-0001"
        assert body["second_factor_enrolled"] is False
        assert "LIC-CLIENTE-0002" not in response.text
        assert str(b.ids.user) not in response.text
    finally:
        authz.execute(
            "UPDATE identity.user_account SET professional_license = $2,"
            " second_factor_enrolled_at = $3 WHERE user_id = $1",
            b.ids.user,
            client["professional_license"],
            client["second_factor_enrolled_at"],
        )


@pytest.mark.integration
def test_password_change_under_concession_is_rejected_before_touching_the_client(
    isolation: Isolation,
) -> None:
    authz, b = isolation.authz, isolation.b
    installer, cookie = isolation.installer()
    concession = authz.add_concession(b.ids.organization, installer, granted_at=authz.now() - HOUR)
    verified = isolation.passwords.verified
    throttle = isolation.fetch(
        "SELECT count(*) AS n FROM identity.auth_throttle WHERE organization_id = $1",
        b.ids.organization,
    )
    response = isolation.send(_call(CASES[("POST", "/auth/password")], b.ids), cookie, concession)
    assert 400 <= response.status_code < 500, response.text
    # La guarda de concesión corta antes de reservar el retardo en la organización del cliente y
    # de verificar la contraseña: sin ella, la reserva deja su fila en el cliente.
    assert isolation.passwords.verified == verified
    assert (
        isolation.fetch(
            "SELECT count(*) AS n FROM identity.auth_throttle WHERE organization_id = $1",
            b.ids.organization,
        )
        == throttle
    )


# --- Seguimiento de VIG-76: motivo vacío de hecho -----------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize(
    "reason",
    [
        " " * 12,
        NBSP * 12,
        "." * 12,
        ZERO_WIDTH_SPACE * 12,
        f" . - _ , ; : {NBSP}{ZERO_WIDTH_SPACE} ",
    ],
    ids=["espacios", "nbsp", "puntos", "invisibles", "mezcla"],
)
def test_a_reason_without_content_is_rejected(isolation: Isolation, reason: str) -> None:
    b = isolation.b
    _, cookie = isolation.installer()
    before = isolation.fetch(
        "SELECT count(*) AS n FROM identity.provider_concession WHERE organization_id = $1",
        b.ids.organization,
    )
    response = isolation.send(
        Call(
            "POST",
            "/provider/concessions",
            json={
                "client_organization_id": str(b.ids.organization),
                "scope_level": "plant",
                "scope_id": str(b.ids.plant),
                "reason": reason,
            },
        ),
        cookie,
    )
    # El mismo rechazo que un motivo corto (``reason_invalid`` se traduce a invalid_request).
    assert response.status_code == 400, response.text
    assert _code(response) == "invalid_request", response.text
    assert (
        isolation.fetch(
            "SELECT count(*) AS n FROM identity.provider_concession WHERE organization_id = $1",
            b.ids.organization,
        )
        == before
    )
