"""La composición de ``ExposureService`` en proceso (TASK-322; A-154, E5).

Vive aparte de ``accreditation.registration`` para que otras unidades la usen sin importar la
registración entera: el historial del lazo (``loop.adapters.http.services``) la necesita para el
riesgo controlado de sus días, y la registración importa rutas del lazo.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from vigia_platform.accreditation.exposure.service import ExposureService
from vigia_platform.catalog.adapters.postgres.query_ports import catalog_query_ports
from vigia_platform.ledger.application.coverage import CoverageService
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository

if TYPE_CHECKING:
    from vigia_platform.shared.runtime.units import UnitServices

__all__ = ["exposure_service"]


def exposure_service(services: UnitServices) -> ExposureService:
    """``ExposurePort`` (TASK-322) con los puertos de U-02 y U-03 en proceso; el paquete mensual
    (VIG-239), Métricas y el historial (A-154, E5) lo construyen igual."""
    database = services.database
    ports = catalog_query_ports(database)
    return ExposureService(
        database=database,
        authorizer=services.authorizer,
        catalog=ports.catalog,
        gates=ports.gates,
        coverage=CoverageService(
            database=database,
            audit=services.audit,
            clock=services.clock,
            metrics=services.metrics,
        ),
        settings=PostgresLoopConfigurationRepository(database),
        clock=services.clock,
    )
