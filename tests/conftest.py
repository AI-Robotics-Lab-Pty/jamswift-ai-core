import pytest

from helpers import FakeClock, FakeTransport
from jamswift_ai_core.inference import InferenceConfig, LocalInferenceClient


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def client(transport: FakeTransport) -> LocalInferenceClient:
    return LocalInferenceClient(InferenceConfig(), transport=transport, clock=FakeClock())
