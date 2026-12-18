"""Power cache, stale data and explicit refresh without background camera calls."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientSession

from myqcloud import KeypadPower, MyQApiError, MyQAuth, MyQCamera, MyQClient

from .http import FakeResponse, FakeSession

KEYPAD = MyQCamera("VK-0001-12345678", True, "vkp-camera")


@pytest.mark.parametrize("battery", [True, -1, 101, float("nan"), float("inf"), 10**300, "50"])
def test_bad_battery_values_are_unknown(battery: object) -> None:
    power = KeypadPower.from_device({"status": {"pwr": {"battLv": battery, "sleepMode": {}}}})
    assert power.battery_percent is None
    assert power.sleep_mode is None


def test_restore_preserves_sample_age_and_expires_without_refresh() -> None:
    with patch("myqcloud.keypad_power.time.time", return_value=100000):
        power = KeypadPower.from_storage(
            {"sampled_at": 100000 - 43201, "battery_percent": 65, "sleep_mode": "LPDS"}
        )
        assert power is not None and power.battery_percent == 65 and not power.fresh
        assert KeypadPower.from_storage({"sampled_at": 10**300}) is None


async def test_explicit_power_read_is_one_get_with_no_wake() -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse(
                "", body=b'{"id":"12345678","status":{"pwr":{"battLv":71,"sleepMode":"LPDS"}}}'
            )
        ]
    )
    auth = MagicMock(spec=MyQAuth)
    auth.async_access_token = AsyncMock(return_value="synthetic-access")
    power = await MyQClient(cast(ClientSession, session), auth).async_get_keypad_power(KEYPAD)
    assert power.battery_percent == 71
    assert power.sleep_mode == "LPDS"
    assert len(session.calls) == 1
    assert session.calls[0].method == "GET"
    assert "/do/wakeup" not in session.calls[0].url
    assert session.calls[0].kwargs["allow_redirects"] is False
    assert {"BrandId", "App-Version", "User-Agent", "partnerId"} <= session.calls[0].kwargs[
        "headers"
    ].keys()


async def test_power_rejects_another_camera_report() -> None:
    session = FakeSession(request_responses=[FakeResponse("", body=b'{"id":"999"}')])
    auth = MagicMock(spec=MyQAuth)
    auth.async_access_token = AsyncMock(return_value="synthetic-access")
    with pytest.raises(MyQApiError, match="different camera"):
        await MyQClient(cast(ClientSession, session), auth).async_get_keypad_power(KEYPAD)
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [(302, b"", "302"), (200, b"x" * 1_024_001, "size limit")],
    ids=["redirect", "oversized"],
)
async def test_explicit_power_request_rejects_redirect_or_oversized_body(
    status: int, body: bytes, message: str
) -> None:
    auth = MagicMock(spec=MyQAuth)
    auth.async_access_token = AsyncMock(return_value="synthetic")
    session = FakeSession(request_responses=[FakeResponse("", status=status, body=body)])
    with pytest.raises(MyQApiError, match=message):
        await MyQClient(cast(ClientSession, session), auth).async_get_keypad_power(KEYPAD)
    assert len(session.calls) == 1
