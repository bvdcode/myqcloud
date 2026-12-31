import asyncio
import logging
import socket
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from firebase_messaging.proto.mcs_pb2 import DataMessageStanza
from google.protobuf.message import DecodeError

from myqcloud.push_receiver import (
    PUSH_SENDER_ID,
    CallPushEvent,
    DoorPushEvent,
    MyQPushReceiver,
    PushEvent,
    PushReceiverError,
    ReceiverIdentity,
    async_create_identity,
)


async def test_invalid_google_checkin_can_be_retried() -> None:
    with (
        patch(
            "myqcloud.push_receiver.FcmRegister.gcm_check_in",
            side_effect=DecodeError,
        ),
        pytest.raises(PushReceiverError, match="invalid response"),
    ):
        await async_create_identity(MagicMock())


IDENTITY = ReceiverIdentity(
    app_id="abcdefghijklabcdefghijklabcdefgh",
    instance_id="YQgNfw6Pm7Y",
    android_id="123",
    security_token="456",
)


def test_push_receiver_routes_only_its_own_garage_events() -> None:
    received: list[PushEvent] = []
    receiver = MyQPushReceiver(IDENTITY, received.append)
    message = DataMessageStanza(category=IDENTITY["app_id"], sent=1796150000000)
    fields = {
        "type": "device",
        "subType": "deviceaction",
        "notificationType": "Open",
        "serial_number": "door-1",
        "accountId": "account-1",
    }
    for key, value in fields.items():
        message.app_data.add(key=key, value=value)

    setattr(message, "from", "another-sender")
    receiver._handle_data_message(message)
    setattr(message, "from", PUSH_SENDER_ID)
    message.category = "another-receiver"
    receiver._handle_data_message(message)
    assert not received

    message.category = IDENTITY["app_id"]
    receiver._handle_data_message(message)
    assert received == [DoorPushEvent("door-1", "account-1", "open", 1796150000, ("door-1",))]


def _make_message(fields: dict[str, str], sent: int = 1796150000000) -> DataMessageStanza:
    message = DataMessageStanza(category=IDENTITY["app_id"], sent=sent)
    setattr(message, "from", PUSH_SENDER_ID)
    for key, value in fields.items():
        message.app_data.add(key=key, value=value)
    return message


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "call_received", "callEventId": "call-1", "eventId": "notification-1"},
        {"notificationType": "VoIPCallReceived", "eventId": "call-1"},
    ],
)
def test_call_uses_the_camera_serial_and_never_moves_the_door(fields: dict[str, str]) -> None:
    received: list[PushEvent] = []
    receiver = MyQPushReceiver(IDENTITY, received.append)
    message = _make_message(
        {
            "serial_number": "keypad-1",
            "associated_serial_number": "door-1",
            "accountId": "account-1",
            "notificationType": "ConsolidatedEvent",
            "title": "Garage Door Opened",
            **fields,
        }
    )
    receiver._handle_data_message(message)
    assert received == [
        CallPushEvent(
            "keypad-1", "account-1", 1796150000, fields.get("callEventId"), fields.get("eventId")
        )
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "call_received", "associated_serial_number": "door-1"},
        {"type": "camera_motion_detected", "serial_number": "keypad-1"},
        {
            "type": "consolidated_event",
            "device_event": "MotionDetected",
            "serial_number": "keypad-1",
        },
        {"type": "device", "serial_number": "keypad-1", "alert": "Call button pressed"},
    ],
)
def test_call_requires_an_explicit_incoming_call_and_source(fields: dict[str, str]) -> None:
    received: list[PushEvent] = []
    receiver = MyQPushReceiver(IDENTITY, received.append)
    receiver._handle_data_message(_make_message({**fields, "callEventId": "call-1"}))
    assert not received


def test_ignored_consolidated_push_logs_only_event_labels(caplog: pytest.LogCaptureFixture) -> None:
    receiver = MyQPushReceiver(IDENTITY, MagicMock())
    message = _make_message(
        {
            "type": "consolidated_event",
            "notificationType": "ConsolidatedEvent",
            "device_event": "Unrecognized",
            "serial_number": "private-serial",
            "accountId": "private-account",
            "callEventId": "private-call",
            "title": "private-title",
            "alert": "private-notification",
        }
    )
    with caplog.at_level(logging.DEBUG, logger="myqcloud.push_receiver"):
        receiver._handle_data_message(message)
    assert "reason=unrecognized consolidated state" in caplog.text
    assert "'device_event': 'Unrecognized'" in caplog.text
    assert "'notificationType': 'ConsolidatedEvent'" in caplog.text
    assert "private_fields=" in caplog.text
    assert "private-" not in caplog.text


def test_ignored_unknown_push_logs_its_schema_without_private_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    receiver = MyQPushReceiver(IDENTITY, MagicMock())
    message = _make_message(
        {
            "type": "new_event_shape",
            "subType": "door_action",
            "serial_number": "private-serial",
            "accountId": "private-account",
            "eventId": "Closed",
            "doorAction": "Opened",
        }
    )
    with caplog.at_level(logging.DEBUG, logger="myqcloud.push_receiver"):
        receiver._handle_data_message(message)
    assert "reason=unrecognized notification type" in caplog.text
    assert "'type': 'new_event_shape'" in caplog.text
    assert "state_hints=('open',)" in caplog.text
    assert "other_fields=('doorAction',)" in caplog.text
    assert "private-serial" not in caplog.text
    assert "private-account" not in caplog.text


