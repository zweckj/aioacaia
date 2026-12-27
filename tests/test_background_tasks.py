"""Tests for the heartbeats and the command queue of a connected scale."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakDeviceNotFoundError, BleakError

from aioacaia.const import DEFAULT_CHAR_ID, HEARTBEAT_INTERVAL, OLD_STYLE_CHAR_ID
from aioacaia.encoder import Command
from aioacaia.scale import AcaiaScale

from .common import (
    DEVICE,
    background_tasks,
    queued_commands,
    real_sleep,
    wait_for_writes,
)


async def test_heartbeats_new_style(
    scale: AcaiaScale, client: AsyncMock, sleep: AsyncMock
) -> None:
    """A new-style scale is authenticated and asked for its settings every second.

    It needs all three commands, in this order.
    """
    await scale.connect()
    writes = await wait_for_writes(client, 8)

    assert (
        writes[2:]
        == [
            (DEFAULT_CHAR_ID, Command.AUTH_PYXIS),
            (DEFAULT_CHAR_ID, Command.HEARTBEAT),
            (DEFAULT_CHAR_ID, Command.GET_SETTINGS),
        ]
        * 2
    )
    sleep.assert_any_await(1)


async def test_heartbeats_old_style(
    old_style_scale: AcaiaScale, client: AsyncMock, sleep: AsyncMock
) -> None:
    """An old-style scale only needs the heartbeat itself."""
    await old_style_scale.connect()
    writes = await wait_for_writes(client, 4)

    assert writes[2:] == [(OLD_STYLE_CHAR_ID, Command.HEARTBEAT)] * 2
    sleep.assert_any_await(HEARTBEAT_INTERVAL)


async def test_slow_writes_do_not_delay_commands(
    scale: AcaiaScale, client: AsyncMock, sleep: AsyncMock
) -> None:
    """A command only waits for one round of heartbeats, however slow the writes are."""
    await scale.connect()
    await wait_for_writes(client, 2)
    can_write = asyncio.Event()

    async def slow_write(*_: object) -> None:
        await can_write.wait()

    client.write_gatt_char.side_effect = slow_write
    heartbeat_rounds = sleep.await_count + 20
    while sleep.await_count < heartbeat_rounds:
        await real_sleep(0)

    await scale.tare()

    commands = [command for _, command in queued_commands(scale)]
    assert commands[-1] == Command.TARE
    assert len(commands) <= 4
    can_write.set()


@pytest.mark.parametrize(
    "error",
    [
        BleakDeviceNotFoundError(DEVICE.address),
        BleakError(),
        TimeoutError(),
        ValueError(),
    ],
)
async def test_write_fails(
    scale: AcaiaScale, client: AsyncMock, error: Exception
) -> None:
    """A failed write closes the connection and stops the background tasks."""
    await scale.connect()
    tasks = background_tasks(scale)
    client.write_gatt_char.side_effect = error

    await asyncio.wait(tasks, timeout=1)

    assert all(task.done() for task in tasks)
    assert not scale.connected
    client.disconnect.assert_awaited_once()


async def test_write_fails_with_queued_commands(
    connected_scale: AcaiaScale, client: AsyncMock
) -> None:
    """Commands behind a failed write don't block a later disconnect."""
    client.write_gatt_char.side_effect = BleakError
    await connected_scale.tare()
    await connected_scale.tare()

    await connected_scale.process_queue()

    client.write_gatt_char.assert_awaited_once()
    await asyncio.wait_for(connected_scale.disconnect(), timeout=0.1)
