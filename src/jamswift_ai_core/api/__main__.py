"""Run the local inference API: ``python -m jamswift_ai_core.api``.

All settings come only from the ``.env`` file (``--env-file`` selects another
file). The file is required, every variable must be present, and process
environment variables are never read. ``--log-level`` only controls verbosity.
"""

import argparse
import logging
import sys
from collections.abc import Mapping, Sequence
from typing import Final

from jamswift_ai_core.api.app import InferenceApi
from jamswift_ai_core.api.server import create_server
from jamswift_ai_core.common.dotenv import DEFAULT_ENV_FILE, missing_variables, read_dotenv
from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.common.exceptions import JamSwiftError
from jamswift_ai_core.inference import constants as inference_constants
from jamswift_ai_core.inference.client import LocalInferenceClient
from jamswift_ai_core.inference.config import InferenceConfig

ENV_API_HOST: Final = "JAMSWIFT_API_HOST"
ENV_API_PORT: Final = "JAMSWIFT_API_PORT"
REQUIRED_API_ENV: Final = (ENV_API_HOST, ENV_API_PORT)

logger = logging.getLogger("jamswift_ai_core.api")


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, load the ``.env`` file and serve until interrupted.

    Returns:
        ``0`` on a clean shutdown, ``2`` if startup fails.
    """
    parser = argparse.ArgumentParser(description="JamSwift local inference API (loopback only).")
    parser.add_argument(
        "--env-file",
        default=DEFAULT_ENV_FILE,
        help=f"environment file with all settings (default: {DEFAULT_ENV_FILE})",
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    host = ""
    port = 0
    try:
        values = read_dotenv(args.env_file, required=True)
        _require_all(values)
        host = values[ENV_API_HOST].strip()
        port = _parse_port(values[ENV_API_PORT])
        config = InferenceConfig.from_env(values)
        server = create_server(InferenceApi(LocalInferenceClient(config)), host=host, port=port)
    except JamSwiftError as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"Startup failed: could not bind {host}:{port}: {error}", file=sys.stderr)
        return 2

    logger.info("Serving on http://%s:%s (upstream %s)", host, port, config.base_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down.")
    finally:
        server.server_close()
    return 0


def _require_all(values: Mapping[str, str]) -> None:
    missing = missing_variables(
        values,
        (*REQUIRED_API_ENV, *inference_constants.REQUIRED_ENV),
        allow_empty=inference_constants.ENV_ALLOWED_EMPTY,
    )
    if missing:
        raise JamSwiftError(
            "Missing required variables in the .env file: " + ", ".join(missing) + ".",
            code=ErrorCode.INVALID_CONFIG,
            details={"missing": missing},
        )


def _parse_port(raw: str) -> int:
    try:
        port = int(raw)
    except ValueError:
        port = -1
    if not 1 <= port <= 65535:
        raise JamSwiftError(
            f"{ENV_API_PORT} must be an integer between 1 and 65535.",
            code=ErrorCode.INVALID_CONFIG,
            details={ENV_API_PORT: raw},
        )
    return port


if __name__ == "__main__":
    raise SystemExit(main())
