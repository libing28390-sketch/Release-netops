"""Shared field normalization and payload sanitization helpers aligned with Open API v1."""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Mapping

SITE_PUBLIC_FIELDS: frozenset[str] = frozenset(
    {
        "row",
        "external_id",
        "site_code",
        "site_name",
        "country",
        "state_province",
        "city",
        "district",
        "timezone",
        "address",
        "status",
    }
)

RACK_PUBLIC_FIELDS: frozenset[str] = frozenset(
    {
        "row",
        "external_id",
        "site_id",
        "site_public_id",
        "site_external_id",
        "site_code",
        "site_name",
        "rack_code",
        "rack_name",
        "floor",
        "room",
        "row_name",
        "rack_row",
        "total_u",
        "status",
        "description",
    }
)

TAG_PUBLIC_FIELDS: frozenset[str] = frozenset(
    {
        "row",
        "external_id",
        "category",
        "code",
        "label",
        "label_zh",
        "color",
        "description",
        "is_active",
    }
)

ASSET_PUBLIC_FIELDS: frozenset[str] = frozenset(
    {
        "row",
        "external_id",
        "asset_type",
        "hostname",
        "management_ip",
        "business_ip",
        "asset_tag",
        "serial_number",
        "vendor",
        "model",
        "platform",
        "device_role",
        "site_id",
        "site_public_id",
        "site_external_id",
        "site_code",
        "site_name",
        "rack_id",
        "rack_public_id",
        "rack_external_id",
        "rack_code",
        "rack_name",
        "rack_position",
        "start_u",
        "planned_start_u",
        "u_height",
        "status",
        "lifecycle_status",
        "department",
        "notes",
        "vlan",
        "uplink_switch",
        "uplink_port",
        "snmp_credential_id",
        "snmp_credential_name",
        "credential_id",
        "tag_names",
        "expected_version",
    }
)

VALID_ASSET_TYPES: frozenset[str] = frozenset(
    {"network_device", "server", "storage", "security", "power", "optical", "other"}
)

_ASSET_TYPE_ALIASES: dict[str, str] = {
    "network": "network_device",
    "network_device": "network_device",
    "switch": "network_device",
    "router": "network_device",
    "ap": "network_device",
    "wireless": "network_device",
    "firewall": "security",
    "security": "security",
    "waf": "security",
    "ids": "security",
    "ips": "security",
    "server": "server",
    "host": "server",
    "compute": "server",
    "vm_host": "server",
    "storage": "storage",
    "nas": "storage",
    "san": "storage",
    "power": "power",
    "pdu": "power",
    "ups": "power",
    "optical": "optical",
    "olt": "optical",
    "other": "other",
}

_U_POSITION_RE = re.compile(r"^[uU]?(\d{1,3})$")


def clean_str(value: Any) -> str:
    """Trim whitespace while preserving leading zeros and internal characters."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    return str(value).strip()


def strip_cidr_ip(raw_ip: Any) -> tuple[str, str | None]:
    """Strip optional CIDR suffix (e.g. '10.1.1.2/24' -> '10.1.1.2') and validate IPv4/IPv6.

    Returns ``(normalized_ip, error_message)``. Empty input returns ``("", None)``.
    """
    text = clean_str(raw_ip)
    if not text:
        return "", None
    if "/" in text:
        try:
            iface = ipaddress.ip_interface(text)
            return str(iface.ip), None
        except ValueError:
            return "", f"Invalid IP/CIDR address: {text!r}"
    try:
        addr = ipaddress.ip_address(text)
        return str(addr), None
    except ValueError:
        return "", f"Invalid IP address: {text!r}"


def normalize_asset_type(raw_type: Any, *, default: str = "network_device") -> tuple[str, str | None]:
    """Normalize asset type aliases to the Open API v1 vocabulary."""
    text = clean_str(raw_type).lower().replace("-", "_").replace(" ", "_")
    if not text:
        return default, None
    mapped = _ASSET_TYPE_ALIASES.get(text)
    if mapped is not None:
        return mapped, None
    if text in VALID_ASSET_TYPES:
        return text, None
    return text, f"Unsupported asset_type: {raw_type!r}"


def normalize_u_position(raw_pos: Any) -> int | None:
    """Parse U position values like 12, '12', 'U12', or 'u12' into an integer."""
    if raw_pos is None or isinstance(raw_pos, bool):
        return None
    if isinstance(raw_pos, int):
        return raw_pos if raw_pos >= 1 else None
    if isinstance(raw_pos, float) and raw_pos.is_integer():
        val = int(raw_pos)
        return val if val >= 1 else None
    text = clean_str(raw_pos)
    if not text:
        return None
    match = _U_POSITION_RE.match(text)
    if not match:
        return None
    val = int(match.group(1))
    return val if val >= 1 else None


def sanitize_item_fields(item: Mapping[str, Any], allowed_fields: frozenset[str]) -> dict[str, Any]:
    """Drop unknown keys and empty optional values so payloads strictly match backend allowlists."""
    out: dict[str, Any] = {}
    for key, val in item.items():
        if key not in allowed_fields:
            continue
        if val is None:
            continue
        if isinstance(val, str) and val == "":
            continue
        if isinstance(val, list) and not val:
            continue
        out[key] = val
    return out
