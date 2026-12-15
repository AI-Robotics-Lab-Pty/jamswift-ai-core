"""Typed errors raised by the inference client.

Each class maps to one :class:`ErrorCode`; see
:mod:`jamswift_ai_core.common.error_codes` for the full catalog.
"""

from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import TYPE_CHECKING

from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.common.exceptions import JamSwiftError

if TYPE_CHECKING:
    from jamswift_ai_core.inference.models import ChatResult


class InferenceError(JamSwiftError):
    """Base class for inference client errors."""


class InferenceConfigError(InferenceError):
    default_code = ErrorCode.INVALID_CONFIG


class InferenceConnectionError(InferenceError):
    default_code = ErrorCode.UPSTREAM_CONNECTION_FAILED


class InferenceTimeoutError(InferenceError):
    default_code = ErrorCode.UPSTREAM_TIMEOUT


class InferenceHTTPError(InferenceError):
    """Non-2xx response from the server.

    ``503`` maps to ``UPSTREAM_UNAVAILABLE`` (llama.cpp uses it while loading a
    model); every other status maps to ``UPSTREAM_HTTP_ERROR``.
    """

    default_code = ErrorCode.UPSTREAM_HTTP_ERROR

    def __init__(
        self,
        status_code: int,
        upstream_message: str,
        *,
        details: Mapping[str, object] | None = None,
    ) -> None:
        self.status_code = status_code
        self.upstream_message = upstream_message
        code = (
            ErrorCode.UPSTREAM_UNAVAILABLE
            if status_code == HTTPStatus.SERVICE_UNAVAILABLE
            else ErrorCode.UPSTREAM_HTTP_ERROR
        )
        merged: dict[str, object] = {
            "status_code": status_code,
            "upstream_message": upstream_message,
        }
        merged.update(details or {})
        super().__init__(
            f"Inference server returned HTTP {status_code}: {upstream_message}",
            code=code,
            details=merged,
        )


class MalformedResponseError(InferenceError):
    default_code = ErrorCode.MALFORMED_RESPONSE


class ResponseTooLargeError(InferenceError):
    default_code = ErrorCode.UPSTREAM_RESPONSE_TOO_LARGE


class ModelNotFoundError(InferenceError):
    default_code = ErrorCode.MODEL_NOT_FOUND

    def __init__(self, model: str, available: Sequence[str] | None = None) -> None:
        self.model = model
        details: dict[str, object] = {"model": model}
        if available is not None:
            details["available_models"] = list(available)
        super().__init__(f"Model '{model}' is not available.", details=details)


class NoModelAvailableError(InferenceError):
    default_code = ErrorCode.NO_MODEL_AVAILABLE


class IncompleteResponseError(InferenceError):
    """The completion is empty, truncated or ended unexpectedly.

    The partial :class:`ChatResult` is kept in :attr:`result` for inspection; it must
    not be treated as valid output.
    """

    default_code = ErrorCode.INCOMPLETE_RESPONSE

    def __init__(self, result: "ChatResult", code: ErrorCode) -> None:
        self.result = result
        super().__init__(
            code=code,
            details={
                "model": result.model,
                "status": str(result.status),
                "finish_reason": result.finish_reason,
                "completion_tokens": result.usage.completion_tokens,
                "has_reasoning": result.reasoning is not None,
            },
        )
