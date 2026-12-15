"""End-to-end HTTP tests of the API server with a fake inference transport."""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest

from helpers import FakeTransport, chat_payload, make_config, models_payload
from jamswift_ai_core.api import InferenceApi, create_server
from jamswift_ai_core.common import ErrorCode, JamSwiftError
from jamswift_ai_core.inference import LocalInferenceClient


@pytest.fixture
def fake() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def api_url(fake: FakeTransport) -> Iterator[str]:
    server = create_server(
        InferenceApi(LocalInferenceClient(make_config(), transport=fake)),
        "127.0.0.1",
        0,
        max_request_bytes=256,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _call(
    url: str, method: str = "GET", body: bytes | None = None
) -> tuple[int, dict[str, object], dict[str, str]]:
    request = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read()), dict(error.headers)


def test_health(api_url: str, fake: FakeTransport) -> None:
    fake.add_json(models_payload())
    status, payload, headers = _call(f"{api_url}/health")
    assert status == 200
    assert payload["status"] == "ok"
    assert headers["Content-Type"] == "application/json; charset=utf-8"


def test_chat_round_trip(api_url: str, fake: FakeTransport) -> None:
    fake.add_json(models_payload()).add_json(chat_payload("¡Hola!"))
    status, payload, _ = _call(f"{api_url}/api/v1/chat", "POST", b'{"prompt": "Hola"}')
    assert status == 200
    assert payload["content"] == "¡Hola!"


def test_payload_too_large(api_url: str) -> None:
    body = json.dumps({"prompt": "x" * 1000}).encode()
    status, payload, _ = _call(f"{api_url}/api/v1/chat", "POST", body)
    assert status == 413
    assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_method_not_allowed_has_allow_header(api_url: str) -> None:
    status, payload, headers = _call(f"{api_url}/api/v1/models", "DELETE")
    assert status == 405
    assert headers["Allow"] == "GET"
    assert payload["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_non_loopback_bind_is_refused(fake: FakeTransport) -> None:
    api = InferenceApi(LocalInferenceClient(make_config(), transport=fake))
    with pytest.raises(JamSwiftError) as info:
        create_server(api, "0.0.0.0", 0)
    assert info.value.code is ErrorCode.INVALID_CONFIG
