import json
from collections.abc import Iterator
from dataclasses import dataclass, replace

import pytest

from ai_core.api.app import InferenceApi
from ai_core.api.robot_routes import RobotRoutes
from ai_core.api.security import RequestContext
from ai_core.common import AiCoreError, ErrorCode
from ai_core.robot import BridgeClient, RobotConfig, RobotGateway
from ai_core.router import Holder
from bridge_fake import FakeBridge, default_responder, error_response
from helpers import TEST_ENV, make_stack

TOKEN = "t" * 40
AUTH = f"Bearer {TOKEN}"
CONTEXT = RequestContext("req-1", "corr-1")
FORWARD = {"action": "forward", "linear_speed_mps": 0.05, "duration_ms": 1000}


@dataclass
class RobotStack:
    api: InferenceApi
    bridge: FakeBridge
    gateway: RobotGateway


def _config(port: int, *, enabled: bool) -> RobotConfig:
    env = {
        **TEST_ENV,
        "ROBOT_BRIDGE_PORT": str(port),
        "ROBOT_COMMANDS_ENABLED": "true" if enabled else "false",
        "ROBOT_API_TOKEN": TOKEN if enabled else "",
    }
    return replace(RobotConfig.from_env(env), io_timeout_s=0.5, connect_timeout_s=0.5)


def _build(enabled: bool) -> RobotStack:
    bridge = FakeBridge()
    config = _config(bridge.port, enabled=enabled)
    gateway = RobotGateway(config, BridgeClient(config))
    api = make_stack().api
    RobotRoutes(gateway).register(api)
    return RobotStack(api, bridge, gateway)


@pytest.fixture
def enabled() -> Iterator[RobotStack]:
    stack = _build(True)
    yield stack
    stack.bridge.close()


@pytest.fixture
def disabled() -> Iterator[RobotStack]:
    stack = _build(False)
    yield stack
    stack.bridge.close()


def _command(
    stack: RobotStack, body: object, authorization: str | None = AUTH
) -> tuple[int, dict[str, object], dict[str, str]]:
    response = stack.api.handle(
        "POST",
        "/api/v1/robot/commands",
        json.dumps(body).encode(),
        context=CONTEXT,
        authorization=authorization,
    )
    return response.status, response.payload, dict(response.headers)


class TestDisabled:
    def test_commands_are_forbidden(self, disabled: RobotStack) -> None:
        status, payload, _ = _command(disabled, FORWARD)
        assert status == 403
        assert payload["error"]["code"] == "ROBOT_COMMANDS_DISABLED"
        assert disabled.bridge.requests == []

    def test_stop_still_works_without_token(self, disabled: RobotStack) -> None:
        response = disabled.api.handle("POST", "/api/v1/robot/stop", b"{}", context=CONTEXT)
        assert response.status == 200
        assert response.payload["status"] == "stopped"
        assert disabled.bridge.requests_of("stop")[0]["correlation_id"] == "corr-1"

    def test_status_reports_disabled_commands(self, disabled: RobotStack) -> None:
        response = disabled.api.handle("GET", "/api/v1/robot/status", b"")
        assert response.status == 200
        assert response.payload["commands_enabled"] is False
        assert response.payload["reachable"] is True
        assert response.payload["limits"]["max_linear_speed_mps"] == 0.1


class TestAuthentication:
    @pytest.mark.parametrize(
        "authorization",
        [None, "", "Bearer", f"Basic {TOKEN}", "Bearer wrong", f"Bearer {TOKEN}x", TOKEN],
    )
    def test_invalid_credentials(self, enabled: RobotStack, authorization: str | None) -> None:
        status, payload, headers = _command(enabled, FORWARD, authorization)
        assert status == 401
        assert payload["error"]["code"] == "UNAUTHORIZED"
        assert headers["WWW-Authenticate"] == "Bearer"
        assert TOKEN not in json.dumps(payload)
        assert enabled.bridge.requests == []

    def test_scheme_is_case_insensitive(self, enabled: RobotStack) -> None:
        status, _, _ = _command(enabled, FORWARD, f"bearer {TOKEN}")
        assert status == 202


