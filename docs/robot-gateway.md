# Robot gateway (mock integration)

Status: **implemented and tested against the mock Robot Bridge only**. Owner validation
through Insomnia is pending. There is no ROS 2 adapter, no Webots integration and no
verified simulated motion. Robotics is virtual only.

AI Core is the single HTTP entry point for robot operations. It talks to the Robot Bridge
over TCP using Bridge protocol v0.1, whose canonical specification lives in the
`jamswift-robot-bridge` repository (`docs/protocol.md`). AI Core never talks to ROS 2.

## Components

| Module | Responsibility |
|---|---|
| `ai_core.robot.config` | `RobotConfig.from_env`: Bridge address, timeouts, TTL, enable flag, token. |
| `ai_core.robot.protocol` | Consumer-side encoder and response parser pinned to protocol v0.1. |
| `ai_core.robot.client` | `BridgeClient`: persistent control connection and separate stop connections. |
| `ai_core.robot.commands` | `RobotCommand`: strict allowlist and limits for motion commands. |
| `ai_core.robot.service` | `RobotGateway`: authorization, status, telemetry, commands, stop, safe stop. |
| `ai_core.api.robot_routes` | HTTP routes. |

The consumer-side protocol code is a deliberate, minimal mirror of the Bridge's
canonical schema. `tests/contract/bridge_v0_1/` holds copies of the Bridge's golden
examples (`examples/messages/*.json` in Bridge 0.1.0); contract tests check that AI Core
builds identical requests and parses every response. When the Bridge protocol changes,
copy the new examples and update the version pin.

## Connections

```mermaid
sequenceDiagram
    participant C as Insomnia
    participant A as AI Core :8000
    participant B as Robot Bridge :8765 (mock)
    C->>A: POST /api/v1/robot/commands (Bearer)
    A->>A: auth, allowlist, limits, TTL budget
    A->>B: command on persistent control connection
    B-->>A: ok, state "executing"
    A-->>C: 202 accepted (acceptance only)
    C->>A: POST /api/v1/robot/stop
    A->>B: stop on a new short-lived connection
    B-->>A: ok, stopped
    A-->>C: 200 stopped
```

- **Control connection**: one persistent TCP connection carries `command`, `status` and
  `telemetry`, one request at a time (guarded by a lock with a timeout of
  `ROBOT_BRIDGE_IO_TIMEOUT_S`). The Bridge treats this connection as the owner of the
  motion it starts: if it closes for any reason, the Bridge stops the motion
  (`stop_reason = client_disconnected`). Before each request, AI Core checks whether the
  Bridge closed the idle connection and reconnects **before** sending, so nothing is
  ever re-sent.
- **Stop connection**: every stop opens a new connection, sends one `stop` frame, reads
  the response and closes. It never waits for the control lock, the inference
  admission, the task queue or a general HTTP slot. If the Bridge's general connection
  slots are full, the Bridge's reserved stop-only slot accepts it.

## Safety behavior

| Situation | Behavior |
|---|---|
| Motion request while another is active | Bridge returns `ROBOT_BUSY` → HTTP 409. No state change. |
| Stop | Always allowed, no token required, priority HTTP slot, separate TCP connection. |
| Command HTTP request takes too long | The command deadline is `ROBOT_COMMAND_TTL_MS` from HTTP receipt (monotonic clock). If it has passed before sending → `409 ROBOT_COMMAND_STALE`, nothing sent. Otherwise the remaining budget is sent as `ttl_ms`; the Bridge refuses to start the command after it. |
| Bridge does not answer a command | `504 ROBOT_BRIDGE_TIMEOUT`. AI Core closes the control connection (the Bridge then stops the motion it owns) and sends an explicit stop on a new connection; `details.safe_stop` is `sent` or `failed`. |
| AI Core process exits or crashes | The control connection closes and the Bridge stops the motion. Verified in the mock end-to-end run. |
| AI Core shutdown (`Ctrl+C`) | If commands are enabled, AI Core sends a stop before exiting. |
| Bridge watchdog and duration limit | Enforced by the Bridge independently of AI Core. |

**Acceptance is not completion.** A `202` means the Bridge validated the command and
dispatched it to its adapter (`state = executing` or `dispatched`). It does not prove that
anything moved. With the mock adapter, telemetry values are computed by the Bridge and
are not measurements; every telemetry response reports
`evidence.physical_outcome_verified = false`.

## Authentication

- `POST /api/v1/robot/commands` requires `Authorization: Bearer <ROBOT_API_TOKEN>`.
  The scheme is case-insensitive; the token is compared in constant time.
- With `ROBOT_COMMANDS_ENABLED=false` (the `.env.example` value) commands return
  `403 ROBOT_COMMANDS_DISABLED` before any token check, and `ROBOT_API_TOKEN` may be empty.
