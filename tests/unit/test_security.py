from email.message import Message

import pytest

from ai_core.api.security import RequestContext, build_context, check_request
from ai_core.common import AiCoreError, ErrorCode

PORT = 8000


def _headers(*pairs: tuple[str, str]) -> Message:
    message = Message()
    for name, value in pairs:
        message[name] = value
    return message


def _check(*pairs: tuple[str, str], method: str = "GET") -> RequestContext:
    return check_request(_headers(*pairs), method=method, server_port=PORT)


def _code(*pairs: tuple[str, str], method: str = "GET") -> ErrorCode:
    with pytest.raises(AiCoreError) as info:
        _check(*pairs, method=method)
    return info.value.code


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:8000", "localhost:8000", "[::1]:8000", "127.0.0.1", "LOCALHOST:8000", "[::1]"],
)
def test_loopback_hosts_are_accepted(host: str) -> None:
    _check(("Host", host))


@pytest.mark.parametrize(
    "host",
    [
        "evil.example:8000",
        "127.0.0.1.nip.io:8000",
        "192.168.1.10:8000",
        "0.0.0.0:8000",
        "127.0.0.1:8001",
        "127.0.0.1:",
        "127.0.0.1:abc",
        "127.0.0.1:99999",
        "[::1:8000",
        "[::1]x",
        "::1:8000",
        "127.0.0.1:\uff18\uff10\uff10\uff10",
        "",
        "x" * 300,
    ],
)
def test_foreign_or_malformed_hosts_are_rejected(host: str) -> None:
    assert _code(("Host", host)) is ErrorCode.INVALID_HOST


def test_missing_host_is_rejected() -> None:
    assert _code() is ErrorCode.INVALID_HOST


@pytest.mark.parametrize(
    "name",
    ["Host", "Content-Type", "Content-Length", "Origin", "Authorization", "X-Request-ID"],
)
def test_duplicate_security_headers_are_rejected(name: str) -> None:
    value = "127.0.0.1:8000" if name == "Host" else "x"
    pairs = [("Host", "127.0.0.1:8000")] if name != "Host" else []
    pairs += [(name, value), (name, value)]
    assert _code(*pairs) is ErrorCode.INVALID_HEADER


def test_transfer_encoding_is_rejected() -> None:
    code = _code(("Host", "127.0.0.1:8000"), ("Transfer-Encoding", "chunked"), method="POST")
    assert code is ErrorCode.INVALID_HEADER


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:8000"])
def test_browser_origins_are_rejected(origin: str) -> None:
    assert _code(("Host", "127.0.0.1:8000"), ("Origin", origin)) is ErrorCode.ORIGIN_NOT_ALLOWED


@pytest.mark.parametrize("site", ["cross-site", "same-site", "CROSS-SITE"])
def test_cross_site_fetches_are_rejected(site: str) -> None:
    code = _code(("Host", "127.0.0.1:8000"), ("Sec-Fetch-Site", site))
    assert code is ErrorCode.ORIGIN_NOT_ALLOWED


@pytest.mark.parametrize("site", ["none", "same-origin"])
def test_direct_fetch_sites_are_allowed(site: str) -> None:
    _check(("Host", "127.0.0.1:8000"), ("Sec-Fetch-Site", site))


@pytest.mark.parametrize(
    "content_type",
    ["application/json", "application/json; charset=utf-8", 'Application/JSON; charset="UTF-8"'],
)
def test_json_content_types_are_accepted(content_type: str) -> None:
    _check(("Host", "127.0.0.1:8000"), ("Content-Type", content_type), method="POST")


@pytest.mark.parametrize(
    "content_type",
    [
        "text/plain",
        "application/x-www-form-urlencoded",
        "multipart/form-data; boundary=x",
        "application/json; charset=latin-1",
        "application/json; boundary=x",
        "application/jsonp",
    ],
)
def test_other_content_types_are_rejected(content_type: str) -> None:
    code = _code(("Host", "127.0.0.1:8000"), ("Content-Type", content_type), method="POST")
    assert code is ErrorCode.UNSUPPORTED_MEDIA_TYPE


def test_post_without_content_type_is_rejected() -> None:
    assert _code(("Host", "127.0.0.1:8000"), method="POST") is ErrorCode.UNSUPPORTED_MEDIA_TYPE


def test_get_does_not_require_content_type() -> None:
    _check(("Host", "127.0.0.1:8000"))


def test_request_ids_are_generated_and_correlation_defaults_to_request() -> None:
    context = _check(("Host", "127.0.0.1:8000"))
    assert context.request_id.startswith("req_")
    assert context.correlation_id == context.request_id
    assert build_context(None, None).request_id != context.request_id


def test_client_identifiers_are_echoed() -> None:
    context = _check(
        ("Host", "127.0.0.1:8000"),
        ("X-Request-ID", "insomnia-01"),
        ("X-Correlation-ID", "session.A_7"),
    )
    assert context == RequestContext("insomnia-01", "session.A_7")
    assert context.response_headers() == {
        "X-Request-ID": "insomnia-01",
        "X-Correlation-ID": "session.A_7",
    }


@pytest.mark.parametrize("value", ["", "has space", "x" * 65, "line\nbreak", "ñ", "a/b"])
def test_unsafe_identifiers_are_rejected(value: str) -> None:
    with pytest.raises(AiCoreError) as info:
        build_context(value, None)
    assert info.value.code is ErrorCode.INVALID_HEADER
    assert info.value.details == {"header": "X-Request-ID"}
    assert value not in info.value.message or not value
