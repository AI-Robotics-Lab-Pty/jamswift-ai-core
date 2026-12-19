import math
from collections.abc import Mapping

from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


class SettingsError(AiCoreError):
    default_code = ErrorCode.INVALID_CONFIG


def require_names(
    env: Mapping[str, str], names: tuple[str, ...], allow_empty: frozenset[str]
) -> None:
    missing = [
        name
        for name in names
        if name not in env or (name not in allow_empty and not env[name].strip())
    ]
    if missing:
        raise SettingsError(
            "Missing required variables in the .env file: " + ", ".join(missing) + ".",
            details={"missing": missing},
        )


def parse_int(env: Mapping[str, str], name: str, minimum: int, maximum: int) -> int:
    try:
        value = int(env[name].strip())
    except ValueError:
        value = minimum - 1
    if not minimum <= value <= maximum:
        raise SettingsError(
            f"{name} must be an integer between {minimum} and {maximum}.",
            details={"variable": name},
        )
    return value


def parse_float(env: Mapping[str, str], name: str, minimum: float, maximum: float) -> float:
    try:
        value = float(env[name].strip())
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or not minimum < value <= maximum:
        raise SettingsError(
            f"{name} must be a number greater than {minimum} and at most {maximum}.",
            details={"variable": name},
        )
    return value


def parse_bool(env: Mapping[str, str], name: str) -> bool:
    value = env[name].strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise SettingsError(f"{name} must be a boolean (true/false).", details={"variable": name})


def parse_text(env: Mapping[str, str], name: str, max_chars: int) -> str:
    value = env[name].strip()
    if not value or len(value) > max_chars:
        raise SettingsError(
            f"{name} must be a non-empty value of at most {max_chars} characters.",
            details={"variable": name},
        )
    return value


def parse_choice(env: Mapping[str, str], name: str, choices: tuple[str, ...]) -> str:
    value = env[name].strip()
    if value not in choices:
        raise SettingsError(
            f"{name} must be one of: {', '.join(choices)}.", details={"variable": name}
        )
    return value
