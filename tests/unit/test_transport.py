"""UrllibTransport against a real (in-process) HTTP server on an ephemeral port."""

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from helpers import make_config
from jamswift_ai_core.common import ErrorCode
from jamswift_ai_core.inference import (
    HttpResponse,
    InferenceConnectionError,
    InferenceHTTPError,
    InferenceTimeoutError,
    LocalInferenceClient,
    ResponseTooLargeError,
    UrllibTransport,
)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/slow":
            time.sleep(0.5)
        status = 500 if self.path == "/error" else 200
        body = b'{"error":{"message":"boom"}}' if status == 500 else b'{"ok":true}'
        if self.path == "/big":
            body = b"x" * 2048
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with contextlib.suppress(ConnectionError):
            self.wfile.write(body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _get(url: str, timeout: float = 2.0, transport: UrllibTransport | None = None) -> HttpResponse:
    return (transport or UrllibTransport()).request(
        "GET", url, body=None, headers={}, timeout=timeout
    )


def test_success(base_url: str) -> None:
    response = _get(f"{base_url}/ok")
    assert response.status == 200
    assert response.body == b'{"ok":true}'
    assert response.headers["Content-Type"] == "application/json"


def test_http_error_is_returned_not_raised(base_url: str) -> None:
    response = _get(f"{base_url}/error")
    assert response.status == 500
    assert b"boom" in response.body


def test_post_body_is_sent(base_url: str) -> None:
    response = UrllibTransport().request(
        "POST", f"{base_url}/echo", body=b'{"a":1}', headers={}, timeout=2.0
    )
    assert response.body == b'{"a":1}'


def test_timeout(base_url: str) -> None:
    with pytest.raises(InferenceTimeoutError):
        _get(f"{base_url}/slow", timeout=0.1)


def test_response_size_limit(base_url: str) -> None:
    with pytest.raises(ResponseTooLargeError):
        _get(f"{base_url}/big", transport=UrllibTransport(max_response_bytes=1024))


def test_connection_refused() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with pytest.raises(InferenceConnectionError):
        _get(f"http://127.0.0.1:{port}/models", timeout=10.0)


class _TargetHandler(BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self) -> None:
        type(self).hits += 1
        body = b'{"object":"list","data":[{"id":"leaked"}]}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self.do_GET()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def redirect_pair() -> Iterator[str]:
    _TargetHandler.hits = 0
    target = ThreadingHTTPServer(("127.0.0.1", 0), _TargetHandler)
    target_url = f"http://127.0.0.1:{target.server_address[1]}"

    class _RedirectHandler(BaseHTTPRequestHandler):
        def _redirect(self) -> None:
            self.send_response(302)
            self.send_header("Location", f"{target_url}{self.path}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            self._redirect()

        def do_POST(self) -> None:
            self._redirect()

        def log_message(self, format: str, *args: object) -> None:
            pass

    redirector = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
    servers = (target, redirector)
    for server in servers:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{redirector.server_address[1]}"
    for server in servers:
        server.shutdown()
        server.server_close()


def test_redirect_is_not_followed(redirect_pair: str) -> None:
    response = _get(f"{redirect_pair}/models")
    assert response.status == 302
    assert response.headers["Location"].endswith("/models")
    assert _TargetHandler.hits == 0


def test_client_reports_redirect_as_upstream_http_error(redirect_pair: str) -> None:
    client = LocalInferenceClient(make_config(base_url=f"{redirect_pair}/v1"))
    with pytest.raises(InferenceHTTPError) as info:
        client.list_models()
    assert info.value.code is ErrorCode.UPSTREAM_HTTP_ERROR
    assert _TargetHandler.hits == 0
