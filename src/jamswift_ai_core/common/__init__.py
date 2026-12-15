"""Shared building blocks: error codes, base exceptions and network helpers."""

from jamswift_ai_core.common.error_codes import (
    ERROR_CATALOG,
    ErrorCategory,
    ErrorCode,
    ErrorSpec,
    get_error_spec,
)
from jamswift_ai_core.common.exceptions import JamSwiftError

__all__ = [
    "ERROR_CATALOG",
    "ErrorCategory",
    "ErrorCode",
    "ErrorSpec",
    "JamSwiftError",
    "get_error_spec",
]
