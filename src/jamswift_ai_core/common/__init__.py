"""Shared building blocks: error codes, base exceptions, ``.env`` support and network helpers."""

from jamswift_ai_core.common.dotenv import (
    EnvFileError,
    load_required_env,
    missing_variables,
    parse_dotenv,
    read_dotenv,
)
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
    "EnvFileError",
    "ErrorCategory",
    "ErrorCode",
    "ErrorSpec",
    "JamSwiftError",
    "get_error_spec",
    "load_required_env",
    "missing_variables",
    "parse_dotenv",
    "read_dotenv",
]
