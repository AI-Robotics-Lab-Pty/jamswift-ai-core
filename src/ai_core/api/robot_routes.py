import time
from collections.abc import Callable
from http import HTTPStatus
from typing import Final

from ai_core.api.app import ApiRequest, ApiResponse, InferenceApi, decode_json_body
from ai_core.robot.commands import RobotCommand, parse_stop_body
from ai_core.robot.errors import UnauthorizedError
from ai_core.robot.service import RobotGateway

ROUTE_ROBOT_STATUS: Final = "/api/v1/robot/status"
ROUTE_ROBOT_TELEMETRY: Final = "/api/v1/robot/telemetry"
ROUTE_ROBOT_COMMANDS: Final = "/api/v1/robot/commands"
ROUTE_ROBOT_STOP: Final = "/api/v1/robot/stop"


class RobotRoutes:
    def __init__(
        self, gateway: RobotGateway, *, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        self._gateway = gateway
        self._monotonic = monotonic

    def register(self, api: InferenceApi) -> None:
        api.register(ROUTE_ROBOT_STATUS, {"GET": self._status}, priority=True)
        api.register(ROUTE_ROBOT_TELEMETRY, {"GET": self._telemetry}, priority=False)
        api.register(ROUTE_ROBOT_COMMANDS, {"POST": self._command}, priority=False)
        api.register(ROUTE_ROBOT_STOP, {"POST": self._stop}, priority=True)

    def _status(self, request: ApiRequest) -> ApiResponse:
        return ApiResponse(HTTPStatus.OK, self._gateway.status(request.context.correlation_id))

    def _telemetry(self, request: ApiRequest) -> ApiResponse:
        return ApiResponse(HTTPStatus.OK, self._gateway.telemetry(request.context.correlation_id))

    def _command(self, request: ApiRequest) -> ApiResponse:
        received_at = self._monotonic()
        try:
            self._gateway.authorize(request.authorization)
        except UnauthorizedError as error:
            return ApiResponse.from_error(error, headers={"WWW-Authenticate": "Bearer"})
        command = RobotCommand.from_payload(decode_json_body(request.body))
        result = self._gateway.command(
            command, correlation_id=request.context.correlation_id, received_at=received_at
        )
        return ApiResponse(HTTPStatus.ACCEPTED, result)

    def _stop(self, request: ApiRequest) -> ApiResponse:
        parse_stop_body(request.body, decode_json_body)
        return ApiResponse(HTTPStatus.OK, self._gateway.stop(request.context.correlation_id))
