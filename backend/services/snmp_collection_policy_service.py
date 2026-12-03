"""Shared device-level policy for automatic SNMP collection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


SNMP_COLLECTION_TIMEOUT_SECONDS = 45
SNMP_COLLECTION_TIMEOUT_MS = SNMP_COLLECTION_TIMEOUT_SECONDS * 1000

_FALSE_VALUES = frozenset({"0", "false", "no", "off", "disabled"})
_VRP_PLATFORMS = frozenset({"huawei_vrp", "huawei_vrpv8"})
_VRP_NONESSENTIAL_MEASUREMENTS = frozenset({"current_amperes", "voltage_volts"})


def is_vrp_hardware_sensor_allowed(
    sensor: Mapping[str, Any], *, platform: Any, optical_power: bool | None,
) -> bool:
    """Apply the VRP hardware collection scope to discovered and saved sensors."""
    metadata = sensor.get("metadata")
    os_key = metadata.get("os_key") if isinstance(metadata, Mapping) else ""
    is_vrp = str(os_key or "").casefold() == "vrp" or str(platform or "").casefold() in _VRP_PLATFORMS
    if sensor.get("component_class") == "optical_power":
        return optical_power is True if is_vrp else optical_power is not False
    if not is_vrp:
        return True
    group = str(sensor.get("group_name") or "").casefold()
    return (
        sensor.get("component_class") not in {"voltage", "current"}
        and sensor.get("measurement_type") not in _VRP_NONESSENTIAL_MEASUREMENTS
        and "transceiver" not in group
        and "optical" not in group
    )


def is_snmp_collection_enabled(device: Any) -> bool:
    """Return whether automatic SNMP collection is enabled for a device.

    Missing or null values are treated as enabled so old records, cached
    payloads, and test fixtures retain the pre-switch behavior.
    """
    if isinstance(device, Mapping):
        value = device.get("snmp_collection_enabled", True)
    else:
        value = getattr(device, "snmp_collection_enabled", True)
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().casefold() not in _FALSE_VALUES
