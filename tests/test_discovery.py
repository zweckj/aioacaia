"""Tests for aioacaia.discovery."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError

from aioacaia.const import DEFAULT_CHAR_ID, OLD_STYLE_CHAR_ID
from aioacaia.discovery import (
    derive_model_name,
    find_acaia_devices,
    is_new_scale,
    scan,
)
from aioacaia.exceptions import AcaiaDeviceNotFound, AcaiaError, AcaiaUnknownDevice

DEVICE = BLEDevice("aa:bb:cc:dd:ee:ff", "LUNAR-123456", None)


@pytest.fixture
def connect() -> Iterator[AsyncMock]:
    """Patch establish_connection to return a fake client."""
    client = Mock(disconnect=AsyncMock())
    with patch(
        "aioacaia.discovery.establish_connection", return_value=client
    ) as connect:
        yield connect


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (None, None),
        ("PROCHBT001", "Pearl"),
        ("PEARL-244684", "Pearl"),
        ("LUNAR-123456", "Lunar"),
        ("PYXIS-123456", "Pyxis"),
        ("ACAIAL-123456", "Lunar"),
        ("BARW27074A2", "Baratza Sette 270Wi"),
        ("UNKNOWN-123", None),
        ("UNKNOWN", None),
    ],
)
def test_derive_model_name(name: str | None, expected: str | None) -> None:
    """Advertised names map to the expected marketing model name."""
    assert derive_model_name(name) == expected


async def test_scan_finds_baratza_sette() -> None:
    """The Sette 270Wi is picked up by discovery, unrelated devices are not."""
    scanner = Mock(spec=BleakScanner)
    scanner.discover = AsyncMock(
        return_value=[
            SimpleNamespace(name="BARW27074A2", address="00:1C:97:17:74:A2"),
            SimpleNamespace(name="LUNAR-123456", address="aa:bb:cc:dd:ee:ff"),
            SimpleNamespace(name="Headphones", address="11:22:33:44:55:66"),
            SimpleNamespace(name=None, address="77:88:99:aa:bb:cc"),
        ]
    )
    assert await scan(scanner, timeout=1) == [
        "00:1C:97:17:74:A2",
        "aa:bb:cc:dd:ee:ff",
    ]


async def test_find_acaia_devices() -> None:
    """Scales are found with the given scanner or with a new one."""
    scanner = Mock(discover=AsyncMock(return_value=[DEVICE]))

    assert await find_acaia_devices(scanner=scanner) == [DEVICE.address]
    with patch("aioacaia.discovery.BleakScanner") as new_scanner:
        new_scanner.return_value.__aenter__.return_value = scanner
        assert await find_acaia_devices() == [DEVICE.address]


@pytest.mark.parametrize(
    ("uuid", "expected"), [(DEFAULT_CHAR_ID, True), (OLD_STYLE_CHAR_ID, False)]
)
async def test_is_new_scale(connect: AsyncMock, uuid: str, expected: bool) -> None:
    """The scale is identified by its characteristics, read without the cache."""
    client = connect.return_value
    client.services.characteristics = {1: Mock(uuid=uuid)}

    assert await is_new_scale(DEVICE) is expected
    assert connect.call_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()


async def test_is_new_scale_address(connect: AsyncMock) -> None:
    """An address is looked up with the given scanner."""
    connect.return_value.services.characteristics = {1: Mock(uuid=DEFAULT_CHAR_ID)}
    scanner = Mock(find_device_by_address=AsyncMock(return_value=DEVICE))

    assert await is_new_scale(DEVICE.address, scanner)
    scanner.find_device_by_address.assert_awaited_once_with(DEVICE.address)
    assert connect.call_args.args[1] is DEVICE


async def test_is_new_scale_address_not_found(connect: AsyncMock) -> None:
    """An address that isn't found is reported without connecting."""
    scanner = Mock(find_device_by_address=AsyncMock(return_value=None))

    with pytest.raises(AcaiaDeviceNotFound, match=DEVICE.address):
        await is_new_scale(DEVICE.address, scanner)
    connect.assert_not_awaited()


async def test_is_new_scale_lookup_error(connect: AsyncMock) -> None:
    """An error while looking up an address is translated."""
    scanner = Mock(find_device_by_address=AsyncMock(side_effect=BleakError))

    with pytest.raises(AcaiaError):
        await is_new_scale(DEVICE.address, scanner)
    connect.assert_not_awaited()


async def test_is_new_scale_unknown_device(connect: AsyncMock) -> None:
    """A device without a known characteristic is rejected."""
    connect.return_value.services.characteristics = {1: Mock(uuid="unknown")}

    with pytest.raises(AcaiaUnknownDevice):
        await is_new_scale(DEVICE)


async def test_is_new_scale_connection_error(connect: AsyncMock) -> None:
    """Connection errors are translated."""
    connect.side_effect = BleakNotFoundError
    with pytest.raises(AcaiaDeviceNotFound):
        await is_new_scale(DEVICE)

    connect.side_effect = BleakError
    with pytest.raises(AcaiaError) as exc_info:
        await is_new_scale(DEVICE)
    assert exc_info.type is AcaiaError
