import math
from pathlib import Path

import pytest

from helpers import TEST_ENV, env_file_text, make_config
from jamswift_ai_core.common import EnvFileError, ErrorCode, JamSwiftError
from jamswift_ai_core.inference import InferenceConfig, InferenceConfigError
from jamswift_ai_core.inference.constants import MAX_TOKENS_LIMIT, REQUIRED_ENV

SECRET = "S3CR3T-VALUE"


def test_fields_have_no_builtin_defaults() -> None:
    no_values: dict[str, object] = {}
    with pytest.raises(TypeError):
        InferenceConfig(**no_values)


def test_constructor_requires_keyword_arguments() -> None:
    positional: tuple[object, ...] = ("http://127.0.0.1:8080/v1",)
    with pytest.raises(TypeError):
        InferenceConfig(*positional)


def test_trailing_slash_is_removed() -> None:
    assert make_config(base_url="http://localhost:8080/v1/").base_url == "http://localhost:8080/v1"


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8080/v1", "http://localhost:9000/v1", "http://[::1]:8080/v1"]
)
def test_loopback_urls_are_accepted(url: str) -> None:
    assert make_config(base_url=url).base_url == url


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.10:8080/v1",
        "https://api.example.com/v1",
        "ftp://127.0.0.1/v1",
        "127.0.0.1:8080/v1",
        "http://127.0.0.1:8080/v1?x=1",
    ],
)
def test_invalid_or_remote_urls_are_rejected(url: str) -> None:
    with pytest.raises(InferenceConfigError) as info:
        make_config(base_url=url)
    assert info.value.code is ErrorCode.INVALID_CONFIG


def test_remote_url_requires_explicit_opt_in() -> None:
    config = make_config(base_url="http://192.168.1.10:8080/v1", allow_remote=True)
    assert config.base_url == "http://192.168.1.10:8080/v1"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout_s": 0},
        {"timeout_s": -1.0},
        {"max_tokens": 0},
        {"max_tokens": MAX_TOKENS_LIMIT + 1},
        {"max_tokens": True},
        {"temperature": -0.1},
        {"temperature": 2.5},
        {"model": "  "},
    ],
)
def test_invalid_values_are_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(InferenceConfigError):
        make_config(**kwargs)


def test_from_env_reads_all_variables() -> None:
    env = {
        **TEST_ENV,
        "JAMSWIFT_LLM_BASE_URL": "http://localhost:9000/v1",
        "JAMSWIFT_LLM_MODEL": "m1",
        "JAMSWIFT_LLM_TIMEOUT_S": "30",
        "JAMSWIFT_LLM_MAX_TOKENS": "256",
        "JAMSWIFT_LLM_TEMPERATURE": "0.2",
        "JAMSWIFT_LLM_ALLOW_REMOTE": "false",
        "JAMSWIFT_LLM_VALIDATE_MODEL": "no",
    }
    assert InferenceConfig.from_env(env) == InferenceConfig(
        base_url="http://localhost:9000/v1",
        model="m1",
        timeout_s=30.0,
        max_tokens=256,
        temperature=0.2,
        allow_remote=False,
        validate_model=False,
    )


def test_from_env_empty_model_and_temperature_mean_none() -> None:
    config = InferenceConfig.from_env(TEST_ENV)
    assert config.model is None
    assert config.temperature is None


def test_from_env_lists_every_missing_variable() -> None:
    with pytest.raises(InferenceConfigError) as info:
        InferenceConfig.from_env({})
    assert info.value.code is ErrorCode.INVALID_CONFIG
    assert info.value.details["missing"] == list(REQUIRED_ENV)


@pytest.mark.parametrize("name", REQUIRED_ENV)
def test_from_env_requires_each_variable_to_be_present(name: str) -> None:
    env = {key: value for key, value in TEST_ENV.items() if key != name}
    with pytest.raises(InferenceConfigError) as info:
        InferenceConfig.from_env(env)
    assert info.value.details["missing"] == [name]


@pytest.mark.parametrize(
    "name",
    [
        "JAMSWIFT_LLM_BASE_URL",
        "JAMSWIFT_LLM_TIMEOUT_S",
        "JAMSWIFT_LLM_MAX_TOKENS",
        "JAMSWIFT_LLM_ALLOW_REMOTE",
        "JAMSWIFT_LLM_VALIDATE_MODEL",
    ],
)
def test_from_env_rejects_blank_required_values(name: str) -> None:
    with pytest.raises(InferenceConfigError) as info:
        InferenceConfig.from_env({**TEST_ENV, name: "  "})
    assert info.value.details["missing"] == [name]


@pytest.mark.parametrize(
    "override",
    [
        {"JAMSWIFT_LLM_TIMEOUT_S": "abc"},
        {"JAMSWIFT_LLM_MAX_TOKENS": "1.5"},
        {"JAMSWIFT_LLM_ALLOW_REMOTE": "maybe"},
        {"JAMSWIFT_LLM_TEMPERATURE": "hot"},
    ],
)
def test_from_env_rejects_malformed_values(override: dict[str, str]) -> None:
    with pytest.raises(InferenceConfigError):
        InferenceConfig.from_env({**TEST_ENV, **override})


