"""Discover and identify Acaia scales over BLE."""

import logging

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakDeviceNotFoundError, BleakError
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    BleakNotFoundError,
    establish_connection,
)

from .const import DEFAULT_CHAR_ID, OLD_STYLE_CHAR_ID, SCALE_START_NAMES
from .exceptions import AcaiaDeviceNotFound, AcaiaError, AcaiaUnknownDevice

_LOGGER = logging.getLogger(__name__)


async def find_acaia_devices(
    timeout: float = 10, scanner: BleakScanner | None = None
) -> list[str]:
    """Find Acaia devices and return their addresses."""
    _LOGGER.debug("Looking for ACAIA devices")
    if scanner is None:
        async with BleakScanner() as scanner:
            return await scan(scanner, timeout)
    return await scan(scanner, timeout)


async def scan(scanner: BleakScanner, timeout: float) -> list[str]:
    """Scan for Acaia devices with the given scanner and return their addresses."""
    addresses = []
    devices = await scanner.discover(timeout=timeout)
    for device in devices:
        if device.name and any(
            device.name.startswith(name) for name in SCALE_START_NAMES
        ):
            _LOGGER.debug("Found Acaia device %s (%s)", device.name, device.address)
            addresses.append(device.address)
    return addresses


async def is_new_scale(address_or_ble_device: str | BLEDevice) -> bool:
    """Check whether the scale uses the new-style characteristics."""
    try:
        if isinstance(address_or_ble_device, str):
            device = await BleakScanner.find_device_by_address(address_or_ble_device)
            if device is None:
                raise AcaiaDeviceNotFound(
                    address_or_ble_device,
                    f"Device with address {address_or_ble_device} not found",
                )
        else:
            device = address_or_ble_device

        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            device.name or "Unknown",
            max_attempts=3,
        )
        try:
            characteristics = [
                char.uuid for char in client.services.characteristics.values()
            ]
        finally:
            await client.disconnect()
    except AcaiaDeviceNotFound:
        raise
    except (BleakDeviceNotFoundError, BleakNotFoundError) as ex:
        raise AcaiaDeviceNotFound("Device not found") from ex
    except (BleakError, TimeoutError) as ex:
        raise AcaiaError(ex) from ex

    if OLD_STYLE_CHAR_ID in characteristics:
        return False
    if DEFAULT_CHAR_ID in characteristics:
        return True
    raise AcaiaUnknownDevice


def derive_model_name(name: str | None) -> str | None:
    """Derive the marketing model name from the advertised device name."""
    match name:
        case None:
            return None
        case "PROCHBT001":
            return "Pearl"
        case _ if name.startswith("BARW270"):
            return "Baratza Sette 270Wi"
    match name.split("-", 1):
        case ["PEARL" | "LUNAR" | "PYXIS" as prefix, _]:
            return prefix.capitalize()
        case ["ACAIAL", _]:
            return "Lunar"
    return None
