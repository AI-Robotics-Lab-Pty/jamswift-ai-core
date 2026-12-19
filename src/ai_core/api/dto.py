from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Final

from ai_core.api.errors import RequestValidationError
from ai_core.common.exceptions import AiCoreError
from ai_core.inference.constants import (
    MAX_TEMPERATURE,
    MAX_TOKENS_LIMIT,
    MIN_TEMPERATURE,
)
from ai_core.inference.models import ChatMessage, ChatResult, MessageRole, ModelInfo
from ai_core.router.models import TaskRequest, TaskType

MAX_MESSAGES: Final = 100
MAX_CONTENT_CHARS: Final = 100_000
MAX_MODEL_ID_CHARS: Final = 200

_CHAT_FIELDS: Final = frozenset(
    {"messages", "prompt", "system", "model", "max_tokens", "temperature", "require_complete"}
)
_MESSAGE_FIELDS: Final = frozenset({"role", "content"})
_TASK_FIELDS: Final = frozenset({"task_type", "instructions", "context"})
_TASK_TYPES: Final = tuple(str(task_type) for task_type in TaskType)
_VALID_ROLES: Final = frozenset(str(role) for role in MessageRole)


@dataclass(frozen=True, slots=True)
class MessageDTO:
    role: MessageRole
    content: str

    @classmethod
    def from_payload(cls, raw: object, index: int) -> "MessageDTO":
        field = f"messages[{index}]"
        if not isinstance(raw, Mapping):
            raise RequestValidationError(f"{field} must be an object.", field=field)
        _reject_unknown(raw, _MESSAGE_FIELDS, field)
        role = raw.get("role")
        if role not in _VALID_ROLES:
            raise RequestValidationError(
                f"{field}.role must be one of {sorted(_VALID_ROLES)}.", field=f"{field}.role"
            )
        content = _require_text(raw.get("content"), f"{field}.content")
        return cls(MessageRole(role), content)

    def to_domain(self) -> ChatMessage:
        return ChatMessage(self.role, self.content)


@dataclass(frozen=True, slots=True)
class ChatRequestDTO:
    messages: tuple[MessageDTO, ...]
    model: str | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    require_complete: bool = True

    @classmethod
    def from_payload(cls, raw: object) -> "ChatRequestDTO":
        if not isinstance(raw, Mapping):
            raise RequestValidationError("Request body must be a JSON object.")
        _reject_unknown(raw, _CHAT_FIELDS, None)
        return cls(
            messages=_parse_messages(raw),
            model=_parse_model(raw.get("model")),
            max_tokens=_parse_max_tokens(raw.get("max_tokens")),
            temperature=_parse_temperature(raw.get("temperature")),
            require_complete=_parse_bool(raw.get("require_complete"), "require_complete", True),
        )

    def to_messages(self) -> list[ChatMessage]:
        return [message.to_domain() for message in self.messages]


@dataclass(frozen=True, slots=True)
class TaskRequestDTO:
    task_type: TaskType
    instructions: str
    context: str | None

    @classmethod
    def from_payload(cls, raw: object, *, max_input_chars: int) -> "TaskRequestDTO":
        if not isinstance(raw, Mapping):
            raise RequestValidationError("Request body must be a JSON object.")
        _reject_unknown(raw, _TASK_FIELDS, None)
        task_type = raw.get("task_type")
        if task_type not in _TASK_TYPES:
            raise RequestValidationError(
                f"task_type must be one of {list(_TASK_TYPES)}.", field="task_type"
            )
        instructions = _require_text(raw.get("instructions"), "instructions")
        context_value = raw.get("context")
        context = None if context_value is None else _require_text(context_value, "context")
        total = len(instructions) + len(context or "")
        if total > max_input_chars:
            raise RequestValidationError(
                f"instructions and context together exceed {max_input_chars} characters.",
                field="instructions",
            )
        return cls(TaskType(task_type), instructions, context)

    def to_domain(self, correlation_id: str) -> TaskRequest:
        return TaskRequest(self.task_type, self.instructions, self.context, correlation_id)


