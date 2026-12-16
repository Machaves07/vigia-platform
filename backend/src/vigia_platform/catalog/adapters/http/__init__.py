"""Interfaz HTTP de ``catalog`` para U-05 (SCR-04 y SCR-05; interfaces-para-u04-u05 §3).

- ``admissions``: prueba de admisión de tres preguntas (``catalog.manage``, ``catalog.read``).
- ``documents``: ``POST /documents`` (``commissioning.run``), concesión de subida de un documento
  firmado de planta (LC-GOB-05, VIG-143).
- ``gates``: estado de las compuertas (``catalog.read``), acta de alcance y revocación
  (``commissioning.run``) de una zona (LC-GOB-03, VIG-146).
- ``plant_policy``: política de hallazgos incerrables de la planta (``commissioning.run`` y
  ``catalog.read``; LC-GOB-03, VIG-146).
- ``catalog``, ``standards`` y ``parameters``: catálogo versionado y firmado de la zona, sus
  estándares y sus cinco rutas de parámetros (``catalog.read`` y ``catalog.manage``; LC-GOB-01,
  VIG-148).
- ``process_context``: variables de proceso de la zona, versión nueva sin regresión
  (``catalog.manage``; A-129, TASK-594).
- ``regression``: estado de la regresión del walk-test (``catalog.read``) y recaptura del encuadre
  (``commissioning.run``; LC-GOB-09, VIG-148).
- ``agreements``: política de firmantes de la planta, acuerdo de uso, confirmación de cada
  firmante y aprobación (``commissioning.run``, ``catalog.read`` y ``transparency.read``;
  LC-GOB-04, VIG-149).
- ``transparency``: vista de transparencia del COPASST (``transparency.read``; LC-GOB-04,
  VIG-149).
- ``walk_tests``: sesión de walk-test con matriz derivada, pasos cronometrados, pases y reapertura
  (``commissioning.run`` y ``catalog.read``; LC-GOB-06, VIG-150).
- ``occlusion``: prueba de oclusión por cámara con fecha límite y reevaluación perezosa
  (``commissioning.run``; LC-GOB-07, VIG-154).
- ``commissioning_records``: cierre del acta, muestras de exposición, acta estructurada y
  reejecución por regresión (``commissioning.run`` y ``catalog.read``; LC-GOB-08 y 09, VIG-158).

Los enrutadores no reciben dependencias al construirse (la especificación se exporta sin red,
NFR-NUC-52): en cada petición toman los servicios de ``CatalogHttp`` en ``app.state``, que la
unidad ``catalog`` deja con ``PlatformUnit.api_state`` (A-52). Sin ellos, ``internal_error``.
"""

from __future__ import annotations

from fastapi import APIRouter

from vigia_platform.catalog.adapters.http.admissions import admissions_router
from vigia_platform.catalog.adapters.http.agreements import agreements_router
from vigia_platform.catalog.adapters.http.catalog import catalog_router
from vigia_platform.catalog.adapters.http.commissioning_records import (
    commissioning_records_router,
)
from vigia_platform.catalog.adapters.http.documents import documents_router
from vigia_platform.catalog.adapters.http.gates import gates_router
from vigia_platform.catalog.adapters.http.occlusion import occlusion_router
from vigia_platform.catalog.adapters.http.parameters import parameters_router
from vigia_platform.catalog.adapters.http.plant_policy import plant_policy_router
from vigia_platform.catalog.adapters.http.process_context import process_context_router
from vigia_platform.catalog.adapters.http.regression import regression_router
from vigia_platform.catalog.adapters.http.services import CATALOG_STATE_KEY, CatalogHttp
from vigia_platform.catalog.adapters.http.standards import standards_router
from vigia_platform.catalog.adapters.http.transparency import transparency_router
from vigia_platform.catalog.adapters.http.walk_tests import walk_tests_router
from vigia_platform.catalog.adapters.http.zone_standing import zone_standing_router

__all__ = ["CATALOG_STATE_KEY", "CatalogHttp", "catalog_routers"]


def catalog_routers() -> tuple[APIRouter, ...]:
    """Los enrutadores de ``catalog`` que registra ``platform_units()``."""
    return (
        admissions_router(),
        documents_router(),
        gates_router(),
        plant_policy_router(),
        catalog_router(),
        standards_router(),
        parameters_router(),
        process_context_router(),
        regression_router(),
        agreements_router(),
        transparency_router(),
        zone_standing_router(),
        walk_tests_router(),
        occlusion_router(),
        commissioning_records_router(),
    )
