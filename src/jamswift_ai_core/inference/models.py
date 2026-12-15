"""Domain types returned by the inference client."""

from dataclasses import dataclass
from enum import StrEnum

from jamswift_ai_core.inference.constants import MODEL_STATUS_LOADED


class MessageRole(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: MessageRole
    content: str

    @classmethod
    def system(cls, content: str) -> "ChatMessage":
        return cls(MessageRole.SYSTEM, content)

    @classmethod
    def user(cls, content: str) -> "ChatMessage":
        return cls(MessageRole.USER, content)

    @classmethod
    def assistant(cls, content: str) -> "ChatMessage":
        return cls(MessageRole.ASSISTANT, content)

    def to_payload(self) -> dict[str, str]:
        return {"role": str(self.role), "content": self.content}


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """A model advertised by ``GET /models``.

    Attributes:
        id: Model ID to pass to ``/chat/completions``.
        status: Router-mode status (``"loaded"``, ``"unloaded"``...), or ``None`` when
            the server does not report it (single-model mode).
        owned_by: Owner field reported by the server.
        context_size: Runtime context size (``meta.n_ctx``) when reported.
    """

    id: str
    status: str | None = None
    owned_by: str | None = None
    context_size: int | None = None

    @property
    def is_loaded(self) -> bool:
        return self.status == MODEL_STATUS_LOADED


class CompletionStatus(StrEnum):
    """Classification of a chat completion's final output."""

    COMPLETE = "complete"
    TRUNCATED = "truncated"
    EMPTY = "empty"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class Usage:
    """Token usage as reported by the server. Missing fields are ``None``."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cached_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ServerTimings:
    """llama.cpp ``timings`` block. Missing fields are ``None``."""

    prompt_tokens: int | None = None
    prompt_ms: float | None = None
    prompt_per_second: float | None = None
    predicted_tokens: int | None = None
    predicted_ms: float | None = None
    predicted_per_second: float | None = None
    cache_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ChatResult:
    """Parsed chat completion.

    Attributes:
        model: Model ID that produced the response.
        content: Final assistant output, with reasoning removed.
        reasoning: Reasoning text, kept separate from ``content``; ``None`` if absent.
        finish_reason: Raw ``finish_reason`` from the server.
        status: Classification of ``content`` (complete, truncated, empty...).
        usage: Token usage reported by the server.
        timings: Server-side timing metrics reported by llama.cpp.
        latency_ms: End-to-end latency measured by the client.
        response_id: Server-assigned completion ID, if any.
    """

    model: str
    content: str
    reasoning: str | None
    finish_reason: str | None
    status: CompletionStatus
    usage: Usage
    timings: ServerTimings
    latency_ms: float
    response_id: str | None = None

    @property
    def is_complete(self) -> bool:
        return self.status is CompletionStatus.COMPLETE
