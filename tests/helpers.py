import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from ai_core.api.app import InferenceApi
from ai_core.inference.client import LocalInferenceClient
from ai_core.inference.config import InferenceConfig
from ai_core.inference.transport import HttpResponse
from ai_core.router.admission import InferenceAdmission
from ai_core.router.config import RouterConfig
from ai_core.router.service import TaskRouter

MODEL_LOADED = "gpt-oss-20b-MXFP4"
MODEL_UNLOADED = "Qwen3.5-9B-Q4_K_M"


@dataclass
class RecordedRequest:
    method: str
    url: str
    body: bytes | None
    headers: dict[str, str]
    timeout: float

    def json(self) -> object:
        assert self.body is not None
        return json.loads(self.body)


@dataclass
class FakeTransport:
    queue: list[HttpResponse | Exception] = field(default_factory=list)
    requests: list[RecordedRequest] = field(default_factory=list)

    def add_json(self, payload: object, status: int = 200) -> "FakeTransport":
        self.queue.append(HttpResponse(status, json.dumps(payload).encode("utf-8")))
        return self

    def add_raw(self, body: bytes, status: int = 200) -> "FakeTransport":
        self.queue.append(HttpResponse(status, body))
        return self

    def add_error(self, error: Exception) -> "FakeTransport":
        self.queue.append(error)
        return self

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> HttpResponse:
        self.requests.append(RecordedRequest(method, url, body, dict(headers), timeout))
        if not self.queue:
            raise AssertionError(f"Unexpected request: {method} {url}")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeClock:
    def __init__(self, step: float = 0.25) -> None:
        self._now = 100.0
        self._step = step

    def __call__(self) -> float:
        value = self._now
        self._now += self._step
        return value


def models_payload(
    *entries: tuple[str, str | None],
) -> dict[str, object]:
    data: list[dict[str, object]] = []
    for model_id, status in entries or ((MODEL_LOADED, "loaded"), (MODEL_UNLOADED, "unloaded")):
        item: dict[str, object] = {"id": model_id, "object": "model", "owned_by": "llamacpp"}
        if status is not None:
            item["status"] = {"value": status, "args": ["llama-server.exe", "--model", "x"]}
        if status == "loaded":
            item["meta"] = {"n_ctx": 16384}
        data.append(item)
    return {"object": "list", "data": data}


def chat_payload(
    content: str | None = "Hello there friend.",
    *,
    reasoning: str | None = None,
    finish_reason: str | None = "stop",
    model: str = MODEL_LOADED,
    with_metrics: bool = True,
) -> dict[str, object]:
    message: dict[str, object] = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    payload: dict[str, object] = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "finish_reason": finish_reason, "message": message}],
    }
    if with_metrics:
        payload["usage"] = {
            "prompt_tokens": 74,
            "completion_tokens": 12,
            "total_tokens": 86,
            "prompt_tokens_details": {"cached_tokens": 65},
        }
        payload["timings"] = {
            "cache_n": 65,
            "prompt_n": 9,
            "prompt_ms": 48.3,
            "prompt_per_second": 186.3,
            "predicted_n": 12,
            "predicted_ms": 72.0,
            "predicted_per_second": 166.2,
        }
    return payload


TEST_ENV: dict[str, str] = {
    "LLM_BASE_URL": "http://127.0.0.1:8080/v1",
    "LLM_MODEL": "",
    "LLM_TIMEOUT_S": "120",
    "LLM_MAX_TOKENS": "1024",
    "LLM_TEMPERATURE": "",
    "LLM_ALLOW_REMOTE": "false",
    "LLM_VALIDATE_MODEL": "true",
    "API_HOST": "127.0.0.1",
    "API_PORT": "8000",
    "API_MAX_CONCURRENT_REQUESTS": "8",
    "API_ALLOW_MODEL_SWITCH": "true",
    "API_LOG_LEVEL": "INFO",
    "ROUTER_QUEUE_MAX_SIZE": "4",
    "ROUTER_QUEUE_TTL_S": "600",
    "ROUTER_TASK_TIMEOUT_S": "300",
    "ROUTER_RESULT_RETENTION_MAX": "10",
    "ROUTER_RESULT_TTL_S": "3600",
    "ROUTER_MAX_INPUT_CHARS": "2000",
    "ROUTER_MAX_RESULT_CHARS": "5000",
    "ROUTER_ALLOW_MODEL_SWITCH": "false",
    "ROUTER_SHUTDOWN_GRACE_S": "1",
    "ROUTER_MODEL_CODING": MODEL_LOADED,
    "ROUTER_MAX_TOKENS_CODING": "1024",
    "ROUTER_MODEL_TESTING": MODEL_UNLOADED,
    "ROUTER_MAX_TOKENS_TESTING": "512",
    "ROUTER_MODEL_DOCUMENTATION": MODEL_LOADED,
    "ROUTER_MAX_TOKENS_DOCUMENTATION": "768",
    "ROBOT_BRIDGE_HOST": "127.0.0.1",
    "ROBOT_BRIDGE_PORT": "8765",
    "ROBOT_BRIDGE_CONNECT_TIMEOUT_S": "2",
    "ROBOT_BRIDGE_IO_TIMEOUT_S": "2",
    "ROBOT_COMMAND_TTL_MS": "2000",
    "ROBOT_COMMANDS_ENABLED": "false",
    "ROBOT_API_TOKEN": "",
}


def env_file_text(env: Mapping[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in env.items())


def make_config(**overrides: object) -> InferenceConfig:
    return replace(InferenceConfig.from_env(TEST_ENV), **overrides)


def make_router_config(**overrides: object) -> RouterConfig:
    return replace(RouterConfig.from_env(TEST_ENV), **overrides)


class ManualClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class ApiStack:
    api: InferenceApi
    router: TaskRouter
    admission: InferenceAdmission
    transport: "FakeTransport"
    clock: ManualClock


def make_stack(
    transport: "FakeTransport | None" = None,
    *,
    router_config: RouterConfig | None = None,
    allow_model_switch: bool = True,
    clock: ManualClock | None = None,
) -> ApiStack:
    fake = transport if transport is not None else FakeTransport()
    manual = clock if clock is not None else ManualClock()
    admission = InferenceAdmission(clock=manual)
    client = LocalInferenceClient(make_config(), transport=fake, clock=FakeClock())
    router = TaskRouter(
        client,
        router_config if router_config is not None else make_router_config(),
        admission,
        monotonic=manual,
        wall_clock=lambda: 1_800_000_000.0 + manual.now,
    )
    api = InferenceApi(
        client, admission=admission, router=router, allow_model_switch=allow_model_switch
    )
    return ApiStack(api, router, admission, fake, manual)
