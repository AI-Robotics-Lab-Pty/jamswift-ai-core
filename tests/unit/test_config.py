import pytest

from jamswift_ai_core.common import ErrorCode
from jamswift_ai_core.inference import InferenceConfig, InferenceConfigError
from jamswift_ai_core.inference.constants import DEFAULT_BASE_URL, MAX_TOKENS_LIMIT


def test_defaults() -> None:
    config = InferenceConfig()
    assert config.base_url == DEFAULT_BASE_URL
    assert config.model is None
    assert config.timeout_s > 0
    assert config.allow_remote is False
    assert config.validate_model is True


def test_trailing_slash_is_removed() -> None:
    assert InferenceConfig(base_url="http://localhost:8080/v1/").base_url == (
        "http://localhost:8080/v1"
    )


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8080/v1", "http://localhost:9000/v1", "http://[::1]:8080/v1"]
)
def test_loopback_urls_are_accepted(url: str) -> None:
    assert InferenceConfig(base_url=url).base_url == url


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
        InferenceConfig(base_url=url)
    assert info.value.code is ErrorCode.INVALID_CONFIG


def test_remote_url_requires_explicit_opt_in() -> None:
    config = InferenceConfig(base_url="http://192.168.1.10:8080/v1", allow_remote=True)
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
        InferenceConfig(**kwargs)  # type: ignore[arg-type]


def test_from_env_reads_all_variables() -> None:
    config = InferenceConfig.from_env(
        {
            "JAMSWIFT_LLM_BASE_URL": "http://localhost:9000/v1",
            "JAMSWIFT_LLM_MODEL": "m1",
            "JAMSWIFT_LLM_TIMEOUT_S": "30",
            "JAMSWIFT_LLM_MAX_TOKENS": "256",
            "JAMSWIFT_LLM_TEMPERATURE": "0.2",
            "JAMSWIFT_LLM_ALLOW_REMOTE": "false",
            "JAMSWIFT_LLM_VALIDATE_MODEL": "no",
        }
    )
    assert config == InferenceConfig(
        base_url="http://localhost:9000/v1",
        model="m1",
        timeout_s=30.0,
        max_tokens=256,
        temperature=0.2,
        allow_remote=False,
        validate_model=False,
    )


def test_from_env_uses_defaults_when_empty() -> None:
    assert InferenceConfig.from_env({}) == InferenceConfig()


@pytest.mark.parametrize(
    "env",
    [
        {"JAMSWIFT_LLM_TIMEOUT_S": "abc"},
        {"JAMSWIFT_LLM_MAX_TOKENS": "1.5"},
        {"JAMSWIFT_LLM_ALLOW_REMOTE": "maybe"},
    ],
)
def test_from_env_rejects_malformed_values(env: dict[str, str]) -> None:
    with pytest.raises(InferenceConfigError):
        InferenceConfig.from_env(env)
