"""El nombre con que se guarda una descarga (O-98; RFC 6266 y 8187).

Sin nombre, el navegador toma el último tramo de la dirección («object») y Windows no sabe con qué
abrirlo. Quien pide la descarga da el nombre, y ese nombre va **firmado** con la dirección: en S3
como ``response-content-disposition`` y en el relevo local dentro del token. Cambiarlo invalida la
firma.

- ``file_name(stem, extension)`` compone un nombre que se puede guardar en cualquier sistema: sin
  rutas, comillas, saltos de línea, caracteres de control ni de dirección del texto (los que hacen
  leer ``gpj.exe`` como otra cosa), y con la extensión **real** del objeto al final.
- ``attachment_disposition(name)`` escribe la cabecera: ``filename`` en ASCII para quien no entienda
  otra cosa y ``filename*`` en UTF-8. Solo admite un nombre que ya salió de ``file_name``: uno sin
  limpiar es un defecto de quien llama, no algo que arreglar en silencio.
- ``day_range(starts_at, ends_at, timezone)``: los días de un periodo en la hora de la planta, con
  el **último incluido** (``ends_at`` es exclusivo). Solo días: una hora exacta en el nombre diría
  cuándo fue algo en una zona unipersonal.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Final
from urllib.parse import quote
from zoneinfo import ZoneInfo

__all__ = [
    "FALLBACK_STEM",
    "MAX_STEM_CHARS",
    "attachment_disposition",
    "day_range",
    "file_name",
]

MAX_STEM_CHARS: Final = 100
"""Sin la extensión: cabe en cualquier sistema de archivos y en el token del relevo."""
FALLBACK_STEM: Final = "archivo"
"""Cuando no queda nada que se pueda escribir."""
_EXTENSION: Final = re.compile(r"[a-z0-9]{1,8}")
_FORBIDDEN: Final = re.compile(r"""[\\/:*?"<>|;%'`$&]""")
"""Los que Windows no admite y los que podrían cortar la cabecera o pasar por una orden."""
_RESERVED: Final = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)
"""Nombres que Windows reserva para dispositivos."""
_PLAIN: Final = re.compile(r"[^A-Za-z0-9._() -]")


def _writable(value: str) -> str:
    """``value`` sin lo que no puede ir en un nombre de archivo."""
    kept = "".join(
        " " if char.isspace() else char
        for char in value
        # C*: control, formato (dirección del texto, ancho cero), sustitutos y sin asignar.
        if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    # Se compone **después** de quitar los invisibles: uno entre la letra y su tilde las separaba.
    return " ".join(_FORBIDDEN.sub("_", unicodedata.normalize("NFC", kept)).split())


def file_name(stem: str, extension: str) -> str:
    """``stem.extension``, limpio; ``extension`` es la del objeto, no la que diga ``stem``.

    Lo que devuelve lo admite siempre ``attachment_disposition``: cada paso se repite hasta que no
    queda nada que cambiar, también el recorte después de anteponer ``archivo_``."""
    if _EXTENSION.fullmatch(extension) is None:
        raise ValueError("la extensión es de letras minúsculas y cifras")
    clean, before = stem, None
    while clean != before:  # «foto.jpg.jpg», «foto.jpg-.jpg», «con.» y cien letras…
        before = clean
        clean = _writable(clean)
        if clean.lower().endswith(f".{extension}"):
            clean = clean[: -len(extension) - 1]
        clean = clean.strip(" .-_")
        if not any(char.isalnum() for char in clean):
            clean = FALLBACK_STEM
        if _RESERVED.fullmatch(clean) is not None:
            clean = f"{FALLBACK_STEM}_{clean}"
        clean = clean[:MAX_STEM_CHARS].strip(" .-_")
    return f"{clean}.{extension}"


def attachment_disposition(name: str) -> str:
    """``Content-Disposition`` de una descarga con su nombre (RFC 6266)."""
    stem, dot, extension = name.rpartition(".")
    if not dot or file_name(stem, extension) != name:
        raise ValueError("el nombre de una descarga sale de file_name")
    decomposed = unicodedata.normalize("NFKD", name)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    ascii_name = file_name(_PLAIN.sub("_", plain).rpartition(".")[0], extension)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def day_range(starts_at: datetime, ends_at: datetime, timezone: str) -> str:
    """``2026-12-12_a_2026-12-15``, o ``2026-12-12`` si es un solo día."""
    if ends_at <= starts_at:
        raise ValueError("el periodo termina después de empezar")
    zone = ZoneInfo(timezone)
    first = starts_at.astimezone(zone).date()
    last = (ends_at - timedelta(microseconds=1)).astimezone(zone).date()
    return first.isoformat() if first == last else f"{first.isoformat()}_a_{last.isoformat()}"
