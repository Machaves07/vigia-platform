"""``loop.episode_time_in_zone``, su trabajador y su relleno (A-154, E4) sobre PostgreSQL 16 real
como ``vigia_app``.

Con hallazgos ingresados por la ruta del nodo, proyectados y clasificados por el escritor real
(``tests/exposure_support.py``) y la línea de tiempo guionada:

- **el trabajador** escribe una fila por episodio con su tiempo en zona (sin la espera de cierre)
  y lo que aporta a la serie: dos del mismo rato cuentan una vez y lo que aportan suma exactamente
  la serie del indicador mensual (``p_union_no_duplica`` en la tabla); una segunda pasada no
  reescribe nada; un cambio de clasificación rehace el caso **y** a su vecino;
- **las listas** leen la fila con la misma pieza de SQL de la bandeja y el historial
  (``list_facts.IN_ZONE_SQL``) y dan lo mismo que la fila;
- **el relleno** (``vigia-admin backfill-episode-time-in-zone``): en seco no escribe nada ni
  audita; confirmado, audita antes de escribir; repetirlo deja la tabla igual
  (``p_relleno_idempotente``); un episodio a caballo de dos meses se cuenta una vez y aporta lo
  de los dos;
- **el guardado** (``EpisodeTimeInZoneStore.save``): con cualquier fila generada, guardar dos veces
  no cambia nada y un cálculo más viejo nunca pisa uno más nuevo; dos escritores a la vez dejan
  una sola fila, la más nueva;
- **la tarea** de una organización solo escribe las filas de la suya.

Solo datos generados; reloj simulado desde la hora de la base (retro 14).
"""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import text

from tests.exposure_support import TIMEZONE, ExposureStack, exposure_stack
from tests.integration.conftest import PostgresEndpoint
from tests.integration.test_exposure_time_in_zone import _Runtime
from tests.laz_support import LoopOrganization
from vigia_platform.accreditation.detail_codes import AccreditationDetailCode
from vigia_platform.accreditation.exposure.time_in_zone_worker import (
    EpisodeTimeInZoneWorker,
    ZoneFill,
)
from vigia_platform.identity.application.admin_cli import (
    AdminConfig,
    ExitCode,
    Streams,
    build_parser,
    execute,
)
from vigia_platform.ledger.application.coverage import CoverageZoneNotFound
from vigia_platform.loop.adapters.postgres.episode_time_in_zone_store import (
    EpisodeTimeInZoneStore,
)
from vigia_platform.loop.adapters.postgres.list_facts import IN_ZONE_SQL, listed_in_zone
from vigia_platform.loop.domain.episode_time_in_zone import (
    RULE_VERSION,
    CountedStatus,
    EpisodeFigures,
    ListedTimeInZone,
)
from vigia_platform.loop.domain.zone_exposure import EpisodeState, totals
from vigia_platform.shared.context import ScopeContext

pytestmark = pytest.mark.integration

_MS = timedelta(milliseconds=1)
_LISTED = text(
    "SELECT p.subject_id, p.subject_kind, p.family, p.tier, p.single_occupancy_zone,"
    " p.current_classification_outcome, false AS trial, @IN_ZONE@ AS in_zone"
    " FROM loop.finding_state AS p"
    " WHERE p.organization_id = :organization_id AND p.zone_id = :zone_id"
    " AND p.subject_kind = 'finding'".replace("@IN_ZONE@", IN_ZONE_SQL)
)
"""Lo que da una lista del lazo de cada hallazgo de la zona: la misma pieza de la bandeja."""


@pytest.fixture(scope="module")
def stack(postgres_endpoint: PostgresEndpoint) -> Iterator[ExposureStack]:
    with exposure_stack(postgres_endpoint, "episode_time_in_zone") as built:
        yield built


@pytest.fixture
def border(postgres_endpoint: PostgresEndpoint, stack: ExposureStack) -> Iterator[ExposureStack]:
    with exposure_stack(postgres_endpoint, "episode_time_in_zone_border") as built:
        yield built
    # Los roles son del clúster: la base de ``border`` deja en ``vigia_app`` su propia contraseña,
    # y la pila del módulo (``stack``) ya no podría abrir conexiones nuevas. Se le devuelve la suya
    # (el orden de los grupos de pytest-split ponía una prueba de ``stack`` detrás de una de éstas).
    password = stack.world.stack.authz.sessions.migrated.app_password
    assert password.replace("-", "").replace("_", "").isalnum()  # ALTER ROLE no admite parámetros
    stack.execute(f"ALTER ROLE vigia_app PASSWORD '{password}'")


