import logging
import threading
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError
from ai_core.inference.client import LocalInferenceClient
from ai_core.inference.errors import InferenceTimeoutError, ModelNotFoundError
from ai_core.inference.models import ChatResult, CompletionStatus
from ai_core.router.admission import AdmissionState, Holder, InferenceAdmission
from ai_core.router.config import RouterConfig
from ai_core.router.errors import (
    InferenceRecoveringError,
    QueueFullError,
    RouterError,
    ShuttingDownError,
    TaskNotFoundError,
)
from ai_core.router.models import (
    Escalation,
    Route,
    TaskRecord,
    TaskRequest,
    TaskStatus,
)
from ai_core.router.policy import RoutingPolicy
from ai_core.router.views import task_to_dict

logger = logging.getLogger(__name__)

IDLE_WAIT_S: Final = 0.5

_INCOMPLETE_REASONS: Final = {
    CompletionStatus.TRUNCATED: ErrorCode.TRUNCATED_RESPONSE,
    CompletionStatus.EMPTY: ErrorCode.EMPTY_RESPONSE,
    CompletionStatus.INCOMPLETE: ErrorCode.INCOMPLETE_RESPONSE,
}

_METRIC_NAMES: Final = (
    "submitted",
    "rejected_queue_full",
    "rejected_recovering",
    "rejected_shutting_down",
    "started",
    "succeeded",
    "failed",
    "expired",
    "timed_out",
    "needs_human",
    "cancelled",
    "evicted",
    "prompt_tokens_total",
    "completion_tokens_total",
)


@dataclass(slots=True)
class _Outcome:
    status: TaskStatus
    result: ChatResult | None = None
    error: dict[str, object] | None = None
    escalation: Escalation | None = None
    ambiguous: bool = False


@dataclass(slots=True)
class _Metrics:
    counters: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_METRIC_NAMES, 0))
    inference_latency_ms_total: float = 0.0
    last_latency_ms: float | None = None

    def add(self, name: str, amount: int = 1) -> None:
        self.counters[name] += amount

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = dict(self.counters)
        data["inference_latency_ms_total"] = round(self.inference_latency_ms_total, 3)
        data["last_latency_ms"] = (
            round(self.last_latency_ms, 3) if self.last_latency_ms is not None else None
        )
        return data


def new_task_id() -> str:
    return f"task_{uuid.uuid4().hex}"


