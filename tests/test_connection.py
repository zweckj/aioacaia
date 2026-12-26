"""Tests for connecting to a scale and the background tasks of a connection."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakDeviceNotFoundError, BleakError

from aioacaia.const import (
    DEFAULT_CHAR_ID,
    HEARTBEAT_INTERVAL,
    NOTIFY_CHAR_ID,
    OLD_STYLE_CHAR_ID,
)
from aioacaia.encoder import Command
from aioacaia.exceptions import AcaiaDeviceNotFound, AcaiaError
from aioacaia.scale import AcaiaScale

DEVICE = BLEDevice("aa:bb:cc:dd:ee:ff", "LUNAR-123456", None)

real_sleep = asyncio.sleep


@pytest.fixture(autouse=True)
def sleep() -> Iterator[AsyncMock]:
    """Skip delays, but still let other tasks run."""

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


@pytest.fixture(autouse=True)
def establish_connection(client: AsyncMock) -> Iterator[AsyncMock]:
    """Connect to the fake client."""
    with patch("aioacaia.scale.establish_connection", return_value=client) as mock:
        yield mock


@pytest.fixture
async def scale() -> AsyncIterator[AcaiaScale]:
    """Return a new-style scale that is disconnected after the test."""
    scale = AcaiaScale(DEVICE)
    yield scale
    await scale.disconnect()


def background_tasks(scale: AcaiaScale) -> list[asyncio.Task[None]]:
    """Return the running background tasks."""
    assert scale.heartbeat_task and scale.process_queue_task
    return [scale.heartbeat_task, scale.process_queue_task]


async def wait_for_writes(client: AsyncMock, count: int) -> list[tuple[str, bytes]]:
    """Wait until something was written count times, and return those writes."""
    async with asyncio.timeout(1):
        while client.write_gatt_char.await_count < count:
            await real_sleep(0)
    return [call.args for call in client.write_gatt_char.await_args_list[:count]]


async def test_connect_new_style(
    scale: AcaiaScale, client: AsyncMock, sleep: AsyncMock
) -> None:
    """A new-style scale is set up, then kept alive every second."""
    await scale.connect()
    writes = await wait_for_writes(client, 5)

    assert scale.connected
    assert client.start_notify.await_args_list[-1].kwargs == {
        "char_specifier": NOTIFY_CHAR_ID,
        "callback": scale.on_bluetooth_data_received,
    }
    assert writes == [
        (DEFAULT_CHAR_ID, Command.AUTH_PYXIS),
        (DEFAULT_CHAR_ID, Command.NOTIFICATION_REQUEST),
        (DEFAULT_CHAR_ID, Command.AUTH_PYXIS),
        (DEFAULT_CHAR_ID, Command.HEARTBEAT),
        (DEFAULT_CHAR_ID, Command.GET_SETTINGS),
    ]
    sleep.assert_any_await(1)


async def test_connect_old_style(client: AsyncMock, sleep: AsyncMock) -> None:
    """An old-style scale uses one characteristic and only needs heartbeats."""
    scale = AcaiaScale(DEVICE, is_new_style_scale=False)

    await scale.connect()
    writes = await wait_for_writes(client, 4)
    await scale.disconnect()

    assert (
        client.start_notify.await_args_list[-1].kwargs["char_specifier"]
        == OLD_STYLE_CHAR_ID
    )
    assert writes == [
        (OLD_STYLE_CHAR_ID, Command.AUTH_CLASSIC),
        (OLD_STYLE_CHAR_ID, Command.NOTIFICATION_REQUEST),
        (OLD_STYLE_CHAR_ID, Command.HEARTBEAT),
        (OLD_STYLE_CHAR_ID, Command.HEARTBEAT),
    ]
    sleep.assert_any_await(HEARTBEAT_INTERVAL)


async def test_connect_custom_callback(scale: AcaiaScale, client: AsyncMock) -> None:
    """Notifications can be sent to another callback."""
    callback = Mock()

    await scale.connect(callback)

    assert client.start_notify.await_args_list[-1].kwargs["callback"] is callback


async def test_connect_twice(
    scale: AcaiaScale, establish_connection: AsyncMock
) -> None:
    """Connecting again while connected does nothing."""
    await scale.connect()
    await scale.connect()

    establish_connection.assert_awaited_once()


async def test_connect_address(establish_connection: AsyncMock) -> None:
    """An address is looked up once with the given scanner."""
    scanner = Mock(find_device_by_address=AsyncMock(return_value=DEVICE))
    scale = AcaiaScale(DEVICE.address, scanner=scanner)

    await scale.connect(setup_tasks=False)
    await scale.disconnect()
    await scale.connect(setup_tasks=False)

    scanner.find_device_by_address.assert_awaited_once_with(DEVICE.address)
    assert establish_connection.await_args_list[-1].args[1] is DEVICE
    assert scale.mac == "AA:BB:CC:DD:EE:FF"


async def test_connect_address_not_found(establish_connection: AsyncMock) -> None:
    """An address that isn't found with the default scanner is reported."""
    scale = AcaiaScale(DEVICE.address)

    with (
        patch("aioacaia.scale.BleakScanner", spec=BleakScanner) as scanner,
        pytest.raises(AcaiaDeviceNotFound),
    ):
        scanner.return_value.find_device_by_address.return_value = None
        await scale.connect()

    establish_connection.assert_not_awaited()
    assert not scale.connected


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (BleakError(), "Error during connecting to device"),
        (TimeoutError(), "Timeout during connecting to device"),
        (ValueError(), "Unknown error during connecting to device"),
    ],
)
async def test_connect_fails(
    scale: AcaiaScale, establish_connection: AsyncMock, error: Exception, message: str
) -> None:
    """Errors while connecting are translated."""
    establish_connection.side_effect = error

    with pytest.raises(AcaiaError, match=message):
        await scale.connect()

    assert not scale.connected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakDeviceNotFoundError(DEVICE.address), AcaiaDeviceNotFound),
        (TimeoutError(), AcaiaError),
    ],
)
async def test_subscribe_fails(
    scale: AcaiaScale, client: AsyncMock, error: Exception, expected: type[Exception]
) -> None:
    """The connection is closed if subscribing to notifications fails."""
    client.start_notify.side_effect = error

    with pytest.raises(expected):
        await scale.connect()

    assert not scale.connected
    client.disconnect.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakDeviceNotFoundError(DEVICE.address), AcaiaDeviceNotFound),
        (BleakError(), AcaiaError),
        (TimeoutError(), AcaiaError),
        (ValueError(), AcaiaError),
    ],
)
async def test_authentication_fails(
    scale: AcaiaScale, client: AsyncMock, error: Exception, expected: type[Exception]
) -> None:
    """The connection is closed if the first command can't be written."""
    client.write_gatt_char.side_effect = error

    with pytest.raises(expected):
        await scale.connect()

    assert not scale.connected
    client.disconnect.assert_awaited_once()


