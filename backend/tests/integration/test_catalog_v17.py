"""Adopción de vigia-contracts v1.7.0 (TASK-616): el catálogo de las 4 condiciones de Pope por las
rutas de SCR-04 y el latido minuto a minuto, contra PostgreSQL 16 real como ``vigia_app``.

- **Catálogo de las 4 condiciones**: señales (marcha con umbral analógico, P1, jumbo con
  antirrebote y puertas sin dato) con ``PUT /signals`` y los cuatro estándares con
  ``POST /standards`` (``guard_conditions`` de 1 y de 2 y la forma nueva de ``guard_bypass``):
  cada paso deja la versión ``n + 1`` firmada, con el sobre de v1.7.0 en el registro (versión 5 de
  ``catalog_version_published``).
- **Reglas**: umbral en una señal ``no_data`` (regla 10), escala plana (regla 9), dos condiciones
  sobre la misma señal (regla 8) o una forma de ``guard_bypass`` con energía: ``400`` y ninguna
  versión nueva.
- **Regresión** (BR-GOB-52): cambiar solo el umbral o solo el antirrebote de la marcha la deja
  pendiente con la matriz completa; cambiar solo una ``guard_conditions`` marca las filas del
  estándar; cambiar solo las variables de proceso sigue sin marcar (A-129 Q7). Mutación
  ``m_umbral_sin_regresion``: la detecta.
- **Concurrencia**: dos ``PUT`` de señales simultáneos dejan dos versiones consecutivas.
- **Latido**: con ``process_minutes`` válido responde como hoy; con una regla (11) rota,
  ``schema_invalid`` con el ``field`` del lector del contrato; uno de ``1.6.x`` sin el campo, igual
  que hoy. Los minutos no se guardan (TASK-631).

Solo datos sintéticos (al estilo de Pope; no es el catálogo de ninguna zona real).
"""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import json
import uuid
from collections.abc import Iterator
from typing import Any, Final

import httpx
import pytest
from vigia_contracts.models import api
from vigia_contracts.models.api import ContractValidationError

from tests.authz_support import Site
from tests.catalog_routes_support import (
    PRESENCE,
    REASON,
    CatalogRoutes,
    camera,
    catalog_routes_world,
    standard_body,
)
from tests.heartbeat_support import HeartbeatStack, NodeSite, heartbeat_stack
from tests.integration.conftest import PostgresEndpoint
from vigia_platform.catalog.domain import regression as regression_domain
from vigia_platform.catalog.domain.enums import CatalogChangedField
from vigia_platform.shared.signing.keys import format_timestamp

pytestmark = pytest.mark.integration

ENERGY_ON: Final = {"signal_role": "energy", "value": "asserted"}
RUN: Final = str(uuid.UUID(int=70_000, version=4))
P1: Final = str(uuid.UUID(int=70_001, version=4))
JUMBO: Final = str(uuid.UUID(int=70_002, version=4))
DOOR: Final = str(uuid.UUID(int=70_003, version=4))
THRESHOLD: Final = {
    "scale": {"at_4_ma": 0.0, "at_20_ma": 2000.0},
    "unit": "m_per_min",
    "asserted_above": 100.0,
}


def _signal(signal_id: str, code: str, role: str, channel: int, **extra: Any) -> dict[str, Any]:
    return {
        "signal_id": signal_id,
        "code": code,
        "role": role,
        "asserted_level": "high",
        "source": {"reader": "waveshare", "channel": channel},
        "description_es": f"Señal sintética {code}",
        **extra,
    }


SIGNALS: Final = [
    _signal(RUN, "MARCHA", "energy", 0, analog_threshold=THRESHOLD),
    _signal(P1, "P1-CERRADA", "guard", 1),
    _signal(JUMBO, "JUMBO-POS", "guard", 2, hold_ms=3_000),
    _signal(DOOR, "P2-CERRADA", "guard", 3, no_data=True),
]


