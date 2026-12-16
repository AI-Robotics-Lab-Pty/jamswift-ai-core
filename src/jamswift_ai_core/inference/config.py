"""Inference client configuration, loaded only from the ``.env`` file.

Validation errors name the offending field or variable but never include its value.
"""

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from jamswift_ai_core.common.dotenv import DEFAULT_ENV_FILE, load_required_env, missing_variables
from jamswift_ai_core.common.network import is_loopback_host
from jamswift_ai_core.inference import constants as c
from jamswift_ai_core.inference.errors import InferenceConfigError

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True, kw_only=True)
class InferenceConfig:
    """Immutable, validated settings for :class:`LocalInferenceClient`.

    Every field is required: there are no built-in defaults. Build it with
    :meth:`from_env_file` so that all values come from the ``.env`` file.

    Attributes:
        base_url: OpenAI-compatible base URL, including ``/v1``.
        model: Default model ID. ``None`` selects the model currently loaded.
        timeout_s: Socket timeout in seconds for each request.
        max_tokens: Default generation budget (``max_tokens``).
        temperature: Default sampling temperature; ``None`` uses the server default.
        allow_remote: Allow a non-loopback ``base_url``.
        validate_model: Check an explicitly requested model against ``GET /models``
            before generating.
    """

    base_url: str
    model: str | None
    timeout_s: float
    max_tokens: int
    temperature: float | None
    allow_remote: bool
    validate_model: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _validate_base_url(self.base_url, self.allow_remote))
        if self.model is not None and not self.model.strip():
            raise InferenceConfigError("model must be a non-empty string or None.")
        validate_timeout(self.timeout_s)
        validate_max_tokens(self.max_tokens)
        if self.temperature is not None:
            validate_temperature(self.temperature)

    @classmethod
    def from_env_file(cls, path: str | os.PathLike[str] = DEFAULT_ENV_FILE) -> "InferenceConfig":
        """Read the ``.env`` file at ``path`` and build the configuration from it.

        Raises:
            EnvFileError: The file is missing (every required variable is listed in
                ``details["missing"]``), unreadable, malformed, or lacks variables.
            InferenceConfigError: A value is invalid.
        """
        values = load_required_env(path, c.REQUIRED_ENV, allow_empty=c.ENV_ALLOWED_EMPTY)
        return cls.from_env(values)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "InferenceConfig":
        """Build a configuration from parsed ``.env`` values.

        Every ``JAMSWIFT_LLM_*`` variable in :data:`constants.REQUIRED_ENV` must be
        present. ``JAMSWIFT_LLM_MODEL`` and ``JAMSWIFT_LLM_TEMPERATURE`` may be empty
        (loaded model and server default); the others need a value.

        Raises:
            InferenceConfigError: Variables are missing (all of them are listed in
                ``details["missing"]``) or a value is invalid.
        """
        missing = missing_variables(env, c.REQUIRED_ENV, allow_empty=c.ENV_ALLOWED_EMPTY)
        if missing:
            raise InferenceConfigError(
                "Missing required variables in the .env file: " + ", ".join(missing) + ".",
                details={"missing": missing},
            )
        return cls(
            base_url=env[c.ENV_BASE_URL],
            model=env[c.ENV_MODEL].strip() or None,
            timeout_s=_parse_float(env, c.ENV_TIMEOUT_S),
            max_tokens=_parse_int(env, c.ENV_MAX_TOKENS),
            temperature=_parse_optional_float(env, c.ENV_TEMPERATURE),
            allow_remote=_parse_bool(env, c.ENV_ALLOW_REMOTE),
            validate_model=_parse_bool(env, c.ENV_VALIDATE_MODEL),
        )


def validate_timeout(timeout_s: float) -> None:
    if (
        isinstance(timeout_s, bool)
        or not isinstance(timeout_s, int | float)
        or not math.isfinite(timeout_s)
        or timeout_s <= 0
    ):
        raise InferenceConfigError(
            "timeout_s must be a finite number greater than 0.", details={"field": "timeout_s"}
        )


def validate_max_tokens(max_tokens: int) -> None:
    if (
        isinstance(max_tokens, bool)
        or not isinstance(max_tokens, int)
        or not 1 <= max_tokens <= c.MAX_TOKENS_LIMIT
    ):
        raise InferenceConfigError(
            f"max_tokens must be an integer between 1 and {c.MAX_TOKENS_LIMIT}.",
            details={"field": "max_tokens"},
        )


def validate_temperature(temperature: float) -> None:
    if (
        isinstance(temperature, bool)
        or not isinstance(temperature, int | float)
        or not c.MIN_TEMPERATURE <= temperature <= c.MAX_TEMPERATURE
    ):
        raise InferenceConfigError(
            f"temperature must be between {c.MIN_TEMPERATURE} and {c.MAX_TEMPERATURE}.",
            details={"field": "temperature"},
        )


def _validate_base_url(base_url: str, allow_remote: bool) -> str:
    url = base_url.strip().rstrip("/")
    details = {"field": "base_url"}
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        raise InferenceConfigError("base_url is not a valid URL.", details=details) from None
    if parts.username is not None or parts.password is not None:
        raise InferenceConfigError("base_url must not contain credentials.", details=details)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InferenceConfigError("base_url must be an absolute http(s) URL.", details=details)
    if parts.query or parts.fragment:
        raise InferenceConfigError(
            "base_url must not contain a query or fragment.", details=details
        )
    if not allow_remote and not is_loopback_host(parts.hostname):
        raise InferenceConfigError(
            "base_url must point to a loopback host unless allow_remote is enabled.",
            details=details,
        )
    return url


def _parse_float(env: Mapping[str, str], name: str) -> float:
    raw = env[name]
    try:
        return float(raw)
    except ValueError as exc:
        raise InferenceConfigError(f"{name} must be a number.", details={"variable": name}) from exc


def _parse_optional_float(env: Mapping[str, str], name: str) -> float | None:
    if not env[name].strip():
        return None
    return _parse_float(env, name)


def _parse_int(env: Mapping[str, str], name: str) -> int:
    raw = env[name]
    try:
        return int(raw)
    except ValueError as exc:
        raise InferenceConfigError(
            f"{name} must be an integer.", details={"variable": name}
        ) from exc


def _parse_bool(env: Mapping[str, str], name: str) -> bool:
    raw = env[name]
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise InferenceConfigError(
        f"{name} must be a boolean (true/false).", details={"variable": name}
    )
