"""Las fotos de los hallazgos dentro del paquete (entrega 7, 7C).

Sobre el mundo determinista de una exportación (``job_world``) con criptografía real
(``seal_world``): cuatro hallazgos, uno con tres fotos buenas, otro con una vencida, una sin
imagen y una con un difuminado sin aprobar, otro con huecos entre las suyas y otro sin
identificador del nodo.

- **Composición**: solo van con sus bytes las difuminadas con una versión aprobada y sin vencer;
  cada tramo lleva las suyas o dice por qué no; ni horas ni identificadores de foto en el
  manifiesto; la misma suma en cada intento.
- **Verificador** (``verify_export``, el que viaja en el paquete): ``intact``; y, con el manifiesto
  **firmado con la clave activa**, rechaza una foto callada, un tramo callado, una foto de otro
  tramo y una foto cambiada. Un paquete de antes, sin fotos, se verifica igual.

Cada garantía lleva el nombre de su mutación (``m_…``). Solo datos generados.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import shutil
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final, cast

import pytest

from tests.export_contents_support import (
    SMALL_VOLUMES,
    Composed,
    compose_world,
    fake_document_renderer,
)
from tests.export_stream_support import MemoryExportStore, RecordingSink
from tests.properties.laz.strategies.export import (
    BASE,
    DAY,
    ExportWorld,
    WorldPorts,
    _Builder,
    job_world,
    world_context,
)
from tests.properties.laz.strategies.projection import _Ids
from tests.unit.test_laz_unrecoverable_attachment_package import _forge
from tests.verifier_bundle_support import compose_to_directory, seal_world, volume_paths
from vigia_platform.accreditation.export.composer_port import ExportJob
from vigia_platform.accreditation.export.contents import ExportComposer
from vigia_platform.accreditation.export.state import MAX_MANIFEST_LINES
from vigia_platform.accreditation.export.stream import (
    VOLUME_MAX_ENTRIES,
    ExportStream,
    ExportStreamSettings,
)
from vigia_platform.accreditation.export.volumes import MANIFEST_NAME, MANIFEST_RESERVE_BYTES
from vigia_platform.accreditation.export_verifier import MAX_VOLUME_ENTRIES, verify_export
from vigia_platform.accreditation.manifest.model import (
    FIXED_TEXTS_ES,
    PHOTO_ABSENT_REASONS_ES,
    PHOTOS_NOTICE_ES,
)
from vigia_platform.fleet.application.finding_photos import ExportPhoto, FindingPhotoKey
from vigia_platform.fleet.domain.episode_photo import APPROVED_BLUR_VERSIONS
from vigia_platform.ledger.canonical import canonical_bytes_sync
from vigia_platform.loop.domain.enums import PackageForm
from vigia_platform.loop.projection.fold import ProjectionInput

PACKAGE_V3: Final = Path(__file__).parents[1] / "fixtures/synthetic/export_package_v3"
"""El mundo de este módulo, exportado con el código de ``f90355cf`` (manifiesto 3)."""
ids = _Ids(uuid.UUID(int=0x7C))
ORGANIZATION: Final = ids.next()
ZONE: Final = ids.next()
(APPROVED,) = APPROVED_BLUR_VERSIONS
JOB: Final = ExportJob(
    export_id=ids.next(),
    organization_id=ORGANIZATION,
    plant_id=ids.next(),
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


def _photo(index: int, **changes: Any) -> tuple[ExportPhoto, bytes]:
    data = b"\xff\xd8 foto sintetica %d " % index + bytes([index]) * 200
    photo = ExportPhoto(
        photo_id=ids.next(),
        photo_index=index,
        photo_role="peak" if index == 0 else "burst",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        blur_params_version=APPROVED,
        image_absent_reason=None,
        expired=False,
    )
    return dataclasses.replace(photo, **changes), data


def _world(*, single: bool = False) -> ExportWorld:
    base = job_world(JOB, findings_per_zone=4)
    builder = _Builder(ids)
    keys: list[FindingPhotoKey] = []
    for record in base.records:
        document = record.document()
        if record.record_type == "finding_received" and record.scope_zone_id == ZONE:
            key = FindingPhotoKey(ids.next(), uuid.UUID(document["episode"]["episode_id"]), 0)
            keys.append(key)
            if len(keys) < 4:
                document = {**document, "finding_id": str(key.record_id)}
        builder.add(
            record.organization_id,
            record.plant_id,  # type: ignore[arg-type]
            record.scope_zone_id,  # type: ignore[arg-type]
            ProjectionInput(
                record_id=record.record_id,
                organization_id=record.organization_id,
                plant_id=record.plant_id,
                chain_sequence=0,
                record_type=record.record_type,
                received_at=record.received_at,
                document=document,
            ),
        )
    missing = {"size_bytes": None, "sha256": None, "blur_params_version": None}
    photos = {
        keys[0]: [_photo(0), _photo(1), _photo(2)],
        keys[2]: [_photo(1), _photo(4)],
        keys[1]: [
            _photo(0, expired=True),
            _photo(1, image_absent_reason="capture_failed", **missing),
            _photo(2, blur_params_version="vigia-anonymized-v2"),
        ],
    }
    return seal_world(
        dataclasses.replace(
            base,
            records=builder.build(dict(base.markers), dict(base.blobs)),
            occupancy={**base.occupancy, ZONE: (single, 60)},
            photos=photos,
        )
    )


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> tuple[ExportWorld, Composed]:
    world = _world()
    return world, compose_world(world)


def _by_record(manifest: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for item in manifest["photos"]:
        found.setdefault(item["record_id"], []).append(item)
    return found


def test_m_foto_callada_every_segment_has_its_photos_or_says_why(
    package: tuple[ExportWorld, Composed],
) -> None:
    world, composed = package
    findings = composed.json(f"findings/zone-{ZONE}.json")["findings"]
    segments = [finding["records"][0]["record_id"] for finding in findings]
    declared = _by_record(composed.manifest)
    assert set(declared) == set(segments) and len(segments) == 4
    assert [[item["absent_reason"] for item in declared[record]] for record in segments] == [
        [None, None, None],
        # m_sin_aprobar y m_vencida: lo que no puede salir se dice, y no viaja.
        ["expired", "not_captured", "blur_not_approved"],
        # m_hueco_callado: lo que falta por debajo de la última recibida se dice, una a una.
        ["missing", None, "missing", "missing", None],
        ["not_available"],
    ]
    assert [item["photo_index"] for item in declared[segments[2]]] == [0, 1, 2, 3, 4]
    for item in composed.manifest["photos"]:
        reason = item["absent_reason"]
        assert item["included"] is (reason is None) is (item["path"] is not None)
        assert item["absent_reason_es"] == (
            None if reason is None else PHOTO_ABSENT_REASONS_ES[reason]
        )
    # Los bytes son los que se guardaron, con su suma, y no hay ninguno más.
    stored = [data for photo, data in next(iter(world.photos.values()))]
    included = [item for item in declared[segments[0]] if item["included"]]
    assert [composed.artifacts[item["path"]] for item in included] == stored
    assert [item["sha256"] for item in included] == [
        hashlib.sha256(data).hexdigest() for data in stored
    ]
    assert {path for path in composed.artifacts if path.startswith("photos/")} == {
        item["path"] for item in composed.manifest["photos"] if item["included"]
    }
    assert composed.manifest["photos_notice_es"] == PHOTOS_NOTICE_ES
    assert {PHOTOS_NOTICE_ES, *PHOTO_ABSENT_REASONS_ES.values()} <= set(FIXED_TEXTS_ES)


def test_m_hora_de_la_foto_the_manifest_gives_neither_its_time_nor_its_identifier(
    package: tuple[ExportWorld, Composed],
) -> None:
    """El identificador de la foto lleva la hora a la que se tomó (UUIDv7)."""
    world, composed = package
    text = json.dumps(composed.manifest)
    for items in world.photos.values():
        for photo, _ in items:
            assert str(photo.photo_id) not in text
    assert all(not any(key.endswith("_at") for key in item) for item in composed.manifest["photos"])
    # m_hora_en_el_nombre: el archivo se llama por su número, no por el registro, que la lleva.
    paths = {item["path"] for item in composed.manifest["photos"] if item["included"]}
    assert paths == {f"photos/{number:06d}.jpg" for number in range(1, len(paths) + 1)}


def test_the_same_job_composes_the_same_archive(package: tuple[ExportWorld, Composed]) -> None:
    world, composed = package
    assert compose_world(world).package.archive_sha256 == composed.package.archive_sha256


def test_m_bytes_cambiados_a_photo_that_is_not_the_declared_one_stops_the_package() -> None:
    world = _world()
    first = next(iter(world.photos.values()))
    first[0] = (first[0][0], b"otra cosa")
    with pytest.raises(ValueError, match="no coinciden"):
        compose_world(world)


def test_a_photo_deleted_meanwhile_stops_this_attempt() -> None:
    """Se borró entre recoger y escribir: el intento siguiente la declara ausente."""
    ports = WorldPorts(_world())
    taken = ports.declared

    async def declared(*args: Any, **kwargs: Any) -> Any:
        found = await taken(*args, **kwargs)
        ports.world.photos.clear()
        return found

    ports.declared = declared  # type: ignore[method-assign]
    with pytest.raises(LookupError):
        compose_world(ports.world, ports)
    assert compose_world(ports.world).manifest["photos"]


# --- verificador ----------------------------------------------------------------------------


@pytest.mark.parametrize("single", [False, True], ids=["con_contenido", "unipersonal"])
def test_the_verifier_accepts_the_package(single: bool, tmp_path: Path) -> None:
    compose_to_directory(_world(single=single), tmp_path / "paquete")
    report = verify_export(tmp_path / "paquete")
    assert report.failure is None, report.failure
    assert (report.status, report.anchored_by) == ("intact", ["manifest_signature"])


def _first(manifest: dict[str, Any], included: bool) -> dict[str, Any]:
    return next(item for item in manifest["photos"] if item["included"] is included)


def _nothing(manifest: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in manifest["photos"] if item["absent_reason"] == "not_available")


def _undeclared(manifest: dict[str, Any]) -> None:
    """La última del tramo: sin hueco que la delate, solo queda su archivo."""
    tail = [item for item in manifest["photos"] if item["included"] and item["photo_index"] == 2]
    manifest["photos"].remove(tail[0])


def _silent_segment(manifest: dict[str, Any]) -> None:
    manifest["photos"].remove(_nothing(manifest))


def _silent_gap(manifest: dict[str, Any]) -> None:
    gap = next(i for i in manifest["photos"] if i["absent_reason"] == "missing")
    manifest["photos"].remove(gap)


def _nothing_and_something(manifest: dict[str, Any]) -> None:
    """Un tramo dice a la vez que no tiene ninguna y que tiene algunas."""
    manifest["photos"].append(
        {**_nothing(manifest), "record_id": _first(manifest, True)["record_id"]}
    )


def _another_segment(manifest: dict[str, Any]) -> None:
    """Una entrada de más, de un tramo que el paquete no lleva."""
    manifest["photos"].append({**_nothing(manifest), "record_id": str(uuid.UUID(int=0xDEAD))})


def _without_reason(manifest: dict[str, Any]) -> None:
    _first(manifest, False)["absent_reason_es"] = ""


def _absent_with_its_bytes(manifest: dict[str, Any]) -> None:
    _first(manifest, True).update(included=False, absent_reason="expired", absent_reason_es="x")


def _without_blur(manifest: dict[str, Any]) -> None:
    _first(manifest, True)["blur_params_version"] = None


def _another_hash(manifest: dict[str, Any]) -> None:
    _first(manifest, True)["sha256"] = "0" * 64


def _twice(manifest: dict[str, Any]) -> None:
    manifest["photos"].append(dict(_first(manifest, True)))


def _no_list(manifest: dict[str, Any]) -> None:
    del manifest["photos"]


def _older_with_photos(manifest: dict[str, Any]) -> None:
    manifest["manifest_version"] = 2


@pytest.mark.parametrize(
    "change",
    [
        _undeclared,
        _silent_segment,
        _silent_gap,
        _nothing_and_something,
        _another_segment,
        _without_reason,
        _absent_with_its_bytes,
        _without_blur,
        _another_hash,
        _twice,
        _no_list,
    ],
)
def test_m_verificador_ciego_a_signed_manifest_that_lies_about_its_photos_is_broken(
    change: Callable[[dict[str, Any]], None], tmp_path: Path
) -> None:
    composed = compose_to_directory(_world(), tmp_path / "paquete")
    _forge(composed, tmp_path / "paquete", change)
    failure = verify_export(tmp_path / "paquete").failure
    assert failure is not None and failure.reason == "manifest_mismatch"
    assert str(failure.position.pointer).startswith("/photos")


def _version_3(directory: Path) -> Composed:
    """El paquete de la versión 3, guardado tal como lo hizo su código, escrito en ``directory``."""
    shutil.copytree(PACKAGE_V3, directory)
    with zipfile.ZipFile(directory / "vol-01.zip") as volume:
        manifest = json.loads(volume.read(MANIFEST_NAME))
    artifacts: dict[str, bytes] = {}
    for path in volume_paths(directory):
        with zipfile.ZipFile(path) as volume:
            artifacts.update({name: volume.read(name) for name in volume.namelist()})
    composed: Any = SimpleNamespace(manifest=manifest, artifacts=artifacts)
    return cast(Composed, composed)


def test_m_paquete_instalado_the_one_of_version_3_verifies_as_before(tmp_path: Path) -> None:
    """El que ya se entregó: sin ``interim_control``, sin respaldo del uso y con sus fotos."""
    composed = _version_3(tmp_path / "paquete")
    assert composed.manifest["manifest_version"] == 3 and composed.manifest["photos"]
    assert "open_with_interim_control_count" not in composed.manifest
    report = verify_export(tmp_path / "paquete")
    assert (report.status, report.failure) == ("intact", None)


def test_an_older_package_never_declares_photos(tmp_path: Path) -> None:
    composed = _version_3(tmp_path / "paquete")
    _forge(composed, tmp_path / "paquete", _older_with_photos)
    failure = verify_export(tmp_path / "paquete").failure
    assert failure is not None and failure.reason == "manifest_mismatch"
    assert str(failure.position.pointer).startswith("/photos")


def _broken(path: Path) -> str | None:
    failure = verify_export(path).failure
    return None if failure is None else failure.reason


def test_m_partes_sin_leer_the_volumes_verify_with_the_names_they_download_with(
    tmp_path: Path,
) -> None:
    """Como quedan en la carpeta de descargas (O-98), junto a otros archivos."""
    directory = tmp_path / "descargas"
    compose_to_directory(_world(), directory)
    volumes = sorted(directory.glob("vol-*.zip"))
    assert len(volumes) >= 2
    name = "Expediente_2026-12-12_a_2026-12-15_pedido-2026-12-16_fotos"
    for number, volume in enumerate(volumes, start=1):
        volume.rename(directory / f"{name}_parte-{number}.zip")
    (directory / "otra cosa.zip").write_bytes(b"")
    assert verify_export(directory).failure is None
    assert verify_export(directory / f"{name}_parte-1.zip").failure is None
    assert _broken(directory / f"{name}_parte-2.zip") == "package_unreadable"
    # Con otro de las mismas fechas al lado no se mezclan: se indica el archivo de la parte 1.
    (
        directory / "Expediente_2026-12-12_a_2026-12-15_pedido-2026-12-17_fotos_parte-1.zip"
    ).write_bytes(b"")
    assert _broken(directory) == "package_unreadable"
    assert verify_export(directory / f"{name}_parte-1.zip").failure is None
    (directory / f"{name}_parte-2.zip").rename(directory / f"{name}_parte-9.zip")
    assert _broken(directory / f"{name}_parte-1.zip") == "package_unreadable"


def test_m_paquete_antiguo_one_without_photos_verifies_as_before(tmp_path: Path) -> None:
    composed = _version_3(tmp_path / "paquete")

    def older(manifest: dict[str, Any]) -> None:
        manifest["manifest_version"] = 2
        del manifest["photos"], manifest["photos_notice_es"]

    photos = frozenset(path for path in composed.artifacts if path.startswith("photos/"))
    _forge(composed, tmp_path / "paquete", older, photos)
    report = verify_export(tmp_path / "paquete")
    assert (report.status, report.failure) == ("intact", None)


def test_the_most_lines_a_package_admits_fit_in_its_manifest(
    package: tuple[ExportWorld, Composed],
) -> None:
    """Una foto, con su lugar en ``photos`` y en ``artifacts``, y lo que se declara sin ninguna."""
    _, composed = package
    silent = [
        len(canonical_bytes_sync([i])) for i in composed.manifest["photos"] if i["absent_reason"]
    ]
    assert max(silent) * MAX_MANIFEST_LINES < MANIFEST_RESERVE_BYTES
    photo = next(item for item in composed.manifest["photos"] if item["included"])
    artifact = next(a for a in composed.manifest["artifacts"] if a["path"] == photo["path"])
    each = len(canonical_bytes_sync([{**photo, "photo_index": 20}, {**artifact, "volume": 99}]))
    assert each * MAX_MANIFEST_LINES < MANIFEST_RESERVE_BYTES


def test_m_volumen_sin_tope_a_volume_never_needs_more_entries_than_a_plain_zip_holds(
    package: tuple[ExportWorld, Composed],
) -> None:
    """El manifiesto y su firma caben siempre detrás de los artefactos de ``vol-01``."""
    assert VOLUME_MAX_ENTRIES + 2 <= MAX_VOLUME_ENTRIES
    world, _ = package
    narrow = dataclasses.replace(SMALL_VOLUMES, volume_max_entries=3)
    composer = ExportComposer(
        stream=ExportStream(store=MemoryExportStore(), settings=narrow),
        ports=WorldPorts(world).ports(),
        document_renderer=fake_document_renderer,
    )
    produced = asyncio.run(composer.compose(JOB, RecordingSink()))
    volumes = [artifact["volume"] for artifact in produced.manifest["artifacts"]]
    assert max(volumes.count(volume) for volume in volumes) == 3 and len(set(volumes)) > 2
    for entries in (0, VOLUME_MAX_ENTRIES + 1):
        with pytest.raises(ValueError, match="ZIP64"):
            ExportStreamSettings(volume_max_entries=entries)
