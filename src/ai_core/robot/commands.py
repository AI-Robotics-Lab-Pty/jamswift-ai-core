import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ai_core.api.errors import RequestValidationError

MAX_LINEAR_SPEED_MPS: Final = 0.10
MAX_ANGULAR_SPEED_RADPS: Final = 1.0
MAX_DURATION_MS: Final = 3000


class Action(StrEnum):
    FORWARD = "forward"
    BACKWARD = "backward"
    LEFT = "left"
    RIGHT = "right"


LINEAR_ACTIONS: Final = frozenset({Action.FORWARD, Action.BACKWARD})
_LINEAR_FIELDS: Final = frozenset({"action", "linear_speed_mps", "duration_ms"})
_ANGULAR_FIELDS: Final = frozenset({"action", "angular_speed_radps", "duration_ms"})
_ACTIONS: Final = tuple(str(action) for action in Action)


@dataclass(frozen=True, slots=True)
class RobotCommand:
    action: Action
    speed: float
    duration_ms: int

    @property
    def speed_field(self) -> str:
        return "linear_speed_mps" if self.action in LINEAR_ACTIONS else "angular_speed_radps"

    @classmethod
    def from_payload(cls, raw: object) -> "RobotCommand":
        if not isinstance(raw, Mapping):
            raise RequestValidationError("Request body must be a JSON object.")
        action_value = raw.get("action")
        if action_value not in _ACTIONS:
            raise RequestValidationError(f"action must be one of {list(_ACTIONS)}.", field="action")
        action = Action(action_value)
        linear = action in LINEAR_ACTIONS
        allowed = _LINEAR_FIELDS if linear else _ANGULAR_FIELDS
        unknown = sorted(str(key) for key in raw if key not in allowed)
        if unknown:
            raise RequestValidationError(
                f"Unknown field(s) for action {action}: {', '.join(unknown)}.", field=unknown[0]
            )
        speed_field = "linear_speed_mps" if linear else "angular_speed_radps"
        limit = MAX_LINEAR_SPEED_MPS if linear else MAX_ANGULAR_SPEED_RADPS
        speed = raw.get(speed_field)
        if (
            isinstance(speed, bool)
            or not isinstance(speed, int | float)
            or not math.isfinite(speed)
            or not 0 < speed <= limit
        ):
            raise RequestValidationError(
                f"{speed_field} must be a finite number greater than 0 and at most {limit}.",
                field=speed_field,
            )
        duration = raw.get("duration_ms")
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int)
            or not 1 <= duration <= MAX_DURATION_MS
        ):
            raise RequestValidationError(
                f"duration_ms must be an integer between 1 and {MAX_DURATION_MS}.",
                field="duration_ms",
            )
        return cls(action, float(speed), duration)

    def to_payload(self) -> dict[str, object]:
        return {
            "action": str(self.action),
            self.speed_field: self.speed,
            "duration_ms": self.duration_ms,
        }


def parse_stop_body(body: bytes, decode: Callable[[bytes], object]) -> None:
    if not body.strip():
        return
    raw = decode(body)
    if not isinstance(raw, Mapping) or raw:
        raise RequestValidationError("The stop request body must be empty or {}.", field="body")
