# Manual API validation (Insomnia)

Every operational capability must be validated by the owner through the loopback HTTP
API. Automated tests do not replace this step.

| Module | Status |
|---|---|
| 01 Health, 02 Models, 03 Chat | AI-01 validated earlier by the owner; re-validate after the 0.2.0 configuration migration |
| 04 Task Router | **Pending owner validation** |
| 05 Agents | Not implemented (future phase) |
| 06 Robot Bridge, 07 Robotics, 08 Telemetry | **Pending owner validation** (mock adapter only) |
| 09 Failure Scenarios | **Pending owner validation** |

## Setup

1. Update your `.env` with every variable that is new in `.env.example` (`API_*`,
   `ROUTER_*`, `ROBOT_*`). Startup lists any missing names. Keep
   `ROBOT_COMMANDS_ENABLED=false` until you want to test commands; then generate a token
   (see [robot-gateway.md](robot-gateway.md#authentication)).
2. For modules 06-08, start the mock Robot Bridge first (repository
   `jamswift-robot-bridge`, see its `docs/operations.md`), listening on the address in
   `ROBOT_BRIDGE_HOST`/`ROBOT_BRIDGE_PORT`.
3. Start AI Core from the repository root: `python -m ai_core.api` (with
   `$env:PYTHONPATH = "src"` or an editable install). No command-line options.
4. For modules 03-04, the llama.cpp server must be running with the routed model
   already loaded (`ROUTER_ALLOW_MODEL_SWITCH=false`).

## Insomnia collection plan (sanitized)

The installed Insomnia export format has not been confirmed, so no export file is
committed yet. Create the collection by hand with this structure; once the format is
confirmed, export it to `docs/insomnia/` only after checking it contains no token,
cookie, personal path or response history.

- Base environment (shareable): `base_url = http://127.0.0.1:8000`.
- Private sub-environment (never exported): `robot_token = <paste your ROBOT_API_TOKEN>`.
  Requests reference it as `Bearer {{ _.robot_token }}`.
- Folders: `01 - Health`, `02 - Models`, `03 - Chat`, `04 - Task Router`, `05 - Agents`
  (empty for now), `06 - Robot Bridge`, `07 - Robotics`, `08 - Telemetry`,
  `09 - Failure Scenarios`.
- On every request add `X-Correlation-ID: insomnia-<module>` so you can find it in the
  logs. Insomnia sends `Host` automatically and does not send `Origin`.
- POST requests: Body → JSON (this sets `Content-Type: application/json`).

Common response headers on every endpoint: `Content-Type: application/json; charset=utf-8`,
`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Request-ID`,
`X-Correlation-ID`. Every error body has the shape
`{"error": {"code": "...", "message": "...", "details": {...}}}`.

What to check on every response: no `.env` values, tokens, absolute paths or personal
data in the body, headers or server log.

---

## 01 - Health

### GET /health

- Purpose: API liveness, upstream reachability and admission state.
- URL: `http://127.0.0.1:8000/health` · Headers: none required · Body: none.
- Priority route: answers even when general slots are busy.

```http
GET /health HTTP/1.1
Host: 127.0.0.1:8000
X-Correlation-ID: insomnia-01
```

```json
{"status": "ok", "version": "0.2.0",
 "upstream": {"base_url": "http://127.0.0.1:8080/v1", "reachable": true,
              "loaded_models": ["Qwen3.5-9B-Q4_K_M"]},
 "inference_admission": "idle"}
```

| Field | Meaning |
|---|---|
| `status` | `ok` if llama.cpp answered `GET /models`, else `degraded` (still HTTP 200). |
| `upstream.loaded_models` | Models with status `loaded`. |
| `upstream.error` | Present when degraded (typed error). |
| `inference_admission` | `idle`, `busy` or `recovering`. |

Tests: (+) server up → 200 `ok`. (−) stop llama.cpp → 200 `degraded`,
`upstream.error.code = UPSTREAM_CONNECTION_FAILED`. State change: none.

## 02 - Models

### GET /api/v1/models

- Purpose: list models advertised by llama.cpp. URL: `{{ base_url }}/api/v1/models`.

```json
{"count": 3, "models": [{"id": "Qwen3.5-9B-Q4_K_M", "status": "loaded", "loaded": true,
  "owned_by": "llamacpp", "context_size": 16384}]}
```

Errors: 503 `UPSTREAM_CONNECTION_FAILED`, 504 `UPSTREAM_TIMEOUT`, 502 `MALFORMED_RESPONSE`.
Tests: (+) 200 with the three known IDs. (−) llama.cpp stopped → 503. State change: none.

## 03 - Chat

### POST /api/v1/chat

- Purpose: direct, synchronous chat completion through the shared inference admission.
- Headers: `Content-Type: application/json` (required).
- Body fields: see [local-api.md](local-api.md#post-apiv1chat).

```http
POST /api/v1/chat HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-Correlation-ID: insomnia-03

{"prompt": "Reply with exactly: pong", "max_tokens": 512}
```

Response 200: `ChatResponseDTO` (`model`, `status`, `complete`, `finish_reason`, `content`,
`reasoning`, `usage`, `timings`, `latency_ms`, `response_id`).

| Status | Code | When |
|---|---|---|
| 409 | `INFERENCE_BUSY` | A task or another chat is running, or tasks are queued (`details.queued_tasks`). |
| 409 | `INFERENCE_RECOVERING` | After an ambiguous upstream timeout. |
| 409 | `MODEL_SWITCH_NOT_ALLOWED` | `API_ALLOW_MODEL_SWITCH=false` and the model is not loaded. |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | Missing or non-JSON `Content-Type`. |
| 422 | `INVALID_REQUEST` | Field validation. |
| 502 | `TRUNCATED_RESPONSE` / `EMPTY_RESPONSE` | Incomplete output (`details.partial_result`). |
| 504 | `UPSTREAM_TIMEOUT` | Also puts the admission in `recovering`. |

Tests: (+) pong → 200, `complete: true`. (+) `"model"` set to a loaded model → 200.
(−) `{"prompt": "Write a story", "max_tokens": 5}` → 502 `TRUNCATED_RESPONSE`.
(−) Send a chat while a task is running (see 04) → 409 `INFERENCE_BUSY`.
State change: admission busy during the call, then idle.

## 04 - Task Router

### POST /api/v1/tasks

- Purpose: queue a routed task. Details: [task-router.md](task-router.md#http-api).

```http
POST /api/v1/tasks HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-Correlation-ID: insomnia-04

{"task_type": "documentation",
 "instructions": "Explain in two sentences what a bounded FIFO queue is."}
```

Response 202, header `Location: /api/v1/tasks/task_<32 hex>`:

```json
{"task_id": "task_5f0c2b6e9d0a4b1c8e3f7a6b5c4d3e2f", "correlation_id": "insomnia-04",
 "task_type": "documentation", "status": "queued", "created_at": "...Z",
 "queue_expires_at": "...Z", "started_at": null, "finished_at": null, "input_chars": 55,
 "route": {"model": "Qwen3.5-9B-Q4_K_M", "max_tokens": 2048},
 "result": null, "error": null, "escalation": null}
```

Validation: `task_type` ∈ {`coding`, `testing`, `documentation`}; `instructions` required
non-blank; `context` optional non-blank; no other fields; total chars ≤
`ROUTER_MAX_INPUT_CHARS`.

| Status | Code | When |
|---|---|---|
| 400 | `INVALID_JSON` | Malformed JSON, `NaN`, `Infinity`. |
| 409 | `INFERENCE_RECOVERING` | Admission is recovering. |
| 422 | `INVALID_REQUEST` | Validation (`details.field`). |
| 503 | `QUEUE_FULL` | Queue at `ROUTER_QUEUE_MAX_SIZE`. |
| 503 | `SHUTTING_DOWN` | AI Core stopping. |

Tests:
- (+) documentation task with the routed model loaded → poll until `succeeded`.
- (+) `coding` task while the coder model is **not** loaded → final `needs_human`,
  `escalation.reason = MODEL_NOT_LOADED`; check in `GET /api/v1/models` that no model was
  loaded or unloaded.
- (−) `{"task_type": "deploy", "instructions": "x"}` → 422 `details.field = task_type`.
- (−) Extra field `"model": "x"` → 422.
- (−) Submit more than `ROUTER_QUEUE_MAX_SIZE` tasks quickly (or temporarily set it to 1
  in `.env`) → 503 `QUEUE_FULL`.
State change: `metrics.submitted` +1, `queue.size` +1.

### GET /api/v1/tasks/{task_id}

- URL: `{{ base_url }}/api/v1/tasks/task_<32 hex>` (copy from `Location`).
- Response 200: task representation. `result` is filled only when `status` is
  `succeeded`; `escalation` explains `needs_human` and `timed_out`; `error` explains
  `failed`, `expired` and `cancelled`.
- Errors: 404 `TASK_NOT_FOUND` (unknown, evicted after `ROUTER_RESULT_TTL_S` or
  `ROUTER_RESULT_RETENTION_MAX`, or malformed ID).
- Tests: (+) poll until a final status. (−) `/api/v1/tasks/unknown` → 404.
  (−) `/api/v1/tasks/task_00000000000000000000000000000000` → 404.
  (+) `{"task_type": "testing", "instructions": "Write 50 pytest tests for a calculator."}`
  with a small `ROUTER_MAX_TOKENS_TESTING` → `needs_human`, `TRUNCATED_RESPONSE`,
  `result: null`.

### GET /api/v1/router/status

- Purpose: queue, worker, admission, policy, limits and metrics. Priority route.
- Example response: [task-router.md](task-router.md#get-apiv1routerstatus).
- Tests: (+) while a task is running, this answers immediately with
  `admission.state = busy`, `worker.current_task_id` set. (+) counters change as
  expected after each test above. State change: none.

## 05 - Agents

Not implemented. No requests yet.

## 06 - Robot Bridge

Prerequisite: mock Robot Bridge running. All robot results come from the **mock**
adapter; nothing here verifies simulator or physical motion.

### GET /api/v1/robot/status

- Purpose: Bridge reachability, adapter state and limits. Priority route, no token.

```json
{"bridge_address": "127.0.0.1:8765", "commands_enabled": false,
 "limits": {"max_linear_speed_mps": 0.1, "max_angular_speed_radps": 1.0, "max_duration_ms": 3000},
 "reachable": true, "bridge_request_id": "aic-<32 hex>",
 "bridge": {"bridge_version": "0.1.0", "protocol_version": "0.1", "adapter": "mock",
            "adapter_ready": true, "motion_state": "idle", "active_command": null,
            "last_command": null, "limits": {"...": "..."},
            "connections": {"active": 1, "max": 4}, "uptime_ms": 5021},
 "error": null}
```

Tests: (+) Bridge running → `reachable: true`. (−) Bridge stopped → 200,
`reachable: false`, `error.code = ROBOT_BRIDGE_UNAVAILABLE`.

### POST /api/v1/robot/commands

- Purpose: send one bounded motion command. Requires `ROBOT_COMMANDS_ENABLED=true`.
- Headers: `Content-Type: application/json`, `Authorization: Bearer {{ _.robot_token }}`.

```http
POST /api/v1/robot/commands HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
Authorization: Bearer <robot_token>
X-Correlation-ID: insomnia-06

{"action": "forward", "linear_speed_mps": 0.05, "duration_ms": 1000}
```

Response 202:

```json
{"status": "accepted", "bridge_request_id": "aic-<32 hex>",
 "command": {"request_id": "aic-<32 hex>", "correlation_id": "insomnia-06",
             "action": "forward", "linear_speed_mps": 0.05, "angular_speed_radps": 0.0,
             "duration_ms": 1000, "state": "executing", "stop_reason": null, "elapsed_ms": 0},
 "evidence": {"acceptance_only": true,
              "note": "Accepted means the Robot Bridge validated the command and dispatched it to its adapter. It does not prove that the robot moved; check telemetry."}}
```

Fields and validation: see [robot-gateway.md](robot-gateway.md#command-validation-ai-core-side).
Other conservative test bodies: `{"action": "left", "angular_speed_radps": 0.5,
"duration_ms": 1000}`, `{"action": "backward", "linear_speed_mps": 0.05,
"duration_ms": 1000}`.

| Status | Code | When |
|---|---|---|
| 401 | `UNAUTHORIZED` | Missing or wrong bearer token (`WWW-Authenticate: Bearer`). |
| 403 | `ROBOT_COMMANDS_DISABLED` | `ROBOT_COMMANDS_ENABLED=false`. |
| 409 | `ROBOT_BUSY` | Another motion is active. |
| 409 | `ROBOT_COMMAND_STALE` | TTL budget exhausted before dispatch. |
| 422 | `INVALID_REQUEST` | AI Core validation (`details.field`). |
| 422 | `ROBOT_COMMAND_REJECTED` | Bridge validation (`details.bridge_code`). |
| 503 | `ROBOT_BRIDGE_UNAVAILABLE` | Bridge down or busy. |
| 504 | `ROBOT_BRIDGE_TIMEOUT` | No answer; `details.safe_stop` reports the follow-up stop. |

Expected state change: Bridge `motion_state = moving` for `duration_ms`, then
`last_command.state = completed`, `stop_reason = duration_elapsed`.

### POST /api/v1/robot/stop

- Purpose: stop any active motion. No token. Priority route. Body empty or `{}`.

```http
POST /api/v1/robot/stop HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-Correlation-ID: insomnia-06-stop

{}
```

Response 200:

```json
{"status": "stopped", "bridge_request_id": "aic-<32 hex>",
 "bridge": {"stopped": true, "motion_state": "idle",
            "command": {"action": "forward", "state": "stopped",
                        "stop_reason": "stop_command", "elapsed_ms": 412, "...": "..."}}}
```

`bridge.stopped` is `false` when nothing was moving (still 200). Errors: 422 for a
non-empty body, 503 `ROBOT_BRIDGE_UNAVAILABLE` (stop **not** confirmed), 504.

## 07 - Robotics

Webots and ROS 2 are not connected to AI Core yet. The read-only ROS 2 diagnostics live
in `jamswift-robotics` and are run by the owner in WSL; there is no HTTP endpoint for them.

## 08 - Telemetry

### GET /api/v1/robot/telemetry

```json
{"bridge_request_id": "aic-<32 hex>",
 "evidence": {"source": "mock", "simulated": true, "physical_outcome_verified": false,
              "note": "Mock adapter values are computed by the Bridge, not measured in a simulator."},
 "telemetry": {"source": "mock", "simulated": true, "sequence": 3, "motion_state": "moving",
               "active_command": {"state": "executing", "...": "..."}, "last_command": null,
               "last_stop_reason": null,
               "odometry": {"x_m": 0.0227, "y_m": 0.0, "theta_rad": 0.0,
                            "linear_mps": 0.05, "angular_radps": 0.0},
               "uptime_ms": 8123}}
```

Errors: 503 `ROBOT_BRIDGE_UNAVAILABLE`, 504, 502. Tests: (+) during a 1000 ms forward
command → `moving`, `x_m` increasing between calls; after it → `idle`,
`last_command.state = completed`. `sequence` increases on every call.

## 09 - Failure Scenarios

| # | Request | Expected |
|---|---|---|
| F1 | `POST /api/v1/chat` with header `Content-Type: text/plain` | 415 `UNSUPPORTED_MEDIA_TYPE` |
| F2 | Any request with header `Origin: https://example.com` | 403 `ORIGIN_NOT_ALLOWED` |
| F3 | Any request with `X-Request-ID: bad value!` | 400 `INVALID_HEADER`, value not echoed |
| F4 | curl `--resolve evil.test:8000:127.0.0.1 http://evil.test:8000/health` | 400 `INVALID_HOST` |
| F5 | Robot command without `Authorization` (commands enabled) | 401 `UNAUTHORIZED` |
| F6 | Robot command `linear_speed_mps: 0.2` | 422 `INVALID_REQUEST`, nothing reaches the Bridge |
| F7 | Two robot commands within one second | second → 409 `ROBOT_BUSY` |
| F8 | Robot command, then stop | stop 200, `stop_reason = stop_command` |
| F9 | Stop the Bridge, call robot status / command / stop | 200 `reachable:false` / 503 / 503 |
| F10 | While a chat is running, send a second chat | 409 `INFERENCE_BUSY` |
| F11 | `POST /api/v1/tasks` with `{"task_type": "coding", "instructions": "x", "extra": 1}` | 422 |
| F12 | Request body larger than 1 MiB | 413 `PAYLOAD_TOO_LARGE`, readable response |
| F13 | Kill AI Core while a 3000 ms command runs, then check Bridge status directly | Bridge `last_command.stop_reason = client_disconnected` |

After each scenario, check the AI Core log: request lines show route, status, request ID
and correlation ID only; no token, prompt text or `.env` values.

## Mock end-to-end reference run

Automated reference run during MASTER-01 (2026-12-17) on Windows with temporary
`.env` files derived from the two `.env.example` files, isolated ports (AI Core 18000,
Bridge 18765), the mock adapter and an unreachable inference URL. It is a reference for
the expected results above, **not** owner validation.

| Step | Result |
|---|---|
| `GET /health` | 200, `degraded` (no inference server by design), admission `idle` |
| `GET /api/v1/robot/status` | 200, `reachable: true`, adapter `mock` |
| Command without token | 401 `UNAUTHORIZED` |
| Command `linear_speed_mps: 0.2` | 422 `INVALID_REQUEST` |
| Forward 0.05 m/s, 1000 ms | 202, `state: executing` |
| Second motion while active | 409 `ROBOT_BUSY` |
| Telemetry after ~0.4 s | `moving`, mock `x_m ≈ 0.023` |
| Stop | 200, `stopped: true`, `stop_reason: stop_command` |
| Forward 300 ms, wait 0.8 s, telemetry | `idle`, `completed`, `duration_elapsed` |
| Request with `Origin` header | 403 `ORIGIN_NOT_ALLOWED` |
| Forward 3000 ms, then AI Core process killed | Bridge stopped the motion: `client_disconnected` at ~16 ms elapsed |
| Logs | No `Authorization` or bearer material in either log |

## Upstream activity signal investigation

To evaluate whether llama.cpp exposes a reliable "generation finished" signal in router
mode (owner, manual, read-only):

1. With no request running: `curl http://127.0.0.1:8080/slots` and
   `curl http://127.0.0.1:8080/v1/slots`. Record the HTTP status and whether the body
   lists slots with an `is_processing` (or similar) field.
2. Start a long chat directly against llama.cpp and repeat the calls while it runs.
3. Record whether the field changes, whether it is per model in router mode, and
   whether the endpoint requires a query parameter.

Share the sanitized results. Until then AI Core does not call `/slots`, and recovery
after an ambiguous timeout requires a human and an AI Core restart.
