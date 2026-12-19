import json

import pytest

from ai_core.api.security import RequestContext
from ai_core.inference import InferenceTimeoutError
from ai_core.router import AdmissionState, Holder
from helpers import (
    MODEL_LOADED,
    MODEL_UNLOADED,
    ApiStack,
    chat_payload,
    make_stack,
    models_payload,
)

CONTEXT = RequestContext("req-1", "corr-1")


def _body(payload: object) -> bytes:
    return json.dumps(payload).encode("utf-8")


@pytest.fixture
def stack() -> ApiStack:
    return make_stack()


def _submit(stack: ApiStack, payload: object | None = None) -> dict[str, object]:
    body = payload if payload is not None else {"task_type": "coding", "instructions": "Do it."}
    response = stack.api.handle("POST", "/api/v1/tasks", _body(body), context=CONTEXT)
    assert response.status == 202
    return response.payload


def test_submit_task_returns_202_with_location(stack: ApiStack) -> None:
    response = stack.api.handle(
        "POST",
        "/api/v1/tasks",
        _body({"task_type": "documentation", "instructions": "Explain.", "context": "x"}),
        context=CONTEXT,
    )
    assert response.status == 202
    task_id = response.payload["task_id"]
    assert response.headers["Location"] == f"/api/v1/tasks/{task_id}"
    assert response.headers["X-Request-ID"] == "req-1"
    assert response.headers["X-Correlation-ID"] == "corr-1"
    assert response.payload["correlation_id"] == "corr-1"
    assert response.payload["status"] == "queued"
    assert response.payload["route"]["model"] == MODEL_LOADED


def test_get_task_includes_result(stack: ApiStack) -> None:
    task_id = _submit(stack)["task_id"]
    stack.transport.add_json(models_payload()).add_json(models_payload())
    stack.transport.add_json(chat_payload("done"))
    assert stack.router.process_next()
    response = stack.api.handle("GET", f"/api/v1/tasks/{task_id}", b"")
    assert response.status == 200
    assert response.payload["status"] == "succeeded"
    assert response.payload["result"]["content"] == "done"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/tasks/task_00000000000000000000000000000000",
        "/api/v1/tasks/unknown",
        "/api/v1/tasks/task_ABC",
        "/api/v1/tasks/task_00000000000000000000000000000000/extra",
    ],
)
def test_unknown_or_malformed_task_ids_return_404(stack: ApiStack, path: str) -> None:
    response = stack.api.handle("GET", path, b"")
    assert response.status == 404
    assert response.payload["error"]["code"] == "TASK_NOT_FOUND"


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"task_type": "deploy", "instructions": "x"}, "task_type"),
        ({"instructions": "x"}, "task_type"),
        ({"task_type": "coding"}, "instructions"),
        ({"task_type": "coding", "instructions": "  "}, "instructions"),
        ({"task_type": "coding", "instructions": 5}, "instructions"),
        ({"task_type": "coding", "instructions": "x", "context": ""}, "context"),
        ({"task_type": "coding", "instructions": "x", "model": "m"}, "model"),
        ({"task_type": "coding", "instructions": "x" * 2001}, "instructions"),
        ([], None),
    ],
)
def test_invalid_task_payloads(stack: ApiStack, payload: object, field: str | None) -> None:
    response = stack.api.handle("POST", "/api/v1/tasks", _body(payload))
    assert response.status == 422
    error = response.payload["error"]
    assert error["code"] == "INVALID_REQUEST"
    if field is not None:
        assert error["details"]["field"] == field
    assert stack.router.status()["metrics"]["submitted"] == 0


@pytest.mark.parametrize("body", [b"", b"{", b'{"task_type": NaN}', b'{"a": Infinity}'])
def test_invalid_json_task_bodies(stack: ApiStack, body: bytes) -> None:
    response = stack.api.handle("POST", "/api/v1/tasks", body)
    assert response.status == 400
    assert response.payload["error"]["code"] == "INVALID_JSON"


def test_queue_full_returns_503(stack: ApiStack) -> None:
    for _ in range(4):
        _submit(stack)
    response = stack.api.handle(
        "POST", "/api/v1/tasks", _body({"task_type": "coding", "instructions": "x"})
    )
    assert response.status == 503
    assert response.payload["error"]["code"] == "QUEUE_FULL"


