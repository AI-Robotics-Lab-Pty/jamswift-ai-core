import json
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

import pytest

from ai_core.api import create_server
from ai_core.api.server import BoundedHTTPServer
from ai_core.inference.transport import HttpResponse
from helpers import FakeTransport, chat_payload, make_stack, models_payload

WAIT_S = 5.0


class BlockingTransport(FakeTransport):
    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()
        self.entered = threading.Event()

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> HttpResponse:
        if url.endswith("/chat/completions"):
            self.entered.set()
            assert self.release.wait(WAIT_S)
        return super().request(method, url, body=body, headers=headers, timeout=timeout)


@dataclass
class Running:
    url: str
    port: int
    server: BoundedHTTPServer
    transport: BlockingTransport


def _start(max_concurrent: int) -> tuple[Running, threading.Thread]:
    transport = BlockingTransport()
    stack = make_stack(transport)
    server = create_server(stack.api, "127.0.0.1", 0, max_concurrent_requests=max_concurrent)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return Running(f"http://127.0.0.1:{port}", port, server, transport), thread


@pytest.fixture
def running() -> Iterator[Running]:
    state, _ = _start(2)
    yield state
    state.transport.release.set()
    state.server.shutdown()
    state.server.server_close()


def _call(
    url: str,
    method: str = "GET",
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, object], dict[str, str]]:
    request = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=WAIT_S) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read()), dict(error.headers)


