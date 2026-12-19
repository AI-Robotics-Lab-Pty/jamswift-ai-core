# AI Core
Local AI inference engine integrating LLMs, llama.cpp, GPU acceleration, model management, and performance benchmarking for intelligent agents and robotic systems.

## Status

| Component | State |
|---|---|
| Local inference client (AI-01) | Implemented: `ai_core.inference` |
| Local HTTP API for manual testing | Implemented: `ai_core.api` (loopback only, hardened request checks) |
| Task router (AI-02) | Implemented: `ai_core.router`; owner validation pending |
| Robot Bridge gateway | Implemented against the mock Robot Bridge: `ai_core.robot`; owner validation pending, no simulator |
| Local agents, MCP integration | Planned, not implemented |

## Requirements

- Python 3.12+
- A running llama.cpp server (default `http://127.0.0.1:8080/v1`)
- No runtime dependencies (standard library only). Dev tools: `pytest`, `ruff`.

## Setup (Windows, PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install pytest ruff
```

Optionally install the package in editable mode (needed to import it outside the
repository or to use the `ai-core-api` command):

```powershell
python -m pip install -e ".[dev]"
```

## Configuration

All settings come only from a local `.env` file, which Git ignores. The code has no
built-in defaults and ignores process environment variables:

```powershell
Copy-Item .env.example .env
```

Edit `.env` for your machine. Every variable must be present; startup fails with
`INVALID_CONFIG` and the list of missing names otherwise. See
[Environment file](docs/inference-client.md#environment-file) for the syntax. Version
0.2.0 adds `API_*`, `ROUTER_*` and `ROBOT_*` variables and removes the command-line
options; see [Migration from 0.1.0](docs/local-api.md#migration-from-010). Robot
commands stay disabled until you set `ROBOT_COMMANDS_ENABLED=true` and your own
`ROBOT_API_TOKEN`.

## Quick start

```python
from ai_core.inference import ChatMessage, InferenceConfig, LocalInferenceClient

client = LocalInferenceClient(InferenceConfig.from_env_file())
print([m.id for m in client.list_models() if m.is_loaded])

result = client.chat([ChatMessage.user("Reply with exactly: pong")])
print(result.content, result.usage, result.latency_ms)
```

Run the local API (for Insomnia or curl):

```powershell
$env:PYTHONPATH = "src"   # not needed after an editable install
python -m ai_core.api
```

## Checks

```powershell
ruff check .
ruff format --check .
pytest                                                       # unit tests, no server needed
pytest -m integration   # live server, opt-in: LLM_INTEGRATION=1 in .env
```

GitHub Actions runs the same lint and unit test checks on every push and pull request to
`main`, on Ubuntu and Windows ([.github/workflows/ci.yml](.github/workflows/ci.yml)).
Integration tests are skipped there because CI has no `.env` and no llama.cpp server.

## Documentation

- [Inference client](docs/inference-client.md): configuration, public API, error codes.
- [Local API](docs/local-api.md): endpoints, DTOs, request checks and Insomnia usage.
- [Task router](docs/task-router.md): queue, routing policy, inference admission, timeout recovery.
- [Robot gateway](docs/robot-gateway.md): Robot Bridge client, authentication, safety behavior.
- [Manual validation](docs/manual-validation.md): Insomnia procedures for every endpoint.
