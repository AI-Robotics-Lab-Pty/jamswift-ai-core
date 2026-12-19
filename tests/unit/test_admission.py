import pytest

from ai_core.common import ErrorCode
from ai_core.router import (
    AdmissionState,
    Holder,
    InferenceAdmission,
    InferenceBusyError,
    InferenceRecoveringError,
)
from helpers import ManualClock


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def admission(clock: ManualClock) -> InferenceAdmission:
    return InferenceAdmission(clock=clock)


def test_starts_idle(admission: InferenceAdmission) -> None:
    snapshot = admission.snapshot()
    assert snapshot.state is AdmissionState.IDLE
    assert snapshot.holder is None


def test_single_holder_at_a_time(admission: InferenceAdmission) -> None:
    lease = admission.try_acquire(Holder.TASK, "task-1")
    with pytest.raises(InferenceBusyError) as info:
        admission.try_acquire(Holder.CHAT, "req-1")
    assert info.value.code is ErrorCode.INFERENCE_BUSY
    assert info.value.http_status == 409
    admission.release(lease)
    assert admission.state is AdmissionState.IDLE
    admission.release(admission.try_acquire(Holder.CHAT, "req-2"))


def test_chat_yields_to_queued_tasks(admission: InferenceAdmission) -> None:
    with pytest.raises(InferenceBusyError) as info:
        admission.try_acquire(Holder.CHAT, "req-1", queued_tasks=2)
    assert info.value.details == {"queued_tasks": 2}
    assert admission.state is AdmissionState.IDLE
    admission.release(admission.try_acquire(Holder.TASK, "task-1", queued_tasks=2))


def test_stale_lease_release_is_ignored(admission: InferenceAdmission) -> None:
    first = admission.try_acquire(Holder.TASK, "task-1")
    admission.release(first)
    second = admission.try_acquire(Holder.TASK, "task-2")
    admission.release(first)
    assert admission.state is AdmissionState.BUSY
    admission.release(second)


def test_ambiguous_release_blocks_all_inference(
    admission: InferenceAdmission, clock: ManualClock
) -> None:
    lease = admission.try_acquire(Holder.TASK, "task-1")
    admission.release_ambiguous(lease, "UPSTREAM_TIMEOUT")
    clock.advance(3600)
    for holder in Holder:
        with pytest.raises(InferenceRecoveringError) as info:
            admission.try_acquire(holder, "next")
        assert info.value.http_status == 409
    admission.release(lease)
    snapshot = admission.snapshot()
    assert snapshot.state is AdmissionState.RECOVERING
    assert snapshot.recovery_reason == "UPSTREAM_TIMEOUT"
    assert snapshot.recovery_reference == "task-1"
    assert snapshot.recovering_for_s == 3600
    assert snapshot.recoveries == 1


def test_recovering_state_is_not_cleared_by_time(
    admission: InferenceAdmission, clock: ManualClock
) -> None:
    admission.release_ambiguous(admission.try_acquire(Holder.CHAT, "req-1"), "UPSTREAM_TIMEOUT")
    clock.advance(10**6)
    assert admission.state is AdmissionState.RECOVERING


def test_snapshot_dict_reports_recovery_action(admission: InferenceAdmission) -> None:
    admission.release_ambiguous(admission.try_acquire(Holder.TASK, "task-9"), "UPSTREAM_TIMEOUT")
    data = admission.snapshot().to_dict()
    assert data["state"] == "recovering"
    recovery = data["recovery"]
    assert isinstance(recovery, dict)
    assert recovery["reason"] == "UPSTREAM_TIMEOUT"
    assert "restart" in str(recovery["action_required"])


def test_counters(admission: InferenceAdmission) -> None:
    admission.release(admission.try_acquire(Holder.TASK, "a"))
    admission.release(admission.try_acquire(Holder.CHAT, "b"))
    lease = admission.try_acquire(Holder.TASK, "c")
    with pytest.raises(InferenceBusyError):
        admission.try_acquire(Holder.CHAT, "d")
    admission.release(lease)
    snapshot = admission.snapshot()
    assert snapshot.granted == {"task": 2, "chat": 1}
    assert snapshot.conflicts == 1


def test_release_notifies_listeners(admission: InferenceAdmission) -> None:
    calls: list[str] = []
    admission.add_release_listener(lambda: calls.append("released"))
    admission.release(admission.try_acquire(Holder.TASK, "a"))
    assert calls == ["released"]
