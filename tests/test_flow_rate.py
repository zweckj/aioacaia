"""Tests for estimating the flow rate from the received weights."""

from types import SimpleNamespace

import pytest

from aioacaia.scale import AcaiaScale

from .common import receive
from .fixtures import messages as m


async def receive_weights(
    scale: AcaiaScale, clock: SimpleNamespace, *weights: int, interval: float = 1
) -> None:
    """Receive weights in grams, with a fixed time between them."""
    for weight in weights:
        clock.value += interval
        await receive(scale, m.weight(weight))


async def test_flow_rate(scale: AcaiaScale, clock: SimpleNamespace) -> None:
    """The flow rate needs at least four weights."""
    await receive_weights(scale, clock, 0, 2, 4)
    assert scale.flow_rate is None

    await receive_weights(scale, clock, 6)
    assert scale.flow_rate == pytest.approx(2)


@pytest.mark.parametrize(
    ("weights", "interval"),
    [
        pytest.param((0, 1, 2, 3), 0, id="no_time_between"),
        pytest.param((0, 50, 100, 150), 1, id="too_fast"),
    ],
)
async def test_implausible_flow_rate(
    scale: AcaiaScale, clock: SimpleNamespace, weights: tuple[int, ...], interval: float
) -> None:
    """A flow rate that can't be right isn't reported."""
    await receive_weights(scale, clock, *weights, interval=interval)

    assert scale.flow_rate is None


@pytest.mark.parametrize(
    "weights",
    [
        pytest.param((6,) * 6, id="same_weight"),
        pytest.param((6, 5, 6, 5, 6, 5), id="noise"),
    ],
)
async def test_flow_rate_after_pour(
    scale: AcaiaScale, clock: SimpleNamespace, weights: tuple[int, ...]
) -> None:
    """The flow rate falls to 0 when nothing is added anymore."""
    await receive_weights(scale, clock, 0, 2, 4, 6)

    flow_rates: list[float] = []
    for weight in weights:
        await receive_weights(scale, clock, weight)
        assert scale.flow_rate is not None
        flow_rates.append(scale.flow_rate)

    assert flow_rates[0] < 2
    assert flow_rates == sorted(flow_rates, reverse=True)
    assert flow_rates[-1] == 0


async def test_noise_does_not_change_the_weight(
    scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """A small drop is only ignored for the flow rate."""
    await receive_weights(scale, clock, 6, 5)

    assert scale.weight == 5


async def test_removed_weight_starts_over(
    scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """A clear drop means that something was taken off the scale."""
    await receive_weights(scale, clock, 0, 2, 4, 6)

    await receive_weights(scale, clock, 1, 2, 3)
    assert scale.flow_rate is None

    await receive_weights(scale, clock, 4)
    assert scale.flow_rate == pytest.approx(1)


async def test_old_weights_are_dropped(
    scale: AcaiaScale, clock: SimpleNamespace
) -> None:
    """Only the weights of the last 5 seconds are used."""
    await receive_weights(scale, clock, 0, 2, 4, 6)

    await receive_weights(scale, clock, 6, interval=6)

    assert scale.flow_rate is None
