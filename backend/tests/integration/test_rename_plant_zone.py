# ruff: noqa: F811 - ``api`` es la fixture importada del arnés de administración
"""Cambio de nombre de planta, área y zona de extremo a extremo (TASK-620; § 6 del plan).

Mismo arnés que ``test_areas.py`` (la aplicación real contra PostgreSQL 16 como ``vigia_app``).
Criterio **Renombrar** de TASK-620: ``PATCH`` del nombre de una planta, un área y una zona cambia
el nombre, deja el código igual y escribe su registro (``plant_renamed``, ``area_renamed``,
``zone_renamed``) con el nombre anterior y el nuevo, y su auditoría; un nombre vacío o de más de
120 caracteres responde ``400``. El mismo nombre no escribe nada. Después, todas las cadenas de la
organización verifican íntegras. Mutación ``m_renombrar_sin_registro``: sin el registro, estas
pruebas fallan.

Solo datos generados (NFR-CTR-43).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.examples.test_admin_routes import (
    Api,
    api,  # noqa: F401 - fixture del arnés de administración
)
from tests.integration.test_areas import Client, audited, records, verify_intact
from vigia_platform.identity.application.common import IdentityRejected, IdentityRejection

pytestmark = pytest.mark.integration


def _renamed(
    api: Api, client: Client, plant_id: str, record_type: str, before: int
) -> list[dict[str, Any]]:
    """Los registros ``record_type`` escritos en la cadena de la planta desde ``before``."""
    chain = records(api, client.organization_id, plant_id)[before:]
    return [content for kind, content in chain if kind == record_type]


def test_renaming_a_plant_keeps_its_code_and_records_both_names(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    (row,) = api.fetch("SELECT code FROM identity.plant WHERE plant_id = $1", uuid.UUID(plant_id))
    before = len(records(api, client.organization_id, plant_id))
    renamed = client.call("PATCH", f"/plants/{plant_id}", {"name": "Gachancipá"})
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["name"], renamed.json()["code"]) == ("Gachancipá", row["code"])
    # Sin listas: la respuesta no finge una planta sin zonas ni áreas.
    assert set(renamed.json()) == {
        "plant_id",
        "code",
        "name",
        "country",
        "data_region",
        "timezone",
        "status",
    }
    (content,) = _renamed(api, client, plant_id, "plant_renamed", before)
    assert (content["previous_name"], content["name"]) == (
        "Planta Gachancipá sintética",
        "Gachancipá",
    )
    assert content["plant_id"] == plant_id
    assert content["renamed_by"] == str(client.admin_id)
    (entry,) = audited(api, client.organization_id, "plant_renamed")
    assert (entry["resource_kind"], str(entry["resource_id"])) == ("plant", plant_id)
    assert str(entry["scope_plant_id"]) == plant_id and entry["filters"] is None
    (stored,) = api.fetch(
        "SELECT code, name FROM identity.plant WHERE plant_id = $1", uuid.UUID(plant_id)
    )
    assert (stored["code"], stored["name"]) == (row["code"], "Gachancipá")
    # El mismo nombre: responde igual y no escribe nada.
    same = client.call("PATCH", f"/plants/{plant_id}", {"name": "Gachancipá"})
    assert same.status_code == 200 and same.json()["name"] == "Gachancipá"
    assert len(_renamed(api, client, plant_id, "plant_renamed", before)) == 1
    assert len(audited(api, client.organization_id, "plant_renamed")) == 1
    verify_intact(api, client.organization_id)


def test_renaming_a_zone_keeps_its_code_area_and_node(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    area = client.area(plant_id)
    zone = client.zone(plant_id, area["area_id"]).json()
    before = len(records(api, client.organization_id, plant_id))
    renamed = client.call("PATCH", f"/zones/{zone['zone_id']}", {"name": "Zona Azul Pope"})
    assert renamed.status_code == 200, renamed.text
    view = renamed.json()
    assert (view["name"], view["code"], view["area_id"]) == (
        "Zona Azul Pope",
        zone["code"],
        area["area_id"],
    )
    (content,) = _renamed(api, client, plant_id, "zone_renamed", before)
    assert (content["previous_name"], content["name"]) == ("Zona sintética", "Zona Azul Pope")
    assert (content["zone_id"], content["plant_id"]) == (zone["zone_id"], plant_id)
    (entry,) = audited(api, client.organization_id, "zone_renamed")
    assert (entry["resource_kind"], str(entry["resource_id"])) == ("zone", zone["zone_id"])
    assert str(entry["scope_zone_id"]) == zone["zone_id"]
    hierarchy = client.call("GET", "/hierarchy").json()
    shown = {z["zone_id"]: z["name"] for p in hierarchy["plants"] for z in p["zones"]}
    assert shown[zone["zone_id"]] == "Zona Azul Pope"
    verify_intact(api, client.organization_id)


def test_renaming_an_area_keeps_its_code_and_records_both_names(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    area = client.area(plant_id, "Fabricación · POPE")
    before = len(records(api, client.organization_id, plant_id))
    renamed = client.call("PATCH", f"/areas/{area['area_id']}", {"name": "Fabricación"})
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["name"], renamed.json()["code"], renamed.json()["status"]) == (
        "Fabricación",
        area["code"],
        "active",
    )
    (content,) = _renamed(api, client, plant_id, "area_renamed", before)
    assert (content["previous_name"], content["name"]) == ("Fabricación · POPE", "Fabricación")
    (entry,) = audited(api, client.organization_id, "area_renamed")
    assert (entry["resource_kind"], str(entry["resource_id"])) == ("area", area["area_id"])
    verify_intact(api, client.organization_id)


@pytest.mark.parametrize("name", ["", "x" * 121])
def test_an_empty_or_too_long_name_is_rejected_without_writing(api: Api, name: str) -> None:
    client = Client(api)
    plant_id = client.plant()
    area = client.area(plant_id)
    zone_id = client.zone(plant_id, area["area_id"]).json()["zone_id"]
    before = records(api, client.organization_id, plant_id)
    for path in (f"/plants/{plant_id}", f"/zones/{zone_id}", f"/areas/{area['area_id']}"):
        response = client.call("PATCH", path, {"name": name})
        assert response.status_code == 400, (path, response.text)
        assert response.json()["code"] == "invalid_request"
    assert records(api, client.organization_id, plant_id) == before


def test_the_service_checks_the_name_before_touching_the_base(api: Api) -> None:
    client = Client(api)
    plant_id = client.plant()
    for name in ("", "x" * 121, "Planta\nnorte"):
        with pytest.raises(IdentityRejected) as raised:
            api.env.run(
                api.env.hierarchy().rename_plant(client.context(), uuid.UUID(plant_id), name)
            )
        assert raised.value.code in {
            IdentityRejection.FREE_TEXT_REJECTED,
            IdentityRejection.INVALID_VALUE,
        }
        assert raised.value.field == "/name"
