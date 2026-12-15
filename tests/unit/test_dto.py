import pytest

from helpers import chat_payload, models_payload
from jamswift_ai_core.api.dto import (
    MAX_MESSAGES,
    ChatRequestDTO,
    ChatResponseDTO,
    ErrorResponseDTO,
    ModelListDTO,
)
from jamswift_ai_core.api.errors import RequestValidationError
from jamswift_ai_core.common import ErrorCode
from jamswift_ai_core.inference import MessageRole, ModelNotFoundError
from jamswift_ai_core.inference.parsing import parse_chat_completion, parse_models


class TestChatRequestDTO:
    def test_messages_form(self) -> None:
        dto = ChatRequestDTO.from_payload(
            {
                "messages": [
                    {"role": "system", "content": "Be brief."},
                    {"role": "user", "content": "Hi"},
                ],
                "model": "m",
                "max_tokens": 64,
                "temperature": 0,
                "require_complete": False,
            }
        )
        assert [(m.role, m.content) for m in dto.messages] == [
            (MessageRole.SYSTEM, "Be brief."),
            (MessageRole.USER, "Hi"),
        ]
        assert (dto.model, dto.max_tokens, dto.temperature, dto.require_complete) == (
            "m",
            64,
            0.0,
            False,
        )
        assert [m.to_payload() for m in dto.to_messages()][1] == {"role": "user", "content": "Hi"}

    def test_prompt_form_with_system(self) -> None:
        dto = ChatRequestDTO.from_payload({"prompt": "Hi", "system": "Be brief."})
        assert [m.role for m in dto.messages] == [MessageRole.SYSTEM, MessageRole.USER]
        assert dto.require_complete is True
        assert dto.model is None

    @pytest.mark.parametrize(
        ("payload", "field"),
        [
            ([], None),
            ({}, "messages"),
            ({"prompt": "a", "messages": [{"role": "user", "content": "b"}]}, "messages"),
            ({"prompt": ""}, "prompt"),
            ({"prompt": 5}, "prompt"),
            ({"prompt": "a", "extra": 1}, "extra"),
            ({"messages": []}, "messages"),
            ({"messages": "hi"}, "messages"),
            ({"messages": ["hi"]}, "messages[0]"),
            ({"messages": [{"role": "tool", "content": "x"}]}, "messages[0].role"),
            ({"messages": [{"role": "user", "content": " "}]}, "messages[0].content"),
            ({"messages": [{"role": "user", "content": "x", "name": "n"}]}, "messages[0].name"),
            ({"messages": [{"role": "user", "content": "x"}], "system": "s"}, "system"),
            ({"prompt": "a", "model": ""}, "model"),
            ({"prompt": "a", "max_tokens": 0}, "max_tokens"),
            ({"prompt": "a", "max_tokens": "10"}, "max_tokens"),
            ({"prompt": "a", "max_tokens": True}, "max_tokens"),
            ({"prompt": "a", "temperature": 3}, "temperature"),
            ({"prompt": "a", "require_complete": "yes"}, "require_complete"),
        ],
    )
    def test_validation_errors(self, payload: object, field: str | None) -> None:
        with pytest.raises(RequestValidationError) as info:
            ChatRequestDTO.from_payload(payload)
        assert info.value.code is ErrorCode.INVALID_REQUEST
        assert info.value.field == field

    def test_too_many_messages(self) -> None:
        messages = [{"role": "user", "content": "x"}] * (MAX_MESSAGES + 1)
        with pytest.raises(RequestValidationError):
            ChatRequestDTO.from_payload({"messages": messages})


def test_model_list_dto() -> None:
    data = ModelListDTO.from_domain(parse_models(models_payload())).to_dict()
    assert data["count"] == 2
    first = data["models"][0]  # type: ignore[index]
    assert first == {
        "id": "gpt-oss-20b-MXFP4",
        "status": "loaded",
        "loaded": True,
        "owned_by": "llamacpp",
        "context_size": 16384,
    }


def test_model_list_dto_does_not_leak_server_args() -> None:
    data = ModelListDTO.from_domain(parse_models(models_payload())).to_dict()
    assert "args" not in str(data)


def test_chat_response_dto() -> None:
    result = parse_chat_completion(
        chat_payload("Hi", reasoning="r"), requested_model="m", latency_ms=12.34567
    )
    data = ChatResponseDTO.from_domain(result).to_dict()
    assert data["content"] == "Hi"
    assert data["reasoning"] == "r"
    assert data["status"] == "complete"
    assert data["complete"] is True
    assert data["latency_ms"] == 12.346
    assert data["usage"]["cached_tokens"] == 65  # type: ignore[index]
    assert data["timings"]["predicted_tokens"] == 12  # type: ignore[index]


def test_error_response_dto() -> None:
    data = ErrorResponseDTO.from_error(ModelNotFoundError("x")).to_dict()
    assert data == {
        "error": {
            "code": "MODEL_NOT_FOUND",
            "message": "Model 'x' is not available.",
            "details": {"model": "x"},
        }
    }
