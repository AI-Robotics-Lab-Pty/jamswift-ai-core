"""Run the local inference API: ``python -m jamswift_ai_core.api``."""

import argparse
import logging
import os
import sys
from collections.abc import Sequence

from jamswift_ai_core.api.app import InferenceApi
from jamswift_ai_core.api.server import DEFAULT_API_HOST, DEFAULT_API_PORT, create_server
from jamswift_ai_core.common.exceptions import JamSwiftError
from jamswift_ai_core.inference.client import LocalInferenceClient
from jamswift_ai_core.inference.config import InferenceConfig

ENV_API_HOST = "JAMSWIFT_API_HOST"
ENV_API_PORT = "JAMSWIFT_API_PORT"

logger = logging.getLogger("jamswift_ai_core.api")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JamSwift local inference API (loopback only).")
    parser.add_argument("--host", default=os.environ.get(ENV_API_HOST, DEFAULT_API_HOST))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get(ENV_API_PORT, DEFAULT_API_PORT))
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        config = InferenceConfig.from_env()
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


if __name__ == "__main__":
    raise SystemExit(main())
