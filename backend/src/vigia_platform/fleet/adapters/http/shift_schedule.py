"""Horario de turnos de la planta (TASK-618; V3.3, V3.9; BR-LAZ-06 y 122).

- ``GET /plants/{plant_id}/shift-schedule`` (``hierarchy.read`` sobre la planta): la versión
  vigente y, si la hay, la siguiente que aún no rige; sin horario, ``configured = false`` (la
  consola dice «turnos sin configurar»). Cada turno trae su **franja** (``label``:
  «22:00-06:00»), que es lo que muestra la consola; el código (``T1``…) es interno.
- ``PUT /plants/{plant_id}/shift-schedule`` (``organization.settings`` sobre la planta, como la
  configuración del lazo): versión nueva con los turnos, los umbrales de las alarmas de señales
  (``signal_stuck_hours``, 24 por omisión; ``signal_invalid_percent``, 5 por omisión),
  ``effective_from`` opcional y ``reason_es`` (10 a 500); registro. ``effective_from`` tiene que
  ser un límite: el fin de un turno del horario vigente que sea el inicio de uno del nuevo (si
  no, ``invalid_request`` con ``fleet_shift_schedule_boundary``); por omisión, el próximo límite,
  nunca «ahora» en mitad de un turno. Registro
  ``plant_shift_schedule_set``. Un horario con huecos, solapes, un turno de más de 16 h, un motivo
  que no pasa la política o un ``effective_from`` anterior a ahora o a la versión anterior:
  ``invalid_request`` y ninguna versión nueva.

Planta inexistente, de otra organización o fuera del alcance: ``not_found``. Bajo concesión del
proveedor: ``not_found`` con ``authorization_denied`` (el horario no es de la puesta en marcha).
El servicio vive en ``app.state`` con su propia clave (``SHIFT_SCHEDULE_STATE_KEY``), que deja la
unidad ``fleet``; sin él, ``internal_error``. ``Cache-Control: no-store``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, StrictStr

from vigia_platform.fleet.application.shift_summary import (
    PlantShiftView,
    ScheduleRequest,
    ShiftScheduleService,
)
from vigia_platform.fleet.detail_codes import FleetDetailCode
from vigia_platform.fleet.domain.shifts import (
    DEFAULT_SIGNAL_INVALID_PERCENT,
    DEFAULT_SIGNAL_STUCK_HOURS,
    ShiftScheduleBoundaryInvalid,
    ShiftScheduleInvalid,
    ShiftScheduleVersion,
)
from vigia_platform.identity.authz.matrix import PermissionKey
from vigia_platform.ledger.adapters.http.services import exact_query, no_store
from vigia_platform.shared.api.declarations import body_limit, requires
from vigia_platform.shared.api.errors import ApiError, ApiErrorCode
from vigia_platform.shared.api.middleware import request_context
from vigia_platform.shared.observability.logging import get_logger
from vigia_platform.shared.signing.keys import format_timestamp

__all__ = ["SHIFT_SCHEDULE_STATE_KEY", "shift_schedule_router", "shift_schedule_service"]

SHIFT_SCHEDULE_STATE_KEY: Final = "vigia_fleet_shift_schedule"
PATH: Final = "/plants/{plant_id}/shift-schedule"
BODY_LIMIT_BYTES: Final = 4_096
"""Cuerpo máximo del ``PUT`` `[objetivo propio]`: seis turnos y un motivo de 500 caben holgados."""
_READ: Final = PermissionKey.HIERARCHY_READ.value
_SETTINGS: Final = PermissionKey.ORGANIZATION_SETTINGS.value
_BOUNDARY: Final = FleetDetailCode.SHIFT_SCHEDULE_BOUNDARY.value

_log = get_logger("fleet.http")


def shift_schedule_service(request: Request) -> ShiftScheduleService:
    """El servicio del horario; sin él, ``internal_error`` (nunca deja pasar)."""
    service = getattr(request.app.state, SHIFT_SCHEDULE_STATE_KEY, None)
    if not isinstance(service, ShiftScheduleService):
        _log.error("la ruta del horario de turnos no tiene su servicio instalado")
        raise ApiError(ApiErrorCode.INTERNAL_ERROR)
    return service


Service = Annotated[ShiftScheduleService, Depends(shift_schedule_service)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ShiftBody(_Strict):
    code: StrictStr = Field(min_length=1, max_length=16)
    start_local: StrictStr = Field(min_length=5, max_length=5)
    end_local: StrictStr = Field(min_length=5, max_length=5)


class ShiftScheduleBody(_Strict):
    shifts: tuple[ShiftBody, ...] = Field(min_length=1, max_length=6)
    signal_stuck_hours: StrictInt = Field(default=DEFAULT_SIGNAL_STUCK_HOURS, ge=1, le=168)
    signal_invalid_percent: StrictInt = Field(default=DEFAULT_SIGNAL_INVALID_PERCENT, ge=1, le=100)
    effective_from: AwareDatetime | None = None
    reason_es: StrictStr = Field(min_length=10, max_length=500)


class ShiftOut(_Strict):
    code: str
    start_local: str
    end_local: str
    label: str
    """La franja horaria que muestra la consola (BR-LAZ-122)."""


class ScheduleVersionOut(_Strict):
    version: int
    shifts: tuple[ShiftOut, ...]
    signal_stuck_hours: int
    signal_invalid_percent: int
    effective_from: str
    set_by: uuid.UUID
    reason_es: str
    created_at: str


class ShiftScheduleView(_Strict):
    plant_id: uuid.UUID
    timezone: str
    configured: bool
    current: ScheduleVersionOut | None
    pending: ScheduleVersionOut | None
    """Una versión guardada que todavía no rige (``effective_from`` futuro)."""


def _version(version: ShiftScheduleVersion | None) -> ScheduleVersionOut | None:
    if version is None:
        return None
    schedule = version.schedule
    return ScheduleVersionOut(
        version=version.version,
        shifts=tuple(
            ShiftOut(
                code=shift.code,
                start_local=f"{shift.start_local:%H:%M}",
                end_local=f"{shift.end_local:%H:%M}",
                label=shift.label,
            )
            for shift in schedule.shifts
        ),
        signal_stuck_hours=schedule.signal_stuck_hours,
        signal_invalid_percent=schedule.signal_invalid_percent,
        effective_from=format_timestamp(version.effective_from),
        set_by=version.set_by,
        reason_es=version.reason_es,
        created_at=format_timestamp(version.created_at),
    )


def _view(view: PlantShiftView) -> ShiftScheduleView:
    return ShiftScheduleView(
        plant_id=view.plant_id,
        timezone=view.timezone,
        configured=view.configured,
        current=_version(view.current),
        pending=_version(view.pending),
    )


def shift_schedule_router() -> APIRouter:
    router = APIRouter(tags=["flota"])

    @router.get(
        PATH,
        dependencies=[requires(_READ), Depends(exact_query())],
        summary="Horario de turnos de la planta (franjas horarias)",
    )
    async def shift_schedule(
        plant_id: uuid.UUID, request: Request, response: Response, service: Service
    ) -> ShiftScheduleView:
        no_store(response)
        return _view(await service.schedule(request_context(request), plant_id))

    @router.put(
        PATH,
        dependencies=[
            requires(_SETTINGS, detail_codes=(_BOUNDARY,)),
            body_limit(BODY_LIMIT_BYTES),
            Depends(exact_query()),
        ],
        summary="Fija una versión nueva del horario de turnos de la planta, con motivo",
    )
    async def set_shift_schedule(
        plant_id: uuid.UUID,
        body: ShiftScheduleBody,
        request: Request,
        response: Response,
        service: Service,
    ) -> ShiftScheduleView:
        no_store(response)
        effective_from: datetime | None = body.effective_from
        try:
            view = await service.set_schedule(
                request_context(request),
                plant_id,
                ScheduleRequest(
                    shifts=tuple(
                        (shift.code, shift.start_local, shift.end_local) for shift in body.shifts
                    ),
                    reason_es=body.reason_es,
                    signal_stuck_hours=body.signal_stuck_hours,
                    signal_invalid_percent=body.signal_invalid_percent,
                    effective_from=effective_from,
                ),
            )
        except ShiftScheduleBoundaryInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST, detail_code=_BOUNDARY) from None
        except ShiftScheduleInvalid:
            raise ApiError(ApiErrorCode.INVALID_REQUEST) from None
        return _view(view)

    return router
