import json
import re
import time

import pytest

from ai_core.common import AiCoreError, ErrorCode
from ai_core.inference import InferenceConnectionError, InferenceTimeoutError
from ai_core.router import (
    AdmissionState,
    Holder,
    InferenceRecoveringError,
    QueueFullError,
    Route,
    RouterConfig,
    RoutingPolicy,
    ShuttingDownError,
    TaskNotFoundError,
    TaskRequest,
    TaskType,
)
from helpers import (
    MODEL_LOADED,
    MODEL_UNLOADED,
    TEST_ENV,
    ApiStack,
    chat_payload,
    make_router_config,
    make_stack,
    models_payload,
)


def _request(
    task_type: TaskType = TaskType.CODING,
    instructions: str = "Write a function.",
    context: str | None = None,
    correlation_id: str = "corr-1",
) -> TaskRequest:
    return TaskRequest(task_type, instructions, context, correlation_id)


def _queue_success(stack: ApiStack, content: str = "def f(): ...") -> None:
    stack.transport.add_json(models_payload()).add_json(models_payload())
    stack.transport.add_json(chat_payload(content))


@pytest.fixture
def stack() -> ApiStack:
    return make_stack()


def test_submit_returns_queued_task(stack: ApiStack) -> None:
    view = stack.router.submit(_request())
    assert re.fullmatch(r"task_[0-9a-f]{32}", str(view["task_id"]))
    assert view["status"] == "queued"
    assert view["correlation_id"] == "corr-1"
    assert view["route"] == {"model": MODEL_LOADED, "max_tokens": 1024}
    assert view["result"] is None
    assert view["input_chars"] == len("Write a function.")
    assert str(view["created_at"]).endswith("Z")
    assert stack.transport.requests == []


def test_successful_task(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request(context="ctx"))["task_id"])
    _queue_success(stack)
    assert stack.router.process_next() is True
    view = stack.router.get(task_id)
    assert view["status"] == "succeeded"
    result = view["result"]
    assert isinstance(result, dict)
    assert result["content"] == "def f(): ..."
    assert result["finish_reason"] == "stop"
    assert result["usage"]["completion_tokens"] == 12
    assert view["error"] is None
    assert view["escalation"] is None
    payload = stack.transport.requests[-1].json()
    assert payload["model"] == MODEL_LOADED
    assert payload["max_tokens"] == 1024
    assert payload["messages"][0]["role"] == "system"
    assert payload["messages"][1]["content"] == "Write a function.\n\nContext:\nctx"
    assert stack.admission.state is AdmissionState.IDLE


def test_fifo_order(stack: ApiStack) -> None:
    first = str(stack.router.submit(_request(instructions="first"))["task_id"])
    second = str(stack.router.submit(_request(instructions="second"))["task_id"])
    _queue_success(stack)
    assert stack.router.process_next()
    assert stack.router.get(first)["status"] == "succeeded"
    assert stack.router.get(second)["status"] == "queued"
    _queue_success(stack)
    assert stack.router.process_next()
    contents = [r.json()["messages"][1]["content"] for r in stack.transport.requests if r.body]
    assert contents == ["first", "second"]
    assert stack.router.process_next() is False


def test_queue_full(stack: ApiStack) -> None:
    for _ in range(4):
        stack.router.submit(_request())
    with pytest.raises(QueueFullError) as info:
        stack.router.submit(_request())
    assert info.value.http_status == 503
    assert stack.router.status()["metrics"]["rejected_queue_full"] == 1


def test_oversized_input_is_rejected(stack: ApiStack) -> None:
    with pytest.raises(AiCoreError) as info:
        stack.router.submit(_request(instructions="x" * 1500, context="y" * 501))
    assert info.value.code is ErrorCode.INVALID_REQUEST


def test_queued_task_expires(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    stack.clock.advance(600)
    view = stack.router.get(task_id)
    assert view["status"] == "expired"
    assert view["error"]["code"] == "TASK_EXPIRED"
    assert stack.router.process_next() is False
    assert stack.transport.requests == []


def test_model_not_loaded_needs_human_without_switching(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request(TaskType.TESTING))["task_id"])
    stack.transport.add_json(models_payload())
    assert stack.router.process_next()
    view = stack.router.get(task_id)
    assert view["status"] == "needs_human"
    assert view["escalation"]["reason"] == "MODEL_NOT_LOADED"
    assert view["escalation"]["details"] == {"model": MODEL_UNLOADED}
    assert len(stack.transport.requests) == 1
    assert stack.transport.requests[0].method == "GET"


