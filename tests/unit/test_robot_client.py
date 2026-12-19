import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import replace

import pytest

from ai_core.common import AiCoreError, ErrorCode
from ai_core.robot.client import BridgeClient
from ai_core.robot.config import RobotConfig
from ai_core.robot.protocol import MessageType
from bridge_fake import FakeBridge, default_responder, raw_frame
from helpers import TEST_ENV


def _config(port: int, **overrides: object) -> RobotConfig:
    base = RobotConfig.from_env({**TEST_ENV, "ROBOT_BRIDGE_PORT": str(port)})
    settings: dict[str, object] = {"io_timeout_s": 0.5, "connect_timeout_s": 0.5, **overrides}
    return replace(base, **settings)


def _expect_failure(client: BridgeClient) -> None:
    with pytest.raises(AiCoreError):
        client.request(MessageType.STATUS, {}, correlation_id="c")


@pytest.fixture
def bridge() -> Iterator[FakeBridge]:
    fake = FakeBridge()
    yield fake
    fake.close()


def test_control_connection_is_reused(bridge: FakeBridge) -> None:
    client = BridgeClient(_config(bridge.port))
    for _ in range(3):
        _, response = client.request(MessageType.STATUS, {}, correlation_id="c1")
        assert response.ok
    assert bridge.connections == 1
    assert [r["correlation_id"] for r in bridge.requests] == ["c1", "c1", "c1"]
    client.close()


def test_request_ids_are_unique_and_safe(bridge: FakeBridge) -> None:
    client = BridgeClient(_config(bridge.port))
    ids = {client.request(MessageType.PING, {}, correlation_id="c")[0] for _ in range(5)}
    assert len(ids) == 5
    assert all(len(i) <= 64 and i.startswith("aic-") for i in ids)
    client.close()


def test_closed_control_connection_reconnects_before_sending(bridge: FakeBridge) -> None:
    client = BridgeClient(_config(bridge.port))
    client.request(MessageType.STATUS, {}, correlation_id="c")
    bridge.close_connections()
    time.sleep(0.1)
    _, response = client.request(MessageType.STATUS, {}, correlation_id="c")
    assert response.ok
    assert bridge.connections == 2
    client.close()


def test_unreachable_bridge() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = BridgeClient(_config(port))
    with pytest.raises(AiCoreError) as info:
        client.request(MessageType.STATUS, {}, correlation_id="c")
    assert info.value.code is ErrorCode.ROBOT_BRIDGE_UNAVAILABLE
    assert info.value.http_status == 503
    assert info.value.details["reason"] in ("connect_failed", "connect_timeout")


def test_silent_bridge_times_out_and_drops_control_connection() -> None:
    bridge = FakeBridge(responder=lambda request: None)
    try:
        client = BridgeClient(_config(bridge.port))
        started = time.monotonic()
        with pytest.raises(AiCoreError) as info:
            client.request(MessageType.STATUS, {}, correlation_id="c")
        assert info.value.code is ErrorCode.ROBOT_BRIDGE_TIMEOUT
        assert time.monotonic() - started < 2
        bridge.responder = default_responder
        client.request(MessageType.STATUS, {}, correlation_id="c")
        assert bridge.connections == 2
    finally:
        bridge.close()


@pytest.mark.parametrize(
    "reply",
    [
        raw_frame(b"not json"),
        (70000).to_bytes(4, "big"),
        (0).to_bytes(4, "big"),
        raw_frame(b'{"protocol": "jamswift.robot-bridge"}'),
    ],
)
def test_protocol_violations(reply: bytes) -> None:
    bridge = FakeBridge(responder=lambda request: reply)
    try:
        client = BridgeClient(_config(bridge.port))
        with pytest.raises(AiCoreError) as info:
            client.request(MessageType.STATUS, {}, correlation_id="c")
        assert info.value.code is ErrorCode.ROBOT_PROTOCOL_ERROR
    finally:
        bridge.close()


def test_mismatched_request_id_is_rejected(bridge: FakeBridge) -> None:
    def wrong_id(request: dict[str, object]) -> dict[str, object]:
        return default_responder({**request, "request_id": "other"})

    bridge.responder = wrong_id
    client = BridgeClient(_config(bridge.port))
    with pytest.raises(AiCoreError) as info:
        client.request(MessageType.STATUS, {}, correlation_id="c")
    assert info.value.details == {"field": "request_id"}


def test_stop_uses_a_separate_connection_while_control_is_blocked() -> None:
    def hang_status(request: dict[str, object]) -> dict[str, object] | None:
        return None if request["type"] == "status" else default_responder(request)

    bridge = FakeBridge(responder=hang_status)
    try:
        client = BridgeClient(_config(bridge.port, io_timeout_s=3.0))
        blocked = threading.Thread(
            target=_expect_failure,
            args=(client,),
            daemon=True,
        )
        blocked.start()
        deadline = time.monotonic() + 2
        while not bridge.requests_of("status"):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        started = time.monotonic()
        _, response = client.stop(correlation_id="emergency")
        assert response.ok
        assert time.monotonic() - started < 1
        assert bridge.connections == 2
        stop = bridge.requests_of("stop")[0]
        assert stop["payload"] == {}
        assert stop["correlation_id"] == "emergency"
        bridge.release.set()
        blocked.join(5)
    finally:
        bridge.close()


def test_busy_control_channel_is_reported() -> None:
    bridge = FakeBridge(responder=lambda request: None)
    try:
        client = BridgeClient(_config(bridge.port, io_timeout_s=0.3))
        holder = threading.Thread(
            target=_expect_failure,
            args=(client,),
            daemon=True,
        )
        holder.start()
        time.sleep(0.05)
        with pytest.raises(AiCoreError) as info:
            client.request(MessageType.TELEMETRY, {}, correlation_id="c")
        assert info.value.code in (
            ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
            ErrorCode.ROBOT_BRIDGE_TIMEOUT,
        )
        holder.join(5)
    finally:
        bridge.close()


def test_expired_deadline_is_stale_and_nothing_is_sent(bridge: FakeBridge) -> None:
    client = BridgeClient(_config(bridge.port), monotonic=lambda: 100.0)
    with pytest.raises(AiCoreError) as info:
        client.request(MessageType.COMMAND, {}, correlation_id="c", deadline=99.9995)
    assert info.value.code is ErrorCode.ROBOT_COMMAND_STALE
    assert bridge.requests == []
    assert bridge.connections == 0


def test_ttl_is_the_remaining_budget(bridge: FakeBridge) -> None:
    client = BridgeClient(_config(bridge.port), monotonic=lambda: 100.0)
    client.request(MessageType.STATUS, {}, correlation_id="c", deadline=100.75)
    client.request(MessageType.STATUS, {}, correlation_id="c", deadline=200.0)
    client.request(MessageType.STATUS, {}, correlation_id="c")
    assert [r["ttl_ms"] for r in bridge.requests] == [750, 2000, 2000]
    client.close()
