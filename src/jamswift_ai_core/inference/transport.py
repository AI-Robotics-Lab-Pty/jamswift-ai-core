"""HTTP transport abstraction.

The client depends on the :class:`HttpTransport` protocol so tests can inject a fake
transport. :class:`UrllibTransport` is the default, standard-library implementation.
"""

import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import Message
from typing import IO, Protocol

from jamswift_ai_core.inference.constants import MAX_RESPONSE_BYTES
from jamswift_ai_core.inference.errors import (
    InferenceConnectionError,
    InferenceTimeoutError,
    ResponseTooLargeError,
)


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class HttpTransport(Protocol):
    """Performs one HTTP request.

    Implementations return non-2xx responses as :class:`HttpResponse` (they do not
    raise for HTTP status) and raise :class:`InferenceConnectionError` or
    :class:`InferenceTimeoutError` for transport failures.
    """

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> HttpResponse: ...


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: a 3xx is returned to the caller as a normal response."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


class UrllibTransport:
    """:class:`HttpTransport` backed by :mod:`urllib.request`.

    Local inference traffic must never leave the configured host:

    * System proxy settings are ignored, so traffic never goes through a proxy.
    * HTTP redirects are never followed. A 3xx response is returned as an
      :class:`HttpResponse`, which the client reports as ``UPSTREAM_HTTP_ERROR``,
      so a redirect cannot send prompts to another host.
    """

    def __init__(self, max_response_bytes: int = MAX_RESPONSE_BYTES) -> None:
        self._max_response_bytes = max_response_bytes
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _RejectRedirects()
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> HttpResponse:
        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        details = {"method": method, "url": url}
        try:
            with self._opener.open(request, timeout=timeout) as response:
                return HttpResponse(
                    status=response.status,
                    body=self._read_limited(response),
                    headers=dict(response.headers.items()),
                )
        except urllib.error.HTTPError as exc:
            with exc:
                return HttpResponse(
                    status=exc.code,
                    body=self._read_limited(exc),
                    headers=dict(exc.headers.items()) if exc.headers else {},
                )
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise InferenceTimeoutError(
                    f"Request timed out after {timeout} s.", details=details
                ) from exc
            raise InferenceConnectionError(
                f"Could not connect to the inference server: {exc.reason}", details=details
            ) from exc
        except TimeoutError as exc:
            raise InferenceTimeoutError(
                f"Request timed out after {timeout} s.", details=details
            ) from exc
        except OSError as exc:
            raise InferenceConnectionError(
                f"Connection to the inference server failed: {exc}", details=details
            ) from exc

    def _read_limited(self, stream: "_Readable") -> bytes:
        data = stream.read(self._max_response_bytes + 1)
        if len(data) > self._max_response_bytes:
            raise ResponseTooLargeError(details={"limit_bytes": self._max_response_bytes})
        return data


class _Readable(Protocol):
    def read(self, amt: int, /) -> bytes: ...