class TaskRouter:
    def __init__(
        self,
        client: LocalInferenceClient,
        config: RouterConfig,
        admission: InferenceAdmission,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        id_factory: Callable[[], str] = new_task_id,
    ) -> None:
        self._client = client
        self._config = config
        self._admission = admission
        self._policy = RoutingPolicy(config.routes)
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._id_factory = id_factory
        self._lock = threading.Lock()
        self._queue: deque[str] = deque()
        self._tasks: dict[str, TaskRecord] = {}
        self._finished: OrderedDict[str, None] = OrderedDict()
        self._current: str | None = None
        self._accepting = True
        self._metrics = _Metrics()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        admission.add_release_listener(self._wake.set)

    @property
    def config(self) -> RouterConfig:
        return self._config

    def submit(self, request: TaskRequest) -> dict[str, object]:
        if request.input_chars > self._config.max_input_chars:
            raise AiCoreError(
                f"Task input exceeds {self._config.max_input_chars} characters.",
                code=ErrorCode.INVALID_REQUEST,
                details={"field": "instructions"},
            )
        with self._lock:
            now = self._monotonic()
            self._sweep(now)
            if not self._accepting:
                self._metrics.add("rejected_shutting_down")
                raise ShuttingDownError()
            if self._admission.state is AdmissionState.RECOVERING:
                self._metrics.add("rejected_recovering")
                raise InferenceRecoveringError()
            if len(self._queue) >= self._config.queue_max_size:
                self._metrics.add("rejected_queue_full")
                raise QueueFullError(details={"capacity": self._config.queue_max_size})
            wall = self._wall_clock()
            record = TaskRecord(
                task_id=self._id_factory(),
                request=request,
                task_type=request.task_type,
                correlation_id=request.correlation_id,
                input_chars=request.input_chars,
                route=self._policy.route(request.task_type),
                status=TaskStatus.QUEUED,
                created_at=wall,
                created_mono=now,
                queue_deadline_mono=now + self._config.queue_ttl_s,
                queue_expires_at=wall + self._config.queue_ttl_s,
            )
            self._tasks[record.task_id] = record
            self._queue.append(record.task_id)
            self._metrics.add("submitted")
            view = task_to_dict(record)
        logger.info(
            "task submitted task_id=%s correlation_id=%s task_type=%s input_chars=%d",
            record.task_id,
            record.correlation_id,
            record.task_type,
            record.input_chars,
        )
        self._wake.set()
        return view

    def get(self, task_id: str) -> dict[str, object]:
        with self._lock:
            self._sweep(self._monotonic())
            record = self._tasks.get(task_id)
            if record is None:
                raise TaskNotFoundError(details={"task_id": task_id})
            return task_to_dict(record)

    def pending_count(self) -> int:
        with self._lock:
            self._sweep(self._monotonic())
            return len(self._queue)

    def status(self) -> dict[str, object]:
        with self._lock:
            self._sweep(self._monotonic())
            config = self._config
            return {
                "state": "running" if self._accepting else "shutting_down",
                "worker": {
                    "alive": self._thread is not None and self._thread.is_alive(),
                    "current_task_id": self._current,
                },
                "admission": self._admission.snapshot().to_dict(),
                "queue": {
                    "size": len(self._queue),
                    "capacity": config.queue_max_size,
                    "ttl_s": config.queue_ttl_s,
                },
                "retention": {
                    "stored": len(self._finished),
                    "capacity": config.result_retention_max,
                    "ttl_s": config.result_ttl_s,
                },
                "policy": {
                    "allow_model_switch": config.allow_model_switch,
                    "routes": {
                        str(task_type): {"model": route.model, "max_tokens": route.max_tokens}
                        for task_type, route in self._policy.routes.items()
                    },
                },
                "limits": {
                    "max_input_chars": config.max_input_chars,
                    "max_result_chars": config.max_result_chars,
                    "task_timeout_s": config.task_timeout_s,
                    "memory_bound_chars": config.memory_bound_chars(),
                },
                "metrics": self._metrics.to_dict(),
            }

    def process_next(self) -> bool:
        with self._lock:
            self._sweep(self._monotonic())
            if not self._queue or not self._accepting:
                return False
            task_id = self._queue[0]
        try:
            lease = self._admission.try_acquire(Holder.TASK, task_id)
        except RouterError:
            return False
        record: TaskRecord | None = None
        request: TaskRequest | None = None
        with self._lock:
            if self._queue and self._queue[0] == task_id and self._accepting:
                self._queue.popleft()
                record = self._tasks[task_id]
                record.status = TaskStatus.RUNNING
                record.started_at = self._wall_clock()
                self._current = task_id
                self._metrics.add("started")
                request = record.request
        if record is None or request is None:
            self._admission.release(lease)
            return False
        logger.info("task started task_id=%s model=%s", task_id, record.route.model)
        outcome = self._execute(request, record.route)
        if outcome.ambiguous:
            self._admission.release_ambiguous(lease, ErrorCode.UPSTREAM_TIMEOUT.value)
            logger.warning(
                "inference admission entered recovering state task_id=%s reason=%s",
                task_id,
                ErrorCode.UPSTREAM_TIMEOUT.value,
            )
        with self._lock:
            self._finish(record, outcome)
            self._current = None
        if not outcome.ambiguous:
            self._admission.release(lease)
        logger.info("task finished task_id=%s status=%s", task_id, outcome.status)
        return True

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="task-router-worker", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        with self._lock:
            self._accepting = False
            while self._queue:
                record = self._tasks[self._queue.popleft()]
                self._finish(
                    record,
                    _Outcome(
                        TaskStatus.CANCELLED,
                        error=ShuttingDownError().to_dict(),
                    ),
                )
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(self._config.shutdown_grace_s)
            if self._thread.is_alive():
                logger.warning(
                    "task router worker still running after the shutdown grace period; "
                    "the running inference is abandoned"
                )

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                if self.process_next():
                    continue
            except Exception:
                logger.exception("task router worker iteration failed")
            self._wake.wait(IDLE_WAIT_S)

    def _execute(self, request: TaskRequest, route: Route) -> _Outcome:
        try:
            if not self._config.allow_model_switch:
                blocked = self._model_blocked(route.model)
                if blocked is not None:
                    return blocked
            result = self._client.chat(
                self._policy.messages(request),
                model=route.model,
                max_tokens=route.max_tokens,
                require_complete=False,
            )
        except InferenceTimeoutError as error:
            return _Outcome(
                TaskStatus.TIMED_OUT,
                error=error.to_dict(),
                escalation=Escalation(
                    reason=ErrorCode.UPSTREAM_TIMEOUT.value,
                    message="The inference request timed out; the upstream computation may "
                    "still be running. Inference is blocked until a human verifies the server.",
                ),
                ambiguous=True,
            )
        except ModelNotFoundError as error:
            return _needs_human(ErrorCode.MODEL_NOT_FOUND.value, error.message, route.model)
        except AiCoreError as error:
            return _Outcome(TaskStatus.FAILED, error=error.to_dict())
        except Exception:
            logger.exception("unexpected error while executing a task")
            return _Outcome(TaskStatus.FAILED, error=AiCoreError().to_dict())
        if not result.is_complete:
            reason = _INCOMPLETE_REASONS[result.status]
            return _Outcome(
                TaskStatus.NEEDS_HUMAN,
                escalation=Escalation(
                    reason=reason.value,
                    message="The model response is incomplete and was not accepted.",
                    details={
                        "model": result.model,
                        "finish_reason": result.finish_reason,
                        "completion_tokens": result.usage.completion_tokens,
                    },
                ),
            )
        if len(result.content) > self._config.max_result_chars:
            return _Outcome(
                TaskStatus.NEEDS_HUMAN,
                escalation=Escalation(
                    reason="RESULT_TOO_LARGE",
                    message="The model response exceeds the retained result limit.",
                    details={
                        "content_chars": len(result.content),
                        "limit_chars": self._config.max_result_chars,
                    },
                ),
            )
        return _Outcome(TaskStatus.SUCCEEDED, result=result)

    def _model_blocked(self, model: str) -> _Outcome | None:
        models = self._client.list_models()
        if model not in {info.id for info in models}:
            return _needs_human(ErrorCode.MODEL_NOT_FOUND.value, "Model not available.", model)
        if model not in {info.id for info in models if info.is_loaded}:
            return _needs_human(
                "MODEL_NOT_LOADED",
                "The routed model is not loaded and model switching is disabled.",
                model,
            )
        return None

    def _finish(self, record: TaskRecord, outcome: _Outcome) -> None:
        record.status = outcome.status
        record.result = outcome.result
        record.error = outcome.error
        record.escalation = outcome.escalation
        record.finished_at = self._wall_clock()
        record.finished_mono = self._monotonic()
        record.request = None
        self._metrics.add(str(outcome.status))
        if outcome.result is not None:
            usage = outcome.result.usage
            self._metrics.add("prompt_tokens_total", usage.prompt_tokens or 0)
            self._metrics.add("completion_tokens_total", usage.completion_tokens or 0)
            self._metrics.inference_latency_ms_total += outcome.result.latency_ms
            self._metrics.last_latency_ms = outcome.result.latency_ms
        self._finished[record.task_id] = None
        self._enforce_retention(record.finished_mono)

    def _sweep(self, now: float) -> None:
        expired = [
            task_id for task_id in self._queue if self._tasks[task_id].queue_deadline_mono <= now
        ]
        for task_id in expired:
            self._queue.remove(task_id)
            record = self._tasks[task_id]
            self._finish(
                record,
                _Outcome(
                    TaskStatus.EXPIRED,
                    error={
                        "code": "TASK_EXPIRED",
                        "message": "The task waited in the queue longer than its TTL.",
                        "details": {"queue_ttl_s": self._config.queue_ttl_s},
                    },
                ),
            )
        self._enforce_retention(now)

    def _enforce_retention(self, now: float) -> None:
        while self._finished:
            oldest = next(iter(self._finished))
            record = self._tasks[oldest]
            too_many = len(self._finished) > self._config.result_retention_max
            finished_mono = record.finished_mono if record.finished_mono is not None else now
            too_old = now - finished_mono >= self._config.result_ttl_s
            if not (too_many or too_old):
                break
            del self._finished[oldest]
            del self._tasks[oldest]
            self._metrics.add("evicted")


def _needs_human(reason: str, message: str, model: str) -> _Outcome:
    return _Outcome(
        TaskStatus.NEEDS_HUMAN,
        escalation=Escalation(reason=reason, message=message, details={"model": model}),
    )
