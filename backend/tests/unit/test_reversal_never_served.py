"""Los trozos originales cifrados nunca se sirven (contrato v1.8.0; difuminado reversible).

La plataforma guarda ``reversal_patches`` como dato opaco en ``fleet.episode_photo_reversal`` y los
**quita** de todo lo que sirve fuera de la ingesta (consola, expediente, API, exportación). Dos
pruebas estructurales, sin base:

- **El código**: en todo ``src/`` (búsqueda en el texto completo, también comentarios y
  documentación) el nombre de la tabla ``episode_photo_reversal`` y el símbolo
  ``EPISODE_PHOTO_REVERSAL`` solo aparecen en los archivos de la ingesta y del borrado diario. Y de
  sus sentencias SQL, solo dos nombran la tabla: el ``INSERT`` de la ingesta y el ``DELETE`` del
  borrado, que devuelve solo ``photo_id``. Así ningún repositorio de lectura puede devolverlos sin
  que esta prueba falle.
- **La API publicada** (``openapi/app.yaml``): **ninguna respuesta** de ninguna ruta (consola,
  expediente, exportación, nodos) contiene ``reversal_patches``, ni directa ni transitivamente por
  sus ``$ref``; y si algún cuerpo de petición lo nombra, es solo el de ``post_episode_photo``.

La prueba de integración ``test_episode_photo_reversal`` lo comprueba además en las rutas que
sirven la foto, con trozos guardados de verdad.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import yaml

BACKEND: Final = Path(__file__).resolve().parents[2]
SOURCE: Final = BACKEND / "src" / "vigia_platform"
OPENAPI: Final = BACKEND / "openapi" / "app.yaml"
TABLE: Final = "episode_photo_reversal"
FIELD: Final = "reversal_patches"

SYMBOL: Final = "EPISODE_PHOTO_REVERSAL"
TEXT_ALLOWED: Final = frozenset(
    {
        "fleet/adapters/postgres/episode_photo_store.py",  # el INSERT de la ingesta
        "fleet/adapters/postgres/episode_photo_queries.py",  # el DELETE de los 12 meses
        "fleet/adapters/postgres/tables.py",  # nombre y tipos de las columnas, sin consultas
        "fleet/application/episode_photos.py",  # la ingesta (documentación)
        "fleet/application/episode_photo_purge.py",  # el borrado diario (documentación)
        "fleet/domain/reversal_patches.py",  # la decisión del paso 6 (documentación)
    }
)
"""Los únicos archivos de ``src/`` que pueden nombrar la tabla o su símbolo, en cualquier parte."""
ALLOWED_STATEMENTS: Final = {
    "fleet/adapters/postgres/episode_photo_store.py": "INSERT INTO fleet.episode_photo_reversal",
    "fleet/adapters/postgres/episode_photo_queries.py": "DELETE FROM fleet.episode_photo_reversal",
}
"""Las únicas sentencias que nombran la tabla: guardar (ingesta) y borrar (12 meses)."""
_SQL: Final = re.compile(r"^\s*(SELECT|INSERT|DELETE|UPDATE|WITH|COPY)\b", re.IGNORECASE)


def _statements(path: Path) -> Iterator[str]:
    """Las sentencias SQL del módulo: cada cadena que empieza por un verbo de SQL, con los trozos
    concatenados de su expresión ya juntos (``text("SELECT …" " FROM …")``)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _SQL.match(node.value):
                yield node.value
        elif isinstance(node, ast.BinOp | ast.JoinedStr):
            parts = [
                n.value
                for n in ast.walk(node)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)
            ]
            joined = "".join(parts)
            if _SQL.match(joined):
                yield joined


