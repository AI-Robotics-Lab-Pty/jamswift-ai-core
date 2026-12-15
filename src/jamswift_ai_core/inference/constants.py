"""Default values, limits and environment variable names for the inference client."""

from typing import Final

DEFAULT_BASE_URL: Final = "http://127.0.0.1:8080/v1"
DEFAULT_TIMEOUT_S: Final = 120.0
DEFAULT_MAX_TOKENS: Final = 1024

# The current llama.cpp configuration uses a 16,384-token context.
MAX_TOKENS_LIMIT: Final = 16384
MIN_TEMPERATURE: Final = 0.0
MAX_TEMPERATURE: Final = 2.0

# Upper bound on the upstream response body read into memory.
MAX_RESPONSE_BYTES: Final = 10 * 1024 * 1024

# Upstream error messages are truncated to this length before being surfaced.
MAX_ERROR_MESSAGE_CHARS: Final = 300

MODELS_PATH: Final = "/models"
CHAT_COMPLETIONS_PATH: Final = "/chat/completions"

FINISH_REASON_STOP: Final = "stop"
FINISH_REASON_LENGTH: Final = "length"
MODEL_STATUS_LOADED: Final = "loaded"

ENV_BASE_URL: Final = "JAMSWIFT_LLM_BASE_URL"
ENV_MODEL: Final = "JAMSWIFT_LLM_MODEL"
ENV_TIMEOUT_S: Final = "JAMSWIFT_LLM_TIMEOUT_S"
ENV_MAX_TOKENS: Final = "JAMSWIFT_LLM_MAX_TOKENS"
ENV_TEMPERATURE: Final = "JAMSWIFT_LLM_TEMPERATURE"
ENV_ALLOW_REMOTE: Final = "JAMSWIFT_LLM_ALLOW_REMOTE"
ENV_VALIDATE_MODEL: Final = "JAMSWIFT_LLM_VALIDATE_MODEL"