def test_push_receiver_parses_consolidated_and_hybrid_door_events() -> None:
    received: list[PushEvent] = []
    receiver = MyQPushReceiver(IDENTITY, received.append)

    receiver._handle_data_message(
        _make_message(
            {
                "type": "consolidated_event",
                "device_event": "Closed",
                "serial_number": "camera-1",
                "associated_serial_number": "door-1",
                "accountId": "account-1",
            },
            sent=1796150001000,
        )
    )
    receiver._handle_data_message(
        _make_message(
            {
                "type": "device",
                "subType": "deviceaction",
                "notificationType": "ConsolidatedEvent",
                "device_event": "",
                "title": "Garage Door Opened",
                "serial_number": "camera-1",
                "associated_serial_number": "door-1",
                "accountId": "account-1",
            },
            sent=1796150002000,
        )
    )
    receiver._handle_data_message(
        _make_message(
            {
                "type": "consolidated_event",
                "device_event": "",
                "title": "Motion detected",
                "alert": "Person detected at driveway",
                "serial_number": "camera-1",
                "associated_serial_number": "door-1",
                "accountId": "account-1",
            },
            sent=1796150003000,
        )
    )

    assert received == [
        DoorPushEvent("camera-1", "account-1", "closed", 1796150001, ("camera-1", "door-1")),
        DoorPushEvent("camera-1", "account-1", "open", 1796150002, ("camera-1", "door-1")),
    ]


@pytest.mark.parametrize(
    ("event", "title", "alert", "expected"),
    [
        ("MotionDetected", "Garage Door Opened", "Open the app", None),
        ("Closed", "Garage Door Opened", "", "closed"),
        ("", "Motion detected", "Open the app to view the recording", None),
        ("", "Garage Door Closed", "Open the app for details", "closed"),
        (None, "", "Garage Door Opened.", "open"),
        (None, "", "Garage Door Closed!", "closed"),
        (None, "Garage Door Close!", "Open the app", None),
        (None, "Garage Door Closed?", "", None),
        (None, "Garage Door Opened", "Garage Door Closed", None),
        ("", "Main Garage", "Main Garage just opened", "open"),
        ("", "Main Garage", "Main Garage just closed.", "closed"),
        ("", "Main Garage", "Main Garage just stopped!", "stopped"),
        ("", "Main Garage", "Main Garage opened", "open"),
        ("", "Main  Garage", "Main Garage  just opened", "open"),
        ("", "Main Garage", "Main Garage close!", None),
        ("", "Main Garage", "Main Garage closed?", None),
        ("", "Main Garage", "Open the app to view Main Garage", None),
        ("", "Motion detected", "Someone just opened the door", None),
        ("", "", "Motion detected. Someone just opened.", None),
    ],
)
def test_consolidated_push_requires_an_unambiguous_position(
    event: str | None, title: str, alert: str, expected: str | None
) -> None:
    received: list[PushEvent] = []
    receiver = MyQPushReceiver(IDENTITY, received.append)
    fields = {
        "type": "consolidated_event",
        "serial_number": "door-1",
        "title": title,
        "alert": alert,
    }
    if event is not None:
        fields["device_event"] = event

    receiver._handle_data_message(_make_message(fields))

    assert len(received) == (0 if expected is None else 1)
    if expected is not None:
        assert isinstance(received[0], DoorPushEvent)
        assert received[0].state == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"type": "device", "subType": "deviceaction", "notificationType": "DoorClosed"}, "closed"),
        ({"type": "consolidated_event", "device_event": "Door_Closed"}, "closed"),
        ({"notificationType": "ConsolidatedEvent", "device_event": "Closed"}, "closed"),
        ({"notificationType": "ConsolidatedEvent", "device_event": "Door-Stopped"}, "stopped"),
    ],
)
def test_push_preserves_structured_position_events(fields: dict[str, str], expected: str) -> None:
    received: list[PushEvent] = []
    receiver = MyQPushReceiver(IDENTITY, received.append)
    receiver._handle_data_message(_make_message({**fields, "serial_number": "door-1"}))

    assert len(received) == 1
    assert isinstance(received[0], DoorPushEvent)
    assert received[0].state == expected


@pytest.fixture
def server_context(tmp_path: Path) -> ssl.SSLContext:
    """Create a TLS server context with a temporary self-signed certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    return context


async def test_stop_does_not_wait_for_an_unconfirmed_tls_shutdown(
    server_context: ssl.SSLContext,
) -> None:
    client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_context.check_hostname = False
    client_context.verify_mode = ssl.CERT_NONE
    logged_in = asyncio.Event()
    receiver = MyQPushReceiver(IDENTITY, MagicMock())

    with socket.create_server(("127.0.0.1", 0)) as server:

        def accept() -> ssl.SSLSocket:
            connection, _address = server.accept()
            return server_context.wrap_socket(connection, server_side=True)

        accepting = asyncio.create_task(asyncio.to_thread(accept))
        with (
            patch("firebase_messaging.fcmpushclient.MCS_HOST", "127.0.0.1"),
            patch("firebase_messaging.fcmpushclient.MCS_PORT", server.getsockname()[1]),
            patch("ssl.create_default_context", return_value=client_context),
            patch.object(receiver, "_login", AsyncMock(side_effect=logged_in.set)),
        ):
            await receiver.start()
            async with asyncio.timeout(5):
                await logged_in.wait()
        with await accepting:
            await receiver.stop()
            _done, pending = await asyncio.wait(receiver.tasks, timeout=5)

    assert not pending
