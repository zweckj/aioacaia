"""Tests for connecting to and disconnecting from a scale."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakDeviceNotFoundError, BleakError
from bleak_retry_connector import BleakNotFoundError

from aioacaia.const import DEFAULT_CHAR_ID, NOTIFY_CHAR_ID, OLD_STYLE_CHAR_ID
from aioacaia.encoder import Command
from aioacaia.exceptions import AcaiaDeviceNotFound, AcaiaError
from aioacaia.scale import AcaiaScale

from .common import DEVICE, background_tasks, queued_commands, wait_for_writes


async def test_connect_new_style(scale: AcaiaScale, client: AsyncMock) -> None:
    """A new-style scale is subscribed to and authenticated without the queue."""
    await scale.connect(setup_tasks=False)

    assert scale.connected
    client.start_notify.assert_awaited_once_with(
        char_specifier=NOTIFY_CHAR_ID, callback=scale.on_bluetooth_data_received
    )
    assert await wait_for_writes(client, 2) == [
        (DEFAULT_CHAR_ID, Command.AUTH_PYXIS),
        (DEFAULT_CHAR_ID, Command.NOTIFICATION_REQUEST),
    ]
    assert queued_commands(scale) == []


async def test_connect_old_style(
    old_style_scale: AcaiaScale, client: AsyncMock
) -> None:
    """An old-style scale has its own authentication and only one characteristic."""
    await old_style_scale.connect(setup_tasks=False)

    client.start_notify.assert_awaited_once_with(
        char_specifier=OLD_STYLE_CHAR_ID,
        callback=old_style_scale.on_bluetooth_data_received,
    )
    assert await wait_for_writes(client, 2) == [
        (OLD_STYLE_CHAR_ID, Command.AUTH_CLASSIC),
        (OLD_STYLE_CHAR_ID, Command.NOTIFICATION_REQUEST),
    ]


async def test_connect_custom_callback(scale: AcaiaScale, client: AsyncMock) -> None:
    """Notifications can be sent to another callback."""
    callback = Mock()

    await scale.connect(callback)

    client.start_notify.assert_awaited_once_with(
        char_specifier=NOTIFY_CHAR_ID, callback=callback
    )


async def test_connect_twice(
    scale: AcaiaScale, establish_connection: AsyncMock
) -> None:
    """Connecting again while connected does nothing."""
    await scale.connect()
    await scale.connect()

    establish_connection.assert_awaited_once()


async def test_connect_address(establish_connection: AsyncMock, scanner: Mock) -> None:
    """An address is looked up once with the given scanner."""
    scale = AcaiaScale(DEVICE.address, scanner=scanner)

    await scale.connect(setup_tasks=False)
    await scale.disconnect()
    await scale.connect(setup_tasks=False)

    scanner.find_device_by_address.assert_awaited_once_with(DEVICE.address)
    assert establish_connection.await_args_list[-1].args[1] is DEVICE
    assert scale.mac == "AA:BB:CC:DD:EE:FF"


async def test_connect_address_not_found(
    establish_connection: AsyncMock, scanner: Mock
) -> None:
    """An address that isn't found with the default scanner is reported."""
    scanner.find_device_by_address.return_value = None
    scale = AcaiaScale(DEVICE.address)

    with (
        patch("aioacaia.scale.BleakScanner", return_value=scanner),
        pytest.raises(AcaiaDeviceNotFound, match="AA:BB:CC:DD:EE:FF not found"),
    ):
        await scale.connect()

    establish_connection.assert_not_awaited()
    assert not scale.connected


async def test_connect_address_lookup_error(
    establish_connection: AsyncMock, scanner: Mock
) -> None:
    """An error while looking up an address is translated."""
    scanner.find_device_by_address.side_effect = BleakError
    scale = AcaiaScale(DEVICE.address, scanner=scanner)

    with pytest.raises(AcaiaError, match="Error looking up device"):
        await scale.connect()

    establish_connection.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "expected", "message"),
    [
        (
            BleakDeviceNotFoundError(DEVICE.address),
            AcaiaDeviceNotFound,
            "AA:BB:CC:DD:EE:FF not found",
        ),
        (BleakNotFoundError(), AcaiaDeviceNotFound, "AA:BB:CC:DD:EE:FF not found"),
        (BleakError(), AcaiaError, "Error during connecting"),
        (TimeoutError(), AcaiaError, "Timeout during connecting"),
        (ValueError(), AcaiaError, "Unknown error during connecting"),
    ],
)
async def test_connect_fails(
    scale: AcaiaScale,
    establish_connection: AsyncMock,
    error: Exception,
    expected: type[Exception],
    message: str,
) -> None:
    """Errors while connecting are translated."""
    establish_connection.side_effect = error

    with pytest.raises(expected, match=message):
        await scale.connect()

    assert not scale.connected


