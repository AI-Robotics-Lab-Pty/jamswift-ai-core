# Local task router (AI-02)

Status: **implemented, automated tests pass; owner validation through Insomnia pending**.
Not verified against the live llama.cpp server. Model quality per task type is not
evaluated.

The router accepts typed tasks over HTTP, queues them in a bounded FIFO queue and runs
them one at a time on a single worker thread, reusing `LocalInferenceClient`. It never
retries, never falls back to a cloud provider and never marks an incomplete response as
successful.

## Components

| Module | Responsibility |
|---|---|
| `ai_core.router.models` | `TaskType`, `TaskStatus`, `TaskRequest`, `Route`, `Escalation`, internal `TaskRecord`. |
| `ai_core.router.config` | `RouterConfig.from_env`: strict `.env` parsing and validation. |
| `ai_core.router.policy` | `RoutingPolicy`: deterministic task type → model and token budget mapping, system prompts. |
| `ai_core.router.admission` | `InferenceAdmission`: the single gate shared by router tasks and direct chat. |
| `ai_core.router.service` | `TaskRouter`: queue, worker, expiration, retention, metrics, shutdown. |
| `ai_core.router.views` | JSON representation of a task. |

```mermaid
flowchart LR
    client[Insomnia] -->|POST /api/v1/tasks| api[InferenceApi]
    client -->|POST /api/v1/chat| api
    api -->|submit| router[TaskRouter<br/>bounded FIFO]
    router -->|try_acquire task| adm[InferenceAdmission<br/>idle / busy / recovering]
    api -->|try_acquire chat| adm
    router -->|chat| llm[LocalInferenceClient]
    api -->|chat| llm
    llm --> llama[llama.cpp :8080]
```

## Task lifecycle

| Status | Final | Meaning |
|---|---|---|
| `queued` | no | Accepted and waiting in the FIFO queue. |
| `running` | no | The worker holds the admission and the request is in flight. |
| `succeeded` | yes | Complete response (`finish_reason=stop`, non-empty content) within `ROUTER_MAX_RESULT_CHARS`. |
| `failed` | yes | Upstream or internal error; `error` holds the typed error. |
| `expired` | yes | Waited longer than `ROUTER_QUEUE_TTL_S` (`error.code = TASK_EXPIRED`). |
| `timed_out` | yes | The upstream call hit `ROUTER_TASK_TIMEOUT_S`. The admission enters `recovering`. |
| `needs_human` | yes | The router refused to accept the outcome; `escalation.reason` says why. |
| `cancelled` | yes | Still queued when AI Core shut down (`error.code = SHUTTING_DOWN`). |

`needs_human` reasons:

| Reason | Cause |
|---|---|
| `TRUNCATED_RESPONSE` | `finish_reason=length`. |
| `EMPTY_RESPONSE` | Empty final content. |
| `INCOMPLETE_RESPONSE` | Any other unexpected finish reason. |
| `MODEL_NOT_LOADED` | `ROUTER_ALLOW_MODEL_SWITCH=false` and the routed model is not loaded. No request was sent that could load it. |
| `MODEL_NOT_FOUND` | The routed model is not advertised by llama.cpp. |
| `RESULT_TOO_LARGE` | Content exceeds `ROUTER_MAX_RESULT_CHARS`. |

Incomplete content is never stored in `result`; only metadata (`finish_reason`,
`completion_tokens`) is kept in `escalation.details`.

## Routing policy

Deterministic: the task type alone selects the route. Initial experimental mapping in
`.env.example` (not a quality claim):

| Task type | Model | Max tokens |
|---|---|---|
| `coding` | `qwen2.5-coder-14b-instruct-q4_k_m` | 2048 |
| `testing` | `Qwen3.5-9B-Q4_K_M` | 2048 |
| `documentation` | `Qwen3.5-9B-Q4_K_M` | 2048 |

Each task is sent as a system prompt for its type (code proposals for human review, test
proposals, documentation that must not invent facts) plus one user message:
`instructions`, followed by `\n\nContext:\n` and `context` when present. The system
prompts are constants in `ai_core.router.policy`.

Model switching: with `ROUTER_ALLOW_MODEL_SWITCH=false` the worker calls `GET /models`
first and sends the completion only if the routed model is already loaded. Otherwise
the task ends as `needs_human` (`MODEL_NOT_LOADED`). This prevents automatic tasks from
silently loading another model in router mode.

## Shared inference admission

`InferenceAdmission` has three states:

| State | Meaning | New task execution | Direct chat |
|---|---|---|---|
| `idle` | No inference in flight. | allowed | allowed unless tasks are queued |
| `busy` | One task or one chat holds the lease. | waits | `409 INFERENCE_BUSY` |
| `recovering` | An ambiguous upstream timeout happened. | blocked | `409 INFERENCE_RECOVERING` |

