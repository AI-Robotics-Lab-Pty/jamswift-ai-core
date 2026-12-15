"""Client for the local llama.cpp OpenAI-compatible server."""

import json
import logging
import time
from collections.abc import Callable, Sequence
from http import HTTPStatus

from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.inference.config import (
    InferenceConfig,
    validate_max_tokens,
    validate_temperature,
)
from jamswift_ai_core.inference.constants import CHAT_COMPLETIONS_PATH, MODELS_PATH
from jamswift_ai_core.inference.errors import (
    IncompleteResponseError,
    InferenceConfigError,
    InferenceHTTPError,
    ModelNotFoundError,
    NoModelAvailableError,
)
from jamswift_ai_core.inference.models import (
    ChatMessage,
    ChatResult,
    CompletionStatus,
    ModelInfo,
)
from jamswift_ai_core.inference.parsing import (
    decode_json,
    extract_upstream_error,
    parse_chat_completion,
    parse_models,
)
from jamswift_ai_core.inference.transport import HttpResponse, HttpTransport, UrllibTransport

logger = logging.getLogger(__name__)

_INCOMPLETE_CODES: dict[CompletionStatus, ErrorCode] = {
    CompletionStatus.TRUNCATED: ErrorCode.TRUNCATED_RESPONSE,
    CompletionStatus.EMPTY: ErrorCode.EMPTY_RESPONSE,
    CompletionStatus.INCOMPLETE: ErrorCode.INCOMPLETE_RESPONSE,
}


class LocalInferenceClient:
    """Synchronous client for model discovery and chat completions.

    The client performs exactly one upstream generation request per :meth:`chat`
    call and never retries automatically.

    Args:
        config: Client settings; defaults to :class:`InferenceConfig` defaults.
        transport: HTTP transport; defaults to :class:`UrllibTransport`.
        clock: Monotonic clock in seconds used for latency measurement.
    """

    def __init__(
        self,
        config: InferenceConfig | None = None,
        *,
        transport: HttpTransport | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._config = config if config is not None else InferenceConfig()
        self._transport: HttpTransport = transport if transport is not None else UrllibTransport()
        self._clock = clock

    @property
    def config(self) -> InferenceConfig:
        return self._config

    def list_models(self) -> list[ModelInfo]:
        """Return the models advertised by ``GET /models``."""
        response, _ = self._send("GET", MODELS_PATH)
        return parse_models(decode_json(response.body, context="GET /models"))

    def resolve_model(self, model: str | None = None) -> str:
        """Choose the model for a request.

        Precedence: explicit ``model``, then ``config.model``, then the first model
        reported as loaded. When the server does not report statuses and exposes a
        single model, that model is used. Explicit models are checked against
        ``GET /models`` when ``config.validate_model`` is enabled.
        """
        chosen = model if model is not None else self._config.model
        if chosen is not None:
            if not chosen.strip():
                raise InferenceConfigError("model must be a non-empty string.")
            if self._config.validate_model:
                available = [info.id for info in self.list_models()]
                if chosen not in available:
                    raise ModelNotFoundError(chosen, available)
            return chosen

        models = self.list_models()
        loaded = [info for info in models if info.is_loaded]
        if loaded:
            return loaded[0].id
        if len(models) == 1 and models[0].status is None:
            return models[0].id
        raise NoModelAvailableError(
            details={
                "available_models": [info.id for info in models],
                "loaded_models": [],
            }
        )

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        require_complete: bool = True,
    ) -> ChatResult:
        """Generate a chat completion.

        Args:
            messages: Conversation to send; must not be empty.
            model: Model ID; see :meth:`resolve_model`.
            max_tokens: Generation budget; defaults to ``config.max_tokens``.
            temperature: Sampling temperature; defaults to ``config.temperature``.
            require_complete: When True (default), raise
                :class:`IncompleteResponseError` for empty, truncated or unexpectedly
                finished responses. When False, return the result with its ``status``.

        Raises:
            InferenceError: Any subclass, identified by its ``code``.
        """
        if not messages:
            raise InferenceConfigError("messages must contain at least one message.")
        budget = max_tokens if max_tokens is not None else self._config.max_tokens
        validate_max_tokens(budget)
        sampling = temperature if temperature is not None else self._config.temperature
        if sampling is not None:
            validate_temperature(sampling)

        model_id = self.resolve_model(model)
        payload: dict[str, object] = {
            "model": model_id,
            "messages": [message.to_payload() for message in messages],
            "max_tokens": budget,
            "stream": False,
        }
        if sampling is not None:
            payload["temperature"] = sampling

        response, latency_ms = self._send("POST", CHAT_COMPLETIONS_PATH, payload, model=model_id)
        result = parse_chat_completion(
            decode_json(response.body, context="POST /chat/completions"),
            requested_model=model_id,
            latency_ms=latency_ms,
        )
        logger.debug(
            "chat completion model=%s status=%s finish_reason=%s latency_ms=%.1f",
            result.model,
            result.status,
            result.finish_reason,
            result.latency_ms,
        )
        if require_complete and not result.is_complete:
            raise IncompleteResponseError(result, _INCOMPLETE_CODES[result.status])
        return result

    def _send(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
        *,
        model: str | None = None,
    ) -> tuple[HttpResponse, float]:
        url = f"{self._config.base_url}{path}"
        headers = {"Accept": "application/json"}
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        start = self._clock()
        response = self._transport.request(
            method, url, body=body, headers=headers, timeout=self._config.timeout_s
        )
        latency_ms = (self._clock() - start) * 1000.0

        if not HTTPStatus.OK <= response.status < HTTPStatus.MULTIPLE_CHOICES:
            raise _http_error(response, model)
        return response, latency_ms


def _http_error(response: HttpResponse, model: str | None) -> Exception:
    message = extract_upstream_error(response.body)
    lowered = message.lower()
    if (
        model is not None
        and response.status in (HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND)
        and "model" in lowered
        and "not found" in lowered
    ):
        return ModelNotFoundError(model)
    return InferenceHTTPError(response.status, message)