def _conditions(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"signal_id": signal, "value": value} for signal, value in pairs]


MARCHA: Final = {"all_of": [PRESENCE, ENERGY_ON], "min_duration_ms": 0}
CONDITION_2: Final = {**MARCHA, "guard_conditions": _conditions((JUMBO, "asserted"))}
CONDITION_3: Final = {
    "all_of": [PRESENCE],
    "min_duration_ms": 0,
    "guard_conditions": _conditions((P1, "asserted")),
}
CONDITION_4: Final = {
    **MARCHA,
    "guard_conditions": _conditions((P1, "deasserted"), (JUMBO, "deasserted")),
}


@pytest.fixture(scope="module")
def routes(postgres_endpoint: PostgresEndpoint) -> Iterator[CatalogRoutes]:
    with catalog_routes_world(postgres_endpoint, "catalog_v17") as world:
        yield world


def _code(response: httpx.Response) -> tuple[int, str | None, str | None]:
    body = response.json()
    return response.status_code, body.get("code"), body.get("detail_code")


def _configured(routes: CatalogRoutes) -> tuple[Site, uuid.UUID, Any]:
    """Una zona productiva con su versión 1 (el estándar de la marcha, con las cámaras)."""
    site = routes.site()
    ((plant, zone),) = site.zones()
    routes.productive(site, plant, zone)
    admin = routes.member(site)
    body = {
        **standard_body(predicate=MARCHA, title="Persona con la máquina en marcha"),
        "zone_parameters": {
            "cameras": [camera(0), camera(1)],
            "minimum_coverage": {"required_count": 1, "required_camera_ids": []},
            "signals": SIGNALS,
            "thresholds": {"review": 0.4, "publication": 0.8},
            "clip_window": {"pre_seconds": 10, "post_seconds": 10},
            "episode": {"grouping_window_ms": 3000, "max_segment_ms": 900000},
        },
    }
    response = routes.request("POST", f"/zones/{zone}/standards", admin, body)
    assert response.status_code == 201, response.text
    return site, zone, admin


def _signals(routes: CatalogRoutes, zone: uuid.UUID, admin: Any, signals: Any) -> httpx.Response:
    return routes.request(
        "PUT", f"/zones/{zone}/signals", admin, {"signals": signals, "reason_es": REASON}
    )


def _standard(
    routes: CatalogRoutes, zone: uuid.UUID, admin: Any, family: str, predicate: Any, title: str
) -> httpx.Response:
    return routes.request(
        "POST",
        f"/zones/{zone}/standards",
        admin,
        standard_body(family=family, predicate=predicate, title=title),
    )


def _regression(routes: CatalogRoutes, admin: Any, zone: uuid.UUID) -> dict[str, Any]:
    response = routes.request("GET", f"/zones/{zone}/regression", admin)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# --- El catálogo de las 4 condiciones ---------------------------------------------------------


