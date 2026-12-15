"""Validation and parsing of llama.cpp OpenAI-compatible responses."""

import json
import re
from collections.abc import Mapping

from jamswift_ai_core.inference.constants import (
    FINISH_REASON_LENGTH,
    FINISH_REASON_STOP,
    MAX_ERROR_MESSAGE_CHARS,
)
from jamswift_ai_core.inference.errors import MalformedResponseError
from jamswift_ai_core.inference.models import (
    ChatResult,
    CompletionStatus,
    ModelInfo,
    ServerTimings,
    Usage,
)

_THINK_BLOCK = re.compile(r"<think>(.*?)</think>", re.DOTALL)
_THINK_OPEN = "<think>"


def decode_json(body: bytes, *, context: str) -> object:
    """Decode a JSON response body or raise :class:`MalformedResponseError`."""
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise MalformedResponseError(
            f"{context}: response body is not valid JSON.",
            details={"context": context, "body_preview": _preview(body)},
        ) from exc


def extract_upstream_error(body: bytes) -> str:
    """Return a short, human-readable message from an upstream error body."""
    text = body.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return _truncate(error["message"])
        if isinstance(error, str):
            return _truncate(error)
    return _truncate(text) if text else "<empty body>"


def parse_models(payload: object) -> list[ModelInfo]:
    """Parse a ``GET /models`` payload."""
    data = _require_mapping(payload, "models response").get("data")
    if not isinstance(data, list):
        raise MalformedResponseError("models response: 'data' must be a list.")
    models: list[ModelInfo] = []
    for index, item in enumerate(data):
        entry = _require_mapping(item, f"models response: data[{index}]")
        model_id = entry.get("id")
        if not isinstance(model_id, str) or not model_id:
            raise MalformedResponseError(
                f"models response: data[{index}].id must be a non-empty string."
            )
        meta = entry.get("meta")
        models.append(
            ModelInfo(
                id=model_id,
                status=_parse_model_status(entry.get("status")),
                owned_by=_opt_str(entry, "owned_by"),
                context_size=_opt_int(meta, "n_ctx") if isinstance(meta, Mapping) else None,
            )
        )
    return models


def parse_chat_completion(
    payload: object, *, requested_model: str, latency_ms: float
) -> ChatResult:
    """Parse a ``POST /chat/completions`` payload into a :class:`ChatResult`.

    Required structure (``choices[0].message``) is validated strictly; optional
    metrics are parsed leniently and become ``None`` when absent or mistyped.
    """
    root = _require_mapping(payload, "chat response")
    choices = root.get("choices")
    if not isinstance(choices, list) or not choices:
        raise MalformedResponseError("chat response: 'choices' must be a non-empty list.")
    choice = _require_mapping(choices[0], "chat response: choices[0]")
    message = _require_mapping(choice.get("message"), "chat response: choices[0].message")

    raw_content = message.get("content")
    if raw_content is None:
        raw_content = ""
    if not isinstance(raw_content, str):
        raise MalformedResponseError("chat response: message.content must be a string or null.")

    raw_reasoning = message.get("reasoning_content")
    if raw_reasoning is not None and not isinstance(raw_reasoning, str):
        raise MalformedResponseError(
            "chat response: message.reasoning_content must be a string or null."
        )

    finish_reason = choice.get("finish_reason")
    if finish_reason is not None and not isinstance(finish_reason, str):
        raise MalformedResponseError("chat response: finish_reason must be a string or null.")

    content, inline_reasoning = split_reasoning(raw_content)
    reasoning_parts = [part for part in (raw_reasoning, inline_reasoning) if part and part.strip()]
    reasoning = "\n\n".join(reasoning_parts) if reasoning_parts else None

    model = root.get("model")
    return ChatResult(
        model=model if isinstance(model, str) and model else requested_model,
        content=content,
        reasoning=reasoning,
        finish_reason=finish_reason,
        status=classify_completion(content, finish_reason),
        usage=parse_usage(root.get("usage")),
        timings=parse_timings(root.get("timings")),
        latency_ms=latency_ms,
        response_id=_opt_str(root, "id"),
    )


def split_reasoning(content: str) -> tuple[str, str | None]:
    """Separate inline ``<think>...</think>`` reasoning from the final output.

    An unterminated ``<think>`` block (generation stopped while reasoning) is treated
    entirely as reasoning. Content without think tags is returned unchanged.
    """
    if _THINK_OPEN not in content:
        return content, None
    parts = [match.strip() for match in _THINK_BLOCK.findall(content)]
    final = _THINK_BLOCK.sub("", content)
    open_index = final.find(_THINK_OPEN)
    if open_index != -1:
        parts.append(final[open_index + len(_THINK_OPEN) :].strip())
        final = final[:open_index]
    reasoning = "\n\n".join(part for part in parts if part)
    return final.strip(), reasoning or None


def classify_completion(content: str, finish_reason: str | None) -> CompletionStatus:
    """Classify the final output. Truncation takes precedence over emptiness."""
    if finish_reason == FINISH_REASON_LENGTH:
        return CompletionStatus.TRUNCATED
    if not content.strip():
        return CompletionStatus.EMPTY
    if finish_reason == FINISH_REASON_STOP:
        return CompletionStatus.COMPLETE
    return CompletionStatus.INCOMPLETE


def parse_usage(raw: object) -> Usage:
    if not isinstance(raw, Mapping):
        return Usage()
    details = raw.get("prompt_tokens_details")
    return Usage(
        prompt_tokens=_opt_int(raw, "prompt_tokens"),
        completion_tokens=_opt_int(raw, "completion_tokens"),
        total_tokens=_opt_int(raw, "total_tokens"),
        cached_tokens=_opt_int(details, "cached_tokens") if isinstance(details, Mapping) else None,
    )


def parse_timings(raw: object) -> ServerTimings:
    if not isinstance(raw, Mapping):
        return ServerTimings()
    return ServerTimings(
        prompt_tokens=_opt_int(raw, "prompt_n"),
        prompt_ms=_opt_float(raw, "prompt_ms"),
        prompt_per_second=_opt_float(raw, "prompt_per_second"),
        predicted_tokens=_opt_int(raw, "predicted_n"),
        predicted_ms=_opt_float(raw, "predicted_ms"),
        predicted_per_second=_opt_float(raw, "predicted_per_second"),
        cache_tokens=_opt_int(raw, "cache_n"),
    )


def _parse_model_status(raw: object) -> str | None:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, Mapping):
        value = raw.get("value")
        return value if isinstance(value, str) else None
    return None


def _require_mapping(value: object, context: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise MalformedResponseError(f"{context} must be a JSON object.")
    return value


def _opt_str(source: Mapping[str, object], key: str) -> str | None:
    value = source.get(key)
    return value if isinstance(value, str) else None


def _opt_int(source: Mapping[str, object], key: str) -> int | None:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _opt_float(source: Mapping[str, object], key: str) -> float | None:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _truncate(text: str) -> str:
    if len(text) <= MAX_ERROR_MESSAGE_CHARS:
        return text
    return text[: MAX_ERROR_MESSAGE_CHARS - 3] + "..."


def _preview(body: bytes) -> str:
    return _truncate(body.decode("utf-8", errors="replace"))
