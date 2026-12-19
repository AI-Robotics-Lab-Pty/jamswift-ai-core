# Local inference API

A small HTTP API over `LocalInferenceClient` and the AI-02 task router, meant for manual
testing with Insomnia, curl or similar tools. It uses only the standard library.

Status: implemented and covered by automated tests. **Owner validation through Insomnia
is pending** for every endpoint added in AI-02 (see [manual-validation.md](manual-validation.md)).

## Security and concurrency

- The API binds only to loopback addresses. Binding to `0.0.0.0` or a LAN IP is
  refused with `INVALID_CONFIG`.
- Requests are served by a bounded thread pool. `API_MAX_CONCURRENT_REQUESTS` (2-64)
  limits open connections. One slot is reserved for priority routes (`/health`,
  `/api/v1/router/status`), so status checks keep working while other requests are in
  progress. When every connection slot is taken, the acceptor answers `503 SERVER_BUSY`
  immediately with `Connection: close`; when only the reserved slot is left, non-priority
  routes get `503 SERVER_BUSY` with `Retry-After: 1`.
- Generation is still serialized: every inference (direct chat and router tasks) goes
  through one shared inference admission (see [task-router.md](task-router.md)). A chat
  request that cannot acquire it gets `409 INFERENCE_BUSY` immediately; it is never
  queued.
- Request bodies are limited to 1 MiB. JSON input is validated by DTOs before it
  reaches the client, and unknown fields are rejected. `NaN` and `Infinity` are rejected
  as invalid JSON.
- Each socket read or write times out after 10 s, so a client that declares a body
  and never sends it cannot block a worker indefinitely.
- A request rejected before its body is read (413 `PAYLOAD_TOO_LARGE`, an invalid
  `Content-Length`, or any of the header checks below) is answered with
  `Connection: close`. The server then closes its sending side and discards incoming
  data in 64 KiB chunks, up to 1 MiB, before closing the socket. No read starts after a
  2 s deadline and each read waits at most 2 s, so this phase lasts no more than about
  4 s. Closing a socket with unread data makes TCP send a reset, and on Windows a reset
  discards the response before the client can read it. A client that keeps sending past
  those limits may still see a reset.
- Internal exception details are never returned to the caller. The response only
  contains `INTERNAL_ERROR`, and the details go to the server log.
- The upstream server's `/models` arguments (file paths, ports) are not exposed.
- Logs record method, route, status, request ID and correlation ID. Prompts, model
  output and `.env` values are never logged.

### Header checks (S1)

Every request passes these checks before its body is read:

| Check | Rule | Error |
|---|---|---|
| `Host` | Required. Host name must be loopback (`127.0.0.1`, `localhost`, `[::1]`, other `127.0.0.0/8`). A port, if present, must equal the bound port. Blocks DNS-rebinding attacks from browser pages. | 400 `INVALID_HOST` |
| `Origin` | Must be absent. Browsers send it on cross-origin requests; Insomnia and curl do not. | 403 `ORIGIN_NOT_ALLOWED` |
| `Sec-Fetch-Site` | `cross-site` and `same-site` are rejected; `none`, `same-origin` or absent are accepted. | 403 `ORIGIN_NOT_ALLOWED` |
| `Content-Type` | Required for `POST`, `PUT` and `PATCH`: `application/json`, optionally with `charset=utf-8`. This forces a CORS preflight in browsers, which the API never approves. | 415 `UNSUPPORTED_MEDIA_TYPE` |
| `Transfer-Encoding` | Not supported; send `Content-Length`. | 400 `INVALID_HEADER` |
| Duplicates | `Host`, `Content-Type`, `Content-Length`, `Transfer-Encoding`, `Origin`, `Sec-Fetch-Site`, `Authorization`, `X-Request-ID` and `X-Correlation-ID` may appear at most once. | 400 `INVALID_HEADER` |
| `X-Request-ID`, `X-Correlation-ID` | Optional. 1-64 characters from `A-Z a-z 0-9 . _ -`. Invalid values are rejected and never echoed. | 400 `INVALID_HEADER` |

### Request and correlation identifiers

Every response carries `X-Request-ID` and `X-Correlation-ID`. If the client sends
valid values they are echoed; otherwise the server generates `req_<32 hex>` and uses the
request ID as correlation ID. Tasks store the correlation ID of the request that created
them.

