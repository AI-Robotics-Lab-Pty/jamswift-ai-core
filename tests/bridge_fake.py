import contextlib
import json
import socket
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

Responder = Callable[[dict[str, object]], dict[str, object] | bytes | None]


def ok_response(request: dict[str, object], payload: dict[str, object]) -> dict[str, object]:
    return {
        "protocol": "jamswift.robot-bridge",
        "version": "0.1",
        "type": "response",
        "request_id": request["request_id"],
        "correlation_id": request["correlation_id"],
        "ok": True,
        "payload": payload,
        "error": None,
    }


def error_response(
    request: dict[str, object], code: str, details: dict[str, object] | None = None
) -> dict[str, object]:
    return {
        "protocol": "jamswift.robot-bridge",
        "version": "0.1",
        "type": "response",
        "request_id": request["request_id"],
        "correlation_id": request["correlation_id"],
        "ok": False,
        "payload": None,
        "error": {"code": code, "message": f"{code} from fake", "details": details or {}},
    }


def command_record(request: dict[str, object], state: str) -> dict[str, object]:
    payload = request["payload"]
    assert isinstance(payload, dict)
    return {
        "request_id": request["request_id"],
        "correlation_id": request["correlation_id"],
        "action": payload.get("action"),
        "linear_speed_mps": payload.get("linear_speed_mps", 0.0),
        "angular_speed_radps": payload.get("angular_speed_radps", 0.0),
        "duration_ms": payload.get("duration_ms"),
        "state": state,
        "stop_reason": None,
        "elapsed_ms": 0,
    }


def default_responder(request: dict[str, object]) -> dict[str, object]:
    kind = request["type"]
    if kind == "command":
        return ok_response(request, {"command": command_record(request, "executing")})
    if kind == "stop":
        return ok_response(request, {"stopped": False, "motion_state": "idle", "command": None})
    if kind == "telemetry":
        return ok_response(
            request,
            {
                "source": "mock",
                "simulated": True,
                "sequence": 1,
                "motion_state": "idle",
                "active_command": None,
                "last_command": None,
                "last_stop_reason": None,
                "odometry": {
                    "x_m": 0.0,
                    "y_m": 0.0,
                    "theta_rad": 0.0,
                    "linear_mps": 0.0,
                    "angular_radps": 0.0,
                },
                "uptime_ms": 10,
            },
        )
    return ok_response(request, {"adapter": "mock", "motion_state": "idle"})


@dataclass
class FakeBridge:
    responder: Responder = default_responder
    requests: list[dict[str, object]] = field(default_factory=list)
    connections: int = 0
    port: int = 0
    release: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(16)
        self.port = self._listener.getsockname()[1]
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.release.set()
        self._listener.close()
        with self._lock:
            for sock in self._sockets:
                sock.close()

    def close_connections(self) -> None:
        with self._lock:
            for sock in self._sockets:
                with contextlib.suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
                sock.close()
            self._sockets.clear()

    def requests_of(self, kind: str) -> list[dict[str, object]]:
        with self._lock:
            return [request for request in self.requests if request["type"] == kind]

    def _accept_loop(self) -> None:
        while True:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            with self._lock:
                self.connections += 1
                self._sockets.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            while True:
                header = _recv_exact(conn, 4)
                if header is None:
                    return
                (length,) = struct.unpack(">I", header)
                body = _recv_exact(conn, length)
                if body is None:
                    return
                request = json.loads(body)
                with self._lock:
                    self.requests.append(request)
                reply = self.responder(request)
                if reply is None:
                    self.release.wait(10)
                    return
                data = reply if isinstance(reply, bytes) else _frame(reply)
                conn.sendall(data)
        except OSError:
            return


def _frame(message: dict[str, object]) -> bytes:
    body = json.dumps(message).encode("utf-8")
    return struct.pack(">I", len(body)) + body


def raw_frame(body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + body


def _recv_exact(conn: socket.socket, size: int) -> bytes | None:
    chunks = []
    remaining = size
    while remaining:
        chunk = conn.recv(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)
