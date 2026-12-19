from dataclasses import dataclass, field
from enum import StrEnum

from ai_core.inference.models import ChatResult


class TaskType(StrEnum):
    CODING = "coding"
    TESTING = "testing"
    DOCUMENTATION = "documentation"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    EXPIRED = "expired"
    TIMED_OUT = "timed_out"
    NEEDS_HUMAN = "needs_human"
    CANCELLED = "cancelled"

    @property
    def is_final(self) -> bool:
        return self not in (TaskStatus.QUEUED, TaskStatus.RUNNING)


@dataclass(frozen=True, slots=True)
class TaskRequest:
    task_type: TaskType
    instructions: str
    context: str | None
    correlation_id: str

    @property
    def input_chars(self) -> int:
        return len(self.instructions) + len(self.context or "")


@dataclass(frozen=True, slots=True)
class Route:
    model: str
    max_tokens: int


@dataclass(frozen=True, slots=True)
class Escalation:
    reason: str
    message: str
    details: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class TaskRecord:
    task_id: str
    request: TaskRequest | None
    task_type: TaskType
    correlation_id: str
    input_chars: int
    route: Route
    status: TaskStatus
    created_at: float
    created_mono: float
    queue_deadline_mono: float
    queue_expires_at: float
    started_at: float | None = None
    finished_at: float | None = None
    finished_mono: float | None = None
    result: ChatResult | None = None
    error: dict[str, object] | None = None
    escalation: Escalation | None = None
