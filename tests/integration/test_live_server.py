"""Opt-in tests against the live local llama.cpp server.

Run with (PowerShell):
    $env:JAMSWIFT_LLM_INTEGRATION = "1"; pytest -m integration

The tests only use a model that is already loaded, so they never trigger a model
switch, and keep generation budgets small.
"""

import os

import pytest

from jamswift_ai_core.common import ErrorCode
from jamswift_ai_core.inference import (
    ChatMessage,
    CompletionStatus,
    IncompleteResponseError,
    InferenceConfig,
    LocalInferenceClient,
    ModelNotFoundError,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("JAMSWIFT_LLM_INTEGRATION") != "1",
        reason="set JAMSWIFT_LLM_INTEGRATION=1 to run tests against the live server",
    ),
]


@pytest.fixture(scope="module")
def live_client() -> LocalInferenceClient:
    return LocalInferenceClient(InferenceConfig.from_env())


@pytest.fixture(scope="module")
def loaded_model(live_client: LocalInferenceClient) -> str:
    loaded = [model.id for model in live_client.list_models() if model.is_loaded]
    if not loaded:
        pytest.skip("no model is currently loaded; refusing to trigger a model load")
    return loaded[0]


def test_lists_models(live_client: LocalInferenceClient) -> None:
    models = live_client.list_models()
    assert models
    assert all(model.id for model in models)


def test_chat_completes(live_client: LocalInferenceClient, loaded_model: str) -> None:
    result = live_client.chat(
        [ChatMessage.user("Reply with exactly the word: pong")],
        model=loaded_model,
        max_tokens=1024,
        require_complete=False,
    )
    print(
        f"\nmodel={result.model} status={result.status} finish={result.finish_reason} "
        f"latency_ms={result.latency_ms:.1f} usage={result.usage} timings={result.timings}"
    )
    assert result.status is CompletionStatus.COMPLETE, result
    assert result.content.strip()
    assert result.latency_ms > 0
    assert result.usage.completion_tokens is not None


def test_small_budget_is_detected_as_truncated(
    live_client: LocalInferenceClient, loaded_model: str
) -> None:
    with pytest.raises(IncompleteResponseError) as info:
        live_client.chat(
            [ChatMessage.user("Write a 300-word story about a robot.")],
            model=loaded_model,
            max_tokens=8,
        )
    assert info.value.code is ErrorCode.TRUNCATED_RESPONSE
    assert info.value.result.finish_reason == "length"


def test_unknown_model(live_client: LocalInferenceClient) -> None:
    with pytest.raises(ModelNotFoundError):
        live_client.chat([ChatMessage.user("hi")], model="does-not-exist", max_tokens=8)
