"""``performed_at`` de la evidencia de una acción frente al instante de la entrada (O-65).

La marca bien formada y no posterior a la entrada se acepta (también la del mismo milisegundo);
una posterior es ``loop_performed_at_in_future``, un rechazo con nombre (400
``invalid_request``) para que la consola lo ancle al campo de la fecha. Lo que no tiene la forma
del contrato sigue siendo ``invalid_request`` sin ``detail_code`` (esquema estricto).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from vigia_platform.loop.application.actions import ActionRejected, ActionRequestInvalid
from vigia_platform.loop.application.evidence import _performed_at
from vigia_platform.loop.detail_codes import HTTP_STATUS_BY_DETAIL_CODE, LoopDetailCode
from vigia_platform.shared.api.errors import ApiErrorCode

ENTRY = datetime(2026, 12, 7, 15, 30, 0, 250_000, tzinfo=UTC)
"""El instante de la entrada (milisegundos, como ``to_millisecond``)."""


def _mark(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


@pytest.mark.parametrize("before", [timedelta(0), timedelta(milliseconds=1), timedelta(days=30)])
def test_a_mark_not_after_the_entry_is_accepted(before: timedelta) -> None:
    assert _performed_at(_mark(ENTRY - before), ENTRY) == ENTRY - before


@pytest.mark.parametrize("after", [timedelta(milliseconds=1), timedelta(days=11)])
def test_a_mark_after_the_entry_is_the_named_rejection(after: timedelta) -> None:
    with pytest.raises(ActionRejected) as rejected:
        _performed_at(_mark(ENTRY + after), ENTRY)
    assert rejected.value.detail_code is LoopDetailCode.PERFORMED_AT_IN_FUTURE
    assert HTTP_STATUS_BY_DETAIL_CODE[rejected.value.detail_code] == (
        ApiErrorCode.INVALID_REQUEST,
        400,
    )


@pytest.mark.parametrize(
    "value",
    [None, "2026-12-07T15:30:00Z", "2026-12-07 15:30:00.000Z", "2026-02-30T10:00:00.000Z"],
)
def test_a_mark_without_the_contract_shape_stays_without_detail_code(value: object) -> None:
    with pytest.raises(ActionRequestInvalid):
        _performed_at(value, ENTRY)
