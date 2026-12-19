import re
import uuid
from dataclasses import dataclass
from typing import Final, Protocol

from ai_core.api.errors import (
    InvalidHeaderError,
    InvalidHostError,
    OriginNotAllowedError,
    UnsupportedMediaTypeError,
)
from ai_core.common.network import is_loopback_host

HEADER_REQUEST_ID: Final = "X-Request-ID"
HEADER_CORRELATION_ID: Final = "X-Correlation-ID"

SINGLE_VALUE_HEADERS: Final = (
    "Host",
    "Content-Type",
    "Content-Length",
    "Transfer-Encoding",
    "Origin",
    "Sec-Fetch-Site",
    "Authorization",
    HEADER_REQUEST_ID,
    HEADER_CORRELATION_ID,
)
BODY_METHODS: Final = frozenset({"POST", "PUT", "PATCH"})
JSON_MEDIA_TYPE: Final = "application/json"
REJECTED_FETCH_SITES: Final = frozenset({"cross-site", "same-site"})
IDENTIFIER_PATTERN: Final = re.compile(r"[A-Za-z0-9._-]{1,64}")
MAX_HOST_HEADER_CHARS: Final = 255


class HeaderSource(Protocol):
    def get_all(self, name: str, failobj: None = None) -> list[str] | None: ...


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str
    correlation_id: str

    def response_headers(self) -> dict[str, str]:
        return {HEADER_REQUEST_ID: self.request_id, HEADER_CORRELATION_ID: self.correlation_id}


def new_request_id() -> str:
    return f"req_{uuid.uuid4().hex}"


def single_header(headers: HeaderSource, name: str) -> str | None:
    values = headers.get_all(name) or []
    if len(values) > 1:
        raise InvalidHeaderError(f"Header {name} must not be repeated.", header=name)
    return values[0] if values else None


def check_request(headers: HeaderSource, *, method: str, server_port: int) -> RequestContext:
    values = {name: single_header(headers, name) for name in SINGLE_VALUE_HEADERS}
    if values["Transfer-Encoding"] is not None:
        raise InvalidHeaderError(
            "Transfer-Encoding is not supported; send Content-Length.",
            header="Transfer-Encoding",
        )
    check_host(values["Host"], server_port)
    check_origin(values["Origin"], values["Sec-Fetch-Site"])
    if method.upper() in BODY_METHODS:
        check_content_type(values["Content-Type"])
    return build_context(values[HEADER_REQUEST_ID], values[HEADER_CORRELATION_ID])


def build_context(request_id: str | None, correlation_id: str | None) -> RequestContext:
    chosen_request = _identifier(request_id, HEADER_REQUEST_ID) or new_request_id()
    chosen_correlation = _identifier(correlation_id, HEADER_CORRELATION_ID) or chosen_request
    return RequestContext(chosen_request, chosen_correlation)


def check_host(value: str | None, server_port: int) -> None:
    if value is None or not value.strip():
        raise InvalidHostError("The Host header is required.")
    host = value.strip()
    if len(host) > MAX_HOST_HEADER_CHARS:
        raise InvalidHostError()
    name, port = _split_host(host)
    if not is_loopback_host(name):
        raise InvalidHostError()
    if port is not None and port != server_port:
        raise InvalidHostError()


def check_origin(origin: str | None, fetch_site: str | None) -> None:
    if origin is not None:
        raise OriginNotAllowedError()
    if fetch_site is not None and fetch_site.strip().lower() in REJECTED_FETCH_SITES:
        raise OriginNotAllowedError()


def check_content_type(value: str | None) -> None:
    if value is None:
        raise UnsupportedMediaTypeError()
    media_type, *params = (part.strip() for part in value.split(";"))
    if media_type.lower() != JSON_MEDIA_TYPE:
        raise UnsupportedMediaTypeError()
    for param in params:
        key, _, raw = param.partition("=")
        if key.strip().lower() != "charset" or raw.strip().strip('"').lower() != "utf-8":
            raise UnsupportedMediaTypeError()


def _identifier(value: str | None, header: str) -> str | None:
    if value is None:
        return None
    if not IDENTIFIER_PATTERN.fullmatch(value):
        raise InvalidHeaderError(
            f"{header} must be 1-64 characters from A-Z, a-z, 0-9, '.', '_' and '-'.",
            header=header,
        )
    return value


def _split_host(host: str) -> tuple[str, int | None]:
    if host.startswith("["):
        name, bracket, rest = host[1:].partition("]")
        if not bracket:
            raise InvalidHostError()
        if not rest:
            return name, None
        if not rest.startswith(":"):
            raise InvalidHostError()
        return name, _port(rest[1:])
    if host.count(":") > 1:
        raise InvalidHostError()
    name, colon, raw_port = host.partition(":")
    return name, _port(raw_port) if colon else None


def _port(raw: str) -> int:
    if not raw.isascii() or not raw.isdigit() or len(raw) > 5:
        raise InvalidHostError()
    port = int(raw)
    if not 1 <= port <= 65535:
        raise InvalidHostError()
    return port
