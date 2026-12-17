"""Archivos de terceros de la imagen (``tools/image_inputs.py``, A-147): nada sin fuente ni suma.

Con contenidos sintéticos y sin red: la descarga se sustituye. Cada rechazo deja el destino como
estaba. Las últimas pruebas leen el ``Dockerfile``: la construcción pasa por aquí y no se salta
ninguna comprobación.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools import image_inputs
from tools.image_inputs import ImageInput, InputError, fetch, load_manifest, main, pin, verify

BACKEND = Path(__file__).resolve().parents[2]
DATA = b"contenido sintetico\n"


def _blob(data: bytes) -> str:
    header = b"blob %d\0" % len(data)
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def _raw(**changes: Any) -> dict[str, Any]:
    return {
        "url": "https://fuente.example/v1/archivo.txt",
        "version": "v1",
        "size_bytes": len(DATA),
        "git_blob_sha1": _blob(DATA),
        "sha256": hashlib.sha256(DATA).hexdigest(),
        "license": "MIT",
        **changes,
    }


def _entry(**changes: Any) -> ImageInput:
    return ImageInput(name="archivo", **_raw(**changes))


def _manifest(tmp_path: Path, **changes: Any) -> Path:
    path = tmp_path / "manifiesto.json"
    path.write_text(json.dumps({"archivo": _raw(**changes)}), encoding="utf-8")
    return path


class Source:
    """Una fuente doble que anota lo que le piden."""

    def __init__(self, data: bytes = DATA) -> None:
        self.data = data
        self.asked: list[tuple[str, int]] = []

    def __call__(self, url: str, maximum: int) -> bytes:
        self.asked.append((url, maximum))
        return self.data


def test_fetch_writes_the_pinned_file(tmp_path: Path) -> None:
    target = tmp_path / "nuevo" / "archivo.txt"
    source = Source()
    fetch(_entry(), target, source)
    assert target.read_bytes() == DATA
    assert source.asked == [("https://fuente.example/v1/archivo.txt", len(DATA))]
    assert [p.name for p in target.parent.iterdir()] == ["archivo.txt"]  # sin temporales


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (DATA[:-1], "bytes"),
        (DATA + b"x", "bytes"),
        (b"C" + DATA[1:], "no es el archivo de la versión"),
        (b"", "bytes"),
    ],
)
def test_anything_else_stops_and_leaves_the_target_alone(
    tmp_path: Path, data: bytes, message: str
) -> None:
    target = tmp_path / "archivo.txt"
    target.write_bytes(b"anterior")
    with pytest.raises(InputError, match=message):
        fetch(_entry(), target, Source(data))
    assert target.read_bytes() == b"anterior"
    assert len(list(tmp_path.iterdir())) == 1


def test_the_sum_decides_even_without_a_git_identifier(tmp_path: Path) -> None:
    changed = b"C" + DATA[1:]
    with pytest.raises(InputError, match="SHA-256"):
        fetch(_entry(git_blob_sha1=None), tmp_path / "x", Source(changed))


def test_a_file_without_an_authorized_sum_never_reaches_the_network(tmp_path: Path) -> None:
    source = Source()
    with pytest.raises(InputError, match="sin suma SHA-256 autorizada"):
        fetch(_entry(sha256=None), tmp_path / "x", source)
    assert source.asked == []
    path = tmp_path / "archivo.txt"
    path.write_bytes(DATA)
    with pytest.raises(InputError, match="sin suma SHA-256 autorizada"):
        verify(_entry(sha256=None), path)


def test_verify_rejects_a_missing_or_changed_file(tmp_path: Path) -> None:
    path = tmp_path / "archivo.txt"
    with pytest.raises(InputError, match="no se puede leer"):
        verify(_entry(), path)
    path.write_bytes(DATA)
    verify(_entry(), path)
    path.write_bytes(DATA.upper())
    with pytest.raises(InputError):
        verify(_entry(), path)


def test_pin_prints_the_sum_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = _manifest(tmp_path, sha256=None)
    before = manifest.read_bytes()
    assert main(["--manifest", str(manifest), "pin", "archivo"], Source()) == 0
    assert capsys.readouterr().out.strip() == hashlib.sha256(DATA).hexdigest()
    assert manifest.read_bytes() == before
    with pytest.raises(InputError):
        pin(_entry(sha256=None), Source(b"otro"))


@pytest.mark.parametrize(
    "changes",
    [
        {"url": "http://fuente.example/archivo.txt"},
        {"url": "https://fuente.example/archivo.txt?v=1"},
        {"sha256": "abc"},
        {"sha256": "A" * 64},
        {"git_blob_sha1": "abc"},
        {"size_bytes": 0},
        {"sobra": 1},
    ],
)
def test_a_manifest_out_of_shape_stops_the_build(
    tmp_path: Path, changes: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = _manifest(tmp_path, **changes)
    source = Source()
    assert main(["--manifest", str(manifest), "fetch", "archivo", str(tmp_path / "x")], source) == 1
    assert source.asked == [] and not (tmp_path / "x").exists()
    assert capsys.readouterr().err.startswith("error: ")


def test_an_unknown_name_stops_the_build(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path)
    assert main(["--manifest", str(manifest), "verify", "otro", str(tmp_path / "x")]) == 1


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status

    def read(self, _: int) -> bytes:
        return DATA


@pytest.mark.parametrize("status", [301, 302, 404, 500])
def test_a_redirect_or_an_error_is_not_a_download(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """Seguir una redirección sería aceptar otra fuente."""

    class Connection:
        def __init__(self, *_: Any, **__: Any) -> None: ...
        def request(self, *_: Any) -> None: ...
        def getresponse(self) -> _Response:
            return _Response(status)

        def close(self) -> None: ...

    monkeypatch.setattr(image_inputs.http.client, "HTTPSConnection", Connection)
    with pytest.raises(InputError, match=str(status)):
        image_inputs.https_download("https://fuente.example/archivo.txt", 10)


# --- El manifiesto y el Dockerfile del repositorio -----------------------------------------------


def test_the_repository_pins_every_source_to_an_immutable_version() -> None:
    manifest = load_manifest()
    assert set(manifest) == {"breach-list-source", "breach-list-license", "rds-ca-us-east-1"}
    for name in ("breach-list-source", "breach-list-license"):
        entry = manifest[name]
        # Por commit, no por rama ni etiqueta: ese contenido no puede cambiar.
        assert re.match(
            r"https://raw\.githubusercontent\.com/danielmiessler/SecLists/[0-9a-f]{40}/", entry.url
        )
        assert entry.git_blob_sha1 is not None
    assert manifest["rds-ca-us-east-1"].url.startswith(
        "https://truststore.pki.rds.amazonaws.com/us-east-1/"
    )


def test_the_build_stops_on_any_of_the_three_files() -> None:
    text = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    stage = text[text.index(" AS inputs") : text.index("# --- Construcción")]
    (run,) = re.findall(r"^RUN (.*?)(?<!\\)\n", stage, re.M | re.S)
    steps = [" ".join(step.replace("\\\n", " ").split()) for step in run.split("&&")]
    assert [step.split()[:4] for step in steps[:3]] == [
        ["python", "image_inputs.py", "verify", "rds-ca-us-east-1"],
        ["python", "image_inputs.py", "fetch", "breach-list-source"],
        ["python", "image_inputs.py", "fetch", "breach-list-license"],
    ]
    assert steps[3].startswith("python build_pwned_top100k.py") and "--count" not in steps[3]
    assert len(steps) == 4 and "||" not in run and ";" not in run
    # La lista en claro no sale de la etapa; la generada va después de ``resources``.
    assert "COPY --from=inputs /out/ ./resources/" in text
    assert text.index("COPY backend/resources ./resources") < text.index("COPY --from=inputs")
    assert "/out/breach-source" not in text


def test_the_build_context_includes_the_tools_of_the_stage() -> None:
    ignore = (BACKEND.parent / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for name in ("image_inputs.py", "image_inputs.json", "build_pwned_top100k.py"):
        assert f"!backend/tools/{name}" in ignore
