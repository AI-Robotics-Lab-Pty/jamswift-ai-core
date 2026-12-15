"""Errors raised while handling local API requests."""

from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.common.exceptions import JamSwiftError


class ApiError(JamSwiftError):
    """Base class for local API request errors."""


class InvalidJsonError(ApiError):
    default_code = ErrorCode.INVALID_JSON


class RequestValidationError(ApiError):
    default_code = ErrorCode.INVALID_REQUEST

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message, details={"field": field} if field else None)
        self.field = field


class PayloadTooLargeError(ApiError):
    default_code = ErrorCode.PAYLOAD_TOO_LARGE


class RouteNotFoundError(ApiError):
    default_code = ErrorCode.ROUTE_NOT_FOUND


class MethodNotAllowedError(ApiError):
    default_code = ErrorCode.METHOD_NOT_ALLOWED
