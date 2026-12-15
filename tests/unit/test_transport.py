"""UrllibTransport against a real (in-process) HTTP server on an ephemeral port."""

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jamswift_ai_core.inference import (
    HttpResponse,
    InferenceConnectionError,
    InferenceTimeoutError,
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
        with contextlib.suppress(ConnectionError):  # the client gave up (timeout test)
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
    # Nothing listens on the port any more. Windows retries refused loopback
    # connections for ~2 s, so the timeout must be larger than that.
    with pytest.raises(InferenceConnectionError):
        _get(f"http://127.0.0.1:{port}/models", timeout=10.0)