def test_the_four_conditions_catalog_is_published_one_version_per_step(
    routes: CatalogRoutes,
) -> None:
    _, zone, admin = _configured(routes)
    steps = [
        ("coexistence", CONDITION_2, "Persona en marcha con el jumbo en posición"),
        ("guard_bypass", CONDITION_3, "Persona con P1 cerrada"),
        ("coexistence", CONDITION_4, "Persona en marcha con P1 abierta y el jumbo fuera"),
    ]
    for expected, (family, predicate, title) in enumerate(steps, start=2):
        response = _standard(routes, zone, admin, family, predicate, title)
        assert response.status_code == 201, response.text
        assert response.json()["catalog_version"] == expected
    # Y las señales otra vez (el jumbo con otro antirrebote): la versión 5.
    changed = copy.deepcopy(SIGNALS)
    changed[2]["hold_ms"] = 2_000
    response = _signals(routes, zone, admin, changed)
    assert response.status_code == 200, response.text
    view = response.json()
    assert (view["catalog_version"], view["changed_fields"]) == (5, ["signals"])
    catalog = view["catalog"]
    assert catalog["signals"][0]["analog_threshold"] == THRESHOLD
    assert catalog["signals"][2]["hold_ms"] == 2_000
    predicates = [standard["predicate"] for standard in catalog["standards"]]
    assert CONDITION_3 in predicates and CONDITION_4 in predicates
    rows = routes.versions(zone)
    assert [row["catalog_version"] for row in rows] == [1, 2, 3, 4, 5]
    envelope = json.loads(rows[-1]["envelope"])
    assert envelope["payload"] == catalog and envelope["signature"]
    # El contrato vigente lee el sobre firmado tal cual (v1.7.0).
    api.parse_signed_zone_catalog(json.dumps(envelope).encode())
    published = routes.records(zone, "catalog_version_published")
    assert [r["content"]["catalog_version"] for r in published] == [1, 2, 3, 4, 5]
    schema_versions = routes.fetch(
        "SELECT r.schema_version FROM ledger.ledger_record r"
        " WHERE r.scope_zone_id = $1 AND r.record_type = 'catalog_version_published'",
        zone,
    )
    assert {row["schema_version"] for row in schema_versions} == {5}


# --- Reglas -----------------------------------------------------------------------------------


def _signals_with(index: int, **changes: Any) -> list[dict[str, Any]]:
    signals = copy.deepcopy(SIGNALS)
    signals[index] = {**signals[index], **changes}
    return signals


SIGNAL_RULES: Final = [
    pytest.param(_signals_with(3, analog_threshold=THRESHOLD), id="umbral-sin-dato"),
    pytest.param(_signals_with(3, hold_ms=1_000), id="antirrebote-sin-dato"),
    pytest.param(
        _signals_with(
            0, analog_threshold={**THRESHOLD, "scale": {"at_4_ma": 5.0, "at_20_ma": 5.0}}
        ),
        id="escala-plana",
    ),
    pytest.param(
        _signals_with(0, analog_threshold={**THRESHOLD, "asserted_above": 5000.0}),
        id="umbral-fuera-de-escala",
    ),
    pytest.param(
        _signals_with(0, asserted_level="low", analog_threshold=THRESHOLD), id="nivel-bajo"
    ),
]


@pytest.mark.parametrize("signals", SIGNAL_RULES)
def test_a_signal_rule_is_invalid_and_writes_nothing(
    routes: CatalogRoutes, signals: list[dict[str, Any]]
) -> None:
    _, zone, admin = _configured(routes)
    before = routes.written(zone)
    assert _code(_signals(routes, zone, admin, signals)) == (400, "invalid_request", None)
    assert routes.written(zone) == before


STANDARD_RULES: Final = [
    pytest.param(
        "coexistence",
        {**MARCHA, "guard_conditions": _conditions((P1, "deasserted"), (P1, "asserted"))},
        id="dos-condiciones-misma-senal",
    ),
    pytest.param(
        "guard_bypass",
        {**CONDITION_3, "all_of": [PRESENCE, ENERGY_ON]},
        id="bypass-de-senal-con-energia",
    ),
    pytest.param(
        "coexistence",
        {
            **MARCHA,
            "guard_conditions": _conditions(
                (P1, "deasserted"), (JUMBO, "deasserted"), (DOOR, "asserted")
            ),
        },
        id="tres-condiciones",
    ),
]


@pytest.mark.parametrize(("family", "predicate"), STANDARD_RULES)
def test_a_predicate_rule_is_named_and_writes_nothing(
    routes: CatalogRoutes, family: str, predicate: dict[str, Any]
) -> None:
    _, zone, admin = _configured(routes)
    before = routes.written(zone)
    response = _standard(routes, zone, admin, family, predicate, "Estándar inválido")
    assert _code(response) == (400, "invalid_request", "catalog_predicate_invalid")
    assert routes.written(zone) == before


