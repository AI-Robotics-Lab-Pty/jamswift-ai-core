"""Inference client configuration."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from jamswift_ai_core.common.network import is_loopback_host
from jamswift_ai_core.inference import constants as c
from jamswift_ai_core.inference.errors import InferenceConfigError

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True)
class InferenceConfig:
    """Immutable, validated settings for :class:`LocalInferenceClient`.

    Attributes:
        base_url: OpenAI-compatible base URL, including ``/v1``.
        model: Default model ID. ``None`` selects the model currently loaded.
        timeout_s: Socket timeout in seconds for each request.
        max_tokens: Default generation budget (``max_tokens``).
        temperature: Default sampling temperature; ``None`` uses the server default.
        allow_remote: Allow a non-loopback ``base_url``. Disabled by default to keep
            inference private.
        validate_model: Check an explicitly requested model against ``GET /models``
            before generating.
    """

    base_url: str = c.DEFAULT_BASE_URL
    model: str | None = None
    timeout_s: float = c.DEFAULT_TIMEOUT_S
    max_tokens: int = c.DEFAULT_MAX_TOKENS
    temperature: float | None = None
    allow_remote: bool = False
    validate_model: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _validate_base_url(self.base_url, self.allow_remote))
        if self.model is not None and not self.model.strip():
            raise InferenceConfigError("model must be a non-empty string or None.")
        validate_timeout(self.timeout_s)
        validate_max_tokens(self.max_tokens)
        if self.temperature is not None:
            validate_temperature(self.temperature)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "InferenceConfig":
        """Build a configuration from ``JAMSWIFT_LLM_*`` environment variables.

        Unset variables fall back to the defaults in :mod:`constants`.
        """
        source = os.environ if env is None else env
        return cls(
            base_url=source.get(c.ENV_BASE_URL, c.DEFAULT_BASE_URL),
            model=source.get(c.ENV_MODEL) or None,
            timeout_s=_parse_float(source, c.ENV_TIMEOUT_S, c.DEFAULT_TIMEOUT_S),
            max_tokens=_parse_int(source, c.ENV_MAX_TOKENS, c.DEFAULT_MAX_TOKENS),
            temperature=_parse_optional_float(source, c.ENV_TEMPERATURE),
            allow_remote=_parse_bool(source, c.ENV_ALLOW_REMOTE, default=False),
            validate_model=_parse_bool(source, c.ENV_VALIDATE_MODEL, default=True),
        )


def validate_timeout(timeout_s: float) -> None:
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int | float) or timeout_s <= 0:
        raise InferenceConfigError(
            "timeout_s must be a positive number.", details={"timeout_s": repr(timeout_s)}
        )


def validate_max_tokens(max_tokens: int) -> None:
    if (
        isinstance(max_tokens, bool)
        or not isinstance(max_tokens, int)
        or not 1 <= max_tokens <= c.MAX_TOKENS_LIMIT
    ):
        raise InferenceConfigError(
            f"max_tokens must be an integer between 1 and {c.MAX_TOKENS_LIMIT}.",
            details={"max_tokens": repr(max_tokens)},
        )


def validate_temperature(temperature: float) -> None:
    if (
        isinstance(temperature, bool)
        or not isinstance(temperature, int | float)
        or not c.MIN_TEMPERATURE <= temperature <= c.MAX_TEMPERATURE
    ):
        raise InferenceConfigError(
            f"temperature must be between {c.MIN_TEMPERATURE} and {c.MAX_TEMPERATURE}.",
            details={"temperature": repr(temperature)},
        )


def _validate_base_url(base_url: str, allow_remote: bool) -> str:
    url = base_url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InferenceConfigError(
            "base_url must be an absolute http(s) URL.", details={"base_url": base_url}
        )
    if parts.query or parts.fragment:
        raise InferenceConfigError(
            "base_url must not contain a query or fragment.", details={"base_url": base_url}
        )
    if not allow_remote and not is_loopback_host(parts.hostname):
        raise InferenceConfigError(
            "base_url must point to a loopback host unless allow_remote is enabled.",
            details={"host": parts.hostname},
        )
    return url


def _parse_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise InferenceConfigError(f"{name} must be a number.", details={name: raw}) from exc


def _parse_optional_float(env: Mapping[str, str], name: str) -> float | None:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return None
    return _parse_float(env, name, 0.0)


def _parse_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise InferenceConfigError(f"{name} must be an integer.", details={name: raw}) from exc


def _parse_bool(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise InferenceConfigError(f"{name} must be a boolean (true/false).", details={name: raw})