@pytest.mark.parametrize("step", ["start_notify", "write_gatt_char"])
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakDeviceNotFoundError(DEVICE.address), AcaiaDeviceNotFound),
        (BleakError(), AcaiaError),
        (TimeoutError(), AcaiaError),
        (asyncio.CancelledError(), asyncio.CancelledError),
    ],
)
async def test_setup_fails(
    scale: AcaiaScale,
    client: AsyncMock,
    step: str,
    error: BaseException,
    expected: type[BaseException],
) -> None:
    """The connection is closed again if subscribing or authenticating fails."""
    getattr(client, step).side_effect = error

    with pytest.raises(expected):
        await scale.connect()

    assert not scale.connected
    client.disconnect.assert_awaited_once()


async def test_connect_waits_out_reconnect_cooldown(
    scale: AcaiaScale, sleep: AsyncMock, clock: SimpleNamespace
) -> None:
    """A recent disconnect delays setup, even if the system clock was changed."""
    with patch("aioacaia.scale.time.time", return_value=5000.0):
        scale.device_disconnected_handler()
    clock.value += 10

    with patch("aioacaia.scale.time.time", return_value=100.0):
        await scale.connect(setup_tasks=False)

    assert sleep.await_args_list[0].args == (5.0,)
    assert scale.connected
    # Home Assistant shows it in the diagnostics, so it stays a time of day
    assert scale.last_disconnect_time == 5000.0


async def test_concurrent_commands_connect_once(
    scale: AcaiaScale, client: AsyncMock, establish_connection: AsyncMock
) -> None:
    """Commands that are sent at the same time share one connection."""
    await asyncio.gather(scale.tare(), scale.start_stop_timer())

    establish_connection.assert_awaited_once()
    writes = [command for _, command in await wait_for_writes(client, 7)]
    assert {Command.TARE, Command.START_TIMER} <= set(writes)


async def test_waiting_connect_tries_again(
    scale: AcaiaScale, client: AsyncMock, establish_connection: AsyncMock
) -> None:
    """A failed connection only fails the call that started it."""
    establish_connection.side_effect = [BleakError(), client]

    results = await asyncio.gather(
        scale.connect(), scale.connect(), return_exceptions=True
    )

    assert isinstance(results[0], AcaiaError)
    assert results[1] is None
    assert scale.connected


async def test_late_disconnect_of_earlier_connection(
    scale: AcaiaScale, establish_connection: AsyncMock, notify: Mock
) -> None:
    """An earlier connection can't close the current one."""
    earlier_client, current_client = AsyncMock(), AsyncMock()
    establish_connection.side_effect = [earlier_client, current_client]
    await scale.connect()
    await scale.disconnect()
    await scale.connect()
    disconnected = establish_connection.call_args.kwargs["disconnected_callback"]

    disconnected(earlier_client)
    assert scale.connected
    notify.assert_not_called()

    disconnected(current_client)
    assert not scale.connected
    notify.assert_called_once_with()


async def test_disconnect_starts_reconnect_cooldown(
    scale: AcaiaScale, client: AsyncMock, establish_connection: AsyncMock
) -> None:
    """The callback of a client that is being disconnected isn't ignored."""
    await scale.connect()
    disconnected = establish_connection.call_args.kwargs["disconnected_callback"]
    client.disconnect.side_effect = lambda: disconnected(client)

    await scale.disconnect()

    assert scale.last_disconnect_time is not None


async def test_connection_lost(
    scale: AcaiaScale,
    client: AsyncMock,
    establish_connection: AsyncMock,
    notify: Mock,
) -> None:
    """A lost connection stops the timer and background tasks and is reported once."""
    await scale.connect()
    await wait_for_writes(client, 5)
    tasks = background_tasks(scale)
    scale.timer_running = True

    establish_connection.await_args_list[0].kwargs["disconnected_callback"](client)
    await asyncio.wait(tasks, timeout=1)

    assert not scale.connected
    assert not scale.timer_running
    assert scale.last_disconnect_time is not None
    assert all(task.done() for task in tasks)
    notify.assert_called_once_with()


def test_connection_lost_without_event_loop(notify: Mock) -> None:
    """The handler can also be called from outside of the event loop."""
    scale = AcaiaScale(DEVICE, notify_callback=notify)
    scale.connected = True

    scale.device_disconnected_handler()

    assert not scale.connected
    notify.assert_called_once_with()


async def test_reconnect_after_connection_lost(
    scale: AcaiaScale, client: AsyncMock
) -> None:
    """The background tasks run again after a reconnect."""
    await scale.connect()
    tasks = background_tasks(scale)
    scale.device_disconnected_handler()
    await asyncio.wait(tasks, timeout=1)
    client.reset_mock()

    await scale.connect()

    assert (DEFAULT_CHAR_ID, Command.HEARTBEAT) in await wait_for_writes(client, 5)


@pytest.mark.parametrize("error", [None, BleakError()])
async def test_disconnect(
    scale: AcaiaScale, client: AsyncMock, error: Exception | None
) -> None:
    """Disconnecting stops the background tasks, even if the client fails."""
    client.disconnect.side_effect = error
    await scale.connect()
    tasks = background_tasks(scale)

    await scale.disconnect()

    assert not scale.connected
    assert all(task.done() for task in tasks)
    client.disconnect.assert_awaited_once()
