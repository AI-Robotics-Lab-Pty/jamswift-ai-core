"""Protocol constants, limits and environment variable names for the inference client.

Configuration values have no defaults here: they come only from the ``.env`` file.
"""

from typing import Final

MAX_TOKENS_LIMIT: Final = 16384
MIN_TEMPERATURE: Final = 0.0
MAX_TEMPERATURE: Final = 2.0

MAX_RESPONSE_BYTES: Final = 10 * 1024 * 1024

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

REQUIRED_ENV: Final = (
    ENV_BASE_URL,
    ENV_MODEL,
    ENV_TIMEOUT_S,
    ENV_MAX_TOKENS,
    ENV_TEMPERATURE,
    ENV_ALLOW_REMOTE,
    ENV_VALIDATE_MODEL,
)
ENV_ALLOWED_EMPTY: Final = frozenset({ENV_MODEL, ENV_TEMPERATURE})