def _worker(stack: ExposureStack) -> EpisodeTimeInZoneWorker:
    return EpisodeTimeInZoneWorker(
        database=stack.database,
        exposure=stack.service(),
        clock=stack.world.stack.authz.sessions.clock,
    )


def _rows(stack: ExposureStack, zone_id: uuid.UUID) -> dict[uuid.UUID, dict[str, Any]]:
    return {
        row["episode_id"]: dict(row)
        for row in stack.fetch(
            "SELECT * FROM loop.episode_time_in_zone WHERE zone_id = $1", zone_id
        )
    }


def _episode_of(stack: ExposureStack, subject: Any) -> uuid.UUID:
    (row,) = stack.fetch(
        "SELECT subject_id FROM loop.finding_state WHERE organization_id = $1"
        " AND anchor_record_id = $2",
        subject.organization.organization_id,
        subject.record_id,
    )
    return uuid.UUID(str(row["subject_id"]))


def _listed(
    stack: ExposureStack, organization: LoopOrganization
) -> dict[uuid.UUID, ListedTimeInZone]:
    context = stack.context(organization)
    # El mundo del lazo marca sus hallazgos como de zona unipersonal, y una lista no da entonces
    # ninguna cifra por observación (BR-LAZ-06): aquí la zona sale al minuto.
    stack.execute(
        "UPDATE loop.finding_state SET single_occupancy_zone = false WHERE zone_id = $1",
        organization.zone_id,
    )

    async def read() -> dict[uuid.UUID, ListedTimeInZone]:
        async with stack.database.transaction(context) as transaction:
            rows = (
                await transaction.execute(
                    _LISTED,
                    {
                        "organization_id": organization.organization_id,
                        "zone_id": organization.zone_id,
                    },
                )
            ).all()
        return {uuid.UUID(str(row.subject_id)): listed_in_zone(dict(row._mapping)) for row in rows}

    found: dict[uuid.UUID, ListedTimeInZone] = stack.run(read())
    return found


def _start(stack: ExposureStack, minutes: int) -> datetime:
    """Un instante al inicio de un minuto, ``minutes`` antes de ahora."""
    return (stack.now() - timedelta(minutes=minutes)).replace(second=0, microsecond=0)


def test_the_worker_writes_each_case_and_what_it_adds_once(stack: ExposureStack) -> None:
    organization = stack.world.organization()
    context = stack.context(organization)
    started = _start(stack, 30)
    first = stack.finding(organization, started=started, duration=timedelta(seconds=30))
    second = stack.finding(
        organization, started=started + timedelta(seconds=10), duration=timedelta(seconds=30)
    )
    pending = stack.finding(
        organization,
        started=_start(stack, 20),
        duration=timedelta(seconds=12),
        confirmed=False,
    )
    filled = stack.run(_worker(stack).refresh(context))

    assert [(f.zone_id, f.inserted, f.updated) for f in filled] == [(organization.zone_id, 3, 0)]
    rows = _rows(stack, organization.zone_id)
    a, b, c = (_episode_of(stack, subject) for subject in (first, second, pending))
    # Tiempo en zona sin la espera de cierre del catálogo (3 s): 27 s, 27 s y 9 s.
    assert {key: rows[key]["time_in_zone_ms"] for key in (a, b, c)} == {
        a: 27_000,
        b: 27_000,
        c: 9_000,
    }
    assert rows[a]["last_seen_at"] == rows[a]["episode_ended_at"] - timedelta(seconds=3)
    # El rato compartido cuenta una vez: el segundo solo aporta sus 10 s de después.
    assert {key: rows[key]["counted_ms"] for key in (a, b, c)} == {a: 27_000, b: 10_000, c: 9_000}
    assert {key: rows[key]["own_counted_ms"] for key in (a, b, c)} == {
        a: 27_000,
        b: 27_000,
        c: 9_000,
    }
    assert {rows[key]["counted_status"] for key in (a, b, c)} == {"counts"}
    assert {rows[key]["controlled_ms"] for key in (a, b, c)} == {0}
    assert {rows[key]["rule_version"] for key in (a, b, c)} == {RULE_VERSION}
    assert {rows[key]["settled"] for key in (a, b, c)} == {False}  # el mes sigue en curso
    assert (rows[a]["state"], rows[c]["state"]) == ("confirmed", "pending")
    # p_union_no_duplica en la tabla: lo que aportan suma exactamente la serie del mensual.
    month = stack.run(stack.service().month_inputs(context, organization.zone_id, stack.period()))
    reference = totals(month.series())
    assert sum(row["counted_ms"] for row in rows.values()) == (
        reference.confirmed_ms + reference.pending_ms
    )
    # Las listas dan lo mismo que la fila.
    listed = _listed(stack, organization)
    for key in (a, b, c):
        assert (listed[key].time_in_zone_ms, listed[key].counted_ms) == (
            rows[key]["time_in_zone_ms"],
            rows[key]["counted_ms"],
        )
        assert listed[key].status is CountedStatus.COUNTS
        assert listed[key].approximate is rows[key]["approximate"] is False
    assert (listed[b].shared_ms, listed[b].uncovered_ms) == (17_000, 0)
    # Una segunda pasada no reescribe nada: no hay nada sucio todavía.
    before = _rows(stack, organization.zone_id)
    assert stack.run(_worker(stack).refresh(context)) == ()
    assert _rows(stack, organization.zone_id) == before


