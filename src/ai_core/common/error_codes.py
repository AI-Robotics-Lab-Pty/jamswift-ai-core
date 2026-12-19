from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from types import MappingProxyType
from typing import Final


class ErrorCategory(StrEnum):
    CONFIGURATION = "CONFIGURATION"
    UPSTREAM = "UPSTREAM"
    MODEL = "MODEL"
    COMPLETION = "COMPLETION"
    CLIENT_REQUEST = "CLIENT_REQUEST"
    SECURITY = "SECURITY"
    CAPACITY = "CAPACITY"
    ROUTER = "ROUTER"
    ROBOT = "ROBOT"
    INTERNAL = "INTERNAL"


class ErrorCode(StrEnum):
    INVALID_CONFIG = "INVALID_CONFIG"

    UPSTREAM_CONNECTION_FAILED = "UPSTREAM_CONNECTION_FAILED"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_HTTP_ERROR = "UPSTREAM_HTTP_ERROR"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    UPSTREAM_RESPONSE_TOO_LARGE = "UPSTREAM_RESPONSE_TOO_LARGE"
    MALFORMED_RESPONSE = "MALFORMED_RESPONSE"

    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    NO_MODEL_AVAILABLE = "NO_MODEL_AVAILABLE"

    EMPTY_RESPONSE = "EMPTY_RESPONSE"
    TRUNCATED_RESPONSE = "TRUNCATED_RESPONSE"
    INCOMPLETE_RESPONSE = "INCOMPLETE_RESPONSE"

    INVALID_JSON = "INVALID_JSON"
    INVALID_REQUEST = "INVALID_REQUEST"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    ROUTE_NOT_FOUND = "ROUTE_NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"
    INVALID_HEADER = "INVALID_HEADER"

    INVALID_HOST = "INVALID_HOST"
    ORIGIN_NOT_ALLOWED = "ORIGIN_NOT_ALLOWED"

    SERVER_BUSY = "SERVER_BUSY"
    SHUTTING_DOWN = "SHUTTING_DOWN"
    QUEUE_FULL = "QUEUE_FULL"

    INFERENCE_BUSY = "INFERENCE_BUSY"
    INFERENCE_RECOVERING = "INFERENCE_RECOVERING"
    MODEL_SWITCH_NOT_ALLOWED = "MODEL_SWITCH_NOT_ALLOWED"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"

    UNAUTHORIZED = "UNAUTHORIZED"
    ROBOT_COMMANDS_DISABLED = "ROBOT_COMMANDS_DISABLED"
    ROBOT_BUSY = "ROBOT_BUSY"
    ROBOT_COMMAND_STALE = "ROBOT_COMMAND_STALE"
    ROBOT_COMMAND_REJECTED = "ROBOT_COMMAND_REJECTED"
    ROBOT_PROTOCOL_ERROR = "ROBOT_PROTOCOL_ERROR"
    ROBOT_BRIDGE_ERROR = "ROBOT_BRIDGE_ERROR"
    ROBOT_BRIDGE_UNAVAILABLE = "ROBOT_BRIDGE_UNAVAILABLE"
    ROBOT_BRIDGE_TIMEOUT = "ROBOT_BRIDGE_TIMEOUT"

    INTERNAL_ERROR = "INTERNAL_ERROR"


@dataclass(frozen=True, slots=True)
class ErrorSpec:
    code: ErrorCode
    category: ErrorCategory
    http_status: HTTPStatus
    message: str
    retryable: bool


def _spec(
    code: ErrorCode,
    category: ErrorCategory,
    http_status: HTTPStatus,
    message: str,
    *,
    retryable: bool = False,
) -> tuple[ErrorCode, ErrorSpec]:
    return code, ErrorSpec(code, category, http_status, message, retryable)


