"""Fixtures shared by the tests."""

from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from aioacaia.scale import AcaiaScale

from .common import DEVICE, real_sleep


@pytest.fixture
def clock() -> Iterator[SimpleNamespace]:
    """Control the monotonic clock the scale reads."""
    now = SimpleNamespace(value=1000.0)
    with patch("aioacaia.scale.time.monotonic", lambda: now.value):
        yield now


@pytest.fixture
def sleep() -> Iterator[AsyncMock]:
    """Skip the delays of the library, but still let other tasks run."""

    async def yield_to_other_tasks(_: float) -> None:
        await real_sleep(0)

    with patch(
        "aioacaia.scale.asyncio.sleep", side_effect=yield_to_other_tasks
    ) as mock:
        yield mock


@pytest.fixture
def client() -> AsyncMock:
    """Return the client of an established connection."""
    return AsyncMock()


@pytest.fixture
def establish_connection(client: AsyncMock, sleep: AsyncMock) -> Iterator[AsyncMock]:
    """Connect to the fake client instead of a real device."""
    mock = AsyncMock(return_value=client)
    with (
        patch("aioacaia.discovery.establish_connection", mock),
        patch("aioacaia.scale.establish_connection", mock),
    ):
        yield mock


@pytest.fixture
def scanner() -> Mock:
    """Return a scanner that finds the device."""
    return Mock(
        discover=AsyncMock(return_value=[DEVICE]),
        find_device_by_address=AsyncMock(return_value=DEVICE),
    )


@pytest.fixture
def notify() -> Mock:
    """Return the callback the scale calls when its state changes."""
    return Mock()


@pytest.fixture
async def scale(
    establish_connection: AsyncMock, notify: Mock
) -> AsyncIterator[AcaiaScale]:
    """Return a new-style scale that isn't connected yet."""
    scale = AcaiaScale(DEVICE, notify_callback=notify)
    yield scale
    await scale.disconnect()


@pytest.fixture
async def old_style_scale(
    establish_connection: AsyncMock,
) -> AsyncIterator[AcaiaScale]:
    """Return an old-style scale that isn't connected yet."""
    scale = AcaiaScale(DEVICE, is_new_style_scale=False)
    yield scale
    await scale.disconnect()


@pytest.fixture
async def connected_scale(scale: AcaiaScale, client: AsyncMock) -> AcaiaScale:
    """Return a connected scale without background tasks, so commands stay queued."""
    await scale.connect(setup_tasks=False)
    client.reset_mock()
    return scale
