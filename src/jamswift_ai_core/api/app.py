"""Framework-independent request handling for the local inference API.

:class:`InferenceApi` maps ``(method, path, body)`` to an :class:`ApiResponse`, so
routing, validation and error mapping are testable without opening sockets.
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from urllib.parse import urlsplit

from jamswift_ai_core import __version__
from jamswift_ai_core.api.dto import (
    ChatRequestDTO,
    ChatResponseDTO,
    ErrorResponseDTO,
    ModelListDTO,
)
from jamswift_ai_core.api.errors import (
    InvalidJsonError,
    MethodNotAllowedError,
    RouteNotFoundError,
)
from jamswift_ai_core.common.exceptions import JamSwiftError
from jamswift_ai_core.inference.client import LocalInferenceClient
from jamswift_ai_core.inference.errors import IncompleteResponseError, InferenceError

logger = logging.getLogger(__name__)

ROUTE_HEALTH = "/health"
ROUTE_MODELS = "/api/v1/models"
ROUTE_CHAT = "/api/v1/chat"

Handler = Callable[[bytes], "ApiResponse"]


@dataclass(frozen=True, slots=True)
class ApiResponse:
    status: int
    payload: dict[str, object]
    headers: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_error(
        cls, error: JamSwiftError, headers: Mapping[str, str] | None = None
    ) -> "ApiResponse":
        return cls(
            status=int(error.http_status),
            payload=ErrorResponseDTO.from_error(error).to_dict(),
            headers=dict(headers or {}),
        )


class InferenceApi:
    """Routes local API requests to a :class:`LocalInferenceClient`.

    Routes:
        ``GET  /health``         API status and upstream reachability.
        ``GET  /api/v1/models``  Models advertised by the inference server.
        ``POST /api/v1/chat``    Chat completion (see :class:`ChatRequestDTO`).
    """

    def __init__(self, client: LocalInferenceClient) -> None:
        self._client = client
        self._routes: dict[str, dict[str, Handler]] = {
            ROUTE_HEALTH: {"GET": self._health},
            ROUTE_MODELS: {"GET": self._models},
            ROUTE_CHAT: {"POST": self._chat},
        }

    def handle(self, method: str, path: str, body: bytes) -> ApiResponse:
        route_path = _normalize_path(path)
        try:
            methods = self._routes.get(route_path)
            if methods is None:
                raise RouteNotFoundError(details={"path": route_path})
            handler = methods.get(method.upper())
            if handler is None:
                allowed = ", ".join(sorted(methods))
                return ApiResponse.from_error(
                    MethodNotAllowedError(details={"method": method, "allowed": sorted(methods)}),
                    headers={"Allow": allowed},
                )
            return handler(body)
        except JamSwiftError as error:
            logger.info("%s %s -> %s", method, route_path, error.code)
            return ApiResponse.from_error(error)
        except Exception:
            logger.exception("Unhandled error for %s %s", method, route_path)
            return ApiResponse.from_error(JamSwiftError())

    def _health(self, _body: bytes) -> ApiResponse:
        upstream: dict[str, object] = {"base_url": self._client.config.base_url}
        try:
            models = self._client.list_models()
        except InferenceError as error:
            upstream.update(reachable=False, error=error.to_dict())
            status = "degraded"
        else:
            upstream.update(
                reachable=True,
                loaded_models=[model.id for model in models if model.is_loaded],
            )
            status = "ok"
        return ApiResponse(
            HTTPStatus.OK,
            {"status": status, "version": __version__, "upstream": upstream},
        )

    def _models(self, _body: bytes) -> ApiResponse:
        return ApiResponse(
            HTTPStatus.OK, ModelListDTO.from_domain(self._client.list_models()).to_dict()
        )

    def _chat(self, body: bytes) -> ApiResponse:
        request = ChatRequestDTO.from_payload(_decode_json_body(body))
        try:
            result = self._client.chat(
                request.to_messages(),
                model=request.model,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
                require_complete=request.require_complete,
            )
        except IncompleteResponseError as error:
            # Expose the partial output for inspection, clearly marked as an error.
            details = dict(error.details)
            details["partial_result"] = ChatResponseDTO.from_domain(error.result).to_dict()
            dto = ErrorResponseDTO(code=str(error.code), message=error.message, details=details)
            return ApiResponse(int(error.http_status), dto.to_dict())
        return ApiResponse(HTTPStatus.OK, ChatResponseDTO.from_domain(result).to_dict())


def _normalize_path(path: str) -> str:
    route = urlsplit(path).path or "/"
    return route.rstrip("/") or "/"


def _decode_json_body(body: bytes) -> object:
    if not body.strip():
        raise InvalidJsonError("Request body is empty; a JSON object is required.")
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise InvalidJsonError(details={"reason": str(exc)}) from exc
