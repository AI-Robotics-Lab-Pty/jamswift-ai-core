from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError
from ai_core.common.network import is_loopback_host
from ai_core.common.settings import (
    parse_bool,
    parse_choice,
    parse_int,
    parse_text,
    require_names,
)

ENV_API_HOST: Final = "API_HOST"
ENV_API_PORT: Final = "API_PORT"
ENV_API_MAX_CONCURRENT_REQUESTS: Final = "API_MAX_CONCURRENT_REQUESTS"
ENV_API_ALLOW_MODEL_SWITCH: Final = "API_ALLOW_MODEL_SWITCH"
ENV_API_LOG_LEVEL: Final = "API_LOG_LEVEL"

REQUIRED_ENV: Final = (
    ENV_API_HOST,
    ENV_API_PORT,
    ENV_API_MAX_CONCURRENT_REQUESTS,
    ENV_API_ALLOW_MODEL_SWITCH,
    ENV_API_LOG_LEVEL,
)

MIN_CONCURRENT_REQUESTS: Final = 2
MAX_CONCURRENT_REQUESTS: Final = 64
LOG_LEVELS: Final = ("DEBUG", "INFO", "WARNING", "ERROR")


@dataclass(frozen=True, slots=True, kw_only=True)
class ApiConfig:
    host: str
    port: int
    max_concurrent_requests: int
    allow_model_switch: bool
    log_level: str

    def __post_init__(self) -> None:
        if not is_loopback_host(self.host):
            raise AiCoreError(
                "The local API may only bind to a loopback address.",
                code=ErrorCode.INVALID_CONFIG,
                details={"variable": ENV_API_HOST},
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "ApiConfig":
        require_names(env, REQUIRED_ENV, frozenset())
        return cls(
            host=parse_text(env, ENV_API_HOST, 255),
            port=parse_int(env, ENV_API_PORT, 1, 65535),
            max_concurrent_requests=parse_int(
                env,
                ENV_API_MAX_CONCURRENT_REQUESTS,
                MIN_CONCURRENT_REQUESTS,
                MAX_CONCURRENT_REQUESTS,
            ),
            allow_model_switch=parse_bool(env, ENV_API_ALLOW_MODEL_SWITCH),
            log_level=parse_choice(env, ENV_API_LOG_LEVEL, LOG_LEVELS),
        )
