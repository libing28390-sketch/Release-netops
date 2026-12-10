"""Resolve the client address once, at a trusted boundary.

The backend container only exposes its port on the Docker network, and Nginx
forwards with ``$proxy_add_x_forwarded_for`` (client-supplied values are kept
on the left).  We therefore trust forwarding headers only when the direct peer
is a known proxy, and walk ``X-Forwarded-For`` right-to-left, stopping at the
first address that is not itself a trusted proxy.  Spoofed entries further
left are ignored.

Trusted proxies come from two deployment settings (not ``.env`` edits):

* ``NEXORA_TRUSTED_PROXY_CIDRS`` — comma list, default loopback only.
* ``NEXORA_TRUSTED_PROXY_HOSTS`` — comma list of service names resolved via
  DNS, default ``nginx,nexora-nginx`` (the Compose Nginx service).

``--forwarded-allow-ips=*`` style "trust everything" is deliberately not
supported: a ``*`` entry is ignored.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any

_DEFAULT_CIDRS = "127.0.0.1/32,::1/128"
_DEFAULT_HOSTS = "nginx,nexora-nginx"
_HOST_CACHE_TTL = 60.0

_cache_lock = threading.Lock()
_host_cache: dict[str, Any] = {"expires": 0.0, "key": None, "networks": []}


@dataclass(frozen=True)
class ClientAddress:
    ip: str | None
    source: str  # direct | trusted_proxy | unknown


def _parse_ip(value: Any) -> ipaddress._BaseAddress | None:
    text = str(value or "").strip().strip('"')
    if not text:
        return None
    if text.startswith("[") and "]" in text:  # [IPv6]:port
        text = text[1:text.index("]")]
    elif text.count(":") == 1 and "." in text:  # IPv4:port
        text = text.split(":", 1)[0]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped or address


def _configured_networks() -> list[ipaddress._BaseNetwork]:
    networks = []
    for item in os.environ.get("NEXORA_TRUSTED_PROXY_CIDRS", _DEFAULT_CIDRS).split(","):
        item = item.strip()
        if not item or item == "*":
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return networks


def _host_networks() -> list[ipaddress._BaseNetwork]:
    hosts = tuple(
        h.strip() for h in os.environ.get("NEXORA_TRUSTED_PROXY_HOSTS", _DEFAULT_HOSTS).split(",")
        if h.strip() and h.strip() != "*"
    )
    now = time.monotonic()
    with _cache_lock:
        if _host_cache["key"] == hosts and _host_cache["expires"] > now:
            return list(_host_cache["networks"])
    networks: list[ipaddress._BaseNetwork] = []
    for host in hosts:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            continue
        for info in infos:
            address = _parse_ip(info[4][0])
            if address is not None:
                networks.append(ipaddress.ip_network(address))
    with _cache_lock:
        _host_cache.update(key=hosts, expires=now + _HOST_CACHE_TTL, networks=networks)
    return networks


def _is_trusted(address: ipaddress._BaseAddress, networks: list[ipaddress._BaseNetwork]) -> bool:
    return any(address.version == net.version and address in net for net in networks)


def resolve_client_address(request: Any) -> ClientAddress:
    client = getattr(request, "client", None) if request is not None else None
    peer = _parse_ip(getattr(client, "host", None))
    if peer is None:
        return ClientAddress(None, "unknown")
    networks = _configured_networks()
    if not _is_trusted(peer, networks):
        networks = networks + _host_networks()
        if not _is_trusted(peer, networks):
            return ClientAddress(str(peer), "direct")

    headers = getattr(request, "headers", None) or {}
    chain = [part for part in str(headers.get("x-forwarded-for") or "").split(",") if part.strip()]
    for raw in reversed(chain):
        hop = _parse_ip(raw)
        if hop is None:
            # A malformed hop means the rest of the chain cannot be trusted.
            break
        if not _is_trusted(hop, networks):
            return ClientAddress(str(hop), "trusted_proxy")
    real_ip = _parse_ip(headers.get("x-real-ip"))
    if real_ip is not None and not _is_trusted(real_ip, networks):
        return ClientAddress(str(real_ip), "trusted_proxy")
    # Only proxies were seen: report the proxy, never claim it is the client.
    return ClientAddress(str(peer), "unknown")


def client_ip(request: Any) -> str | None:
    return resolve_client_address(request).ip


def client_ip_for_rate_limit(request: Any) -> str:
    """slowapi key function: same address the audit log records."""
    return client_ip(request) or "unknown"


def reset_cache_for_tests() -> None:
    with _cache_lock:
        _host_cache.update(key=None, expires=0.0, networks=[])
