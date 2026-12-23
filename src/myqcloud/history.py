from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import cast

from .exceptions import MyQApiError
from .models import MyQDeviceHistoryEvent


def parse_device_history(payload: Mapping[str, object]) -> tuple[MyQDeviceHistoryEvent, ...]:
    """Decode the event list returned by the account history service."""
    raw_events = payload.get("device_history")
    if not isinstance(raw_events, list):
        raise MyQApiError("MyQ device history returned no event list")

    events: list[MyQDeviceHistoryEvent] = []
    for raw_event in raw_events:
        if not isinstance(raw_event, dict):
            raise MyQApiError("MyQ returned an invalid device history event")
        events.append(_parse_event(cast(dict[str, object], raw_event)))
    return tuple(events)


def _parse_event(raw_event: Mapping[str, object]) -> MyQDeviceHistoryEvent:
    raw_timestamp = raw_event.get("event_timestamp")
    if not isinstance(raw_timestamp, str) or not raw_timestamp:
        raise MyQApiError("MyQ device history event has no timestamp")
    try:
        timestamp = datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise MyQApiError("MyQ device history returned an invalid timestamp") from error
    if timestamp.tzinfo is None:
        raise MyQApiError("MyQ device history timestamp has no timezone")

    raw_detail = raw_event.get("event")
    detail = cast(dict[str, object], raw_detail) if isinstance(raw_detail, dict) else {}
    raw_actor = raw_event.get("event_by")
    actor = cast(dict[str, object], raw_actor) if isinstance(raw_actor, dict) else {}
    return MyQDeviceHistoryEvent(
        event_id=_string_value(raw_event.get("id")),
        event_timestamp=timestamp.astimezone(UTC),
        event_type=_string_value(raw_event.get("event_type")),
        device_event=_string_value(detail.get("device_event")),
        device_name=_string_value(detail.get("device_name")),
        device_type=_string_value(detail.get("device_type")),
        device_serial_number=_string_value(detail.get("device_serial_number")),
        actor_name=_string_value(actor.get("name")),
        actor_source=_string_value(actor.get("source")),
        actor_user_id=_string_value(actor.get("user_id")),
    )


def _string_value(value: object) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None