def test_a_reclassification_rewrites_the_case_and_its_neighbour(stack: ExposureStack) -> None:
    organization = stack.world.organization()
    context = stack.context(organization)
    started = _start(stack, 40)
    first = stack.finding(
        organization, started=started, duration=timedelta(seconds=30), confirmed=False
    )
    second = stack.finding(
        organization, started=started + timedelta(seconds=10), duration=timedelta(seconds=30)
    )
    stack.run(_worker(stack).refresh(context))
    a, b = _episode_of(stack, first), _episode_of(stack, second)
    rows = _rows(stack, organization.zone_id)
    # El confirmado manda sobre el pendiente: el pendiente solo aporta sus 10 s de antes.
    assert (rows[a]["counted_ms"], rows[b]["counted_ms"]) == (10_000, 27_000)

    content = stack.world.classification_content(
        first,
        outcome="false_positive",
        reason_category="reflection_or_glare",
        effect_on_loop="none",
    )
    receipt, applied = stack.world.write(organization, "classification", content)
    assert applied is not None and applied.applied, (receipt, applied)
    # Hasta que el trabajador la rehace, la lista dice el tiempo en zona y «por calcular» nada:
    # lo que no suma es 0 sin calcular.
    listed = _listed(stack, organization)
    assert (listed[a].time_in_zone_ms, listed[a].counted_ms) == (27_000, 0)
    assert listed[a].status is CountedStatus.NOT_COUNTED_STATE

    filled = stack.run(_worker(stack).refresh(context))
    assert [(f.inserted, f.updated) for f in filled] == [(0, 1)]
    rows = _rows(stack, organization.zone_id)
    assert (rows[a]["state"], rows[a]["counted_status"], rows[a]["counted_ms"]) == (
        "false_positive",
        "not_counted_state",
        0,
    )
    assert rows[a]["time_in_zone_ms"] == 27_000  # lo que no suma conserva su tiempo en zona
    assert rows[b]["counted_ms"] == 27_000


def test_the_task_only_writes_its_organization(stack: ExposureStack) -> None:
    mine, other = stack.world.organization(), stack.world.organization()
    for organization in (mine, other):
        stack.finding(organization, started=_start(stack, 25), duration=timedelta(seconds=30))
    worker = _worker(stack)

    async def run() -> None:
        async with stack.database.transaction(stack.context(mine)) as transaction:
            await worker.run(transaction)

    stack.run(run())
    assert len(_rows(stack, mine.zone_id)) == 1
    assert _rows(stack, other.zone_id) == {}