- With `ROBOT_COMMANDS_ENABLED=true`, startup requires a token of 32-256 printable ASCII
  characters without spaces. Generate one locally, for example
  `python -c "import secrets; print(secrets.token_urlsafe(32))"`, and put it only in your
  `.env` and in a private Insomnia environment.
- `POST /api/v1/robot/stop`, `GET /api/v1/robot/status` and `GET /api/v1/robot/telemetry`
  need no token. Stop is deliberately unauthenticated so that a missing or wrong token
  can never prevent stopping; the S1 header checks (Host, Origin, Content-Type) still
  apply.
- The token is never logged, echoed in errors or included in `repr` output.

## Command validation (AI Core side)

Exact fields per action; unknown fields are rejected. These are provisional software
limits (owner decision D10), not validated against the Webots e-puck.

| Action | Fields | Limits |
|---|---|---|
| `forward`, `backward` | `action`, `linear_speed_mps`, `duration_ms` | 0 < speed ≤ 0.10 m/s |
| `left`, `right` | `action`, `angular_speed_radps`, `duration_ms` | 0 < speed ≤ 1.0 rad/s |
| all | `duration_ms` | integer 1-3000 |

Speeds must be JSON numbers (not booleans or strings) and finite; `NaN` and `Infinity`
are rejected as invalid JSON, and overflowing literals such as `1e400` are rejected as
out of range. The Bridge validates everything again and may enforce lower limits from
its own `.env`.

## Error mapping

| Bridge error code | HTTP | AI Core code |
|---|---|---|
| `ROBOT_BUSY` | 409 | `ROBOT_BUSY` |
| `STALE_COMMAND` | 409 | `ROBOT_COMMAND_STALE` |
| `INVALID_MESSAGE`, `INVALID_VALUE`, `UNKNOWN_ACTION`, `DUPLICATE_REQUEST` | 422 | `ROBOT_COMMAND_REJECTED` |
| `ADAPTER_UNAVAILABLE`, `ADAPTER_FAILURE`, `SHUTTING_DOWN`, `SERVER_BUSY`, `STOP_ONLY_CONNECTION` | 503 | `ROBOT_BRIDGE_UNAVAILABLE` |
| framing, encoding, JSON, protocol and version errors | 502 | `ROBOT_PROTOCOL_ERROR` |
| `INTERNAL_ERROR` and unknown codes | 502 | `ROBOT_BRIDGE_ERROR` |

AI Core-side errors: `401 UNAUTHORIZED` (with `WWW-Authenticate: Bearer`),
`403 ROBOT_COMMANDS_DISABLED`, `503 ROBOT_BRIDGE_UNAVAILABLE` (connection refused, lost or
control channel busy), `504 ROBOT_BRIDGE_TIMEOUT`, `502 ROBOT_PROTOCOL_ERROR` (malformed or
mismatched response). Mapped errors carry `details.bridge_code`, a truncated
`details.bridge_message` and scalar Bridge details prefixed with `bridge_`.

## Configuration

All variables are required in `.env`.

| Variable | Rules | `.env.example` |
|---|---|---|
| `ROBOT_BRIDGE_HOST` | loopback host | `127.0.0.1` |
| `ROBOT_BRIDGE_PORT` | 1-65535 | `8765` |
| `ROBOT_BRIDGE_CONNECT_TIMEOUT_S` | > 0, ≤ 30 | `2` |
| `ROBOT_BRIDGE_IO_TIMEOUT_S` | > 0, ≤ 30 | `2` |
| `ROBOT_COMMAND_TTL_MS` | 1-10000 | `2000` |
| `ROBOT_COMMANDS_ENABLED` | boolean | `false` |
| `ROBOT_API_TOKEN` | empty when disabled; 32-256 printable ASCII, no spaces, when enabled | empty |

## HTTP endpoints

| Method | Path | Token | Priority slot | Success |
|---|---|---|---|---|
| GET | `/api/v1/robot/status` | no | yes | 200 (also when the Bridge is down: `reachable=false`) |
| GET | `/api/v1/robot/telemetry` | no | no | 200 |
| POST | `/api/v1/robot/commands` | yes | no | 202 |
| POST | `/api/v1/robot/stop` | no | yes | 200 |

Request and response examples for each endpoint are in
[manual-validation.md](manual-validation.md).

## Verification status

| Item | Status |
|---|---|
| Unit, contract and API tests with a fake Bridge (`tests/unit/test_robot_*.py`) | Passed locally (Windows) |
| Mock end-to-end run: real AI Core + real Robot Bridge 0.1.0 (mock adapter) on Windows loopback, isolated ports | Automated reference run in MASTER-01; see [manual-validation.md](manual-validation.md#mock-end-to-end-reference-run) |
| Owner validation through Insomnia | Pending |
| Bridge in WSL2, ROS 2 adapter, Webots e-puck | Not implemented / not verified |
