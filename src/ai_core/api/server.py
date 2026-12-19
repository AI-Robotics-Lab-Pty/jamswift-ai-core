import json
import logging
import socket
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final, cast

from ai_core import __version__
from ai_core.api.app import ApiResponse, InferenceApi
from ai_core.api.dto import ErrorResponseDTO
from ai_core.api.errors import PayloadTooLargeError, RequestValidationError, ServerBusyError
from ai_core.api.security import check_request, single_header
from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError
from ai_core.common.network import is_loopback_host

logger = logging.getLogger(__name__)

MAX_REQUEST_BYTES: Final = 1024 * 1024
SOCKET_TIMEOUT_S: Final = 10.0
LINGER_TIMEOUT_S: Final = 2.0
BUSY_LINGER_S: Final = 0.5
DISCARD_CHUNK_BYTES: Final = 64 * 1024
MAX_DISCARD_BYTES: Final = 1024 * 1024
BUSY_DISCARD_BYTES: Final = 64 * 1024


def discard_input(
    read: Callable[[int], bytes],
    *,
    max_bytes: int,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
    chunk_bytes: int = DISCARD_CHUNK_BYTES,
) -> int:
    discarded = 0
    while discarded < max_bytes and clock() < deadline:
        try:
            chunk = read(min(chunk_bytes, max_bytes - discarded))
        except OSError:
            break
        if not chunk:
            break
        discarded += len(chunk)
    return discarded


def busy_response_bytes() -> bytes:
    body = json.dumps(ErrorResponseDTO.from_error(ServerBusyError()).to_dict()).encode("utf-8")
    head = (
        "HTTP/1.0 503 Service Unavailable\r\n"
        f"Server: AICore/{__version__}\r\n"
        "Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Cache-Control: no-store\r\n"
        "X-Content-Type-Options: nosniff\r\n"
        "Retry-After: 1\r\n"
        "Connection: close\r\n\r\n"
    )
    return head.encode("ascii") + body


class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        max_concurrent_requests: int,
    ) -> None:
        if max_concurrent_requests < 2:
            raise AiCoreError(
                "At least two concurrent requests are required.",
                code=ErrorCode.INVALID_CONFIG,
                details={"field": "max_concurrent_requests"},
            )
        self.max_concurrent_requests = max_concurrent_requests
        self.connection_slots = threading.BoundedSemaphore(max_concurrent_requests)
        self.general_slots = threading.BoundedSemaphore(max_concurrent_requests - 1)
        self.rejected_busy = 0
        super().__init__(address, handler)

    def process_request(self, request: socket.socket, client_address: object) -> None:
        if not self.connection_slots.acquire(blocking=False):
            self.rejected_busy += 1
            _reject_busy(request)
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.connection_slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: object) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connection_slots.release()


def _reject_busy(request: socket.socket) -> None:
    try:
        request.settimeout(BUSY_LINGER_S)
        request.sendall(busy_response_bytes())
        request.shutdown(socket.SHUT_WR)
        discard_input(
            request.recv,
            max_bytes=BUSY_DISCARD_BYTES,
            deadline=time.monotonic() + BUSY_LINGER_S,
        )
    except OSError:
        return


def create_server(
    api: InferenceApi,
    host: str,
    port: int,
    *,
    max_concurrent_requests: int,
    max_request_bytes: int = MAX_REQUEST_BYTES,
) -> BoundedHTTPServer:
    if not is_loopback_host(host):
        raise AiCoreError(
            "The local API may only bind to a loopback address.",
            code=ErrorCode.INVALID_CONFIG,
            details={"host": host},
        )

    class _Handler(BaseHTTPRequestHandler):
        server_version = f"AICore/{__version__}"
        timeout = SOCKET_TIMEOUT_S

        def do_GET(self) -> None:
            self._dispatch()

        def do_POST(self) -> None:
            self._dispatch()

        def do_PUT(self) -> None:
            self._dispatch()

        def do_PATCH(self) -> None:
            self._dispatch()

        def do_DELETE(self) -> None:
            self._dispatch()

        def _dispatch(self) -> None:
            bounded = cast(BoundedHTTPServer, self.server)
            try:
                context = check_request(
                    self.headers, method=self.command, server_port=bounded.server_address[1]
                )
            except AiCoreError as error:
                self._reject(ApiResponse.from_error(error))
                return
            general = api.route_of(self.path) not in api.priority_routes
            if general and not bounded.general_slots.acquire(blocking=False):
                bounded.rejected_busy += 1
                self._reject(
                    ApiResponse.from_error(
                        ServerBusyError(), headers={"Retry-After": "1"}
                    ).with_headers(context.response_headers())
                )
                return
            try:
                try:
                    body = self._read_body()
                except AiCoreError as error:
                    self._reject(
                        ApiResponse.from_error(error).with_headers(context.response_headers())
                    )
                    return
                self._send(
                    api.handle(
                        self.command,
                        self.path,
                        body,
                        context=context,
                        authorization=single_header(self.headers, "Authorization"),
                    )
                )
            finally:
                if general:
                    bounded.general_slots.release()

        def _reject(self, response: ApiResponse) -> None:
            self._send(response, close=True)
            self.wfile.flush()
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(LINGER_TIMEOUT_S)
            except OSError:
                return
            discard_input(
                self.rfile.read1,
                max_bytes=MAX_DISCARD_BYTES,
                deadline=time.monotonic() + LINGER_TIMEOUT_S,
            )

        def _read_body(self) -> bytes:
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                return b""
            try:
                length = int(raw_length)
            except ValueError as exc:
                raise RequestValidationError(
                    "Content-Length must be an integer.", field="Content-Length"
                ) from exc
            if length < 0:
                raise RequestValidationError(
                    "Content-Length must not be negative.", field="Content-Length"
                )
            if length > max_request_bytes:
                raise PayloadTooLargeError(details={"limit_bytes": max_request_bytes})
            return self.rfile.read(length)

        def _send(self, response: ApiResponse, *, close: bool = False) -> None:
            body = json.dumps(response.payload, ensure_ascii=False).encode("utf-8")
            self.send_response(response.status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if close:
                self.send_header("Connection", "close")
            for name, value in response.headers.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            logger.debug("%s %s", self.address_string(), format % args)

    server = BoundedHTTPServer(
        (host, port), _Handler, max_concurrent_requests=max_concurrent_requests
    )
    logger.debug("API server bound to %s:%s", *server.server_address[:2])
    return server
