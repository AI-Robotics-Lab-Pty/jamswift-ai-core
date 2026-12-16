# jamswift-ai-core
Local AI inference engine for the JamSwift ecosystem, integrating LLMs, llama.cpp, GPU acceleration, model management, and performance benchmarking for intelligent agents and robotic systems.

## Status

| Component | State |
|---|---|
| Local inference client (AI-01) | Implemented: `jamswift_ai_core.inference` |
| Local HTTP API for manual testing | Implemented: `jamswift_ai_core.api` (loopback only) |
| Task router (AI-02), MCP integration | Planned, not implemented |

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
repository or to use the `jamswift-ai-api` command):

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
[Environment file](docs/inference-client.md#environment-file) for the syntax.

## Quick start

```python
from jamswift_ai_core.inference import ChatMessage, InferenceConfig, LocalInferenceClient

client = LocalInferenceClient(InferenceConfig.from_env_file())
print([m.id for m in client.list_models() if m.is_loaded])

result = client.chat([ChatMessage.user("Reply with exactly: pong")])
print(result.content, result.usage, result.latency_ms)
```

Run the local API (for Insomnia or curl):

```powershell
$env:PYTHONPATH = "src"   # not needed after an editable install
python -m jamswift_ai_core.api
```

## Checks

```powershell
ruff check .
ruff format --check .
pytest                                                       # unit tests, no server needed
pytest -m integration   # live server, opt-in: JAMSWIFT_LLM_INTEGRATION=1 in .env
```

GitHub Actions runs the same lint and unit test checks on every push and pull request to
`main`, on Ubuntu and Windows ([.github/workflows/ci.yml](.github/workflows/ci.yml)).
Integration tests are skipped there because CI has no `.env` and no llama.cpp server.

## Documentation

- [Inference client](docs/inference-client.md): configuration, public API, error codes.
- [Local API](docs/local-api.md): endpoints, DTOs and Insomnia usage.
