from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ai_core.common.settings import (
    parse_bool,
    parse_float,
    parse_int,
    parse_text,
    require_names,
)
from ai_core.inference.constants import MAX_TOKENS_LIMIT
from ai_core.router.models import Route, TaskType

ENV_QUEUE_MAX_SIZE: Final = "ROUTER_QUEUE_MAX_SIZE"
ENV_QUEUE_TTL_S: Final = "ROUTER_QUEUE_TTL_S"
ENV_TASK_TIMEOUT_S: Final = "ROUTER_TASK_TIMEOUT_S"
ENV_RESULT_RETENTION_MAX: Final = "ROUTER_RESULT_RETENTION_MAX"
ENV_RESULT_TTL_S: Final = "ROUTER_RESULT_TTL_S"
ENV_MAX_INPUT_CHARS: Final = "ROUTER_MAX_INPUT_CHARS"
ENV_MAX_RESULT_CHARS: Final = "ROUTER_MAX_RESULT_CHARS"
ENV_ALLOW_MODEL_SWITCH: Final = "ROUTER_ALLOW_MODEL_SWITCH"
ENV_SHUTDOWN_GRACE_S: Final = "ROUTER_SHUTDOWN_GRACE_S"

MAX_QUEUE_SIZE: Final = 1000
MAX_RETENTION: Final = 10_000
MAX_INPUT_CHARS_LIMIT: Final = 100_000
MAX_RESULT_CHARS_LIMIT: Final = 1_000_000
MAX_TTL_S: Final = 7 * 24 * 3600.0
MAX_TASK_TIMEOUT_S: Final = 3600.0
MAX_SHUTDOWN_GRACE_S: Final = 300.0
MAX_MODEL_ID_CHARS: Final = 200


def model_variable(task_type: TaskType) -> str:
    return f"ROUTER_MODEL_{task_type.name}"


def max_tokens_variable(task_type: TaskType) -> str:
    return f"ROUTER_MAX_TOKENS_{task_type.name}"


REQUIRED_ENV: Final = (
    ENV_QUEUE_MAX_SIZE,
    ENV_QUEUE_TTL_S,
    ENV_TASK_TIMEOUT_S,
    ENV_RESULT_RETENTION_MAX,
    ENV_RESULT_TTL_S,
    ENV_MAX_INPUT_CHARS,
    ENV_MAX_RESULT_CHARS,
    ENV_ALLOW_MODEL_SWITCH,
    ENV_SHUTDOWN_GRACE_S,
    *(model_variable(task_type) for task_type in TaskType),
    *(max_tokens_variable(task_type) for task_type in TaskType),
)


@dataclass(frozen=True, slots=True, kw_only=True)
class RouterConfig:
    queue_max_size: int
    queue_ttl_s: float
    task_timeout_s: float
    result_retention_max: int
    result_ttl_s: float
    max_input_chars: int
    max_result_chars: int
    allow_model_switch: bool
    shutdown_grace_s: float
    routes: Mapping[TaskType, Route]

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "RouterConfig":
        require_names(env, REQUIRED_ENV, frozenset())
        routes = {
            task_type: Route(
                model=parse_text(env, model_variable(task_type), MAX_MODEL_ID_CHARS),
                max_tokens=parse_int(env, max_tokens_variable(task_type), 1, MAX_TOKENS_LIMIT),
            )
            for task_type in TaskType
        }
        return cls(
            queue_max_size=parse_int(env, ENV_QUEUE_MAX_SIZE, 1, MAX_QUEUE_SIZE),
            queue_ttl_s=parse_float(env, ENV_QUEUE_TTL_S, 0.0, MAX_TTL_S),
            task_timeout_s=parse_float(env, ENV_TASK_TIMEOUT_S, 0.0, MAX_TASK_TIMEOUT_S),
            result_retention_max=parse_int(env, ENV_RESULT_RETENTION_MAX, 1, MAX_RETENTION),
            result_ttl_s=parse_float(env, ENV_RESULT_TTL_S, 0.0, MAX_TTL_S),
            max_input_chars=parse_int(env, ENV_MAX_INPUT_CHARS, 1, MAX_INPUT_CHARS_LIMIT),
            max_result_chars=parse_int(env, ENV_MAX_RESULT_CHARS, 1, MAX_RESULT_CHARS_LIMIT),
            allow_model_switch=parse_bool(env, ENV_ALLOW_MODEL_SWITCH),
            shutdown_grace_s=parse_float(env, ENV_SHUTDOWN_GRACE_S, 0.0, MAX_SHUTDOWN_GRACE_S),
            routes=routes,
        )

    def memory_bound_chars(self) -> int:
        queued = self.queue_max_size * self.max_input_chars
        retained = self.result_retention_max * self.max_result_chars
        return queued + retained + self.max_input_chars + self.max_result_chars
