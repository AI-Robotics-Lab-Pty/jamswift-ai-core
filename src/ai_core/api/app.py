import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Final
from urllib.parse import urlsplit

from ai_core import __version__
from ai_core.api.dto import (
    ChatRequestDTO,
    ChatResponseDTO,
    ErrorResponseDTO,
    ModelListDTO,
    TaskRequestDTO,
)
from ai_core.api.errors import (
    InvalidJsonError,
    MethodNotAllowedError,
    RouteNotFoundError,
)
from ai_core.api.security import RequestContext, build_context
from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError
from ai_core.inference.client import LocalInferenceClient
from ai_core.inference.errors import (
    IncompleteResponseError,
    InferenceError,
    InferenceTimeoutError,
)
from ai_core.router.admission import Holder, InferenceAdmission
from ai_core.router.errors import ModelSwitchNotAllowedError, TaskNotFoundError
from ai_core.router.service import TaskRouter

logger = logging.getLogger(__name__)

ROUTE_HEALTH: Final = "/health"
ROUTE_MODELS: Final = "/api/v1/models"
ROUTE_CHAT: Final = "/api/v1/chat"
ROUTE_TASKS: Final = "/api/v1/tasks"
ROUTE_TASK: Final = "/api/v1/tasks/{task_id}"
ROUTE_ROUTER_STATUS: Final = "/api/v1/router/status"

PRIORITY_ROUTES: Final = frozenset({ROUTE_HEALTH, ROUTE_ROUTER_STATUS})

