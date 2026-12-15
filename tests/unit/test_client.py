import pytest

from helpers import (
    MODEL_LOADED,
    MODEL_UNLOADED,
    FakeClock,
    FakeTransport,
    chat_payload,
    models_payload,
)
from jamswift_ai_core.common import ErrorCode
from jamswift_ai_core.inference import (
    ChatMessage,
    CompletionStatus,
    IncompleteResponseError,
    InferenceConfig,
    InferenceConfigError,
    InferenceConnectionError,
    InferenceHTTPError,
    InferenceTimeoutError,
    LocalInferenceClient,
    MalformedResponseError,
    ModelNotFoundError,
    NoModelAvailableError,
)

BASE = "http://127.0.0.1:8080/v1"
MESSAGES = [ChatMessage.system("Be brief."), ChatMessage.user("Say hi.")]


def _client(transport: FakeTransport, **config: object) -> LocalInferenceClient:
    return LocalInferenceClient(
        InferenceConfig(**config),  # type: ignore[arg-type]
        transport=transport,
        clock=FakeClock(step=0.25),
    )


class TestListModels:
    def test_lists_models(self, client: LocalInferenceClient, transport: FakeTransport) -> None:
        transport.add_json(models_payload())
        models = client.list_models()
        assert [m.id for m in models] == [MODEL_LOADED, MODEL_UNLOADED]
        request = transport.requests[0]
        assert (request.method, request.url, request.body) == ("GET", f"{BASE}/models", None)
        assert request.headers["Accept"] == "application/json"

    def test_uses_configured_timeout(self, transport: FakeTransport) -> None:
        transport.add_json(models_payload())
        _client(transport, timeout_s=7.5).list_models()
        assert transport.requests[0].timeout == 7.5

    @pytest.mark.parametrize(
        ("error", "code"),
        [
            (InferenceConnectionError(), ErrorCode.UPSTREAM_CONNECTION_FAILED),
            (InferenceTimeoutError(), ErrorCode.UPSTREAM_TIMEOUT),
        ],
    )
    def test_transport_errors_propagate(
        self,
        client: LocalInferenceClient,
        transport: FakeTransport,
        error: Exception,
        code: ErrorCode,
    ) -> None:
        transport.add_error(error)
        with pytest.raises(type(error)) as info:
            client.list_models()
        assert info.value.code is code

    def test_http_error(self, client: LocalInferenceClient, transport: FakeTransport) -> None:
        transport.add_json({"error": {"code": 500, "message": "internal"}}, status=500)
        with pytest.raises(InferenceHTTPError) as info:
            client.list_models()
        assert info.value.status_code == 500
        assert info.value.upstream_message == "internal"
        assert info.value.code is ErrorCode.UPSTREAM_HTTP_ERROR

    def test_unavailable(self, client: LocalInferenceClient, transport: FakeTransport) -> None:
        transport.add_json({"error": {"code": 503, "message": "Loading model"}}, status=503)
        with pytest.raises(InferenceHTTPError) as info:
            client.list_models()
        assert info.value.code is ErrorCode.UPSTREAM_UNAVAILABLE

    def test_invalid_json(self, client: LocalInferenceClient, transport: FakeTransport) -> None:
        transport.add_raw(b"not json")
        with pytest.raises(MalformedResponseError):
            client.list_models()


class TestResolveModel:
    def test_selects_loaded_model(
        self, client: LocalInferenceClient, transport: FakeTransport
    ) -> None:
        transport.add_json(models_payload((MODEL_UNLOADED, "unloaded"), (MODEL_LOADED, "loaded")))
        assert client.resolve_model() == MODEL_LOADED

    def test_single_model_without_status(
        self, client: LocalInferenceClient, transport: FakeTransport
    ) -> None:
        transport.add_json(models_payload(("only", None)))
        assert client.resolve_model() == "only"

    def test_no_loaded_model(self, client: LocalInferenceClient, transport: FakeTransport) -> None:
        transport.add_json(models_payload(("a", "unloaded"), ("b", "unloaded")))
        with pytest.raises(NoModelAvailableError) as info:
            client.resolve_model()
        assert info.value.details["available_models"] == ["a", "b"]

    def test_explicit_model_is_validated(
        self, client: LocalInferenceClient, transport: FakeTransport
    ) -> None:
        transport.add_json(models_payload())
        assert client.resolve_model(MODEL_UNLOADED) == MODEL_UNLOADED

    def test_explicit_unknown_model(
        self, client: LocalInferenceClient, transport: FakeTransport
    ) -> None:
        transport.add_json(models_payload())
        with pytest.raises(ModelNotFoundError) as info:
            client.resolve_model("nope")
        assert info.value.code is ErrorCode.MODEL_NOT_FOUND
        assert info.value.details["available_models"] == [MODEL_LOADED, MODEL_UNLOADED]

    def test_configured_model_without_validation(self, transport: FakeTransport) -> None:
        client = _client(transport, model="configured", validate_model=False)
        assert client.resolve_model() == "configured"
        assert transport.requests == []

    def test_explicit_blank_model(self, client: LocalInferenceClient) -> None:
        with pytest.raises(InferenceConfigError):
            client.resolve_model(" ")


