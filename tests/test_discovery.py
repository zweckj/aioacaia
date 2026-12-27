"""Tests for aioacaia.discovery."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak import BleakScanner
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

from .common import DEVICE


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


async def test_scan_finds_scales() -> None:
    """Scales are picked up by their name, unrelated devices are not."""
    scanner = Mock(spec=BleakScanner)
    scanner.discover = AsyncMock(
        return_value=[
            SimpleNamespace(name="BARW27074A2", address="00:1C:97:17:74:A2"),
            SimpleNamespace(name="LUNAR-123456", address="aa:bb:cc:dd:ee:ff"),
            SimpleNamespace(name="PEARL-244684", address="aa:bb:cc:dd:ee:00"),
            SimpleNamespace(name="Headphones", address="11:22:33:44:55:66"),
            SimpleNamespace(name=None, address="77:88:99:aa:bb:cc"),
        ]
    )
    assert await scan(scanner, timeout=1) == [
        "00:1C:97:17:74:A2",
        "aa:bb:cc:dd:ee:ff",
        "aa:bb:cc:dd:ee:00",
    ]


async def test_find_acaia_devices(scanner: Mock) -> None:
    """Scales are found with the given scanner."""
    assert await find_acaia_devices(scanner=scanner) == [DEVICE.address]


async def test_find_acaia_devices_scans_once() -> None:
    """Only one scan is started, some adapters refuse a second one."""
    with patch("bleak.get_platform_scanner_backend_type") as get_backend:
        backend = AsyncMock(seen_devices={DEVICE.address: (DEVICE, Mock())})
        get_backend.return_value = (Mock(return_value=backend), "test")

        assert await find_acaia_devices(timeout=0) == [DEVICE.address]

    backend.start.assert_awaited_once()
    backend.stop.assert_awaited_once()


@pytest.mark.parametrize(
    ("uuid", "expected"), [(DEFAULT_CHAR_ID, True), (OLD_STYLE_CHAR_ID, False)]
)
async def test_is_new_scale(
    establish_connection: AsyncMock, client: AsyncMock, uuid: str, expected: bool
) -> None:
    """The scale is identified by its characteristics, read without the cache."""
    client.services.characteristics = {1: Mock(uuid=uuid)}

    assert await is_new_scale(DEVICE) is expected
    assert establish_connection.call_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()


async def test_is_new_scale_address(
    establish_connection: AsyncMock, client: AsyncMock, scanner: Mock
) -> None:
    """An address is looked up with the given scanner."""
    client.services.characteristics = {1: Mock(uuid=DEFAULT_CHAR_ID)}

    assert await is_new_scale(DEVICE.address, scanner)
    scanner.find_device_by_address.assert_awaited_once_with(DEVICE.address)
    assert establish_connection.call_args.args[1] is DEVICE


async def test_is_new_scale_address_not_found(
    establish_connection: AsyncMock, scanner: Mock
) -> None:
    """An address that isn't found is reported without connecting."""
    scanner.find_device_by_address.return_value = None

    with pytest.raises(AcaiaDeviceNotFound, match=DEVICE.address):
        await is_new_scale(DEVICE.address, scanner)
    establish_connection.assert_not_awaited()


async def test_is_new_scale_lookup_error(
    establish_connection: AsyncMock, scanner: Mock
) -> None:
    """An error while looking up an address is translated."""
    scanner.find_device_by_address.side_effect = BleakError

    with pytest.raises(AcaiaError):
        await is_new_scale(DEVICE.address, scanner)
    establish_connection.assert_not_awaited()


@pytest.mark.usefixtures("establish_connection")
async def test_is_new_scale_unknown_device(client: AsyncMock) -> None:
    """A device without a known characteristic is rejected."""
    client.services.characteristics = {1: Mock(uuid="unknown")}

    with pytest.raises(AcaiaUnknownDevice):
        await is_new_scale(DEVICE)


@pytest.mark.parametrize(
    ("error", "expected"),
    [(BleakNotFoundError, AcaiaDeviceNotFound), (BleakError, AcaiaError)],
)
async def test_is_new_scale_connection_error(
    establish_connection: AsyncMock,
    error: type[Exception],
    expected: type[Exception],
) -> None:
    """Connection errors are translated."""
    establish_connection.side_effect = error

    with pytest.raises(expected) as exc_info:
        await is_new_scale(DEVICE)
    assert exc_info.type is expected


async def test_is_new_scale_not_found_message(establish_connection: AsyncMock) -> None:
    """The error for a missing scale contains its address."""
    establish_connection.side_effect = BleakNotFoundError

    with pytest.raises(AcaiaDeviceNotFound, match=f"{DEVICE.address} not found"):
        await is_new_scale(DEVICE)