def _order(
    stack: ExposureStack,
    organization: LoopOrganization,
    *argv: str,
    zone: uuid.UUID | None = None,
) -> tuple[int, dict[str, Any]]:
    authz = stack.world.stack.authz
    runtime = _Runtime(stack)

    async def builder(_config: Any, _provider: uuid.UUID) -> Any:
        return runtime

    stdout, stderr = io.StringIO(), io.StringIO()
    arguments = build_parser().parse_args(
        [
            "backfill-episode-time-in-zone",
            *("--organization", str(organization.organization_id)),
            *("--zone", str(zone or organization.zone_id)),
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
    code: int = stack.run(
        execute(arguments, config, builder, Streams(io.StringIO(), stdout, stderr))
    )
    output = stdout.getvalue().strip() or stderr.getvalue().strip().splitlines()[-1]
    return code, json.loads(output)


def _audited(stack: ExposureStack, organization: LoopOrganization) -> list[Any]:
    return [
        json.loads(row["filters"])
        for row in stack.fetch(
            "SELECT filters FROM shared.audit_entry"
            " WHERE operation = 'episode_time_in_zone_backfilled'"
            " AND resource_kind = 'zone' AND resource_id = $1 ORDER BY chain_sequence",
            organization.zone_id,
        )
    ]


def _counts(output: dict[str, Any]) -> tuple[int, int, int, int]:
    (zone,) = output["zones"]
    return zone["episodes"], zone["inserted"], zone["updated"], zone["unchanged"]


def test_the_backfill_is_idempotent_audited_and_dry_run_writes_nothing(
    stack: ExposureStack,
) -> None:
    organization = stack.world.organization()
    for minutes in (35, 15):
        stack.finding(organization, started=_start(stack, minutes), duration=timedelta(seconds=20))

    code, dry = _order(stack, organization, "--dry-run")
    assert (code, dry["dry_run"], _counts(dry)) == (0, True, (2, 2, 0, 0))
    assert _rows(stack, organization.zone_id) == {}
    assert _audited(stack, organization) == []

    code, done = _order(stack, organization, "--yes")
    assert (code, _counts(done)) == (0, (2, 2, 0, 0))
    written = _rows(stack, organization.zone_id)
    assert len(written) == 2
    assert _audited(stack, organization) == [
        {
            "organization_id": str(organization.organization_id),
            "zone_id": str(organization.zone_id),
            "zones": [str(organization.zone_id)],
        }
    ]

    # p_relleno_idempotente: la segunda vez no escribe nada ni audita, y la tabla queda igual.
    stack.advance(60)
    code, again = _order(stack, organization, "--yes")
    assert (code, _counts(again)) == (0, (2, 0, 0, 2))
    assert _rows(stack, organization.zone_id) == written
    assert len(_audited(stack, organization)) == 1


def test_a_case_across_two_months_counts_once_and_adds_both(border: ExposureStack) -> None:
    organization = border.world.organization()
    first = border.period()
    _, end = border.bounds(first)
    border.advance((end - border.now()).total_seconds() + 1200)
    finding = border.finding(
        organization, started=end - timedelta(seconds=20), duration=timedelta(seconds=45)
    )
    context = border.context(organization)
    zone = border.fetch(
        "SELECT z.plant_id, p.timezone FROM identity.zone z JOIN identity.plant p"
        " ON p.plant_id = z.plant_id WHERE z.zone_id = $1",
        organization.zone_id,
    )[0]
    fill: ZoneFill = border.run(
        _worker(border).fill(
            context,
            zone_id=organization.zone_id,
            plant_id=zone["plant_id"],
            timezone=str(zone["timezone"]),
            months=(first, border.period()),
            write=True,
        )
    )
    assert (fill.episodes, fill.inserted, fill.updated) == (1, 1, 0)
    (row,) = _rows(border, organization.zone_id).values()
    assert row["episode_id"] == _episode_of(border, finding)
    # 42 s en zona: 20 s del primer mes y 22 s del segundo, sumados una vez.
    assert (row["time_in_zone_ms"], row["counted_ms"]) == (42_000, 42_000)
    assert row["settled"] is False  # el segundo mes sigue en curso


def _figure(episode_id: uuid.UUID, at: datetime, counted: int) -> EpisodeFigures:
    return EpisodeFigures(
        episode_id=episode_id,
        state=EpisodeState.CONFIRMED,
        trial=False,
        episode_ended_at=at + timedelta(seconds=40),
        continues_open=False,
        entered_at=at,
        last_seen_at=at + timedelta(seconds=37),
        approximate=False,
        status=CountedStatus.COUNTS,
        own_counted_ms=37_000,
        counted_ms=counted,
        controlled_ms=0,
    )


def _save(
    stack: ExposureStack,
    context: ScopeContext,
    organization: LoopOrganization,
    figures: Sequence[EpisodeFigures],
    computed_at: datetime,
) -> tuple[int, int]:
    async def save() -> tuple[int, int]:
        async with stack.database.transaction(context) as transaction:
            saved = await EpisodeTimeInZoneStore().save(
                transaction,
                plant_id=organization.plant_id,
                zone_id=organization.zone_id,
                figures=figures,
                settled=[True] * len(figures),
                computed_at=computed_at,
            )
        return saved.inserted, saved.updated

    result: tuple[int, int] = stack.run(save())
    return result


_SAVED: dict[str, LoopOrganization] = {}


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    counted=st.lists(st.integers(0, 37_000), min_size=1, max_size=5),
    later=st.integers(1, 10_000),
)
def test_p_relleno_idempotente_saving_twice_changes_nothing_and_older_never_wins(
    stack: ExposureStack, counted: list[int], later: int
) -> None:
    organization = _SAVED.setdefault("zone", stack.world.organization())
    context = stack.context(organization)
    now = stack.now()
    figures = [_figure(uuid.uuid4(), now, value) for value in counted]
    assert _save(stack, context, organization, figures, now) == (len(figures), 0)
    stored = {key: row for key, row in _rows(stack, organization.zone_id).items()}
    # Lo mismo otra vez, y lo mismo calculado después: nada cambia, ni ``computed_at``.
    assert _save(stack, context, organization, figures, now) == (0, 0)
    assert _save(stack, context, organization, figures, now + later * _MS) == (0, 0)
    # Otra cifra de un cálculo anterior: no pisa la guardada.
    older = [_figure(f.episode_id, now, 0 if f.counted_ms else 1) for f in figures]
    assert _save(stack, context, organization, older, now - later * _MS) == (0, 0)
    assert _rows(stack, organization.zone_id) == stored


async def _write(
    stack: ExposureStack,
    context: ScopeContext,
    organization: LoopOrganization,
    figure: EpisodeFigures,
    computed_at: datetime,
) -> None:
    async with stack.database.transaction(context) as transaction:
        await EpisodeTimeInZoneStore().save(
            transaction,
            plant_id=organization.plant_id,
            zone_id=organization.zone_id,
            figures=[figure],
            settled=[True],
            computed_at=computed_at,
        )
        await asyncio.sleep(0.2)  # con la fila tomada, el otro escritor espera


@pytest.mark.parametrize("newest_first", [False, True])
def test_two_writers_of_the_same_row_leave_one_row_the_newest(
    stack: ExposureStack, newest_first: bool
) -> None:
    """El trabajador y el relleno a la vez sobre el mismo episodio: una sola fila, la del cálculo
    más reciente, y ninguno falla, llegue antes el que llegue."""
    organization = stack.world.organization()
    context = stack.context(organization)
    now = stack.now()
    episode_id = uuid.uuid4()
    older = (_figure(episode_id, now, 10_000), now)
    newer = (_figure(episode_id, now, 20_000), now + timedelta(seconds=5))
    first, second = (newer, older) if newest_first else (older, newer)

    async def both() -> None:
        async def after() -> None:
            await asyncio.sleep(0.05)  # el primero ya tiene la fila tomada
            await _write(stack, context, organization, *second)

        await asyncio.gather(_write(stack, context, organization, *first), after())

    stack.run(both())
    assert [
        (row["counted_ms"], row["computed_at"])
        for row in _rows(stack, organization.zone_id).values()
    ] == [(20_000, now + timedelta(seconds=5))]


def test_a_month_without_coverage_is_missing_and_writes_nothing(
    stack: ExposureStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo cerrado: sin la línea de tiempo de U-02 la zona no se escribe y se dice qué falta; las
    listas siguen calculando el tiempo en zona al vuelo."""
    organization = stack.world.organization()
    stack.finding(organization, started=_start(stack, 25), duration=timedelta(seconds=30))

    async def down(*_: Any, **__: Any) -> Any:
        raise CoverageZoneNotFound()

    monkeypatch.setattr(stack.coverage, "linea_de_tiempo", down)
    (fill,) = stack.run(_worker(stack).refresh(stack.context(organization)))
    assert fill.missing == [(stack.period(), AccreditationDetailCode.COVERAGE_UNAVAILABLE.value)]
    assert (fill.inserted, fill.updated) == (0, 0)
    assert _rows(stack, organization.zone_id) == {}


def test_the_backfill_of_a_zone_that_does_not_exist_is_not_found(stack: ExposureStack) -> None:
    organization = stack.world.organization()
    code, output = _order(stack, organization, "--yes", zone=uuid.uuid4())
    assert (code, output["error"]) == (ExitCode.REJECTED, "not_found")


# --- Cuándo se rehace una fila (revisión del PR 442, B2) -----------------------------------


def _past_the_month(stack: ExposureStack) -> datetime:
    """Lleva el reloj 20 min más allá del fin del mes en curso y da ese fin."""
    _, end = stack.bounds(stack.period())
    stack.advance((end - stack.now()).total_seconds() + 1200)
    return end


def _settled(stack: ExposureStack, organization: LoopOrganization) -> dict[str, Any]:
    """El caso de 30 s del mes anterior, con su fila asentada (calculada con el mes ya cerrado)."""
    finding = stack.finding(organization, started=_start(stack, 30), duration=timedelta(seconds=30))
    _past_the_month(stack)
    stack.run(_worker(stack).refresh(stack.context(organization)))
    row = _rows(stack, organization.zone_id)[_episode_of(stack, finding)]
    assert (row["settled"], row["trial"], row["counted_ms"]) == (True, False, 27_000)
    return row


def test_the_day_the_zone_starts_to_count_turns_its_row_into_trial(border: ExposureStack) -> None:
    """A-152: cuando llega ``counts_from``, el caso de antes pasa a ser del ensayo y su fila
    (asentada, con nada más cambiado) se rehace: no aporta nada y conserva su tiempo en zona."""
    organization = border.world.organization()
    row = _settled(border, organization)
    first_day = border.now().astimezone(ZoneInfo(TIMEZONE)).date().replace(day=1)
    border.execute(
        "UPDATE identity.zone SET counts_from = $2 WHERE zone_id = $1",
        organization.zone_id,
        first_day,
    )
    filled = border.run(_worker(border).refresh(border.context(organization)))
    assert [(f.inserted, f.updated) for f in filled] == [(0, 1)]
    after = _rows(border, organization.zone_id)[row["episode_id"]]
    assert (after["trial"], after["counted_status"], after["counted_ms"]) == (True, "trial", 0)
    assert after["time_in_zone_ms"] == 27_000


def test_a_new_last_segment_of_a_settled_case_rewrites_its_row(border: ExposureStack) -> None:
    """Llega otro tramo (el episodio termina más tarde) en un mes ya cerrado: la fila asentada
    deja de servir y se rehace con el último tramo nuevo."""
    organization = border.world.organization()
    row = _settled(border, organization)
    border.execute(
        "UPDATE loop.episode SET ended_at = ended_at + interval '2 seconds',"
        " total_episode_duration_ms = total_episode_duration_ms + 2000 WHERE episode_id = $1",
        row["episode_id"],
    )
    filled = border.run(_worker(border).refresh(border.context(organization)))
    assert [(f.inserted, f.updated) for f in filled] == [(0, 1)]
    after = _rows(border, organization.zone_id)[row["episode_id"]]
    assert after["episode_ended_at"] == row["episode_ended_at"] + timedelta(seconds=2)
    assert after["time_in_zone_ms"] == 29_000


def test_an_unsettled_row_is_rewritten_an_hour_later_with_the_new_coverage(
    border: ExposureStack,
) -> None:
    """El mes sigue en curso: la cobertura que llega después cambia lo que aporta el caso, y su
    fila sin asentar se rehace pasada ``UNSETTLED_REFRESH`` aunque nada del episodio cambió."""
    organization = border.world.organization()
    started = _start(border, 30)
    finding = border.finding(organization, started=started, duration=timedelta(seconds=30))
    worker = _worker(border)
    border.run(worker.refresh(border.context(organization)))
    episode_id = _episode_of(border, finding)
    assert _rows(border, organization.zone_id)[episode_id]["own_counted_ms"] == 27_000
    # Sin cobertura los primeros 20 s: antes de la espera de cierre, así que el tiempo en zona no
    # cambia y lo que aporta baja a los 7 s observables.
    border.coverage.gaps.append((started, started + timedelta(seconds=20)))
    assert border.run(worker.refresh(border.context(organization))) == ()  # aún no toca
    border.advance(3_700)
    filled = border.run(worker.refresh(border.context(organization)))
    assert [(f.inserted, f.updated) for f in filled] == [(0, 1)]
    after = _rows(border, organization.zone_id)[episode_id]
    assert (after["own_counted_ms"], after["counted_ms"], after["time_in_zone_ms"]) == (
        7_000,
        7_000,
        27_000,
    )


def test_a_reclassification_in_a_month_rewrites_the_neighbour_that_started_the_month_before(
    border: ExposureStack,
) -> None:
    """Un caso del mes M+1 se clasifica y un vecino que empezó en M y cruza a M+1 le cede el rato
    compartido: la fila del vecino también cambia (se lee por ``ended_at`` en el mes)."""
    organization = border.world.organization()
    end = _past_the_month(border)
    neighbour = border.finding(
        organization,
        started=end - timedelta(seconds=20),
        duration=timedelta(seconds=45),
        confirmed=False,
    )
    case = border.finding(
        organization,
        started=end + timedelta(seconds=5),
        duration=timedelta(seconds=30),
        confirmed=False,
    )
    worker = _worker(border)
    border.run(worker.refresh(border.context(organization)))
    a, b = _episode_of(border, neighbour), _episode_of(border, case)
    rows = _rows(border, organization.zone_id)
    # Los dos por revisar: el que empezó antes se queda el rato compartido.
    assert (rows[a]["counted_ms"], rows[b]["counted_ms"]) == (42_000, 10_000)

    content = border.world.classification_content(case)
    receipt, applied = border.world.write(organization, "classification", content)
    assert applied is not None and applied.applied, (receipt, applied)
    border.run(worker.refresh(border.context(organization)))
    rows = _rows(border, organization.zone_id)
    # Confirmado, el caso de M+1 se queda sus 27 s y el vecino conserva solo los 25 s de antes.
    assert (rows[a]["counted_ms"], rows[b]["counted_ms"]) == (25_000, 27_000)


def test_a_zone_whose_input_is_missing_never_takes_the_whole_pass(
    stack: ExposureStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Por turnos entre zonas: una zona cuya cobertura falta (con más episodios sucios que la
    pasada) no deja sin calcular las demás zonas de la organización."""
    organization = stack.world.organization()
    for minutes in (40, 30):
        stack.finding(organization, started=_start(stack, minutes), duration=timedelta(seconds=20))
    # Otra zona de la planta, detrás en el orden de zone_id, con una copia de un episodio.
    other = uuid.UUID(int=(organization.zone_id.int + 1) % 2**128)
    stack.execute(
        "INSERT INTO identity.zone (zone_id, organization_id, plant_id, code, name, created_at,"
        " created_by) VALUES ($1, $2, $3, $4, 'Zona sintética', $5, $6)",
        other,
        organization.organization_id,
        organization.plant_id,
        f"ZN-{other.hex[:12].upper()}",
        stack.now() - timedelta(days=1),
        stack.world.stack.authz.operator_id,
    )
    (source,) = stack.fetch(
        "SELECT episode_id FROM loop.episode WHERE zone_id = $1 ORDER BY started_at LIMIT 1",
        organization.zone_id,
    )
    columns = [
        row["column_name"]
        for row in stack.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'loop'"
            " AND table_name = 'episode' ORDER BY ordinal_position"
        )
    ]
    picked = ", ".join(
        "$2::uuid" if name == "episode_id" else "$3::uuid" if name == "zone_id" else name
        for name in columns
    )
    copy = uuid.uuid4()
    statement = f"INSERT INTO loop.episode ({', '.join(columns)}) SELECT {picked}"
    stack.execute(
        statement + " FROM loop.episode WHERE episode_id = $1",
        source["episode_id"],
        copy,
        other,
    )
    original = stack.coverage.linea_de_tiempo

    async def picky(context: Any, zone_id: uuid.UUID, period: Any) -> Any:
        if zone_id == organization.zone_id:
            raise CoverageZoneNotFound()
        return await original(context, zone_id, period)

    monkeypatch.setattr(stack.coverage, "linea_de_tiempo", picky)
    filled = stack.run(_worker(stack).refresh(stack.context(organization), limit=2))
    by_zone = {fill.zone_id: fill for fill in filled}
    assert by_zone[organization.zone_id].missing != []
    assert (by_zone[other].inserted, by_zone[other].missing) == (1, [])
    assert set(_rows(stack, other)) == {copy}
