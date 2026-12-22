"""``vigia-admin zone-counts-from`` (A-152) contra PostgreSQL real, como ``vigia_app``.

- La fija, la corrige y la quita, con confirmación, y deja una sola entrada
  ``zone_counts_from_changed`` por cambio en la cadena de la proveedora, con el operador y las dos
  fechas; sin confirmar, con ``--dry-run`` o sin cambio, no escribe nada.
- La cadena de auditoría sigue verificando con la operación nueva.
- La fecha es siempre un día 1.
- Se niega si hay un informe mensual sellado del mes de la fecha nueva o de la que había, o de uno
  posterior; uno anterior no estorba.
- Antes de confirmar dice qué meses sellaría la próxima pasada por el cambio; y quitar una fecha que
  ya llegó exige ``--clear-started``.
- Una zona de otra organización no existe para la orden.

Solo datos generados.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest

from tests.accreditation_db import AccreditationScope, monthly_package
from tests.counts_from_support import arrived
from tests.fleet_enrollment_support import EnrollmentWorld, enrollment_world
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_admin_node_configuration import Admin
from tests.loop_db import LoopScope, finding_state
from tests.verify_support import CHECKPOINT_KEY, StaticKeys, system_context
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    ExitCode,
    Streams,
    build_parser,
    execute,
)
from vigia_platform.ledger.adapters.integrity_store import SqlIntegrityStore
from vigia_platform.ledger.chain.checkpoints import ChainKind
from vigia_platform.ledger.chain.verify import IntegrityService, VerificationMode
from vigia_platform.loop.config.parameters import LoopSettings, PlantLoopConfiguration
from vigia_platform.loop.config.repository import PostgresLoopConfigurationRepository

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def admin(postgres_endpoint: PostgresEndpoint) -> Iterator[Admin]:
    with enrollment_world(postgres_endpoint, "zone_counts_from_admin") as built:
        world: EnrollmentWorld = built
        yield Admin(world.fleet.authz, world.fleet.database)


class Zone:
    def __init__(self, admin: Admin) -> None:
        site = admin.authz.add_site(plants=1, zones_per_plant=1)
        self.admin = admin
        self.organization: uuid.UUID = site.organization_id
        ((self.plant, (self.zone,)),) = site.plants.items()
        (row,) = admin.authz.fetch("SELECT code FROM identity.zone WHERE zone_id = $1", self.zone)
        self.code = str(row["code"])

    told = ""
    """Lo que la última orden dijo por la salida de errores."""

    def operates(self) -> None:
        """El uso aprobado desde ahora y la configuración del lazo de su planta, que sella el día
        1."""
        authz = self.admin.authz
        authz.execute(
            "INSERT INTO catalog.gate_state_history (organization_id, plant_id, zone_id, gate,"
            " status, effective_from, decided_by, ledger_record_id, record_id)"
            " VALUES ($1, $2, $3, 'usage', 'approved', $4, $5, gen_random_uuid(),"
            " gen_random_uuid())",
            self.organization,
            self.plant,
            self.zone,
            authz.now(),
            authz.operator_id,
        )
        (plant,) = authz.fetch(
            "SELECT timezone FROM identity.plant WHERE plant_id = $1", self.plant
        )
        configuration = PlantLoopConfiguration(
            plant_id=self.plant,
            organization_id=self.organization,
            settings=LoopSettings.defaults().replaced({"monthly_package_generation_day": 1}),
            timezone=plant["timezone"],
            version=1,
            changed_at=authz.now(),
            changed_by={
                "user_id": str(uuid.uuid4()),
                "display_name": "Configuración sintética",
                "role_in_use": "administrator",
            },
            change_reason="Configuración sintética de prueba",
        )
        database: Any = self.admin.database
        context = system_context(self.organization)

        async def insert() -> None:
            async with database.transaction(context) as transaction:
                await PostgresLoopConfigurationRepository(database).insert(
                    transaction, configuration
                )

        authz.run(insert())

    def case(self, at: datetime) -> None:
        """Un caso que pasó y llegó a la plataforma en ``at``."""
        scope = LoopScope(
            self.organization, self.plant, self.zone, uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        )
        sql, values = finding_state(scope, at)
        self.admin.authz.execute(sql, *values)
        anchor = values[
            [*sql[sql.index("(") + 1 : sql.index(")")].split(", ")].index("anchor_record_id")
        ]
        arrived(self.admin.authz.execute, self.organization, [(anchor, at)])

    def order(
        self, *argv: str, answer: str = "", organization: uuid.UUID | None = None
    ) -> tuple[int, dict[str, Any]]:
        async def builder(_config: Any, _provider: uuid.UUID) -> Any:
            return self.admin._runtime()

        stdout, stderr = io.StringIO(), io.StringIO()
        authz = self.admin.authz
        arguments = build_parser().parse_args(
            [
                "zone-counts-from",
                *("--organization", str(organization or self.organization)),
                *("--zone", str(self.zone)),
                *("--operator", str(authz.operator_id)),
                *argv,
            ]
        )
        config = AdminConfig.from_environ(
            {
                "VIGIA_ENVIRONMENT": "test",
                "VIGIA_PROVIDER_ORGANIZATION_ID": str(authz.provider_organization_id),
            }
        )
        streams = Streams(io.StringIO(answer), stdout, stderr)
        code: int = authz.run(execute(arguments, config, builder, streams))
        self.told = stderr.getvalue()
        text = stdout.getvalue().strip() or stderr.getvalue().strip().splitlines()[-1]
        return code, json.loads(text) if text.startswith("{") else {}

    def stored(self) -> date | None:
        (row,) = self.admin.authz.fetch(
            "SELECT counts_from FROM identity.zone WHERE zone_id = $1", self.zone
        )
        found: date | None = row["counts_from"]
        return found

    def audited(self) -> list[tuple[Any, ...]]:
        """``(organización, operador, anterior, nueva)`` de cada cambio, en orden."""
        return [
            (row["organization_id"], row["actor_id"], filters["previous"], filters["counts_from"])
            for row in self.admin.authz.fetch(
                "SELECT organization_id, actor_id, filters FROM shared.audit_entry"
                " WHERE operation = 'zone_counts_from_changed' AND resource_kind = 'zone'"
                " AND resource_id = $1 ORDER BY chain_sequence",
                self.zone,
            )
            for filters in [json.loads(row["filters"])]
        ]

    def seal(self, period: date, state: str = "sealed") -> None:
        """Una fila de informe mensual en ``state``."""
        scope = AccreditationScope(
            self.organization, self.plant, self.zone, self.admin.authz.operator_id
        )
        sql, values = monthly_package(scope, self.admin.authz.now(), period=period)
        self.admin.authz.execute(sql, *values)
        self.admin.authz.execute(
            "UPDATE accreditation.monthly_package SET state = $3"
            " WHERE zone_id = $1 AND period = $2",
            self.zone,
            period,
            state,
        )


def test_it_sets_corrects_and_clears_the_date_with_one_audit_entry_each(admin: Admin) -> None:
    zone = Zone(admin)
    code, out = zone.order("--from", "2027-01-01", answer=f"{zone.code}\n")
    assert code == ExitCode.OK, out
    assert (out["previous"], out["counts_from"], out["changed"]) == (None, "2027-01-01", True)
    assert zone.stored() == date(2027, 1, 1)
    assert zone.order("--from", "2027-02-01", "--yes")[0] == ExitCode.OK
    assert zone.order("--clear", "--yes")[0] == ExitCode.OK
    assert zone.stored() is None
    authz = admin.authz
    who = (authz.provider_organization_id, authz.operator_id)
    assert zone.audited() == [
        (*who, None, "2027-01-01"),
        (*who, "2027-01-01", "2027-02-01"),
        (*who, "2027-02-01", None),
    ]


def test_without_confirmation_or_change_nothing_is_written(admin: Admin) -> None:
    zone = Zone(admin)
    assert zone.order("--from", "2027-01-01", answer="no\n")[0] == ExitCode.NOT_CONFIRMED
    code, out = zone.order("--from", "2027-01-01", "--dry-run")
    assert (code, out["dry_run"], out["changed"]) == (ExitCode.OK, True, True)
    assert zone.order("--clear")[1]["changed"] is False
    assert zone.stored() is None and zone.audited() == []


def test_the_zone_of_another_organization_does_not_exist(admin: Admin) -> None:
    zone, other = Zone(admin), Zone(admin)
    code, out = zone.order("--from", "2027-01-01", "--yes", organization=other.organization)
    assert (code, out["error"]) == (ExitCode.REJECTED, "not_found")
    assert zone.stored() is None and zone.audited() == []


@pytest.mark.parametrize("day", ["2027-01-02", "2027-01-15", "2027-01-31", "enero"])
def test_only_the_first_day_of_a_month(admin: Admin, day: str) -> None:
    zone = Zone(admin)
    with pytest.raises(SystemExit):
        zone.order("--from", day, "--yes")
    assert zone.stored() is None and zone.audited() == []


def test_a_sealed_month_that_it_would_contradict_stops_it(admin: Admin) -> None:
    zone = Zone(admin)
    # Diciembre sellado no estorba a una fecha de enero; un mes sin sellar, tampoco.
    zone.seal(date(2026, 12, 1))
    zone.seal(date(2027, 1, 1), state="generating")
    assert zone.order("--from", "2027-01-01", "--yes")[0] == ExitCode.OK
    zone.admin.authz.execute(
        "DELETE FROM accreditation.monthly_package WHERE zone_id = $1 AND state = 'generating'",
        zone.zone,
    )
    zone.seal(date(2027, 1, 1))
    # Enero se selló contando: ni antes, ni después, ni quitarla.
    for change in (("--from", "2026-12-01"), ("--from", "2027-02-01"), ("--clear",)):
        for more in ("--yes", "--dry-run"):
            code, out = zone.order(*change, more, "--clear-started")
            assert (code, out["error"]) == (ExitCode.REJECTED, "month_sealed")
    assert zone.stored() == date(2027, 1, 1)
    # Y a una zona sin fecha no se le puede poner una que deje en el ensayo un mes ya sellado.
    late = Zone(admin)
    late.seal(date(2027, 2, 1))
    assert late.order("--from", "2027-02-01", "--yes")[0] == ExitCode.REJECTED
    assert late.order("--from", "2027-01-01", "--yes")[0] == ExitCode.REJECTED
    assert late.order("--from", "2027-03-01", "--yes")[0] == ExitCode.OK


def test_it_tells_the_months_the_change_would_seal_before_confirming(admin: Admin) -> None:
    """El 10 de enero: diciembre está sin sellar porque la zona cuenta desde el 1 de enero."""
    zone = Zone(admin)
    clock = admin.authz.sessions.clock
    before = clock.now()
    try:
        clock.set(datetime(2026, 11, 20, 15, tzinfo=UTC))
        zone.operates()
        clock.set(datetime(2027, 1, 10, 15, tzinfo=UTC))
        # Sin fecha, noviembre y diciembre ya esperan su informe: ponerla en diciembre no sella
        # ninguno por el cambio.
        assert zone.order("--from", "2026-12-01", "--dry-run")[1]["will_seal"] == []
        # Ponerla no sella nada; al revés, aparta noviembre y diciembre.
        code, out = zone.order("--from", "2027-01-01", "--yes")
        assert (code, out["will_seal"], zone.told) == (ExitCode.OK, [], "")
        # Aplazarla tampoco.
        assert zone.order("--from", "2027-02-01", "--dry-run")[1]["will_seal"] == []
        # Adelantarla a diciembre sella diciembre, y se dice antes de preguntar.
        code, _ = zone.order("--from", "2026-12-01", answer="no\n")
        assert code == ExitCode.NOT_CONFIRMED
        assert zone.told.index("sella: 2026-12.") < zone.told.index("para confirmar")
        # Quitarla sella los dos, y como ya llegó exige decirlo aparte.
        code, out = zone.order("--clear", "--dry-run")
        assert (code, out["will_seal"]) == (ExitCode.OK, ["2026-11", "2026-12"])
        code, out = zone.order("--clear", "--yes")
        assert (code, out["error"]) == (ExitCode.REJECTED, "already_counting")
        assert zone.stored() == date(2027, 1, 1)
        code, out = zone.order("--clear", "--clear-started", "--yes")
        assert (code, out["will_seal"]) == (ExitCode.OK, ["2026-11", "2026-12"])
        assert zone.stored() is None
    finally:
        clock.set(before)


def test_postponing_a_date_that_came_says_how_many_cases_stop_counting(admin: Admin) -> None:
    """El 10 de enero, con la zona contando desde el 1: retrasarla al 1 de febrero devolvería al
    ensayo los casos reales de enero. Exige ``--clear-started`` y dice cuántos son."""
    zone = Zone(admin)
    clock = admin.authz.sessions.clock
    before = clock.now()
    try:
        clock.set(datetime(2026, 11, 20, 15, tzinfo=UTC))
        zone.operates()
        clock.set(datetime(2027, 1, 10, 15, tzinfo=UTC))
        assert zone.order("--from", "2027-01-01", "--yes")[0] == ExitCode.OK
        for at in (datetime(2027, 1, 5, 15, tzinfo=UTC), datetime(2027, 1, 6, 15, tzinfo=UTC)):
            zone.case(at)
        zone.case(datetime(2026, 12, 20, 15, tzinfo=UTC))
        code, out = zone.order("--from", "2027-02-01", "--dry-run")
        assert (code, out["stop_counting"]) == (ExitCode.OK, 2)
        assert "2 casos que ya cuentan vuelven al ensayo" in zone.told
        code, out = zone.order("--from", "2027-02-01", "--yes")
        assert (code, out["error"]) == (ExitCode.REJECTED, "already_counting")
        assert zone.stored() == date(2027, 1, 1)
        # Adelantarla no aparta ningún caso, y no lo pide.
        assert zone.order("--from", "2026-12-01", "--dry-run")[1]["stop_counting"] == 0
        code, out = zone.order("--from", "2027-02-01", "--clear-started", "--yes")
        assert (code, out["stop_counting"]) == (ExitCode.OK, 2)
        assert zone.stored() == date(2027, 2, 1)
    finally:
        clock.set(before)


def test_the_audit_chain_still_verifies(admin: Admin) -> None:
    """La operación nueva es un nombre más en la columna de siempre: su sello se comprueba igual."""
    zone = Zone(admin)
    assert zone.order("--from", "2027-01-01", "--yes")[0] == ExitCode.OK
    assert len(zone.audited()) == 1
    sessions = admin.authz.sessions
    service = IntegrityService(
        store=SqlIntegrityStore(
            database=sessions.database, audit=sessions.audit, outbox=sessions.outbox
        ),
        keys=StaticKeys(CHECKPOINT_KEY),
        clock=sessions.clock,
    )
    context = system_context(admin.authz.provider_organization_id)
    results = admin.authz.run(service.verify_all(context, VerificationMode.FULL))
    assert any(result.chain.kind is ChainKind.AUDIT for result in results)
    assert all(result.intact for result in results), results
