"""Con qué nombre se guarda una descarga (O-98): se entiende, lleva su extensión y no inyecta nada.

- ``file_name`` deja solo lo que se puede escribir en cualquier sistema, con la extensión real;
- ``attachment_disposition`` escribe la cabecera de RFC 6266 y no admite un nombre sin limpiar;
- ``day_range`` dice los días de la planta con el último incluido, nunca una hora;
- la dirección firmada (S3 y relevo) no admite cambiarle el nombre.

Cada garantía lleva el nombre de su mutación (``m_…``).
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from dataclasses import fields
from datetime import UTC, datetime
from inspect import signature
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.store_relay_support import FakeS3, attachment_key, relay_storage
from tests.unit.test_storage import KEY, _storage
from tests.unit.test_storage_relay_token import clock, token_of
from vigia_platform.loop.adapters.attachments.read import ClosureAttachmentReader
from vigia_platform.loop.adapters.attachments.repository import StoredAttachment
from vigia_platform.loop.adapters.attachments.store import StoreCircuit
from vigia_platform.shared.download_name import (
    MAX_STEM_CHARS,
    attachment_disposition,
    day_range,
    file_name,
)
from vigia_platform.shared.storage import ObjectHead
from vigia_platform.shared.storage_relay import MAX_TOKEN_CHARS, RelayMethod, RelayTokenRejected

BOGOTA = "America/Bogota"
HEADER = re.compile(r"attachment; filename=\"([A-Za-z0-9._() -]+)\"; filename\*=UTF-8''([!-~]+)")


@pytest.mark.parametrize(
    ("stem", "extension", "expected"),
    [
        ("Expediente_2026-12-12_a_2026-12-15", "pdf", "Expediente_2026-12-12_a_2026-12-15.pdf"),
        ("foto de prueba.JPG", "jpg", "foto de prueba.jpg"),
        ("foto.jpg.jpg", "jpg", "foto.jpg"),
        ("acta.final", "pdf", "acta.final.pdf"),
        ("informe.exe", "pdf", "informe.exe.pdf"),
        ("../../etc/passwd", "png", "etc_passwd.png"),
        ('a"; filename="b.exe', "png", "a__ filename=_b.exe.png"),
        ("linea\r\nSet-Cookie: x=1", "png", "linea Set-Cookie_ x=1.png"),
        ("foto‮gpj.exe", "png", "fotogpj.exe.png"),
        ("con", "pdf", "archivo_con.pdf"),
        # Los dos que ``file_name`` daba y la cabecera rechazaba: no se habrían podido bajar nunca.
        ("a\u00ad\u0301", "pdf", "á.pdf"),
        ("con." + "x" * 110, "pdf", "archivo_con." + "x" * 88 + ".pdf"),
        ("  ...  ", "pdf", "archivo.pdf"),
        ("", "zip", "archivo.zip"),
    ],
)
def test_m_nombre_inyectable_the_name_can_be_written_anywhere(
    stem: str, extension: str, expected: str
) -> None:
    assert file_name(stem, extension) == expected


# Por su código: invisibles, tildes sueltas y los que al componerse son otro («;», «`», un espacio).
_INVISIBLE = [chr(code) for code in (0xAD, 0x200B, 0x202E, 0x301, 0x338, 0x37E, 0x1FEF, 0x2000)]
_PIECES = [
    "a",
    "<",
    "con",
    "CON",
    "nul",
    "com1",
    ".",
    "..",
    "-",
    "_",
    " ",
    "/",
    '"',
    ".pdf",
    ".zip",
]
_HOSTILE = st.lists(
    st.one_of(st.text(max_size=6), st.sampled_from([*_INVISIBLE, *_PIECES, "x" * 99])),
    max_size=12,
).map("".join)


@settings(max_examples=600)
@given(st.one_of(st.text(max_size=300), _HOSTILE), st.sampled_from(["pdf", "zip", "jpg", "png"]))
def test_m_nombre_que_no_baja_every_name_is_accepted_by_the_header(
    stem: str, extension: str
) -> None:
    name = file_name(stem, extension)
    assert name.endswith(f".{extension}") and len(name) <= MAX_STEM_CHARS + 20
    assert file_name(name, extension) == name  # limpiar otra vez no cambia nada
    found = HEADER.fullmatch(attachment_disposition(name))
    assert found is not None
    assert found[1].endswith(f".{extension}") and unquote(found[2]) == name


@pytest.mark.parametrize("name", ['a".pdf', "a/b.pdf", "a\nb.pdf", "sin_extension", "", ".pdf"])
def test_m_nombre_sin_limpiar_an_unclean_name_is_a_bug_not_a_header(name: str) -> None:
    with pytest.raises(ValueError, match="file_name"):
        attachment_disposition(name)


def test_the_header_keeps_the_accents_and_offers_a_plain_name() -> None:
    assert attachment_disposition("Revisión de mañana.pdf") == (
        'attachment; filename="Revision de manana.pdf";'
        " filename*=UTF-8''Revisi%C3%B3n%20de%20ma%C3%B1ana.pdf"
    )
    with pytest.raises(ValueError, match="extensión"):
        file_name("a", "p/f")


def test_m_limite_exclusivo_the_last_day_is_the_one_included() -> None:
    """Del 12 al 15 en Bogotá: el periodo termina a la medianoche del 16, que no entra."""
    start, end = datetime(2026, 12, 12, 5, tzinfo=UTC), datetime(2026, 12, 16, 5, tzinfo=UTC)
    assert day_range(start, end, BOGOTA) == "2026-12-12_a_2026-12-15"
    assert day_range(start, datetime(2026, 12, 13, 5, tzinfo=UTC), BOGOTA) == "2026-12-12"
    # Hasta ahora mismo: el día de hoy, sin la hora.
    assert day_range(start, datetime(2026, 12, 15, 19, 31, tzinfo=UTC), BOGOTA) == (
        "2026-12-12_a_2026-12-15"
    )
    with pytest.raises(ValueError, match="periodo"):
        day_range(start, start, BOGOTA)


def test_m_nombre_sin_firmar_an_s3_url_signs_its_name() -> None:
    storage = _storage()
    signatures = {}
    for name in ("Expediente_2026-12-12.pdf", "otro.pdf"):
        url = asyncio.run(storage.presign_attachment_get(KEY, filename=name)).url
        query = parse_qs(urlsplit(url).query)
        assert query["response-content-disposition"] == [attachment_disposition(name)]
        assert query["response-content-type"] == ["application/octet-stream"]
        signatures[name] = query["X-Amz-Signature"][0]
    assert len(set(signatures.values())) == 2
    with pytest.raises(ValueError, match="file_name"):
        asyncio.run(storage.presign_attachment_get(KEY, filename='a".pdf'))


def test_m_nombre_sin_firmar_a_relay_token_does_not_admit_another_name() -> None:
    relay = relay_storage(FakeS3(), clock())
    name = "Expediente_2026-12-12_a_2026-12-15.pdf"
    token = token_of(asyncio.run(relay.presign_attachment_get(attachment_key(), filename=name)).url)
    grant = relay.tokens.verify(token, RelayMethod.GET)
    assert grant.disposition == attachment_disposition(name)
    body, signature = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["cd"] = attachment_disposition("factura.pdf")
    forged = base64.urlsafe_b64encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).decode()
    with pytest.raises(RelayTokenRejected):
        relay.tokens.verify(f"{forged.rstrip('=')}.{signature}", RelayMethod.GET)


def test_the_longest_name_fits_in_the_token() -> None:
    relay = relay_storage(FakeS3(), clock())
    name = file_name("ñ" * 300, "pdf")
    url = asyncio.run(relay.presign_attachment_get(attachment_key(), filename=name)).url
    assert len(token_of(url)) < MAX_TOKEN_CHARS
    assert relay.tokens.verify(token_of(url), RelayMethod.GET).disposition is not None


def test_m_nombre_de_quien_sube_the_url_never_carries_what_the_uploader_wrote() -> None:
    """El nombre va en la dirección, y la dirección, en los registros de acceso del depósito: ni la
    ficha que se lee ni quien firma reciben el ``filename`` original."""
    assert "filename" not in {f.name for f in fields(StoredAttachment)}
    assert "filename" not in signature(ClosureAttachmentReader.read_url).parameters


@pytest.mark.parametrize("extension", ["jpg", "png", "pdf"])
def test_m_extension_de_quien_sube_the_extension_is_the_verified_type(extension: str) -> None:
    """La de la clave, que fijó el tipo verificado al subirlo; y la suma dice cuál es."""
    digest = "1a2b3c4d" + "0" * 56
    names: list[str] = []

    class Store:
        async def head_object(self, key: str) -> ObjectHead:
            return cast(
                ObjectHead,
                SimpleNamespace(version_id="v1", full_object_sha256_hex=digest, size_bytes=3),
            )

        async def presign_attachment_get(self, *_: Any, filename: str, **__: Any) -> Any:
            names.append(filename)
            return SimpleNamespace()

    reader = ClosureAttachmentReader(cast(Any, Store()), StoreCircuit(clock()))
    key = attachment_key(extension=extension)
    asyncio.run(reader.read_url(key, sha256=digest, size_bytes=3))
    assert names == [f"evidencia_1a2b3c4d.{extension}"]
    assert attachment_disposition(names[0])
