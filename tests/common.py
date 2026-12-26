"""Helpers shared by the tests."""

import asyncio
from unittest.mock import AsyncMock, Mock

from bleak.backends.device import BLEDevice

from aioacaia.scale import AcaiaScale

DEVICE = BLEDevice("aa:bb:cc:dd:ee:ff", "LUNAR-123456", None)

# The delays of the library are patched out, see the sleep fixture
real_sleep = asyncio.sleep


async def receive(scale: AcaiaScale, *notifications: bytes) -> None:
    """Send notifications to the scale, as bleak does."""
    for data in notifications:
        await scale.on_bluetooth_data_received(Mock(), bytearray(data))


def queued_commands(scale: AcaiaScale) -> list[tuple[str, bytes]]:
    """Return and remove the commands that wait to be written."""
    commands = []
    while not scale._queue.empty():
        commands.append(scale._queue.get_nowait())
        scale._queue.task_done()
    return commands


async def wait_for_writes(client: AsyncMock, count: int) -> list[tuple[str, bytes]]:
    """Wait until something was written count times, and return those writes."""
    async with asyncio.timeout(1):
        while client.write_gatt_char.await_count < count:
            await real_sleep(0)
    return [call.args for call in client.write_gatt_char.await_args_list[:count]]


def background_tasks(scale: AcaiaScale) -> list[asyncio.Task[None]]:
    """Return the background tasks of a connected scale."""
    assert scale.heartbeat_task and scale.process_queue_task
    return [scale.heartbeat_task, scale.process_queue_task]
