import logging
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

from ai_core.api.app import InferenceApi
from ai_core.api.config import REQUIRED_ENV as API_REQUIRED_ENV
from ai_core.api.config import ApiConfig
from ai_core.api.robot_routes import RobotRoutes
from ai_core.api.server import create_server
from ai_core.common.dotenv import DEFAULT_ENV_FILE, load_required_env
from ai_core.common.exceptions import AiCoreError
from ai_core.inference import constants as inference_constants
from ai_core.inference.client import LocalInferenceClient
from ai_core.inference.config import InferenceConfig
from ai_core.robot.client import BridgeClient
from ai_core.robot.config import ENV_ALLOWED_EMPTY as ROBOT_ALLOWED_EMPTY
from ai_core.robot.config import REQUIRED_ENV as ROBOT_REQUIRED_ENV
from ai_core.robot.config import RobotConfig
from ai_core.robot.service import RobotGateway
from ai_core.router.admission import InferenceAdmission
from ai_core.router.config import REQUIRED_ENV as ROUTER_REQUIRED_ENV
from ai_core.router.config import RouterConfig
from ai_core.router.service import TaskRouter

REQUIRED_ENV: Final = (
    *API_REQUIRED_ENV,
    *inference_constants.REQUIRED_ENV,
    *ROUTER_REQUIRED_ENV,
    *ROBOT_REQUIRED_ENV,
)
ALLOWED_EMPTY: Final = inference_constants.ENV_ALLOWED_EMPTY | ROBOT_ALLOWED_EMPTY
CLI_REMOVED_MESSAGE: Final = (
    "Startup failed: command-line options are not supported; every setting comes from "
    "the .env file in the working directory."
)

logger = logging.getLogger("ai_core.api")


@dataclass(frozen=True, slots=True)
class Application:
    config: ApiConfig
    api: InferenceApi
    router: TaskRouter
    robot: RobotGateway


def build_application(values: Mapping[str, str]) -> Application:
    api_config = ApiConfig.from_env(values)
    inference_config = InferenceConfig.from_env(values)
    router_config = RouterConfig.from_env(values)
    robot_config = RobotConfig.from_env(values)
    admission = InferenceAdmission()
    task_client = LocalInferenceClient(
        replace(inference_config, timeout_s=router_config.task_timeout_s)
    )
    router = TaskRouter(task_client, router_config, admission)
    api = InferenceApi(
        LocalInferenceClient(inference_config),
        admission=admission,
        router=router,
        allow_model_switch=api_config.allow_model_switch,
    )
    robot = RobotGateway(robot_config, BridgeClient(robot_config))
    RobotRoutes(robot).register(api)
    return Application(api_config, api, router, robot)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments:
        print(CLI_REMOVED_MESSAGE, file=sys.stderr)
        return 2
    try:
        values = load_required_env(DEFAULT_ENV_FILE, REQUIRED_ENV, allow_empty=ALLOWED_EMPTY)
        application = build_application(values)
        config = application.config
        server = create_server(
            application.api,
            host=config.host,
            port=config.port,
            max_concurrent_requests=config.max_concurrent_requests,
        )
    except AiCoreError as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"Startup failed: could not bind the API port: {error.strerror}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=config.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logger.info("Serving on http://%s:%s", config.host, config.port)
    application.router.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down.")
    finally:
        application.robot.shutdown()
        application.router.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
