# Local inference API

A small HTTP API over `LocalInferenceClient`, meant for manual testing with Insomnia,
curl or similar tools. It uses only the standard library.

## Security and concurrency

- The API binds only to loopback addresses. Binding to `0.0.0.0` or a LAN IP is
  refused with `INVALID_CONFIG`.
- The server is single-threaded on purpose: generations are serialized, matching the
  one-model policy. A long generation therefore delays other requests, `/health`
  included.
- Request bodies are limited to 1 MiB. JSON input is validated by DTOs before it
  reaches the client, and unknown fields are rejected.
- Each socket read or write times out after 10 s, so a client that declares a body
  and never sends it cannot block the server indefinitely.
- A request rejected before its body is read (413 `PAYLOAD_TOO_LARGE`, or an invalid
  `Content-Length`) is answered with `Connection: close`. The server then closes its
  sending side and discards incoming data in 64 KiB chunks, up to 1 MiB, before
  closing the socket. No read starts after a 2 s deadline and each read waits at most
  2 s, so this phase lasts no more than about 4 s. Closing a socket with unread data makes TCP
  send a reset, and on Windows a reset discards the response before the client can
  read it. A client that keeps sending past those limits may still see a reset.
- Internal exception details are never returned to the caller. The response only
  contains `INTERNAL_ERROR`, and the details go to the server log.
- The upstream server's `/models` arguments (file paths, ports) are not exposed.

## Running

Run from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH = "src"          # not needed after `pip install -e .`
python -m ai_core.api   # host and port from .env
```

All settings come only from the `.env` file (copy `.env.example`). Process environment
variables are ignored. Required variables:

- `API_HOST`: bind address; must be loopback (`127.0.0.1`, `::1`, `localhost`).
- `API_PORT`: integer 1-65535.
- Every `LLM_*` variable described in [inference-client.md](inference-client.md).

Options:

- `--env-file`: file to read (default `.env` in the working directory). It must exist.
- `--log-level`: logging verbosity only.

A missing file, a missing variable (all missing names are listed) or an invalid value
stops startup with exit code 2 and an `INVALID_CONFIG` message. Stop the server with
`Ctrl+C`.

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/health` | API status and upstream reachability |
| GET | `/api/v1/models` | Models advertised by llama.cpp |
| POST | `/api/v1/chat` | Chat completion |

### `GET /health`

`status` is `ok` when the upstream server is reachable and `degraded` when it is not.
The endpoint always answers with HTTP 200.

```json
{"status": "ok", "version": "0.1.0",
 "upstream": {"base_url": "http://127.0.0.1:8080/v1", "reachable": true,
              "loaded_models": ["gpt-oss-20b-MXFP4"]}}
```

### `GET /api/v1/models` → `ModelListDTO`

```json
{"count": 3, "models": [
  {"id": "gpt-oss-20b-MXFP4", "status": "loaded", "loaded": true,
   "owned_by": "llamacpp", "context_size": 16384}]}
```

### `POST /api/v1/chat`

Request body (`ChatRequestDTO`): send **either** `messages` **or** `prompt`, never both.

| Field | Type | Notes |
|---|---|---|
| `messages` | list of `{role, content}` | Roles: `system`, `user`, `assistant`. 1–100 items. |
| `prompt` | string | Shortcut for a single user message. |
| `system` | string | Only together with `prompt`. |
| `model` | string | Optional. Defaults to the loaded model. |
| `max_tokens` | integer | 1–16384. Default: `LLM_MAX_TOKENS` (1024). |
| `temperature` | number | 0–2. Optional. |
| `require_complete` | boolean | Default `true`: empty or truncated output returns an error. |

Example request:

```json
{"prompt": "Reply with exactly: pong", "max_tokens": 512}
```

Successful response (`ChatResponseDTO`):

```json
{"model": "gpt-oss-20b-MXFP4", "status": "complete", "complete": true,
 "finish_reason": "stop", "content": "pong", "reasoning": "The user says...",
 "usage": {"prompt_tokens": 72, "completion_tokens": 55, "total_tokens": 127, "cached_tokens": 62},
 "timings": {"prompt_tokens": 10, "prompt_ms": 48.7, "prompt_per_second": 205.3,
             "predicted_tokens": 55, "predicted_ms": 377.7, "predicted_per_second": 143.0,
             "cache_tokens": 62},
 "latency_ms": 443.5, "response_id": "chatcmpl-..."}
```

## Error responses (`ErrorResponseDTO`)

All errors share one shape. `code` is a stable `ErrorCode` (see
[inference-client.md](inference-client.md#error-handling)).

```json
{"error": {"code": "INVALID_REQUEST", "message": "prompt must be a non-empty string.",
           "details": {"field": "prompt"}}}
```

| HTTP | Codes |
|---|---|
| 400 | `INVALID_JSON` |
| 404 | `ROUTE_NOT_FOUND`, `MODEL_NOT_FOUND` |
| 405 | `METHOD_NOT_ALLOWED` (with `Allow` header) |
| 413 | `PAYLOAD_TOO_LARGE` |
| 422 | `INVALID_REQUEST` |
| 500 | `INTERNAL_ERROR`, `INVALID_CONFIG` |
| 502 | `UPSTREAM_HTTP_ERROR`, `MALFORMED_RESPONSE`, `UPSTREAM_RESPONSE_TOO_LARGE`, `EMPTY_RESPONSE`, `TRUNCATED_RESPONSE`, `INCOMPLETE_RESPONSE` |
| 503 | `UPSTREAM_CONNECTION_FAILED`, `UPSTREAM_UNAVAILABLE`, `NO_MODEL_AVAILABLE` |
| 504 | `UPSTREAM_TIMEOUT` |

For incomplete completions, `details.partial_result` contains the partial
`ChatResponseDTO` (for example the reasoning produced before truncation). It is for
inspection only.

## Using Insomnia

1. Start the API as shown above.
2. Create a request collection, then create each request below. Insomnia can also
   import a curl command: paste one of the commands below into the URL bar.
3. For POST requests, choose **Body → JSON** and paste the example body.

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/api/v1/models
curl -X POST http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" \
  -d '{"prompt": "Reply with exactly: pong", "max_tokens": 512}'
curl -X POST http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "system", "content": "Answer in Spanish."}, {"role": "user", "content": "What is ROS 2?"}], "max_tokens": 1024}'
```

The following requests are useful for exercising the error codes:

| Request body | Expected result |
|---|---|
| `{"prompt": "Write a story", "max_tokens": 5}` | 502 `TRUNCATED_RESPONSE`, with `partial_result` |
| Same body plus `"require_complete": false` | 200 with `status: "truncated"` |
| `{"prompt": "hi", "model": "nope"}` | 404 `MODEL_NOT_FOUND` |
| `{"prompt": ""}` | 422 `INVALID_REQUEST` |
| `{bad json` | 400 `INVALID_JSON` |

With gpt-oss, keep `max_tokens` around 512 or more even for short answers, because
reasoning tokens count against the budget.
