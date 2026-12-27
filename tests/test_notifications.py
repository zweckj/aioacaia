"""Tests for receiving notifications: framing, scale state and the callback."""

from unittest.mock import Mock

import pytest

from aioacaia.const import UnitMass
from aioacaia.scale import AcaiaDeviceState, AcaiaScale

from .common import receive
from .fixtures import messages as m


async def test_settings(scale: AcaiaScale, notify: Mock) -> None:
    """A settings notification sets the device state."""
    await receive(scale, m.SETTINGS_GRAMS)

    assert scale.device_state == AcaiaDeviceState(
        battery_level=93, units=UnitMass.GRAMS, beeps=True, auto_off_time=5
    )
    notify.assert_called_once_with()


async def test_weight(scale: AcaiaScale, notify: Mock) -> None:
    """A weight notification sets the weight."""
    await receive(scale, m.WEIGHT)

    assert scale.weight == pytest.approx(175.9)
    notify.assert_called_once_with()


@pytest.mark.parametrize("raw", [m.TIMER, m.BUTTON_START])
async def test_weight_is_kept(scale: AcaiaScale, raw: bytes) -> None:
    """Notifications without a weight don't erase the latest one."""
    await receive(scale, m.WEIGHT, raw)

    assert scale.weight == pytest.approx(175.9)


async def test_weight_of_button(scale: AcaiaScale) -> None:
    """A weight that comes with a button press is used."""
    await receive(scale, m.BUTTON_START_WEIGHT)

    assert scale.weight == pytest.approx(175.9)


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(m.HEARTBEAT_BARE_ALIVE, id="bare_heartbeat"),
        pytest.param(b"\x01\x02", id="no_header"),
        pytest.param(m.UNKNOWN_COMMAND, id="unknown_command"),
    ],
)
async def test_nothing_to_notify(scale: AcaiaScale, notify: Mock, raw: bytes) -> None:
    """Notifications without any state stay silent."""
    await receive(scale, raw)

    assert scale.weight is None
    notify.assert_not_called()


@pytest.mark.parametrize("split_at", range(1, len(m.WEIGHT)))
async def test_split_frame(scale: AcaiaScale, split_at: int) -> None:
    """A frame can be split at any byte, also inside its header."""
    await receive(scale, m.WEIGHT[:split_at])
    assert scale.weight is None

    await receive(scale, m.WEIGHT[split_at:])
    assert scale.weight == pytest.approx(175.9)


async def test_split_frame_with_embedded_header(scale: AcaiaScale) -> None:
    """Header bytes inside an incomplete payload remain part of that frame."""
    raw = m.WEIGHT_WITH_EMBEDDED_HEADER

    await receive(scale, raw[:7], raw[7:])

    assert scale.weight == pytest.approx(5681.5)


async def test_multiple_frames(scale: AcaiaScale, notify: Mock) -> None:
    """All frames of one notification are applied."""
    await receive(scale, m.TWO_MESSAGES)

    assert scale.weight == pytest.approx(175.9)
    assert scale.device_state is not None
    assert scale.device_state.battery_level == 93
    assert notify.call_count == 2


@pytest.mark.parametrize(
    "prefix",
    [
        pytest.param(b"\x00\x01\x02", id="no_header"),
        pytest.param(m.TOO_LONG, id="wrong_length"),
        pytest.param(m.BAD_CHECKSUM, id="wrong_checksum"),
        pytest.param(m.UNKNOWN_TYPE, id="unknown_type"),
    ],
)
async def test_frame_behind_invalid_bytes(scale: AcaiaScale, prefix: bytes) -> None:
    """Bytes that can't be decoded don't affect the frames behind them."""
    await receive(scale, prefix + m.WEIGHT)
    assert scale.weight == pytest.approx(175.9)

    await receive(scale, m.WEIGHT_NEGATIVE)
    assert scale.weight == pytest.approx(-175.9)