## Running

Run from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH = "src"          # not needed after `pip install -e .`
python -m ai_core.api
```

All settings come only from the `.env` file in the working directory (copy
`.env.example`). Process environment variables are ignored and command-line options are
rejected. Required variables:

| Variable | Meaning |
|---|---|
| `API_HOST` | Bind address; must be loopback (`127.0.0.1`, `::1`, `localhost`). |
| `API_PORT` | Integer 1-65535. |
| `API_MAX_CONCURRENT_REQUESTS` | Integer 2-64. Open connections served at once; one slot is reserved for priority routes. |
| `API_ALLOW_MODEL_SWITCH` | `true` keeps the AI-01 behavior: a chat request may name an unloaded model, which llama.cpp then loads. `false` returns `409 MODEL_SWITCH_NOT_ALLOWED` instead. |
| `API_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `LLM_*` | See [inference-client.md](inference-client.md). |
| `ROUTER_*` | See [task-router.md](task-router.md#configuration). |
| `ROBOT_*` | See [robot-gateway.md](robot-gateway.md#configuration). |

A missing file, a missing variable (all missing names are listed) or an invalid value
stops startup with exit code 2 and an `INVALID_CONFIG` message that names the variable
but never its value. Stop the server with `Ctrl+C`: the router stops accepting tasks,
cancels queued tasks and waits up to `ROUTER_SHUTDOWN_GRACE_S` for a running inference.

### Migration from 0.1.0

| 0.1.0 | 0.2.0 |
|---|---|
| `--env-file <path>` | Removed. Run from the directory that holds `.env`. Any command-line argument now fails startup with exit code 2. |
| `--log-level <level>` | Removed. Set `API_LOG_LEVEL` in `.env`. |
| Single-threaded server | Bounded thread pool (`API_MAX_CONCURRENT_REQUESTS`). |
| `Content-Type` not checked | `POST` requires `application/json`. |
| — | New required variables: `API_MAX_CONCURRENT_REQUESTS`, `API_ALLOW_MODEL_SWITCH`, `API_LOG_LEVEL` and every `ROUTER_*` and `ROBOT_*` variable. Copy them from `.env.example`. |

## Endpoints

| Method | Path | Description | Priority slot |
|---|---|---|---|
| GET | `/health` | API status, upstream reachability, admission state | yes |
| GET | `/api/v1/models` | Models advertised by llama.cpp | no |
| POST | `/api/v1/chat` | Direct chat completion (shared admission) | no |
| POST | `/api/v1/tasks` | Submit a routed task | no |
| GET | `/api/v1/tasks/{task_id}` | Task state and result | no |
| GET | `/api/v1/router/status` | Queue, admission, policy, limits and metrics | yes |
| GET | `/api/v1/robot/status` | Robot Bridge reachability, adapter state and limits | yes |
| GET | `/api/v1/robot/telemetry` | Mock telemetry from the Robot Bridge | no |
| POST | `/api/v1/robot/commands` | Bounded motion command (bearer token, commands enabled) | no |
| POST | `/api/v1/robot/stop` | Stop any active motion (no token, bypasses inference admission and task queue) | yes |

Task endpoints are described in [task-router.md](task-router.md#http-api); robot
endpoints, authentication and safety behavior in
[robot-gateway.md](robot-gateway.md#http-endpoints).

### `GET /health`

`status` is `ok` when the upstream server is reachable and `degraded` when it is not.
The endpoint always answers with HTTP 200. `inference_admission` is `idle`, `busy` or
`recovering`.

```json
{"status": "ok", "version": "0.2.0",
 "upstream": {"base_url": "http://127.0.0.1:8080/v1", "reachable": true,
              "loaded_models": ["gpt-oss-20b-MXFP4"]},
 "inference_admission": "idle"}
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
| `model` | string | Optional. Defaults to `LLM_MODEL`, else the loaded model. |
| `max_tokens` | integer | 1–16384. Default: `LLM_MAX_TOKENS`. |
| `temperature` | number | 0–2. Optional. |
| `require_complete` | boolean | Default `true`: empty or truncated output returns an error. |

Admission rules:

- If a task or another chat holds the inference admission → `409 INFERENCE_BUSY`.
- If tasks are waiting in the queue → `409 INFERENCE_BUSY` with
  `details.queued_tasks`; queued tasks have priority, so chat cannot starve them.
- After an ambiguous upstream timeout → `409 INFERENCE_RECOVERING` until a human
  restarts AI Core (see [task-router.md](task-router.md#timeout-recovery)).
- With `API_ALLOW_MODEL_SWITCH=false`, a requested (or `LLM_MODEL`) model that is not
  loaded → `409 MODEL_SWITCH_NOT_ALLOWED`.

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
| 400 | `INVALID_JSON`, `INVALID_HEADER`, `INVALID_HOST` |
| 401 | `UNAUTHORIZED` (with `WWW-Authenticate: Bearer`) |
| 403 | `ORIGIN_NOT_ALLOWED`, `ROBOT_COMMANDS_DISABLED` |
| 404 | `ROUTE_NOT_FOUND`, `MODEL_NOT_FOUND`, `TASK_NOT_FOUND` |
| 405 | `METHOD_NOT_ALLOWED` (with `Allow` header) |
| 409 | `INFERENCE_BUSY`, `INFERENCE_RECOVERING`, `MODEL_SWITCH_NOT_ALLOWED`, `ROBOT_BUSY`, `ROBOT_COMMAND_STALE` |
| 413 | `PAYLOAD_TOO_LARGE` |
| 415 | `UNSUPPORTED_MEDIA_TYPE` |
| 422 | `INVALID_REQUEST`, `ROBOT_COMMAND_REJECTED` |
| 500 | `INTERNAL_ERROR`, `INVALID_CONFIG` |
| 502 | `UPSTREAM_HTTP_ERROR`, `MALFORMED_RESPONSE`, `UPSTREAM_RESPONSE_TOO_LARGE`, `EMPTY_RESPONSE`, `TRUNCATED_RESPONSE`, `INCOMPLETE_RESPONSE`, `ROBOT_PROTOCOL_ERROR`, `ROBOT_BRIDGE_ERROR` |
| 503 | `UPSTREAM_CONNECTION_FAILED`, `UPSTREAM_UNAVAILABLE`, `NO_MODEL_AVAILABLE`, `SERVER_BUSY`, `QUEUE_FULL`, `SHUTTING_DOWN`, `ROBOT_BRIDGE_UNAVAILABLE` |
| 504 | `UPSTREAM_TIMEOUT` (also puts the admission into `recovering`), `ROBOT_BRIDGE_TIMEOUT` (followed by a safe stop) |

409 means "this request conflicts with the current inference admission or robot motion
state"; 503 means "temporary server or queue capacity exhaustion".

For incomplete completions, `details.partial_result` contains the partial
`ChatResponseDTO` (for example the reasoning produced before truncation). It is for
inspection only.

## Using Insomnia

Step-by-step positive and negative procedures for every endpoint are in
[manual-validation.md](manual-validation.md). Quick curl equivalents (Insomnia can
import them by pasting into the URL bar):

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/api/v1/models
curl -X POST http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" \
  -d '{"prompt": "Reply with exactly: pong", "max_tokens": 512}'
curl -X POST http://127.0.0.1:8000/api/v1/tasks -H "Content-Type: application/json" \
  -d '{"task_type": "documentation", "instructions": "Explain what a FIFO queue is in two sentences."}'
curl http://127.0.0.1:8000/api/v1/router/status
curl http://127.0.0.1:8000/api/v1/robot/status
curl http://127.0.0.1:8000/api/v1/robot/telemetry
curl -X POST http://127.0.0.1:8000/api/v1/robot/commands -H "Content-Type: application/json" \
  -H "Authorization: Bearer <robot_token>" \
  -d '{"action": "forward", "linear_speed_mps": 0.05, "duration_ms": 1000}'
curl -X POST http://127.0.0.1:8000/api/v1/robot/stop -H "Content-Type: application/json" -d '{}'
```

Never paste the real token into a shared file, shell history you keep, or an exported
Insomnia collection; use a private Insomnia environment variable.

With gpt-oss, keep `max_tokens` around 512 or more even for short answers, because
reasoning tokens count against the budget.