- There is exactly one admission per process, so router tasks and direct chat can never
  overlap.
- Chat uses a non-blocking acquire and is refused while any task is queued, so a stream
  of chat requests cannot starve the queue.
- Releases use a lease token; a stale release cannot free another holder's lease.

## Timeout recovery

A client-side timeout does **not** stop the computation inside llama.cpp. After an
`UPSTREAM_TIMEOUT` (from a task or from direct chat) the server may still be generating,
so starting another inference could overlap with it on the single GPU.

Behavior:

1. The lease is released into the `recovering` state instead of `idle`.
2. New inference is refused: `POST /api/v1/chat` and `POST /api/v1/tasks` return
   `409 INFERENCE_RECOVERING`.
3. Tasks already queued stay queued and expire normally after `ROUTER_QUEUE_TTL_S`.
4. Time alone never clears the state. A successful `GET /models` does not clear it
   either, because it does not prove the generation has finished.
5. Recovery requires a human: confirm that the llama.cpp server is idle (for example
   from its console output or GPU usage), or restart it, then restart AI Core.
   `GET /api/v1/router/status` shows `admission.recovery` with the reason, the task or
   request that timed out, and the elapsed time.

Investigation of upstream activity signals: llama.cpp can expose `GET /slots`, but
whether it is enabled and meaningful in the installed router mode is **unverified**. AI
Core does not call it. Owner procedure to evaluate it is in
[manual-validation.md](manual-validation.md#upstream-activity-signal-investigation). An
automatic recovery path may be added only after that evidence is reviewed.

## Limits and memory

| Limit | Source |
|---|---|
| Queue length | `ROUTER_QUEUE_MAX_SIZE` → `503 QUEUE_FULL` when full |
| Input size | `instructions` + `context` ≤ `ROUTER_MAX_INPUT_CHARS` → `422 INVALID_REQUEST` |
| Result size | content ≤ `ROUTER_MAX_RESULT_CHARS`, else `needs_human` |
| Retained final tasks | `ROUTER_RESULT_RETENTION_MAX` (oldest evicted first) and `ROUTER_RESULT_TTL_S` |
| Request body | 1 MiB (HTTP layer) |

The input text is dropped as soon as a task reaches a final state; only `input_chars`
is kept. Queued and running tasks are never evicted. An upper bound for stored text,
reported as `limits.memory_bound_chars`, is
`queue_max × max_input + retention_max × max_result + max_input + max_result` characters.
With `.env.example` values that is 16 × 32 000 + 100 × 65 536 + 97 536 ≈ 7.2 million
characters (tens of MB in Python string memory in the worst case).

## Shutdown

On `Ctrl+C`: the router stops accepting tasks (`503 SHUTTING_DOWN`), cancels every queued
task, signals the worker and waits up to `ROUTER_SHUTDOWN_GRACE_S` for a running inference.
If it is still running after the grace period it is abandoned (the worker is a daemon
thread) and a warning is logged; the upstream computation may still be running.

All router state is in memory. Restarting AI Core discards tasks and resets the
admission.

## Configuration

All variables are required in `.env` (no defaults). Invalid values fail startup with
`INVALID_CONFIG` naming the variable.

| Variable | Range | `.env.example` |
|---|---|---|
| `ROUTER_QUEUE_MAX_SIZE` | 1-1000 | 16 |
| `ROUTER_QUEUE_TTL_S` | > 0, ≤ 604800 | 600 |
| `ROUTER_TASK_TIMEOUT_S` | > 0, ≤ 3600 (socket timeout used for task inference) | 300 |
| `ROUTER_RESULT_RETENTION_MAX` | 1-10000 | 100 |
| `ROUTER_RESULT_TTL_S` | > 0, ≤ 604800 | 3600 |
| `ROUTER_MAX_INPUT_CHARS` | 1-100000 | 32000 |
| `ROUTER_MAX_RESULT_CHARS` | 1-1000000 | 65536 |
| `ROUTER_ALLOW_MODEL_SWITCH` | boolean | false |
| `ROUTER_SHUTDOWN_GRACE_S` | > 0, ≤ 300 | 10 |
| `ROUTER_MODEL_CODING`, `ROUTER_MODEL_TESTING`, `ROUTER_MODEL_DOCUMENTATION` | model ID, ≤ 200 chars | see policy table |
| `ROUTER_MAX_TOKENS_CODING`, `ROUTER_MAX_TOKENS_TESTING`, `ROUTER_MAX_TOKENS_DOCUMENTATION` | 1-16384 | 2048 |

`ROUTER_TASK_TIMEOUT_S` is applied as the socket timeout of a dedicated inference client.
llama.cpp sends nothing until a non-streaming completion finishes, so in practice it
bounds the whole call.

## HTTP API

### `POST /api/v1/tasks`

Headers: `Content-Type: application/json`; optional `X-Request-ID`, `X-Correlation-ID`.

| Field | Type | Rules |
|---|---|---|
| `task_type` | string | `coding`, `testing` or `documentation`. |
| `instructions` | string | Required, non-blank. |
| `context` | string | Optional, non-blank when present. |

Unknown fields → 422. Combined length above `ROUTER_MAX_INPUT_CHARS` → 422.

Response `202 Accepted` with `Location: /api/v1/tasks/{task_id}` and the task
representation:

```json
{"task_id": "task_5f0c2b6e9d0a4b1c8e3f7a6b5c4d3e2f", "correlation_id": "flow-01",
 "task_type": "documentation", "status": "queued",
 "created_at": "2026-12-17T10:00:00.000Z", "queue_expires_at": "2026-12-17T10:10:00.000Z",
 "started_at": null, "finished_at": null, "input_chars": 48,
 "route": {"model": "Qwen3.5-9B-Q4_K_M", "max_tokens": 2048},
 "result": null, "error": null, "escalation": null}
```

Errors: 400 `INVALID_JSON`, 409 `INFERENCE_RECOVERING`, 415, 422 `INVALID_REQUEST`,
503 `QUEUE_FULL`, 503 `SHUTTING_DOWN`, 503 `SERVER_BUSY`.

### `GET /api/v1/tasks/{task_id}`

Returns the same representation. When `status` is `succeeded`, `result` is:

```json
{"content": "...", "model": "Qwen3.5-9B-Q4_K_M", "finish_reason": "stop",
 "usage": {"prompt_tokens": 80, "completion_tokens": 120, "total_tokens": 200, "cached_tokens": null},
 "timings": {"prompt_tokens": 80, "prompt_ms": 50.0, "prompt_per_second": 1600.0,
             "predicted_tokens": 120, "predicted_ms": 1300.0, "predicted_per_second": 92.3,
             "cache_tokens": null},
 "latency_ms": 1400.0}
```

When `status` is `needs_human`:

```json
{"status": "needs_human", "result": null, "error": null,
 "escalation": {"reason": "TRUNCATED_RESPONSE",
                "message": "The model response is incomplete and was not accepted.",
                "details": {"model": "Qwen3.5-9B-Q4_K_M", "finish_reason": "length",
                            "completion_tokens": 2048}}}
```

Unknown, evicted or malformed IDs → `404 TASK_NOT_FOUND`.

### `GET /api/v1/router/status`

Priority route: answers while an inference is running.

```json
{"state": "running",
 "worker": {"alive": true, "current_task_id": "task_..."},
 "admission": {"state": "busy", "holder": "task", "reference": "task_...",
               "held_for_s": 3.2, "recovery": null,
               "granted": {"task": 4, "chat": 1}, "conflicts": 2, "recoveries": 0},
 "queue": {"size": 1, "capacity": 16, "ttl_s": 600.0},
 "retention": {"stored": 3, "capacity": 100, "ttl_s": 3600.0},
 "policy": {"allow_model_switch": false,
            "routes": {"coding": {"model": "qwen2.5-coder-14b-instruct-q4_k_m", "max_tokens": 2048},
                       "testing": {"model": "Qwen3.5-9B-Q4_K_M", "max_tokens": 2048},
                       "documentation": {"model": "Qwen3.5-9B-Q4_K_M", "max_tokens": 2048}}},
 "limits": {"max_input_chars": 32000, "max_result_chars": 65536,
            "task_timeout_s": 300.0, "memory_bound_chars": 7163136},
 "metrics": {"submitted": 5, "rejected_queue_full": 0, "rejected_recovering": 0,
             "rejected_shutting_down": 0, "started": 4, "succeeded": 3, "failed": 0,
             "expired": 0, "timed_out": 0, "needs_human": 1, "cancelled": 0, "evicted": 0,
             "prompt_tokens_total": 320, "completion_tokens_total": 900,
             "inference_latency_ms_total": 5400.0, "last_latency_ms": 1400.0}}
```

## Tests

`tests/unit/test_router.py`, `test_admission.py`, `test_api_tasks.py` and
`test_api_concurrency.py` cover FIFO order, queue limits, expiration with a manual
clock, model-switch policy, incomplete and oversized results, timeout recovery,
failure isolation, retention, shutdown, chat/task admission conflicts, status
responsiveness during a blocked inference, and capacity exhaustion over real loopback
sockets. All inference is mocked.
