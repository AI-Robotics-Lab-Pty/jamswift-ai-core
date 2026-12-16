from pathlib import Path

import pytest

from helpers import TEST_ENV, env_file_text
from jamswift_ai_core.api import __main__ as entrypoint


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


def write_env(directory: Path, overrides: dict[str, str] | None = None, *, drop: str = "") -> Path:
    env = {key: value for key, value in {**TEST_ENV, **(overrides or {})}.items() if key != drop}
    path = directory / ".env"
    path.write_text(env_file_text(env))
    return path


def test_starts_with_values_from_default_env_file(
    workdir: Path, started: dict[str, object]
) -> None:
    write_env(workdir, {"JAMSWIFT_API_PORT": "8123"})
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
    write_env(workdir, {"JAMSWIFT_API_PORT": "8123"})
    monkeypatch.setenv("JAMSWIFT_API_PORT", "9999")
    assert entrypoint.main([]) == 0
    assert started["port"] == 8123


def test_custom_env_file(workdir: Path, started: dict[str, object]) -> None:
    custom = workdir / "lab.env"
    custom.write_text(env_file_text({**TEST_ENV, "JAMSWIFT_API_PORT": "8400"}))
    assert entrypoint.main(["--env-file", str(custom)]) == 0
    assert started["port"] == 8400


def test_host_and_port_options_were_removed(workdir: Path, started: dict[str, object]) -> None:
    write_env(workdir)
    with pytest.raises(SystemExit):
        entrypoint.main(["--port", "8300"])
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


def test_missing_custom_env_file_fails_startup(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    assert entrypoint.main(["--env-file", str(workdir / "missing.env")]) == 2
    assert "INVALID_CONFIG" in capsys.readouterr().err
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
    (workdir / ".env").write_text("JAMSWIFT_LLM_MODEL=\n")
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    for name in TEST_ENV:
        if name != "JAMSWIFT_LLM_MODEL":
            assert name in err
    assert not started


def test_malformed_env_file_fails_startup_without_leaking_values(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    (workdir / ".env").write_text('JAMSWIFT_LLM_MODEL="secret-model-name\n')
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
    write_env(workdir, {"JAMSWIFT_API_PORT": port})
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "JAMSWIFT_API_PORT" in err
    assert f"[{port}]" not in err
    assert not started


def test_startup_errors_never_expose_env_values(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    write_env(workdir, {"JAMSWIFT_LLM_BASE_URL": "http://user:S3CR3T@127.0.0.1:8080/v1"})
    assert entrypoint.main([]) == 2
    err = capsys.readouterr().err
    assert "credentials" in err
    assert "S3CR3T" not in err
    assert not started


def test_invalid_inference_setting_fails_startup(
    workdir: Path, started: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    write_env(workdir, {"JAMSWIFT_LLM_BASE_URL": "http://example.com/v1"})
    assert entrypoint.main([]) == 2
    assert "INVALID_CONFIG" in capsys.readouterr().err
    assert not started


def test_non_loopback_host_fails_startup(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_env(workdir, {"JAMSWIFT_API_HOST": "0.0.0.0", "JAMSWIFT_API_PORT": "8000"})
    assert entrypoint.main([]) == 2
    assert "loopback" in capsys.readouterr().err