@dataclass(frozen=True, slots=True)
class ModelDTO:
    id: str
    status: str | None
    loaded: bool
    owned_by: str | None
    context_size: int | None

    @classmethod
    def from_domain(cls, model: ModelInfo) -> "ModelDTO":
        return cls(
            id=model.id,
            status=model.status,
            loaded=model.is_loaded,
            owned_by=model.owned_by,
            context_size=model.context_size,
        )

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ModelListDTO:
    models: tuple[ModelDTO, ...]

    @classmethod
    def from_domain(cls, models: list[ModelInfo]) -> "ModelListDTO":
        return cls(tuple(ModelDTO.from_domain(model) for model in models))

    def to_dict(self) -> dict[str, object]:
        return {"count": len(self.models), "models": [model.to_dict() for model in self.models]}


@dataclass(frozen=True, slots=True)
class ChatResponseDTO:
    model: str
    status: str
    complete: bool
    finish_reason: str | None
    content: str
    reasoning: str | None
    usage: dict[str, int | None]
    timings: dict[str, float | int | None]
    latency_ms: float
    response_id: str | None

    @classmethod
    def from_domain(cls, result: ChatResult) -> "ChatResponseDTO":
        return cls(
            model=result.model,
            status=str(result.status),
            complete=result.is_complete,
            finish_reason=result.finish_reason,
            content=result.content,
            reasoning=result.reasoning,
            usage=asdict(result.usage),
            timings=asdict(result.timings),
            latency_ms=round(result.latency_ms, 3),
            response_id=result.response_id,
        )

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ErrorResponseDTO:
    code: str
    message: str
    details: dict[str, object]

    @classmethod
    def from_error(cls, error: AiCoreError) -> "ErrorResponseDTO":
        return cls(code=str(error.code), message=error.message, details=dict(error.details))

    def to_dict(self) -> dict[str, object]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


def _reject_unknown(raw: Mapping[str, object], allowed: frozenset[str], prefix: str | None) -> None:
    unknown = sorted(str(key) for key in raw if key not in allowed)
    if unknown:
        location = f"{prefix}." if prefix else ""
        raise RequestValidationError(
            f"Unknown field(s): {', '.join(location + name for name in unknown)}.",
            field=location + unknown[0],
        )


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RequestValidationError(f"{field} must be a non-empty string.", field=field)
    if len(value) > MAX_CONTENT_CHARS:
        raise RequestValidationError(
            f"{field} exceeds {MAX_CONTENT_CHARS} characters.", field=field
        )
    return value


def _parse_messages(raw: Mapping[str, object]) -> tuple[MessageDTO, ...]:
    has_messages = raw.get("messages") is not None
    has_prompt = raw.get("prompt") is not None
    if has_messages == has_prompt:
        raise RequestValidationError(
            "Provide exactly one of 'messages' or 'prompt'.", field="messages"
        )
    if has_prompt:
        messages: list[MessageDTO] = []
        if raw.get("system") is not None:
            messages.append(MessageDTO(MessageRole.SYSTEM, _require_text(raw["system"], "system")))
        messages.append(MessageDTO(MessageRole.USER, _require_text(raw["prompt"], "prompt")))
        return tuple(messages)

    if raw.get("system") is not None:
        raise RequestValidationError(
            "'system' is only allowed with 'prompt'; add a system message instead.",
            field="system",
        )
    items = raw["messages"]
    if not isinstance(items, list) or not items:
        raise RequestValidationError("messages must be a non-empty list.", field="messages")
    if len(items) > MAX_MESSAGES:
        raise RequestValidationError(
            f"messages must not exceed {MAX_MESSAGES} items.", field="messages"
        )
    return tuple(MessageDTO.from_payload(item, index) for index, item in enumerate(items))


def _parse_model(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_MODEL_ID_CHARS:
        raise RequestValidationError(
            f"model must be a non-empty string up to {MAX_MODEL_ID_CHARS} characters.",
            field="model",
        )
    return value


def _parse_max_tokens(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_TOKENS_LIMIT:
        raise RequestValidationError(
            f"max_tokens must be an integer between 1 and {MAX_TOKENS_LIMIT}.",
            field="max_tokens",
        )
    return value


def _parse_temperature(value: object) -> float | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not MIN_TEMPERATURE <= value <= MAX_TEMPERATURE
    ):
        raise RequestValidationError(
            f"temperature must be a number between {MIN_TEMPERATURE} and {MAX_TEMPERATURE}.",
            field="temperature",
        )
    return float(value)


def _parse_bool(value: object, field: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise RequestValidationError(f"{field} must be a boolean.", field=field)
    return value
