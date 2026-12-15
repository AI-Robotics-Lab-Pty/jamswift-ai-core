"""Run the local inference API: ``python -m jamswift_ai_core.api``.

Settings are read from environment variables. A ``.env`` file in the working
directory is loaded first if it exists (``--env-file`` selects another file, which
must then exist). Real environment variables take precedence over the file.
"""

import argparse
import logging
import os
import sys
from collections.abc import MutableMapping, Sequence

from jamswift_ai_core.api.app import InferenceApi
from jamswift_ai_core.api.server import DEFAULT_API_HOST, DEFAULT_API_PORT, create_server
from jamswift_ai_core.common.dotenv import DEFAULT_ENV_FILE, load_dotenv
from jamswift_ai_core.common.error_codes import ErrorCode
from jamswift_ai_core.common.exceptions import JamSwiftError
from jamswift_ai_core.inference.client import LocalInferenceClient
from jamswift_ai_core.inference.config import InferenceConfig

ENV_API_HOST = "JAMSWIFT_API_HOST"
ENV_API_PORT = "JAMSWIFT_API_PORT"

logger = logging.getLogger("jamswift_ai_core.api")


def main(argv: Sequence[str] | None = None, environ: MutableMapping[str, str] | None = None) -> int:
    """Parse arguments, load settings and serve until interrupted.

    Returns:
        ``0`` on a clean shutdown, ``2`` if startup fails.
    """
    env = os.environ if environ is None else environ
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument(
        "--env-file",
        help=f"environment file to load (default: {DEFAULT_ENV_FILE} if it exists)",
    )
    pre_args, _ = pre_parser.parse_known_args(argv)

    try:
        load_dotenv(
            pre_args.env_file or DEFAULT_ENV_FILE,
            required=pre_args.env_file is not None,
            environ=env,
        )
        default_port = _parse_port(env.get(ENV_API_PORT))
    except JamSwiftError as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        return 2

    parser = argparse.ArgumentParser(
        description="JamSwift local inference API (loopback only).", parents=[pre_parser]
    )
    parser.add_argument("--host", default=env.get(ENV_API_HOST) or DEFAULT_API_HOST)
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        config = InferenceConfig.from_env(env)
        server = create_server(
            InferenceApi(LocalInferenceClient(config)), host=args.host, port=args.port
        )
    except JamSwiftError as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"Startup failed: could not bind {args.host}:{args.port}: {error}", file=sys.stderr)
        return 2

    logger.info("Serving on http://%s:%s (upstream %s)", args.host, args.port, config.base_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down.")
    finally:
        server.server_close()
    return 0


def _parse_port(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return DEFAULT_API_PORT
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
