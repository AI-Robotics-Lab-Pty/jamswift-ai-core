import json

import pytest

from helpers import MODEL_LOADED, FakeTransport, chat_payload, models_payload
from jamswift_ai_core.api import ApiResponse, InferenceApi
from jamswift_ai_core.inference import InferenceConnectionError, LocalInferenceClient


@pytest.fixture
def api(client: LocalInferenceClient) -> InferenceApi:
    return InferenceApi(client)


def _body(payload: object) -> bytes:
    return json.dumps(payload).encode("utf-8")


def _error(response: ApiResponse) -> dict[str, object]:
    return response.payload["error"]  # type: ignore[return-value]


class TestHealth:
    def test_ok(self, api: InferenceApi, transport: FakeTransport) -> None:
        transport.add_json(models_payload())
        response = api.handle("GET", "/health", b"")
        assert response.status == 200
        assert response.payload["status"] == "ok"
        assert response.payload["upstream"] == {
            "base_url": "http://127.0.0.1:8080/v1",
            "reachable": True,
            "loaded_models": [MODEL_LOADED],
        }

    def test_degraded_when_upstream_down(self, api: InferenceApi, transport: FakeTransport) -> None:
        transport.add_error(InferenceConnectionError())
        response = api.handle("GET", "/health", b"")
        assert response.status == 200
        assert response.payload["status"] == "degraded"
        upstream = response.payload["upstream"]
        assert upstream["reachable"] is False  # type: ignore[index]
        assert upstream["error"]["code"] == "UPSTREAM_CONNECTION_FAILED"  # type: ignore[index]


def test_models(api: InferenceApi, transport: FakeTransport) -> None:
    transport.add_json(models_payload())
    response = api.handle("GET", "/api/v1/models/", b"")
    assert response.status == 200
    assert response.payload["count"] == 2


class TestChat:
    def test_prompt(self, api: InferenceApi, transport: FakeTransport) -> None:
        transport.add_json(models_payload()).add_json(chat_payload("Hello!", reasoning="r"))
        response = api.handle("POST", "/api/v1/chat", _body({"prompt": "Hi", "max_tokens": 32}))
        assert response.status == 200
        assert response.payload["content"] == "Hello!"
        assert response.payload["reasoning"] == "r"
        assert transport.requests[1].json()["max_tokens"] == 32  # type: ignore[index]

    def test_truncated_returns_502_with_partial_result(
        self, api: InferenceApi, transport: FakeTransport
    ) -> None:
        transport.add_json(models_payload()).add_json(
            chat_payload("", reasoning="thinking", finish_reason="length")
        )
        response = api.handle("POST", "/api/v1/chat", _body({"prompt": "Hi"}))
        assert response.status == 502
        error = _error(response)
        assert error["code"] == "TRUNCATED_RESPONSE"
        partial = error["details"]["partial_result"]  # type: ignore[index]
        assert partial["reasoning"] == "thinking"
        assert partial["complete"] is False

    def test_truncated_allowed(self, api: InferenceApi, transport: FakeTransport) -> None:
        transport.add_json(models_payload()).add_json(chat_payload("part", finish_reason="length"))
        response = api.handle(
            "POST", "/api/v1/chat", _body({"prompt": "Hi", "require_complete": False})
        )
        assert response.status == 200
        assert response.payload["status"] == "truncated"

    def test_unknown_model(self, api: InferenceApi, transport: FakeTransport) -> None:
        transport.add_json(models_payload())
        response = api.handle("POST", "/api/v1/chat", _body({"prompt": "Hi", "model": "ghost"}))
        assert response.status == 404
        assert _error(response)["code"] == "MODEL_NOT_FOUND"

    def test_upstream_down(self, api: InferenceApi, transport: FakeTransport) -> None:
        transport.add_error(InferenceConnectionError())
        response = api.handle("POST", "/api/v1/chat", _body({"prompt": "Hi"}))
        assert response.status == 503
        assert _error(response)["code"] == "UPSTREAM_CONNECTION_FAILED"

    @pytest.mark.parametrize(
        ("body", "status", "code"),
        [
            (b"", 400, "INVALID_JSON"),
            (b"{not json", 400, "INVALID_JSON"),
            (b'{"prompt": ""}', 422, "INVALID_REQUEST"),
            (b'{"unknown": 1, "prompt": "x"}', 422, "INVALID_REQUEST"),
        ],
    )
    def test_bad_requests(
        self,
        api: InferenceApi,
        transport: FakeTransport,
        body: bytes,
        status: int,
        code: str,
    ) -> None:
        response = api.handle("POST", "/api/v1/chat", body)
        assert response.status == status
        assert _error(response)["code"] == code
        assert transport.requests == []


def test_unknown_route(api: InferenceApi) -> None:
    response = api.handle("GET", "/nope", b"")
    assert response.status == 404
    assert _error(response)["code"] == "ROUTE_NOT_FOUND"


def test_method_not_allowed(api: InferenceApi) -> None:
    response = api.handle("GET", "/api/v1/chat", b"")
    assert response.status == 405
    assert response.headers["Allow"] == "POST"
    assert _error(response)["code"] == "METHOD_NOT_ALLOWED"


def test_query_string_is_ignored(api: InferenceApi, transport: FakeTransport) -> None:
    transport.add_json(models_payload())
    assert api.handle("GET", "/api/v1/models?x=1", b"").status == 200


def test_unexpected_exception_becomes_internal_error(transport: FakeTransport) -> None:
    transport.add_error(RuntimeError("secret detail"))
    api = InferenceApi(LocalInferenceClient(transport=transport))
    response = api.handle("GET", "/api/v1/models", b"")
    assert response.status == 500
    assert _error(response)["code"] == "INTERNAL_ERROR"
    assert "secret detail" not in json.dumps(response.payload)
