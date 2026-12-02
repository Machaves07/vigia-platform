"""Interfaz HTTP de ``fleet`` para U-05 (SCR-07; interfaces-para-u04-u05 §3.4 y «Versión 1.5»).

- ``nodes``: declaración (con reemplazo), zonas, códigos de alta, intentos, revocación y baja de
  un nodo (TASK-218).
- ``commissioning_clips``: ``GET /zones/{zone_id}/commissioning-clips`` (``catalog.read``), los
  clips de verificación de la zona para el selector del pase (nº 32, TASK-222).
- ``inventory``: ``GET /fleet/nodes`` y ``GET /fleet/nodes/{node_id}`` (``fleet.read``), el
  inventario con sus avisos y la historia de latidos (TASK-224).
- ``fleet_thresholds``: ``GET``/``PUT /plants/{plant_id}/fleet-thresholds`` (``fleet.read`` /
  ``fleet.manage``), los umbrales del panel por planta (TASK-224).
- ``target_versions``: ``POST /fleet/target-versions`` (``fleet.manage``), la versión objetivo de
  nodos de una planta con su ventana de mantenimiento informativa (TASK-226).
- ``fleet_alarms``: ``GET /fleet/alarms`` (``fleet.read``), las alarmas de flota por transición,
  activas y recientes (TASK-225).
- ``episode_photos``: ``GET /zones/{zone_id}/episode-photos`` y ``GET
  /episode-photos/{photo_id}/image`` (``commissioning.run``), los episodios de la sombra con su
  foto difuminada para la instaladora en SCR-06 (TASK-573, A-112).
- ``shift_schedule``: ``GET``/``PUT /plants/{plant_id}/shift-schedule`` (``hierarchy.read`` /
  ``organization.settings``), el horario de turnos de la planta (TASK-618), con su propio servicio
  en ``app.state`` (``SHIFT_SCHEDULE_STATE_KEY``).
- ``zone_minutes``: ``GET /zones/{zone_id}/minutes`` y ``GET /indicators/shifts``
  (``metrics.read``), el minuto a minuto de la zona y los indicadores por turno, día y mes de la
  organización a la zona (TASK-630), con su propio servicio en ``app.state``
  (``ZONE_INDICATORS_STATE_KEY``).

Los enrutadores no reciben dependencias al construirse (la especificación se exporta sin red,
NFR-NUC-52): en cada petición toman los servicios de ``FleetHttp`` en ``app.state``, que la unidad
``fleet`` deja con ``PlatformUnit.api_state`` (A-52). Sin ellos, ``internal_error``.
"""

from __future__ import annotations

from fastapi import APIRouter

from vigia_platform.fleet.adapters.http.commissioning_clips import commissioning_clips_router
from vigia_platform.fleet.adapters.http.episode_photos import episode_photos_router
from vigia_platform.fleet.adapters.http.fleet_alarms import alarms_router
from vigia_platform.fleet.adapters.http.fleet_thresholds import fleet_thresholds_router
from vigia_platform.fleet.adapters.http.inventory import inventory_router
from vigia_platform.fleet.adapters.http.nodes import nodes_router
from vigia_platform.fleet.adapters.http.services import FLEET_STATE_KEY, FleetHttp
from vigia_platform.fleet.adapters.http.shift_schedule import shift_schedule_router
from vigia_platform.fleet.adapters.http.target_versions import target_versions_router
from vigia_platform.fleet.adapters.http.zone_minutes import zone_minutes_router

__all__ = ["FLEET_STATE_KEY", "FleetHttp", "fleet_routers"]


def fleet_routers() -> tuple[APIRouter, ...]:
    """Los enrutadores de ``fleet`` que registra ``platform_units()``."""
    return (
        nodes_router(),
        commissioning_clips_router(),
        inventory_router(),
        fleet_thresholds_router(),
        target_versions_router(),
        alarms_router(),
        episode_photos_router(),
        shift_schedule_router(),
        zone_minutes_router(),
    )
