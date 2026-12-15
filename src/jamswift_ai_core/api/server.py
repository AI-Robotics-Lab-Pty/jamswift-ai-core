"""Standard-library HTTP server exposing :class:`InferenceApi` on a loopback address.

The server is single-threaded on purpose: requests, and therefore generations, are
handled one at a time, which matches the one-model, serialized inference policy.
"""

import json
import logging
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Final

from jamswift_ai_core import __version__
from jamswift_ai_core.api.app import ApiResponse, InferenceApi
from jamswift_ai_core.api.errors import PayloadTooLargeError, RequestValidationError
from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.common.exceptions import JamSwiftError
from jamswift_ai_core.common.network import is_loopback_host

logger = logging.getLogger(__name__)

DEFAULT_API_HOST: Final = "127.0.0.1"
DEFAULT_API_PORT: Final = 8000
MAX_REQUEST_BYTES: Final = 1024 * 1024


def create_server(
    api: InferenceApi,
    host: str = DEFAULT_API_HOST,
    port: int = DEFAULT_API_PORT,
    *,
    max_request_bytes: int = MAX_REQUEST_BYTES,
) -> HTTPServer:
    """Create (but do not start) the API server.

    Raises:
        JamSwiftError: ``INVALID_CONFIG`` when ``host`` is not a loopback address.
    """
    if not is_loopback_host(host):
        raise JamSwiftError(
            "The local API may only bind to a loopback address.",
            code=ErrorCode.INVALID_CONFIG,
            details={"host": host},
        )

    class _Handler(BaseHTTPRequestHandler):
        server_version = f"JamSwiftAICore/{__version__}"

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
            try:
                body = self._read_body()
            except JamSwiftError as error:
                self.close_connection = True
                self._send(ApiResponse.from_error(error))
                return
            self._send(api.handle(self.command, self.path, body))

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

        def _send(self, response: ApiResponse) -> None:
            body = json.dumps(response.payload, ensure_ascii=False).encode("utf-8")
            self.send_response(response.status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in response.headers.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            logger.info("%s %s", self.address_string(), format % args)

    server = HTTPServer((host, port), _Handler)
    logger.debug("API server bound to %s:%s", *server.server_address[:2])
    return server
