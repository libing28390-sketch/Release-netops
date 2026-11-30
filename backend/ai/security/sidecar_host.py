"""Host-level boundary for services treated as deployment-local sidecars."""

from __future__ import annotations

import ipaddress


_DEPLOYMENT_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)


def is_deployment_local_host(host: str) -> bool:
    """Allow private, loopback, link-local and reserved local DNS suffixes.

    DNS is intentionally not resolved here. The caller's URL parser supplies
    the host; only RFC1918/ULA, loopback, link-local IPs or `.internal`/`.local`
    names qualify as extra sidecar destinations.
    """
    normalized = str(host or "").strip().lower().rstrip(".")
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if not normalized:
        return False
    try:
        address = ipaddress.ip_address(normalized.split("%", 1)[0])
    except ValueError:
        try:
            normalized = normalized.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return False
        return normalized.endswith((".internal", ".local"))
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return any(address.version == network.version and address in network for network in _DEPLOYMENT_LOCAL_NETWORKS)


__all__ = ["is_deployment_local_host"]
