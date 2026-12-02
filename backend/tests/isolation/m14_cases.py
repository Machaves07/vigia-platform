"""Casos de aislamiento por ruta de M14 (salida a productivo de U-06; TASK-620, 618 y 630).

``test_route_isolation.py`` concatena ``M14_CASES`` a su ``CASES`` (como ``LAZ_CASES``) y
``uncovered`` exige un caso por cada ruta registrada: una ruta nueva de ``identity`` o de
``fleet`` de M14 sin su caso aquí deja la prueba en rojo. TASK-620 crea el manifiesto y es la
**única** tarea de M14 que edita ``test_route_isolation.py``; las demás (TASK-618 y TASK-630)
solo añaden aquí sus casos y, si el caso nombra un recurso que hay que sembrar, lo siembran en
``seed_m14_resources`` con su campo en ``Ids`` (``route_cases.py``). Las rutas de ``loop`` de
TASK-619 y 621 van a ``laz_cases.py``.

Cada caso, con los tipos de ``tests.isolation.route_cases``::

    (("PATCH", "/areas/{area_id}"), Case(Kind.RESOURCE, lambda i: Call(...))),

Con el contexto de A y el identificador conocido de un recurso de B, la ruta responde igual que
con uno inexistente (``not_found``) y no cambia ninguna fila de B. Solo datos generados.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Final

from tests.factories import uuid7
from tests.hierarchy_support import new_code
from tests.isolation.route_cases import Call, Case, Ids, Kind
from vigia_platform.catalog.adapters.postgres.catalog_query import PostgresCatalogQuery
from vigia_platform.fleet.adapters.http.shift_schedule import SHIFT_SCHEDULE_STATE_KEY
from vigia_platform.fleet.adapters.http.zone_minutes import ZONE_INDICATORS_STATE_KEY
from vigia_platform.fleet.application.shift_summary import ShiftScheduleService
from vigia_platform.fleet.application.zone_indicators import ZoneIndicators

__all__ = ["M14_CASES", "M14_DENIED_UNDER_CONCESSION", "m14_state", "seed_m14_resources"]


SHIFT_SCHEDULE_BODY: Final = {
    "shifts": [
        {"code": "T1", "start_local": "06:00", "end_local": "14:00"},
        {"code": "T2", "start_local": "14:00", "end_local": "22:00"},
        {"code": "T3", "start_local": "22:00", "end_local": "06:00"},
    ],
    "reason_es": "Horario de turnos sintético de la planta",
}
"""Los turnos de Gachancipá (TASK-618), con un motivo sintético."""

M14_DENIED_UNDER_CONCESSION: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        # TASK-618: hierarchy.read está en la columna del instalador, pero el horario es de la
        # operación de la planta, no de la puesta en marcha (como la configuración del lazo).
        ("GET", "/plants/{plant_id}/shift-schedule"),
        ("PUT", "/plants/{plant_id}/shift-schedule"),
    }
)
"""Rutas de M14 que el servicio deniega bajo concesión (con ``LAZ_DENIED_UNDER_CONCESSION``)."""


def m14_state(services: Any) -> Mapping[str, object]:
    """El ``app.state`` de las rutas de M14 con servicio propio, sobre la infraestructura de la
    prueba (``laz_cases.LazServices``: base, autorización, escritor, política de texto y reloj)."""
    return {
        SHIFT_SCHEDULE_STATE_KEY: ShiftScheduleService(
            database=services.database,
            writer=services.writer,
            authorizer=services.authorizer,
            free_text=services.free_text,
            clock=services.clock,
        ),
        # TASK-630: el minuto a minuto y los indicadores por turno, día y mes.
        ZONE_INDICATORS_STATE_KEY: ZoneIndicators(
            database=services.database,
            authorizer=services.authorizer,
            catalog=PostgresCatalogQuery(services.database),
            clock=services.clock,
        ),
    }


M14_CASES: Final[tuple[tuple[tuple[str, str], Case], ...]] = (
    # TASK-620: nivel área y cambio de nombre de planta y zona (hierarchy.manage).
    (
        ("POST", "/plants/{plant_id}/areas"),
        Case(
            Kind.RESOURCE,
            lambda i: Call(
                "POST",
                f"/plants/{i.plant}/areas",
                json={"code": new_code("AR"), "name": "Área sintética"},
            ),
        ),
    ),
    (
        ("PATCH", "/areas/{area_id}"),
        Case(
            Kind.RESOURCE,
            lambda i: Call("PATCH", f"/areas/{i.area}", json={"name": "Área renombrada"}),
        ),
    ),
    (
        ("PUT", "/zones/{zone_id}/area"),
        Case(
            Kind.RESOURCE,
            lambda i: Call("PUT", f"/zones/{i.zone}/area", json={"area_id": str(i.area)}),
        ),
    ),
    (
        ("PATCH", "/plants/{plant_id}"),
        Case(
            Kind.RESOURCE,
            lambda i: Call("PATCH", f"/plants/{i.plant}", json={"name": "Planta renombrada"}),
        ),
    ),
    (
        ("PATCH", "/zones/{zone_id}"),
        Case(
            Kind.RESOURCE,
            lambda i: Call("PATCH", f"/zones/{i.zone}", json={"name": "Zona renombrada"}),
        ),
    ),
    # TASK-618: el horario de turnos de la planta.
    (
        ("GET", "/plants/{plant_id}/shift-schedule"),
        Case(Kind.RESOURCE, lambda i: Call("GET", f"/plants/{i.plant}/shift-schedule")),
    ),
    (
        ("PUT", "/plants/{plant_id}/shift-schedule"),
        Case(
            Kind.RESOURCE,
            lambda i: Call("PUT", f"/plants/{i.plant}/shift-schedule", json=SHIFT_SCHEDULE_BODY),
        ),
    ),
    # TASK-630: minuto a minuto de la zona e indicadores por turno, día y mes (metrics.read).
    (
        ("GET", "/zones/{zone_id}/minutes"),
        Case(
            Kind.RESOURCE,
            lambda i: Call(
                "GET",
                f"/zones/{i.zone}/minutes",
                params={"from": "2026-01-05T05:00:00Z", "to": "2026-01-06T05:00:00Z"},
            ),
        ),
    ),
    (
        ("GET", "/indicators/shifts"),
        Case(
            Kind.RESOURCE,
            lambda i: Call(
                "GET",
                "/indicators/shifts",
                params={
                    "level": "area",
                    "id": str(i.area),
                    "from": "2026-01-01",
                    "to": "2026-01-31",
                    "group_by": "day",
                },
            ),
        ),
    ),
)
"""Un caso por método y plantilla de las rutas de M14 (``uncovered`` lo exige)."""


def seed_m14_resources(world: Any, ids: Ids) -> Ids:
    """Los recursos de M14 de la planta de ``ids`` (filas reales, como superusuario).

    TASK-620: un área activa de la planta, con el usuario de ``ids`` como autor.
    """
    area_id = uuid7()
    now = world.env.clock.now()
    world.env.execute(
        "INSERT INTO identity.area (area_id, organization_id, plant_id, code, name, created_at,"
        " created_by, updated_at, updated_by) VALUES ($1, $2, $3, $4, 'Área sintética', $5, $6,"
        " $5, $6)",
        area_id,
        ids.organization,
        ids.plant,
        new_code("AR"),
        now,
        ids.user,
    )
    return replace(ids, area=area_id)