def _raw(port: int, data: bytes) -> tuple[int, dict[str, str], dict[str, object]]:
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as sock:
        sock.sendall(data)
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    raw_head, _, raw_body = b"".join(chunks).partition(b"\r\n\r\n")
    status_line, *lines = raw_head.decode("iso-8859-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in lines)
    return int(status_line.split(" ", 2)[1]), headers, json.loads(raw_body)


def _start_blocked_chat(state: Running) -> threading.Thread:
    state.transport.add_json(models_payload()).add_json(chat_payload("late"))
    results: list[int] = []

    def worker() -> None:
        results.append(_call(f"{state.url}/api/v1/chat", "POST", b'{"prompt": "hi"}')[0])

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert state.transport.entered.wait(WAIT_S)
    return thread


def test_status_stays_responsive_during_inference(running: Running) -> None:
    chat = _start_blocked_chat(running)
    started = time.monotonic()
    status, payload, _ = _call(f"{running.url}/api/v1/router/status")
    assert status == 200
    assert time.monotonic() - started < 2
    assert payload["admission"]["state"] == "busy"
    assert payload["admission"]["holder"] == "chat"
    running.transport.release.set()
    chat.join(WAIT_S)
    assert not chat.is_alive()


def test_second_inference_gets_409_not_queued() -> None:
    state, _ = _start(4)
    try:
        chat = _start_blocked_chat(state)
        status, payload, _ = _call(f"{state.url}/api/v1/chat", "POST", b'{"prompt": "again"}')
        assert status == 409
        assert payload["error"]["code"] == "INFERENCE_BUSY"
        status, payload, _ = _call(
            f"{state.url}/api/v1/tasks",
            "POST",
            b'{"task_type": "coding", "instructions": "x"}',
        )
        assert status == 202
        state.transport.release.set()
        chat.join(WAIT_S)
    finally:
        state.transport.release.set()
        state.server.shutdown()
        state.server.server_close()


def test_general_capacity_exhaustion_returns_503_but_priority_routes_work(
    running: Running,
) -> None:
    chat = _start_blocked_chat(running)
    status, payload, headers = _call(f"{running.url}/api/v1/models")
    assert status == 503
    assert payload["error"]["code"] == "SERVER_BUSY"
    assert headers["Retry-After"] == "1"
    running.transport.add_json(models_payload())
    status, _, _ = _call(f"{running.url}/health")
    assert status == 200
    running.transport.release.set()
    chat.join(WAIT_S)


def test_connection_exhaustion_is_rejected_by_acceptor(running: Running) -> None:
    chat = _start_blocked_chat(running)
    idle = socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S)
    try:
        time.sleep(0.2)
        status, headers, payload = _raw(
            running.port, b"GET /api/v1/router/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        )
        assert status == 503
        assert headers["Connection"] == "close"
        assert payload["error"]["code"] == "SERVER_BUSY"
        assert running.server.rejected_busy >= 1
    finally:
        idle.close()
        running.transport.release.set()
        chat.join(WAIT_S)
    deadline = time.monotonic() + WAIT_S
    while True:
        status, _, _ = _call(f"{running.url}/api/v1/router/status")
        if status == 200 or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert status == 200


class TestNetworkSecurity:
    def test_request_identifiers_are_echoed(self, running: Running) -> None:
        status, _, headers = _call(
            f"{running.url}/api/v1/router/status",
            headers={"X-Request-ID": "ins-1", "X-Correlation-ID": "flow-9"},
        )
        assert status == 200
        assert headers["X-Request-ID"] == "ins-1"
        assert headers["X-Correlation-ID"] == "flow-9"

    def test_generated_request_id(self, running: Running) -> None:
        _, _, headers = _call(f"{running.url}/api/v1/router/status")
        assert headers["X-Request-ID"].startswith("req_")
        assert headers["X-Correlation-ID"] == headers["X-Request-ID"]

    def test_text_plain_post_is_rejected(self, running: Running) -> None:
        body = b'{"prompt": "hi"}'
        status, headers, payload = _raw(
            running.port,
            b"POST /api/v1/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: text/plain\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body,
        )
        assert status == 415
        assert payload["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"
        assert headers["Connection"] == "close"
        assert running.transport.requests == []

    def test_browser_origin_is_rejected(self, running: Running) -> None:
        status, payload, _ = _call(
            f"{running.url}/api/v1/router/status", headers={"Origin": "https://evil.example"}
        )
        assert status == 403
        assert payload["error"]["code"] == "ORIGIN_NOT_ALLOWED"

    def test_dns_rebinding_host_is_rejected(self, running: Running) -> None:
        status, _, payload = _raw(
            running.port,
            b"GET /api/v1/router/status HTTP/1.1\r\n"
            + f"Host: evil.example:{running.port}\r\n\r\n".encode(),
        )
        assert status == 400
        assert payload["error"]["code"] == "INVALID_HOST"

    def test_wrong_port_in_host_is_rejected(self, running: Running) -> None:
        status, _, payload = _raw(
            running.port,
            b"GET /api/v1/router/status HTTP/1.1\r\nHost: 127.0.0.1:1\r\n\r\n",
        )
        assert status == 400
        assert payload["error"]["code"] == "INVALID_HOST"

    def test_duplicate_content_length_is_rejected(self, running: Running) -> None:
        status, _, payload = _raw(
            running.port,
            b"POST /api/v1/chat HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
        )
        assert status == 400
        assert payload["error"] == {
            "code": "INVALID_HEADER",
            "message": "Header Content-Length must not be repeated.",
            "details": {"header": "Content-Length"},
        }

    def test_chunked_body_is_rejected_with_readable_response(self, running: Running) -> None:
        status, headers, payload = _raw(
            running.port,
            b"POST /api/v1/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n" + b"5\r\nhello\r\n0\r\n\r\n" * 50,
        )
        assert status == 400
        assert headers["Connection"] == "close"
        assert payload["error"]["details"] == {"header": "Transfer-Encoding"}

    def test_invalid_request_id_is_rejected_without_echo(self, running: Running) -> None:
        status, _, payload = _raw(
            running.port,
            b"GET /api/v1/router/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"X-Request-ID: <script>\r\n\r\n",
        )
        assert status == 400
        assert "<script>" not in json.dumps(payload)

    def test_payload_too_large_still_readable(self, running: Running) -> None:
        status, headers, payload = _raw(
            running.port,
            b"POST /api/v1/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Content-Length: 5000000\r\n\r\n" + b"x" * 100_000,
        )
        assert status == 413
        assert headers["Connection"] == "close"
        assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"