class TestCommands:
    def test_accepted_command(self, enabled: RobotStack) -> None:
        status, payload, headers = _command(enabled, FORWARD)
        assert status == 202
        assert payload["status"] == "accepted"
        assert payload["command"]["state"] == "executing"
        assert payload["evidence"]["acceptance_only"] is True
        assert headers["X-Correlation-ID"] == "corr-1"
        sent = enabled.bridge.requests_of("command")[0]
        assert sent["payload"] == FORWARD
        assert sent["correlation_id"] == "corr-1"
        assert 1 <= int(str(sent["ttl_ms"])) <= 2000

    @pytest.mark.parametrize(
        ("body", "field"),
        [
            ({"action": "jump", "duration_ms": 1}, "action"),
            (
                {"action": "forward", "angular_speed_radps": 0.5, "duration_ms": 1},
                "angular_speed_radps",
            ),
            ({"action": "left", "linear_speed_mps": 0.05, "duration_ms": 1}, "linear_speed_mps"),
            ({**FORWARD, "linear_speed_mps": 0.11}, "linear_speed_mps"),
            ({**FORWARD, "linear_speed_mps": 0}, "linear_speed_mps"),
            ({**FORWARD, "linear_speed_mps": -0.05}, "linear_speed_mps"),
            ({**FORWARD, "linear_speed_mps": True}, "linear_speed_mps"),
            ({**FORWARD, "linear_speed_mps": "0.05"}, "linear_speed_mps"),
            ({**FORWARD, "duration_ms": 3001}, "duration_ms"),
            ({**FORWARD, "duration_ms": 0}, "duration_ms"),
            ({**FORWARD, "duration_ms": 1000.0}, "duration_ms"),
            ({**FORWARD, "extra": 1}, "extra"),
            (
                {"action": "right", "angular_speed_radps": 1.01, "duration_ms": 10},
                "angular_speed_radps",
            ),
        ],
    )
    def test_invalid_commands_never_reach_the_bridge(
        self, enabled: RobotStack, body: dict[str, object], field: str
    ) -> None:
        status, payload, _ = _command(enabled, body)
        assert status == 422
        assert payload["error"]["details"]["field"] == field
        assert enabled.bridge.requests == []

    def test_overflowing_number_is_rejected(self, enabled: RobotStack) -> None:
        response = enabled.api.handle(
            "POST",
            "/api/v1/robot/commands",
            b'{"action": "forward", "linear_speed_mps": 1e400, "duration_ms": 10}',
            authorization=AUTH,
        )
        assert response.status == 422
        assert response.payload["error"]["details"]["field"] == "linear_speed_mps"
        assert enabled.bridge.requests == []

    def test_nan_is_rejected_as_invalid_json(self, enabled: RobotStack) -> None:
        response = enabled.api.handle(
            "POST",
            "/api/v1/robot/commands",
            b'{"action": "forward", "linear_speed_mps": NaN, "duration_ms": 10}',
            authorization=AUTH,
        )
        assert response.status == 400
        assert enabled.bridge.requests == []

    @pytest.mark.parametrize(
        ("bridge_code", "status", "code"),
        [
            ("ROBOT_BUSY", 409, "ROBOT_BUSY"),
            ("STALE_COMMAND", 409, "ROBOT_COMMAND_STALE"),
            ("INVALID_VALUE", 422, "ROBOT_COMMAND_REJECTED"),
            ("ADAPTER_FAILURE", 503, "ROBOT_BRIDGE_UNAVAILABLE"),
            ("SHUTTING_DOWN", 503, "ROBOT_BRIDGE_UNAVAILABLE"),
            ("UNSUPPORTED_VERSION", 502, "ROBOT_PROTOCOL_ERROR"),
            ("INTERNAL_ERROR", 502, "ROBOT_BRIDGE_ERROR"),
        ],
    )
    def test_bridge_errors_are_mapped(
        self, enabled: RobotStack, bridge_code: str, status: int, code: str
    ) -> None:
        enabled.bridge.responder = lambda request: error_response(
            request, bridge_code, {"active_request_id": "x", "nested": {"a": 1}}
        )
        got_status, payload, _ = _command(enabled, FORWARD)
        assert got_status == status
        error = payload["error"]
        assert error["code"] == code
        assert error["details"]["bridge_code"] == bridge_code
        assert "bridge_nested" not in error["details"]

    def test_command_timeout_triggers_safe_stop(self, enabled: RobotStack) -> None:
        def hang_commands(request: dict[str, object]) -> dict[str, object] | None:
            return None if request["type"] == "command" else default_responder(request)

        enabled.bridge.responder = hang_commands
        status, payload, _ = _command(enabled, FORWARD)
        assert status == 504
        assert payload["error"]["code"] == "ROBOT_BRIDGE_TIMEOUT"
        assert payload["error"]["details"]["safe_stop"] == "sent"
        assert len(enabled.bridge.requests_of("stop")) == 1

    def test_unreachable_bridge_returns_503(self, enabled: RobotStack) -> None:
        enabled.bridge.close()
        status, payload, _ = _command(enabled, FORWARD)
        assert status == 503
        assert payload["error"]["code"] == "ROBOT_BRIDGE_UNAVAILABLE"