async def test_connect_cancelled(scale: AcaiaScale, client: AsyncMock) -> None:
    """The connection is closed if connecting is cancelled."""
    client.start_notify.side_effect = asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await scale.connect()

    client.disconnect.assert_awaited_once()


async def test_command_connects_first(scale: AcaiaScale, client: AsyncMock) -> None:
    """A command for a disconnected scale connects and is then written."""
    await scale.tare()

    assert scale.connected
    async with asyncio.timeout(1):
        while (DEFAULT_CHAR_ID, Command.TARE) not in [
            call.args for call in client.write_gatt_char.await_args_list
        ]:
            await real_sleep(0)


async def test_queue_setup_commands(client: AsyncMock) -> None:
    """The setup commands can be sent again through the queue."""
    scale = AcaiaScale(DEVICE)
    await scale.connect(setup_tasks=False)
    client.write_gatt_char.reset_mock()

    await scale.auth()
    await scale.send_weight_notification_request()
    queue_task = asyncio.create_task(scale.process_queue())
    writes = await wait_for_writes(client, 2)
    queue_task.cancel()
    await queue_task

    assert writes == [
        (DEFAULT_CHAR_ID, Command.AUTH_PYXIS),
        (DEFAULT_CHAR_ID, Command.NOTIFICATION_REQUEST),
    ]


async def test_connection_lost(
    client: AsyncMock, establish_connection: AsyncMock
) -> None:
    """A lost connection stops the background tasks and is reported once."""
    notify = Mock()
    scale = AcaiaScale(DEVICE, notify_callback=notify)
    await scale.connect()
    await wait_for_writes(client, 5)
    tasks = background_tasks(scale)

    establish_connection.await_args_list[0].kwargs["disconnected_callback"](client)
    await asyncio.wait(tasks, timeout=1)

    assert not scale.connected
    assert all(task.done() for task in tasks)
    notify.assert_called_once_with()


async def test_reconnect_after_connection_lost(
    scale: AcaiaScale, client: AsyncMock, establish_connection: AsyncMock
) -> None:
    """The background tasks run again after a reconnect."""
    await scale.connect()
    establish_connection.await_args_list[-1].kwargs["disconnected_callback"](client)
    await real_sleep(0)
    client.write_gatt_char.reset_mock()

    await scale.connect()
    writes = await wait_for_writes(client, 5)

    assert (DEFAULT_CHAR_ID, Command.HEARTBEAT) in writes


async def test_write_fails_while_connected(
    scale: AcaiaScale, client: AsyncMock
) -> None:
    """A failed write closes the connection and stops the background tasks."""
    await scale.connect()
    client.write_gatt_char.side_effect = BleakError
    tasks = background_tasks(scale)

    await asyncio.wait(tasks, timeout=1)

    assert all(task.done() for task in tasks)
    assert not scale.connected
    client.disconnect.assert_awaited_once()


async def test_disconnect(scale: AcaiaScale, client: AsyncMock) -> None:
    """Disconnecting stops the background tasks, even if the client fails."""
    client.disconnect.side_effect = BleakError
    await scale.connect()
    tasks = background_tasks(scale)

    await scale.disconnect()

    assert all(task.done() for task in tasks)
    assert not scale.connected
    client.disconnect.assert_awaited_once()
