"""Autoridad que firma el certificado de la base en AWS (A-147).

RDS presenta un certificado de una autoridad propia de AWS, que no está entre las del sistema. La
imagen lleva el paquete de la región (``resources/rds/``, con su suma en
``tools/image_inputs.json``) y aquí vive su ruta por defecto, la misma para los cuatro procesos.

Fuera de los entornos de desarrollo, ninguna conexión sale sin comprobar el certificado y el nombre
del servidor: ni la de la aplicación ni la de la migración, que entra con el usuario maestro.
"""

from __future__ import annotations

import ssl
from pathlib import Path
from typing import Final

__all__ = [
    "DEFAULT_DATABASE_CA_PATH",
    "UNVERIFIED_TLS_ENVIRONMENTS",
    "DatabaseCaUnreadable",
    "verified_tls_context",
]

DEFAULT_DATABASE_CA_PATH: Final = (
    Path(__file__).resolve().parents[3] / "resources" / "rds" / "us-east-1-bundle.pem"
)
UNVERIFIED_TLS_ENVIRONMENTS: Final = frozenset({"local", "test", "integration"})
"""Los únicos entornos que admiten una base sin TLS verificado (contenedores locales)."""


class DatabaseCaUnreadable(Exception):
    """El paquete de autoridades falta o no contiene certificados."""

    def __init__(self) -> None:
        super().__init__("no se puede leer la autoridad del certificado de la base")


def verified_tls_context(path: str | None = None) -> ssl.SSLContext:
    """Contexto ``verify-full`` que solo confía en ``path`` (o en el paquete de la imagen)."""
    source = Path(path) if path else DEFAULT_DATABASE_CA_PATH
    try:
        context = ssl.create_default_context(cafile=str(source))
    except (OSError, ssl.SSLError):
        raise DatabaseCaUnreadable() from None
    if not context.get_ca_certs():
        raise DatabaseCaUnreadable()
    return context
