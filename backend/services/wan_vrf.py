"""Explicit tenant-to-Linux-VRF assignments for read-only ICMP monitoring."""

import ipaddress
import json
import os
import platform
import re
import subprocess

from core.subprocess_utils import run_console_command


def allowed_vrfs(tenant_id: str) -> frozenset[str]:
    if platform.system() != "Linux" or not tenant_id:
        return frozenset()
    # Each kernel VRF is assigned exclusively to one tenant.
    assignments: dict[str, set[str]] = {}
    for entry in os.getenv("WAN_PROBE_VRF_ASSIGNMENTS", "").split(","):
        tenant, separator, vrf = entry.strip().partition(":")
        if separator and tenant and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}", vrf):
            assignments.setdefault(vrf, set()).add(tenant)
    return frozenset(vrf for vrf, tenants in assignments.items() if tenants == {tenant_id})


def validate_vrf_probe(tenant_id: str, vrf: str, protocol: str, target: str) -> None:
    if protocol != "ICMP_PING" or vrf not in allowed_vrfs(tenant_id):
        raise ValueError("VRF ICMP requires a Linux VRF assigned to the circuit tenant")
    try:
        address = ipaddress.ip_address(target)
    except ValueError as exc:
        raise ValueError("VRF ICMP requires a literal target IP") from exc
    if address.version == 6 and address.scope_id is not None:
        raise ValueError("Scoped IPv6 target addresses are unsupported for VRF ICMP")


def is_linux_vrf(vrf: str) -> bool:
    try:
        reply = run_console_command(["ip", "-j", "-d", "link", "show", "dev", vrf], timeout=2)
        links = json.loads(reply.stdout) if reply.returncode == 0 else []
        return any(item.get("ifname") == vrf and (item.get("linkinfo") or {}).get("info_kind") == "vrf"
                   for item in links)
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, AttributeError):
        return False
