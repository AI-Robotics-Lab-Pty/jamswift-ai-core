import json
import struct
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ai_core.robot.errors import RobotProtocolError

PROTOCOL: Final = "jamswift.robot-bridge"
VERSION: Final = "0.1"
HEADER_BYTES: Final = 4
MAX_FRAME_BYTES: Final = 65536

_HEADER: Final = struct.Struct(">I")
_RESPONSE_KEYS: Final = frozenset(
    {"protocol", "version", "type", "request_id", "correlation_id", "ok", "payload", "error"}
)
_ERROR_KEYS: Final = frozenset({"code", "message", "details"})


class MessageType(StrEnum):
    COMMAND = "command"
    STOP = "stop"
    STATUS = "status"
    TELEMETRY = "telemetry"
    PING = "ping"


@dataclass(frozen=True, slots=True)
class BridgeError:
    code: str
    message: str
    details: dict[str, object]


@dataclass(frozen=True, slots=True)
class BridgeResponse:
    request_id: str
    correlation_id: str | None
    ok: bool
    payload: dict[str, object] | None
    error: BridgeError | None


def build_request(
    message_type: MessageType,
    *,
    request_id: str,
    correlation_id: str,
    ttl_ms: int,
    payload: dict[str, object],
) -> dict[str, object]:
    return {
        "protocol": PROTOCOL,
        "version": VERSION,
        "type": str(message_type),
        "request_id": request_id,
        "correlation_id": correlation_id,
        "ttl_ms": ttl_ms,
        "payload": payload,
    }


def encode_frame(message: dict[str, object]) -> bytes:
    body = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not 1 <= len(body) <= MAX_FRAME_BYTES:
        raise RobotProtocolError(
            "Outgoing Robot Bridge message exceeds the frame limit.",
            details={"limit_bytes": MAX_FRAME_BYTES},
        )
    return _HEADER.pack(len(body)) + body


def frame_length(header: bytes) -> int:
    (length,) = _HEADER.unpack(header)
    if not 1 <= length <= MAX_FRAME_BYTES:
        raise RobotProtocolError(
            "Robot Bridge sent an invalid frame length.", details={"limit_bytes": MAX_FRAME_BYTES}
        )
    return int(length)


def parse_response(body: bytes, *, expected_request_id: str) -> BridgeResponse:
    try:
        raw = json.loads(
            body.decode("utf-8"), parse_constant=_reject_constant, object_pairs_hook=_unique_keys
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise RobotProtocolError(
            "Robot Bridge sent malformed JSON.", details={"reason": type(exc).__name__}
        ) from exc
    if not isinstance(raw, dict) or set(raw) != _RESPONSE_KEYS:
        raise _invalid("envelope")
    if raw["protocol"] != PROTOCOL or raw["version"] != VERSION or raw["type"] != "response":
        raise _invalid("protocol")
    if raw["request_id"] != expected_request_id:
        raise _invalid("request_id")
    correlation = raw["correlation_id"]
    if correlation is not None and not isinstance(correlation, str):
        raise _invalid("correlation_id")
    ok = raw["ok"]
    if not isinstance(ok, bool):
        raise _invalid("ok")
    payload = raw["payload"]
    error = raw["error"]
    if ok:
        if not isinstance(payload, dict) or error is not None:
            raise _invalid("payload")
        return BridgeResponse(expected_request_id, correlation, True, payload, None)
    if payload is not None or not isinstance(error, dict) or set(error) != _ERROR_KEYS:
        raise _invalid("error")
    code, message, details = error["code"], error["message"], error["details"]
    if not isinstance(code, str) or not isinstance(message, str) or not isinstance(details, dict):
        raise _invalid("error")
    return BridgeResponse(
        expected_request_id, correlation, False, None, BridgeError(code, message, details)
    )


def _invalid(field: str) -> RobotProtocolError:
    return RobotProtocolError(
        "Robot Bridge sent a response that does not match protocol v0.1.",
        details={"field": field},
    )


def _reject_constant(name: str) -> object:
    raise ValueError(f"non-finite number {name}")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result
