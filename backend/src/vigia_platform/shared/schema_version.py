"""Versión mínima del esquema que exige esta imagen (PAT-NUC-MAN-09, NFR-NUC-14, RESILIENCY-04).

La tarea ``vigia-migrate`` migra la base antes de arrancar la imagen nueva; la reversión es
redesplegar la imagen anterior, que arranca sobre el esquema ya migrado. Por eso cada imagen
declara la versión mínima que necesita y **no arranca** sobre un esquema más viejo:

- ``shared.vigia_schema_version()`` devuelve el número del último eslabón aplicado de la cadena
  (``nuc_0001`` → 1; lo lee de ``alembic_version``) o ``NULL`` si la tabla no tiene exactamente
  una fila con ese formato;
- ``ensure_minimum_schema_version(connection)`` lo compara con ``MINIMUM_SCHEMA_VERSION`` y lanza
  ``SchemaTooOld`` si es menor, nulo o si la función no existe (base sin migrar). Lo llaman las
  comprobaciones de arranque de ``vigia-api`` y ``vigia-worker`` (TASK-133, TASK-130) y
  ``/health/ready``.

Sube ``MINIMUM_SCHEMA_VERSION`` la migración cuyo esquema empiece a usar el código de la imagen,
en el mismo cambio; ``tests/unit/test_schema_version.py`` exige que nunca supere la cabeza de la
cadena. Es un dato del esquema, no de clientes: la consulta no lleva ``ScopeContext``.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import exc as sa_exc
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

__all__ = [
    "MINIMUM_SCHEMA_VERSION",
    "SchemaTooOld",
    "ensure_minimum_schema_version",
    "read_schema_version",
]

MINIMUM_SCHEMA_VERSION: Final = 58
"""Versión mínima del esquema que exige el código de esta imagen: ``gob_0058`` (la tabla hija de
``fleet.episode_photo`` con los trozos originales cifrados de la foto, que la ingesta escribe y el
borrado diario recorre; contrato v1.8.0), que incluye ``laz_0057`` (la tabla
``loop.episode_time_in_zone``, el tiempo en zona de cada episodio que leen las listas, el detalle y
su trabajador, A-154), que incluye ``gob_0056`` (la columna
``identity.zone.counts_from``, desde cuándo cuenta la zona, que leen las listas, las tareas y las
métricas, A-152), que incluye ``gob_0055`` (las fotos del
hallazgo sin fecha propia y el índice por antigüedad con que las recorre el borrado diario, A-148),
que incluye ``laz_0054`` (el control temporal
``loop.interim_control``, la aprobación ``catalog.usage_approval_without_agreement`` y los dos
parámetros de la revisión, que leen y escriben el lazo y las compuertas, A-143 y A-144), que incluye
``nuc_0053`` (solo índices) y ``gob_0052`` (las alarmas de
señal ``signal_stuck`` y ``signal_unhealthy``, la columna ``fleet_alarm.signal_code`` y la ranura
por zona y señal, que escriben ``evaluate_signal_alarms`` y leen las alarmas, TASK-629), que
incluye ``gob_0051`` (el horario de
turnos ``fleet.plant_shift_schedule``, que leen y escriben las rutas del horario y la tarea
``summarize_zone_shifts``, TASK-618), que incluye ``laz_0050`` (la tabla
``loop.standard_treatment``, que el consumidor de la proyección lee, y ``controlled_risk`` en las
listas del lazo, TASK-619), que incluye ``gob_0049`` (las seis tablas
del minuto y del turno, cuyas particiones crea ``create_partitions`` con
``shared.vigia_create_zone_minute_month_partitions`` y que el archivado recorre, TASK-617), que
incluye ``nuc_0048`` (la tabla
``identity.area`` y la columna ``identity.zone.area_id``, que ``GET /hierarchy`` lee y las
rutas de áreas escriben, TASK-620), que incluye ``gob_0047``
(``process_context`` en ``catalog.zone_catalog_version.changed_fields``, que la publicación de las
variables de proceso escribe, TASK-594), que incluye ``gob_0046`` (la columna
``process_context`` de ``fleet.episode_photo``, que la ingesta de la foto escribe, TASK-593), que
incluye ``gob_0045`` (``zone_mode``,
``record_id``, ``photo_index`` y ``photo_role`` de ``fleet.episode_photo``, que la lectura de la
instaladora y la purga filtran por modo y la ingesta escribe, TASK-588), que incluye ``laz_0044``
(el índice de los hallazgos cerrados), que incluye ``gob_0043`` (el ``DELETE`` de
``vigia_app`` sobre ``fleet.episode_photo`` con el que ``purge_episode_photos`` borra las fotos
vencidas o de una zona en ``productive``, TASK-573), que incluye ``gob_0042`` (la tabla
``fleet.episode_photo`` de la foto del episodio de la sombra, TASK-572), que incluye ``laz_0041``
(la columna ``loop.assistant_request.rejection_reason`` que el consumidor del asistente escribe
al rechazar una salida y la consulta de estado lee, VIG-344), que incluye ``laz_0040`` (la frontera
contigua de ingesta y sus índices de comprobación y lectura, VIG-273), que incluye ``laz_0039``
(la columna ``loop.blocked_vocabulary_list.declared_names`` que la administración del vocabulario
escribe y
el validador de atribución lee, TASK-350), que incluye ``laz_0038`` (la marca
``accreditation.adoption_alert`` de ``adoption_low`` que escribe ``adoption_check``, TASK-323), que
incluye ``laz_0035`` a ``laz_0037`` y ``laz_0034`` (el tipo
``organization`` de ``notifications.notification.deep_link_ref`` que escribe
``notification_engine``, TASK-324), que incluye ``laz_0033`` (el uso por
solicitud del asistente en ``loop.assistant_request``, la causa ``budget_exceeded`` y el borrador
sin citas que declara evidencia insuficiente, que escriben las rutas y el consumidor del
asistente, TASK-316), que incluye ``laz_0032`` (la columna
``accreditation.export_package.stored_objects`` que el consumidor de exportación escribe al cerrar
el paquete y las rutas de descarga leen, TASK-345), que incluye ``laz_0029`` a ``laz_0031`` (los
esquemas ``loop``, ``notifications`` y ``accreditation`` de U-04), que incluye ``gob_0028`` y
``gob_0027``, que incluye ``gob_0026`` (la tabla
``fleet.fleet_alarm_evaluation`` con la histéresis que ``evaluate_fleet_alarms`` lee y escribe,
VIG-161), que incluye ``gob_0025`` (el ``crl_number`` de ``fleet.revocation_list_state``, que
reserva y firma ``regenerate_revocation_list``, TASK-220), que incluye ``gob_0024`` (la proyección
``fleet.observability_orphan_close`` que la ingesta escribe con cada cierre huérfano, VIG-156),
que incluye ``gob_0023`` (las columnas de la
reapertura en ``catalog.walk_test_session``, que la sesión de walk-test lee y escribe, VIG-150),
que incluye ``gob_0022`` (reemisión de la concesión de clip y ``first_served_at`` del clip de
verificación: sin ellos, las concesiones de clip no se reemiten ni el listado de clips de
comisionamiento se sirve, VIG-152), que incluye ``gob_0021`` (la marca global
``fleet.revocation_list_state`` que la revocación de un nodo sube en su transacción, TASK-218),
que incluye ``gob_0020`` (``record_id`` en ``catalog.gate_state_history``: sin él, la historia de
compuertas no puede escribirse), ``gob_0019`` (búsqueda del alta de nodo), ``gob_0018`` (esquema
``fleet``) y ``gob_0017`` (esquema ``catalog``), que incluye ``nuc_0016`` (las funciones de
``create_partitions`` y ``archive_audit_partitions``: crear particiones, contar la partición por
defecto, leer y desprender una partición de auditoría), que incluye ``nuc_0015`` (la política de
proveedor en el expediente, la auditoría y la bandeja: sin ella, un puerto que omitiera el filtro
de ``allowed_scopes`` expondría al proveedor todas las plantas del cliente), que incluye
``nuc_0014``
(``identity.provider_concessions_of``, la lista de ``GET /provider/concessions``), que incluye
``nuc_0013`` (el planificador
de ``vigia-worker``: avance y último éxito en ``shared.periodic_task``,
``shared.vigia_active_organizations`` y ``shared.vigia_outbox_oldest_pending``), que incluye
``nuc_0012`` (el recuento de emisiones de la vista en vivo), ``nuc_0011`` (el alcance de las
asignaciones de rol y la búsqueda de invitaciones), ``nuc_0010``
(el despacho de la bandeja: ``outbox_event.publish_seq``, ``trace_id`` y ``span_id``,
``shared.vigia_outbox_due_heads`` y ``shared.vigia_outbox_replay``), que incluye ``nuc_0009``
(``identity.concession_terms`` e ``identity.provider_concession_of`` de las concesiones del
proveedor, y la RLS de proveedor en todo ``identity``), ``nuc_0008``
(``identity.session_concession``, la concesión vigente dentro de la sentencia única del contexto),
``nuc_0007`` (``identity.login_organization`` y ``session_idle_expiry`` del inicio de
sesión), ``nuc_0006`` (las columnas de la verificación diferida de la marca en ``ledger.evidence`` y
``ledger.evidence_sample_run``) y ``nuc_0005`` (la columna
``ledger.record_type.chain_follows_scope`` y la guarda de puntos de control del encadenado)."""

_READ_VERSION: Final = text("SELECT shared.vigia_schema_version()")
_MISSING_SQLSTATES: Final = frozenset({"3F000", "42883", "42P01"})
"""``invalid_schema_name``, ``undefined_function``, ``undefined_table``: base sin migrar."""


class SchemaTooOld(RuntimeError):
    """El esquema es anterior al que exige la imagen: el proceso no debe arrancar."""

    def __init__(self, *, found: int | None, minimum: int) -> None:
        shown = "sin migrar" if found is None else str(found)
        super().__init__(
            f"el esquema de la base ({shown}) es anterior al mínimo que exige esta imagen "
            f"({minimum}): ejecuta las migraciones (alembic upgrade head) antes de arrancar"
        )
        self.found = found
        self.minimum = minimum


def _sqlstate(error: BaseException) -> str | None:
    for candidate in (error, getattr(error, "orig", None), error.__cause__):
        value = getattr(candidate, "sqlstate", None)
        if isinstance(value, str):
            return value
    return None


async def read_schema_version(connection: AsyncConnection) -> int | None:
    """Versión aplicada del esquema, o ``None`` si la base no está migrada.

    Si la función no existe, la transacción de ``connection`` queda abortada: úsese una conexión
    dedicada a esta comprobación.
    """
    try:
        result = await connection.execute(_READ_VERSION)
    except sa_exc.DBAPIError as error:
        if _sqlstate(error) in _MISSING_SQLSTATES:
            return None
        raise
    version = result.scalar_one()
    if version is None:
        return None
    if not isinstance(version, int) or isinstance(version, bool):
        raise TypeError("shared.vigia_schema_version() debe devolver un entero")
    return version


async def ensure_minimum_schema_version(
    connection: AsyncConnection, minimum: int = MINIMUM_SCHEMA_VERSION
) -> int:
    """Devuelve la versión aplicada; lanza ``SchemaTooOld`` si es menor que ``minimum``."""
    version = await read_schema_version(connection)
    if version is None or version < minimum:
        raise SchemaTooOld(found=version, minimum=minimum)
    return version
