"""Tests for the commands that can be sent to a scale."""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from aioacaia.const import DEFAULT_CHAR_ID
from aioacaia.encoder import Command
from aioacaia.scale import AcaiaScale

from .common import queued_commands


@pytest.mark.parametrize(
    ("send", "expected"),
    [
        (AcaiaScale.auth, Command.AUTH_PYXIS),
        (AcaiaScale.send_weight_notification_request, Command.NOTIFICATION_REQUEST),
        (AcaiaScale.tare, Command.TARE),
        (AcaiaScale.start_stop_timer, Command.START_TIMER),
        (AcaiaScale.reset_timer, Command.RESET_TIMER),
    ],
)
async def test_command_is_queued(
    connected_scale: AcaiaScale,
    send: Callable[[AcaiaScale], Awaitable[None]],
    expected: Command,
) -> None:
    """Each command is queued for the background task that writes it."""
    await send(connected_scale)

    assert queued_commands(connected_scale) == [(DEFAULT_CHAR_ID, expected)]


async def test_command_connects_first(
    scale: AcaiaScale, establish_connection: AsyncMock
) -> None:
    """A command for a disconnected scale connects on demand."""
    await scale.tare()

    establish_connection.assert_awaited_once()
    assert scale.connected
    assert (DEFAULT_CHAR_ID, Command.TARE) in queued_commands(scale)


async def test_start_stop_timer(
    connected_scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """The timer is started, stopped and then resumed."""
    await connected_scale.start_stop_timer()
    clock.value += 10
    assert connected_scale.timer_running
    assert connected_scale.timer == 10

    await connected_scale.start_stop_timer()
    clock.value += 5
    assert not connected_scale.timer_running
    assert connected_scale.timer == 10

    await connected_scale.start_stop_timer()
    clock.value += 2
    assert connected_scale.timer == 12

    assert [command for _, command in queued_commands(connected_scale)] == [
        Command.START_TIMER,
        Command.STOP_TIMER,
        Command.START_TIMER,
    ]


async def test_reset_running_timer(
    connected_scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """A running timer continues from zero after a reset."""
    await connected_scale.start_stop_timer()
    clock.value += 10

    await connected_scale.reset_timer()
    clock.value += 3

    assert connected_scale.timer == 3
    assert [command for _, command in queued_commands(connected_scale)] == [
        Command.START_TIMER,
        Command.RESET_TIMER,
        Command.START_TIMER,
    ]


async def test_timer_commands_notify(
    connected_scale: AcaiaScale, clock: SimpleNamespace, notify: Mock
) -> None:
    """Each timer command notifies once, after the timer has been updated."""
    scale = connected_scale
    seen: list[tuple[bool, int]] = []
    notify.side_effect = lambda: seen.append((scale.timer_running, scale.timer))

    await scale.start_stop_timer()
    clock.value += 5
    await scale.reset_timer()  # while running: resets and restarts
    clock.value += 3
    await scale.start_stop_timer()
    await scale.reset_timer()  # while stopped

    assert seen == [(True, 0), (True, 0), (False, 3), (False, 0)]
