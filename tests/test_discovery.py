"""Tests for aioacaia.discovery."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakDeviceNotFoundError, BleakError
from bleak_retry_connector import BleakClientWithServiceCache, BleakNotFoundError

from aioacaia.const import DEFAULT_CHAR_ID, OLD_STYLE_CHAR_ID
from aioacaia.discovery import derive_model_name, is_new_scale, scan
from aioacaia.exceptions import AcaiaDeviceNotFound, AcaiaError, AcaiaUnknownDevice

ADDRESS = "aa:bb:cc:dd:ee:ff"
DEVICE = BLEDevice(ADDRESS, "LUNAR-123456", None)


def _services(*uuids: str) -> SimpleNamespace:
    """Return a service collection with the given characteristics."""
    return SimpleNamespace(
        characteristics={
            handle: SimpleNamespace(uuid=uuid) for handle, uuid in enumerate(uuids)
        }
    )


@pytest.fixture(name="client")
def client_fixture() -> Mock:
    """Return a connected client of a new-style scale."""
    client = Mock(spec=BleakClientWithServiceCache)
    client.services = _services(DEFAULT_CHAR_ID)
    client.disconnect = AsyncMock()
    return client


@pytest.fixture(name="establish_connection", autouse=True)
def establish_connection_fixture(client: Mock) -> Iterator[AsyncMock]:
    """Connect to the fake client."""
    with patch(
        "aioacaia.discovery.establish_connection", AsyncMock(return_value=client)
    ) as establish_connection:
        yield establish_connection


@pytest.fixture(name="find_device", autouse=True)
def find_device_fixture() -> Iterator[AsyncMock]:
    """Find the fake device by its address."""
    with patch.object(
        BleakScanner, "find_device_by_address", AsyncMock(return_value=DEVICE)
    ) as find_device:
        yield find_device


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


@pytest.mark.parametrize("address_or_ble_device", [ADDRESS, DEVICE])
@pytest.mark.parametrize(
    ("uuid", "expected"), [(DEFAULT_CHAR_ID, True), (OLD_STYLE_CHAR_ID, False)]
)
async def test_is_new_scale(
    client: Mock,
    establish_connection: AsyncMock,
    address_or_ble_device: str | BLEDevice,
    uuid: str,
    expected: bool,
) -> None:
    """The scale is identified over a bleak-retry-connector connection."""
    client.services = _services(uuid)

    assert await is_new_scale(address_or_ble_device) is expected

    establish_connection.assert_awaited_once_with(
        BleakClientWithServiceCache, DEVICE, "LUNAR-123456", max_attempts=3
    )
    client.disconnect.assert_awaited_once()


async def test_is_new_scale_unknown_device(client: Mock) -> None:
    """A device without a known characteristic is rejected and disconnected."""
    client.services = _services("unknown")

    with pytest.raises(AcaiaUnknownDevice):
        await is_new_scale(DEVICE)

    client.disconnect.assert_awaited_once()


async def test_is_new_scale_address_not_found(
    establish_connection: AsyncMock, find_device: AsyncMock
) -> None:
    """An address that isn't found is reported without connecting."""
    find_device.return_value = None

    with pytest.raises(AcaiaDeviceNotFound, match=ADDRESS):
        await is_new_scale(ADDRESS)

    establish_connection.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakDeviceNotFoundError(ADDRESS), AcaiaDeviceNotFound),
        (BleakNotFoundError(), AcaiaDeviceNotFound),
        (BleakError(), AcaiaError),
        (TimeoutError(), AcaiaError),
    ],
)
async def test_is_new_scale_connection_error(
    establish_connection: AsyncMock, error: Exception, expected: type[Exception]
) -> None:
    """Connection errors are translated."""
    establish_connection.side_effect = error

    with pytest.raises(expected) as exc_info:
        await is_new_scale(DEVICE)

    assert exc_info.type is expected


async def test_is_new_scale_disconnects_on_error(client: Mock) -> None:
    """The connection is closed if reading the services fails."""
    services = PropertyMock(side_effect=BleakError("Service Discovery not performed"))
    with (
        patch.object(type(client), "services", services, create=True),
        pytest.raises(AcaiaError),
    ):
        await is_new_scale(DEVICE)

    client.disconnect.assert_awaited_once()
