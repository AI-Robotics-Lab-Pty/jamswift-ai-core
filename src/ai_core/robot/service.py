import hmac
import logging
import time
from collections.abc import Callable
from typing import Final

from ai_core.robot.client import BridgeClient
from ai_core.robot.commands import (
    MAX_ANGULAR_SPEED_RADPS,
    MAX_DURATION_MS,
    MAX_LINEAR_SPEED_MPS,
    RobotCommand,
)
from ai_core.robot.config import RobotConfig
from ai_core.robot.errors import (
    RobotBridgeTimeoutError,
    RobotCommandsDisabledError,
    RobotError,
    UnauthorizedError,
    from_bridge_error,
)
from ai_core.robot.protocol import BridgeResponse, MessageType

logger = logging.getLogger(__name__)

BEARER_PREFIX: Final = "bearer "
ACCEPTANCE_NOTE: Final = (
    "Accepted means the Robot Bridge validated the command and dispatched it to its adapter. "
    "It does not prove that the robot moved; check telemetry."
)
MOCK_NOTE: Final = "Mock adapter values are computed by the Bridge, not measured in a simulator."


class RobotGateway:
    def __init__(
        self,
        config: RobotConfig,
        client: BridgeClient,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._client = client
        self._monotonic = monotonic

    @property
    def commands_enabled(self) -> bool:
        return self._config.commands_enabled

    def authorize(self, authorization: str | None) -> None:
        if not self._config.commands_enabled:
            raise RobotCommandsDisabledError()
        if authorization is None or not authorization[: len(BEARER_PREFIX)].lower() == (
            BEARER_PREFIX
        ):
            raise UnauthorizedError()
        presented = authorization[len(BEARER_PREFIX) :].strip().encode("utf-8")
        expected = self._config.api_token.encode("utf-8")
        if not hmac.compare_digest(presented, expected):
            raise UnauthorizedError()

    def status(self, correlation_id: str) -> dict[str, object]:
        base: dict[str, object] = {
            "bridge_address": self._config.bridge_address,
            "commands_enabled": self._config.commands_enabled,
            "limits": {
                "max_linear_speed_mps": MAX_LINEAR_SPEED_MPS,
                "max_angular_speed_radps": MAX_ANGULAR_SPEED_RADPS,
                "max_duration_ms": MAX_DURATION_MS,
            },
        }
        try:
            request_id, response = self._client.request(
                MessageType.STATUS, {}, correlation_id=correlation_id
            )
            payload = _require_ok(response)
        except RobotError as error:
            return {**base, "reachable": False, "bridge": None, "error": error.to_dict()}
        return {
            **base,
            "reachable": True,
            "bridge_request_id": request_id,
            "bridge": payload,
            "error": None,
        }

    def telemetry(self, correlation_id: str) -> dict[str, object]:
        request_id, response = self._client.request(
            MessageType.TELEMETRY, {}, correlation_id=correlation_id
        )
        payload = _require_ok(response)
        source = payload.get("source")
        return {
            "bridge_request_id": request_id,
            "evidence": {
                "source": source,
                "simulated": payload.get("simulated"),
                "physical_outcome_verified": False,
                "note": MOCK_NOTE if source == "mock" else None,
            },
            "telemetry": payload,
        }

    def command(
        self, command: RobotCommand, *, correlation_id: str, received_at: float
    ) -> dict[str, object]:
        deadline = received_at + self._config.command_ttl_ms / 1000.0
        try:
            request_id, response = self._client.request(
                MessageType.COMMAND,
                command.to_payload(),
                correlation_id=correlation_id,
                deadline=deadline,
            )
        except RobotBridgeTimeoutError as error:
            safe_stop = self._safe_stop(correlation_id, "command_timeout")
            raise RobotBridgeTimeoutError(
                details={**error.details, "safe_stop": safe_stop}
            ) from error
        payload = _require_ok(response)
        logger.info(
            "robot command accepted bridge_request_id=%s correlation_id=%s action=%s",
            request_id,
            correlation_id,
            command.action,
        )
        return {
            "status": "accepted",
            "bridge_request_id": request_id,
            "command": payload.get("command"),
            "evidence": {"acceptance_only": True, "note": ACCEPTANCE_NOTE},
        }

    def stop(self, correlation_id: str) -> dict[str, object]:
        request_id, response = self._client.stop(correlation_id=correlation_id)
        payload = _require_ok(response)
        logger.info(
            "robot stop confirmed bridge_request_id=%s correlation_id=%s stopped=%s",
            request_id,
            correlation_id,
            payload.get("stopped"),
        )
        return {"status": "stopped", "bridge_request_id": request_id, "bridge": payload}

    def shutdown(self) -> None:
        if self._config.commands_enabled:
            self._safe_stop("shutdown", "shutdown")
        self._client.close()

    def _safe_stop(self, correlation_id: str, reason: str) -> str:
        try:
            self._client.stop(correlation_id=correlation_id)
        except RobotError as error:
            logger.warning("robot safe stop failed reason=%s code=%s", reason, error.code)
            return "failed"
        logger.info("robot safe stop sent reason=%s", reason)
        return "sent"


def _require_ok(response: BridgeResponse) -> dict[str, object]:
    if response.ok and response.payload is not None:
        return response.payload
    error = response.error
    if error is None:
        raise from_bridge_error("INTERNAL_ERROR", "Response without payload or error.", {})
    raise from_bridge_error(error.code, error.message, error.details)
