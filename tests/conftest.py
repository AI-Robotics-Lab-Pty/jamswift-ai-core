import pytest

from ai_core.inference import LocalInferenceClient
from helpers import FakeClock, FakeTransport, make_config


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def client(transport: FakeTransport) -> LocalInferenceClient:
    return LocalInferenceClient(make_config(), transport=transport, clock=FakeClock())
