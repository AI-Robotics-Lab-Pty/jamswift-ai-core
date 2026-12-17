from dataclasses import dataclass
from enum import StrEnum

from ai_core.inference.constants import MODEL_STATUS_LOADED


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
    id: str
    status: str | None = None
    owned_by: str | None = None
    context_size: int | None = None

    @property
    def is_loaded(self) -> bool:
        return self.status == MODEL_STATUS_LOADED


class CompletionStatus(StrEnum):
    COMPLETE = "complete"
    TRUNCATED = "truncated"
    EMPTY = "empty"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cached_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ServerTimings:
    prompt_tokens: int | None = None
    prompt_ms: float | None = None
    prompt_per_second: float | None = None
    predicted_tokens: int | None = None
    predicted_ms: float | None = None
    predicted_per_second: float | None = None
    cache_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ChatResult:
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