# --- Regresión --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"analog_threshold": {**THRESHOLD, "asserted_above": 120.0}}, id="umbral"),
        pytest.param({"hold_ms": 500}, id="antirrebote"),
    ],
)
def test_changing_only_the_threshold_or_the_debounce_leaves_the_regression_pending(
    routes: CatalogRoutes, change: dict[str, Any]
) -> None:
    _, zone, admin = _configured(routes)
    assert _regression(routes, admin, zone)["state"] == "current"
    response = _signals(routes, zone, admin, _signals_with(0, **change))
    assert response.status_code == 200, response.text
    pending = _regression(routes, admin, zone)
    assert (pending["state"], pending["catalog_version"]) == ("pending", 2)
    (mark,) = [r["content"] for r in routes.records(zone, "walk_test_regression_marked")]
    assert mark["affected_row_ids"] == "all"


def test_m_umbral_sin_regresion_is_detected(
    routes: CatalogRoutes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutación: las señales dejan de cambiar toda la zona; la prueba de arriba cae."""
    monkeypatch.setattr(
        regression_domain,
        "ZONE_WIDE_FIELDS",
        regression_domain.ZONE_WIDE_FIELDS - {CatalogChangedField.SIGNALS},
    )
    _, zone, admin = _configured(routes)
    change = {"analog_threshold": {**THRESHOLD, "asserted_above": 120.0}}
    assert _signals(routes, zone, admin, _signals_with(0, **change)).status_code == 200
    assert _regression(routes, admin, zone)["state"] == "current"  # la de arriba exige pending


def test_changing_only_a_guard_condition_marks_the_rows_of_that_standard(
    routes: CatalogRoutes,
) -> None:
    _, zone, admin = _configured(routes)
    created = _standard(routes, zone, admin, "coexistence", CONDITION_2, "Con el jumbo")
    assert created.status_code == 201, created.text
    standard_id = next(
        s["standard_id"]
        for s in created.json()["catalog"]["standards"]
        if s["predicate"] == CONDITION_2
    )
    changed = {**MARCHA, "guard_conditions": _conditions((JUMBO, "deasserted"))}
    response = routes.request(
        "POST",
        f"/zones/{zone}/standards/{standard_id}/versions",
        admin,
        {"changes": {"predicate": changed}, "reason_es": REASON},
    )
    assert response.status_code in (200, 201), response.text
    pending = _regression(routes, admin, zone)
    assert pending["state"] == "pending"
    marks = [r["content"] for r in routes.records(zone, "walk_test_regression_marked")]
    # La primera marca es la del estándar nuevo; la segunda, la del cambio de su condición.
    assert len(marks) == 2 and marks[-1]["affected_row_ids"] != "all"
    assert len(marks[-1]["affected_row_ids"]) == 4  # las 4 posturas de ese estándar


def test_changing_only_the_process_variables_still_does_not_mark(routes: CatalogRoutes) -> None:
    _, zone, admin = _configured(routes)
    variables = {
        "before_ms": 30_000,
        "variables": [
            {
                "variable_id": str(uuid.UUID(int=71_000, version=4)),
                "code": "VEL-MAQ",
                "kind": "analog",
                "description_es": "Velocidad de la máquina",
                "source": {"reader": "waveshare", "channel": 0},
                "unit": "m_per_min",
                "scale": {"at_4_ma": 0.0, "at_20_ma": 2000.0},
                "decimals": 0,
            }
        ],
        "reason_es": REASON,
    }
    response = routes.request("PUT", f"/zones/{zone}/process-context", admin, variables)
    assert response.status_code == 200, response.text
    assert _regression(routes, admin, zone)["state"] == "current"
    assert routes.records(zone, "walk_test_regression_marked") == []


# --- Concurrencia -----------------------------------------------------------------------------


def test_two_simultaneous_signal_puts_leave_two_consecutive_versions(routes: CatalogRoutes) -> None:
    _, zone, admin = _configured(routes)
    routes.tick()
    headers = routes.headers(admin)
    path = f"/zones/{zone}/signals"
    bodies = [
        {"signals": _signals_with(0, hold_ms=100), "reason_es": REASON},
        {"signals": _signals_with(2, hold_ms=4_000), "reason_es": REASON},
    ]

    async def race() -> list[httpx.Response]:
        return list(
            await asyncio.gather(
                *(routes.client.put(path, json=body, headers=headers) for body in bodies)
            )
        )

    responses = routes.run(race())
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert sorted(r.json()["catalog_version"] for r in responses) == [2, 3]
    assert [row["catalog_version"] for row in routes.versions(zone)] == [1, 2, 3]


# --- Latido con process_minutes -----------------------------------------------------------------


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[HeartbeatStack]:
    with heartbeat_stack(postgres_endpoint, "heartbeat_v17") as built:
        yield built


@pytest.fixture(autouse=False)
def _release_instances(stack: HeartbeatStack) -> Iterator[None]:
    yield
    stack.run(stack.release())


def _minute(stack: HeartbeatStack, site: NodeSite, back: int = 1, **changes: Any) -> dict[str, Any]:
    now = stack.now()
    closed = now.replace(second=0, microsecond=0) - dt.timedelta(minutes=back)
    minute: dict[str, Any] = {
        "zone_id": str(site.zones[0]),
        "catalog_version": 1,
        "minute": format_timestamp(closed),
        "values": [],
        "signals": [],
        "running_ms": 30_000,
        "presence_ms": 20_000,
        "presence_running_ms": 10_000,
        "entries": 1,
        "conditions": [],
    }
    minute.update(changes)
    return minute


def _contract_field(body: dict[str, Any]) -> str | None:
    """El ``field`` que el lector del contrato da a ``body`` (el oráculo)."""
    try:
        api.parse_heartbeat(json.dumps(body).encode())
    except ContractValidationError as error:
        return error.field
    return None


@pytest.mark.usefixtures("_release_instances")
def test_a_heartbeat_with_valid_minutes_answers_as_today(stack: HeartbeatStack) -> None:
    site = stack.site()
    plain = stack.post(site)
    assert plain.status_code == 200, plain.text
    body = stack.body(site, process_minutes=[_minute(stack, site, 2), _minute(stack, site, 1)])
    response = stack.post(site, body)
    assert response.status_code == 200, response.text
    assert response.json().keys() == plain.json().keys()


@pytest.mark.usefixtures("_release_instances")
@pytest.mark.parametrize(
    "broken",
    [
        pytest.param({"presence_running_ms": 25_000}, id="presencia-en-marcha-mayor"),
        pytest.param({"running_ms": 60_001}, id="mas-de-un-minuto"),
    ],
)
def test_a_broken_rule_11_is_schema_invalid_with_its_field(
    stack: HeartbeatStack, broken: dict[str, Any]
) -> None:
    site = stack.site()
    body = stack.body(site, process_minutes=[_minute(stack, site, 1, **broken)])
    expected = _contract_field(body)
    assert expected is not None
    response = stack.post(site, body)
    assert response.status_code == 422, response.text
    assert (response.json()["code"], response.json().get("field")) == ("schema_invalid", expected)


@pytest.mark.usefixtures("_release_instances")
def test_repeating_a_zone_minute_is_schema_invalid(stack: HeartbeatStack) -> None:
    site = stack.site()
    minute = _minute(stack, site, 1)
    body = stack.body(site, process_minutes=[minute, dict(minute)])
    expected = _contract_field(body)
    response = stack.post(site, body)
    assert response.status_code == 422, response.text
    assert (response.json()["code"], response.json().get("field")) == ("schema_invalid", expected)


@pytest.mark.usefixtures("_release_instances")
def test_a_1_6_heartbeat_without_minutes_answers_as_today(stack: HeartbeatStack) -> None:
    site = stack.site()
    body = stack.body(site, contract_version="1.6.1")
    response = stack.post(site, body, version="1.6.1")
    assert response.status_code == 200, response.text
