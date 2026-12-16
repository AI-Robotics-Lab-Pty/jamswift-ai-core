# Local inference client (AI-01)

Tracking: AI-Robotics-Lab-Pty/jamswift-ai-core#1

A synchronous Python 3.12 client for the local llama.cpp OpenAI-compatible server. It
uses only the standard library.

## Architecture

```
src/jamswift_ai_core/
  common/
    error_codes.py   ErrorCode, ErrorCategory, ErrorSpec, ERROR_CATALOG (single source of truth)
    exceptions.py    JamSwiftError: base exception carrying an ErrorCode
    network.py       loopback host detection
  inference/
    constants.py     defaults, limits, env variable names
    config.py        InferenceConfig (frozen, validated) + from_env_file()
    models.py        domain types: ChatMessage, ModelInfo, ChatResult, Usage, ServerTimings
    errors.py        typed inference errors (one ErrorCode each)
    transport.py     HttpTransport protocol + UrllibTransport
    parsing.py       response validation, reasoning/final separation, completion status
    client.py        LocalInferenceClient
  api/               local HTTP API (see local-api.md)
```

`LocalInferenceClient` receives its transport and clock through the constructor, so
unit tests replace them with fakes and never touch the network.

## Configuration

`InferenceConfig` is immutable and validated on construction. All configuration comes
**only from the `.env` file**: the code has no built-in defaults and never reads process
environment variables. Every variable below must be present in `.env`; a missing one stops
startup with `INVALID_CONFIG`, listing all missing names (all of them when the file
itself is missing). See
[Environment file](#environment-file).

| Variable | Field | Rules | Template value |
|---|---|---|---|
| `JAMSWIFT_LLM_BASE_URL` | `base_url` | required | `http://127.0.0.1:8080/v1` |
| `JAMSWIFT_LLM_MODEL` | `model` | may be empty: use the loaded model | empty |
| `JAMSWIFT_LLM_TIMEOUT_S` | `timeout_s` | required, finite and > 0 | `120` |
| `JAMSWIFT_LLM_MAX_TOKENS` | `max_tokens` | required, 1–16384 | `1024` |
| `JAMSWIFT_LLM_TEMPERATURE` | `temperature` | may be empty: server default; 0–2 | empty |
| `JAMSWIFT_LLM_ALLOW_REMOTE` | `allow_remote` | required, boolean | `false` |
| `JAMSWIFT_LLM_VALIDATE_MODEL` | `validate_model` | required, boolean | `true` |

Booleans accept `true/false`, `yes/no`, `on/off` and `1/0`.

Validation rules:

- `base_url` must be an absolute `http(s)` URL with a valid port and no credentials
  (`user:password@`), query or fragment.
- It must point to a loopback host unless `allow_remote=True` is set explicitly.
- `timeout_s` must be finite: `nan` and `inf` are rejected.
- System proxy settings are ignored, so local traffic never goes through a proxy.
- HTTP redirects are never followed. A `3xx` from the server becomes
  `UPSTREAM_HTTP_ERROR`, so a redirect cannot send prompts to another host.
- Configuration errors name the field (`details.field`) or variable
  (`details.variable`) but never include its value.

### Environment file

Copy the template and adjust the values for your machine:

```powershell
Copy-Item .env.example .env
```

- `.env` and any `.env.*` variant are ignored by Git; only `.env.example` is committed.
  Never put real secrets in the template.
- The `.env` file is the single source of truth. Process environment variables
  (`$env:...`, Windows system variables) are ignored, and there are no command-line
  options for configuration values.
- The file is required. The local API and `InferenceConfig.from_env_file()` fail with
  `INVALID_CONFIG` if it is missing. Integration tests skip unless `.env` enables them.
- In code, build the configuration from the file:

```python
from jamswift_ai_core.inference import InferenceConfig, LocalInferenceClient

config = InferenceConfig.from_env_file()  # .env in the working directory
client = LocalInferenceClient(config)
```

`InferenceConfig.from_env(values)` builds it from an already parsed mapping, for example
`read_dotenv(path)` from `jamswift_ai_core.common`.

Supported syntax (`jamswift_ai_core.common.dotenv`):

| Line | Result |
|---|---|
| `KEY=value` | `value` (surrounding whitespace removed) |
| `export KEY=value` | same as above |
| `KEY=value # note` | `value`; an inline comment needs a space before `#` |
| `KEY="a\nb"` | double quotes support `\n`, `\t`, `\r`, `\"` and `\\` |
| `KEY='a # b'` | single quotes are literal |
| `# comment`, blank line | ignored |

Variable expansion and multi-line values are not supported. An invalid line raises
`EnvFileError` (`INVALID_CONFIG`) with the file and line number; the value is never
included in the message.

## Public API

```python
client = LocalInferenceClient(config, transport=None, clock=time.perf_counter)

client.list_models() -> list[ModelInfo]          # GET /models
client.resolve_model(model=None) -> str
client.chat(messages, *, model=None, max_tokens=None, temperature=None,
            require_complete=True) -> ChatResult  # POST /chat/completions
```

### Model selection

`resolve_model` decides which model a request uses, in this order:

1. The `model` argument passed to the call.
2. `config.model`.
3. The first model that `GET /models` reports as `loaded`.

If the server reports no statuses (single-model mode) and exposes exactly one model,
that model is used. Otherwise the client raises `NO_MODEL_AVAILABLE`.

When `validate_model` is enabled, an explicitly requested model is checked against
`GET /models`, and an unknown one raises `MODEL_NOT_FOUND` without generating.

**Router-mode note:** requesting a model whose status is `unloaded` makes llama.cpp
load it, which may unload the current model. Do this only on purpose.

### `ChatResult`

| Field | Meaning |
|---|---|
| `content` | Final assistant output, with reasoning removed. |
| `reasoning` | `message.reasoning_content` plus any inline `<think>…</think>` blocks; `None` if there are none. |
| `finish_reason` | Raw value from the server. |
| `status` | One of `complete`, `truncated`, `empty`, `incomplete`. |
| `usage` | `prompt_tokens`, `completion_tokens`, `total_tokens`, `cached_tokens`. |
| `timings` | llama.cpp `timings`: prompt/predicted token counts, ms, tokens/s, cache tokens. |
| `latency_ms` | End-to-end latency measured by the client (request sent → body read). |
| `response_id` | Server completion ID. |

Metrics the server does not report are `None`; no values are estimated. Server-side
`timings` and client-side `latency_ms` are reported separately.

### Completion status

| Condition | Status | Error code when `require_complete=True` |
|---|---|---|
| `finish_reason == "length"` | `truncated` | `TRUNCATED_RESPONSE` |
| Final content empty or whitespace | `empty` | `EMPTY_RESPONSE` |
| `finish_reason == "stop"` with content | `complete` | (none) |
| Any other finish reason | `incomplete` | `INCOMPLETE_RESPONSE` |

Truncation takes precedence over emptiness. Reasoning models such as gpt-oss can spend
the whole budget on reasoning and return `content: ""` with `finish_reason: "length"`.
That response is classified as `truncated`.

`IncompleteResponseError.result` keeps the partial `ChatResult` for inspection. Never
treat it as valid output. The client never retries automatically; any retry is a
bounded decision for the caller.

## Error handling

Every error is a `JamSwiftError` with these attributes:

- `code` (`ErrorCode`)
- `message`
- `details` (a JSON-serializable dict)
- `http_status` and `retryable`, both taken from `ERROR_CATALOG`

Branch on `code`, never on `message`.

| Code | Raised when | Retry hint |
|---|---|---|
| `INVALID_CONFIG` | Invalid configuration or call arguments | no |
| `UPSTREAM_CONNECTION_FAILED` | Server unreachable / connection refused | yes |
| `UPSTREAM_TIMEOUT` | No response within `timeout_s` | yes |
| `UPSTREAM_HTTP_ERROR` | Non-2xx response (except 503) | no |
| `UPSTREAM_UNAVAILABLE` | HTTP 503 (e.g. model loading) | yes |
| `UPSTREAM_RESPONSE_TOO_LARGE` | Body larger than 10 MiB | no |
| `MALFORMED_RESPONSE` | Invalid JSON or missing required fields | no |
| `MODEL_NOT_FOUND` | Unknown model (pre-validated or upstream "model not found") | no |
| `NO_MODEL_AVAILABLE` | No model selected and none loaded | no |
| `EMPTY_RESPONSE` / `TRUNCATED_RESPONSE` / `INCOMPLETE_RESPONSE` | See completion status | no |

The local API uses these additional codes: `INVALID_JSON`, `INVALID_REQUEST`,
`PAYLOAD_TOO_LARGE`, `ROUTE_NOT_FOUND`, `METHOD_NOT_ALLOWED` and `INTERNAL_ERROR`.

Rules for changing codes:

- Codes are stable: never rename or reuse a value.
- To add one, add it to `ErrorCode` and to `ERROR_CATALOG`.
- A unit test enforces that every code has a catalog entry.

## Testing

| Suite | Command | Requires |
|---|---|---|
| Unit | `pytest` | nothing (fake transport, in-process HTTP servers) |
| Integration | `pytest -m integration` with `JAMSWIFT_LLM_INTEGRATION=1` in `.env` | live llama.cpp |

Integration tests behave as follows:

- They use only a model that is already loaded. If none is loaded they skip, so they
  never trigger a model switch.
- They keep generation budgets small.
- They also check that truncation and unknown-model errors are detected on the real
  server.

## Validation record

Measured on the owner's PC (Windows 11, RX 9070 XT, Vulkan llama.cpp) on 2026-12-15,
using `gpt-oss-20b-MXFP4`:

- Unit suite: 176 passed. Integration suite: 4 passed.
- Sample completion: status `complete`, 48 completion tokens, ~155 predicted tokens/s
  (server timings), 1220 ms end-to-end latency (includes prompt processing).

These numbers are single observations, not benchmarks.