def test_from_env_ignores_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAMSWIFT_LLM_MAX_TOKENS", "77")
    assert InferenceConfig.from_env(TEST_ENV).max_tokens == 1024


def test_from_env_file_reads_only_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / ".env"
    path.write_text(env_file_text({**TEST_ENV, "JAMSWIFT_LLM_MAX_TOKENS": "512"}))
    monkeypatch.setenv("JAMSWIFT_LLM_MAX_TOKENS", "77")
    assert InferenceConfig.from_env_file(path).max_tokens == 512


def test_from_env_file_requires_the_file(tmp_path: Path) -> None:
    with pytest.raises(EnvFileError) as info:
        InferenceConfig.from_env_file(tmp_path / "missing.env")
    assert info.value.code is ErrorCode.INVALID_CONFIG


def test_from_env_file_defaults_to_dotenv_in_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(env_file_text({**TEST_ENV, "JAMSWIFT_LLM_MODEL": "m2"}))
    assert InferenceConfig.from_env_file().model == "m2"


@pytest.mark.parametrize("timeout", [math.nan, math.inf, -math.inf])
def test_non_finite_timeout_is_rejected(timeout: float) -> None:
    with pytest.raises(InferenceConfigError) as info:
        make_config(timeout_s=timeout)
    assert info.value.details == {"field": "timeout_s"}


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "NaN", "Infinity"])
def test_non_finite_timeout_from_env_is_rejected(raw: str) -> None:
    with pytest.raises(InferenceConfigError):
        InferenceConfig.from_env({**TEST_ENV, "JAMSWIFT_LLM_TIMEOUT_S": raw})


@pytest.mark.parametrize(
    "url",
    [
        f"http://user:{SECRET}@127.0.0.1:8080/v1",
        f"http://{SECRET}@127.0.0.1:8080/v1",
        "http://user:@127.0.0.1:8080/v1",
    ],
)
def test_base_url_with_credentials_is_rejected(url: str) -> None:
    with pytest.raises(InferenceConfigError) as info:
        make_config(base_url=url)
    assert "credentials" in info.value.message
    assert info.value.details == {"field": "base_url"}


def test_base_url_with_invalid_port_is_rejected() -> None:
    with pytest.raises(InferenceConfigError) as info:
        make_config(base_url="http://127.0.0.1:99999/v1")
    assert info.value.details == {"field": "base_url"}


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("JAMSWIFT_LLM_BASE_URL", f"ftp://{SECRET}/v1"),
        ("JAMSWIFT_LLM_BASE_URL", f"http://{SECRET}.example.com/v1"),
        ("JAMSWIFT_LLM_BASE_URL", f"http://127.0.0.1:8080/v1?key={SECRET}"),
        ("JAMSWIFT_LLM_BASE_URL", f"http://user:{SECRET}@127.0.0.1:8080/v1"),
        ("JAMSWIFT_LLM_TIMEOUT_S", SECRET),
        ("JAMSWIFT_LLM_MAX_TOKENS", SECRET),
        ("JAMSWIFT_LLM_TEMPERATURE", SECRET),
        ("JAMSWIFT_LLM_ALLOW_REMOTE", SECRET),
        ("JAMSWIFT_LLM_VALIDATE_MODEL", SECRET),
    ],
)
def test_config_errors_never_expose_values(variable: str, value: str) -> None:
    with pytest.raises(JamSwiftError) as info:
        InferenceConfig.from_env({**TEST_ENV, variable: value})
    rendered = f"{info.value} {info.value.to_dict()}"
    assert SECRET not in rendered


@pytest.mark.parametrize(
    "kwargs",
    [{"max_tokens": 987654}, {"temperature": 7.654321}, {"timeout_s": -98.7654}],
)
def test_validator_details_name_the_field_only(kwargs: dict[str, object]) -> None:
    with pytest.raises(InferenceConfigError) as info:
        make_config(**kwargs)
    (field,) = kwargs
    assert info.value.details == {"field": field}
    assert str(kwargs[field]) not in f"{info.value} {info.value.to_dict()}"


def test_from_env_file_missing_file_lists_every_required_variable(tmp_path: Path) -> None:
    with pytest.raises(EnvFileError) as info:
        InferenceConfig.from_env_file(tmp_path / "missing.env")
    assert info.value.details["missing"] == list(REQUIRED_ENV)
    for name in REQUIRED_ENV:
        assert name in info.value.message


def test_from_env_file_lists_missing_variables(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(env_file_text({"JAMSWIFT_LLM_MODEL": "", "JAMSWIFT_LLM_TIMEOUT_S": "5"}))
    with pytest.raises(EnvFileError) as info:
        InferenceConfig.from_env_file(path)
    assert info.value.code is ErrorCode.INVALID_CONFIG
    assert info.value.details["missing"] == [
        name
        for name in REQUIRED_ENV
        if name not in ("JAMSWIFT_LLM_MODEL", "JAMSWIFT_LLM_TIMEOUT_S")
    ]
