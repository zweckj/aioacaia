"""Discover and identify Acaia scales over BLE."""

import logging

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError, establish_connection

from .const import DEFAULT_CHAR_ID, OLD_STYLE_CHAR_ID, SCALE_START_NAMES
from .exceptions import AcaiaDeviceNotFound, AcaiaError, AcaiaUnknownDevice

_LOGGER = logging.getLogger(__name__)


async def find_acaia_devices(
    timeout: float = 10, scanner: BleakScanner | None = None
) -> list[str]:
    """Find Acaia devices and return their addresses."""
    _LOGGER.debug("Looking for ACAIA devices")
    return await scan(scanner or BleakScanner, timeout)


async def scan(scanner: BleakScanner | type[BleakScanner], timeout: float) -> list[str]:
    """Scan for Acaia devices and return their addresses.

    ``discover()`` of bleak starts a scanner of its own, so a given scanner must
    not be scanning already.
    """
    addresses = []
    devices = await scanner.discover(timeout=timeout)
    for device in devices:
        if device.name and any(
            device.name.startswith(name) for name in SCALE_START_NAMES
        ):
            _LOGGER.debug("Found Acaia device %s (%s)", device.name, device.address)
            addresses.append(device.address)
    return addresses


async def _find_device(address: str, scanner: BleakScanner | None) -> BLEDevice:
    """Look up the device with the given address."""
    try:
        device = await (scanner or BleakScanner).find_device_by_address(address)
    except BleakError as ex:
        raise AcaiaError(ex) from ex
    if device is None:
        raise AcaiaDeviceNotFound(address, f"Device with address {address} not found")
    return device


async def is_new_scale(
    address_or_ble_device: str | BLEDevice, scanner: BleakScanner | None = None
) -> bool:
    """Check whether the scale uses the new-style characteristics.

    The scanner is only used to look up an address.
    """
    if isinstance(address_or_ble_device, str):
        ble_device = await _find_device(address_or_ble_device, scanner)
    else:
        ble_device = address_or_ble_device

    try:
        client = await establish_connection(
            BleakClient,
            ble_device,
            ble_device.name or "Unknown",
            max_attempts=3,
            use_services_cache=False,
        )
        try:
            characteristics = [
                char.uuid for char in client.services.characteristics.values()
            ]
        finally:
            await client.disconnect()
    except BleakNotFoundError as ex:
        raise AcaiaDeviceNotFound(
            ble_device.address, f"Device with address {ble_device.address} not found"
        ) from ex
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
