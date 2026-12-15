"""Minimal ``.env`` file support using only the standard library.

Supported syntax, one assignment per line::

    KEY=value
    export KEY=value
    KEY="double quoted, supports \\n \\t \\" \\\\ escapes"
    KEY='single quoted, literal'
    KEY=value  # inline comment (unquoted values only, needs a space before #)
    # full-line comment

Variable expansion and multi-line values are not supported. Error messages and
details never include values, so a malformed file cannot leak secrets.
"""

import os
import re
from collections.abc import Mapping, MutableMapping
from pathlib import Path

from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.common.exceptions import JamSwiftError

DEFAULT_ENV_FILE = ".env"

_KEY_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_EXPORT_PREFIX = re.compile(r"^export\s+")
_INLINE_COMMENT = re.compile(r"\s+#")
_DOUBLE_QUOTE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


class EnvFileError(JamSwiftError):
    """A ``.env`` file could not be read or contains an invalid line."""

    default_code = ErrorCode.INVALID_CONFIG


def parse_dotenv(text: str, *, source: str = "<string>") -> dict[str, str]:
    """Parse ``.env`` content into a dictionary. Later assignments win.

    Raises:
        EnvFileError: A line is not a valid assignment. Details hold ``source``
            and ``line``, never the value.
    """
    values: dict[str, str] = {}
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        line = _EXPORT_PREFIX.sub("", line, count=1)
        key, separator, raw_value = line.partition("=")
        key = key.strip()
        if not separator:
            raise _line_error("expected KEY=value", source, number)
        if not _KEY_PATTERN.fullmatch(key):
            raise _line_error("invalid variable name", source, number)
        values[key] = _parse_value(raw_value.strip(), source, number)
    return values


def read_dotenv(path: str | os.PathLike[str], *, required: bool = False) -> dict[str, str]:
    """Read and parse a ``.env`` file without modifying the environment.

    A missing file returns an empty dictionary unless ``required`` is true.

    Raises:
        EnvFileError: The file is required but missing, cannot be read or decoded,
            or contains an invalid line.
    """
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        if required:
            raise EnvFileError(
                "Environment file not found.", details={"path": str(file_path)}
            ) from None
        return {}
    except (OSError, UnicodeDecodeError) as exc:
        raise EnvFileError(
            "Environment file could not be read.",
            details={"path": str(file_path), "reason": type(exc).__name__},
        ) from exc
    return parse_dotenv(text, source=str(file_path))


def load_dotenv(
    path: str | os.PathLike[str] = DEFAULT_ENV_FILE,
    *,
    required: bool = False,
    override: bool = False,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, str]:
    """Load a ``.env`` file into ``environ`` (``os.environ`` by default).

    Variables already present in ``environ`` are kept unless ``override`` is true,
    so real environment variables take precedence over the file.

    Returns:
        The variables that were actually set.
    """
    target = os.environ if environ is None else environ
    applied = {
        key: value
        for key, value in read_dotenv(path, required=required).items()
        if override or key not in target
    }
    target.update(applied)
    return applied


def merge_with_dotenv(
    path: str | os.PathLike[str], environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Return ``.env`` values overlaid by ``environ`` without mutating anything."""
    source = os.environ if environ is None else environ
    return {**read_dotenv(path), **source}


def _parse_value(raw: str, source: str, number: int) -> str:
    if not raw:
        return ""
    quote = raw[0]
    if quote not in ("'", '"'):
        return _INLINE_COMMENT.split(raw, maxsplit=1)[0].strip()
    value, end = _read_quoted(raw, quote, source, number)
    rest = raw[end:].strip()
    if rest and not rest.startswith("#"):
        raise _line_error("unexpected characters after closing quote", source, number)
    return value


def _read_quoted(raw: str, quote: str, source: str, number: int) -> tuple[str, int]:
    chars: list[str] = []
    index = 1
    while index < len(raw):
        char = raw[index]
        if char == quote:
            return "".join(chars), index + 1
        if quote == '"' and char == "\\" and index + 1 < len(raw):
            following = raw[index + 1]
            chars.append(_DOUBLE_QUOTE_ESCAPES.get(following, "\\" + following))
            index += 2
            continue
        chars.append(char)
        index += 1
    raise _line_error("unterminated quoted value", source, number)


def _line_error(reason: str, source: str, number: int) -> EnvFileError:
    return EnvFileError(
        f"Invalid environment file line: {reason}.",
        details={"source": source, "line": number},
    )
