import logging
import select
import socket
import threading
import time
import uuid
from collections.abc import Callable
from typing import Final

from ai_core.robot.config import RobotConfig
from ai_core.robot.errors import (
    RobotBridgeTimeoutError,
    RobotBridgeUnavailableError,
    RobotCommandStaleError,
    RobotError,
)
from ai_core.robot.protocol import (
    HEADER_BYTES,
    BridgeResponse,
    MessageType,
    build_request,
    encode_frame,
    frame_length,
    parse_response,
)

logger = logging.getLogger(__name__)

RECV_CHUNK_BYTES: Final = 65536

Connector = Callable[[tuple[str, int], float], socket.socket]


def new_bridge_request_id() -> str:
    return f"aic-{uuid.uuid4().hex}"


def _create_connection(address: tuple[str, int], timeout: float) -> socket.socket:
    return socket.create_connection(address, timeout=timeout)


class BridgeClient:
    def __init__(
        self,
        config: RobotConfig,
        *,
        connector: Connector = _create_connection,
        monotonic: Callable[[], float] = time.monotonic,
        id_factory: Callable[[], str] = new_bridge_request_id,
    ) -> None:
        self._config = config
        self._connector = connector
        self._monotonic = monotonic
        self._id_factory = id_factory
        self._control: socket.socket | None = None
        self._control_lock = threading.Lock()

    def request(
        self,
        message_type: MessageType,
        payload: dict[str, object],
        *,
        correlation_id: str,
        deadline: float | None = None,
    ) -> tuple[str, BridgeResponse]:
        if not self._control_lock.acquire(timeout=self._config.io_timeout_s):
            raise RobotBridgeUnavailableError(
                "The Robot Bridge control channel is busy.",
                details={"reason": "control_channel_busy"},
            )
        try:
            ttl_ms = self._ttl_ms(deadline)
            sock = self._ensure_control()
            request_id = self._id_factory()
            frame = encode_frame(
                build_request(
                    message_type,
                    request_id=request_id,
                    correlation_id=correlation_id,
                    ttl_ms=ttl_ms,
                    payload=payload,
                )
            )
            try:
                return request_id, self._exchange(sock, frame, request_id)
            except RobotError:
                self._close_control()
                raise
        finally:
            self._control_lock.release()

    def stop(self, *, correlation_id: str) -> tuple[str, BridgeResponse]:
        request_id = self._id_factory()
        frame = encode_frame(
            build_request(
                MessageType.STOP,
                request_id=request_id,
                correlation_id=correlation_id,
                ttl_ms=self._config.command_ttl_ms,
                payload={},
            )
        )
        sock = self._connect()
        try:
            return request_id, self._exchange(sock, frame, request_id)
        finally:
            _close(sock)

    def close(self) -> None:
        if self._control_lock.acquire(timeout=self._config.io_timeout_s):
            try:
                self._close_control()
            finally:
                self._control_lock.release()

    def _ttl_ms(self, deadline: float | None) -> int:
        ttl_ms = self._config.command_ttl_ms
        if deadline is None:
            return ttl_ms
        remaining_ms = int((deadline - self._monotonic()) * 1000)
        if remaining_ms < 1:
            raise RobotCommandStaleError(details={"stage": "before_send"})
        return min(ttl_ms, remaining_ms)

    def _ensure_control(self) -> socket.socket:
        if self._control is not None and _is_unusable(self._control):
            logger.info("robot bridge control connection was closed; reconnecting")
            self._close_control()
        if self._control is None:
            self._control = self._connect()
        return self._control

    def _connect(self) -> socket.socket:
        address = (self._config.bridge_host, self._config.bridge_port)
        try:
            return self._connector(address, self._config.connect_timeout_s)
        except TimeoutError as exc:
            raise RobotBridgeUnavailableError(
                "Timed out connecting to the Robot Bridge.", details={"reason": "connect_timeout"}
            ) from exc
        except OSError as exc:
            raise RobotBridgeUnavailableError(
                "Could not connect to the Robot Bridge.", details={"reason": "connect_failed"}
            ) from exc

    def _exchange(self, sock: socket.socket, frame: bytes, request_id: str) -> BridgeResponse:
        deadline = self._monotonic() + self._config.io_timeout_s
        try:
            sock.settimeout(self._config.io_timeout_s)
            sock.sendall(frame)
        except TimeoutError as exc:
            raise RobotBridgeTimeoutError(details={"stage": "send"}) from exc
        except OSError as exc:
            raise RobotBridgeUnavailableError(
                "The Robot Bridge connection was lost.", details={"reason": "send_failed"}
            ) from exc
        length = frame_length(self._recv_exact(sock, HEADER_BYTES, deadline))
        body = self._recv_exact(sock, length, deadline)
        return parse_response(body, expected_request_id=request_id)

    def _recv_exact(self, sock: socket.socket, size: int, deadline: float) -> bytes:
        chunks: list[bytes] = []
        remaining = size
        while remaining > 0:
            left = deadline - self._monotonic()
            if left <= 0:
                raise RobotBridgeTimeoutError(details={"stage": "receive"})
            try:
                sock.settimeout(left)
                chunk = sock.recv(min(remaining, RECV_CHUNK_BYTES))
            except TimeoutError as exc:
                raise RobotBridgeTimeoutError(details={"stage": "receive"}) from exc
            except OSError as exc:
                raise RobotBridgeUnavailableError(
                    "The Robot Bridge connection was lost.", details={"reason": "receive_failed"}
                ) from exc
            if not chunk:
                raise RobotBridgeUnavailableError(
                    "The Robot Bridge closed the connection.", details={"reason": "closed"}
                )
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _close_control(self) -> None:
        if self._control is not None:
            _close(self._control)
            self._control = None


def _is_unusable(sock: socket.socket) -> bool:
    try:
        readable, _, errored = select.select([sock], [], [sock], 0)
    except (OSError, ValueError):
        return True
    return bool(readable or errored)


def _close(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        return
