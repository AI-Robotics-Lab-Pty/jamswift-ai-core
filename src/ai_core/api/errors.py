from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError


class ApiError(AiCoreError):
    pass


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


class InvalidHeaderError(ApiError):
    default_code = ErrorCode.INVALID_HEADER

    def __init__(self, message: str, *, header: str) -> None:
        super().__init__(message, details={"header": header})


class UnsupportedMediaTypeError(ApiError):
    default_code = ErrorCode.UNSUPPORTED_MEDIA_TYPE


class InvalidHostError(ApiError):
    default_code = ErrorCode.INVALID_HOST


class OriginNotAllowedError(ApiError):
    default_code = ErrorCode.ORIGIN_NOT_ALLOWED


class ServerBusyError(ApiError):
    default_code = ErrorCode.SERVER_BUSY
