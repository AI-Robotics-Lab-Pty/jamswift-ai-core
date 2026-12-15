from pathlib import Path

import pytest

from jamswift_ai_core.api import __main__ as entrypoint
from jamswift_ai_core.api.server import DEFAULT_API_HOST, DEFAULT_API_PORT


class FakeServer:
    def __init__(self) -> None:
        self.served = False
        self.closed = False

    def serve_forever(self) -> None:
        self.served = True

    def server_close(self) -> None:
        self.closed = True


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    calls: dict[str, object] = {}

    def fake_create_server(api: object, *, host: str, port: int) -> FakeServer:
        server = FakeServer()
        calls.update(api=api, host=host, port=port, server=server)
        return server

    monkeypatch.setattr(entrypoint, "create_server", fake_create_server)
    return calls


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_starts_with_defaults_without_env_file(workdir: Path, started: dict[str, object]) -> None:
    environ: dict[str, str] = {}
    assert entrypoint.main([], environ) == 0
    assert started["host"] == DEFAULT_API_HOST
    assert started["port"] == DEFAULT_API_PORT
    server = started["server"]
    assert isinstance(server, FakeServer)
    assert server.served
    assert server.closed


def test_loads_default_env_file_from_working_directory(
    workdir: Path, started: dict[str, object]
) -> None:
    (workdir / ".env").write_text("JAMSWIFT_API_PORT=8123\nJAMSWIFT_LLM_MAX_TOKENS=512\n")
    environ: dict[str, str] = {}
    assert entrypoint.main([], environ) == 0
    assert started["port"] == 8123
    assert environ["JAMSWIFT_LLM_MAX_TOKENS"] == "512"


def test_environment_variables_take_precedence_over_env_file(
    workdir: Path, started: dict[str, object]
) -> None:
    (workdir / ".env").write_text("JAMSWIFT_API_PORT=8123\n")
    assert entrypoint.main([], {"JAMSWIFT_API_PORT": "8200"}) == 0
    assert started["port"] == 8200


def test_command_line_takes_precedence_over_environment(
    workdir: Path, started: dict[str, object]
) -> None:
    assert entrypoint.main(["--port", "8300"], {"JAMSWIFT_API_PORT": "8200"}) == 0
    assert started["port"] == 8300


def test_custom_env_file(workdir: Path, started: dict[str, object]) -> None:
    custom = workdir / "lab.env"
    custom.write_text("JAMSWIFT_API_PORT=8400\n")
    assert entrypoint.main(["--env-file", str(custom)], {}) == 0
    assert started["port"] == 8400


def test_missing_custom_env_file_fails_startup(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    assert entrypoint.main(["--env-file", str(workdir / "missing.env")], {}) == 2
    assert "INVALID_CONFIG" in capsys.readouterr().err
    assert not started


def test_malformed_env_file_fails_startup_without_leaking_values(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    (workdir / ".env").write_text('JAMSWIFT_LLM_MODEL="secret-model-name\n')
    assert entrypoint.main([], {}) == 2
    err = capsys.readouterr().err
    assert "INVALID_CONFIG" in err
    assert "secret-model-name" not in err
    assert not started


@pytest.mark.parametrize("port", ["abc", "0", "70000", "-1"])
def test_invalid_port_variable_fails_startup(
    workdir: Path,
    started: dict[str, object],
    capsys: pytest.CaptureFixture[str],
    port: str,
) -> None:
    assert entrypoint.main([], {"JAMSWIFT_API_PORT": port}) == 2
    assert "JAMSWIFT_API_PORT" in capsys.readouterr().err
    assert not started


def test_invalid_inference_setting_from_env_file_fails_startup(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    (workdir / ".env").write_text("JAMSWIFT_LLM_BASE_URL=http://example.com/v1\n")
    assert entrypoint.main([], {}) == 2
    assert "INVALID_CONFIG" in capsys.readouterr().err
    assert not started
