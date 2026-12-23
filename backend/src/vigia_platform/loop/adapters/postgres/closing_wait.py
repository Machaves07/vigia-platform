"""La espera de cierre del episodio en SQL (A-153; ``loop.domain.time_in_zone``).

``CLOSING_WAIT_JOIN`` se une a una consulta sobre ``loop.episode AS e`` y da la columna
``w.closing_wait_ms``: ``episode.grouping_window_ms`` de la versión del catálogo de la zona que
regía en ``e.ended_at`` (la misma comparación que ``CatalogQueryPort.catalog_at``:
``issued_at ≤ instante < superseded_at``), o ``NULL`` si no regía ninguna. El registro del
hallazgo cita el estándar, no la versión del catálogo, y el nodo compara la espera con el catálogo
del ciclo en que cierra: por eso manda la versión vigente al cierre, nunca la de hoy.

**Límite conocido:** el nodo adopta una versión nueva del catálogo con su latido, un rato después
de publicarse. Un episodio que cierra en ese rato se calcula con la espera nueva aunque el nodo
usara la anterior: la diferencia es como mucho la de las dos esperas, y si la nueva es más larga
que el episodio, la cifra sale aproximada y sin restar (``loop.domain.time_in_zone``). Lo resuelve
la fase 2 de A-153 (el nodo manda la última detección).

La usan el indicador de exposición (``accreditation.exposure.repository``) y el detalle del
hallazgo (``loop.application.detail``), para que los dos den el mismo tiempo en zona.
"""

from __future__ import annotations

from typing import Final

__all__ = ["CLOSING_WAIT_JOIN"]

CLOSING_WAIT_JOIN: Final = (
    " LEFT JOIN LATERAL (SELECT CAST(v.payload -> 'episode' ->> 'grouping_window_ms' AS integer)"
    " AS closing_wait_ms FROM catalog.zone_catalog_version AS v"
    " WHERE v.organization_id = e.organization_id AND v.plant_id = e.plant_id"
    " AND v.zone_id = e.zone_id AND v.issued_at <= e.ended_at"
    " AND (v.superseded_at IS NULL OR v.superseded_at > e.ended_at)"
    " ORDER BY v.catalog_version DESC LIMIT 1) AS w ON true"
)
