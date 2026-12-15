"""Centralized error constants.

Every error raised by this package carries an :class:`ErrorCode`. The code values are
stable, machine-readable identifiers and part of the public API: callers, the local
HTTP API and future components (task router, MCP adapter) must branch on the code,
never on the human-readable message.

:data:`ERROR_CATALOG` is the single source of truth for each code's category, HTTP
status (used by the local API), default message and retry hint.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from types import MappingProxyType
from typing import Final


class ErrorCategory(StrEnum):
    """Broad grouping of error codes."""

    CONFIGURATION = "CONFIGURATION"
    UPSTREAM = "UPSTREAM"
    MODEL = "MODEL"
    COMPLETION = "COMPLETION"
    CLIENT_REQUEST = "CLIENT_REQUEST"
    INTERNAL = "INTERNAL"


class ErrorCode(StrEnum):
    """Stable error identifiers. Never rename or reuse a value."""

    # Configuration
    INVALID_CONFIG = "INVALID_CONFIG"

    # Upstream llama.cpp server
    UPSTREAM_CONNECTION_FAILED = "UPSTREAM_CONNECTION_FAILED"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_HTTP_ERROR = "UPSTREAM_HTTP_ERROR"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    UPSTREAM_RESPONSE_TOO_LARGE = "UPSTREAM_RESPONSE_TOO_LARGE"
    MALFORMED_RESPONSE = "MALFORMED_RESPONSE"

    # Model selection
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    NO_MODEL_AVAILABLE = "NO_MODEL_AVAILABLE"

    # Completion quality
    EMPTY_RESPONSE = "EMPTY_RESPONSE"
    TRUNCATED_RESPONSE = "TRUNCATED_RESPONSE"
    INCOMPLETE_RESPONSE = "INCOMPLETE_RESPONSE"

    # Local API requests
    INVALID_JSON = "INVALID_JSON"
    INVALID_REQUEST = "INVALID_REQUEST"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    ROUTE_NOT_FOUND = "ROUTE_NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"

    # Internal
    INTERNAL_ERROR = "INTERNAL_ERROR"


@dataclass(frozen=True, slots=True)
class ErrorSpec:
    """Static metadata describing one error code.

    Attributes:
        code: The error code this spec describes.
        category: Broad grouping of the error.
        http_status: Status returned by the local HTTP API for this error.
        message: Default human-readable message.
        retryable: Hint that a *bounded* retry may succeed. Callers decide; this
            package never retries automatically.
    """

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
                ErrorCode.INTERNAL_ERROR,
                ErrorCategory.INTERNAL,
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "An unexpected internal error occurred.",
            ),
        ]
    )
)


def get_error_spec(code: ErrorCode) -> ErrorSpec:
    """Return the catalog entry for ``code``."""
    return ERROR_CATALOG[code]
