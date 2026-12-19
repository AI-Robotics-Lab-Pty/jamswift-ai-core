from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError
from ai_core.common.network import is_loopback_host
from ai_core.common.settings import (
    parse_bool,
    parse_float,
    parse_int,
    parse_text,
    require_names,
)

ENV_BRIDGE_HOST: Final = "ROBOT_BRIDGE_HOST"
ENV_BRIDGE_PORT: Final = "ROBOT_BRIDGE_PORT"
ENV_CONNECT_TIMEOUT_S: Final = "ROBOT_BRIDGE_CONNECT_TIMEOUT_S"
ENV_IO_TIMEOUT_S: Final = "ROBOT_BRIDGE_IO_TIMEOUT_S"
ENV_COMMAND_TTL_MS: Final = "ROBOT_COMMAND_TTL_MS"
ENV_COMMANDS_ENABLED: Final = "ROBOT_COMMANDS_ENABLED"
ENV_API_TOKEN: Final = "ROBOT_API_TOKEN"

REQUIRED_ENV: Final = (
    ENV_BRIDGE_HOST,
    ENV_BRIDGE_PORT,
    ENV_CONNECT_TIMEOUT_S,
    ENV_IO_TIMEOUT_S,
    ENV_COMMAND_TTL_MS,
    ENV_COMMANDS_ENABLED,
    ENV_API_TOKEN,
)
ENV_ALLOWED_EMPTY: Final = frozenset({ENV_API_TOKEN})

MAX_TIMEOUT_S: Final = 30.0
MIN_TTL_MS: Final = 1
MAX_TTL_MS: Final = 10_000
MIN_TOKEN_CHARS: Final = 32
MAX_TOKEN_CHARS: Final = 256


@dataclass(frozen=True, slots=True, kw_only=True)
class RobotConfig:
    bridge_host: str
    bridge_port: int
    connect_timeout_s: float
    io_timeout_s: float
    command_ttl_ms: int
    commands_enabled: bool
    api_token: str = field(repr=False)

    def __post_init__(self) -> None:
        if not is_loopback_host(self.bridge_host):
            raise AiCoreError(
                "The Robot Bridge address must be a loopback host.",
                code=ErrorCode.INVALID_CONFIG,
                details={"variable": ENV_BRIDGE_HOST},
            )
        token = self.api_token
        if self.commands_enabled and not (
            MIN_TOKEN_CHARS <= len(token) <= MAX_TOKEN_CHARS
            and token.isascii()
            and token.isprintable()
        ):
            raise AiCoreError(
                f"{ENV_API_TOKEN} must be {MIN_TOKEN_CHARS}-{MAX_TOKEN_CHARS} printable ASCII "
                f"characters when {ENV_COMMANDS_ENABLED} is true.",
                code=ErrorCode.INVALID_CONFIG,
                details={"variable": ENV_API_TOKEN},
            )
        if " " in token:
            raise AiCoreError(
                f"{ENV_API_TOKEN} must not contain spaces.",
                code=ErrorCode.INVALID_CONFIG,
                details={"variable": ENV_API_TOKEN},
            )

    @property
    def bridge_address(self) -> str:
        return f"{self.bridge_host}:{self.bridge_port}"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "RobotConfig":
        require_names(env, REQUIRED_ENV, ENV_ALLOWED_EMPTY)
        return cls(
            bridge_host=parse_text(env, ENV_BRIDGE_HOST, 255),
            bridge_port=parse_int(env, ENV_BRIDGE_PORT, 1, 65535),
            connect_timeout_s=parse_float(env, ENV_CONNECT_TIMEOUT_S, 0.0, MAX_TIMEOUT_S),
            io_timeout_s=parse_float(env, ENV_IO_TIMEOUT_S, 0.0, MAX_TIMEOUT_S),
            command_ttl_ms=parse_int(env, ENV_COMMAND_TTL_MS, MIN_TTL_MS, MAX_TTL_MS),
            commands_enabled=parse_bool(env, ENV_COMMANDS_ENABLED),
            api_token=env[ENV_API_TOKEN].strip(),
        )
