from typing import Final

from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError


class RobotError(AiCoreError):
    pass


class UnauthorizedError(RobotError):
    default_code = ErrorCode.UNAUTHORIZED


class RobotCommandsDisabledError(RobotError):
    default_code = ErrorCode.ROBOT_COMMANDS_DISABLED


class RobotCommandStaleError(RobotError):
    default_code = ErrorCode.ROBOT_COMMAND_STALE


class RobotProtocolError(RobotError):
    default_code = ErrorCode.ROBOT_PROTOCOL_ERROR


class RobotBridgeUnavailableError(RobotError):
    default_code = ErrorCode.ROBOT_BRIDGE_UNAVAILABLE


class RobotBridgeTimeoutError(RobotError):
    default_code = ErrorCode.ROBOT_BRIDGE_TIMEOUT


BRIDGE_ERROR_MAP: Final = {
    "ROBOT_BUSY": ErrorCode.ROBOT_BUSY,
    "STALE_COMMAND": ErrorCode.ROBOT_COMMAND_STALE,
    "INVALID_MESSAGE": ErrorCode.ROBOT_COMMAND_REJECTED,
    "INVALID_VALUE": ErrorCode.ROBOT_COMMAND_REJECTED,
    "UNKNOWN_ACTION": ErrorCode.ROBOT_COMMAND_REJECTED,
    "DUPLICATE_REQUEST": ErrorCode.ROBOT_COMMAND_REJECTED,
    "ADAPTER_UNAVAILABLE": ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
    "ADAPTER_FAILURE": ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
    "SHUTTING_DOWN": ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
    "SERVER_BUSY": ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
    "STOP_ONLY_CONNECTION": ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
    "INVALID_FRAME_LENGTH": ErrorCode.ROBOT_PROTOCOL_ERROR,
    "FRAME_TOO_LARGE": ErrorCode.ROBOT_PROTOCOL_ERROR,
    "INVALID_ENCODING": ErrorCode.ROBOT_PROTOCOL_ERROR,
    "INVALID_JSON": ErrorCode.ROBOT_PROTOCOL_ERROR,
    "UNSUPPORTED_PROTOCOL": ErrorCode.ROBOT_PROTOCOL_ERROR,
    "UNSUPPORTED_VERSION": ErrorCode.ROBOT_PROTOCOL_ERROR,
    "UNKNOWN_MESSAGE_TYPE": ErrorCode.ROBOT_PROTOCOL_ERROR,
}


def from_bridge_error(code: str, message: str, details: dict[str, object]) -> RobotError:
    mapped = BRIDGE_ERROR_MAP.get(code, ErrorCode.ROBOT_BRIDGE_ERROR)
    safe_details: dict[str, object] = {"bridge_code": code, "bridge_message": message[:300]}
    for key, value in details.items():
        if isinstance(value, str | int | float | bool) or value is None:
            safe_details[f"bridge_{key}"] = value
    return RobotError(code=mapped, details=safe_details)
