"""PR-LAZ-62: el catálogo de las 41 operaciones de U-04 no deja rutas sin aislar.

LC-LAZ §6 define 41 operaciones, aunque ``SUP-U05-35`` usa dos verbos sobre el mismo recurso de
preferencias, ``SUP-U05-16`` lee además el análisis en curso para retomarlo (VIG-363),
``SUP-U05-07`` lista los responsables posibles de la acción (TASK-583), ``SUP-U05-02`` lee
también la ficha de vida del mismo hallazgo (TASK-585) y ``SUP-U05-01`` también el histórico de
lo cerrado (TASK-586) y ``SUP-U05-02`` también la imagen de la foto del hallazgo
(TASK-589) y su secuencia (TASK-621), y ``SUP-U05-30``, la exposición medida del día (A-139)
y su resumen de la semana o el mes (A-139, entrega 3). Con lo pendiente y el resumen del
histórico (A-141) hay 55 rutas y 55 casos de aislamiento de las 41 operaciones; el plan de salida
a productivo añade el tratamiento por estándar (``LAZ_PLAN_OPERATION_CASES``, TASK-619: GET y PUT
con ``catalog.manage``), así que son 57 rutas y 57 casos (desde TASK-623 el GET del tratamiento
pide ``catalog.read``). Esta metapropiedad mantiene ambas fronteras sincronizadas: una ruta nueva,
una operación sin caso, una ruta pública o una clave de instalador del proveedor rompe la
prueba antes de llegar a producción.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

import pytest

from tests.isolation.laz_cases import (
    LAZ_CASES,
    LAZ_DENIED_UNDER_CONCESSION,
    LAZ_OPERATION_CASES,
    LAZ_PLAN_OPERATION_CASES,
)
from tests.isolation.route_cases import Kind
from vigia_platform.identity.authz.matrix import permissions_of
from vigia_platform.shared.api.app import build_openapi_app
from vigia_platform.shared.api.declarations import DeclaredRoute, iter_declared_routes
from vigia_platform.shared.context import Role

RouteKey = tuple[str, str]

U04_PREFIXES: Final = ("/loop", "/accreditation", "/notifications")
EXPECTED_OPERATIONS: Final = frozenset(f"SUP-U05-{number:02d}" for number in range(1, 42))
INSTALLER_PERMISSIONS: Final = frozenset(
    permission.value for permission in permissions_of(Role.PROVIDER_INSTALLER)
)
U04_NEW_PERMISSIONS: Final = frozenset(
    {
        "metrics.read",
        "exposure.read",
        "commitments.write",
        "vocabulary.manage",
        "closure_attachments.read",
    }
)
DENIED_REUSED_PERMISSIONS: Final = frozenset({"hierarchy.read", "notifications.read"})
U04_PERMISSIONS: Final = frozenset(
    {
        "actions.manage",
        "closure_attachments.read",
        "commitments.write",
        "executive_summary.read",
        "export.create",
        "exposure.read",
        "findings.classify",
        "findings.close_and_sign",
        "findings.read",
        "metrics.read",
        "notifications.read",
        "organization.settings",
        "review_package.read",
        "review_queue.resolve",
        "root_cause.analyze",
        "vocabulary.manage",
    }
)
# LC §6.10 añade hierarchy.read para SUP-U05-38 a las 16 claves del lazo. La nota del
# ticket conserva el recuento anterior; solo esta operación puede reutilizar la decimoséptima.
HIERARCHY_ROUTE: Final = ("GET", "/loop/plants/{plant_id}/configuration")
# TASK-619: el tratamiento por estándar es catálogo de la zona; el cambio usa ``catalog.manage``
# (solo el administrador, nunca el instalador). TASK-623: la lectura usa ``catalog.read``, que la
# columna del instalador sí tiene, así que el servicio la deniega bajo concesión como la
# configuración del lazo (``LAZ_DENIED_UNDER_CONCESSION``).
PLAN_READ_ROUTE: Final = ("GET", "/loop/zones/{zone_id}/standards/{standard_id}/treatment")
PLAN_PERMISSIONS: Final = {
    key: "catalog.read" if key == PLAN_READ_ROUTE else "catalog.manage"
    for keys in LAZ_PLAN_OPERATION_CASES.values()
    for key in keys
}
ALL_OPERATION_CASES: Final[Mapping[str, Collection[RouteKey]]] = {
    **LAZ_OPERATION_CASES,
    **LAZ_PLAN_OPERATION_CASES,
}


def u04_routes() -> dict[RouteKey, DeclaredRoute]:
    """Las rutas de U-04 declaradas por la aplicación que genera la especificación."""
    routes: dict[RouteKey, DeclaredRoute] = {}
    for route in iter_declared_routes(build_openapi_app().routes):
        if not route.path.startswith(U04_PREFIXES):
            continue
        for method in route.methods:
            routes[(method, route.path)] = route
    return routes


def operation_case_keys(
    operations: Mapping[str, Collection[RouteKey]] = ALL_OPERATION_CASES,
) -> set[RouteKey]:
    """Las rutas cubiertas por el catálogo de operaciones, sin contar dos veces preferencias."""
    return {key for keys in operations.values() for key in keys}


def uncovered_operation_cases(
    routes: Collection[RouteKey],
    operations: Mapping[str, Collection[RouteKey]] = ALL_OPERATION_CASES,
) -> list[str]:
    """Rutas de U-04 que no tienen una operación con caso de aislamiento."""
    missing = set(routes) - operation_case_keys(operations)
    return sorted(f"{method} {path}" for method, path in missing)


def test_pr_laz_62_every_operation_has_a_private_declared_route_and_case() -> None:
    routes = u04_routes()
    case_by_key = dict(LAZ_CASES)

    assert set(LAZ_OPERATION_CASES) == EXPECTED_OPERATIONS
    assert len(LAZ_OPERATION_CASES) == 41
    assert not set(LAZ_PLAN_OPERATION_CASES) & EXPECTED_OPERATIONS
    assert not operation_case_keys(LAZ_OPERATION_CASES) & set(PLAN_PERMISSIONS)
    assert set(routes) == operation_case_keys()
    assert set(case_by_key) == set(routes)
    # SUP-U05-35 tiene GET y PUT; SUP-U05-16, POST y la lectura del análisis en curso (VIG-363);
    # SUP-U05-07, POST y la lista de responsables posibles (TASK-583).
    # SUP-U05-02, el detalle y la ficha de vida del hallazgo (TASK-585); SUP-U05-01, la bandeja y
    # el histórico de lo cerrado (TASK-586); SUP-U05-02, la imagen de la foto (TASK-589) y su
    # secuencia (TASK-621). Fuera de las 41: GET y PUT del tratamiento por estándar (TASK-619),
    # y el control temporal y las soluciones en curso (A-143).
    assert len(case_by_key) == 59
    assert uncovered_operation_cases(routes) == []
    # La barrera CSRF por cada ruta (incluidos cuerpos y verbos) se ejecuta en PR-NUC-53:
    # tests/properties/test_csrf_barrier.py, no mediante pertenencia a una constante global.
    assert len(U04_PERMISSIONS) == 16

    for key, route in routes.items():
        (declaration,) = route.declarations
        assert declaration.permission is not None, key
        assert (
            declaration.permission in U04_PERMISSIONS
            or (key == HIERARCHY_ROUTE and declaration.permission == "hierarchy.read")
            or declaration.permission == PLAN_PERMISSIONS.get(key)
        ), key
        assert declaration.unauthenticated is None, key
        assert declaration.session is None, key
        assert declaration.node is None, key
        # Las cinco claves propias de U-04 no están en la columna del instalador. Dos claves
        # heredadas sí aparecen en ella, pero sus servicios las cierran bajo concesión (BR-LAZ-142).
        if declaration.permission in INSTALLER_PERMISSIONS:
            assert declaration.permission in DENIED_REUSED_PERMISSIONS or key == PLAN_READ_ROUTE, (
                key
            )
            assert key in LAZ_DENIED_UNDER_CONCESSION, key
        assert case_by_key[key].kind in (Kind.RESOURCE, Kind.OWN), key
        assert case_by_key[key].call is not None, key
    assert not U04_NEW_PERMISSIONS & INSTALLER_PERMISSIONS


def test_pr_laz_62_names_a_route_when_its_operation_loses_the_case() -> None:
    routes = u04_routes()
    without = dict(ALL_OPERATION_CASES)
    removed = without.pop("SUP-U05-41")

    expected = [f"{method} {path}" for method, path in sorted(removed)]
    assert uncovered_operation_cases(routes, without) == expected
    with pytest.raises(AssertionError, match="monthly-packages"):
        assert not uncovered_operation_cases(routes, without)
