"""``UnauditedCoverage`` solo se usa donde debe (A-154, E3; BR-NUC-59).

La línea de tiempo sin la entrada ``coverage_read`` existe solo para el comprobador de solo lectura
(``accreditation.coherence.reader``). Cablearla en otro sitio, por ejemplo en una ruta, dejaría de
auditar la cobertura que se enseña a una persona. Esta prueba recorre ``src/`` y exige que el
nombre no aparezca en ningún otro módulo, ni importado ni mencionado.
"""

from __future__ import annotations

from pathlib import Path

import vigia_platform
from vigia_platform.ledger.application import coverage

SOURCE = Path(vigia_platform.__file__).resolve().parent
ALLOWED = frozenset({"ledger/application/coverage.py", "accreditation/coherence/reader.py"})


def test_unaudited_coverage_lives_only_in_the_coverage_module_and_the_checker() -> None:
    found = {
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*.py")
        if "UnauditedCoverage" in path.read_text(encoding="utf-8")
    }
    assert found == ALLOWED


def test_unaudited_coverage_is_not_exported() -> None:
    assert "UnauditedCoverage" not in coverage.__all__