def test_model_switch_allowed_uses_routed_model() -> None:
    stack = make_stack(router_config=make_router_config(allow_model_switch=True))
    task_id = str(stack.router.submit(_request(TaskType.TESTING))["task_id"])
    stack.transport.add_json(models_payload()).add_json(chat_payload("tests"))
    assert stack.router.process_next()
    assert stack.router.get(task_id)["status"] == "succeeded"
    assert stack.transport.requests[-1].json()["model"] == MODEL_UNLOADED
    assert stack.transport.requests[-1].json()["max_tokens"] == 512


def test_unknown_model_needs_human(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    stack.transport.add_json(models_payload((MODEL_UNLOADED, "loaded")))
    assert stack.router.process_next()
    view = stack.router.get(task_id)
    assert view["status"] == "needs_human"
    assert view["escalation"]["reason"] == "MODEL_NOT_FOUND"


@pytest.mark.parametrize(
    ("content", "finish_reason", "reason"),
    [
        ("partial", "length", "TRUNCATED_RESPONSE"),
        ("", "stop", "EMPTY_RESPONSE"),
        ("text", "content_filter", "INCOMPLETE_RESPONSE"),
    ],
)
def test_incomplete_responses_are_never_successful(
    stack: ApiStack, content: str, finish_reason: str, reason: str
) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    stack.transport.add_json(models_payload()).add_json(models_payload())
    stack.transport.add_json(chat_payload(content, finish_reason=finish_reason))
    assert stack.router.process_next()
    view = stack.router.get(task_id)
    assert view["status"] == "needs_human"
    assert view["result"] is None
    assert view["escalation"]["reason"] == reason
    assert "partial" not in json.dumps(view)


def test_result_too_large_needs_human() -> None:
    stack = make_stack(router_config=make_router_config(max_result_chars=5))
    task_id = str(stack.router.submit(_request())["task_id"])
    _queue_success(stack, content="0123456789")
    assert stack.router.process_next()
    view = stack.router.get(task_id)
    assert view["status"] == "needs_human"
    assert view["escalation"]["reason"] == "RESULT_TOO_LARGE"
    assert view["result"] is None


def test_timeout_enters_recovering_state(stack: ApiStack) -> None:
    first = str(stack.router.submit(_request())["task_id"])
    second = str(stack.router.submit(_request())["task_id"])
    stack.transport.add_json(models_payload()).add_json(models_payload())
    stack.transport.add_error(InferenceTimeoutError("timed out"))
    assert stack.router.process_next()
    view = stack.router.get(first)
    assert view["status"] == "timed_out"
    assert view["error"]["code"] == "UPSTREAM_TIMEOUT"
    assert view["escalation"]["reason"] == "UPSTREAM_TIMEOUT"
    assert stack.admission.state is AdmissionState.RECOVERING
    assert stack.router.process_next() is False
    assert stack.router.get(second)["status"] == "queued"
    with pytest.raises(InferenceRecoveringError):
        stack.router.submit(_request())
    stack.clock.advance(600)
    assert stack.router.get(second)["status"] == "expired"
    assert stack.admission.state is AdmissionState.RECOVERING
    status = stack.router.status()
    assert status["admission"]["state"] == "recovering"
    assert status["metrics"]["timed_out"] == 1
    assert status["metrics"]["rejected_recovering"] == 1


def test_upstream_failure_fails_task_and_releases_admission(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    stack.transport.add_error(InferenceConnectionError("down"))
    assert stack.router.process_next()
    view = stack.router.get(task_id)
    assert view["status"] == "failed"
    assert view["error"]["code"] == "UPSTREAM_CONNECTION_FAILED"
    assert stack.admission.state is AdmissionState.IDLE


def test_unexpected_error_is_isolated(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    stack.transport.add_error(RuntimeError("secret detail"))
    assert stack.router.process_next()
    view = stack.router.get(task_id)
    assert view["status"] == "failed"
    assert view["error"]["code"] == "INTERNAL_ERROR"
    assert "secret detail" not in json.dumps(view)
    second = str(stack.router.submit(_request())["task_id"])
    _queue_success(stack)
    assert stack.router.process_next()
    assert stack.router.get(second)["status"] == "succeeded"


def test_worker_waits_while_chat_holds_admission(stack: ApiStack) -> None:
    lease = stack.admission.try_acquire(Holder.CHAT, "req-1")
    task_id = str(stack.router.submit(_request())["task_id"])
    assert stack.router.process_next() is False
    assert stack.router.get(task_id)["status"] == "queued"
    stack.admission.release(lease)
    _queue_success(stack)
    assert stack.router.process_next()
    assert stack.router.get(task_id)["status"] == "succeeded"


def test_result_retention_limit() -> None:
    stack = make_stack(router_config=make_router_config(result_retention_max=2))
    ids = []
    for _ in range(3):
        ids.append(str(stack.router.submit(_request())["task_id"]))
        _queue_success(stack)
        assert stack.router.process_next()
    with pytest.raises(TaskNotFoundError):
        stack.router.get(ids[0])
    assert stack.router.get(ids[2])["status"] == "succeeded"
    assert stack.router.status()["retention"]["stored"] == 2
    assert stack.router.status()["metrics"]["evicted"] == 1


def test_result_ttl_eviction(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    _queue_success(stack)
    assert stack.router.process_next()
    stack.clock.advance(3600)
    with pytest.raises(TaskNotFoundError) as info:
        stack.router.get(task_id)
    assert info.value.http_status == 404


def test_queued_tasks_are_never_evicted_by_retention() -> None:
    stack = make_stack(router_config=make_router_config(result_retention_max=1))
    queued = [str(stack.router.submit(_request())["task_id"]) for _ in range(3)]
    for task_id in queued:
        assert stack.router.get(task_id)["status"] == "queued"


def test_shutdown_cancels_queued_tasks(stack: ApiStack) -> None:
    task_id = str(stack.router.submit(_request())["task_id"])
    stack.router.shutdown()
    view = stack.router.get(task_id)
    assert view["status"] == "cancelled"
    assert view["error"]["code"] == "SHUTTING_DOWN"
    with pytest.raises(ShuttingDownError):
        stack.router.submit(_request())
    assert stack.router.status()["state"] == "shutting_down"
    assert stack.router.process_next() is False


def test_status_reports_policy_limits_and_metrics(stack: ApiStack) -> None:
    status = stack.router.status()
    assert status["state"] == "running"
    assert status["worker"] == {"alive": False, "current_task_id": None}
    assert status["queue"] == {"size": 0, "capacity": 4, "ttl_s": 600.0}
    assert status["policy"]["allow_model_switch"] is False
    assert status["policy"]["routes"]["testing"] == {"model": MODEL_UNLOADED, "max_tokens": 512}
    assert status["limits"]["memory_bound_chars"] == 4 * 2000 + 10 * 5000 + 2000 + 5000
    assert status["metrics"]["submitted"] == 0


def test_worker_thread_processes_tasks(stack: ApiStack) -> None:
    _queue_success(stack)
    stack.router.start()
    try:
        task_id = str(stack.router.submit(_request())["task_id"])
        deadline = time.monotonic() + 5
        while stack.router.get(task_id)["status"] != "succeeded":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert stack.router.status()["worker"]["alive"] is True
    finally:
        stack.router.shutdown()
    assert stack.router.status()["worker"]["alive"] is False


def test_router_config_requires_every_variable() -> None:
    env = {key: value for key, value in TEST_ENV.items() if not key.startswith("ROUTER_MODEL")}
    with pytest.raises(AiCoreError) as info:
        RouterConfig.from_env(env)
    missing = info.value.details["missing"]
    assert missing == ["ROUTER_MODEL_CODING", "ROUTER_MODEL_TESTING", "ROUTER_MODEL_DOCUMENTATION"]


def test_policy_requires_every_route() -> None:
    with pytest.raises(ValueError, match="documentation"):
        RoutingPolicy({TaskType.CODING: Route("a", 1), TaskType.TESTING: Route("b", 1)})