TASK_ID_PATTERN: Final = re.compile(r"task_[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class ApiResponse:
    status: int
    payload: dict[str, object]
    headers: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_error(
        cls, error: AiCoreError, headers: Mapping[str, str] | None = None
    ) -> "ApiResponse":
        return cls(
            status=int(error.http_status),
            payload=ErrorResponseDTO.from_error(error).to_dict(),
            headers=dict(headers or {}),
        )

    def with_headers(self, extra: Mapping[str, str]) -> "ApiResponse":
        return ApiResponse(self.status, self.payload, {**self.headers, **extra})


@dataclass(frozen=True, slots=True)
class ApiRequest:
    method: str
    route: str
    body: bytes
    context: RequestContext
    params: Mapping[str, str]
    authorization: str | None


Handler = Callable[[ApiRequest], ApiResponse]


class InferenceApi:
    def __init__(
        self,
        client: LocalInferenceClient,
        *,
        admission: InferenceAdmission,
        router: TaskRouter,
        allow_model_switch: bool,
    ) -> None:
        self._client = client
        self._admission = admission
        self._router = router
        self._allow_model_switch = allow_model_switch
        self._priority_routes: set[str] = set(PRIORITY_ROUTES)
        self._routes: dict[str, dict[str, Handler]] = {
            ROUTE_HEALTH: {"GET": self._health},
            ROUTE_MODELS: {"GET": self._models},
            ROUTE_CHAT: {"POST": self._chat},
            ROUTE_TASKS: {"POST": self._submit_task},
            ROUTE_TASK: {"GET": self._get_task},
            ROUTE_ROUTER_STATUS: {"GET": self._router_status},
        }

    def register(self, route: str, methods: Mapping[str, Handler], *, priority: bool) -> None:
        self._routes[route] = dict(methods)
        if priority:
            self._priority_routes.add(route)

    @property
    def priority_routes(self) -> frozenset[str]:
        return frozenset(self._priority_routes)

    @staticmethod
    def route_of(path: str) -> str:
        route_path = _normalize_path(path)
        if route_path.startswith(ROUTE_TASKS + "/"):
            return ROUTE_TASK
        return route_path

    def handle(
        self,
        method: str,
        path: str,
        body: bytes,
        *,
        context: RequestContext | None = None,
        authorization: str | None = None,
    ) -> ApiResponse:
        ctx = context if context is not None else build_context(None, None)
        route_path = _normalize_path(path)
        response = self._dispatch(method, route_path, body, ctx, authorization)
        logger.info(
            "request method=%s route=%s status=%s request_id=%s correlation_id=%s",
            method,
            self.route_of(route_path),
            response.status,
            ctx.request_id,
            ctx.correlation_id,
        )
        return response.with_headers(ctx.response_headers())

    def _dispatch(
        self,
        method: str,
        route_path: str,
        body: bytes,
        ctx: RequestContext,
        authorization: str | None,
    ) -> ApiResponse:
        try:
            route, params = self._resolve(route_path)
            methods = self._routes[route]
            handler = methods.get(method.upper())
            if handler is None:
                allowed = ", ".join(sorted(methods))
                return ApiResponse.from_error(
                    MethodNotAllowedError(details={"method": method, "allowed": sorted(methods)}),
                    headers={"Allow": allowed},
                )
            return handler(ApiRequest(method.upper(), route, body, ctx, params, authorization))
        except AiCoreError as error:
            logger.info(
                "request rejected route=%s code=%s request_id=%s",
                route_path,
                error.code,
                ctx.request_id,
            )
            return ApiResponse.from_error(error)
        except Exception:
            logger.exception("unhandled error route=%s request_id=%s", route_path, ctx.request_id)
            return ApiResponse.from_error(AiCoreError())

    def _resolve(self, route_path: str) -> tuple[str, dict[str, str]]:
        if route_path in self._routes and route_path != ROUTE_TASK:
            return route_path, {}
        if route_path.startswith(ROUTE_TASKS + "/"):
            task_id = route_path[len(ROUTE_TASKS) + 1 :]
            if not TASK_ID_PATTERN.fullmatch(task_id):
                raise TaskNotFoundError(details={"reason": "malformed task id"})
            return ROUTE_TASK, {"task_id": task_id}
        raise RouteNotFoundError(details={"path": route_path})

    def _health(self, _request: ApiRequest) -> ApiResponse:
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
            {
                "status": status,
                "version": __version__,
                "upstream": upstream,
                "inference_admission": str(self._admission.state),
            },
        )

    def _models(self, _request: ApiRequest) -> ApiResponse:
        return ApiResponse(
            HTTPStatus.OK, ModelListDTO.from_domain(self._client.list_models()).to_dict()
        )

    def _chat(self, api_request: ApiRequest) -> ApiResponse:
        request = ChatRequestDTO.from_payload(decode_json_body(api_request.body))
        lease = self._admission.try_acquire(
            Holder.CHAT,
            api_request.context.request_id,
            queued_tasks=self._router.pending_count(),
        )
        try:
            if not self._allow_model_switch:
                self._ensure_loaded(request.model or self._client.config.model)
            result = self._client.chat(
                request.to_messages(),
                model=request.model,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
                require_complete=request.require_complete,
            )
        except InferenceTimeoutError:
            self._admission.release_ambiguous(lease, ErrorCode.UPSTREAM_TIMEOUT.value)
            logger.warning(
                "inference admission entered recovering state request_id=%s reason=%s",
                api_request.context.request_id,
                ErrorCode.UPSTREAM_TIMEOUT.value,
            )
            raise
        except IncompleteResponseError as error:
            details = dict(error.details)
            details["partial_result"] = ChatResponseDTO.from_domain(error.result).to_dict()
            dto = ErrorResponseDTO(code=str(error.code), message=error.message, details=details)
            return ApiResponse(int(error.http_status), dto.to_dict())
        finally:
            self._admission.release(lease)
        return ApiResponse(HTTPStatus.OK, ChatResponseDTO.from_domain(result).to_dict())

    def _ensure_loaded(self, model: str | None) -> None:
        if model is None:
            return
        loaded = {info.id for info in self._client.list_models() if info.is_loaded}
        if model not in loaded:
            raise ModelSwitchNotAllowedError(details={"model": model})

    def _submit_task(self, api_request: ApiRequest) -> ApiResponse:
        dto = TaskRequestDTO.from_payload(
            decode_json_body(api_request.body),
            max_input_chars=self._router.config.max_input_chars,
        )
        view = self._router.submit(dto.to_domain(api_request.context.correlation_id))
        return ApiResponse(
            HTTPStatus.ACCEPTED, view, headers={"Location": f"{ROUTE_TASKS}/{view['task_id']}"}
        )

    def _get_task(self, api_request: ApiRequest) -> ApiResponse:
        return ApiResponse(HTTPStatus.OK, self._router.get(api_request.params["task_id"]))

    def _router_status(self, _request: ApiRequest) -> ApiResponse:
        return ApiResponse(HTTPStatus.OK, self._router.status())


def _normalize_path(path: str) -> str:
    route = urlsplit(path).path or "/"
    return route.rstrip("/") or "/"


def decode_json_body(body: bytes) -> object:
    if not body.strip():
        raise InvalidJsonError("Request body is empty; a JSON object is required.")
    try:
        return json.loads(body.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise InvalidJsonError(details={"reason": str(exc)}) from exc


def _reject_constant(name: str) -> object:
    raise ValueError(f"Non-finite number {name} is not allowed")