def test_router_status_endpoint(stack: ApiStack) -> None:
    _submit(stack)
    response = stack.api.handle("GET", "/api/v1/router/status", b"")
    assert response.status == 200
    assert response.payload["queue"]["size"] == 1
    assert response.payload["admission"]["state"] == "idle"


def test_task_routes_reject_wrong_methods(stack: ApiStack) -> None:
    assert stack.api.handle("GET", "/api/v1/tasks", b"").status == 405
    assert stack.api.handle("DELETE", "/api/v1/router/status", b"").status == 405


class TestChatAdmission:
    def test_chat_returns_409_while_task_holds_admission(self, stack: ApiStack) -> None:
        lease = stack.admission.try_acquire(Holder.TASK, "task-1")
        response = stack.api.handle("POST", "/api/v1/chat", _body({"prompt": "hi"}))
        assert response.status == 409
        assert response.payload["error"]["code"] == "INFERENCE_BUSY"
        assert stack.transport.requests == []
        stack.admission.release(lease)

    def test_chat_does_not_starve_queued_tasks(self, stack: ApiStack) -> None:
        _submit(stack)
        response = stack.api.handle("POST", "/api/v1/chat", _body({"prompt": "hi"}))
        assert response.status == 409
        assert response.payload["error"]["details"] == {"queued_tasks": 1}

    def test_chat_releases_admission(self, stack: ApiStack) -> None:
        stack.transport.add_json(models_payload()).add_json(chat_payload("ok"))
        assert stack.api.handle("POST", "/api/v1/chat", _body({"prompt": "hi"})).status == 200
        assert stack.admission.state is AdmissionState.IDLE

    def test_chat_releases_admission_after_error(self, stack: ApiStack) -> None:
        stack.transport.add_json(models_payload())
        response = stack.api.handle("POST", "/api/v1/chat", _body({"prompt": "hi", "model": "x"}))
        assert response.status == 404
        assert stack.admission.state is AdmissionState.IDLE

    def test_chat_timeout_enters_recovering(self, stack: ApiStack) -> None:
        stack.transport.add_json(models_payload()).add_error(InferenceTimeoutError("slow"))
        response = stack.api.handle("POST", "/api/v1/chat", _body({"prompt": "hi"}))
        assert response.status == 504
        assert stack.admission.state is AdmissionState.RECOVERING
        again = stack.api.handle("POST", "/api/v1/chat", _body({"prompt": "hi"}))
        assert again.status == 409
        assert again.payload["error"]["code"] == "INFERENCE_RECOVERING"
        task = stack.api.handle(
            "POST", "/api/v1/tasks", _body({"task_type": "coding", "instructions": "x"})
        )
        assert task.status == 409
        assert task.payload["error"]["code"] == "INFERENCE_RECOVERING"
        stack.transport.add_json(models_payload())
        health = stack.api.handle("GET", "/health", b"")
        assert health.payload["inference_admission"] == "recovering"

    def test_manual_model_selection_preserved_when_switch_allowed(self, stack: ApiStack) -> None:
        stack.transport.add_json(models_payload()).add_json(chat_payload("ok"))
        body = _body({"prompt": "hi", "model": MODEL_UNLOADED})
        assert stack.api.handle("POST", "/api/v1/chat", body).status == 200
        assert stack.transport.requests[-1].json()["model"] == MODEL_UNLOADED

    def test_switch_disabled_rejects_unloaded_model(self) -> None:
        stack = make_stack(allow_model_switch=False)
        stack.transport.add_json(models_payload())
        body = _body({"prompt": "hi", "model": MODEL_UNLOADED})
        response = stack.api.handle("POST", "/api/v1/chat", body)
        assert response.status == 409
        assert response.payload["error"]["code"] == "MODEL_SWITCH_NOT_ALLOWED"
        assert len(stack.transport.requests) == 1
        assert stack.admission.state is AdmissionState.IDLE

    def test_switch_disabled_allows_loaded_model(self) -> None:
        stack = make_stack(allow_model_switch=False)
        stack.transport.add_json(models_payload()).add_json(models_payload())
        stack.transport.add_json(chat_payload("ok"))
        body = _body({"prompt": "hi", "model": MODEL_LOADED})
        assert stack.api.handle("POST", "/api/v1/chat", body).status == 200
