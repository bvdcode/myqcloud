import pytest

from myqcloud.exceptions import MyQApiError
from myqcloud.history import parse_device_history


def test_parse_device_history_preserves_actor_and_normalizes_action() -> None:
    events = parse_device_history(
        {
            "device_history": [
                {
                    "id": 123,
                    "event_timestamp": "2026-12-20T01:25:37.123+00:00",
                    "event_type": "Door",
                    "event": {
                        "device_event": "Door_Opened",
                        "device_name": "Main garage",
                        "device_type": "garagedoor",
                        "device_serial_number": "door-1",
                    },
                    "event_by": {
                        "name": "Vadim",
                        "source": "myQ App",
                        "user_id": "user-1",
                    },
                }
            ]
        }
    )

    assert len(events) == 1
    event = events[0]
    assert event.event_id == "123"
    assert event.event_timestamp.isoformat() == "2026-12-20T01:25:37.123000+00:00"
    assert event.device_serial_number == "door-1"
    assert event.actor_name == "Vadim"
    assert event.actor_source == "myQ App"
    assert event.actor_user_id == "user-1"
    assert event.action == "opened"


def test_parse_device_history_accepts_missing_optional_nested_fields() -> None:
    events = parse_device_history(
        {
            "device_history": [
                {
                    "event_timestamp": "2026-12-20T01:25:37Z",
                    "event": {},
                }
            ]
        }
    )

    assert events[0].event_id is None
    assert events[0].actor_name is None
    assert events[0].action is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"device_history": "invalid"},
        {"device_history": [{}]},
        {"device_history": [{"event_timestamp": "not-a-date"}]},
    ],
)
def test_parse_device_history_rejects_invalid_payload(payload: dict[str, object]) -> None:
    with pytest.raises(MyQApiError):
        parse_device_history(payload)
