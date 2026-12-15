"""Shared test doubles and payload builders."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from jamswift_ai_core.inference.config import InferenceConfig
from jamswift_ai_core.inference.transport import HttpResponse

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
    """Returns queued responses (or raises queued exceptions) in order."""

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
    """Deterministic clock advancing by ``step`` seconds per call."""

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
    """Build a ``GET /models`` payload from ``(id, status)`` pairs."""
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
    """Build a llama.cpp ``/chat/completions`` payload."""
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
    "JAMSWIFT_LLM_BASE_URL": "http://127.0.0.1:8080/v1",
    "JAMSWIFT_LLM_MODEL": "",
    "JAMSWIFT_LLM_TIMEOUT_S": "120",
    "JAMSWIFT_LLM_MAX_TOKENS": "1024",
    "JAMSWIFT_LLM_TEMPERATURE": "",
    "JAMSWIFT_LLM_ALLOW_REMOTE": "false",
    "JAMSWIFT_LLM_VALIDATE_MODEL": "true",
    "JAMSWIFT_API_HOST": "127.0.0.1",
    "JAMSWIFT_API_PORT": "8000",
}


def env_file_text(env: Mapping[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in env.items())


def make_config(**overrides: object) -> InferenceConfig:
    return replace(InferenceConfig.from_env(TEST_ENV), **overrides)
