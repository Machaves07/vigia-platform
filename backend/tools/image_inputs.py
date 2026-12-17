"""Archivos de terceros que necesita la imagen: fuente, versión y suma fijadas (A-147).

``image_inputs.json`` dice, por cada archivo, de dónde sale, su versión, su tamaño y su SHA-256. Si
falta un archivo, si no tiene suma autorizada o si lo que llega no es exactamente eso, la orden
termina en 1 sin dejar nada escrito y la construcción de la imagen se detiene.

- ``fetch <nombre> <destino>``: descarga por HTTPS desde el servidor fijado, sin seguir
  redirecciones y sin leer más bytes de los declarados, y solo escribe tras comprobar la suma.
- ``verify <nombre> <archivo>``: lo mismo con un archivo que ya está (el del repositorio).
- ``pin <nombre>``: lo que falta para autorizar un archivo. Descarga, comprueba el tamaño y, si
  consta, el identificador de git, e imprime la suma que hay que escribir en el manifiesto. No
  escribe nada: la suma entra en el repositorio con su revisión.

Solo biblioteca estándar: corre en la etapa de construcción, antes de instalar nada.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

MANIFEST: Final = Path(__file__).resolve().with_suffix(".json")
TIMEOUT_SECONDS: Final = 30
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_SHA1: Final = re.compile(r"[0-9a-f]{40}")

Download = Callable[[str, int], bytes]
"""``(url, máximo de bytes) -> contenido``."""


class InputError(Exception):
    """El archivo no está, no está autorizado o no es el fijado."""


@dataclass(frozen=True, slots=True)
class ImageInput:
    """Una entrada del manifiesto."""

    name: str
    url: str
    version: str
    size_bytes: int
    sha256: str | None
    git_blob_sha1: str | None
    license: str

    def check(self, data: bytes, *, authorized: bool = True) -> None:
        """``InputError`` si ``data`` no es, byte a byte, lo fijado."""
        if authorized and self.sha256 is None:
            raise InputError(
                f"{self.name}: sin suma SHA-256 autorizada en {MANIFEST.name}; nadie ha revisado "
                "todavía este archivo"
            )
        if len(data) != self.size_bytes:
            raise InputError(f"{self.name}: {len(data)} bytes; se esperaban {self.size_bytes}")
        if self.git_blob_sha1 is not None:
            header = f"blob {len(data)}\0".encode("ascii")
            found = hashlib.sha1(header + data, usedforsecurity=False).hexdigest()
            if found != self.git_blob_sha1:
                raise InputError(f"{self.name}: no es el archivo de la versión {self.version}")
        if self.sha256 is not None and hashlib.sha256(data).hexdigest() != self.sha256:
            raise InputError(f"{self.name}: la suma SHA-256 no es la autorizada")


def load_manifest(path: Path = MANIFEST) -> dict[str, ImageInput]:
    """Las entradas del manifiesto, con cada campo en su forma."""
    entries = {}
    for name, raw in json.loads(path.read_text(encoding="utf-8")).items():
        entry = ImageInput(name=name, **raw)
        parts = urllib.parse.urlsplit(entry.url)
        if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
            raise InputError(f"{name}: la fuente debe ser una dirección https sin consulta")
        if entry.sha256 is not None and _SHA256.fullmatch(entry.sha256) is None:
            raise InputError(f"{name}: sha256 debe ser 64 cifras hexadecimales en minúscula")
        if entry.git_blob_sha1 is not None and _SHA1.fullmatch(entry.git_blob_sha1) is None:
            raise InputError(f"{name}: git_blob_sha1 debe ser 40 cifras hexadecimales en minúscula")
        if entry.size_bytes < 1:
            raise InputError(f"{name}: size_bytes debe ser positivo")
        entries[name] = entry
    return entries


def https_download(url: str, maximum: int) -> bytes:
    """``GET`` con verificación de certificado. Una redirección es un error: cambiaría de fuente."""
    parts = urllib.parse.urlsplit(url)
    connection = http.client.HTTPSConnection(
        str(parts.hostname), parts.port or 443, timeout=TIMEOUT_SECONDS
    )
    try:
        connection.request("GET", parts.path)
        response = connection.getresponse()
        if response.status != http.client.OK:
            raise InputError(f"la fuente respondió {response.status}")
        # Un byte de más basta para saber que no es el archivo fijado.
        return response.read(maximum + 1)
    except (OSError, http.client.HTTPException) as error:
        raise InputError(f"no se pudo descargar: {type(error).__name__}") from None
    finally:
        connection.close()


def fetch(entry: ImageInput, target: Path, download: Download = https_download) -> None:
    """Descarga, comprueba y solo entonces deja ``target``, entero o nada."""
    if entry.sha256 is None:
        entry.check(b"")  # sin autorización no se sale a la red
    data = download(entry.url, entry.size_bytes)
    entry.check(data)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def verify(entry: ImageInput, path: Path) -> None:
    """``InputError`` si ``path`` falta o no es el archivo fijado."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise InputError(f"{entry.name}: no se puede leer {path.name} ({error.strerror})") from None
    entry.check(data)


def pin(entry: ImageInput, download: Download = https_download) -> str:
    """La suma SHA-256 de lo que publica la fuente, tras comprobar tamaño e identificador."""
    data = download(entry.url, entry.size_bytes)
    entry.check(data, authorized=False)
    return hashlib.sha256(data).hexdigest()


def main(argv: Sequence[str] | None = None, download: Download = https_download) -> int:
    parser = argparse.ArgumentParser(description="Archivos de terceros de la imagen.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("fetch", "verify", "pin"):
        sub = commands.add_parser(command)
        sub.add_argument("name")
        if command != "pin":
            sub.add_argument("path", type=Path)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        if args.name not in manifest:
            raise InputError(f"{args.name}: no está en {args.manifest.name}")
        entry = manifest[args.name]
        if args.command == "pin":
            print(pin(entry, download))
        elif args.command == "fetch":
            fetch(entry, args.path, download)
            print(f"{entry.name}: {entry.version}, {entry.size_bytes} bytes, suma comprobada")
        else:
            verify(entry, args.path)
            print(f"{entry.name}: {entry.version}, suma comprobada")
    except (InputError, TypeError, json.JSONDecodeError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
