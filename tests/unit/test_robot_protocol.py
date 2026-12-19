import json
from pathlib import Path

import pytest

from ai_core.common import AiCoreError, ErrorCode
from ai_core.robot.commands import RobotCommand
from ai_core.robot.protocol import (
    MAX_FRAME_BYTES,
    MessageType,
    build_request,
    encode_frame,
    frame_length,
    parse_response,
)

FIXTURES = Path(__file__).resolve().parents[1] / "contract" / "bridge_v0_1"


def _fixture(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def test_every_contract_fixture_is_present() -> None:
    names = sorted(path.stem for path in FIXTURES.glob("*.json"))
    assert len(names) == 13
    assert sum(name.startswith("request_") for name in names) == 6


@pytest.mark.parametrize(
    ("fixture", "message_type", "body"),
    [
        (
            "request_command_forward",
            MessageType.COMMAND,
            {"action": "forward", "linear_speed_mps": 0.05, "duration_ms": 1000},
        ),
        (
            "request_command_left",
            MessageType.COMMAND,
            {"action": "left", "angular_speed_radps": 0.5, "duration_ms": 1000},
        ),
        ("request_stop", MessageType.STOP, {}),
        ("request_status", MessageType.STATUS, {}),
        ("request_telemetry", MessageType.TELEMETRY, {}),
        ("request_ping", MessageType.PING, {}),
    ],
)
def test_requests_match_contract_fixtures(
    fixture: str, message_type: MessageType, body: dict[str, object]
) -> None:
    expected = _fixture(fixture)
    payload = RobotCommand.from_payload(body).to_payload() if body else {}
    built = build_request(
        message_type,
        request_id=str(expected["request_id"]),
        correlation_id=str(expected["correlation_id"]),
        ttl_ms=int(str(expected["ttl_ms"])),
        payload=payload,
    )
    assert built == expected


@pytest.mark.parametrize(
    "fixture",
    [
        "response_command_accepted",
        "response_stop",
        "response_status",
        "response_telemetry",
        "response_ping",
        "response_error_robot_busy",
        "response_error_invalid_message",
    ],
)
def test_responses_from_contract_fixtures_parse(fixture: str) -> None:
    raw = _fixture(fixture)
    response = parse_response(json.dumps(raw).encode(), expected_request_id=str(raw["request_id"]))
    assert response.ok is raw["ok"]
    if response.ok:
        assert response.payload == raw["payload"]
    else:
        assert response.error is not None
        assert response.error.code == raw["error"]["code"]


def _valid() -> dict[str, object]:
    return _fixture("response_ping")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(protocol="other"),
        lambda r: r.update(version="0.2"),
        lambda r: r.update(type="command"),
        lambda r: r.update(request_id="someone-else"),
        lambda r: r.update(ok="yes"),
        lambda r: r.update(extra=1),
        lambda r: r.pop("error"),
        lambda r: r.update(payload=None),
        lambda r: r.update(error={"code": "X", "message": "m", "details": {}}),
        lambda r: r.update(ok=False, payload=None, error={"code": "X"}),
        lambda r: r.update(
            ok=False, payload=None, error={"code": 1, "message": "m", "details": {}}
        ),
        lambda r: r.update(correlation_id=5),
    ],
)
def test_invalid_responses_are_protocol_errors(mutate: object) -> None:
    raw = _valid()
    assert callable(mutate)
    mutate(raw)
    with pytest.raises(AiCoreError) as info:
        parse_response(json.dumps(raw).encode(), expected_request_id="req-0006")
    assert info.value.code is ErrorCode.ROBOT_PROTOCOL_ERROR
    assert info.value.http_status == 502


@pytest.mark.parametrize(
    "body",
    [b"{", b"\xff\xfe", b"[]", b'{"a": NaN}', b'{"a": 1, "a": 2}', b"[" * 5000 + b"]" * 5000],
)
def test_malformed_json_is_protocol_error(body: bytes) -> None:
    with pytest.raises(AiCoreError) as info:
        parse_response(body, expected_request_id="x")
    assert info.value.code is ErrorCode.ROBOT_PROTOCOL_ERROR


def test_frame_encoding_uses_big_endian_length_prefix() -> None:
    frame = encode_frame({"a": 1})
    assert frame[:4] == len(b'{"a": 1}').to_bytes(4, "big")
    assert frame[4:] == b'{"a": 1}'


def test_oversized_outgoing_frame_is_refused() -> None:
    with pytest.raises(AiCoreError) as info:
        encode_frame({"a": "x" * MAX_FRAME_BYTES})
    assert info.value.code is ErrorCode.ROBOT_PROTOCOL_ERROR


def test_non_finite_numbers_are_never_encoded() -> None:
    with pytest.raises(ValueError, match="JSON compliant"):
        encode_frame({"a": float("nan")})


@pytest.mark.parametrize("length", [0, MAX_FRAME_BYTES + 1, 2**32 - 1])
def test_invalid_incoming_frame_lengths(length: int) -> None:
    with pytest.raises(AiCoreError) as info:
        frame_length(length.to_bytes(4, "big"))
    assert info.value.code is ErrorCode.ROBOT_PROTOCOL_ERROR


def test_maximum_frame_length_is_accepted() -> None:
    assert frame_length(MAX_FRAME_BYTES.to_bytes(4, "big")) == MAX_FRAME_BYTES