class TestReadAndStop:
    def test_telemetry_marks_mock_evidence(self, enabled: RobotStack) -> None:
        response = enabled.api.handle("GET", "/api/v1/robot/telemetry", b"")
        assert response.status == 200
        evidence = response.payload["evidence"]
        assert evidence["source"] == "mock"
        assert evidence["physical_outcome_verified"] is False
        assert response.payload["telemetry"]["source"] == "mock"

    def test_status_when_bridge_is_down(self, enabled: RobotStack) -> None:
        enabled.bridge.close()
        response = enabled.api.handle("GET", "/api/v1/robot/status", b"")
        assert response.status == 200
        assert response.payload["reachable"] is False
        assert response.payload["error"]["code"] == "ROBOT_BRIDGE_UNAVAILABLE"

    def test_telemetry_when_bridge_is_down(self, enabled: RobotStack) -> None:
        enabled.bridge.close()
        response = enabled.api.handle("GET", "/api/v1/robot/telemetry", b"")
        assert response.status == 503

    @pytest.mark.parametrize("body", [b"", b"{}", b"  "])
    def test_stop_accepts_empty_bodies(self, enabled: RobotStack, body: bytes) -> None:
        response = enabled.api.handle("POST", "/api/v1/robot/stop", body)
        assert response.status == 200

    @pytest.mark.parametrize("body", [b'{"force": true}', b"[]"])
    def test_stop_rejects_non_empty_bodies(self, enabled: RobotStack, body: bytes) -> None:
        response = enabled.api.handle("POST", "/api/v1/robot/stop", body)
        assert response.status == 422
        assert enabled.bridge.requests_of("stop") == []

    def test_stop_ignores_inference_admission_and_queue(self, enabled: RobotStack) -> None:
        stack = make_stack()
        RobotRoutes(enabled.gateway).register(stack.api)
        stack.admission.release_ambiguous(
            stack.admission.try_acquire(Holder.TASK, "t"),
            "UPSTREAM_TIMEOUT",
        )
        for _ in range(4):
            stack.api.handle(
                "POST",
                "/api/v1/tasks",
                b'{"task_type": "coding", "instructions": "x"}',
            )
        response = stack.api.handle("POST", "/api/v1/robot/stop", b"{}")
        assert response.status == 200

    def test_robot_priority_routes(self, enabled: RobotStack) -> None:
        priority = enabled.api.priority_routes
        assert "/api/v1/robot/stop" in priority
        assert "/api/v1/robot/status" in priority
        assert "/api/v1/robot/commands" not in priority

    def test_shutdown_sends_safe_stop(self, enabled: RobotStack) -> None:
        enabled.gateway.shutdown()
        assert len(enabled.bridge.requests_of("stop")) == 1


class TestConfig:
    def test_token_required_when_enabled(self) -> None:
        env = {**TEST_ENV, "ROBOT_COMMANDS_ENABLED": "true", "ROBOT_API_TOKEN": "short"}
        with pytest.raises(AiCoreError) as info:
            RobotConfig.from_env(env)
        assert info.value.code is ErrorCode.INVALID_CONFIG
        assert "short" not in str(info.value)

    def test_token_not_in_repr(self) -> None:
        config = _config(8765, enabled=True)
        assert TOKEN not in repr(config)

    def test_non_loopback_bridge_rejected(self) -> None:
        with pytest.raises(AiCoreError):
            RobotConfig.from_env({**TEST_ENV, "ROBOT_BRIDGE_HOST": "192.168.1.5"})

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("ROBOT_BRIDGE_PORT", "0"),
            ("ROBOT_BRIDGE_IO_TIMEOUT_S", "0"),
            ("ROBOT_COMMAND_TTL_MS", "10001"),
            ("ROBOT_COMMANDS_ENABLED", "perhaps"),
        ],
    )
    def test_invalid_values(self, name: str, value: str) -> None:
        with pytest.raises(AiCoreError) as info:
            RobotConfig.from_env({**TEST_ENV, name: value})
        assert info.value.details == {"variable": name}
