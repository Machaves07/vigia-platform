"""El progreso de una exportación se publica al cambiar el porcentaje, no por cada foto.

Un paquete con fotos tiene miles de artefactos: una escritura en la base por cada uno la ocuparía
sin decir nada nuevo. Lo que no cambia el porcentaje lo publica el acompañante cada 30 s.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from vigia_platform.accreditation.export.worker import _Run


def test_m_progreso_por_foto_the_progress_is_written_once_per_percent() -> None:
    written: list[tuple[int, str]] = []

    async def publish(_: Any, __: Any, percent: int, artifact: str, ___: Any) -> None:
        written.append((percent, artifact))

    worker: Any = SimpleNamespace(
        _now=lambda: datetime(2026, 3, 1, tzinfo=UTC),
        _leases=SimpleNamespace(publish_progress=publish),
    )
    run = _Run(worker, SimpleNamespace(), SimpleNamespace())  # type: ignore[arg-type]

    async def compose() -> None:
        for done in range(1, 2001):
            await run.artifact_finished(f"photos/{done:06d}.jpg", done, 2000)

    asyncio.run(compose())
    assert [percent for percent, _ in written] == list(range(1, 100))
    assert written[0] == (1, "photos/000020.jpg")
