import json
import select
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest

from ai_core.api import InferenceApi, create_server
from ai_core.api.server import DISCARD_CHUNK_BYTES, discard_input
from ai_core.common import AiCoreError, ErrorCode
from ai_core.inference import LocalInferenceClient
from helpers import FakeTransport, chat_payload, make_config, models_payload


@pytest.fixture
def fake() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def api_url(fake: FakeTransport) -> Iterator[str]:
    server = create_server(
        InferenceApi(LocalInferenceClient(make_config(), transport=fake)),
        "127.0.0.1",
        0,
        max_request_bytes=256,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _call(
    url: str, method: str = "GET", body: bytes | None = None
) -> tuple[int, dict[str, object], dict[str, str]]:
    request = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read()), dict(error.headers)


def test_health(api_url: str, fake: FakeTransport) -> None:
    fake.add_json(models_payload())
    status, payload, headers = _call(f"{api_url}/health")
    assert status == 200
    assert payload["status"] == "ok"
    assert headers["Content-Type"] == "application/json; charset=utf-8"


def test_chat_round_trip(api_url: str, fake: FakeTransport) -> None:
    fake.add_json(models_payload()).add_json(chat_payload("¡Hola!"))
    status, payload, _ = _call(f"{api_url}/api/v1/chat", "POST", b'{"prompt": "Hola"}')
    assert status == 200
    assert payload["content"] == "¡Hola!"


def test_payload_too_large(api_url: str) -> None:
    body = json.dumps({"prompt": "x" * 1000}).encode()
    status, payload, _ = _call(f"{api_url}/api/v1/chat", "POST", body)
    assert status == 413
    assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"


def _raw_call(
    url: str, content_length: str, body: bytes = b""
) -> tuple[str, dict[str, str], dict[str, object]]:
    port = urlsplit(url).port
    assert port is not None
    head = (
        "POST /api/v1/chat HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"Content-Type: application/json\r\nContent-Length: {content_length}\r\n\r\n"
    ).encode()
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(head)
        readable, _, _ = select.select([sock], [], [], 5)
        assert readable
        if body:
            sock.sendall(body)
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    raw_head, _, raw_body = b"".join(chunks).partition(b"\r\n\r\n")
    status_line, *header_lines = raw_head.decode("iso-8859-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in header_lines)
    return status_line, headers, json.loads(raw_body)


def test_body_sent_after_rejection_does_not_abort_response(api_url: str) -> None:
    status_line, headers, payload = _raw_call(api_url, "1000", b"x" * 1000)
    assert status_line.split(" ", 2)[1] == "413"
    assert headers["Connection"] == "close"
    assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert payload["error"]["details"] == {"limit_bytes": 256}


def test_huge_declared_length_is_rejected_without_reading_body(api_url: str) -> None:
    status_line, headers, payload = _raw_call(api_url, str(10**12))
    assert status_line.split(" ", 2)[1] == "413"
    assert headers["Connection"] == "close"
    assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_invalid_content_length_is_rejected_cleanly(api_url: str) -> None:
    status_line, headers, payload = _raw_call(api_url, "abc", b"x" * 1000)
    assert status_line.split(" ", 2)[1] == "422"
    assert headers["Connection"] == "close"
    assert payload["error"]["code"] == "INVALID_REQUEST"
    assert payload["error"]["details"] == {"field": "Content-Length"}


def test_server_keeps_serving_after_rejection(api_url: str, fake: FakeTransport) -> None:
    status_line, _, _ = _raw_call(api_url, "1000", b"x" * 1000)
    assert status_line.split(" ", 2)[1] == "413"
    fake.add_json(models_payload())
    status, payload, _ = _call(f"{api_url}/health")
    assert status == 200
    assert payload["status"] == "ok"


class _Reader:
    def __init__(self, *results: bytes | OSError) -> None:
        self.results = list(results)
        self.sizes: list[int] = []

    def __call__(self, size: int) -> bytes:
        self.sizes.append(size)
        result = self.results.pop(0)
        if isinstance(result, OSError):
            raise result
        return result[:size]


def test_discard_input_stops_at_eof() -> None:
    reader = _Reader(b"abc", b"de", b"")
    assert discard_input(reader, max_bytes=100, deadline=1.0, clock=lambda: 0.0) == 5
    assert len(reader.sizes) == 3


def test_discard_input_stops_at_byte_limit() -> None:
    sizes: list[int] = []

    def endless(size: int) -> bytes:
        sizes.append(size)
        return b"x" * size

    limit = DISCARD_CHUNK_BYTES * 3 + 10
    assert discard_input(endless, max_bytes=limit, deadline=1.0, clock=lambda: 0.0) == limit
    assert max(sizes) == DISCARD_CHUNK_BYTES
    assert sizes[-1] == 10


def test_discard_input_stops_at_deadline() -> None:
    ticks = iter([0.0, 0.5, 1.0])
    reader = _Reader(b"a", b"b", b"c")
    assert discard_input(reader, max_bytes=100, deadline=1.0, clock=lambda: next(ticks)) == 2
    assert reader.results == [b"c"]


def test_discard_input_stops_on_timeout() -> None:
    reader = _Reader(b"abc", TimeoutError(), b"never")
    assert discard_input(reader, max_bytes=100, deadline=1.0, clock=lambda: 0.0) == 3
    assert reader.results == [b"never"]


def test_discard_input_reads_nothing_when_expired() -> None:
    reader = _Reader()
    assert discard_input(reader, max_bytes=100, deadline=1.0, clock=lambda: 2.0) == 0
    assert reader.sizes == []


def test_method_not_allowed_has_allow_header(api_url: str) -> None:
    status, payload, headers = _call(f"{api_url}/api/v1/models", "DELETE")
    assert status == 405
    assert headers["Allow"] == "GET"
    assert payload["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_non_loopback_bind_is_refused(fake: FakeTransport) -> None:
    api = InferenceApi(LocalInferenceClient(make_config(), transport=fake))
    with pytest.raises(AiCoreError) as info:
        create_server(api, "0.0.0.0", 0)
    assert info.value.code is ErrorCode.INVALID_CONFIG
