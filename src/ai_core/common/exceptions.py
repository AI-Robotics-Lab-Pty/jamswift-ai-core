from collections.abc import Mapping
from http import HTTPStatus
from typing import ClassVar

from ai_core.common.error_codes import ErrorCode, ErrorSpec, get_error_spec


class AiCoreError(Exception):
    default_code: ClassVar[ErrorCode] = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        message: str | None = None,
        *,
        code: ErrorCode | None = None,
        details: Mapping[str, object] | None = None,
    ) -> None:
        self.code: ErrorCode = code if code is not None else self.default_code
        self.spec: ErrorSpec = get_error_spec(self.code)
        self.message: str = message if message else self.spec.message
        self.details: dict[str, object] = dict(details) if details else {}
        super().__init__(self.message)

    @property
    def http_status(self) -> HTTPStatus:
        return self.spec.http_status

    @property
    def retryable(self) -> bool:
        return self.spec.retryable

    def to_dict(self) -> dict[str, object]:
        return {"code": str(self.code), "message": self.message, "details": dict(self.details)}

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"
