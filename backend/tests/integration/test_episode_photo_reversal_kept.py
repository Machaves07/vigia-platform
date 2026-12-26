"""Los trozos originales cifrados guardados: nunca se sirven y se borran a los 12 meses (v1.8.0).

La aplicación real (``fleet_http_support.FleetStack``), con fotos sintéticas sembradas en
``fleet.episode_photo`` y sus trozos en ``fleet.episode_photo_reversal`` (como superusuario):

- **Nunca se sirven**: el listado de la consola (``GET /zones/{zone_id}/episode-photos``) y la
  imagen (``GET /episode-photos/{photo_id}/image``) de una foto con trozos responden lo mismo que
  sin ellos; ningún byte de los trozos, ni su base64, ni su suma, ni la palabra
  ``reversal_patches`` sale en la respuesta. (El resto de rutas lo cubre
  ``tests/unit/test_reversal_never_served.py``: ninguna sentencia lee la tabla y ninguna respuesta
  publicada tiene el campo.)
- **Retención**: el borrado diario (``purge_episode_photos``, con su reloj simulado) quita los
  trozos con 12 meses desde ``frame_at`` y deja la foto visible, que sigue su propio plazo; los de
  menos de 12 meses se quedan. Repetido, no borra nada más.
- **Cascada**: los trozos de una foto que vence (puesta en marcha) se van con ella.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Final

import pytest

from tests.authz_support import Site
from tests.episode_photo_read_support import LIST_PATH, Stored, get, stored
from tests.fleet_alarm_support import system
from tests.fleet_http_support import FleetStack, fleet_stack
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.fleet.application.episode_photo_purge import EpisodePhotoPurger, PurgeReport
from vigia_platform.ledger.application.audit_writer import AuditWriter
from vigia_platform.shared.clock import SimulatedClock

pytestmark = pytest.mark.integration

DAY: Final = dt.timedelta(days=1)
_REVERSAL: Final = (
    "INSERT INTO fleet.episode_photo_reversal (organization_id, photo_id, plant_id, frame_at,"
    " received_at, patch_count, patches, patches_sha256) VALUES ($1, $2, $3, $4, $5, 1, $6, $7)"
)


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[FleetStack]:
    with fleet_stack(postgres_endpoint, "episode_photo_reversal_kept") as built:
        yield built


def _zone(site: Site) -> tuple[uuid.UUID, uuid.UUID]:
    plant = next(iter(site.plants))
    return plant, site.plants[plant][0]


def _sentinel() -> bytes:
    """Unos «trozos» reconocibles: un JSON con un cifrado inventado y único."""
    marker = base64.b64encode(b"TROZO-CENTINELA-" + uuid.uuid4().bytes).decode()
    return json.dumps(
        [
            {
                "ciphertext_base64": marker,
                "ciphertext_sha256": hashlib.sha256(marker.encode()).hexdigest(),
            }
        ]
    ).encode()


def _keep(stack: FleetStack, photo: Stored, patches: bytes) -> None:
    frame = photo.started_at + dt.timedelta(seconds=1)
    stack.execute(
        _REVERSAL,
        photo.organization_id,
        photo.photo_id,
        photo.plant_id,
        frame,
        photo.received_at,
        patches,
        hashlib.sha256(patches).hexdigest(),
    )


def _kept(stack: FleetStack, organization: uuid.UUID) -> set[uuid.UUID]:
    return {
        row["photo_id"]
        for row in stack.fetch(
            "SELECT photo_id FROM fleet.episode_photo_reversal WHERE organization_id = $1",
            organization,
        )
    }


def _photos(stack: FleetStack, organization: uuid.UUID) -> set[uuid.UUID]:
    return {
        row["photo_id"]
        for row in stack.fetch(
            "SELECT photo_id FROM fleet.episode_photo WHERE organization_id = $1", organization
        )
    }


def test_the_console_never_serves_the_patches(stack: FleetStack) -> None:
    site = stack.site()
    plant, zone = _zone(site)
    photo = stored(stack, site.organization_id, plant, zone)
    plain = stored(stack, site.organization_id, plant, zone)
    patches = _sentinel()
    _keep(stack, photo, patches)
    (patch,) = json.loads(patches)
    forbidden = (
        patch["ciphertext_base64"].encode(),
        base64.b64decode(patch["ciphertext_base64"]),
        patch["ciphertext_sha256"].encode(),
        b"reversal",
        b"TROZO-CENTINELA",
    )
    installer = stack.installer(site)
    listed = get(stack, installer, LIST_PATH.format(zone_id=zone))
    assert listed.status_code == 200, listed.text
    image = get(stack, installer, photo.image_path)
    assert image.status_code == 200, image.text
    assert image.content == photo.data
    for response in (listed, image):
        for value in forbidden:
            assert value not in response.content, value
    # La foto con trozos se lista con las mismas claves que la que no los tiene.
    items = {item["photo_id"]: item for item in listed.json()["photos"]}
    assert set(items[str(photo.photo_id)]) == set(items[str(plain.photo_id)])


def _purger(stack: FleetStack, at: dt.datetime) -> EpisodePhotoPurger:
    clock = SimulatedClock(at)
    audit = AuditWriter(database=stack.database, clock=clock, provider_organization_id=uuid.uuid4())
    return EpisodePhotoPurger(database=stack.database, clock=clock, audit=audit)


def _purge(stack: FleetStack, organization: uuid.UUID, at: dt.datetime) -> PurgeReport:
    async def run() -> PurgeReport:
        async with stack.database.transaction(system(organization)) as transaction:
            return await _purger(stack, at).purge(transaction)

    report: PurgeReport = stack.run(run())
    return report


def test_the_patches_go_at_twelve_months_of_their_frame_and_the_photo_stays(
    stack: FleetStack,
) -> None:
    site = stack.site()
    plant, zone = _zone(site)
    now = stack.authz.now()
    # Fotos del hallazgo sin plazo propio (siguen su caso): solo los trozos vencen aquí.
    old = stored(
        stack,
        site.organization_id,
        plant,
        zone,
        received_at=now - 370 * DAY,
        started_at=now - 370 * DAY,
        zone_mode="productive",
        no_expiry=True,
    )
    young = stored(
        stack,
        site.organization_id,
        plant,
        zone,
        received_at=now - 300 * DAY,
        started_at=now - 300 * DAY,
        zone_mode="productive",
        no_expiry=True,
    )
    for photo in (old, young):
        _keep(stack, photo, _sentinel())
    report = _purge(stack, site.organization_id, now)
    assert report.reversal_patches == (old.photo_id,)
    assert _kept(stack, site.organization_id) == {young.photo_id}
    assert {old.photo_id, young.photo_id} <= _photos(stack, site.organization_id)
    # Repetida, nada; y un año después del cuadro de la joven, también se va la suya.
    assert _purge(stack, site.organization_id, now).reversal_patches == ()
    later = young.started_at + dt.timedelta(seconds=1) + 366 * DAY
    assert _purge(stack, site.organization_id, later).reversal_patches == (young.photo_id,)
    assert _kept(stack, site.organization_id) == set()


def test_the_patches_of_an_expired_photo_go_with_it(stack: FleetStack) -> None:
    site = stack.site()
    plant, zone = _zone(site)
    now = stack.authz.now()
    photo = stored(stack, site.organization_id, plant, zone, received_at=now - DAY)
    _keep(stack, photo, _sentinel())
    assert photo.expires_at is not None
    report = _purge(stack, site.organization_id, photo.expires_at)
    # Vencida o retirada (si la zona pasó a productive): la foto se borra, y sus trozos con ella.
    assert photo.photo_id in (*report.expired, *report.retired)
    assert report.reversal_patches == ()
    assert photo.photo_id not in _photos(stack, site.organization_id)
    assert _kept(stack, site.organization_id) == set()
