from http import HTTPStatus

import pytest

from jamswift_ai_core.common import ERROR_CATALOG, ErrorCode, JamSwiftError, get_error_spec
from jamswift_ai_core.inference.errors import InferenceHTTPError, ModelNotFoundError


def test_every_error_code_has_a_catalog_entry() -> None:
    assert set(ERROR_CATALOG) == set(ErrorCode)


@pytest.mark.parametrize("code", list(ErrorCode))
def test_catalog_entries_are_consistent(code: ErrorCode) -> None:
    spec = get_error_spec(code)
    assert spec.code is code
    assert code.value == code.name
    assert spec.message
    assert HTTPStatus.BAD_REQUEST <= spec.http_status < 600


def test_catalog_is_read_only() -> None:
    with pytest.raises(TypeError):
        ERROR_CATALOG[ErrorCode.INTERNAL_ERROR] = None  # type: ignore[index]


def test_base_error_uses_catalog_defaults() -> None:
    error = JamSwiftError()
    assert error.code is ErrorCode.INTERNAL_ERROR
    assert error.message == get_error_spec(ErrorCode.INTERNAL_ERROR).message
    assert error.http_status == HTTPStatus.INTERNAL_SERVER_ERROR
    assert str(error).startswith("[INTERNAL_ERROR]")


def test_error_serializes_code_message_and_details() -> None:
    error = ModelNotFoundError("missing", ["a", "b"])
    assert error.to_dict() == {
        "code": "MODEL_NOT_FOUND",
        "message": "Model 'missing' is not available.",
        "details": {"model": "missing", "available_models": ["a", "b"]},
    }


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (500, ErrorCode.UPSTREAM_HTTP_ERROR, False),
        (400, ErrorCode.UPSTREAM_HTTP_ERROR, False),
        (503, ErrorCode.UPSTREAM_UNAVAILABLE, True),
    ],
)
def test_http_error_code_depends_on_status(status: int, code: ErrorCode, retryable: bool) -> None:
    error = InferenceHTTPError(status, "boom")
    assert error.code is code
    assert error.retryable is retryable
    assert error.details["status_code"] == status
