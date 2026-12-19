import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from ai_core.router.errors import InferenceBusyError, InferenceRecoveringError


class AdmissionState(StrEnum):
    IDLE = "idle"
    BUSY = "busy"
    RECOVERING = "recovering"


class Holder(StrEnum):
    TASK = "task"
    CHAT = "chat"


@dataclass(frozen=True, slots=True)
class AdmissionLease:
    holder: Holder
    reference: str
    token: int


@dataclass(frozen=True, slots=True)
class AdmissionSnapshot:
    state: AdmissionState
    holder: Holder | None
    reference: str | None
    held_for_s: float | None
    recovery_reason: str | None
    recovery_reference: str | None
    recovering_for_s: float | None
    granted: dict[str, int]
    conflicts: int
    recoveries: int

    def to_dict(self) -> dict[str, object]:
        return {
            "state": str(self.state),
            "holder": str(self.holder) if self.holder else None,
            "reference": self.reference,
            "held_for_s": _round(self.held_for_s),
            "recovery": None
            if self.state is not AdmissionState.RECOVERING
            else {
                "reason": self.recovery_reason,
                "reference": self.recovery_reference,
                "recovering_for_s": _round(self.recovering_for_s),
                "action_required": "Verify that the inference server has finished or "
                "restart it, then restart AI Core.",
            },
            "granted": dict(self.granted),
            "conflicts": self.conflicts,
            "recoveries": self.recoveries,
        }


class InferenceAdmission:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._state = AdmissionState.IDLE
        self._lease: AdmissionLease | None = None
        self._acquired_at: float | None = None
        self._recovery_reason: str | None = None
        self._recovery_reference: str | None = None
        self._recovering_since: float | None = None
        self._next_token = 1
        self._granted = {str(holder): 0 for holder in Holder}
        self._conflicts = 0
        self._recoveries = 0
        self._listeners: list[Callable[[], None]] = []

    def add_release_listener(self, listener: Callable[[], None]) -> None:
        with self._lock:
            self._listeners.append(listener)

    def try_acquire(
        self, holder: Holder, reference: str, *, queued_tasks: int = 0
    ) -> AdmissionLease:
        with self._lock:
            if self._state is AdmissionState.RECOVERING:
                self._conflicts += 1
                raise InferenceRecoveringError(details={"reason": self._recovery_reason})
            if self._state is AdmissionState.BUSY:
                self._conflicts += 1
                raise InferenceBusyError(
                    details={"holder": str(self._lease.holder) if self._lease else None}
                )
            if holder is Holder.CHAT and queued_tasks > 0:
                self._conflicts += 1
                raise InferenceBusyError(
                    "Queued tasks have priority over direct chat requests.",
                    details={"queued_tasks": queued_tasks},
                )
            lease = AdmissionLease(holder, reference, self._next_token)
            self._next_token += 1
            self._lease = lease
            self._acquired_at = self._clock()
            self._state = AdmissionState.BUSY
            self._granted[str(holder)] += 1
            return lease

    def release(self, lease: AdmissionLease) -> None:
        with self._lock:
            if self._lease is None or self._lease.token != lease.token:
                return
            self._lease = None
            self._acquired_at = None
            if self._state is AdmissionState.BUSY:
                self._state = AdmissionState.IDLE
            listeners = list(self._listeners)
        for listener in listeners:
            listener()

    def release_ambiguous(self, lease: AdmissionLease, reason: str) -> None:
        with self._lock:
            if self._lease is None or self._lease.token != lease.token:
                return
            self._lease = None
            self._acquired_at = None
            self._state = AdmissionState.RECOVERING
            self._recovery_reason = reason
            self._recovery_reference = lease.reference
            self._recovering_since = self._clock()
            self._recoveries += 1

    def snapshot(self) -> AdmissionSnapshot:
        with self._lock:
            now = self._clock()
            return AdmissionSnapshot(
                state=self._state,
                holder=self._lease.holder if self._lease else None,
                reference=self._lease.reference if self._lease else None,
                held_for_s=now - self._acquired_at if self._acquired_at is not None else None,
                recovery_reason=self._recovery_reason,
                recovery_reference=self._recovery_reference,
                recovering_for_s=now - self._recovering_since
                if self._recovering_since is not None
                else None,
                granted=dict(self._granted),
                conflicts=self._conflicts,
                recoveries=self._recoveries,
            )

    @property
    def state(self) -> AdmissionState:
        with self._lock:
            return self._state


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)