ERROR_CATALOG: Final[Mapping[ErrorCode, ErrorSpec]] = MappingProxyType(
    dict(
        [
            _spec(
                ErrorCode.INVALID_CONFIG,
                ErrorCategory.CONFIGURATION,
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "Invalid inference configuration.",
            ),
            _spec(
                ErrorCode.UPSTREAM_CONNECTION_FAILED,
                ErrorCategory.UPSTREAM,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "Could not connect to the local inference server.",
                retryable=True,
            ),
            _spec(
                ErrorCode.UPSTREAM_TIMEOUT,
                ErrorCategory.UPSTREAM,
                HTTPStatus.GATEWAY_TIMEOUT,
                "The local inference server did not respond in time.",
                retryable=True,
            ),
            _spec(
                ErrorCode.UPSTREAM_HTTP_ERROR,
                ErrorCategory.UPSTREAM,
                HTTPStatus.BAD_GATEWAY,
                "The local inference server returned an HTTP error.",
            ),
            _spec(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                ErrorCategory.UPSTREAM,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "The local inference server is temporarily unavailable (e.g. loading a model).",
                retryable=True,
            ),
            _spec(
                ErrorCode.UPSTREAM_RESPONSE_TOO_LARGE,
                ErrorCategory.UPSTREAM,
                HTTPStatus.BAD_GATEWAY,
                "The local inference server response exceeded the size limit.",
            ),
            _spec(
                ErrorCode.MALFORMED_RESPONSE,
                ErrorCategory.UPSTREAM,
                HTTPStatus.BAD_GATEWAY,
                "The local inference server returned a malformed response.",
            ),
            _spec(
                ErrorCode.MODEL_NOT_FOUND,
                ErrorCategory.MODEL,
                HTTPStatus.NOT_FOUND,
                "The requested model is not available on the inference server.",
            ),
            _spec(
                ErrorCode.NO_MODEL_AVAILABLE,
                ErrorCategory.MODEL,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "No loaded model could be selected; specify a model explicitly.",
            ),
            _spec(
                ErrorCode.EMPTY_RESPONSE,
                ErrorCategory.COMPLETION,
                HTTPStatus.BAD_GATEWAY,
                "The model returned an empty final response.",
            ),
            _spec(
                ErrorCode.TRUNCATED_RESPONSE,
                ErrorCategory.COMPLETION,
                HTTPStatus.BAD_GATEWAY,
                "The model response was truncated by the token limit.",
            ),
            _spec(
                ErrorCode.INCOMPLETE_RESPONSE,
                ErrorCategory.COMPLETION,
                HTTPStatus.BAD_GATEWAY,
                "The model response finished for an unexpected reason.",
            ),
            _spec(
                ErrorCode.INVALID_JSON,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.BAD_REQUEST,
                "The request body is not valid JSON.",
            ),
            _spec(
                ErrorCode.INVALID_REQUEST,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.UNPROCESSABLE_ENTITY,
                "The request failed validation.",
            ),
            _spec(
                ErrorCode.PAYLOAD_TOO_LARGE,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "The request body exceeds the size limit.",
            ),
            _spec(
                ErrorCode.ROUTE_NOT_FOUND,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.NOT_FOUND,
                "The requested route does not exist.",
            ),
            _spec(
                ErrorCode.METHOD_NOT_ALLOWED,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.METHOD_NOT_ALLOWED,
                "The HTTP method is not allowed for this route.",
            ),
            _spec(
                ErrorCode.UNSUPPORTED_MEDIA_TYPE,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                "The request body must be sent as application/json.",
            ),
            _spec(
                ErrorCode.INVALID_HEADER,
                ErrorCategory.CLIENT_REQUEST,
                HTTPStatus.BAD_REQUEST,
                "A request header is missing, duplicated or invalid.",
            ),
            _spec(
                ErrorCode.INVALID_HOST,
                ErrorCategory.SECURITY,
                HTTPStatus.BAD_REQUEST,
                "The Host header must name this loopback server.",
            ),
            _spec(
                ErrorCode.ORIGIN_NOT_ALLOWED,
                ErrorCategory.SECURITY,
                HTTPStatus.FORBIDDEN,
                "Browser cross-origin requests are not allowed.",
            ),
            _spec(
                ErrorCode.SERVER_BUSY,
                ErrorCategory.CAPACITY,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "The server is handling the maximum number of concurrent requests.",
                retryable=True,
            ),
            _spec(
                ErrorCode.SHUTTING_DOWN,
                ErrorCategory.CAPACITY,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "The service is shutting down and accepts no new work.",
            ),
            _spec(
                ErrorCode.QUEUE_FULL,
                ErrorCategory.CAPACITY,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "The task queue is full.",
                retryable=True,
            ),
            _spec(
                ErrorCode.INFERENCE_BUSY,
                ErrorCategory.ROUTER,
                HTTPStatus.CONFLICT,
                "The inference capacity is in use or reserved for queued tasks.",
                retryable=True,
            ),
            _spec(
                ErrorCode.INFERENCE_RECOVERING,
                ErrorCategory.ROUTER,
                HTTPStatus.CONFLICT,
                "Inference is blocked after an ambiguous upstream timeout; "
                "human intervention is required.",
            ),
            _spec(
                ErrorCode.MODEL_SWITCH_NOT_ALLOWED,
                ErrorCategory.ROUTER,
                HTTPStatus.CONFLICT,
                "The requested model is not loaded and model switching is disabled.",
            ),
            _spec(
                ErrorCode.TASK_NOT_FOUND,
                ErrorCategory.ROUTER,
                HTTPStatus.NOT_FOUND,
                "The task does not exist or is no longer retained.",
            ),
            _spec(
                ErrorCode.UNAUTHORIZED,
                ErrorCategory.SECURITY,
                HTTPStatus.UNAUTHORIZED,
                "A valid bearer token is required for this operation.",
            ),
            _spec(
                ErrorCode.ROBOT_COMMANDS_DISABLED,
                ErrorCategory.ROBOT,
                HTTPStatus.FORBIDDEN,
                "Robot motion commands are disabled in the configuration.",
            ),
            _spec(
                ErrorCode.ROBOT_BUSY,
                ErrorCategory.ROBOT,
                HTTPStatus.CONFLICT,
                "A motion command is already active; send stop first.",
            ),
            _spec(
                ErrorCode.ROBOT_COMMAND_STALE,
                ErrorCategory.ROBOT,
                HTTPStatus.CONFLICT,
                "The command expired before it could be dispatched and was not executed.",
            ),
            _spec(
                ErrorCode.ROBOT_COMMAND_REJECTED,
                ErrorCategory.ROBOT,
                HTTPStatus.UNPROCESSABLE_ENTITY,
                "The Robot Bridge rejected the command.",
            ),
            _spec(
                ErrorCode.ROBOT_PROTOCOL_ERROR,
                ErrorCategory.ROBOT,
                HTTPStatus.BAD_GATEWAY,
                "The Robot Bridge exchange violated protocol v0.1.",
            ),
            _spec(
                ErrorCode.ROBOT_BRIDGE_ERROR,
                ErrorCategory.ROBOT,
                HTTPStatus.BAD_GATEWAY,
                "The Robot Bridge reported an internal error.",
            ),
            _spec(
                ErrorCode.ROBOT_BRIDGE_UNAVAILABLE,
                ErrorCategory.ROBOT,
                HTTPStatus.SERVICE_UNAVAILABLE,
                "The Robot Bridge is unreachable or cannot accept the request.",
                retryable=True,
            ),
            _spec(
                ErrorCode.ROBOT_BRIDGE_TIMEOUT,
                ErrorCategory.ROBOT,
                HTTPStatus.GATEWAY_TIMEOUT,
                "The Robot Bridge did not answer in time.",
            ),
            _spec(
                ErrorCode.INTERNAL_ERROR,
                ErrorCategory.INTERNAL,
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "An unexpected internal error occurred.",
            ),
        ]
    )
)


def get_error_spec(code: ErrorCode) -> ErrorSpec:
    return ERROR_CATALOG[code]
