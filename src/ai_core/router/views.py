from dataclasses import asdict
from datetime import UTC, datetime

from ai_core.router.models import TaskRecord


def iso_utc(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    moment = datetime.fromtimestamp(timestamp, tz=UTC)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def task_to_dict(record: TaskRecord) -> dict[str, object]:
    result: dict[str, object] | None = None
    if record.result is not None:
        result = {
            "content": record.result.content,
            "model": record.result.model,
            "finish_reason": record.result.finish_reason,
            "usage": asdict(record.result.usage),
            "timings": asdict(record.result.timings),
            "latency_ms": round(record.result.latency_ms, 3),
        }
    escalation: dict[str, object] | None = None
    if record.escalation is not None:
        escalation = {
            "reason": record.escalation.reason,
            "message": record.escalation.message,
            "details": dict(record.escalation.details),
        }
    return {
        "task_id": record.task_id,
        "correlation_id": record.correlation_id,
        "task_type": str(record.task_type),
        "status": str(record.status),
        "created_at": iso_utc(record.created_at),
        "queue_expires_at": iso_utc(record.queue_expires_at),
        "started_at": iso_utc(record.started_at),
        "finished_at": iso_utc(record.finished_at),
        "input_chars": record.input_chars,
        "route": {"model": record.route.model, "max_tokens": record.route.max_tokens},
        "result": result,
        "error": dict(record.error) if record.error is not None else None,
        "escalation": escalation,
    }
