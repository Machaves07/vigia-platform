"""Trozos originales cifrados de la foto (contrato v1.8.0; difuminado reversible), sin base.

- **Decisión del paso 6** (``reversal_decision``): trozos válidos → una fila con el JSON canónico de
  la lista tal como llegó y su suma; suma de un cifrado mala → ``hash_mismatch`` y ningún trozo;
  llave de un mes que no es el de la recepción ni el anterior → ``key_month``; sin trozos, nada.
  La fila no enseña los trozos en su ``repr``.
- **La constancia** se llama como la del contrato (``DROP_NOTICE``).
- **Abrir un trozo con la bóveda** (``open_reversal_patch`` sobre el adaptador falso): devuelve el
  JPEG original de la caja; un cifrado alterado, un trozo copiado a otra foto o a otra caja, una
  bóveda sellada, una llave destruida o un contenido que no es el JPEG de la caja no se abren.
- **Adaptador de OpenBao** (``OpenBaoTransitVault`` con un transporte simulado de httpx): pide
  ``transit/decrypt/reversion-AAAA-MM`` con ``vault:v1:`` y el token del archivo; 503 es «sellada»,
  403 «sin permiso», 404 «sin llave»; nunca pide otra ruta que una llave del mes, y su ``repr`` no
  lleva el token.

Solo datos generados: JPEG sintéticos y llaves RSA creadas en la prueba.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from vigia_contracts.canonical import canonicalize
from vigia_contracts.reversal import DROP_NOTICE, DropReason

from tests.episode_photo_support import jpeg, submission
from tests.reversal_support import (
    OAEP,
    FakeReversalVault,
    monthly_key,
    reversal_patch,
    with_patches,
)
from vigia_platform.fleet.application.reversal_opening import PatchNotOpened, open_reversal_patch
from vigia_platform.fleet.domain.reversal_patches import RETENTION_MONTHS, reversal_decision
from vigia_platform.ledger.application.audit_writer import AuditOperation
from vigia_platform.shared.reversal_vault import (
    OpenBaoTransitVault,
    VaultKeyUnknown,
    VaultRefused,
    VaultSealed,
    VaultUnavailable,
    check_key_name,
)

STARTED: Final = dt.datetime(2026, 12, 21, 14, 3, 9, 458000, tzinfo=dt.UTC)
RECEIVED: Final = dt.datetime(2026, 12, 21, 14, 5, tzinfo=dt.UTC)
KEY: Final = "reversion-2026-12"
REGION: Final = {"x": 40, "y": 20, "width": 64, "height": 96}


def _photo(**options: Any) -> dict[str, Any]:
    return submission(
        organization_id=uuid.uuid4(),
        plant_id=uuid.uuid4(),
        zone_id=uuid.uuid4(),
        node_id=uuid.uuid4(),
        standard_id=uuid.uuid4(),
        camera_id=uuid.uuid4(),
        started=STARTED,
        **options,
    )


def _with(photo: dict[str, Any], *regions: dict[str, int], **options: Any) -> dict[str, Any]:
    return with_patches(photo, [reversal_patch(photo, region, **options) for region in regions])


# --- Decisión del paso 6 -------------------------------------------------------------------------


def test_valid_patches_become_one_opaque_row_with_the_list_as_it_came() -> None:
    photo = _with(_photo(), REGION, {"x": 104, "y": 20, "width": 32, "height": 32})
    decision = reversal_decision(photo, RECEIVED)
    assert decision.dropped is None and decision.row is not None
    row = decision.row
    assert row.photo_id == uuid.UUID(photo["photo_id"])
    assert row.organization_id == uuid.UUID(photo["organization_id"])
    assert row.plant_id == uuid.UUID(photo["plant_id"])
    assert row.frame_at == dt.datetime.fromisoformat(photo["frame_at"])
    assert row.received_at == RECEIVED
    assert row.patch_count == 2
    assert row.patches == canonicalize(photo["reversal_patches"])
    assert json.loads(row.patches) == photo["reversal_patches"]
    assert row.patches_sha256 == hashlib.sha256(row.patches).hexdigest()
    # El repr nunca lleva los trozos.
    assert photo["reversal_patches"][0]["ciphertext_base64"][:24] not in repr(row)
    assert "patches=" not in repr(row)


def test_a_bad_sum_drops_every_patch_of_the_photo() -> None:
    photo = _with(_photo(), REGION, {"x": 104, "y": 20, "width": 32, "height": 32})
    photo["reversal_patches"][1]["ciphertext_sha256"] = "0" * 64
    decision = reversal_decision(photo, RECEIVED)
    assert (decision.row, decision.dropped) == (None, DropReason.HASH_MISMATCH)


@pytest.mark.parametrize(
    ("received", "expected"),
    [
        (dt.datetime(2026, 12, 1, tzinfo=dt.UTC), None),  # el mismo mes
        (dt.datetime(2027, 1, 31, 23, 59, tzinfo=dt.UTC), None),  # el mes siguiente
        (dt.datetime(2027, 2, 1, tzinfo=dt.UTC), DropReason.KEY_MONTH),  # dos meses después
        (dt.datetime(2026, 11, 30, 23, 59, tzinfo=dt.UTC), DropReason.KEY_MONTH),  # llave futura
    ],
    ids=["mismo-mes", "mes-siguiente", "dos-meses", "llave-futura"],
)
def test_the_key_month_is_the_reception_month_or_the_previous(
    received: dt.datetime, expected: DropReason | None
) -> None:
    decision = reversal_decision(_with(_photo(), REGION), received)
    assert decision.dropped is expected
    assert (decision.row is None) is (expected is not None)


def test_without_patches_there_is_nothing_to_decide() -> None:
    decision = reversal_decision(_photo(), RECEIVED)
    assert (decision.row, decision.dropped) == (None, None)


def test_the_notice_is_the_contract_one_and_the_retention_is_twelve_months() -> None:
    assert AuditOperation.REVERSAL_PATCHES_DROPPED.value == DROP_NOTICE
    assert RETENTION_MONTHS == 12


# --- Abrir un trozo con la bóveda (adaptador falso) ----------------------------------------------


def _open(vault: FakeReversalVault, photo: dict[str, Any], patch: dict[str, Any]) -> bytes:
    return asyncio.run(open_reversal_patch(vault, photo, patch))


def test_the_vault_opens_the_original_of_the_box() -> None:
    original = jpeg(REGION["width"], REGION["height"], marked=False, scan=b"original")
    photo = _with(_photo(), REGION, original=original)
    vault = FakeReversalVault([KEY])
    assert _open(vault, photo, photo["reversal_patches"][0]) == original
    assert vault.calls == [(KEY, 1)]


def _reason(vault: FakeReversalVault, photo: dict[str, Any], patch: dict[str, Any]) -> str:
    with pytest.raises(PatchNotOpened) as failed:
        _open(vault, photo, patch)
    return failed.value.reason


def test_an_altered_ciphertext_is_refused_before_asking_the_vault() -> None:
    photo = _with(_photo(), REGION)
    patch = dict(photo["reversal_patches"][0])
    data = bytearray(base64.b64decode(patch["ciphertext_base64"]))
    data[0] ^= 1
    patch["ciphertext_base64"] = base64.b64encode(bytes(data)).decode()
    vault = FakeReversalVault([KEY])
    assert _reason(vault, photo, patch) == "ciphertext_mismatch"
    assert vault.calls == []
    # Con la suma rehecha, la etiqueta GCM lo detecta.
    patch["ciphertext_sha256"] = hashlib.sha256(bytes(data)).hexdigest()
    assert _reason(vault, photo, patch) == "tag_invalid"


def test_a_patch_copied_to_another_photo_or_box_does_not_open() -> None:
    photo = _with(_photo(), REGION)
    patch = photo["reversal_patches"][0]
    vault = FakeReversalVault([KEY])
    other_photo = {**photo, "photo_id": str(uuid.uuid4())}
    assert _reason(vault, other_photo, patch) == "tag_invalid"
    moved = {**patch, "region": {**REGION, "x": REGION["x"] + 1}}
    assert _reason(vault, photo, moved) == "tag_invalid"
    burst = {**photo, "photo_index": 3}
    assert _reason(vault, burst, patch) == "tag_invalid"


def test_a_sealed_vault_or_a_destroyed_key_opens_nothing() -> None:
    photo = _with(_photo(), REGION)
    patch = photo["reversal_patches"][0]
    vault = FakeReversalVault([KEY])
    vault.sealed = True
    assert _reason(vault, photo, patch) == "vault_sealed"
    vault.sealed = False
    vault.destroy(KEY)
    assert _reason(vault, photo, patch) == "vault_key_unknown"
    # Un trozo de un mes no abre con la llave de otro.
    vault.add("reversion-2026-11")
    other = {**patch, "key": {"key_id": "reversion-2026-11", "key_version": 1}}
    assert _reason(vault, photo, other) in {"vault_refused", "tag_invalid"}


@pytest.mark.parametrize(
    ("original", "reason"),
    [
        (jpeg(REGION["width"] + 1, REGION["height"], marked=False), "wrong_size"),
        (jpeg(REGION["width"], REGION["height"], marked=False, exif=True), "hidden_data"),
        (jpeg(REGION["width"], REGION["height"], marked=False, trailing=b"x"), "hidden_data"),
        (b"no es un jpeg", "not_jpeg"),
    ],
    ids=["otra-caja", "exif", "cola", "no-jpeg"],
)
def test_what_is_opened_must_be_the_clean_jpeg_of_the_box(original: bytes, reason: str) -> None:
    photo = _with(_photo(), REGION, original=original)
    assert _reason(FakeReversalVault([KEY]), photo, photo["reversal_patches"][0]) == reason


# --- Adaptador de OpenBao ------------------------------------------------------------------------


def _token(tmp_path: Path) -> Path:
    path = tmp_path / "plataforma.token"
    path.write_text("token-sintetico-de-prueba\n", encoding="utf-8")
    return path


def _vault(tmp_path: Path, handler: Any) -> OpenBaoTransitVault:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=httpx.Timeout(5.0))
    return OpenBaoTransitVault(
        base_url="http://boveda:8200", token_file=_token(tmp_path), client=client
    )


def test_openbao_decrypts_with_the_versioned_prefix_and_the_token_of_the_file(
    tmp_path: Path,
) -> None:
    aes_key = bytes(range(32))
    wrapped = monthly_key(KEY).public_key().encrypt(aes_key, OAEP)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        prefix, version, encoded = body["ciphertext"].split(":")
        assert (prefix, version) == ("vault", "v1")
        plain = monthly_key(KEY).decrypt(base64.b64decode(encoded), OAEP)
        return httpx.Response(200, json={"data": {"plaintext": base64.b64encode(plain).decode()}})

    vault = _vault(tmp_path, handler)
    assert asyncio.run(vault.unwrap_key(KEY, 1, wrapped)) == aes_key
    (request,) = seen
    assert request.method == "POST"
    assert request.url.path == f"/v1/transit/decrypt/{KEY}"
    assert request.headers["X-Vault-Token"] == "token-sintetico-de-prueba"
    assert "token" not in repr(vault).lower()


@pytest.mark.parametrize(
    ("status", "error"),
    [(503, VaultSealed), (403, VaultRefused), (400, VaultRefused), (404, VaultKeyUnknown)],
)
def test_openbao_errors_have_their_closed_meaning(
    tmp_path: Path, status: int, error: type[Exception]
) -> None:
    vault = _vault(tmp_path, lambda request: httpx.Response(status, json={"errors": []}))
    with pytest.raises(error):
        asyncio.run(vault.unwrap_key(KEY, 1, bytes(512)))


@pytest.mark.parametrize(
    ("text", "error"),
    [("failed to RSA decrypt the ciphertext", VaultRefused), ("internal error", VaultUnavailable)],
)
def test_openbao_500_is_a_refusal_only_when_it_cannot_decrypt(
    tmp_path: Path, text: str, error: type[Exception]
) -> None:
    vault = _vault(tmp_path, lambda request: httpx.Response(500, json={"errors": [text]}))
    with pytest.raises(error):
        asyncio.run(vault.unwrap_key(KEY, 1, bytes(512)))


def test_openbao_reads_the_public_key_of_the_version(tmp_path: Path) -> None:
    pem = asyncio.run(FakeReversalVault([KEY]).public_key_pem(KEY, 1)).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("GET", f"/v1/transit/keys/{KEY}")
        return httpx.Response(200, json={"data": {"keys": {"1": {"public_key": pem}}}})

    vault = _vault(tmp_path, handler)
    assert asyncio.run(vault.public_key_pem(KEY, 1)) == pem.encode()
    with pytest.raises(VaultKeyUnknown):
        asyncio.run(vault.public_key_pem(KEY, 2))


@pytest.mark.parametrize(
    ("key_id", "version"),
    [
        ("reversion-2026-13", 1),
        ("reversion-2026-12/../../sys/seal", 1),
        ("../sys/seal", 1),
        ("otra-llave", 1),
        (KEY, 0),
        (KEY, 65_536),
    ],
)
def test_the_vault_is_only_asked_for_a_monthly_key(key_id: str, version: int) -> None:
    with pytest.raises(ValueError, match=r"llave|versión"):
        check_key_name(key_id, version)


# --- Sobres mal formados: siempre ``envelope_invalid`` -------------------------------------------


class _ShortKeyVault(FakeReversalVault):
    """Una bóveda que devuelve una clave que no es AES-256."""

    async def unwrap_key(self, key_id: str, key_version: int, wrapped_key: bytes) -> bytes:
        return (await super().unwrap_key(key_id, key_version, wrapped_key))[:16]


def _broken(patch: dict[str, Any], change: str) -> dict[str, Any]:
    broken = json.loads(json.dumps(patch))
    if change == "sin-region":
        del broken["region"]
    elif change == "sin-llave":
        del broken["key"]
    elif change == "llave-no-objeto":
        broken["key"] = "reversion-2026-12"
    elif change == "nonce-corto":
        broken["nonce_base64"] = base64.b64encode(b"\x00" * 8).decode()
    elif change == "nonce-no-base64":
        broken["nonce_base64"] = "no es base64!"
    elif change == "clave-cerrada-corta":
        broken["wrapped_key_base64"] = base64.b64encode(b"\x00" * 64).decode()
    return broken


@pytest.mark.parametrize(
    "change",
    [
        "sin-region",
        "sin-llave",
        "llave-no-objeto",
        "nonce-corto",
        "nonce-no-base64",
        "clave-cerrada-corta",
    ],
)
def test_a_malformed_envelope_is_envelope_invalid(change: str) -> None:
    photo = _with(_photo(), REGION)
    patch = _broken(photo["reversal_patches"][0], change)
    assert _reason(FakeReversalVault([KEY]), photo, patch) == "envelope_invalid"


def test_a_key_that_is_not_aes_256_is_envelope_invalid() -> None:
    photo = _with(_photo(), REGION)
    assert _reason(_ShortKeyVault([KEY]), photo, photo["reversal_patches"][0]) == "envelope_invalid"


@pytest.mark.parametrize("index", [None, 0], ids=["nulo", "cero"])
def test_a_missing_or_null_photo_index_is_zero_in_the_associated_data(index: int | None) -> None:
    original = jpeg(REGION["width"], REGION["height"], marked=False, scan=b"indice")
    photo = _with(_photo(), REGION, original=original)
    record = {"photo_id": photo["photo_id"], "photo_index": index}
    assert _open(FakeReversalVault([KEY]), record, photo["reversal_patches"][0]) == original
    without = {"photo_id": photo["photo_id"]}
    assert _open(FakeReversalVault([KEY]), without, photo["reversal_patches"][0]) == original