class TestChat:
    def test_complete_chat(self, client: LocalInferenceClient, transport: FakeTransport) -> None:
        transport.add_json(models_payload()).add_json(chat_payload("Hello!", reasoning="r"))
        result = client.chat(MESSAGES)

        assert result.content == "Hello!"
        assert result.reasoning == "r"
        assert result.status is CompletionStatus.COMPLETE
        # FakeClock advances 0.25 s per call; latency covers only the chat request.
        assert result.latency_ms == pytest.approx(250.0)

        request = transport.requests[1]
        assert (request.method, request.url) == ("POST", f"{BASE}/chat/completions")
        assert request.headers["Content-Type"] == "application/json"
        assert request.json() == {
            "model": MODEL_LOADED,
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "Say hi."},
            ],
            "max_tokens": 1024,
            "stream": False,
        }

    def test_overrides_are_sent(self, transport: FakeTransport) -> None:
        transport.add_json(chat_payload("ok"))
        client = _client(transport, model="m", validate_model=False, temperature=0.5)
        client.chat(MESSAGES, max_tokens=64, temperature=0.1)
        body = transport.requests[0].json()
        assert body["model"] == "m"  # type: ignore[index]
        assert body["max_tokens"] == 64  # type: ignore[index]
        assert body["temperature"] == 0.1  # type: ignore[index]

    def test_config_temperature_is_default(self, transport: FakeTransport) -> None:
        transport.add_json(chat_payload("ok"))
        _client(transport, model="m", validate_model=False, temperature=0.3).chat(MESSAGES)
        assert transport.requests[0].json()["temperature"] == 0.3  # type: ignore[index]

    @pytest.mark.parametrize(
        ("payload", "code"),
        [
            (chat_payload("", reasoning="r", finish_reason="length"), ErrorCode.TRUNCATED_RESPONSE),
            (chat_payload("partial", finish_reason="length"), ErrorCode.TRUNCATED_RESPONSE),
            (chat_payload("", reasoning="r"), ErrorCode.EMPTY_RESPONSE),
            (chat_payload("x", finish_reason=None), ErrorCode.INCOMPLETE_RESPONSE),
        ],
    )
    def test_incomplete_responses_raise(
        self, transport: FakeTransport, payload: dict[str, object], code: ErrorCode
    ) -> None:
        transport.add_json(payload)
        client = _client(transport, model="m", validate_model=False)
        with pytest.raises(IncompleteResponseError) as info:
            client.chat(MESSAGES)
        assert info.value.code is code
        expected = payload["choices"][0]["message"]["content"]  # type: ignore[index]
        assert info.value.result.content == expected

    def test_incomplete_allowed_when_not_required(self, transport: FakeTransport) -> None:
        transport.add_json(chat_payload("partial", finish_reason="length"))
        client = _client(transport, model="m", validate_model=False)
        result = client.chat(MESSAGES, require_complete=False)
        assert result.status is CompletionStatus.TRUNCATED
        assert not result.is_complete

    def test_upstream_model_not_found_is_mapped(self, transport: FakeTransport) -> None:
        transport.add_json(
            {"error": {"code": 400, "message": "model 'ghost' not found"}}, status=400
        )
        client = _client(transport, validate_model=False)
        with pytest.raises(ModelNotFoundError) as info:
            client.chat(MESSAGES, model="ghost")
        assert info.value.model == "ghost"

    def test_other_400_is_http_error(self, transport: FakeTransport) -> None:
        transport.add_json({"error": {"code": 400, "message": "bad request"}}, status=400)
        client = _client(transport, model="m", validate_model=False)
        with pytest.raises(InferenceHTTPError):
            client.chat(MESSAGES)

    def test_malformed_chat_response(self, transport: FakeTransport) -> None:
        transport.add_json({"choices": []})
        client = _client(transport, model="m", validate_model=False)
        with pytest.raises(MalformedResponseError):
            client.chat(MESSAGES)

    def test_timeout_during_chat(self, transport: FakeTransport) -> None:
        transport.add_error(InferenceTimeoutError())
        client = _client(transport, model="m", validate_model=False)
        with pytest.raises(InferenceTimeoutError):
            client.chat(MESSAGES)
        assert len(transport.requests) == 1  # no automatic retry

    @pytest.mark.parametrize(
        "kwargs",
        [{"max_tokens": 0}, {"max_tokens": 10**6}, {"temperature": 9.0}],
    )
    def test_invalid_arguments_fail_before_any_request(
        self, client: LocalInferenceClient, transport: FakeTransport, kwargs: dict[str, object]
    ) -> None:
        with pytest.raises(InferenceConfigError):
            client.chat(MESSAGES, **kwargs)  # type: ignore[arg-type]
        assert transport.requests == []

    def test_empty_messages(self, client: LocalInferenceClient) -> None:
        with pytest.raises(InferenceConfigError):
            client.chat([])
