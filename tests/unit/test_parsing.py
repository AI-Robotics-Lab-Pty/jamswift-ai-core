import pytest

from helpers import MODEL_LOADED, MODEL_UNLOADED, chat_payload, models_payload
from jamswift_ai_core.common import ErrorCode
from jamswift_ai_core.inference import ChatResult, CompletionStatus, MalformedResponseError
from jamswift_ai_core.inference.parsing import (
    classify_completion,
    decode_json,
    extract_upstream_error,
    parse_chat_completion,
    parse_models,
    split_reasoning,
)


def _parse(payload: object) -> ChatResult:
    return parse_chat_completion(payload, requested_model="fallback", latency_ms=12.5)


class TestModels:
    def test_router_mode_statuses(self) -> None:
        models = parse_models(models_payload())
        assert [(m.id, m.status, m.is_loaded) for m in models] == [
            (MODEL_LOADED, "loaded", True),
            (MODEL_UNLOADED, "unloaded", False),
        ]
        assert models[0].context_size == 16384
        assert models[1].context_size is None
        assert models[0].owned_by == "llamacpp"

    def test_single_model_mode_without_status(self) -> None:
        (model,) = parse_models({"data": [{"id": "only"}]})
        assert model.status is None
        assert not model.is_loaded

    def test_plain_string_status(self) -> None:
        (model,) = parse_models({"data": [{"id": "m", "status": "loaded"}]})
        assert model.is_loaded

    @pytest.mark.parametrize(
        "payload",
        [[], {}, {"data": {}}, {"data": ["x"]}, {"data": [{"id": ""}]}, {"data": [{"id": 3}]}],
    )
    def test_malformed(self, payload: object) -> None:
        with pytest.raises(MalformedResponseError):
            parse_models(payload)


class TestChatCompletion:
    def test_complete_response_with_metrics(self) -> None:
        result = _parse(chat_payload("Hi!"))
        assert result.content == "Hi!"
        assert result.reasoning is None
        assert result.status is CompletionStatus.COMPLETE
        assert result.is_complete
        assert result.model == MODEL_LOADED
        assert result.latency_ms == 12.5
        assert result.response_id == "chatcmpl-test"
        assert result.usage.prompt_tokens == 74
        assert result.usage.completion_tokens == 12
        assert result.usage.total_tokens == 86
        assert result.usage.cached_tokens == 65
        assert result.timings.prompt_tokens == 9
        assert result.timings.predicted_tokens == 12
        assert result.timings.predicted_per_second == pytest.approx(166.2)
        assert result.timings.cache_tokens == 65

    def test_reasoning_content_is_separated(self) -> None:
        result = _parse(chat_payload("Final.", reasoning="Thinking..."))
        assert result.content == "Final."
        assert result.reasoning == "Thinking..."

    def test_truncated_with_only_reasoning(self) -> None:
        # Shape observed on the live server: budget spent entirely on reasoning.
        result = _parse(chat_payload("", reasoning="The user says...", finish_reason="length"))
        assert result.status is CompletionStatus.TRUNCATED
        assert result.content == ""
        assert result.reasoning == "The user says..."

    @pytest.mark.parametrize("content", ["", "   \n", None])
    def test_empty_final_output(self, content: str | None) -> None:
        assert _parse(chat_payload(content)).status is CompletionStatus.EMPTY

    def test_unexpected_finish_reason(self) -> None:
        result = _parse(chat_payload("partial", finish_reason="content_filter"))
        assert result.status is CompletionStatus.INCOMPLETE

    def test_missing_metrics_are_none(self) -> None:
        result = _parse(chat_payload("ok", with_metrics=False))
        assert result.usage.prompt_tokens is None
        assert result.usage.cached_tokens is None
        assert result.timings.predicted_ms is None

    def test_mistyped_metrics_are_ignored(self) -> None:
        payload = chat_payload("ok")
        payload["usage"] = {"prompt_tokens": "74", "completion_tokens": True}
        payload["timings"] = "bad"
        result = _parse(payload)
        assert result.usage.prompt_tokens is None
        assert result.usage.completion_tokens is None
        assert result.timings.prompt_ms is None

    def test_missing_model_falls_back_to_requested(self) -> None:
        payload = chat_payload("ok")
        del payload["model"]
        assert _parse(payload).model == "fallback"

    def test_inline_think_tags_are_separated(self) -> None:
        result = _parse(chat_payload("<think>plan</think>\nAnswer", reasoning=None))
        assert result.content == "Answer"
        assert result.reasoning == "plan"

    @pytest.mark.parametrize(
        "payload",
        [
            None,
            [],
            {},
            {"choices": []},
            {"choices": ["x"]},
            {"choices": [{"message": "x"}]},
            {"choices": [{"message": {"content": 5}}]},
            {"choices": [{"message": {"content": "a", "reasoning_content": 1}}]},
            {"choices": [{"message": {"content": "a"}, "finish_reason": 1}]},
        ],
    )
    def test_malformed_structure(self, payload: object) -> None:
        with pytest.raises(MalformedResponseError) as info:
            _parse(payload)
        assert info.value.code is ErrorCode.MALFORMED_RESPONSE


class TestSplitReasoning:
    def test_no_tags_returns_content_unchanged(self) -> None:
        assert split_reasoning("  keep  ") == ("  keep  ", None)

    def test_multiple_blocks(self) -> None:
        assert split_reasoning("<think>a</think>X<think>b</think>Y") == ("XY", "a\n\nb")

    def test_unterminated_block_is_reasoning(self) -> None:
        assert split_reasoning("<think>still thinking") == ("", "still thinking")

    def test_empty_block(self) -> None:
        assert split_reasoning("<think></think>Done") == ("Done", None)


@pytest.mark.parametrize(
    ("content", "finish_reason", "expected"),
    [
        ("ok", "stop", CompletionStatus.COMPLETE),
        ("ok", "length", CompletionStatus.TRUNCATED),
        ("", "length", CompletionStatus.TRUNCATED),
        ("", "stop", CompletionStatus.EMPTY),
        ("ok", None, CompletionStatus.INCOMPLETE),
    ],
)
def test_classify_completion(
    content: str, finish_reason: str | None, expected: CompletionStatus
) -> None:
    assert classify_completion(content, finish_reason) is expected


class TestDecodeAndErrors:
    def test_decode_json_rejects_invalid_body(self) -> None:
        with pytest.raises(MalformedResponseError) as info:
            decode_json(b"<html>", context="GET /models")
        assert info.value.details["body_preview"] == "<html>"

    def test_decode_json_rejects_invalid_utf8(self) -> None:
        with pytest.raises(MalformedResponseError):
            decode_json(b"\xff\xfe", context="x")

    def test_extract_openai_style_error(self) -> None:
        body = b'{"error":{"code":400,"message":"model \'nope\' not found"}}'
        assert extract_upstream_error(body) == "model 'nope' not found"

    def test_extract_string_error(self) -> None:
        assert extract_upstream_error(b'{"error":"bad"}') == "bad"

    def test_extract_plain_text_is_truncated(self) -> None:
        message = extract_upstream_error(b"x" * 1000)
        assert len(message) == 300
        assert message.endswith("...")

    def test_extract_empty_body(self) -> None:
        assert extract_upstream_error(b"") == "<empty body>"