def test_the_table_and_its_symbol_are_named_only_by_the_ingest_and_the_purge() -> None:
    naming = {
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".sql", ".json", ".yaml", ".yml", ".toml", ".md", ".txt"}
        and (TABLE in (text := path.read_text(encoding="utf-8")) or SYMBOL in text)
    }
    assert naming <= TEXT_ALLOWED, sorted(naming - TEXT_ALLOWED)
    # Y el símbolo de SQLAlchemy, solo donde se define (tables.py) y donde se usa para escribir o
    # borrar (que hoy no lo usan: van por ``text()``).
    with_symbol = {
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*.py")
        if SYMBOL in path.read_text(encoding="utf-8")
    }
    assert with_symbol <= {"fleet/adapters/postgres/tables.py"}, sorted(with_symbol)


def test_only_the_ingest_and_the_daily_purge_name_the_table_in_sql() -> None:
    naming: dict[str, list[str]] = {}
    for path in sorted(SOURCE.rglob("*.py")):
        relative = path.relative_to(SOURCE).as_posix()
        found = [s for s in _statements(path) if re.search(rf"\b{TABLE}\b", s)]
        if found:
            naming[relative] = found
    assert set(naming) == set(ALLOWED_STATEMENTS), naming
    for module, statement in ALLOWED_STATEMENTS.items():
        (sql,) = naming[module]
        assert sql.lstrip().startswith(statement), (module, sql)
    # El borrado solo elige ``photo_id`` de la misma tabla y solo devuelve ``photo_id``: nunca
    # los trozos.
    purge = naming["fleet/adapters/postgres/episode_photo_queries.py"][0]
    assert purge.rstrip().endswith("RETURNING r.photo_id")
    assert "patches" not in purge.replace(TABLE, "")


def test_no_read_model_knows_the_field() -> None:
    """Fuera de la ingesta y de la apertura con la bóveda, ningún módulo nombra el campo."""
    allowed = {
        # La ingesta: decidir, guardar y dejar la constancia.
        "fleet/domain/reversal_patches.py",
        "fleet/application/episode_photos.py",
        "fleet/adapters/postgres/episode_photo_store.py",
        "node_api/routes/episode_photos.py",
        "ledger/application/audit_writer.py",
        # El borrado a los 12 meses (solo ``photo_id``).
        "fleet/application/episode_photo_purge.py",
        "fleet/adapters/postgres/episode_photo_queries.py",
        # La apertura con la bóveda (sin cablear a ninguna pantalla).
        "fleet/application/reversal_opening.py",
        "shared/reversal_vault.py",
    }
    naming = {
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*.py")
        if FIELD in path.read_text(encoding="utf-8")
    }
    assert naming <= allowed, naming - allowed


def _resolve(document: dict[str, Any], node: Any, seen: set[str]) -> Iterator[Any]:
    """Todos los nodos alcanzables desde ``node`` siguiendo los ``$ref`` locales."""
    if isinstance(node, dict):
        reference = node.get("$ref")
        if isinstance(reference, str) and reference.startswith("#/") and reference not in seen:
            seen.add(reference)
            target: Any = document
            for part in reference[2:].split("/"):
                target = target[part]
            yield from _resolve(document, target, seen)
        yield node
        for value in node.values():
            yield from _resolve(document, value, seen)
    elif isinstance(node, list):
        for value in node:
            yield from _resolve(document, value, seen)


def _mentions(document: dict[str, Any], node: Any) -> bool:
    return any(
        isinstance(item, dict)
        and isinstance(item.get("properties"), dict)
        and FIELD in item["properties"]
        for item in _resolve(document, node, set())
    )


def test_no_published_response_carries_the_patches() -> None:
    document = yaml.safe_load(OPENAPI.read_text(encoding="utf-8"))
    requests_with_field: set[str] = set()
    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue
            name = operation.get("operationId", f"{method} {path}")
            assert not _mentions(document, operation["responses"]), name
            if _mentions(document, operation.get("requestBody", {})):
                requests_with_field.add(name)
    assert requests_with_field <= {"post_episode_photo"}, json.dumps(sorted(requests_with_field))
