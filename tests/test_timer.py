"""Tests for following the timer of the scale."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from aioacaia.scale import _TIMER_COMMAND_SETTLE_TIME, AcaiaScale

from .common import receive
from .fixtures import messages as m

STOPPED_AT_42S = m.frame(7, bytes([0, 42, 0]))


async def test_start_button(scale: AcaiaScale, clock: SimpleNamespace) -> None:
    """The start button on the scale starts the timer."""
    assert scale.timer == 0

    await receive(scale, m.BUTTON_START)
    clock.value += 10

    assert scale.timer_running
    assert scale.timer == 10


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(m.BUTTON_STOP, 10, id="stop"),
        pytest.param(m.BUTTON_STOP_TIME, 90, id="stop_with_time"),
        pytest.param(m.BUTTON_RESET, 0, id="reset"),
    ],
)
async def test_button_while_running(
    connected_scale: AcaiaScale, clock: SimpleNamespace, raw: bytes, expected: int
) -> None:
    """The other buttons stop the timer, at the reported time if there is one."""
    await connected_scale.start_stop_timer()
    clock.value += 10

    await receive(connected_scale, raw)
    clock.value += 5

    assert not connected_scale.timer_running
    assert connected_scale.timer == expected


async def test_start_and_stop_button(
    scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """Pressing different buttons after each other keeps the elapsed time."""
    await receive(scale, m.BUTTON_START)
    clock.value += 10
    await receive(scale, m.BUTTON_STOP)
    clock.value += 5
    assert not scale.timer_running
    assert scale.timer == 10

    await receive(scale, m.BUTTON_START)
    clock.value += 2
    await receive(scale, m.BUTTON_STOP)
    assert scale.timer == 12


async def test_start_button_after_stop_command(
    connected_scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """A timer that was stopped by a command is resumed with the button."""
    await receive(connected_scale, m.BUTTON_START)
    clock.value += 10
    await connected_scale.start_stop_timer()

    await receive(connected_scale, m.BUTTON_START)
    clock.value += 2

    assert connected_scale.timer_running
    assert connected_scale.timer == 12


async def test_stop_button_twice(scale: AcaiaScale, clock: SimpleNamespace) -> None:
    """A second press of the stop button resets the timer."""
    scale.timer_running = True
    await receive(scale, STOPPED_AT_42S, m.BUTTON_STOP)
    assert scale.timer == 42

    await receive(scale, m.BUTTON_STOP)
    assert scale.timer == 0


async def test_reported_time_while_stopped(
    scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """The time reported by the scale doesn't advance while it is stopped."""
    await receive(scale, m.TIMER)
    clock.value += 5
    assert scale.timer == 90

    await receive(scale, m.REAL_2021_WEIGHT_TIMER_RUNNING)
    clock.value += 5
    assert scale.timer == 8


async def test_running_state_is_followed(
    scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """A timer the scale reports running is picked up, e.g. after reconnecting."""
    await receive(
        scale, m.REAL_2021_SETTINGS_TIMER_RUNNING, m.REAL_2021_WEIGHT_TIMER_RUNNING
    )
    clock.value += 2
    assert scale.timer_running
    assert scale.timer == 10

    await receive(scale, m.REAL_2021_SETTINGS_TIMER_STOPPED)
    clock.value += 5
    assert not scale.timer_running
    assert scale.timer == 10


async def test_running_state_of_old_style_scale(old_style_scale: AcaiaScale) -> None:
    """Older scales do not take the timer's running state from their settings."""
    await receive(old_style_scale, m.REAL_2021_SETTINGS_TIMER_RUNNING)

    assert not old_style_scale.timer_running


async def test_state_in_flight_does_not_undo_start(
    connected_scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """Frames sent before the scale ran a timer command are ignored until it settles."""
    scale = connected_scale
    await scale.start_stop_timer()
    await receive(
        scale, m.REAL_2021_SETTINGS_TIMER_STOPPED, m.REAL_2021_WEIGHT_TIMER_RUNNING
    )
    assert scale.timer_running
    assert scale.timer == 0

    # Still stopped once the command had time to land: the scale ignored it.
    clock.value += _TIMER_COMMAND_SETTLE_TIME
    await receive(scale, m.REAL_2021_SETTINGS_TIMER_STOPPED)
    assert not scale.timer_running


async def test_state_in_flight_does_not_undo_reset(
    connected_scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """A timer value sent before the scale ran a reset does not restore it."""
    await receive(connected_scale, m.REAL_2021_WEIGHT_TIMER_RUNNING)

    await connected_scale.reset_timer()
    await receive(connected_scale, m.REAL_2021_WEIGHT_TIMER_RUNNING)

    assert connected_scale.timer == 0


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(m.TIMER, id="timer"),
        pytest.param(m.HEARTBEAT_TIME, id="heartbeat_timer"),
        pytest.param(m.REAL_2021_WEIGHT_TIMER_RUNNING, id="weight_with_timer"),
        pytest.param(m.REAL_2021_SETTINGS_TIMER_RUNNING, id="settings_running"),
        pytest.param(m.BUTTON_START, id="start_button"),
        pytest.param(m.REAL_HEARTBEAT_WRAPPED_START, id="heartbeat_start_button"),
        pytest.param(m.BUTTON_STOP_TIME, id="stop_button"),
        pytest.param(m.BUTTON_RESET, id="reset_button"),
    ],
)
async def test_change_notifies(scale: AcaiaScale, notify: Mock, raw: bytes) -> None:
    """Every message that changes the timer notifies listeners."""
    await receive(scale, STOPPED_AT_42S)
    notify.reset_mock()
    before = (scale.timer_running, scale.timer)

    await receive(scale, raw)

    assert (scale.timer_running, scale.timer) != before
    notify.assert_called_once_with()
