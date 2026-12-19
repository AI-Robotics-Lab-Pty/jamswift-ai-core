from pathlib import Path

import pytest

from ai_core.api import __main__ as entrypoint
from helpers import TEST_ENV, env_file_text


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

    def fake_create_server(
        api: object, *, host: str, port: int, max_concurrent_requests: int
    ) -> FakeServer:
        server = FakeServer()
        calls.update(
            api=api,
            host=host,
            port=port,
            server=server,
            max_concurrent_requests=max_concurrent_requests,
        )
        return server

    monkeypatch.setattr(entrypoint, "create_server", fake_create_server)
    return calls


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def write_env(directory: Path, overrides: dict[str, str] | None = None, *, drop: str = "") -> Path:
    env = {key: value for key, value in {**TEST_ENV, **(overrides or {})}.items() if key != drop}
    path = directory / ".env"
    path.write_text(env_file_text(env))
    return path


def test_starts_with_values_from_default_env_file(
    workdir: Path, started: dict[str, object]
) -> None:
    write_env(workdir, {"API_PORT": "8123"})
    assert entrypoint.main([]) == 0
    assert started["host"] == "127.0.0.1"
    assert started["port"] == 8123
    server = started["server"]
    assert isinstance(server, FakeServer)
    assert server.served
    assert server.closed


def test_env_file_wins_over_process_environment(
    workdir: Path, started: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    write_env(workdir, {"API_PORT": "8123"})
    monkeypatch.setenv("API_PORT", "9999")
    assert entrypoint.main([]) == 0
    assert started["port"] == 8123


def test_concurrency_limit_comes_from_env_file(workdir: Path, started: dict[str, object]) -> None:
    write_env(workdir, {"API_MAX_CONCURRENT_REQUESTS": "5"})
    assert entrypoint.main([]) == 0
    assert started["max_concurrent_requests"] == 5


@pytest.mark.parametrize(
    "argv",
    [["--port", "8300"], ["--env-file", "lab.env"], ["--log-level", "DEBUG"], ["extra"]],
)
def test_command_line_options_are_rejected(
    workdir: Path,
    started: dict[str, object],
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    write_env(workdir)
    assert entrypoint.main(argv) == 2
    assert "command-line options are not supported" in capsys.readouterr().err
    assert not started


def test_process_arguments_are_rejected(
    workdir: Path,
    started: dict[str, object],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_env(workdir)
    monkeypatch.setattr("sys.argv", ["ai_core.api", "--env-file", "other.env"])
    assert entrypoint.main() == 2
    assert "command-line options are not supported" in capsys.readouterr().err
    assert not started


def test_missing_default_env_file_fails_startup_listing_every_variable(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "Environment file not found" in err
    for name in TEST_ENV:
        assert name in err
    assert not started


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("API_MAX_CONCURRENT_REQUESTS", "1"),
        ("API_MAX_CONCURRENT_REQUESTS", "65"),
        ("API_ALLOW_MODEL_SWITCH", "maybe"),
        ("API_LOG_LEVEL", "TRACE"),
        ("ROUTER_QUEUE_MAX_SIZE", "0"),
        ("ROUTER_QUEUE_TTL_S", "nan"),
        ("ROUTER_TASK_TIMEOUT_S", "inf"),
        ("ROUTER_MAX_TOKENS_CODING", "16385"),
        ("ROUTER_ALLOW_MODEL_SWITCH", "2"),
    ],
)
def test_invalid_new_settings_fail_startup_without_values(
    workdir: Path,
    started: dict[str, object],
    capsys: pytest.CaptureFixture[str],
    name: str,
    value: str,
) -> None:
    write_env(workdir, {name: value})
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "INVALID_CONFIG" in err
    assert name in err
    assert f"[{value}]" not in err
    assert not started


@pytest.mark.parametrize("name", list(TEST_ENV))
def test_each_missing_variable_fails_startup(
    workdir: Path,
    started: dict[str, object],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    write_env(workdir, drop=name)
    monkeypatch.setenv(name, TEST_ENV[name] or "x")
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "Missing required variables" in err
    assert name in err
    assert not started


def test_all_missing_variables_are_reported_together(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    (workdir / ".env").write_text("LLM_MODEL=\n")
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    for name in TEST_ENV:
        if name != "LLM_MODEL":
            assert name in err
    assert not started


def test_malformed_env_file_fails_startup_without_leaking_values(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    (workdir / ".env").write_text('LLM_MODEL="secret-model-name\n')
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "INVALID_CONFIG" in err
    assert "secret-model-name" not in err
    assert not started


@pytest.mark.parametrize("port", ["abc", "0", "70000", "-1"])
def test_invalid_port_fails_startup(
    workdir: Path,
    started: dict[str, object],
    capsys: pytest.CaptureFixture[str],
    port: str,
) -> None:
    write_env(workdir, {"API_PORT": port})
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "API_PORT" in err
    assert f"[{port}]" not in err
    assert not started


def test_startup_errors_never_expose_env_values(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    write_env(workdir, {"LLM_BASE_URL": "http://user:S3CR3T@127.0.0.1:8080/v1"})
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "credentials" in err
    assert "S3CR3T" not in err
    assert not started


def test_invalid_inference_setting_fails_startup(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    write_env(workdir, {"LLM_BASE_URL": "http://example.com/v1"})
    assert entrypoint.main([]) == 2
    assert "INVALID_CONFIG" in capsys.readouterr().err
    assert not started


def test_non_loopback_host_fails_startup(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_env(workdir, {"API_HOST": "0.0.0.0", "API_PORT": "8000"})
    assert entrypoint.main([]) == 2
    assert "loopback" in capsys.readouterr().err
