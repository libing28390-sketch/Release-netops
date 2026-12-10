"""SNMP identity, IF-MIB interface monitoring, LLDP, and raw walk transport.

Hardware discovery and polling execute versioned LibreNMS rules locally.
This module owns their SNMP transport and interface operations.
"""

import asyncio
import copy
from concurrent.futures import Future
import hashlib
import inspect
import json
import math
import re
import socket
import sys
import threading
from datetime import datetime, timezone
from collections import OrderedDict
from services.network_access_limiter import get_network_access_limiter
import logging
import time as _time
from collections.abc import Mapping
from typing import Any, Optional

from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
from services.snmp_counter_service import (
    calculate_counter_delta,
    load_counter_sample,
    parse_counter_value,
    save_counter_sample,
)
from services.snmp_result_types import (
    SNMP_WALK_FAILURE_STATUSES as _SNMP_WALK_FAILURE_STATUSES,
    SnmpInterfaceResult,
    SnmpTypedValue,
    SnmpWalkResult,
    SnmpWalkTimeoutError,
    _snmp_walk_failure_status,
)
from services.snmp_observability import SNMP_OBSERVABILITY

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════
# SNMP 并发控制 — 限制全局同时进行的 SNMP 操作数
# ═══════════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════════
# SNMP 采集结果短期缓存 — 避免同一设备短时间内重复采集
# ═══════════════════════════════════════════════════════════════
_SNMP_RESULT_CACHE_TTL = 20  # seconds
_SNMP_RESULT_CACHE_MAX_ENTRIES = 500
_SNMP_RESULT_CACHE_MAX_BYTES = 16 * 1024 * 1024
_SNMP_RESULT_CACHE_ENTRY_OVERHEAD_BYTES = 128
_SNMP_RESULT_CACHE_LOCK = threading.RLock()
_snmp_result_cache: OrderedDict[str, tuple[float, object, int]] = OrderedDict()
_SNMP_INTERFACE_COLLECTION_INFLIGHT_LOCK = threading.RLock()
_SNMP_INTERFACE_COLLECTION_INFLIGHT: dict[str, Future[object]] = {}
_SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS: dict[str, int] = {}
_SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS: dict[str, int] = {}


def _result_cache_object_size(*roots: object, limit: int) -> int:
    """Estimate retained Python object bytes, stopping once an entry cannot fit."""
    pending = list(roots)
    seen: set[int] = set()
    total = 0
    while pending:
        value = pending.pop()
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        try:
            total += sys.getsizeof(value, 0)
        except Exception:
            return limit + 1
        if total > limit:
            return limit + 1

        if isinstance(value, Mapping):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, (list, tuple, set, frozenset)):
            pending.extend(value)
        elif isinstance(value, memoryview):
            pending.append(value.obj)

        attributes = getattr(value, "__dict__", None)
        if isinstance(attributes, dict):
            pending.append(attributes)
        slots = getattr(type(value), "__slots__", ())
        if isinstance(slots, str):
            slots = (slots,)
        for slot in slots:
            if slot in {"__dict__", "__weakref__"}:
                continue
            try:
                pending.append(object.__getattribute__(value, slot))
            except (AttributeError, TypeError):
                continue

    return total


def _get_result_cache(key: str):
    now = _time.monotonic()
    with _SNMP_RESULT_CACHE_LOCK:
        entry = _snmp_result_cache.get(key)
        if entry is None:
            SNMP_OBSERVABILITY.record_cache_lookup(hit=False)
            return None
        if now - entry[0] >= _SNMP_RESULT_CACHE_TTL:
            _snmp_result_cache.pop(key, None)
            SNMP_OBSERVABILITY.record_cache_lookup(hit=False)
            return None
        _snmp_result_cache.move_to_end(key)
        try:
            value = copy.deepcopy(entry[1])
            SNMP_OBSERVABILITY.record_cache_lookup(hit=True)
            return value
        except Exception:
            _snmp_result_cache.pop(key, None)
            SNMP_OBSERVABILITY.record_cache_lookup(hit=False)
            return None


def _interface_cache_scope_token(cache_scope: str | Mapping[str, Any] | None) -> str:
    if cache_scope is None:
        scope_value = "default"
    elif isinstance(cache_scope, Mapping):
        scope_value = json.dumps(
            cache_scope,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )
    else:
        scope_value = str(cache_scope)
    return hashlib.sha256(scope_value.encode("utf-8")).hexdigest()[:16]


def _interface_cache_device_token(cache_scope: str | Mapping[str, Any] | None) -> str:
    device_id = str(cache_scope.get("device_id") or "").strip() if isinstance(cache_scope, Mapping) else ""
    if not device_id:
        return "shared"
    return hashlib.sha256(device_id.encode("utf-8")).hexdigest()[:16]


def _interface_result_cache_key(
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    version_key: str,
    template_only: bool,
    config: Mapping[str, Any],
    cache_scope: str | Mapping[str, Any] | None,
    *,
    collection_type: str = "data",
    community_token_source: str | None = None,
) -> str:
    credential_source = (
        str(community or "") if community_token_source is None else community_token_source
    )
    community_token = hashlib.sha256(credential_source.encode("utf-8")).hexdigest()[:12]
    config_token = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    scope_token = _interface_cache_scope_token(cache_scope)
    device_token = _interface_cache_device_token(cache_scope)
    return (
        f"intf:{device_token}:{scope_token}:{collection_type}:{ip}:{port}:{version_key}:{int(template_only)}:"
        f"{community_token}:{config_token}"
    )


def invalidate_snmp_result_cache_scope(device_id: str) -> int:
    """Clear scoped IF-MIB results for a deleted device and fence active owners."""
    normalized_id = str(device_id or "").strip()
    if not normalized_id:
        return 0
    device_token = hashlib.sha256(normalized_id.encode("utf-8")).hexdigest()[:16]
    key_prefix = f"intf:{device_token}:"
    with _SNMP_RESULT_CACHE_LOCK:
        with _SNMP_INTERFACE_COLLECTION_INFLIGHT_LOCK:
            active_futures = [
                (key, future)
                for key, future in _SNMP_INTERFACE_COLLECTION_INFLIGHT.items()
                if key.startswith(key_prefix)
            ]
            if active_futures or _SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS.get(device_token, 0):
                _SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS[device_token] = (
                    _SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS.get(device_token, 0) + 1
                )
            for key, future in active_futures:
                _SNMP_INTERFACE_COLLECTION_INFLIGHT.pop(key, None)
                if not future.done():
                    future.set_exception(RuntimeError("SNMP cache scope was invalidated"))
            stale_keys = [key for key in _snmp_result_cache if key.startswith(key_prefix)]
            for key in stale_keys:
                _snmp_result_cache.pop(key, None)
    return len(stale_keys)


def _claim_interface_collection(
    key: str,
    device_scope_token: str,
) -> tuple[Future[object], bool, int]:
    with _SNMP_INTERFACE_COLLECTION_INFLIGHT_LOCK:
        existing = _SNMP_INTERFACE_COLLECTION_INFLIGHT.get(key)
        generation = _SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS.get(device_scope_token, 0)
        if existing is not None:
            return existing, False, generation
        future: Future[object] = Future()
        _SNMP_INTERFACE_COLLECTION_INFLIGHT[key] = future
        _SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS[device_scope_token] = (
            _SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS.get(device_scope_token, 0) + 1
        )
        return future, True, generation


def _finish_interface_collection(
    key: str,
    future: Future[object],
    *,
    result: object | None = None,
    error: BaseException | None = None,
    device_scope_token: str = "shared",
) -> None:
    with _SNMP_INTERFACE_COLLECTION_INFLIGHT_LOCK:
        if not future.done():
            if error is not None:
                future.set_exception(error)
            else:
                future.set_result(result)
        if _SNMP_INTERFACE_COLLECTION_INFLIGHT.get(key) is future:
            _SNMP_INTERFACE_COLLECTION_INFLIGHT.pop(key, None)
        remaining_owners = _SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS.get(device_scope_token, 0) - 1
        if remaining_owners > 0:
            _SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS[device_scope_token] = remaining_owners
        else:
            _SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS.pop(device_scope_token, None)
        if remaining_owners <= 0 and not any(
            active_key.startswith(f"intf:{device_scope_token}:")
            for active_key in _SNMP_INTERFACE_COLLECTION_INFLIGHT
        ):
            _SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS.pop(device_scope_token, None)


async def _collect_interface_single_flight(key: str, device_scope_token: str, collector):
    future, is_owner, generation = _claim_interface_collection(key, device_scope_token)
    if not is_owner:
        shared_result = await asyncio.shield(asyncio.wrap_future(future))
        return copy.deepcopy(shared_result)

    try:
        result = await collector()
        cache_entry = _prepare_result_cache_entry(key, result)
        with _SNMP_RESULT_CACHE_LOCK:
            with _SNMP_INTERFACE_COLLECTION_INFLIGHT_LOCK:
                scope_was_invalidated = (
                    _SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS.get(device_scope_token, 0) != generation
                )
                if not scope_was_invalidated:
                    _store_result_cache_entry(key, cache_entry)
        shared_snapshot = copy.deepcopy(result)
    except BaseException as exc:
        _finish_interface_collection(
            key,
            future,
            error=exc,
            device_scope_token=device_scope_token,
        )
        raise
    _finish_interface_collection(
        key,
        future,
        result=shared_snapshot,
        device_scope_token=device_scope_token,
    )
    return result


def _prepare_result_cache_entry(key: str, value):
    if not isinstance(value, SnmpInterfaceResult) or value.collection_status != 'success':
        return None
    try:
        stored_value = copy.deepcopy(value)
    except Exception:
        return None

    now = _time.monotonic()
    try:
        estimated_bytes = (
            _result_cache_object_size(
                key,
                (now, stored_value, 0),
                limit=_SNMP_RESULT_CACHE_MAX_BYTES,
            )
            + _SNMP_RESULT_CACHE_ENTRY_OVERHEAD_BYTES
        )
    except Exception:
        return None
    return now, stored_value, estimated_bytes


def _store_result_cache_entry(key: str, entry: tuple[float, object, int] | None) -> None:
    if entry is None:
        return
    now, stored_value, estimated_bytes = entry
    _snmp_result_cache.pop(key, None)
    if estimated_bytes > _SNMP_RESULT_CACHE_MAX_BYTES:
        return
    _snmp_result_cache[key] = (now, stored_value, estimated_bytes)
    _snmp_result_cache.move_to_end(key)
    expired = [
        cached_key
        for cached_key, (created_at, _, _) in _snmp_result_cache.items()
        if now - created_at >= _SNMP_RESULT_CACHE_TTL
    ]
    for cached_key in expired:
        _snmp_result_cache.pop(cached_key, None)
    total_bytes = sum(entry[2] for entry in _snmp_result_cache.values())
    while (
        len(_snmp_result_cache) > _SNMP_RESULT_CACHE_MAX_ENTRIES
        or total_bytes > _SNMP_RESULT_CACHE_MAX_BYTES
    ):
        _snmp_result_cache.popitem(last=False)
        total_bytes = sum(entry[2] for entry in _snmp_result_cache.values())


def _set_result_cache(key: str, value) -> None:
    entry = _prepare_result_cache_entry(key, value)
    if entry is None:
        return
    with _SNMP_RESULT_CACHE_LOCK:
        _store_result_cache_entry(key, entry)


# ═══════════════════════════════════════════════════════════════
# Standard interface, system, and topology OIDs
# ═══════════════════════════════════════════════════════════════

# Standard IF-MIB OIDs (all vendors)
IF_DESCR       = '1.3.6.1.2.1.2.2.1.2'
IF_MTU         = '1.3.6.1.2.1.2.2.1.4'
IF_PHYS_ADDRESS = '1.3.6.1.2.1.2.2.1.6'
IF_ADMIN_STATUS = '1.3.6.1.2.1.2.2.1.7'
IF_OPER_STATUS = '1.3.6.1.2.1.2.2.1.8'
IF_SPEED       = '1.3.6.1.2.1.2.2.1.5'
IF_IN_OCTETS   = '1.3.6.1.2.1.2.2.1.10'
IF_OUT_OCTETS  = '1.3.6.1.2.1.2.2.1.16'
IF_HC_IN       = '1.3.6.1.2.1.31.1.1.1.6'
IF_HC_OUT      = '1.3.6.1.2.1.31.1.1.1.10'
IF_ALIAS       = '1.3.6.1.2.1.31.1.1.1.18'
IF_NAME        = '1.3.6.1.2.1.31.1.1.1.1'

# Standard IP-MIB address rows.  ``ipAddressIfIndex`` joins the address
# table to IF-MIB's ifIndex; ``ipAddressPrefix`` points at the corresponding
# row in ipAddressPrefixTable (whose index ends with the prefix length).
IP_ADDRESS_IF_INDEX = '1.3.6.1.2.1.4.34.1.3'
IP_ADDRESS_TYPE = '1.3.6.1.2.1.4.34.1.4'
IP_ADDRESS_PREFIX = '1.3.6.1.2.1.4.34.1.5'
IP_ADDRESS_STATUS = '1.3.6.1.2.1.4.34.1.7'
IP_ADDRESS_PREFIX_ENTRY = '1.3.6.1.2.1.4.32.1'

# Q-BRIDGE-MIB current membership is indexed by TimeMark and VLAN ID.  Its
# PortLists use dot1dBasePort numbers, which must be translated to ifIndex.
DOT1Q_VLAN_CURRENT_EGRESS_PORTS = '1.3.6.1.2.1.17.7.1.4.2.1.4'
DOT1Q_VLAN_CURRENT_UNTAGGED_PORTS = '1.3.6.1.2.1.17.7.1.4.2.1.5'
DOT1Q_VLAN_STATIC_NAME = '1.3.6.1.2.1.17.7.1.4.3.1.1'
DOT1Q_PORT_PVID = '1.3.6.1.2.1.17.7.1.4.5.1.1'

# IF-MIB high-speed (for >=10G interfaces)
IF_HIGH_SPEED     = '1.3.6.1.2.1.31.1.1.1.15'   # ifHighSpeed (Mbps)

# ifLastChange: sysUpTime when oper status last changed (hundredths of sec)
IF_LAST_CHANGE    = '1.3.6.1.2.1.2.2.1.9'        # ifLastChange (TimeTicks)
IF_COUNTER_DISCONTINUITY_TIME = '1.3.6.1.2.1.31.1.1.1.19'  # ifCounterDiscontinuityTime

# Standard IP-MIB IPv4 address translation (ARP) table.
IP_NET_TO_MEDIA_PHYS_ADDRESS = '1.3.6.1.2.1.4.22.1.2'
IP_NET_TO_MEDIA_TYPE = '1.3.6.1.2.1.4.22.1.4'

# Standard IP-MIB address-to-physical table (IPv4 ARP and IPv6 ND).
IP_NET_TO_PHYSICAL_PHYS_ADDRESS = '1.3.6.1.2.1.4.35.1.4'
IP_NET_TO_PHYSICAL_TYPE = '1.3.6.1.2.1.4.35.1.6'
IP_NET_TO_PHYSICAL_STATE = '1.3.6.1.2.1.4.35.1.7'

# Standard Q-BRIDGE-MIB forwarding and VLAN-to-FDB tables.
DOT1Q_TP_FDB_PORT = '1.3.6.1.2.1.17.7.1.2.2.1.2'
DOT1Q_TP_FDB_STATUS = '1.3.6.1.2.1.17.7.1.2.2.1.3'
DOT1Q_VLAN_FDB_ID = '1.3.6.1.2.1.17.7.1.4.2.1.3'
DOT1D_BASE_PORT_IF_INDEX = '1.3.6.1.2.1.17.1.4.1.2'


# IP-FORWARD-MIB inetCidrRouteTable.  The index is shared by all columns;
# only columns with MAX-ACCESS other than not-accessible can be walked.
INET_CIDR_ROUTE_IF_INDEX = '1.3.6.1.2.1.4.24.7.1.7'
INET_CIDR_ROUTE_TYPE = '1.3.6.1.2.1.4.24.7.1.8'
INET_CIDR_ROUTE_PROTO = '1.3.6.1.2.1.4.24.7.1.9'
INET_CIDR_ROUTE_AGE = '1.3.6.1.2.1.4.24.7.1.10'
INET_CIDR_ROUTE_NEXT_HOP_AS = '1.3.6.1.2.1.4.24.7.1.11'
INET_CIDR_ROUTE_METRIC1 = '1.3.6.1.2.1.4.24.7.1.12'
INET_CIDR_ROUTE_METRIC2 = '1.3.6.1.2.1.4.24.7.1.13'
INET_CIDR_ROUTE_METRIC3 = '1.3.6.1.2.1.4.24.7.1.14'
INET_CIDR_ROUTE_METRIC4 = '1.3.6.1.2.1.4.24.7.1.15'
INET_CIDR_ROUTE_METRIC5 = '1.3.6.1.2.1.4.24.7.1.16'
INET_CIDR_ROUTE_STATUS = '1.3.6.1.2.1.4.24.7.1.17'

# Standard routing-protocol neighbor tables (RFC 4273, RFC 4750, RFC 5643,
# and RFC 4444 respectively).
BGP4_PEER_IDENTIFIER = '1.3.6.1.2.1.15.3.1.1'
BGP4_LOCAL_AS = '1.3.6.1.2.1.15.2.0'
BGP4_PEER_STATE = '1.3.6.1.2.1.15.3.1.2'
BGP4_PEER_ADMIN_STATUS = '1.3.6.1.2.1.15.3.1.3'
BGP4_PEER_LOCAL_ADDRESS = '1.3.6.1.2.1.15.3.1.5'
BGP4_PEER_REMOTE_ADDRESS = '1.3.6.1.2.1.15.3.1.7'
BGP4_PEER_REMOTE_AS = '1.3.6.1.2.1.15.3.1.9'
BGP4_PEER_FSM_ESTABLISHED_TIME = '1.3.6.1.2.1.15.3.1.16'
# BGPv2/Cisco extensions expose IPv6 transport peers that the RFC 4273
# BGP4-MIB IPv4-indexed table cannot represent.
CISCO_BGP_PEER2_STATE = '1.3.6.1.4.1.9.9.187.1.2.5.1.1.3'
H3C_BGP4V2_PEER_STATE = '1.3.6.1.4.1.25506.2.183.1.1.1.3'
JUNIPER_BGP2_PEER_STATE = '1.3.6.1.4.1.2636.5.1.1.2.1.1.1.2'
JUNIPER_BGP2_PEER_REMOTE_ADDR_TYPE = '1.3.6.1.4.1.2636.5.1.1.2.1.1.1.10'
JUNIPER_BGP2_PEER_REMOTE_ADDR = '1.3.6.1.4.1.2636.5.1.1.2.1.1.1.11'
JUNIPER_BGP2_PEER_ROUTING_INSTANCE = '1.3.6.1.4.1.2636.5.1.1.2.1.1.1.15'
RIP2_PEER_ADDRESS = '1.3.6.1.2.1.23.4.1.1'
RIP2_PEER_DOMAIN = '1.3.6.1.2.1.23.4.1.2'
RIP2_PEER_LAST_UPDATE = '1.3.6.1.2.1.23.4.1.3'
RIP2_PEER_VERSION = '1.3.6.1.2.1.23.4.1.4'
RIP2_PEER_BAD_PACKETS = '1.3.6.1.2.1.23.4.1.5'
RIP2_PEER_BAD_ROUTES = '1.3.6.1.2.1.23.4.1.6'
EIGRP_PEER_ADDRESS_TYPE = '1.3.6.1.4.1.9.9.449.1.4.1.1.2'
EIGRP_PEER_ADDRESS = '1.3.6.1.4.1.9.9.449.1.4.1.1.3'
EIGRP_PEER_IF_INDEX = '1.3.6.1.4.1.9.9.449.1.4.1.1.4'
EIGRP_PEER_HOLD_TIME = '1.3.6.1.4.1.9.9.449.1.4.1.1.5'
OSPF_NBR_ROUTER_ID = '1.3.6.1.2.1.14.10.1.3'
OSPF_NBR_PRIORITY = '1.3.6.1.2.1.14.10.1.5'
OSPF_NBR_STATE = '1.3.6.1.2.1.14.10.1.6'
OSPF_NBR_EVENTS = '1.3.6.1.2.1.14.10.1.7'
OSPF_NBR_RETRANS_QUEUE = '1.3.6.1.2.1.14.10.1.8'
OSPFV3_NBR_ADDRESS_TYPE = '1.3.6.1.2.1.191.1.9.1.4'
OSPFV3_NBR_ADDRESS = '1.3.6.1.2.1.191.1.9.1.5'
OSPFV3_NBR_PRIORITY = '1.3.6.1.2.1.191.1.9.1.7'
OSPFV3_NBR_STATE = '1.3.6.1.2.1.191.1.9.1.8'
OSPFV3_NBR_EVENTS = '1.3.6.1.2.1.191.1.9.1.9'
ISIS_CIRC_IF_INDEX = '1.3.6.1.2.1.138.1.3.2.1.2'
ISIS_ADJ_STATE = '1.3.6.1.2.1.138.1.6.1.1.2'
ISIS_ADJ_THREE_WAY_STATE = '1.3.6.1.2.1.138.1.6.1.1.3'
ISIS_ADJ_SNPA_ADDRESS = '1.3.6.1.2.1.138.1.6.1.1.4'
ISIS_ADJ_NEIGHBOR_TYPE = '1.3.6.1.2.1.138.1.6.1.1.5'
ISIS_ADJ_NEIGHBOR_SYSTEM_ID = '1.3.6.1.2.1.138.1.6.1.1.6'
ISIS_ADJ_USAGE = '1.3.6.1.2.1.138.1.6.1.1.8'
ISIS_ADJ_HOLD_TIMER = '1.3.6.1.2.1.138.1.6.1.1.9'
ISIS_ADJ_NEIGHBOR_PRIORITY = '1.3.6.1.2.1.138.1.6.1.1.10'

# Interface error/discard/packet counters (RFC 1213)
IF_IN_ERRORS    = '1.3.6.1.2.1.2.2.1.14'
IF_OUT_ERRORS   = '1.3.6.1.2.1.2.2.1.20'
IF_IN_DISCARDS  = '1.3.6.1.2.1.2.2.1.13'
IF_OUT_DISCARDS = '1.3.6.1.2.1.2.2.1.19'
IF_IN_UCAST     = '1.3.6.1.2.1.2.2.1.11'
IF_OUT_UCAST    = '1.3.6.1.2.1.2.2.1.17'

# IF-MIB high-capacity packet counters.  These are Counter64 and are the
# correct denominator for error-rate calculations on high-speed H3C ports.
IF_HC_IN_UCAST       = '1.3.6.1.2.1.31.1.1.1.7'
IF_HC_IN_MULTICAST    = '1.3.6.1.2.1.31.1.1.1.8'
IF_HC_IN_BROADCAST    = '1.3.6.1.2.1.31.1.1.1.9'
IF_HC_OUT_UCAST      = '1.3.6.1.2.1.31.1.1.1.11'
IF_HC_OUT_MULTICAST  = '1.3.6.1.2.1.31.1.1.1.12'
IF_HC_OUT_BROADCAST  = '1.3.6.1.2.1.31.1.1.1.13'

# EtherLike-MIB error details.  FCS is the CRC-equivalent receive counter;
# the other counters explain the remaining hardware receive-error classes.
DOT3_HC_FCS_ERRORS          = '1.3.6.1.2.1.10.7.11.1.2'
DOT3_HC_FRAME_TOO_LONG      = '1.3.6.1.2.1.10.7.11.1.4'
DOT3_HC_INTERNAL_MAC_RX     = '1.3.6.1.2.1.10.7.11.1.5'
DOT3_HC_SYMBOL_ERRORS       = '1.3.6.1.2.1.10.7.11.1.6'
DOT3_FCS_ERRORS_32          = '1.3.6.1.2.1.10.7.2.1.3'

# The interface template deliberately mirrors the complete IF-MIB contract
# used by the collector.  Keeping the defaults in one place lets a model
# profile replace only the OIDs that differ on a vendor while preserving the
# standard fallback behaviour for every other field.
DEFAULT_INTERFACE_CONFIG = {
    'enabled': True,
    'if_name_oid': IF_NAME,
    'if_descr_oid': IF_DESCR,
    'if_alias_oid': IF_ALIAS,
    'if_admin_status_oid': IF_ADMIN_STATUS,
    'if_oper_status_oid': IF_OPER_STATUS,
    'if_high_speed_oid': IF_HIGH_SPEED,
    'if_speed_oid': IF_SPEED,
    'if_last_change_oid': IF_LAST_CHANGE,
    # Empty by default in applied templates. The standard IF-MIB collector
    # supplies this optional reset marker unless it is template-only.
    'if_counter_discontinuity_time_oid': '',
    # sysUpTime is used only to interpret ifLastChange; the applied interface
    # template owns this OID just like the rest of the interface table.
    'sys_uptime_oid': '1.3.6.1.2.1.1.3.0',
    'if_in_octets_oid': IF_IN_OCTETS,
    'if_out_octets_oid': IF_OUT_OCTETS,
    'if_hc_in_octets_oid': IF_HC_IN,
    'if_hc_out_octets_oid': IF_HC_OUT,
    'if_in_errors_oid': IF_IN_ERRORS,
    'if_out_errors_oid': IF_OUT_ERRORS,
    'if_in_discards_oid': IF_IN_DISCARDS,
    'if_out_discards_oid': IF_OUT_DISCARDS,
    'if_in_ucast_oid': IF_IN_UCAST,
    'if_out_ucast_oid': IF_OUT_UCAST,
    'if_hc_in_ucast_pkts_oid': IF_HC_IN_UCAST,
    'if_hc_in_multicast_pkts_oid': IF_HC_IN_MULTICAST,
    'if_hc_in_broadcast_pkts_oid': IF_HC_IN_BROADCAST,
    'if_hc_out_ucast_pkts_oid': IF_HC_OUT_UCAST,
    'if_hc_out_multicast_pkts_oid': IF_HC_OUT_MULTICAST,
    'if_hc_out_broadcast_pkts_oid': IF_HC_OUT_BROADCAST,
    'dot3_hc_fcs_errors_oid': DOT3_HC_FCS_ERRORS,
    'dot3_hc_frame_too_long_oid': DOT3_HC_FRAME_TOO_LONG,
    'dot3_hc_internal_mac_rx_errors_oid': DOT3_HC_INTERNAL_MAC_RX,
    'dot3_hc_symbol_errors_oid': DOT3_HC_SYMBOL_ERRORS,
    'dot3_fcs_errors_oid': DOT3_FCS_ERRORS_32,
    'counter_mode': 'auto',
    # --- Large-interface Walk capacity knobs (doc ch.5.2/P1-01). These stay
    # in the SAME device/model interface-config override system used for
    # OID overrides above -- never read from .env. Defaults below are the
    # existing, already-proven-safe hardcoded values (SNMP_WALK_DEFAULT_MAX_ROWS
    # / max_repetitions=20 / SNMP_COLLECTION_TIMEOUT_SECONDS); a profile may
    # override them per vendor/model/collection strategy but every value is
    # range-validated in normalize_interface_config() and an invalid or
    # missing override falls back to these safe defaults, never to 0 or
    # unbounded.
    'max_rows': None,
    'max_repetitions': None,
    'walk_timeout_seconds': None,
}

# A live template validation should fail fast for optional OIDs that are not
# exposed by the device's SNMP view.  The underlying bulk walker has its own
# retry/fallback path, so without an outer bound one missing OID can consume
# two full walk timeouts before the validation response is returned.
INTERFACE_PROBE_OID_TIMEOUT_SECONDS = SNMP_COLLECTION_TIMEOUT_SECONDS
SNMP_WALK_DEFAULT_MAX_ROWS = 5_000
# IF-MIB::ifNumber.0 -- an independent interface-table COUNT REFERENCE only.
# Never a physical port count; never proof of inventory completeness on its
# own (doc ch.4.1/4.2). See _read_if_number() near _snmp_get_versioned().
IF_NUMBER_OID = '1.3.6.1.2.1.2.1.0'
# Composite interface tasks use explicit phase budgets while each individual
# table walk stays bounded by SNMP_COLLECTION_TIMEOUT_SECONDS.
INTERFACE_DATA_TOTAL_TIMEOUT_SECONDS = SNMP_COLLECTION_TIMEOUT_SECONDS * 3

# Range-validated bounds for the large-interface Walk capacity knobs added
# in DEFAULT_INTERFACE_CONFIG above (doc ch.5.2/5.4/P1-01): (minimum,
# maximum, hardcoded_safe_default). The maximum is a service-side hard
# ceiling -- a profile can tune within this range after load testing, but
# can never request an unbounded or unproven-at-scale value (doc ch.5.1
# explicitly forbids simply raising the cap to e.g. 1_000_000).
_WALK_CAPACITY_BOUNDS: dict[str, tuple[int, int, int]] = {
    'max_rows': (1, 50_000, SNMP_WALK_DEFAULT_MAX_ROWS),
    'max_repetitions': (1, 200, 20),
    'walk_timeout_seconds': (1, 300, SNMP_COLLECTION_TIMEOUT_SECONDS),
}


def resolve_walk_capacity(config: Mapping[str, Any] | None) -> dict[str, int]:
    """Effective (max_rows, max_repetitions, walk_timeout_seconds) for a walk.

    ``config`` is the already-normalized interface config (or None). A
    missing/None override falls back to the hardcoded safe default -- never
    to 0 or an unbounded value -- so a caller with no device/model override
    on file keeps exactly today's behavior.
    """
    source = config if isinstance(config, Mapping) else {}
    effective: dict[str, int] = {}
    for key, (_minimum, _maximum, hardcoded_default) in _WALK_CAPACITY_BOUNDS.items():
        value = source.get(key)
        effective[key] = int(value) if isinstance(value, int) and not isinstance(value, bool) else hardcoded_default
    return effective
INTERFACE_HEALTH_TOTAL_TIMEOUT_SECONDS = SNMP_COLLECTION_TIMEOUT_SECONDS * 2
INTERFACE_INVENTORY_TOTAL_TIMEOUT_SECONDS = SNMP_COLLECTION_TIMEOUT_SECONDS * 2
INTERFACE_PROBE_TOTAL_TIMEOUT_SECONDS = INTERFACE_PROBE_OID_TIMEOUT_SECONDS * 3

_INTERFACE_OID_FIELDS = tuple(
    key for key in DEFAULT_INTERFACE_CONFIG if key.endswith('_oid')
)
_INTERFACE_OID_ALIASES = {
    'if_name': 'if_name_oid',
    'if_descr': 'if_descr_oid',
    'if_alias': 'if_alias_oid',
    'if_admin_status': 'if_admin_status_oid',
    'admin_status_oid': 'if_admin_status_oid',
    'if_oper_status': 'if_oper_status_oid',
    'if_high_speed': 'if_high_speed_oid',
    'if_speed': 'if_speed_oid',
    'if_last_change': 'if_last_change_oid',
    'if_counter_discontinuity_time': 'if_counter_discontinuity_time_oid',
    'counter_discontinuity_time_oid': 'if_counter_discontinuity_time_oid',
    'sys_uptime': 'sys_uptime_oid',
    'if_in_octets': 'if_in_octets_oid',
    'if_out_octets': 'if_out_octets_oid',
    'if_hc_in_oid': 'if_hc_in_octets_oid',
    'if_hc_out_oid': 'if_hc_out_octets_oid',
    'if_hc_in_octets': 'if_hc_in_octets_oid',
    'if_hc_out_octets': 'if_hc_out_octets_oid',
    'if_in_errors': 'if_in_errors_oid',
    'if_out_errors': 'if_out_errors_oid',
    'if_in_discards': 'if_in_discards_oid',
    'if_out_discards': 'if_out_discards_oid',
    'if_in_ucast': 'if_in_ucast_oid',
    'if_out_ucast': 'if_out_ucast_oid',
    'if_hc_in_ucast': 'if_hc_in_ucast_pkts_oid',
    'if_hc_in_ucast_pkts': 'if_hc_in_ucast_pkts_oid',
    'if_hc_in_multicast': 'if_hc_in_multicast_pkts_oid',
    'if_hc_in_multicast_pkts': 'if_hc_in_multicast_pkts_oid',
    'if_hc_in_broadcast': 'if_hc_in_broadcast_pkts_oid',
    'if_hc_in_broadcast_pkts': 'if_hc_in_broadcast_pkts_oid',
    'if_hc_out_ucast': 'if_hc_out_ucast_pkts_oid',
    'if_hc_out_ucast_pkts': 'if_hc_out_ucast_pkts_oid',
    'if_hc_out_multicast': 'if_hc_out_multicast_pkts_oid',
    'if_hc_out_multicast_pkts': 'if_hc_out_multicast_pkts_oid',
    'if_hc_out_broadcast': 'if_hc_out_broadcast_pkts_oid',
    'if_hc_out_broadcast_pkts': 'if_hc_out_broadcast_pkts_oid',
    'dot3_hc_fcs_errors': 'dot3_hc_fcs_errors_oid',
    'dot3_hc_frame_too_long': 'dot3_hc_frame_too_long_oid',
    'dot3_hc_internal_mac_rx_errors': 'dot3_hc_internal_mac_rx_errors_oid',
    'dot3_hc_symbol_errors': 'dot3_hc_symbol_errors_oid',
    'dot3_fcs_errors': 'dot3_fcs_errors_oid',
    'name_oid': 'if_name_oid',
    'descr_oid': 'if_descr_oid',
    'alias_oid': 'if_alias_oid',
    'oper_status_oid': 'if_oper_status_oid',
    'high_speed_oid': 'if_high_speed_oid',
    'speed_oid': 'if_speed_oid',
    'last_change_oid': 'if_last_change_oid',
    'in_octets_oid': 'if_in_octets_oid',
    'out_octets_oid': 'if_out_octets_oid',
    'hc_in_oid': 'if_hc_in_octets_oid',
    'hc_out_oid': 'if_hc_out_octets_oid',
}

# Standard MIB-2 system info OIDs
SYS_DESCR    = '1.3.6.1.2.1.1.1.0'
SYS_UPTIME   = '1.3.6.1.2.1.1.3.0'
SYS_CONTACT  = '1.3.6.1.2.1.1.4.0'
SYS_NAME     = '1.3.6.1.2.1.1.5.0'
SYS_LOCATION = '1.3.6.1.2.1.1.6.0'
SYS_OBJECT_ID = '1.3.6.1.2.1.1.2.0'

_METRIC_OID_PATTERN = re.compile(r'^\d+(?:\.\d+)+$')


def normalize_metric_oid(value: Any) -> str:
    """Normalize and validate one interface-profile OID.

    A leading dot is accepted because both ``.1.3...`` and ``1.3...`` are
    common representations in vendor documentation.  Interface profiles store
    the canonical dotted-decimal form without leading/trailing dots.
    """
    raw = str(value or '').strip().strip('.')
    if not raw:
        return ''
    if len(raw) > 128 or not _METRIC_OID_PATTERN.fullmatch(raw):
        raise ValueError('OID must be a dotted decimal SNMP OID, for example 1.3.6.1.2.1.1.3.0')
    return raw


def normalize_interface_config(value: Any = None) -> dict[str, Any]:
    """Normalize a model-scoped interface OID override.

    An empty value means that the built-in IF-MIB mapping should be used.  A
    non-empty mapping is expanded with the standard defaults so the collector
    never has to guess which OID a missing field represents.  ``counter_mode``
    is intentionally explicit: ``auto`` prefers a paired Counter64 result and
    falls back to a paired Counter32 result, while ``32``/``64`` force one
    width and never mix the two directions.
    """
    if isinstance(value, Mapping):
        raw = dict(value)
    elif isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return {}
        raw = dict(decoded) if isinstance(decoded, Mapping) else {}
    else:
        return {}
    if not raw:
        return {}

    normalized: dict[str, Any] = dict(DEFAULT_INTERFACE_CONFIG)
    enabled = raw.get('enabled', True)
    if isinstance(enabled, str):
        enabled = enabled.strip().casefold() not in {'', '0', 'false', 'no', 'off'}
    normalized['enabled'] = bool(enabled)
    mode = str(raw.get('counter_mode') or raw.get('counter_width') or raw.get('counter_bits') or 'auto').strip().casefold()
    if mode in {'32bit', 'counter32', 'counter_32'}:
        mode = '32'
    elif mode in {'64bit', 'counter64', 'counter_64'}:
        mode = '64'
    if mode not in {'auto', '32', '64'}:
        raise ValueError('counter_mode must be auto, 32, or 64')
    normalized['counter_mode'] = mode

    for submitted_key, canonical_key in _INTERFACE_OID_ALIASES.items():
        if canonical_key not in raw and submitted_key in raw:
            raw[canonical_key] = raw[submitted_key]
    for key in _INTERFACE_OID_FIELDS:
        submitted = raw.get(key, normalized[key])
        try:
            normalized[key] = normalize_metric_oid(submitted)
        except ValueError as exc:
            raise ValueError(f'{key} must be a dotted decimal SNMP OID') from exc

    # A table cannot be correlated without at least one identity OID.  The
    # standard collector uses ifName first and ifDescr as fallback; custom
    # profiles may replace either one, but not both with an empty value.
    if not normalized['if_name_oid'] and not normalized['if_descr_oid']:
        raise ValueError('interface profile requires if_name_oid or if_descr_oid')
    if mode == '64' and (not normalized['if_hc_in_octets_oid'] or not normalized['if_hc_out_octets_oid']):
        raise ValueError('counter_mode 64 requires both high-capacity octet OIDs')
    if mode == '32' and (not normalized['if_in_octets_oid'] or not normalized['if_out_octets_oid']):
        raise ValueError('counter_mode 32 requires both legacy octet OIDs')

    # Large-interface Walk capacity overrides (doc ch.5.2/P1-01). Omitted or
    # explicit None keeps today's hardcoded safe default; an out-of-range
    # value is rejected rather than silently clamped, so a bad profile fails
    # fast at save time instead of degrading collection quietly.
    for numeric_key, (minimum, maximum, _hardcoded_default) in _WALK_CAPACITY_BOUNDS.items():
        submitted = raw.get(numeric_key)
        if submitted is None:
            normalized[numeric_key] = None
            continue
        try:
            parsed = int(submitted)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f'{numeric_key} must be an integer') from exc
        if not (minimum <= parsed <= maximum):
            raise ValueError(f'{numeric_key} must be between {minimum} and {maximum}')
        normalized[numeric_key] = parsed
    return normalized


def _parse_snmp_number(value: Any) -> float | None:
    """Extract a numeric SNMP value from puresnmp's string representation."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or 'nosuchobject' in text.lower() or 'nosuchinstance' in text.lower():
        return None
    match = re.search(r'(?<![A-Za-z])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?![A-Za-z])', text)
    if not match:
        return None
    try:
        number = float(match.group(0))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _typed_value_from_raw(raw: Any) -> SnmpTypedValue:
    """Convert a puresnmp raw value without throwing away its type.

    ``PyWrapper`` intentionally pythonizes values and therefore loses the
    distinction between Counter32, Counter64, Gauge32 and Integer32.  Metric
    profiles use the raw Client path so width validation is based on the
    received ASN.1 type rather than on the magnitude of the number.
    """
    type_name = type(raw).__name__.casefold()
    if "counter64" in type_name:
        snmp_type, counter_bits = "counter", 64
    elif "counter" in type_name:
        snmp_type, counter_bits = "counter", 32
    elif "gauge64" in type_name:
        snmp_type, counter_bits = "gauge", 64
    elif "gauge" in type_name:
        snmp_type, counter_bits = "gauge", 32
    elif "timetick" in type_name:
        snmp_type, counter_bits = "timeticks", 32
    elif any(token in type_name for token in ("integer", "unsigned")):
        snmp_type, counter_bits = "integer", 32
    elif isinstance(raw, (int, float)):
        # This branch is only a defensive fallback for test doubles or an
        # alternate SNMP library.  It is intentionally not accepted as a
        # counter unless the template separately declares the counter width.
        snmp_type, counter_bits = "python_number", None
    else:
        snmp_type, counter_bits = "other", None

    raw_number = getattr(raw, "value", raw)
    if snmp_type == "counter":
        number = parse_counter_value(raw_number, counter_bits)
    elif isinstance(raw_number, bool):
        number = None
    else:
        try:
            number = float(raw_number)
        except (TypeError, ValueError):
            number = _parse_snmp_number(raw_number)
        if number is not None and not math.isfinite(number):
            number = None
    return SnmpTypedValue(number=number, snmp_type=snmp_type, counter_bits=counter_bits)


# ═══════════════════════════════════════════════════════════════
# puresnmp async helpers (replaces pysnmp — Python 3.13 compatible)
# ═══════════════════════════════════════════════════════════════

def _val_to_str(val) -> str:
    """Convert puresnmp value to a clean string."""
    if isinstance(val, bytes):
        return val.decode('utf-8', errors='replace').strip('\r\n \x00')
    return str(val).strip()


def parse_snmp_uptime_seconds(value: Any) -> Optional[float]:
    """Normalize SNMP TimeTicks and common timedelta text into seconds."""
    if value is None or isinstance(value, bool):
        return None

    raw_value = str(value).strip()
    if not raw_value:
        return None

    tick_match = re.search(r'\(\s*(\d+)\s*(?:ticks?)?\s*\)', raw_value, re.IGNORECASE)
    if tick_match:
        return int(tick_match.group(1)) / 100.0

    duration_match = re.fullmatch(
        r'(?:(?P<days>\d+)\s+days?,?\s*)?(?P<hours>\d+):(?P<minutes>[0-5]\d):(?P<seconds>[0-5]\d(?:\.\d+)?)',
        raw_value,
        re.IGNORECASE,
    )
    if duration_match:
        days = int(duration_match.group('days') or 0)
        hours = int(duration_match.group('hours'))
        minutes = int(duration_match.group('minutes'))
        seconds = float(duration_match.group('seconds'))
        return float(days * 86400 + hours * 3600 + minutes * 60) + seconds

    if re.fullmatch(r'\d+(?:\.\d+)?', raw_value):
        return float(raw_value) / 100.0
    return None


_SNMP_TRANSPORT_RETRIES = 2
_SNMP_TRANSPORT_TIMEOUT_SECONDS = min(
    5.0,
    max(1.0, SNMP_COLLECTION_TIMEOUT_SECONDS / (_SNMP_TRANSPORT_RETRIES + 1)),
)
_SNMP_MAX_RESPONSE_DATAGRAM_BYTES = 60 * 1024


class _SafeSNMPClientProtocol(asyncio.DatagramProtocol):
    """Cancellation-safe UDP protocol for puresnmp requests.

    puresnmp 2.0.1 unconditionally calls ``Future.set_result`` when a
    datagram arrives.  A response can arrive after an outer timeout has
    cancelled that Future, especially on Windows' Proactor event loop.  The
    guards below make late packets and transport callbacks harmless while
    preserving the original cancellation/timeout semantics.
    """

    def __init__(self, packet: bytes) -> None:
        self.packet = packet
        self.transport = None
        self.future = asyncio.get_running_loop().create_future()

    def connection_made(self, transport) -> None:
        self.transport = transport
        transport.sendto(self.packet)

    def _close_transport(self) -> None:
        if self.transport is not None:
            self.transport.close()

    def connection_lost(self, exc) -> None:
        if exc is not None and not self.future.done():
            self.future.set_exception(exc)

    def datagram_received(self, data, addr) -> None:
        if self.future.done():
            self._close_transport()
            return
        self.future.set_result(data)
        self._close_transport()

    def error_received(self, exc) -> None:
        if not self.future.done():
            self.future.set_exception(exc)

    async def get_data(self, timeout):
        from puresnmp.exc import Timeout

        try:
            return await asyncio.wait_for(self.future, timeout)
        except (asyncio.TimeoutError, socket.timeout) as exc:
            if self.transport is not None:
                self.transport.abort()
            raise Timeout(
                f'{timeout} second timeout exceeded on UDP transport.'
            ) from exc
        except asyncio.CancelledError:
            if self.transport is not None:
                self.transport.abort()
            raise


def _snmpv3_credentials(profile: Mapping[str, Any]):
    """Create puresnmp USM credentials from a resolved, server-side profile."""
    from puresnmp import Auth, Priv, V3

    username = str(profile.get('username') or '').strip()
    level = str(profile.get('security_level') or 'authPriv').strip().casefold()
    if not username:
        raise ValueError('SNMPv3 username is missing')
    if level not in {'noauthnopriv', 'authnopriv', 'authpriv'}:
        raise ValueError('Unsupported SNMPv3 security level')

    auth = None
    privacy = None
    if level != 'noauthnopriv':
        auth_password = str(profile.get('auth_password') or '')
        auth_method = str(profile.get('auth_protocol') or 'SHA').strip().casefold()
        auth_methods = {
            'md5': 'md5',
            'sha': 'sha1', 'sha1': 'sha1', 'sha-1': 'sha1',
            'sha224': 'sha224', 'sha-224': 'sha224',
            'sha256': 'sha256', 'sha-256': 'sha256',
            'sha384': 'sha384', 'sha-384': 'sha384',
            'sha512': 'sha512', 'sha-512': 'sha512',
        }
        if not auth_password:
            raise ValueError('SNMPv3 authentication password is missing')
        if auth_method not in auth_methods:
            raise ValueError('Unsupported SNMPv3 authentication protocol')
        auth = Auth(auth_password.encode('utf-8'), auth_methods[auth_method])

    if level == 'authpriv':
        from services.snmp_v3_aes_ext import (
            normalize_snmpv3_priv_protocol,
            register_snmpv3_aes_extensions,
        )

        register_snmpv3_aes_extensions()
        priv_password = str(profile.get('priv_password') or '')
        priv_method = normalize_snmpv3_priv_protocol(profile.get('priv_protocol') or 'AES')
        if not priv_password:
            raise ValueError('SNMPv3 privacy password is missing')
        if not priv_method:
            raise ValueError('Unsupported SNMPv3 privacy protocol')
        privacy = Priv(priv_password.encode('utf-8'), priv_method)

    context_name = str(profile.get('context_name') or '').encode('utf-8')
    return V3(username, auth=auth, priv=privacy), context_name


def _normalize_snmp_version(version: Any) -> str:
    """Return one canonical supported SNMP version or reject the input."""
    version_key = str(version or '2c').strip().casefold()
    aliases = {
        '1': '1',
        'v1': '1',
        '2': '2c',
        '2c': '2c',
        'v2c': '2c',
        '3': '3',
        'v3': '3',
        'snmpv3': '3',
    }
    try:
        return aliases[version_key]
    except KeyError as exc:
        raise ValueError(f'Unsupported SNMP version: {version_key or "<empty>"}') from exc


def _build_versioned_snmp_client(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int,
    version: str,
):
    """Build a bounded puresnmp client for v1/v2c or a resolved v3 profile."""
    from puresnmp import V1, V2C

    version_key = _normalize_snmp_version(version)
    if version_key == '3':
        if not isinstance(community_or_profile, Mapping):
            raise ValueError('SNMPv3 requires a bound credential profile')
        credentials, context_name = _snmpv3_credentials(community_or_profile)
        if context_name:
            return _build_snmp_client(ip, credentials, port, context_name=context_name)
        return _build_snmp_client(ip, credentials, port)
    community = str(community_or_profile or '')
    auth = V1(community) if version_key == '1' else V2C(community)
    return _build_snmp_client(ip, auth, port)


def _build_snmp_client(ip: str, auth, port: int, *, context_name: bytes = b''):
    """Build a client whose internal deadline fits the collector deadline."""
    from puresnmp import Client

    if context_name:
        client = Client(ip, auth, port=port, sender=_safe_send_udp, context_name=context_name)
    else:
        client = Client(ip, auth, port=port, sender=_safe_send_udp)
    # Keep one datagram attempt short enough that transport retries can happen
    # inside the collector's longer total walk deadline.
    client.configure(
        timeout=_SNMP_TRANSPORT_TIMEOUT_SECONDS,
        retries=_SNMP_TRANSPORT_RETRIES,
    )
    return client


async def _safe_send_udp(
    endpoint,
    packet: bytes,
    timeout: int = _SNMP_TRANSPORT_TIMEOUT_SECONDS,
    loop=None,
    retries: int = _SNMP_TRANSPORT_RETRIES,
) -> bytes:
    """Send one SNMP datagram and always close its asyncio UDP transport.

    puresnmp's default sender leaves the transport open when the protocol
    reports an OS-level socket error. Automatic telemetry calls this sender
    frequently, so make cleanup unconditional for success, timeout, error,
    and task cancellation paths.
    """
    from puresnmp.exc import Timeout, TooBig

    if loop is None:
        loop = asyncio.get_event_loop()
    # ``retries`` counts retransmissions after the initial request; keep the
    # initial attempt distinct so retries=2 means three total PDU attempts.
    remaining = max(1, int(retries) + 1)

    while remaining > 0:
        protocol = None
        datagram_transport = None
        try:
            datagram_transport, protocol = await loop.create_datagram_endpoint(
                lambda: _SafeSNMPClientProtocol(packet),
                remote_addr=(str(endpoint.ip), endpoint.port),
            )
            response = await protocol.get_data(timeout)
            if len(response) > _SNMP_MAX_RESPONSE_DATAGRAM_BYTES:
                raise TooBig(
                    None,
                    f"SNMP response datagram exceeds {_SNMP_MAX_RESPONSE_DATAGRAM_BYTES} bytes",
                )
            return response
        except Timeout:
            remaining -= 1
            if remaining <= 0:
                raise
            SNMP_OBSERVABILITY.record_pdu_retry()
        finally:
            active_transport = getattr(protocol, 'transport', None) or datagram_transport
            if active_transport is not None:
                try:
                    active_transport.close()
                except Exception as exc:
                    logger.debug('Failed to close SNMP UDP transport (%s)', type(exc).__name__)

    raise Timeout(f'{timeout} second timeout exceeded on UDP transport.')


async def _snmp_get(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    version: str = '2c',
    queue_timeout: Optional[float] = None,
) -> Optional[str]:
    """GET one OID via puresnmp using v1, v2c, or a resolved v3 profile.

    ``timeout`` bounds the device request only and starts once a limiter
    permit is held; queueing is bounded by ``queue_timeout`` (or the limiter
    default) and is not reported as a device timeout (review #2).
    """
    limiter_kwargs = {'timeout': queue_timeout} if queue_timeout is not None else {}

    async def _request_with_limiter():
        async with get_network_access_limiter().async_snmp(device=ip, port=port, **limiter_kwargs):
            version_key = _normalize_snmp_version(version)
            from puresnmp import PyWrapper

            client = PyWrapper(_build_versioned_snmp_client(ip, community, port, version_key))
            return await asyncio.wait_for(client.get(oid), timeout=timeout)

    try:
        result = await _request_with_limiter()
        if result is None:
            return None
        v = _val_to_str(result)
        if v and 'noSuchObject' not in v and 'noSuchInstance' not in v:
            return v
    except Exception as exc:
        if str(version or '').strip().casefold() in {'3', 'v3', 'snmpv3'}:
            logger.debug('SNMPv3 GET %s %s failed (%s)', ip, oid, type(exc).__name__)
        else:
            logger.debug('SNMP GET %s %s failed (%s)', ip, oid, type(exc).__name__)
    return None


async def _snmp_get_v3(
    ip: str,
    username: str,
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    auth_password: str = '',
    auth_protocol: str = '',
    priv_password: str = '',
    priv_protocol: str = '',
    context_name: str = '',
    security_level: str = '',
    queue_timeout: Optional[float] = None,
) -> Optional[str]:
    """GET one OID using an explicitly configured SNMPv3 security profile.

    The device ``timeout`` starts after the limiter permit is held (review #2).
    """
    limiter_kwargs = {'timeout': queue_timeout} if queue_timeout is not None else {}

    async def _request_with_limiter():
        async with get_network_access_limiter().async_snmp(device=ip, port=port, **limiter_kwargs):
            from puresnmp import PyWrapper

            profile = {
                'username': username,
                'security_level': security_level or ('authPriv' if priv_protocol else 'authNoPriv' if auth_protocol else 'noAuthNoPriv'),
                'auth_password': auth_password,
                'auth_protocol': auth_protocol or 'SHA',
                'priv_password': priv_password,
                'priv_protocol': priv_protocol or 'AES',
                'context_name': context_name,
            }
            client = PyWrapper(_build_versioned_snmp_client(ip, profile, port, '3'))
            return await asyncio.wait_for(client.get(oid), timeout=timeout)

    try:
        result = await _request_with_limiter()
        if result is None:
            return None
        value = _val_to_str(result)
        if value and 'noSuchObject' not in value and 'noSuchInstance' not in value:
            return value
    except Exception as exc:
        # Never include SNMPv3 secrets or library exception text in logs.
        logger.debug('SNMPv3 GET %s %s failed (%s)', ip, oid, type(exc).__name__)
    return None


class _InvalidSNMPWalkResponse(RuntimeError):
    reason_code = "invalid_response"


def _numeric_oid_arcs(value: Any) -> tuple[int, ...] | None:
    """Parse a dotted-decimal OID into numeric arcs for order comparisons."""
    try:
        normalized = normalize_metric_oid(value)
    except (TypeError, ValueError):
        return None
    arcs = tuple(int(part) for part in normalized.split('.'))
    if len(arcs) < 2 or arcs[0] > 2:
        return None
    if arcs[0] < 2 and arcs[1] > 39:
        return None
    return arcs


def _is_oid_strict_descendant(oid_arcs: tuple[int, ...], base_arcs: tuple[int, ...]) -> bool:
    return len(oid_arcs) > len(base_arcs) and oid_arcs[:len(base_arcs)] == base_arcs


def _snmp_walk_exception_kind(value: Any) -> str:
    """Return the IF-MIB walk meaning for SNMP exception values, if any."""
    name = type(value).__name__.casefold()
    try:
        text = _val_to_str(value).casefold()
    except Exception:
        text = ""
    token = f"{name} {text}"
    normalized = re.sub(r"[^a-z]", "", token)
    if "endofmibview" in normalized:
        return "end"
    if "nosuchobject" in normalized or "nosuchinstance" in normalized:
        return "invalid"
    return ""


def _cross_validate_interface_indices(
    name_ifindices: "set[int]",
    admin_ifindices: "set[int]",
    oper_ifindices: "set[int]",
) -> dict[str, Any]:
    """Cross-validate ifIndex sets across the identity/admin/oper tables (doc ch.4.2/4.3).

    Pure, independently unit-testable: no device I/O, no database access, no
    API-layer concerns. Every required IF-MIB table (ifName/ifDescr,
    ifAdminStatus, ifOperStatus) must be compared by ifIndex -- a walk that
    "completes" at the protocol level does not by itself prove the three
    tables describe the same interface set (SNMP View restrictions, agent
    bugs, or partial reloads can all desynchronize them).

    Returns a dict with:
      - ``index_sets_consistent``: True only when all three sets are equal.
        A caller with only one or two tables available should pass the same
        set twice (or an empty set) and treat the result accordingly; this
        function itself never guesses a missing table's membership.
      - ``missing_ifindices``: sorted ifIndex values present in the identity
        table (``name_ifindices``) but absent from at least one status
        table -- i.e. indices IF-MIB claims exist that a status table did
        not return a row for.
      - ``unexpected_ifindices``: sorted ifIndex values present in a status
        table but absent from the identity table -- i.e. indices with
        status but no name, which should never happen on a healthy agent.
      - ``duplicate_ifindices``: sorted ifIndex values that could not be
        used as a unique set key for any of the three inputs (the caller
        passes sets, so this is always empty; kept for forward
        compatibility with callers that later pass raw row lists).
      - ``invalid_ifindices``: always empty for this pure-set contract;
        callers are responsible for filtering non-positive/non-integer
        ifIndex values before building the sets (see
        ``collect_interface_inventory``/``_collect_interface_data_uncached``,
        which already drop ``if_index <= 0`` and non-numeric suffixes).
    """
    name_set = {int(v) for v in (name_ifindices or set())}
    admin_set = {int(v) for v in (admin_ifindices or set())}
    oper_set = {int(v) for v in (oper_ifindices or set())}

    missing = (name_set - admin_set) | (name_set - oper_set)
    unexpected = (admin_set - name_set) | (oper_set - name_set)
    index_sets_consistent = not missing and not unexpected and (admin_set == oper_set)

    return {
        "index_sets_consistent": index_sets_consistent,
        "missing_ifindices": sorted(missing),
        "unexpected_ifindices": sorted(unexpected),
        "duplicate_ifindices": [],
        "invalid_ifindices": [],
    }


def _uniform_walk_failure_status(
    walk_results: Mapping[str, "SnmpWalkResult"],
    oids: list[str],
) -> str | None:
    statuses = {walk_results[oid].status for oid in oids if oid in walk_results}
    if len(statuses) != 1:
        return None
    status = next(iter(statuses))
    return status if status in _SNMP_WALK_FAILURE_STATUSES else None


def _finalize_snmp_walk_result(
    result: SnmpWalkResult,
    oid: str,
    *,
    started_at: float | None = None,
) -> SnmpWalkResult:
    """Record one completed WALK result without changing its list contract."""
    result.oid = result.oid or str(oid or "")
    if started_at is not None and result.duration_ms <= 0:
        result.duration_ms = max(0.0, (_time.monotonic() - started_at) * 1000)
    result.record_metrics()
    return result


def _as_snmp_walk_result(rows: Any, oid: str) -> SnmpWalkResult:
    """Adapt legacy list walkers without changing their list call contract."""
    if isinstance(rows, SnmpWalkResult):
        return _finalize_snmp_walk_result(rows, oid)
    values = list(rows or [])
    result = SnmpWalkResult(
        values,
        status="success" if values else "complete_empty",
        complete=True,
        reason_code="" if values else "empty_walk_capability_unverified",
        oid=oid,
    )
    return _finalize_snmp_walk_result(result, oid)


async def _snmp_walk(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    max_rows: Optional[int] = 200,
    version: str = '2c',
    raise_on_error: bool = False,
    preserve_octets: bool = False,
    prefer_bulk: bool = False,
    max_repetitions: int = 20,
) -> SnmpWalkResult:
    """Walk an OID subtree via puresnmp, return list of (oid_suffix, value).

    The collector remains v2c by default.  The optional v1 path is used by
    the read-only template tester and keeps the same transport/error handling;
    existing collection callers do not need to change their arguments.
    ``raise_on_error`` is reserved for interactive diagnostics and
    completeness-sensitive collectors that must tell a timeout from a
    completed walk with no matching OID instances.  The returned list remains
    backward compatible while exposing ``truncated`` when the row budget was
    reached before the subtree walk completed.  ``preserve_octets`` keeps raw
    OCTET STRING bytes in ``octet_values`` for callers that need lossless
    binary handling without changing the normal string result. ``prefer_bulk``
    opts this walk into GETBULK for SNMPv2c/v3; the default keeps existing
    callers on GETNEXT.
    """
    walk_started = _time.monotonic()
    results = SnmpWalkResult(
        status="in_progress",
        complete=False,
        oid=oid,
    )
    # Preserve the historical caller spelling for ordinary GETNEXT walks.
    # The opt-in bulk path normalizes it separately before building requests.
    base_oid = oid.rstrip('.')
    normalized_base_oid = str(base_oid).strip('.')
    base_oid_arcs = _numeric_oid_arcs(normalized_base_oid)
    version_key = _normalize_snmp_version(version)

    if prefer_bulk and base_oid_arcs is None:
        results.mark_failed("invalid_response", duration_ms=0.0)
        return results

    bulk_fallback_attempted = False
    rows_consumed = 0

    def _replace_result(target: SnmpWalkResult, source: SnmpWalkResult) -> None:
        target.clear()
        target.extend(source)
        target.truncated = source.truncated
        target.complete = source.complete
        target.status = source.status
        target.reason_code = source.reason_code
        target.oid = source.oid or oid
        target.duration_ms = source.duration_ms
        target.octet_values.clear()
        target.octet_values.update(source.octet_values)

    def _merge_partial_results(*sources: SnmpWalkResult) -> SnmpWalkResult:
        merged = SnmpWalkResult(status="partial", complete=False, oid=oid)
        positions: dict[str, int] = {}
        for source in sources:
            for suffix, value in source:
                normalized_suffix = str(suffix)
                position = positions.get(normalized_suffix)
                if position is None:
                    positions[normalized_suffix] = len(merged)
                    merged.append((normalized_suffix, value))
                else:
                    merged[position] = (normalized_suffix, value)
            merged.octet_values.update(source.octet_values)
            merged.truncated = merged.truncated or source.truncated
            if source.reason_code and not merged.reason_code:
                merged.reason_code = source.reason_code
        if merged.truncated:
            merged.status = "truncated"
            merged.reason_code = "row_limit_reached"
        merged.duration_ms = max(0.0, (_time.monotonic() - walk_started) * 1000)
        return merged

    async def _consume_walk(
        client: Any,
        target: SnmpWalkResult,
        *,
        use_bulk: bool,
        strict_subtree: bool = False,
        bulk_size: int = 20,
    ) -> None:
        nonlocal rows_consumed
        walk_oid = normalized_base_oid if use_bulk or strict_subtree else base_oid
        previous_oid_arcs = base_oid_arcs
        walker = (
            client.bulkwalk([walk_oid], bulk_size=bulk_size)
            if use_bulk
            else client.walk(walk_oid)
        )
        async for varbind in walker:
            raw_value = varbind.value
            exception_kind = _snmp_walk_exception_kind(raw_value)
            if exception_kind == "end":
                return
            if exception_kind == "invalid":
                raise _InvalidSNMPWalkResponse("SNMP walk returned NoSuchObject/NoSuchInstance")

            oid_str = str(varbind.oid)
            if use_bulk or strict_subtree:
                oid_str = oid_str.strip('.')
                current_oid_arcs = _numeric_oid_arcs(oid_str)
                if current_oid_arcs is None or previous_oid_arcs is None:
                    raise _InvalidSNMPWalkResponse("SNMP walk returned a malformed numeric OID")
                if current_oid_arcs <= previous_oid_arcs:
                    raise _InvalidSNMPWalkResponse("SNMP walk OIDs are duplicate or non-monotonic")
                if not _is_oid_strict_descendant(current_oid_arcs, base_oid_arcs):
                    return
                previous_oid_arcs = current_oid_arcs
                suffix = '.'.join(str(arc) for arc in current_oid_arcs[len(base_oid_arcs):])
            else:
                # Keep the original GETNEXT suffix behavior for callers that
                # did not opt into the LLDP bulk transport.
                suffix = oid_str[len(base_oid) + 1:] if oid_str.startswith(base_oid + '.') else oid_str
            value = _val_to_str(raw_value)
            target.append((suffix, value))
            rows_consumed += 1
            if preserve_octets and isinstance(raw_value, (bytes, bytearray)):
                target.octet_values[suffix] = bytes(raw_value)
            if max_rows is not None and rows_consumed >= max_rows:
                target.truncated = True
                target.complete = False
                target.status = "truncated"
                target.reason_code = "row_limit_reached"
                return

    async def _collect():
        nonlocal bulk_fallback_attempted
        from puresnmp import PyWrapper
        from puresnmp.exc import GenErr, TooBig

        client = PyWrapper(_build_versioned_snmp_client(ip, community, port, version_key))
        if not prefer_bulk:
            await _consume_walk(client, results, use_bulk=False)
            return
        if version_key == '1':
            await _consume_walk(client, results, use_bulk=False, strict_subtree=True)
            return

        async def _fallback_to_getnext(
            *failed_attempts: SnmpWalkResult,
        ) -> None:
            nonlocal bulk_fallback_attempted
            bulk_fallback_attempted = True
            SNMP_OBSERVABILITY.record_walk_fallback()
            fallback_results = SnmpWalkResult()
            try:
                await _consume_walk(
                    client,
                    fallback_results,
                    use_bulk=False,
                    strict_subtree=True,
                )
            except BaseException:
                _replace_result(results, _merge_partial_results(*failed_attempts, fallback_results))
                raise
            # A completed fallback is authoritative: rows may have changed
            # between attempts, so never merge a successful fallback with
            # data from a failed GETBULK response.
            _replace_result(results, fallback_results)

        bulk_results = SnmpWalkResult()
        try:
            await _consume_walk(
                client, bulk_results, use_bulk=True,
                bulk_size=max(1, int(max_repetitions)),
            )
        except TooBig:
            initial_bulk_size = max(1, int(max_repetitions))
            reduced_bulk_size = max(1, initial_bulk_size // 2)
            if reduced_bulk_size >= initial_bulk_size:
                await _fallback_to_getnext(bulk_results)
            else:
                reduced_results = SnmpWalkResult()
                try:
                    await _consume_walk(
                        client, reduced_results, use_bulk=True,
                        bulk_size=reduced_bulk_size,
                    )
                except (GenErr, TooBig):
                    await _fallback_to_getnext(bulk_results, reduced_results)
                except BaseException:
                    _replace_result(results, _merge_partial_results(bulk_results, reduced_results))
                    raise
                else:
                    _replace_result(results, reduced_results)
        except GenErr:
            await _fallback_to_getnext(bulk_results)
        except BaseException:
            # Preserve evidence collected before cancellation/timeout, while
            # allowing the caller to distinguish it from a complete walk.
            _replace_result(results, bulk_results)
            raise
        else:
            _replace_result(results, bulk_results)

    async def _run_with_limiter() -> None:
        async with get_network_access_limiter().async_snmp(device=ip, port=port):
            await _collect()

    try:
        # Include permit queue time in the same monotonic total walk deadline.
        await asyncio.wait_for(_run_with_limiter(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        results.mark_failed(
            "timeout",
            timed_out=True,
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        logger.debug('SNMP WALK %s %s timeout after %s s (%s rows collected)', ip, oid, timeout, len(results))
        if raise_on_error:
            raise SnmpWalkTimeoutError(results) from exc
    except Exception as exc:
        is_timeout = (
            isinstance(exc, (TimeoutError, socket.timeout, asyncio.TimeoutError))
            or type(exc).__name__.strip().lower() in {'timeout', 'requesttimeout'}
        )
        results.mark_failed(
            "timeout" if is_timeout else getattr(exc, "reason_code", type(exc).__name__.strip().lower()),
            timed_out=is_timeout,
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        if version_key == '3':
            logger.debug('SNMPv3 WALK %s %s failed (%s)', ip, oid, type(exc).__name__)
        else:
            logger.debug('SNMP WALK %s %s failed (%s)', ip, oid, type(exc).__name__)
        if raise_on_error:
            if is_timeout:
                raise SnmpWalkTimeoutError(results) from exc
            if prefer_bulk and bulk_fallback_attempted and results:
                try:
                    exc.partial_results = results
                except Exception:
                    pass
            raise
    else:
        results.mark_completed(duration_ms=(_time.monotonic() - walk_started) * 1000)
    return results


async def _snmp_get_versioned(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int,
    version: str,
) -> Optional[str]:
    """Call the scalar helper without changing the v2c monkeypatch contract."""
    version_key = _normalize_snmp_version(version)
    if version_key == '2c':
        return await _snmp_get(ip, community, oid, port)
    if version_key == '3':
        if not isinstance(community, Mapping):
            return None
        return await _snmp_get_v3(
            ip,
            str(community.get('username') or ''),
            oid,
            port,
            auth_password=str(community.get('auth_password') or ''),
            auth_protocol=str(community.get('auth_protocol') or ''),
            priv_password=str(community.get('priv_password') or ''),
            priv_protocol=str(community.get('priv_protocol') or ''),
            context_name=str(community.get('context_name') or ''),
            security_level=str(community.get('security_level') or ''),
        )
    return await _snmp_get(ip, community, oid, port, version=version_key)


async def _read_if_number(
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    version: str,
) -> dict[str, Any]:
    """Read IF-MIB::ifNumber.0 as an independent interface-table count
    *reference* (doc ch.4.1/4.2) -- NOT a physical port count, and NEVER
    coerced to 0 on failure. Callers must branch on ``status`` and only
    trust ``value`` when ``status == "ok"``.

    Reuses the existing versioned GET path, so SNMP v2c/v3 auth, per-device
    rate limiting and timeout handling all apply exactly as for any other
    scalar GET; a failed read never blocks the rest of interface collection.
    """
    version_key = _normalize_snmp_version(version)
    try:
        raw = await _snmp_get_versioned(ip, community, IF_NUMBER_OID, port, version_key)
    except asyncio.TimeoutError:
        return {'status': 'timeout', 'value': None, 'raw': None, 'error': 'timeout'}
    except Exception as exc:
        return {
            'status': _snmp_walk_failure_status(type(exc).__name__),
            'value': None,
            'raw': None,
            'error': type(exc).__name__,
        }
    if raw is None:
        return {'status': 'unsupported', 'value': None, 'raw': None, 'error': 'no_such_object'}
    try:
        parsed = int(str(raw).strip())
    except (TypeError, ValueError, OverflowError):
        return {'status': 'invalid', 'value': None, 'raw': str(raw), 'error': 'non_integer_value'}
    if parsed < 0:
        return {'status': 'invalid', 'value': None, 'raw': str(raw), 'error': 'negative_value'}
    return {'status': 'ok', 'value': parsed, 'raw': str(raw), 'error': ''}


class _SnmpBatchGetResult(dict[str, Optional[str]]):
    """Mapping-compatible GET results with per-instance transport failures."""

    def __init__(self, values: Mapping[str, Optional[str]], failed_oids: set[str] | frozenset[str] = frozenset()) -> None:
        super().__init__(values)
        self.failed_oids = frozenset(failed_oids)


async def _snmp_get_many_versioned(
    ip: str,
    community: str | Mapping[str, Any],
    oids: list[str],
    port: int,
    version: str,
    *,
    binary_oids: frozenset[str] = frozenset(),
) -> dict[str, Optional[str]]:
    """Read known instances in bounded GET batches, without walking columns.

    SNMPv1 rejects an entire request containing one unavailable instance.
    Split only protocol size/missing-instance errors so healthy instances are
    retained, while timeouts and authentication failures never fan out into
    one request per sensor.
    """
    from puresnmp import PyWrapper
    from puresnmp.exc import NoSuchOID, TooBig

    requested = list(dict.fromkeys(str(oid).strip('.') for oid in oids))
    if any(not re.fullmatch(r'\d+(?:\.\d+)+', oid) for oid in requested):
        raise ValueError('SNMP GET instances must be numeric OIDs')
    results: dict[str, Optional[str]] = {oid: None for oid in requested}
    failed_oids: set[str] = set()
    semaphore = asyncio.Semaphore(4)
    # Review #2: the shared device budget starts when the first limiter permit
    # is held, so queueing behind the global SNMP limiter is not counted as a
    # device timeout. Queue wait itself remains bounded by the limiter.
    budget: dict[str, float] = {}

    async def read_batch(batch: list[str]) -> None:
        split = False
        async def _request_batch():
            async with semaphore:
                async with get_network_access_limiter().async_snmp(device=ip, port=port):
                    loop = asyncio.get_running_loop()
                    deadline = budget.setdefault('deadline', loop.time() + SNMP_COLLECTION_TIMEOUT_SECONDS)
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise asyncio.TimeoutError('SNMP batch GET device budget exhausted')
                    client = PyWrapper(_build_versioned_snmp_client(ip, community, port, version))
                    return await asyncio.wait_for(client.multiget(batch), timeout=remaining)

        if 'deadline' in budget and budget['deadline'] <= asyncio.get_running_loop().time():
            failed_oids.update(batch)
            return
        try:
            values = await _request_batch()
            if len(values) != len(batch):
                raise ValueError('Unexpected SNMP GET response length')
            for oid, value in zip(batch, values):
                if value is None:
                    continue
                text = "0x" + value.hex() if oid in binary_oids and isinstance(value, bytes) else _val_to_str(value)
                if not any(token in text.casefold() for token in ('nosuchobject', 'nosuchinstance', 'endofmibview')):
                    results[oid] = text
        except (NoSuchOID, TooBig) as exc:
            split = len(batch) > 1
            if not split and isinstance(exc, TooBig):
                failed_oids.update(batch)
        except Exception as exc:
            logger.debug('SNMP batch GET %s failed (%s)', ip, type(exc).__name__)
            failed_oids.update(batch)
        if split:
            middle = len(batch) // 2
            await read_batch(batch[:middle])
            await read_batch(batch[middle:])

    await asyncio.gather(*(read_batch(requested[start:start + 20]) for start in range(0, len(requested), 20)))
    return _SnmpBatchGetResult(results, failed_oids)


async def _snmp_walk_versioned(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int,
    version: str,
) -> list[tuple[str, str]]:
    """Call the walk helper while preserving legacy v2c test doubles."""
    if str(version or '2c').strip().lower() in {'v2c', '2c', '2', ''}:
        return await _snmp_walk(ip, community, oid, port)
    return await _snmp_walk(ip, community, oid, port, version=version)


async def _snmp_get_typed(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    version: str = '2c',
) -> Optional[SnmpTypedValue]:
    """GET one OID while preserving its puresnmp ASN.1 type."""
    async def _request_with_limiter():
        async with get_network_access_limiter().async_snmp(device=ip, port=port):
            version_key = _normalize_snmp_version(version)
            from puresnmp import ObjectIdentifier

            client = _build_versioned_snmp_client(ip, community, port, version_key)
            return await client.get(ObjectIdentifier(oid))

    try:
        result = await asyncio.wait_for(_request_with_limiter(), timeout=timeout)
        typed = _typed_value_from_raw(result)
        return typed if typed.number is not None else None
    except Exception as exc:
        if str(version or '').strip().casefold() in {'3', 'v3', 'snmpv3'}:
            logger.debug('Typed SNMPv3 GET %s %s failed (%s)', ip, oid, type(exc).__name__)
        else:
            logger.debug('Typed SNMP GET %s %s failed (%s)', ip, oid, type(exc).__name__)
    return None


async def _snmp_walk_typed(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    max_rows: int = 200,
    version: str = '2c',
) -> SnmpWalkResult:
    """WALK one OID subtree and preserve each row's ASN.1 type."""
    walk_started = _time.monotonic()
    results = SnmpWalkResult(status="in_progress", complete=False, oid=oid)
    try:
        base_oid = normalize_metric_oid(oid)
    except (TypeError, ValueError):
        results.mark_failed("invalid_response", duration_ms=0.0)
        return results
    base_oid_arcs = _numeric_oid_arcs(base_oid)
    if base_oid_arcs is None:
        results.mark_failed("invalid_response", duration_ms=0.0)
        return results

    async def _collect():
        version_key = _normalize_snmp_version(version)
        from puresnmp import ObjectIdentifier

        client = _build_versioned_snmp_client(ip, community, port, version_key)
        previous_oid_arcs = base_oid_arcs
        async for varbind in client.walk(ObjectIdentifier(base_oid)):
            exception_kind = _snmp_walk_exception_kind(varbind.value)
            if exception_kind == "end":
                return
            if exception_kind == "invalid":
                raise _InvalidSNMPWalkResponse("SNMP walk returned NoSuchObject/NoSuchInstance")
            current_oid_arcs = _numeric_oid_arcs(varbind.oid)
            if current_oid_arcs is None:
                raise _InvalidSNMPWalkResponse("SNMP walk returned a malformed numeric OID")
            if current_oid_arcs <= previous_oid_arcs:
                raise _InvalidSNMPWalkResponse("SNMP walk OIDs are duplicate or non-monotonic")
            if not _is_oid_strict_descendant(current_oid_arcs, base_oid_arcs):
                return
            previous_oid_arcs = current_oid_arcs
            suffix = '.'.join(str(arc) for arc in current_oid_arcs[len(base_oid_arcs):])
            typed = _typed_value_from_raw(varbind.value)
            if typed.number is not None:
                results.append((suffix, typed))
            if len(results) >= max_rows:
                results.truncated = True
                results.complete = False
                results.status = "truncated"
                results.reason_code = "row_limit_reached"
                return

    async def _run_with_limiter() -> None:
        async with get_network_access_limiter().async_snmp(device=ip, port=port):
            await _collect()

    try:
        await asyncio.wait_for(_run_with_limiter(), timeout=timeout)
    except asyncio.TimeoutError:
        results.mark_failed(
            "timeout",
            timed_out=True,
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        logger.debug("Typed SNMP WALK %s %s timeout after %ss (%s rows)", ip, oid, timeout, len(results))
    except Exception as exc:
        results.mark_failed(
            getattr(exc, "reason_code", type(exc).__name__.strip().lower()),
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        if str(version or '').strip().casefold() in {'3', 'v3', 'snmpv3'}:
            logger.debug('Typed SNMPv3 WALK %s %s failed (%s)', ip, oid, type(exc).__name__)
        else:
            logger.debug('Typed SNMP WALK %s %s failed (%s)', ip, oid, type(exc).__name__)
    else:
        results.mark_completed(duration_ms=(_time.monotonic() - walk_started) * 1000)
    return results


async def _snmp_bulk_walk_typed(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    max_repetitions: int = 20,
    max_rows: int = 2000,
    version: str = '2c',
    _allow_reduced_retry: bool = True,
) -> SnmpWalkResult:
    """Typed GETBULK walk used for interface counters."""
    walk_started = _time.monotonic()
    results = SnmpWalkResult(status="in_progress", complete=False, oid=oid)
    try:
        base_oid = normalize_metric_oid(oid)
    except (TypeError, ValueError):
        results.mark_failed("invalid_response", duration_ms=0.0)
        return results
    base_oid_arcs = _numeric_oid_arcs(base_oid)
    if base_oid_arcs is None:
        results.mark_failed("invalid_response", duration_ms=0.0)
        return results

    async def _collect():
        version_key = _normalize_snmp_version(version)
        from puresnmp import ObjectIdentifier

        client = _build_versioned_snmp_client(ip, community, port, version_key)
        walker = (
            client.walk(ObjectIdentifier(base_oid))
            if version_key in {'v1', '1'}
            else client.bulkwalk([ObjectIdentifier(base_oid)], bulk_size=max_repetitions)
        )
        previous_oid_arcs = base_oid_arcs
        async for varbind in walker:
            exception_kind = _snmp_walk_exception_kind(varbind.value)
            if exception_kind == "end":
                return
            if exception_kind == "invalid":
                raise _InvalidSNMPWalkResponse("SNMP walk returned NoSuchObject/NoSuchInstance")
            current_oid_arcs = _numeric_oid_arcs(varbind.oid)
            if current_oid_arcs is None:
                raise _InvalidSNMPWalkResponse("SNMP walk returned a malformed numeric OID")
            if current_oid_arcs <= previous_oid_arcs:
                raise _InvalidSNMPWalkResponse("SNMP walk OIDs are duplicate or non-monotonic")
            if not _is_oid_strict_descendant(current_oid_arcs, base_oid_arcs):
                return
            previous_oid_arcs = current_oid_arcs
            suffix = '.'.join(str(arc) for arc in current_oid_arcs[len(base_oid_arcs):])
            typed = _typed_value_from_raw(varbind.value)
            if typed.number is not None:
                results.append((suffix, typed))
            if len(results) >= max_rows:
                results.truncated = True
                results.complete = False
                results.status = "truncated"
                results.reason_code = "row_limit_reached"
                return

    walk_failed = False
    failure_reason = ""
    timed_out = False
    compatibility_error = False
    too_big_error = False

    async def _run_with_limiter() -> None:
        async with get_network_access_limiter().async_snmp(device=ip, port=port):
            await _collect()

    try:
        await asyncio.wait_for(_run_with_limiter(), timeout=timeout)
    except asyncio.TimeoutError:
        walk_failed = True
        timed_out = True
        failure_reason = "timeout"
        logger.debug("Typed SNMP BULK_WALK %s %s timeout after %ss (%s rows)", ip, oid, timeout, len(results))
    except Exception as exc:
        walk_failed = True
        failure_reason = getattr(exc, "reason_code", type(exc).__name__.strip().lower())
        from puresnmp.exc import GenErr, TooBig

        compatibility_error = isinstance(exc, (GenErr, TooBig))
        too_big_error = isinstance(exc, TooBig)
        if str(version or '').strip().casefold() in {'3', 'v3', 'snmpv3'}:
            logger.debug('Typed SNMPv3 BULK_WALK %s %s failed (%s)', ip, oid, type(exc).__name__)
        else:
            logger.debug('Typed SNMP BULK_WALK %s %s failed (%s)', ip, oid, type(exc).__name__)
    if not results and walk_failed and compatibility_error:
        remaining = max(0.01, float(timeout) - (_time.monotonic() - walk_started))
        if too_big_error and _allow_reduced_retry and max_repetitions > 1:
            # Retry once with a smaller response before using GETNEXT. Pass
            # only the remaining monotonic walk budget to the retry.
            return await _snmp_bulk_walk_typed(
                ip,
                community,
                oid,
                port,
                timeout=remaining,
                max_repetitions=max(1, int(max_repetitions) // 2),
                max_rows=max_rows,
                version=version,
                _allow_reduced_retry=False,
            )
        SNMP_OBSERVABILITY.record_walk_fallback()
        return await _snmp_walk_typed(
            ip,
            community,
            oid,
            port,
            timeout=remaining,
            max_rows=max_rows,
            version=version,
        )
    if walk_failed:
        results.mark_failed(
            failure_reason,
            timed_out=timed_out,
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
    else:
        results.mark_completed(duration_ms=(_time.monotonic() - walk_started) * 1000)
    return results


async def _snmp_bulk_walk(
    ip: str,
    community: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    max_repetitions: int = 20,
    version: str = '2c',
    max_rows: int = SNMP_WALK_DEFAULT_MAX_ROWS,
) -> SnmpWalkResult:
    """Bulk Walk an OID subtree via puresnmp, using GETBULK for high performance."""
    try:
        row_limit = int(max_rows)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError('max_rows must be a positive integer') from exc
    if row_limit < 1:
        raise ValueError('max_rows must be a positive integer')
    # Keep one application deadline and the shared error/fallback policy for
    # both legacy GETBULK callers and callers that use _snmp_walk directly.
    # Count rows across retries/fallbacks so compatibility handling cannot
    # multiply the caller's memory budget.
    return await _snmp_walk(
        ip,
        community,
        oid,
        port,
        timeout=timeout,
        max_rows=row_limit,
        version=version,
        prefer_bulk=True,
        max_repetitions=max_repetitions,
    )


async def _snmp_bulk_walk_complete(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    oid: str,
    port: int = 161,
    *,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    max_repetitions: int = 20,
    version: str = '2c',
    max_rows: int = SNMP_WALK_DEFAULT_MAX_ROWS,
) -> list[tuple[str, Any]]:
    """Walk an entire subtree and propagate failures instead of returning partial rows.

    Unlike the general telemetry walkers, this helper is for replacing current
    inventory snapshots. A timeout, protocol error, or row budget limit must
    not look like a successful, shorter table to the caller.
    """
    walk_started = _time.monotonic()
    base_oid = normalize_metric_oid(oid)
    base_oid_arcs = _numeric_oid_arcs(base_oid)
    if base_oid_arcs is None:
        raise ValueError('SNMP walk OID is required')
    try:
        row_limit = int(max_rows)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError('max_rows must be a positive integer') from exc
    if row_limit < 1:
        raise ValueError('max_rows must be a positive integer')
    version_key = _normalize_snmp_version(version)
    rows_consumed = 0
    last_attempt_rows: list[tuple[str, Any]] = []

    class _RowBudgetExceeded(Exception):
        pass

    async def _walk_attempt(*, use_bulk: bool, bulk_size: int) -> list[tuple[str, Any]]:
        nonlocal rows_consumed, last_attempt_rows
        from puresnmp import ObjectIdentifier

        client = _build_versioned_snmp_client(ip, community_or_profile, port, version)
        # SNMPv1 has no GETBULK PDU. Keep the same complete-walk contract
        # by using GETNEXT for v1 and GETBULK for v2c/v3.
        walker = (
            client.walk(ObjectIdentifier(base_oid))
            if not use_bulk or version_key in {'v1', '1'}
            else client.bulkwalk(
                [ObjectIdentifier(base_oid)],
                bulk_size=max(1, int(bulk_size)),
            )
        )
        rows: list[tuple[str, Any]] = []
        last_attempt_rows = rows
        previous_oid_arcs = base_oid_arcs
        async for varbind in walker:
            raw_value = varbind.value
            exception_kind = _snmp_walk_exception_kind(raw_value)
            if exception_kind == "end":
                break
            if exception_kind == "invalid":
                raise _InvalidSNMPWalkResponse("SNMP walk returned NoSuchObject/NoSuchInstance")
            current_oid_arcs = _numeric_oid_arcs(varbind.oid)
            if current_oid_arcs is None:
                raise _InvalidSNMPWalkResponse("SNMP walk returned a malformed numeric OID")
            if current_oid_arcs <= previous_oid_arcs:
                raise _InvalidSNMPWalkResponse("SNMP walk OIDs are duplicate or non-monotonic")
            if not _is_oid_strict_descendant(current_oid_arcs, base_oid_arcs):
                # An ordered OID outside the requested subtree is the normal
                # end-of-walk marker.
                break
            previous_oid_arcs = current_oid_arcs
            suffix = '.'.join(str(arc) for arc in current_oid_arcs[len(base_oid_arcs):])
            rows.append((suffix, getattr(raw_value, 'value', raw_value)))
            rows_consumed += 1
            if rows_consumed >= row_limit:
                raise _RowBudgetExceeded
        return rows

    async def _collect() -> list[tuple[str, Any]]:
        from puresnmp.exc import GenErr, TooBig

        bulk_size = max(1, int(max_repetitions))
        if version_key in {'v1', '1'}:
            return await _walk_attempt(use_bulk=False, bulk_size=bulk_size)
        try:
            return await _walk_attempt(use_bulk=True, bulk_size=bulk_size)
        except TooBig:
            # Make one smaller GETBULK request before an explicit GETNEXT
            # compatibility fallback, all under the caller's single timeout.
            reduced_size = max(1, bulk_size // 2)
            if reduced_size < bulk_size:
                try:
                    return await _walk_attempt(use_bulk=True, bulk_size=reduced_size)
                except (GenErr, TooBig):
                    SNMP_OBSERVABILITY.record_walk_fallback()
                    return await _walk_attempt(use_bulk=False, bulk_size=reduced_size)
            SNMP_OBSERVABILITY.record_walk_fallback()
            return await _walk_attempt(use_bulk=False, bulk_size=bulk_size)
        except GenErr:
            SNMP_OBSERVABILITY.record_walk_fallback()
            return await _walk_attempt(use_bulk=False, bulk_size=bulk_size)

    async def _run_with_limiter() -> list[tuple[str, Any]]:
        async with get_network_access_limiter().async_snmp(device=ip, port=port):
            return await _collect()

    try:
        results = await asyncio.wait_for(
            _run_with_limiter(), timeout=max(1.0, float(timeout)),
        )
    except asyncio.TimeoutError as exc:
        failed = SnmpWalkResult(last_attempt_rows, complete=False, oid=base_oid)
        failed.mark_failed(
            "timeout", timed_out=True,
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        raise TimeoutError(f'SNMP walk timed out for OID {base_oid}') from exc
    except _InvalidSNMPWalkResponse:
        failed = SnmpWalkResult(last_attempt_rows, complete=False, oid=base_oid)
        failed.mark_failed(
            "invalid_response",
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        raise
    except _RowBudgetExceeded as exc:
        failed = SnmpWalkResult(
            last_attempt_rows, truncated=True, complete=False, oid=base_oid,
        )
        failed.mark_failed(
            "row_limit_reached",
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        raise RuntimeError(
            f'SNMP walk row_budget_exceeded for OID {base_oid} at {row_limit} rows'
        ) from exc
    except asyncio.CancelledError:
        failed = SnmpWalkResult(last_attempt_rows, complete=False, oid=base_oid)
        failed.mark_failed(
            "cancelled",
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        raise
    except Exception as exc:
        failed = SnmpWalkResult(last_attempt_rows, complete=False, oid=base_oid)
        failure_reason = getattr(exc, "reason_code", type(exc).__name__.strip().lower())
        failed.mark_failed(
            failure_reason,
            timed_out=isinstance(exc, (TimeoutError, socket.timeout)),
            duration_ms=(_time.monotonic() - walk_started) * 1000,
        )
        raise RuntimeError(f'SNMP walk failed for OID {base_oid} ({type(exc).__name__})') from exc
    result = SnmpWalkResult(
        results,
        status="success" if results else "complete_empty",
        complete=True,
        reason_code="" if results else "empty_walk_capability_unverified",
        oid=base_oid,
        duration_ms=(_time.monotonic() - walk_started) * 1000,
    )
    result.mark_completed()
    return result


def _snmp_text_value(value: Any) -> str:
    """Decode SNMP text/octet values without exposing binary bytes as replacement text."""
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytearray):
        value = bytes(value)
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace').strip('\r\n \x00')
    return str(value or '').strip()


def _snmp_integer_value(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed


def _interface_status_code_from_if_mib(value: Any) -> int | None:
    parsed = _snmp_integer_value(value)
    if parsed is not None:
        return parsed
    match = re.search(r'\((\d+)\)\s*$', str(value or '').strip())
    return int(match.group(1)) if match else None


def _interface_status_from_if_mib(value: Any) -> str:
    raw_text = str(value or '').strip().casefold()
    text_key = re.sub(r'[^a-z]', '', raw_text)
    text_states = {
        'up': 'up',
        'down': 'down',
        'testing': 'testing',
        'unknown': 'unknown',
        'dormant': 'dormant',
        'notpresent': 'notPresent',
        'lowerlayerdown': 'lowerLayerDown',
    }
    if text_key in text_states:
        return text_states[text_key]
    status = _interface_status_code_from_if_mib(value)
    return {
        1: 'up',
        2: 'down',
        3: 'testing',
        4: 'unknown',
        5: 'dormant',
        6: 'notPresent',
        7: 'lowerLayerDown',
    }.get(status, 'unknown')


def _interface_admin_status_from_if_mib(value: Any) -> str:
    raw_text = str(value or '').strip().casefold()
    text_key = re.sub(r'[^a-z]', '', raw_text)
    text_states = {'up': 'up', 'down': 'down', 'testing': 'testing'}
    if text_key in text_states:
        return text_states[text_key]
    status = _interface_status_code_from_if_mib(value)
    return {1: 'up', 2: 'down', 3: 'testing'}.get(status, 'unknown')


def _interface_status_quality_from_if_mib(value: Any, *, admin: bool = False) -> str:
    code = _interface_status_code_from_if_mib(value)
    if code is not None:
        valid_codes = {1, 2, 3} if admin else {1, 2, 3, 4, 5, 6, 7}
        return 'observed' if code in valid_codes else 'invalid'
    text_key = re.sub(r'[^a-z]', '', str(value or '').strip().casefold())
    allowed = {'up', 'down', 'testing'} if admin else {
        'up', 'down', 'testing', 'unknown', 'dormant', 'notpresent', 'lowerlayerdown',
    }
    return 'observed' if text_key in allowed else 'invalid'


async def collect_interface_status_data(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Read IF-MIB identity, status, speed, alias, physical address, and MTU.

    This intentionally avoids counters: telemetry sampling owns traffic and
    error counters, while this collector maintains the CMDB projection. Every
    required table walk is complete before any returned rows are used.
    """
    version_key = _normalize_snmp_version(version)
    collection_deadline = _time.monotonic() + max(1.0, float(timeout)) * 3

    async def _walk_complete(oid: str):
        remaining = collection_deadline - _time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f'IF-MIB collection budget expired before OID {oid}')
        return await asyncio.wait_for(
            _snmp_bulk_walk_complete(
                ip, community, oid, port,
                timeout=min(max(1.0, float(timeout)), remaining),
                version=version_key,
            ),
            timeout=remaining,
        )

    name_rows = _as_snmp_walk_result(
        await _walk_complete(IF_NAME),
        IF_NAME,
    )
    if not name_rows and name_rows.status in {"complete_empty", "unsupported"}:
        name_rows = await _walk_complete(IF_DESCR)
    elif not name_rows.complete:
        raise RuntimeError('IF-MIB identity walk did not complete; retaining the previous interface snapshot')
    if not name_rows:
        raise RuntimeError('IF-MIB returned no interface names')

    interface_names: dict[str, str] = {}
    for suffix, raw_name in name_rows:
        try:
            if_index = int(suffix)
        except (TypeError, ValueError, OverflowError):
            continue
        name = _snmp_text_value(raw_name)
        if if_index > 0 and name:
            interface_names[str(if_index)] = name
    if not interface_names:
        raise RuntimeError('IF-MIB returned no usable interface names')

    admin_rows, oper_rows = await asyncio.gather(
        _walk_complete(IF_ADMIN_STATUS),
        _walk_complete(IF_OPER_STATUS),
    )
    admin_by_index = {str(index): value for index, value in admin_rows}
    oper_by_index = {str(index): value for index, value in oper_rows}
    if not admin_by_index or not oper_by_index:
        raise RuntimeError('IF-MIB status tables returned no rows')

    name_ifindex_set = {int(index) for index in interface_names}
    admin_ifindex_set = {int(index) for index in admin_by_index if str(index).lstrip('-').isdigit()}
    oper_ifindex_set = {int(index) for index in oper_by_index if str(index).lstrip('-').isdigit()}
    cross_validation = _cross_validate_interface_indices(
        name_ifindex_set, admin_ifindex_set, oper_ifindex_set,
    )
    if not cross_validation["index_sets_consistent"]:
        raise RuntimeError(
            'IF-MIB identity/admin/operational status tables do not agree on ifIndex '
            f'(missing={cross_validation["missing_ifindices"]}, '
            f'unexpected={cross_validation["unexpected_ifindices"]}); '
            'retaining the previous interface snapshot'
        )

    missing_names = set(admin_by_index) - set(interface_names)
    if missing_names:
        descr_rows = await _walk_complete(IF_DESCR)
        for suffix, raw_name in descr_rows:
            if str(suffix) in missing_names:
                name = _snmp_text_value(raw_name)
                if name:
                    interface_names[str(suffix)] = name
    if set(admin_by_index) - set(interface_names):
        raise RuntimeError('IF-MIB names did not cover the complete status table')

    missing_status = set(interface_names) - set(admin_by_index)
    if missing_status:
        raise RuntimeError('IF-MIB status tables did not cover the complete interface index')

    optional_results = await asyncio.gather(
        _walk_complete(IF_HIGH_SPEED),
        _walk_complete(IF_SPEED),
        _walk_complete(IF_ALIAS),
        _walk_complete(IF_PHYS_ADDRESS),
        _walk_complete(IF_MTU),
        return_exceptions=True,
    )
    high_speed_rows, speed_rows, alias_rows, phys_address_rows, mtu_rows = [
        result if isinstance(result, list) else [] for result in optional_results
    ]
    high_speed_by_index = dict(high_speed_rows)
    speed_by_index = dict(speed_rows)
    alias_by_index = dict(alias_rows)
    phys_address_by_index = dict(phys_address_rows)
    mtu_by_index = dict(mtu_rows)
    interface_index_set = {int(index) for index in interface_names}
    alias_table_available = (
        isinstance(optional_results[2], list)
        and interface_index_set <= {int(index) for index in alias_by_index if str(index).isdigit()}
    )
    phys_address_complete = (
        isinstance(optional_results[3], list)
        and interface_index_set <= {int(index) for index in phys_address_by_index if str(index).isdigit()}
    )
    mtu_complete = (
        isinstance(optional_results[4], list)
        and interface_index_set <= {int(index) for index in mtu_by_index if str(index).isdigit()}
    )

    interfaces: list[dict[str, Any]] = []
    for if_index, name in interface_names.items():
        high_speed = _snmp_integer_value(high_speed_by_index.get(if_index))
        speed_bps = _snmp_integer_value(speed_by_index.get(if_index))
        if high_speed is not None and high_speed > 0:
            speed_mbps = float(high_speed)
        elif speed_bps is not None and speed_bps > 0:
            speed_mbps = float(speed_bps) / 1_000_000
        elif high_speed is not None:
            speed_mbps = float(high_speed)
        elif speed_bps is not None:
            speed_mbps = float(speed_bps) / 1_000_000
        else:
            speed_mbps = None
        raw_phys_address = phys_address_by_index.get(if_index)
        if isinstance(raw_phys_address, memoryview):
            raw_phys_address = raw_phys_address.tobytes()
        elif isinstance(raw_phys_address, bytearray):
            raw_phys_address = bytes(raw_phys_address)
        if isinstance(raw_phys_address, bytes):
            mac_address = ':'.join(f'{octet:02x}' for octet in raw_phys_address) if raw_phys_address else ''
        else:
            mac_address = _snmp_text_value(raw_phys_address)
        interfaces.append({
            'name': name,
            'if_index': int(if_index),
            'status': _interface_status_from_if_mib(oper_by_index[if_index]),
            'oper_status_code': _interface_status_code_from_if_mib(oper_by_index[if_index]),
            'oper_status_quality': _interface_status_quality_from_if_mib(oper_by_index[if_index]),
            'admin_status': _interface_admin_status_from_if_mib(admin_by_index[if_index]),
            'admin_status_code': _interface_status_code_from_if_mib(admin_by_index[if_index]),
            'admin_status_quality': _interface_status_quality_from_if_mib(
                admin_by_index[if_index], admin=True,
            ),
            'speed_mbps': speed_mbps,
            'speed_quality': 'observed' if high_speed is not None or speed_bps is not None else 'not_collected',
            'description': _snmp_text_value(alias_by_index.get(if_index)),
            'description_available': alias_table_available,
            'mac_address': mac_address,
            'mac_address_available': phys_address_complete,
            'mtu': _snmp_integer_value(mtu_by_index.get(if_index)),
            'mtu_available': mtu_complete,
        })
    return interfaces

def _parse_ip_mib_address_index(suffix: Any) -> tuple[int, str]:
    """Decode the RFC 4001 InetAddressType/length/octet table index."""
    import ipaddress

    try:
        parts = [int(part) for part in str(suffix).strip('.').split('.')]
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError('IP-MIB address table has a non-numeric index') from exc
    if len(parts) < 3:
        raise RuntimeError('IP-MIB address table index is incomplete')
    address_type, address_length = parts[:2]
    octets = parts[2:]
    if address_length != len(octets) or any(octet < 0 or octet > 255 for octet in octets):
        raise RuntimeError('IP-MIB address table index has an invalid InetAddress length')
    if address_type == 1 and address_length == 4:
        return address_type, str(ipaddress.IPv4Address(bytes(octets)))
    if address_type == 2 and address_length == 16:
        return address_type, str(ipaddress.IPv6Address(bytes(octets)))
    # The interface/IPAM schema has no IPv6 zone identifier.  Reject zoned
    # and non-IP InetAddress forms so they take the targeted CLI fallback
    # instead of being silently flattened or written under an ambiguous IP.
    raise RuntimeError('IP-MIB address uses an address form unsupported by the interface inventory')


def _ip_mib_prefix_length(
    raw_pointer: Any,
    if_index: int,
    address_type: int,
    address: str,
) -> int | None:
    """Resolve ipAddressPrefix's RowPointer to its indexed prefix length."""
    import ipaddress

    pointer = _snmp_text_value(raw_pointer).strip().strip('.')
    if pointer in {'', '0.0', '0.0.0.0'}:
        return None
    try:
        parts = [int(part) for part in pointer.split('.')]
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError('IP-MIB address has an invalid prefix RowPointer') from exc
    root = [int(part) for part in IP_ADDRESS_PREFIX_ENTRY.split('.')]
    if parts[:len(root)] != root:
        raise RuntimeError('IP-MIB address prefix pointer does not reference ipAddressPrefixTable')
    suffix = parts[len(root):]
    if len(suffix) < 7:
        raise RuntimeError('IP-MIB address prefix pointer has an incomplete row index')
    prefix_if_index, prefix_type, prefix_octet_count = suffix[:3]
    prefix_octets = suffix[3:-1]
    prefix_length = suffix[-1]
    expected_octet_count = 4 if address_type == 1 else 16
    if (
        prefix_if_index != if_index
        or prefix_type != address_type
        or prefix_octet_count != expected_octet_count
        or len(prefix_octets) != expected_octet_count
        or any(octet < 0 or octet > 255 for octet in prefix_octets)
        or not 0 <= prefix_length <= expected_octet_count * 8
    ):
        raise RuntimeError('IP-MIB address prefix pointer does not match its interface/address family')
    prefix_address = ipaddress.ip_address(bytes(prefix_octets))
    network = ipaddress.ip_network(f'{prefix_address}/{prefix_length}', strict=False)
    if ipaddress.ip_address(address) not in network:
        raise RuntimeError('IP-MIB address is outside the prefix referenced by its row')
    return prefix_length


IP_ADDR_ENT_ADDR = '1.3.6.1.2.1.4.20.1.1'
IP_ADDR_ENT_IF_INDEX = '1.3.6.1.2.1.4.20.1.2'
IP_ADDR_ENT_NETMASK = '1.3.6.1.2.1.4.20.1.3'
VRRP_OPER_STATE = '1.3.6.1.2.1.68.1.3.1.3'
VRRP_ASSO_IP_ROW_STATUS = '1.3.6.1.2.1.68.1.4.1.2'
CISCO_HSRP_GRP_VIRTUAL_IP = '1.3.6.1.4.1.9.9.106.1.2.1.1.11'
CISCO_HSRP_GRP_STANDBY_STATE = '1.3.6.1.4.1.9.9.106.1.2.1.1.15'
DOT3_STATS_DUPLEX_STATUS = '1.3.6.1.2.1.10.7.2.1.19'


async def collect_legacy_ip_addr_table(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    interface_names_by_index: Mapping[int, str] | None = None,
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Collect RFC 1213 ipAddrTable (.1.3.6.1.2.1.4.20) for legacy devices & mask backfill."""
    import ipaddress

    columns = await _snmp_walk_columns_complete(
        ip,
        community_or_profile,
        {
            'if_index': IP_ADDR_ENT_IF_INDEX,
            'netmask': IP_ADDR_ENT_NETMASK,
        },
        port,
        version=version,
        timeout=timeout,
    )
    names_by_index = {int(idx): str(name) for idx, name in (interface_names_by_index or {}).items()}
    required = {
        idx
        for suffix in columns['if_index']
        for idx in [_snmp_integer_value(columns['if_index'][suffix])]
        if idx is not None and idx > 0
    }
    missing = required - set(names_by_index)
    if missing:
        names_by_index.update(await _snmp_map_if_indexes(
            ip, community_or_profile, missing, port, version=version, timeout=timeout,
        ))
    records: list[dict[str, Any]] = []
    for suffix in sorted(columns['if_index']):
        try:
            addr = str(ipaddress.IPv4Address(suffix))
        except ValueError:
            continue
        if_index = _snmp_integer_value(columns['if_index'][suffix])
        if if_index is None or if_index <= 0 or if_index not in names_by_index:
            continue
        raw_mask = str(columns['netmask'].get(suffix) or '').strip()
        prefix_length: int | None = None
        if raw_mask:
            try:
                prefix_length = ipaddress.IPv4Network(f'0.0.0.0/{raw_mask}').prefixlen
            except ValueError:
                prefix_length = None
        records.append({
            'if_index': if_index,
            'interface': names_by_index[if_index],
            'ip_address': addr,
            'ip_version': 1,
            'prefix_length': prefix_length,
            'address_status': 'preferred',
            'address_type': 1,
            'source_mib': 'ipAddrTable',
        })
    return records


async def collect_snmp_fhrp_vips(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    interface_names_by_index: Mapping[int, str] | None = None,
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Collect VRRP-MIB (.68.1.4) and CISCO-HSRP-MIB (.9.9.106) virtual gateway IPs."""
    import ipaddress

    names_by_index = {int(idx): str(name) for idx, name in (interface_names_by_index or {}).items()}
    vips: list[dict[str, Any]] = []
    vrrp_state_map = {1: 'initialize', 2: 'backup', 3: 'master'}
    hsrp_state_map = {1: 'initial', 2: 'learn', 3: 'listen', 4: 'speak', 5: 'standby', 6: 'active'}

    try:
        state_rows = await _snmp_bulk_walk_complete(ip, community_or_profile, VRRP_OPER_STATE, port, timeout=timeout, version=version)
        vip_rows = await _snmp_bulk_walk_complete(ip, community_or_profile, VRRP_ASSO_IP_ROW_STATUS, port, timeout=timeout, version=version)
        states_by_if_vrid: dict[tuple[int, int], str] = {}
        for oid, val in state_rows:
            suffix = oid[len(VRRP_OPER_STATE) + 1:].split('.')
            if len(suffix) >= 2 and suffix[0].isdigit() and suffix[1].isdigit():
                st_code = _snmp_integer_value(val)
                states_by_if_vrid[(int(suffix[0]), int(suffix[1]))] = vrrp_state_map.get(st_code or 0, 'unknown')
        for oid, _val in vip_rows:
            suffix = oid[len(VRRP_ASSO_IP_ROW_STATUS) + 1:].split('.')
            if len(suffix) == 6 and all(p.isdigit() for p in suffix):
                if_index, vrid = int(suffix[0]), int(suffix[1])
                vip_ip = '.'.join(suffix[2:6])
                try:
                    norm_ip = str(ipaddress.IPv4Address(vip_ip))
                except ValueError:
                    continue
                vips.append({
                    'protocol': 'vrrp',
                    'group_id': vrid,
                    'if_index': if_index,
                    'interface_name': names_by_index.get(if_index, f'ifIndex-{if_index}'),
                    'virtual_ip': norm_ip,
                    'state': states_by_if_vrid.get((if_index, vrid), 'unknown'),
                    'source_mib': 'VRRP-MIB',
                })
    except Exception:
        pass

    try:
        hsrp_vip_rows = await _snmp_bulk_walk_complete(ip, community_or_profile, CISCO_HSRP_GRP_VIRTUAL_IP, port, timeout=timeout, version=version)
        hsrp_st_rows = await _snmp_bulk_walk_complete(ip, community_or_profile, CISCO_HSRP_GRP_STANDBY_STATE, port, timeout=timeout, version=version)
        hsrp_states: dict[tuple[int, int], str] = {}
        for oid, val in hsrp_st_rows:
            suffix = oid[len(CISCO_HSRP_GRP_STANDBY_STATE) + 1:].split('.')
            if len(suffix) >= 2 and suffix[0].isdigit() and suffix[1].isdigit():
                st_code = _snmp_integer_value(val)
                hsrp_states[(int(suffix[0]), int(suffix[1]))] = hsrp_state_map.get(st_code or 0, 'unknown')
        for oid, val in hsrp_vip_rows:
            suffix = oid[len(CISCO_HSRP_GRP_VIRTUAL_IP) + 1:].split('.')
            if len(suffix) >= 2 and suffix[0].isdigit() and suffix[1].isdigit():
                if_index, grp = int(suffix[0]), int(suffix[1])
                try:
                    norm_ip = str(ipaddress.IPv4Address(str(val).strip()))
                except ValueError:
                    continue
                vips.append({
                    'protocol': 'hsrp',
                    'group_id': grp,
                    'if_index': if_index,
                    'interface_name': names_by_index.get(if_index, f'ifIndex-{if_index}'),
                    'virtual_ip': norm_ip,
                    'state': hsrp_states.get((if_index, grp), 'unknown'),
                    'source_mib': 'CISCO-HSRP-MIB',
                })
    except Exception:
        pass
    return vips


async def collect_interface_ip_addresses(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    interface_names_by_index: Mapping[int, str] | None = None,
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Collect IP-MIB (.4.34) with RFC 1213 ipAddrTable (.4.20) fallback & mask backfill."""
    records: list[dict[str, Any]] = []
    names_by_index = {int(index): str(name) for index, name in (interface_names_by_index or {}).items()}
    try:
        columns = await _snmp_walk_columns_complete(
            ip,
            community_or_profile,
            {
                'if_index': IP_ADDRESS_IF_INDEX,
                'address_type': IP_ADDRESS_TYPE,
                'prefix': IP_ADDRESS_PREFIX,
                'status': IP_ADDRESS_STATUS,
            },
            port,
            version=version,
            timeout=timeout,
        )
        status_names = {1: 'preferred', 2: 'deprecated', 3: 'invalid', 4: 'inaccessible', 5: 'unknown', 6: 'tentative', 7: 'duplicate'}
        required_if_indexes = {
            parsed_if_index
            for suffix in columns['if_index']
            for parsed_if_index in [_snmp_integer_value(columns['if_index'][suffix])]
            if parsed_if_index is not None and parsed_if_index > 0
        }
        missing_if_indexes = required_if_indexes - set(names_by_index)
        if missing_if_indexes:
            names_by_index.update(await _snmp_map_if_indexes(
                ip, community_or_profile, missing_if_indexes, port,
                version=version, timeout=timeout,
            ))

        for suffix in sorted(columns['if_index']):
            address_type, address = _parse_ip_mib_address_index(suffix)
            if_index = _snmp_integer_value(columns['if_index'][suffix])
            mib_address_type = _snmp_integer_value(columns['address_type'][suffix])
            status = _snmp_integer_value(columns['status'][suffix])
            if if_index is None or if_index <= 0 or mib_address_type not in {1, 2, 3}:
                raise RuntimeError('IP-MIB address row has an invalid interface or address type')
            if if_index not in names_by_index:
                raise RuntimeError('IP-MIB address row references an ifIndex absent from IF-MIB')
            if status not in status_names:
                raise RuntimeError('IP-MIB address row has an unknown address status')
            if status not in {1, 2, 5}:
                continue
            records.append({
                'if_index': if_index,
                'interface': names_by_index[if_index],
                'ip_address': address,
                'ip_version': address_type,
                'prefix_length': _ip_mib_prefix_length(
                    columns['prefix'][suffix], if_index, address_type, address,
                ),
                'address_status': status_names[status],
                'address_type': mib_address_type,
            })
    except Exception:
        records = []

    # Fallback / mask backfill via RFC 1213 ipAddrTable (.4.20) when .4.34 is
    # unsupported or returns zeroDotZero (0.0) prefix pointers on IPv4 rows.
    # Note: RFC 4001 InetAddressType encodes IPv4 as 1 (some callers also use 4).
    needs_legacy_fallback = (
        not records
        or any(item.get('ip_version') in (1, 4) and item.get('prefix_length') is None for item in records)
    )
    if needs_legacy_fallback:
        try:
            legacy_records = await collect_legacy_ip_addr_table(
                ip, community_or_profile, names_by_index, port, version=version, timeout=timeout,
            )
            if not records:
                records = legacy_records
            else:
                legacy_mask_by_ip = {
                    item['ip_address']: item['prefix_length']
                    for item in legacy_records
                    if item.get('prefix_length') is not None
                }
                for item in records:
                    if item.get('ip_version') in (1, 4) and item.get('prefix_length') is None:
                        if item['ip_address'] in legacy_mask_by_ip:
                            item['prefix_length'] = legacy_mask_by_ip[item['ip_address']]
        except Exception:
            pass

    if not records:
        raise RuntimeError('IP-MIB address table returned no usable IPv4/IPv6 assignments')
    records.sort(key=lambda item: (
        item['interface'].casefold(), item['ip_version'], item['ip_address'],
    ))
    return records


def _snmp_port_list(value: Any) -> set[int]:
    if isinstance(value, memoryview):
        value = value.tobytes()
    elif isinstance(value, bytearray):
        value = bytes(value)
    if isinstance(value, bytes):
        octets = value
    elif not _snmp_text_value(value):
        octets = b''
    else:
        octets = _snmp_octets_value(value, 'Q-BRIDGE port list')
    ports: set[int] = set()
    for byte_index, octet in enumerate(octets):
        for bit_index in range(8):
            if octet & (1 << (7 - bit_index)):
                ports.add(byte_index * 8 + bit_index + 1)
    return ports


async def collect_qbridge_interface_vlan_data(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    interface_names_by_index: Mapping[int, str] | None = None,
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> dict[str, list[dict[str, Any]]]:
    """Collect complete Q-BRIDGE VLAN memberships, PVIDs, and port mappings.

    Egress/untagged PortLists are mapped through dot1dBasePortIfIndex, then
    joined to IF-MIB names. PVID is preserved as raw evidence; callers must
    combine it with complete membership before inferring access/trunk mode.
    """
    egress_rows, untagged_rows, pvid_rows, bridge_if_rows = await asyncio.gather(
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_VLAN_CURRENT_EGRESS_PORTS, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_VLAN_CURRENT_UNTAGGED_PORTS, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_PORT_PVID, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1D_BASE_PORT_IF_INDEX, port,
            timeout=timeout, version=version,
        ),
    )
    if not egress_rows or not untagged_rows or not pvid_rows or not bridge_if_rows:
        raise RuntimeError('Q-BRIDGE VLAN membership or port mapping table returned no rows')

    def _indexed_values(rows: list[tuple[str, Any]], label: str) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for suffix, value in rows:
            normalized = str(suffix).strip('.')
            if not normalized or normalized in values:
                raise RuntimeError(f'Q-BRIDGE {label} table has an invalid or duplicate row index')
            values[normalized] = value
        return values

    egress_by_suffix = _indexed_values(egress_rows, 'egress-port')
    untagged_by_suffix = _indexed_values(untagged_rows, 'untagged-port')
    if set(egress_by_suffix) != set(untagged_by_suffix):
        raise RuntimeError('Q-BRIDGE egress and untagged VLAN tables do not match')

    bridge_port_to_if_index: dict[int, int] = {}
    if_index_to_bridge_port: dict[int, int] = {}
    for suffix, raw_if_index in bridge_if_rows:
        try:
            bridge_port = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('Q-BRIDGE bridge-port mapping has an invalid port index') from exc
        if_index = _snmp_integer_value(raw_if_index)
        if bridge_port <= 0 or if_index is None or if_index <= 0:
            raise RuntimeError('Q-BRIDGE bridge-port mapping has an invalid ifIndex')
        if bridge_port in bridge_port_to_if_index or if_index in if_index_to_bridge_port:
            raise RuntimeError('Q-BRIDGE bridge-port mapping is not one-to-one')
        bridge_port_to_if_index[bridge_port] = if_index
        if_index_to_bridge_port[if_index] = bridge_port

    pvid_by_bridge_port: dict[int, int] = {}
    for suffix, raw_pvid in pvid_rows:
        try:
            bridge_port = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('Q-BRIDGE PVID table has an invalid bridge-port index') from exc
        pvid = _snmp_integer_value(raw_pvid)
        if bridge_port <= 0 or pvid is None or not 1 <= pvid <= 4094:
            raise RuntimeError('Q-BRIDGE PVID table has an invalid port or VLAN identifier')
        if bridge_port in pvid_by_bridge_port:
            raise RuntimeError('Q-BRIDGE PVID table contains a duplicate bridge port')
        pvid_by_bridge_port[bridge_port] = pvid
    if set(pvid_by_bridge_port) - set(bridge_port_to_if_index):
        raise RuntimeError('Q-BRIDGE PVID references an unmapped bridge port')

    required_if_indexes = set(bridge_port_to_if_index.values())
    names_by_index = dict(interface_names_by_index or {})
    missing_if_indexes = required_if_indexes - set(names_by_index)
    if missing_if_indexes:
        resolved_names = await _snmp_map_if_indexes(
            ip, community_or_profile, missing_if_indexes, port,
            version=version, timeout=timeout,
        )
        names_by_index.update(resolved_names)
    if required_if_indexes - set(names_by_index):
        raise RuntimeError('Q-BRIDGE bridge ports did not map to complete IF-MIB names')

    vlan_members: dict[int, dict[str, set[int]]] = {}
    for suffix, raw_egress in egress_by_suffix.items():
        parts = suffix.split('.')
        if len(parts) != 2:
            raise RuntimeError('Q-BRIDGE current VLAN index must contain TimeMark and VLAN ID')
        try:
            time_mark, vlan_id = (int(part) for part in parts)
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('Q-BRIDGE current VLAN index contains non-numeric values') from exc
        if time_mark < 0 or not 1 <= vlan_id <= 4094 or vlan_id in vlan_members:
            raise RuntimeError('Q-BRIDGE current VLAN index is invalid or duplicated')
        egress_ports = _snmp_port_list(raw_egress)
        untagged_ports = _snmp_port_list(untagged_by_suffix[suffix])
        if not untagged_ports <= egress_ports:
            raise RuntimeError('Q-BRIDGE untagged membership is not a subset of VLAN egress membership')
        if (egress_ports | untagged_ports) - set(bridge_port_to_if_index):
            raise RuntimeError('Q-BRIDGE VLAN PortList references an unmapped bridge port')
        vlan_members[vlan_id] = {
            'egress': egress_ports,
            'untagged': untagged_ports,
        }

    if not vlan_members:
        raise RuntimeError('Q-BRIDGE current VLAN table returned no VLANs')

    try:
        name_rows = await _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_VLAN_STATIC_NAME, port,
            timeout=timeout, version=version,
        )
    except Exception:
        # VLAN names are descriptive. Complete membership/PVID facts remain
        # usable when a device omits the optional static-name table.
        name_rows = []
    names_by_vlan: dict[int, str] = {}
    for suffix, raw_name in name_rows:
        try:
            vlan_id = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError):
            continue
        name = _snmp_text_value(raw_name)
        if 1 <= vlan_id <= 4094 and name:
            names_by_vlan[vlan_id] = name

    tagged_by_if_index: dict[int, set[int]] = {}
    untagged_by_if_index: dict[int, set[int]] = {}
    vlan_records: list[dict[str, Any]] = []
    for vlan_id, membership in sorted(vlan_members.items()):
        tagged_if_indexes = sorted(
            bridge_port_to_if_index[bridge_port]
            for bridge_port in membership['egress'] - membership['untagged']
        )
        untagged_if_indexes = sorted(
            bridge_port_to_if_index[bridge_port]
            for bridge_port in membership['untagged']
        )
        for if_index in tagged_if_indexes:
            tagged_by_if_index.setdefault(if_index, set()).add(vlan_id)
        for if_index in untagged_if_indexes:
            untagged_by_if_index.setdefault(if_index, set()).add(vlan_id)
        vlan_records.append({
            'vlan_id': vlan_id,
            'vlan_name': names_by_vlan.get(vlan_id) or f'VLAN {vlan_id}',
            'tagged_if_indexes': tagged_if_indexes,
            'untagged_if_indexes': untagged_if_indexes,
            'tagged_interfaces': [str(names_by_index[index]) for index in tagged_if_indexes],
            'untagged_interfaces': [str(names_by_index[index]) for index in untagged_if_indexes],
        })

    interface_records: list[dict[str, Any]] = []
    for bridge_port, if_index in sorted(bridge_port_to_if_index.items()):
        # Routed/non-VLAN ports can legitimately exist in BRIDGE-MIB without
        # a Q-BRIDGE PVID. Their mode is unknown; retain other proven ports.
        if bridge_port not in pvid_by_bridge_port:
            continue
        interface_records.append({
            'bridge_port': bridge_port,
            'if_index': if_index,
            'interface': str(names_by_index[if_index]),
            'pvid': pvid_by_bridge_port[bridge_port],
            'tagged_vlans': sorted(tagged_by_if_index.get(if_index, set())),
            'untagged_vlans': sorted(untagged_by_if_index.get(if_index, set())),
        })
    return {'vlans': vlan_records, 'interfaces': interface_records}


def _decode_ip_net_to_physical_index(suffix: Any) -> dict[str, Any]:
    """Decode the RFC 4293 index, including the length-prefixed InetAddress.

    InetAddressIPv6z has twenty octets: the 16-byte address followed by its
    four-byte zone index.  Keeping the table's ifIndex and zone in the result
    lets callers preserve link-local rows on their original interface.
    """
    import ipaddress

    parts = str(suffix or '').strip('.').split('.')
    if len(parts) < 3 or any(not part.isdigit() for part in parts):
        raise RuntimeError('IP-MIB ipNetToPhysical row has a malformed InetAddress index')
    values = [int(part) for part in parts]
    if_index, address_type, address_length = values[:3]
    encoded_address = values[3:]
    if if_index <= 0 or any(value < 0 or value > 255 for value in encoded_address):
        raise RuntimeError('IP-MIB ipNetToPhysical row has an invalid ifIndex or address octet')
    if len(encoded_address) != address_length:
        raise RuntimeError('IP-MIB ipNetToPhysical InetAddress index length is inconsistent')

    zone_index: int | None = None
    if address_type == 0:
        if address_length != 0:
            raise RuntimeError('IP-MIB unknown InetAddress index must be empty')
        address = ''
    elif address_type == 1:
        if address_length != 4:
            raise RuntimeError('IP-MIB IPv4 InetAddress index has an invalid size')
        address = str(ipaddress.IPv4Address(bytes(encoded_address)))
    elif address_type == 2:
        if address_length != 16:
            raise RuntimeError('IP-MIB IPv6 InetAddress index has an invalid size')
        address = str(ipaddress.IPv6Address(bytes(encoded_address)))
    elif address_type == 3:
        if address_length != 8:
            raise RuntimeError('IP-MIB IPv4z InetAddress index has an invalid size')
        address = str(ipaddress.IPv4Address(bytes(encoded_address[:4])))
        zone_index = int.from_bytes(bytes(encoded_address[4:]), 'big')
    elif address_type == 4:
        if address_length != 20:
            raise RuntimeError('IP-MIB IPv6z InetAddress index has an invalid size')
        address = str(ipaddress.IPv6Address(bytes(encoded_address[:16])))
        zone_index = int.from_bytes(bytes(encoded_address[16:]), 'big')
    elif address_type == 16:
        if not 1 <= address_length <= 255:
            raise RuntimeError('IP-MIB DNS InetAddress index has an invalid size')
        try:
            address = bytes(encoded_address).decode('ascii')
        except UnicodeDecodeError as exc:
            raise RuntimeError('IP-MIB DNS InetAddress index is not ASCII') from exc
    else:
        raise RuntimeError('IP-MIB ipNetToPhysical row has an unsupported InetAddressType')

    return {
        'if_index': if_index,
        'inet_address_type': address_type,
        'ip_address': address,
        'zone_index': zone_index,
    }


def _ip_net_to_physical_mac(value: Any) -> str:
    if isinstance(value, memoryview):
        value = value.tobytes()
    elif isinstance(value, bytearray):
        value = bytes(value)
    if isinstance(value, bytes):
        octets = value
        if len(octets) not in {6, 8}:
            raise RuntimeError('IP-MIB ipNetToPhysical physical address has an invalid size')
        return ':'.join(f'{octet:02x}' for octet in octets)

    raw = _snmp_text_value(value).lower()
    compact = re.sub(r'[^0-9a-f]', '', raw)
    if len(compact) not in {12, 16} or len(compact) != len(raw.replace(':', '').replace('-', '').replace('.', '')):
        raise RuntimeError('IP-MIB ipNetToPhysical physical address is malformed')
    return ':'.join(compact[index:index + 2] for index in range(0, len(compact), 2))


async def collect_ipv6_neighbor_table(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Collect a complete IPv6 neighbor snapshot from IP-MIB's shared table.

    The three readable columns are walked in full and joined by their exact
    RFC 4293 instance suffix. Any walk or row-set disagreement makes the
    snapshot incomplete, so callers can preserve the last successful rows.
    """
    phys_rows, type_rows, state_rows = await asyncio.gather(
        _snmp_bulk_walk_complete(
            ip, community_or_profile, IP_NET_TO_PHYSICAL_PHYS_ADDRESS, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, IP_NET_TO_PHYSICAL_TYPE, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, IP_NET_TO_PHYSICAL_STATE, port,
            timeout=timeout, version=version,
        ),
    )
    if not phys_rows and not type_rows and not state_rows:
        raise RuntimeError(
            'IP-MIB ipNetToPhysical empty walk; table capability is unverified'
        )
    if not phys_rows or not type_rows or not state_rows:
        raise RuntimeError('IP-MIB ipNetToPhysical primary columns have incomplete coverage')

    def _column_by_suffix(rows: list[tuple[str, Any]], label: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for suffix, value in rows:
            normalized_suffix = str(suffix).strip('.')
            if not normalized_suffix or normalized_suffix in result:
                raise RuntimeError(f'IP-MIB ipNetToPhysical {label} column has duplicate row keys')
            result[normalized_suffix] = value
        return result

    phys_by_suffix = _column_by_suffix(phys_rows, 'physical-address')
    raw_type_by_suffix = _column_by_suffix(type_rows, 'type')
    raw_state_by_suffix = _column_by_suffix(state_rows, 'state')
    row_keys = set(phys_by_suffix)
    if row_keys != set(raw_type_by_suffix) or row_keys != set(raw_state_by_suffix):
        raise RuntimeError('IP-MIB ipNetToPhysical columns do not cover the same row keys')

    decoded_by_suffix = {
        suffix: _decode_ip_net_to_physical_index(suffix)
        for suffix in row_keys
    }
    ipv6_rows = {
        suffix: decoded
        for suffix, decoded in decoded_by_suffix.items()
        if decoded['inet_address_type'] in {2, 4}
    }
    if not ipv6_rows:
        return []

    type_labels = {1: 'other', 2: 'invalid', 3: 'dynamic', 4: 'static', 5: 'local'}
    state_labels = {
        1: 'reachable', 2: 'stale', 3: 'delay', 4: 'probe',
        5: 'invalid', 6: 'unknown', 7: 'incomplete',
    }
    usable_ipv6_rows: dict[str, dict[str, Any]] = {}
    type_by_suffix: dict[str, int] = {}
    state_by_suffix: dict[str, int] = {}
    for suffix, decoded in ipv6_rows.items():
        entry_type = _snmp_integer_value(raw_type_by_suffix[suffix])
        state = _snmp_integer_value(raw_state_by_suffix[suffix])
        if entry_type not in type_labels or state not in state_labels:
            raise RuntimeError('IP-MIB ipNetToPhysical row has an invalid type or state value')
        type_by_suffix[suffix] = entry_type
        state_by_suffix[suffix] = state
        # Device-local addresses are not remote endpoint candidates; invalid
        # and unresolved rows do not carry a usable neighbor mapping.
        if entry_type in {2, 5} or state in {5, 7}:
            continue
        usable_ipv6_rows[suffix] = decoded
    if not usable_ipv6_rows:
        return []

    if_name_rows: list[tuple[str, Any]] = []
    try:
        if_name_rows = await _snmp_bulk_walk_complete(
            ip, community_or_profile, IF_NAME, port, timeout=timeout, version=version,
        )
    except Exception:
        # Some agents expose only the older IF-MIB ifDescr object.
        if_name_rows = []
    interface_by_index = {
        int(suffix): _snmp_text_value(raw_name)
        for suffix, raw_name in if_name_rows
        if str(suffix).isdigit() and _snmp_text_value(raw_name)
    }
    needed_indexes = {row['if_index'] for row in usable_ipv6_rows.values()}
    if needed_indexes - set(interface_by_index):
        try:
            descr_rows = await _snmp_bulk_walk_complete(
                ip, community_or_profile, IF_DESCR, port, timeout=timeout, version=version,
            )
        except Exception as exc:
            raise RuntimeError('IF-MIB could not map every ipNetToPhysical ifIndex') from exc
        for suffix, raw_name in descr_rows:
            if str(suffix).isdigit() and _snmp_text_value(raw_name):
                interface_by_index.setdefault(int(suffix), _snmp_text_value(raw_name))
    if needed_indexes - set(interface_by_index):
        raise RuntimeError('IF-MIB did not map every IPv6 neighbor row to an interface')

    entries: list[dict[str, Any]] = []
    identities: set[tuple[int, str]] = set()
    for suffix, decoded in usable_ipv6_rows.items():
        entry_type = type_by_suffix[suffix]
        state = state_by_suffix[suffix]
        address = decoded['ip_address']
        if not address:
            raise RuntimeError('IP-MIB IPv6 neighbor row has no address')
        key = (decoded['if_index'], address)
        if key in identities:
            raise RuntimeError('IP-MIB ipNetToPhysical contains duplicate IPv6 interface/address rows')
        identities.add(key)
        interface_name = interface_by_index[decoded['if_index']]
        entries.append({
            'ip_address': address,
            'mac_address': _ip_net_to_physical_mac(phys_by_suffix[suffix]),
            'interface': interface_name,
            'if_index': decoded['if_index'],
            'inet_address_type': decoded['inet_address_type'],
            'zone_index': decoded['zone_index'],
            'type': type_labels[entry_type],
            'state': state_labels[state],
        })
    return sorted(entries, key=lambda item: (
        item['interface'].casefold(), item['ip_address'], item['mac_address'],
    ))


async def collect_arp_table(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Collect a complete IPv4 IP-MIB ARP table and map ifIndex to IF-MIB names."""
    physical_oid = IP_NET_TO_PHYSICAL_PHYS_ADDRESS
    type_oid = IP_NET_TO_PHYSICAL_TYPE
    state_oid = IP_NET_TO_PHYSICAL_STATE
    rfc4293_oids = (physical_oid, type_oid, state_oid)
    rfc4293_results = await asyncio.gather(*(
        _snmp_bulk_walk(
            ip, community, oid, port,
            timeout=timeout, version=version,
        )
        for oid in rfc4293_oids
    ))
    rfc4293_by_oid = {
        oid: _as_snmp_walk_result(rows, oid)
        for oid, rows in zip(rfc4293_oids, rfc4293_results)
    }

    # A legacy-table retry is safe only when every required RFC 4293 column
    # independently reports an explicit unsupported-object response. Empty,
    # partial, denied, invalid-response, and transport failures are ambiguous.
    rfc4293_explicitly_unsupported = all(
        result.status == 'unsupported' and not result
        for result in rfc4293_by_oid.values()
    )
    rfc4293_complete_empty = all(
        result.complete and result.status == 'complete_empty' and len(result) == 0
        for result in rfc4293_by_oid.values()
    )
    if not (rfc4293_explicitly_unsupported or rfc4293_complete_empty):
        for oid, result in rfc4293_by_oid.items():
            if not result.complete or result.status not in {'success', 'complete_empty'}:
                raise RuntimeError(
                    f'IP-MIB ipNetToPhysical {oid} walk is incomplete ({result.status})'
                )

        physical_rows = rfc4293_by_oid[physical_oid]
        type_rows = rfc4293_by_oid[type_oid]
        state_rows = rfc4293_by_oid[state_oid]
        if not physical_rows and not type_rows and not state_rows:
            raise RuntimeError(
                'IP-MIB ipNetToPhysical empty walk; table capability is unverified'
            )

        def _column_by_suffix(rows: list[tuple[str, Any]], label: str) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for suffix, value in rows:
                normalized_suffix = str(suffix).strip('.')
                if not normalized_suffix or normalized_suffix in result:
                    raise RuntimeError(
                        f'IP-MIB ipNetToPhysical {label} column has duplicate row keys'
                    )
                result[normalized_suffix] = value
            return result

        physical_by_suffix = _column_by_suffix(physical_rows, 'physical-address')
        raw_type_by_suffix = _column_by_suffix(type_rows, 'type')
        raw_state_by_suffix = _column_by_suffix(state_rows, 'state')
        row_keys = set(physical_by_suffix)
        if row_keys != set(raw_type_by_suffix) or row_keys != set(raw_state_by_suffix):
            raise RuntimeError(
                'IP-MIB ipNetToPhysical columns do not cover the same row keys'
            )

        decoded_by_suffix = {
            suffix: _decode_ip_net_to_physical_index(suffix)
            for suffix in row_keys
        }
        ipv4_rows = {
            suffix: decoded
            for suffix, decoded in decoded_by_suffix.items()
            if decoded['inet_address_type'] in {1, 3}
        }
        type_labels = {1: 'other', 2: 'invalid', 3: 'dynamic', 4: 'static', 5: 'local'}
        state_labels = {
            1: 'reachable', 2: 'stale', 3: 'delay', 4: 'probe',
            5: 'invalid', 6: 'unknown', 7: 'incomplete',
        }
        type_by_suffix: dict[str, int] = {}
        usable_ipv4_rows: dict[str, dict[str, Any]] = {}
        for suffix, decoded in ipv4_rows.items():
            entry_type = _snmp_integer_value(raw_type_by_suffix[suffix])
            state = _snmp_integer_value(raw_state_by_suffix[suffix])
            if entry_type not in type_labels or state not in state_labels:
                raise RuntimeError(
                    'IP-MIB ipNetToPhysical row has an invalid type or state value'
                )
            type_by_suffix[suffix] = entry_type
            if entry_type in {2, 5} or state in {5, 7}:
                continue
            usable_ipv4_rows[suffix] = decoded

        if not usable_ipv4_rows:
            return []

        if_name_rows: list[tuple[str, Any]] = []
        try:
            if_name_rows = await _snmp_bulk_walk_complete(
                ip, community, IF_NAME, port, timeout=timeout, version=version,
            )
        except Exception:
            # Fall back to ifDescr for indexes that could not be named.
            if_name_rows = []
        interface_by_index = {
            int(suffix): _snmp_text_value(raw_name)
            for suffix, raw_name in if_name_rows
            if str(suffix).isdigit() and _snmp_text_value(raw_name)
        }
        needed_indexes = {row['if_index'] for row in usable_ipv4_rows.values()}
        if needed_indexes - set(interface_by_index):
            try:
                descr_rows = await _snmp_bulk_walk_complete(
                    ip, community, IF_DESCR, port, timeout=timeout, version=version,
                )
            except Exception as exc:
                raise RuntimeError(
                    'IF-MIB could not map every ipNetToPhysical ifIndex'
                ) from exc
            for suffix, raw_name in descr_rows:
                if str(suffix).isdigit() and _snmp_text_value(raw_name):
                    interface_by_index.setdefault(int(suffix), _snmp_text_value(raw_name))
        if needed_indexes - set(interface_by_index):
            raise RuntimeError(
                'IF-MIB did not map every IPv4 ipNetToPhysical row to an interface'
            )

        entries: list[dict[str, Any]] = []
        identities: set[tuple[int, str]] = set()
        for suffix, decoded in usable_ipv4_rows.items():
            address = decoded['ip_address']
            if not address:
                raise RuntimeError('IP-MIB IPv4 neighbor row has no address')
            key = (decoded['if_index'], address)
            if key in identities:
                raise RuntimeError(
                    'IP-MIB ipNetToPhysical contains duplicate IPv4 interface/address rows'
                )
            identities.add(key)
            entries.append({
                'ip_address': address,
                'mac_address': _ip_net_to_physical_mac(physical_by_suffix[suffix]),
                'interface': interface_by_index[decoded['if_index']],
                'if_index': decoded['if_index'],
                'type': type_labels[type_by_suffix[suffix]],
            })
        return sorted(entries, key=lambda item: (
            item['interface'].casefold(), item['ip_address'], item['mac_address'],
        ))

    # Keep the IPv4 ARP implementation for agents that explicitly reject the
    # RFC 4293 columns or return a complete empty table. The legacy walk still
    # has to provide complete, matching rows; if it is also empty or partial,
    # fail closed so an unverified empty snapshot cannot erase prior evidence.
    phys_rows, type_rows = await asyncio.gather(
        _snmp_bulk_walk_complete(
            ip, community, IP_NET_TO_MEDIA_PHYS_ADDRESS, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community, IP_NET_TO_MEDIA_TYPE, port,
            timeout=timeout, version=version,
        ),
    )
    if not phys_rows and not type_rows:
        # Exhausting both walks proves only that no rows were returned. It
        # does not prove that this agent implements or exposes the table, so
        # preserve the last successful projection until capability is known.
        raise RuntimeError(
            'IP-MIB ipNetToMedia empty walk; table capability is unverified'
        )
    if not phys_rows or not type_rows:
        raise RuntimeError('IP-MIB ARP physical-address/type tables have incomplete coverage')

    type_by_index: dict[str, int] = {}
    for suffix, raw_type in type_rows:
        parsed_type = _snmp_integer_value(raw_type)
        if parsed_type is not None:
            type_by_index[suffix] = parsed_type

    if_name_rows: list[tuple[str, Any]] = []
    try:
        if_name_rows = await _snmp_bulk_walk_complete(
            ip, community, IF_NAME, port, timeout=timeout, version=version,
        )
    except Exception:
        if_name_rows = []
    interface_by_index = {
        str(suffix): _snmp_text_value(raw_name)
        for suffix, raw_name in if_name_rows
        if str(suffix).isdigit() and _snmp_text_value(raw_name)
    }
    needed_if_indexes = {
        str(suffix).split('.', 1)[0]
        for suffix, _ in phys_rows
        if str(suffix).split('.', 1)[0].isdigit()
    }
    if needed_if_indexes - set(interface_by_index):
        try:
            if_descr_rows = await _snmp_bulk_walk_complete(
                ip, community, IF_DESCR, port, timeout=timeout, version=version,
            )
        except Exception:
            if_descr_rows = []
        for suffix, raw_name in if_descr_rows:
            if str(suffix).isdigit() and _snmp_text_value(raw_name):
                interface_by_index.setdefault(str(suffix), _snmp_text_value(raw_name))

    entries: list[dict[str, Any]] = []
    phys_suffixes = {suffix for suffix, _ in phys_rows}
    if phys_suffixes - set(type_by_index):
        raise RuntimeError('IP-MIB ARP type table did not cover the complete MAC table')

    for suffix, raw_mac in phys_rows:
        parts = str(suffix).split('.')
        if len(parts) != 5:
            raise RuntimeError('IP-MIB ARP row has an invalid IPv4 index')
        if_index, *address_octets = parts
        if not if_index.isdigit() or any(not octet.isdigit() for octet in address_octets):
            raise RuntimeError('IP-MIB ARP row has an invalid interface/address index')
        try:
            import ipaddress
            ip_address = str(ipaddress.IPv4Address(bytes(int(octet) for octet in address_octets)))
        except ValueError as exc:
            raise RuntimeError('IP-MIB ARP row has an invalid IPv4 address') from exc

        entry_type = type_by_index.get(str(suffix))
        # RFC 1213 defines invalid(2); omit invalidated entries but retain
        # valid static and dynamic mappings (and implementation-specific other).
        if entry_type == 2:
            continue

        if isinstance(raw_mac, memoryview):
            raw_mac = raw_mac.tobytes()
        elif isinstance(raw_mac, bytearray):
            raw_mac = bytes(raw_mac)
        if isinstance(raw_mac, bytes):
            mac = ':'.join(f'{octet:02x}' for octet in raw_mac)
        else:
            mac = _snmp_text_value(raw_mac)
        if not mac:
            raise RuntimeError('IP-MIB ARP row has no physical address')

        interface_name = interface_by_index.get(if_index, '')
        if not interface_name:
            raise RuntimeError('IF-MIB did not map an ARP row to an interface name')

        type_label = {3: 'dynamic', 4: 'static', 1: 'other'}.get(entry_type, str(entry_type))
        entries.append({
            'ip_address': ip_address,
            'mac_address': mac,
            'interface': interface_name,
            'if_index': int(if_index),
            'type': type_label,
        })
    if not entries:
        # The complete physical-address and type columns cover these rows;
        # invalid(2) explicitly marks them as no longer-current mappings.
        # This is an authoritative empty snapshot, unlike two empty walks.
        if phys_rows and all(type_by_index[suffix] == 2 for suffix, _ in phys_rows):
            return []
        raise RuntimeError('IP-MIB ARP table had no usable IPv4 mappings')
    return entries


async def collect_bridge_mac_table(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Collect a complete Q-BRIDGE-MIB unicast FDB and resolve its VLANs/ports.

    All walks use the bounded complete-walk helper.  Any missing table, malformed
    index, stale-but-invalid entry, or unresolved bridge/IF-MIB mapping makes
    this snapshot unsuitable for replacement and is reported to the caller as
    an exception so it can use its configured fallback.
    """
    fdb_port_rows, fdb_status_rows, vlan_fdb_rows, bridge_if_rows = await asyncio.gather(
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_TP_FDB_PORT, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_TP_FDB_STATUS, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1Q_VLAN_FDB_ID, port,
            timeout=timeout, version=version,
        ),
        _snmp_bulk_walk_complete(
            ip, community_or_profile, DOT1D_BASE_PORT_IF_INDEX, port,
            timeout=timeout, version=version,
        ),
    )
    # An empty FDB is a valid complete snapshot only when both independent
    # primary tables return rows establishing that both OIDs are exposed.
    # Empty walks alone are not capability evidence and cannot clear a saved
    # projection. The four walks above have already returned without error.
    if not fdb_port_rows and not fdb_status_rows:
        raise RuntimeError(
            'Q-BRIDGE-MIB FDB empty walk; table capability is unverified'
        )
    if not fdb_port_rows or not fdb_status_rows:
        raise RuntimeError('Q-BRIDGE-MIB FDB port/status tables do not both contain a complete snapshot')
    if not vlan_fdb_rows:
        raise RuntimeError('Q-BRIDGE-MIB VLAN-to-FDB table returned no rows')
    if not bridge_if_rows:
        raise RuntimeError('BRIDGE-MIB bridge-port map returned no rows')

    vlan_ids_by_fdb: dict[int, set[int]] = {}
    fdb_by_vlan: dict[int, int] = {}
    for suffix, raw_fdb_id in vlan_fdb_rows:
        parts = str(suffix).strip('.').split('.')
        if len(parts) != 2:
            raise RuntimeError('Q-BRIDGE-MIB VLAN-to-FDB row has an invalid index')
        try:
            time_mark, vlan_id = (int(part) for part in parts)
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('Q-BRIDGE-MIB VLAN-to-FDB row has a non-numeric index') from exc
        fdb_id = _snmp_integer_value(raw_fdb_id)
        if time_mark < 0 or vlan_id <= 0 or vlan_id == 4095 or fdb_id is None or fdb_id < 0:
            raise RuntimeError('Q-BRIDGE-MIB VLAN-to-FDB row has an invalid VLAN/FDB identifier')
        existing_fdb_id = fdb_by_vlan.get(vlan_id)
        if existing_fdb_id is not None and existing_fdb_id != fdb_id:
            raise RuntimeError('Q-BRIDGE-MIB VLAN maps to conflicting FDB identifiers')
        fdb_by_vlan[vlan_id] = fdb_id
        vlan_ids_by_fdb.setdefault(fdb_id, set()).add(vlan_id)

    bridge_port_to_if_index: dict[int, int] = {}
    for suffix, raw_if_index in bridge_if_rows:
        try:
            bridge_port = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('BRIDGE-MIB bridge-port row has an invalid index') from exc
        if_index = _snmp_integer_value(raw_if_index)
        if bridge_port <= 0 or if_index is None or if_index <= 0:
            raise RuntimeError('BRIDGE-MIB bridge-port row has an invalid ifIndex mapping')
        previous_if_index = bridge_port_to_if_index.get(bridge_port)
        if previous_if_index is not None and previous_if_index != if_index:
            raise RuntimeError('BRIDGE-MIB bridge port maps to conflicting ifIndex values')
        bridge_port_to_if_index[bridge_port] = if_index

    required_if_indexes = set(bridge_port_to_if_index.values())
    if_name_rows: list[tuple[str, Any]] = []
    try:
        if_name_rows = await _snmp_bulk_walk_complete(
            ip, community_or_profile, IF_NAME, port,
            timeout=timeout, version=version,
        )
    except Exception:
        # IF-MIB::ifDescr is the standard fallback for agents without ifName.
        if_name_rows = []
    if_name_by_index: dict[int, str] = {}
    for suffix, raw_name in if_name_rows:
        try:
            if_index = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('IF-MIB ifName row has an invalid index') from exc
        name = _snmp_text_value(raw_name)
        if if_index <= 0:
            raise RuntimeError('IF-MIB ifName row has an invalid interface index')
        if name:
            if_name_by_index[if_index] = name

    missing_if_indexes = required_if_indexes - set(if_name_by_index)
    if missing_if_indexes:
        try:
            if_descr_rows = await _snmp_bulk_walk_complete(
                ip, community_or_profile, IF_DESCR, port,
                timeout=timeout, version=version,
            )
        except Exception as exc:
            raise RuntimeError('IF-MIB could not resolve every bridge port to an interface name') from exc
        for suffix, raw_name in if_descr_rows:
            try:
                if_index = int(str(suffix).strip('.'))
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('IF-MIB ifDescr row has an invalid index') from exc
            name = _snmp_text_value(raw_name)
            if if_index <= 0:
                raise RuntimeError('IF-MIB ifDescr row has an invalid interface index')
            if name:
                if_name_by_index.setdefault(if_index, name)
    if required_if_indexes - set(if_name_by_index):
        raise RuntimeError('IF-MIB did not map every bridge port to an interface name')

    fdb_port_by_suffix: dict[str, int] = {}
    fdb_status_by_suffix: dict[str, int] = {}
    for suffix, raw_value in fdb_port_rows:
        normalized_suffix = str(suffix).strip('.')
        if normalized_suffix in fdb_port_by_suffix:
            raise RuntimeError('Q-BRIDGE-MIB FDB port table contains a duplicate row')
        bridge_port = _snmp_integer_value(raw_value)
        if bridge_port is None or bridge_port < 0:
            raise RuntimeError('Q-BRIDGE-MIB FDB row has an invalid bridge-port value')
        fdb_port_by_suffix[normalized_suffix] = bridge_port

    status_codes = {'other': 1, 'invalid': 2, 'learned': 3, 'self': 4, 'mgmt': 5}
    for suffix, raw_value in fdb_status_rows:
        normalized_suffix = str(suffix).strip('.')
        if normalized_suffix in fdb_status_by_suffix:
            raise RuntimeError('Q-BRIDGE-MIB FDB status table contains a duplicate row')
        status_code = _snmp_integer_value(raw_value)
        if status_code is None:
            status_text = _snmp_text_value(raw_value).strip().casefold()
            status_code = status_codes.get(status_text)
            if status_code is None:
                match = re.search(r'\((\d+)\)\s*$', status_text)
                status_code = int(match.group(1)) if match else None
        if status_code not in status_codes.values():
            raise RuntimeError('Q-BRIDGE-MIB FDB row has an unknown status')
        fdb_status_by_suffix[normalized_suffix] = status_code

    if set(fdb_port_by_suffix) != set(fdb_status_by_suffix):
        raise RuntimeError('Q-BRIDGE-MIB FDB port and status tables do not match')

    status_to_type = {1: 'other', 3: 'dynamic', 4: 'self', 5: 'static'}
    records: list[dict[str, Any]] = []
    for suffix, bridge_port in fdb_port_by_suffix.items():
        status_code = fdb_status_by_suffix[suffix]
        # invalid(2) rows have already aged out and are not current FDB facts.
        if status_code == 2:
            continue

        parts = suffix.split('.')
        if len(parts) != 7:
            raise RuntimeError('Q-BRIDGE-MIB FDB row has an invalid FDB/MAC index')
        try:
            fdb_id = int(parts[0])
            mac_octets = [int(part) for part in parts[1:]]
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('Q-BRIDGE-MIB FDB row has a non-numeric FDB/MAC index') from exc
        if fdb_id < 0 or any(octet < 0 or octet > 255 for octet in mac_octets):
            raise RuntimeError('Q-BRIDGE-MIB FDB row has an invalid FDB/MAC index')
        # bridgePort 0 means this row has no usable bridge-port mapping. It
        # must not poison other independently resolvable FDB rows.
        if bridge_port == 0:
            continue
        vlan_ids = vlan_ids_by_fdb.get(fdb_id)
        if not vlan_ids:
            raise RuntimeError('Q-BRIDGE-MIB FDB row has no matching VLAN-to-FDB mapping')
        if len(vlan_ids) > 1:
            raise RuntimeError(
                'Q-BRIDGE-MIB FDB shared FDB ID maps to multiple VLANs; VLAN ownership is ambiguous'
            )
        if_index = bridge_port_to_if_index.get(bridge_port)
        if if_index is None:
            raise RuntimeError('BRIDGE-MIB did not map an FDB bridge port to ifIndex')
        interface_name = if_name_by_index.get(if_index)
        if not interface_name:
            raise RuntimeError('IF-MIB did not map an FDB ifIndex to an interface name')

        mac = ':'.join(f'{octet:02x}' for octet in mac_octets)
        entry_type = status_to_type.get(status_code)
        if not entry_type:
            raise RuntimeError('Q-BRIDGE-MIB FDB row has an unsupported status')
        records.append({
            'mac': mac,
            'vlan': next(iter(vlan_ids)),
            'port': interface_name,
            'if_index': if_index,
            'type': entry_type,
        })

    if not records:
        # Matching complete port/status rows prove Q-BRIDGE table support;
        # if every row is invalid(2), the current FDB snapshot is empty.
        if fdb_status_by_suffix and all(status == 2 for status in fdb_status_by_suffix.values()):
            return []
        raise RuntimeError('Q-BRIDGE-MIB FDB table had no usable MAC mappings')
    records.sort(key=lambda item: (item['vlan'], item['mac'], item['if_index']))
    return records


async def collect_ip_forward_table(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    allow_full_rib: bool = False,
) -> list[dict[str, Any]]:
    """Collect a complete IPv4/IPv6 IP-FORWARD-MIB inetCidrRouteTable.

    Disabled by default under Iron Rule #2 to protect control-plane CPU on
    core/PE routers from full inetCidrRouteTable OID lexicographic sorting.
    """
    import os
    import ipaddress

    env_allowed = os.getenv('IP_LOCATOR_ALLOW_FULL_RIB_COLLECTION', '').strip().lower() in {
        '1', 'true', 'yes', 'on',
    }
    if not allow_full_rib and not env_allowed:
        raise RuntimeError(
            'Full inetCidrRouteTable SNMP walk is disabled by default (Iron Rule #2); '
            'use interface connected-subnet Radix Tree and targeted single-IP lookup instead.'
        )

    metric_oids = {
        'metric1': INET_CIDR_ROUTE_METRIC1,
        'metric2': INET_CIDR_ROUTE_METRIC2,
        'metric3': INET_CIDR_ROUTE_METRIC3,
        'metric4': INET_CIDR_ROUTE_METRIC4,
        'metric5': INET_CIDR_ROUTE_METRIC5,
    }
    column_oids = {
        'if_index': INET_CIDR_ROUTE_IF_INDEX,
        'type': INET_CIDR_ROUTE_TYPE,
        'protocol': INET_CIDR_ROUTE_PROTO,
        'age': INET_CIDR_ROUTE_AGE,
        'next_hop_as': INET_CIDR_ROUTE_NEXT_HOP_AS,
        **metric_oids,
        'status': INET_CIDR_ROUTE_STATUS,
    }
    walked_columns = await asyncio.gather(*(
        _snmp_bulk_walk_complete(
            ip, community_or_profile, oid, port,
            timeout=timeout, version=version,
        )
        for oid in column_oids.values()
    ))

    values_by_column: dict[str, dict[str, Any]] = {}
    route_suffixes: set[str] | None = None
    for (column, _oid), rows in zip(column_oids.items(), walked_columns):
        if not rows:
            raise RuntimeError(f'IP-FORWARD-MIB {column} column returned no rows')
        value_by_suffix: dict[str, Any] = {}
        for suffix, value in rows:
            normalized_suffix = str(suffix).strip('.')
            if not normalized_suffix or normalized_suffix in value_by_suffix:
                raise RuntimeError(f'IP-FORWARD-MIB {column} column has an invalid or duplicate route index')
            value_by_suffix[normalized_suffix] = value
        suffixes = set(value_by_suffix)
        if route_suffixes is None:
            route_suffixes = suffixes
        elif suffixes != route_suffixes:
            raise RuntimeError('IP-FORWARD-MIB columns do not cover the same complete route set')
        values_by_column[column] = value_by_suffix

    if not route_suffixes:
        raise RuntimeError('IP-FORWARD-MIB route table returned no rows')

    address_type_names = {0: 'unknown', 1: 'ipv4', 2: 'ipv6', 3: 'ipv4z', 4: 'ipv6z'}

    def _read_index_integer(parts: list[str], offset: int, label: str) -> tuple[int, int]:
        if offset >= len(parts):
            raise RuntimeError(f'IP-FORWARD-MIB route index is missing {label}')
        try:
            value = int(parts[offset])
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError(f'IP-FORWARD-MIB route index has an invalid {label}') from exc
        return value, offset + 1

    def _read_inet_address(
        parts: list[str], offset: int, address_type: int, label: str,
    ) -> tuple[str, int | None, int]:
        length, offset = _read_index_integer(parts, offset, f'{label} length')
        if length < 0 or offset + length > len(parts):
            raise RuntimeError(f'IP-FORWARD-MIB route index has an invalid {label} length')
        try:
            octets = [int(part) for part in parts[offset:offset + length]]
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError(f'IP-FORWARD-MIB route index has non-numeric {label} octets') from exc
        if any(octet < 0 or octet > 255 for octet in octets):
            raise RuntimeError(f'IP-FORWARD-MIB route index has out-of-range {label} octets')
        offset += length

        if address_type == 0:
            if octets:
                raise RuntimeError(f'IP-FORWARD-MIB unknown {label} must have a zero-length address')
            return '', None, offset
        address_spec = {1: (4, 4), 2: (16, 16), 3: (4, 8), 4: (16, 20)}.get(address_type)
        if address_spec is None:
            raise RuntimeError(f'IP-FORWARD-MIB route uses unsupported {label} type {address_type}')
        address_length, encoded_length = address_spec
        if len(octets) != encoded_length:
            raise RuntimeError(f'IP-FORWARD-MIB route index has an invalid {label} address size')
        address = str(ipaddress.ip_address(bytes(octets[:address_length])))
        zone = int.from_bytes(bytes(octets[address_length:]), 'big') if encoded_length > address_length else None
        return address, zone, offset

    parsed_indexes: dict[str, dict[str, Any]] = {}
    for suffix in route_suffixes:
        parts = suffix.split('.')
        if any(not part for part in parts):
            raise RuntimeError('IP-FORWARD-MIB route index contains an empty subidentifier')
        offset = 0
        destination_type, offset = _read_index_integer(parts, offset, 'destination type')
        if destination_type not in {1, 2, 3, 4}:
            raise RuntimeError(f'IP-FORWARD-MIB route has unsupported destination type {destination_type}')
        destination, destination_zone, offset = _read_inet_address(
            parts, offset, destination_type, 'destination',
        )
        prefix_length, offset = _read_index_integer(parts, offset, 'prefix length')
        address_bits = 32 if destination_type in {1, 3} else 128
        if prefix_length < 0 or prefix_length > address_bits:
            raise RuntimeError('IP-FORWARD-MIB route has an out-of-range prefix length')

        policy_length, offset = _read_index_integer(parts, offset, 'policy OID length')
        if policy_length < 2 or offset + policy_length > len(parts):
            raise RuntimeError('IP-FORWARD-MIB route has an invalid policy OID index')
        try:
            policy_arcs = [int(part) for part in parts[offset:offset + policy_length]]
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('IP-FORWARD-MIB route has a non-numeric policy OID index') from exc
        if (
            any(arc < 0 or arc > 0xFFFFFFFF for arc in policy_arcs)
            or policy_arcs[0] not in {0, 1, 2}
            or (policy_arcs[0] < 2 and policy_arcs[1] > 39)
        ):
            raise RuntimeError('IP-FORWARD-MIB route has an invalid policy OID subidentifier')
        offset += policy_length

        next_hop_type, offset = _read_index_integer(parts, offset, 'next-hop type')
        if next_hop_type not in address_type_names:
            raise RuntimeError(f'IP-FORWARD-MIB route has unsupported next-hop type {next_hop_type}')
        next_hop, next_hop_zone, offset = _read_inet_address(
            parts, offset, next_hop_type, 'next-hop',
        )
        if offset != len(parts):
            raise RuntimeError('IP-FORWARD-MIB route index has trailing subidentifiers')

        try:
            network = ipaddress.ip_network(f'{destination}/{prefix_length}', strict=True)
        except ValueError as exc:
            raise RuntimeError('IP-FORWARD-MIB route destination is inconsistent with its prefix length') from exc
        parsed_indexes[suffix] = {
            'prefix': str(network),
            'destination': str(network),
            'destination_type': address_type_names[destination_type],
            'destination_zone': destination_zone,
            'policy': '.'.join(str(arc) for arc in policy_arcs),
            'next_hop': next_hop,
            'next_hop_type': address_type_names[next_hop_type],
            'next_hop_zone': next_hop_zone,
        }

    numeric_columns: dict[str, dict[str, int]] = {}
    for column, values in values_by_column.items():
        parsed: dict[str, int] = {}
        for suffix, raw_value in values.items():
            value = _snmp_integer_value(raw_value)
            if value is None:
                text_value = _snmp_text_value(raw_value)
                match = re.search(r'\((-?\d+)\)\s*$', text_value)
                value = int(match.group(1)) if match else None
            if value is None:
                raise RuntimeError(f'IP-FORWARD-MIB {column} column contains a non-integer value')
            parsed[suffix] = value
        numeric_columns[column] = parsed

    route_type_names = {1: 'other', 2: 'reject', 3: 'local', 4: 'remote', 5: 'blackhole'}
    protocol_names = {
        1: 'other', 2: 'local', 3: 'netmgmt', 4: 'icmp', 5: 'egp', 6: 'ggp',
        7: 'hello', 8: 'rip', 9: 'isis', 10: 'esis', 11: 'igrp',
        12: 'bbn_spf_igp', 13: 'ospf', 14: 'bgp', 15: 'idpr', 16: 'eigrp',
        17: 'dvmrp', 18: 'rpl',
    }
    route_status_names = {
        1: 'active', 2: 'not_in_service', 3: 'not_ready',
        4: 'create_and_go', 5: 'create_and_wait', 6: 'destroy',
    }
    if_indexes: set[int] = set()
    for suffix in route_suffixes:
        if_index = numeric_columns['if_index'][suffix]
        route_type = numeric_columns['type'][suffix]
        status = numeric_columns['status'][suffix]
        if if_index < 0:
            raise RuntimeError('IP-FORWARD-MIB route has an invalid ifIndex')
        if route_type not in route_type_names:
            raise RuntimeError('IP-FORWARD-MIB route has an unknown route type')
        if status not in route_status_names:
            raise RuntimeError('IP-FORWARD-MIB route has an unknown row status')
        if_indexes.add(if_index)
        for metric_name in metric_oids:
            metric = numeric_columns[metric_name][suffix]
            if metric < -1:
                raise RuntimeError(f'IP-FORWARD-MIB route has an invalid {metric_name} value')
        if numeric_columns['age'][suffix] < 0 or numeric_columns['next_hop_as'][suffix] < 0:
            raise RuntimeError('IP-FORWARD-MIB route has an invalid age or next-hop AS number')

    if_name_by_index: dict[int, str] = {}
    try:
        if_name_rows = await _snmp_bulk_walk_complete(
            ip, community_or_profile, IF_NAME, port,
            timeout=timeout, version=version,
        )
    except Exception:
        if_name_rows = []
    for suffix, raw_name in if_name_rows:
        try:
            if_index = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('IF-MIB ifName row has an invalid index') from exc
        if if_index <= 0:
            raise RuntimeError('IF-MIB ifName row has an invalid interface index')
        name = _snmp_text_value(raw_name)
        if name:
            if if_index in if_name_by_index:
                raise RuntimeError('IF-MIB ifName table contains a duplicate interface index')
            if_name_by_index[if_index] = name

    missing_if_indexes = (if_indexes - {0}) - set(if_name_by_index)
    if missing_if_indexes:
        try:
            if_descr_rows = await _snmp_bulk_walk_complete(
                ip, community_or_profile, IF_DESCR, port,
                timeout=timeout, version=version,
            )
        except Exception as exc:
            raise RuntimeError('IF-MIB could not resolve every route ifIndex') from exc
        for suffix, raw_name in if_descr_rows:
            try:
                if_index = int(str(suffix).strip('.'))
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('IF-MIB ifDescr row has an invalid index') from exc
            if if_index <= 0:
                raise RuntimeError('IF-MIB ifDescr row has an invalid interface index')
            name = _snmp_text_value(raw_name)
            if name:
                if if_index in if_name_by_index and if_index not in missing_if_indexes:
                    continue
                if if_index in if_name_by_index and if_index in missing_if_indexes:
                    raise RuntimeError('IF-MIB ifDescr table contains a duplicate interface index')
                if_name_by_index.setdefault(if_index, name)
    if (if_indexes - {0}) - set(if_name_by_index):
        raise RuntimeError('IF-MIB did not map every route ifIndex to an interface name')

    records: list[dict[str, Any]] = []
    for suffix in sorted(route_suffixes):
        status = numeric_columns['status'][suffix]
        if status != 1:
            continue
        route_index = parsed_indexes[suffix]
        if_index = numeric_columns['if_index'][suffix]
        raw_metrics = {name: numeric_columns[name][suffix] for name in metric_oids}
        metrics = {name: (None if value == -1 else value) for name, value in raw_metrics.items()}
        metric = metrics['metric1']
        protocol_code = numeric_columns['protocol'][suffix]
        route_type_code = numeric_columns['type'][suffix]
        records.append({
            **route_index,
            'interface': if_name_by_index.get(if_index, '') if if_index else '',
            'if_index': if_index,
            'protocol': protocol_names.get(protocol_code, f'protocol_{protocol_code}'),
            'protocol_code': protocol_code,
            'type': route_type_names[route_type_code],
            'route_type': route_type_names[route_type_code],
            'route_type_code': route_type_code,
            'metric': metric,
            # IP-FORWARD-MIB exposes protocol-specific metrics, not a generic
            # administrative distance/preference value.
            'preference': None,
            'metrics': metrics,
            'age': numeric_columns['age'][suffix],
            'next_hop_as': numeric_columns['next_hop_as'][suffix],
            'status': route_status_names[status],
        })

    if not records:
        raise RuntimeError('IP-FORWARD-MIB route table had no active IPv4/IPv6 routes')
    records.sort(key=lambda item: (item['prefix'], item['next_hop'], item['if_index']))
    return records


async def _snmp_walk_columns_complete(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    columns: Mapping[str, str],
    port: int,
    *,
    version: str,
    timeout: float,
    allow_empty: bool = False,
) -> dict[str, dict[str, Any]]:
    """Walk related table columns and require exact row coverage.

    Empty tables are accepted only for callers that explicitly opt in. A
    missing object, partial column set, or malformed walk still raises.
    """
    names = list(columns)
    walked = await asyncio.gather(*(
        _snmp_bulk_walk_complete(
            ip, community_or_profile, columns[name], port,
            timeout=timeout, version=version,
        )
        for name in names
    ))
    expected_suffixes: set[str] | None = None
    values_by_column: dict[str, dict[str, Any]] = {}
    for name, rows in zip(names, walked):
        values: dict[str, Any] = {}
        for suffix, value in rows:
            normalized_suffix = str(suffix).strip('.')
            if not normalized_suffix or normalized_suffix in values:
                raise RuntimeError(f'SNMP {name} table column has an invalid or duplicate row index')
            values[normalized_suffix] = value
        suffixes = set(values)
        if expected_suffixes is None:
            expected_suffixes = suffixes
        elif suffixes != expected_suffixes:
            raise RuntimeError(f'SNMP {name} table column does not cover the same complete row set')
        values_by_column[name] = values
    if not expected_suffixes and not allow_empty:
        raise RuntimeError('SNMP protocol neighbor table returned no rows')
    return values_by_column


def _snmp_octets_value(value: Any, label: str) -> bytes:
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytearray):
        value = bytes(value)
    if isinstance(value, bytes):
        return value
    text_value = str(value or '').strip()
    if text_value:
        compact = re.sub(r'[. :\-_]', '', text_value)
        if len(compact) % 2 == 0 and re.fullmatch(r'[0-9a-fA-F]+', compact):
            return bytes.fromhex(compact)
    raise RuntimeError(f'SNMP {label} value is not an octet string')


def _snmp_ipv4_value(value: Any, label: str) -> str:
    import ipaddress

    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytearray):
        value = bytes(value)
    try:
        if isinstance(value, bytes):
            if len(value) != 4:
                raise ValueError('IPv4 octet string must contain four octets')
            return str(ipaddress.IPv4Address(value))
        return str(ipaddress.IPv4Address(str(value).strip()))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f'SNMP {label} value is not a valid IPv4 address') from exc


def _snmp_inet_address_value(address_type: Any, value: Any, label: str) -> str:
    """Decode an INET-ADDRESS-MIB address while retaining scoped IPv6 zones."""
    import ipaddress

    try:
        normalized_type = int(address_type)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError(f'SNMP {label} has an invalid InetAddressType') from exc
    raw = _snmp_octets_value(value, label)

    expected_lengths = {1: 4, 2: 16, 3: 8, 4: 20}
    expected_length = expected_lengths.get(normalized_type)
    if expected_length is None or len(raw) != expected_length:
        raise RuntimeError(f'SNMP {label} has an unsupported address type or length')
    zone_length = 4 if normalized_type in {3, 4} else 0
    address_bytes = raw[:-zone_length] if zone_length else raw
    try:
        address = ipaddress.ip_address(address_bytes)
    except ValueError as exc:
        raise RuntimeError(f'SNMP {label} is not a valid IP address') from exc
    if zone_length:
        zone = int.from_bytes(raw[-zone_length:], 'big')
        if zone:
            return f'{address}%{zone}'
    return str(address)


class SNMPRoutingNeighborRecords(list):
    """List-compatible SNMP snapshot with an explicit empty-table status."""

    def __init__(self, records=(), *, collection_status: str = 'success'):
        super().__init__(records)
        self.collection_status = collection_status


async def _snmp_map_if_indexes(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    if_indexes: set[int],
    port: int,
    *,
    version: str,
    timeout: float,
) -> dict[int, str]:
    required = {index for index in if_indexes if index > 0}
    if not required:
        return {}
    names: dict[int, str] = {}
    try:
        name_rows = await _snmp_bulk_walk_complete(
            ip, community_or_profile, IF_NAME, port,
            timeout=timeout, version=version,
        )
    except Exception:
        name_rows = []
    for suffix, raw_name in name_rows:
        try:
            if_index = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('IF-MIB ifName table has an invalid index') from exc
        name = _snmp_text_value(raw_name)
        if if_index <= 0:
            raise RuntimeError('IF-MIB ifName table has an invalid interface index')
        if name:
            if if_index in names:
                raise RuntimeError('IF-MIB ifName table contains a duplicate interface index')
            names[if_index] = name

    missing = required - set(names)
    if missing:
        try:
            descr_rows = await _snmp_bulk_walk_complete(
                ip, community_or_profile, IF_DESCR, port,
                timeout=timeout, version=version,
            )
        except Exception as exc:
            raise RuntimeError('IF-MIB could not resolve every protocol neighbor ifIndex') from exc
        descriptions: dict[int, str] = {}
        for suffix, raw_name in descr_rows:
            try:
                if_index = int(str(suffix).strip('.'))
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('IF-MIB ifDescr table has an invalid index') from exc
            name = _snmp_text_value(raw_name)
            if if_index <= 0:
                raise RuntimeError('IF-MIB ifDescr table has an invalid interface index')
            if name:
                if if_index in descriptions:
                    raise RuntimeError('IF-MIB ifDescr table contains a duplicate interface index')
                descriptions[if_index] = name
        for if_index in missing:
            if if_index in descriptions:
                names[if_index] = descriptions[if_index]
    if required - set(names):
        raise RuntimeError('IF-MIB did not map every protocol neighbor ifIndex to a name')
    return names


def _snmp_bgp_state(value: Any) -> str:
    state_number = _snmp_integer_value(value)
    state_names = {
        1: 'idle',
        2: 'connect',
        3: 'active',
        4: 'opensent',
        5: 'openconfirm',
        6: 'established',
    }
    if state_number not in state_names:
        raise RuntimeError('BGP SNMP peer has an unknown FSM state')
    return state_names[state_number]


def _decode_inet_address_index_suffix(suffix: str, label: str) -> tuple[int, str]:
    """Decode INDEX { InetAddressType, InetAddress } from a numeric OID suffix."""
    try:
        arcs = [int(part) for part in str(suffix).strip('.').split('.') if part != '']
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError(f'SNMP {label} index is not numeric') from exc
    if len(arcs) < 2:
        raise RuntimeError(f'SNMP {label} index is truncated')
    address_type, address_length = arcs[0], arcs[1]
    address_arcs = arcs[2:]
    if address_length not in {4, 8, 16, 20} or len(address_arcs) != address_length:
        raise RuntimeError(f'SNMP {label} index has an invalid InetAddress length')
    if any(arc < 0 or arc > 255 for arc in address_arcs):
        raise RuntimeError(f'SNMP {label} index contains an invalid address octet')
    return address_type, _snmp_inet_address_value(address_type, bytes(address_arcs), label)


async def _collect_cisco_bgp_peers(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int,
    *,
    version: str,
    timeout: float,
) -> SNMPRoutingNeighborRecords:
    columns = await _snmp_walk_columns_complete(
        ip,
        community_or_profile,
        {'state': CISCO_BGP_PEER2_STATE},
        port,
        version=version,
        timeout=timeout,
        allow_empty=True,
    )
    records = []
    for suffix, raw_state in columns['state'].items():
        _address_type, peer_ip = _decode_inet_address_index_suffix(suffix, 'Cisco BGP peer')
        records.append({
            'protocol': 'bgp',
            'neighbor_ip': peer_ip,
            'peer_ip': peer_ip,
            'state': _snmp_bgp_state(raw_state),
            'local_as': 0,
            'remote_as': 0,
            'uptime_seconds': None,
            'peer_key': peer_ip,
            'snmp_mib': 'CISCO-BGP4-MIB',
        })
    return SNMPRoutingNeighborRecords(
        records,
        collection_status='success' if records else 'no_neighbors',
    )


async def _collect_h3c_bgp_ipv6_peers(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int,
    *,
    version: str,
    timeout: float,
) -> SNMPRoutingNeighborRecords:
    columns = await _snmp_walk_columns_complete(
        ip,
        community_or_profile,
        {'state': H3C_BGP4V2_PEER_STATE},
        port,
        version=version,
        timeout=timeout,
        allow_empty=True,
    )
    import ipaddress

    records = []
    for suffix, raw_state in columns['state'].items():
        try:
            octets = bytes(int(part) for part in suffix.split('.'))
            if len(octets) != 16:
                raise ValueError('IPv6 BGP peer index must contain 16 octets')
            peer_ip = str(ipaddress.IPv6Address(octets))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('H3C BGP IPv6 peer index is malformed') from exc
        records.append({
            'protocol': 'bgp',
            'neighbor_ip': peer_ip,
            'peer_ip': peer_ip,
            'state': _snmp_bgp_state(raw_state),
            'local_as': 0,
            'remote_as': 0,
            'uptime_seconds': None,
            'peer_key': peer_ip,
            'snmp_mib': 'HH3C-BGP4V2-MIB',
        })
    return SNMPRoutingNeighborRecords(
        records,
        collection_status='success' if records else 'no_neighbors',
    )


async def _collect_juniper_bgp_peers(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int,
    *,
    version: str,
    timeout: float,
) -> SNMPRoutingNeighborRecords:
    columns = await _snmp_walk_columns_complete(
        ip,
        community_or_profile,
        {
            'state': JUNIPER_BGP2_PEER_STATE,
            'remote_address_type': JUNIPER_BGP2_PEER_REMOTE_ADDR_TYPE,
            'remote_address': JUNIPER_BGP2_PEER_REMOTE_ADDR,
            'routing_instance': JUNIPER_BGP2_PEER_ROUTING_INSTANCE,
        },
        port,
        version=version,
        timeout=timeout,
        allow_empty=True,
    )
    records = []
    for suffix, raw_state in columns['state'].items():
        peer_ip = _snmp_inet_address_value(
            columns['remote_address_type'][suffix],
            columns['remote_address'][suffix],
            'Juniper BGP peer address',
        )
        routing_instance = _snmp_integer_value(columns['routing_instance'][suffix])
        if routing_instance is None or routing_instance < 0:
            raise RuntimeError('Juniper BGP peer has an invalid routing-instance index')
        peer_key = peer_ip if routing_instance == 0 else f'{peer_ip}|ri={routing_instance}'
        records.append({
            'protocol': 'bgp',
            'neighbor_ip': peer_ip,
            'peer_ip': peer_ip,
            'state': _snmp_bgp_state(raw_state),
            'local_as': 0,
            'remote_as': 0,
            'uptime_seconds': None,
            'peer_key': peer_key,
            'routing_instance': routing_instance,
            'snmp_mib': 'BGP4-V2-MIB-JUNIPER',
        })
    return SNMPRoutingNeighborRecords(
        records,
        collection_status='success' if records else 'no_neighbors',
    )


async def collect_snmp_routing_neighbors(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    protocol: str,
    port: int = 161,
    *,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    platform: str = '',
) -> list[dict[str, Any]]:
    """Collect one routing protocol's neighbors from SNMP MIB tables.

    Supported protocols are BGP4-MIB (IPv4 peers), RIPv2-MIB, Cisco's
    CISCO-EIGRP-MIB, OSPF-MIB (OSPFv2), OSPFV3-MIB, and ISIS-MIB. All required
    columns are completely walked and cross-checked. This function never uses
    CLI; callers decide whether a failed SNMP snapshot should be retried.
    """
    import ipaddress

    protocol_key = re.sub(r'[-_\s]', '', str(protocol or '').casefold())
    aliases = {
        'bgp': 'bgp', 'bgp4': 'bgp', 'bgp4mib': 'bgp',
        'rip': 'rip', 'rip2': 'rip', 'ripv2': 'rip', 'ripv2mib': 'rip',
        'eigrp': 'eigrp', 'ciscoeigrp': 'eigrp', 'ciscoeigrpmib': 'eigrp',
        'ospf': 'ospf', 'ospfv2': 'ospf', 'ospfmib': 'ospf',
        'ospfv3': 'ospfv3', 'ospfv3mib': 'ospfv3',
        'isis': 'isis', 'isisv1': 'isis', 'isismib': 'isis',
    }
    normalized_protocol = aliases.get(protocol_key)
    if not normalized_protocol:
        raise ValueError(f'Unsupported standard SNMP routing protocol: {protocol}')

    if normalized_protocol == 'bgp':
        platform_key = str(platform or '').strip().lower().replace('-', '_')
        vendor_collector = None
        if 'cisco' in platform_key:
            vendor_collector = _collect_cisco_bgp_peers
        elif 'juniper' in platform_key or 'junos' in platform_key:
            vendor_collector = _collect_juniper_bgp_peers
        if vendor_collector is not None:
            try:
                vendor_records = await vendor_collector(
                    ip, community_or_profile, port, version=version, timeout=timeout,
                )
                if vendor_records:
                    return vendor_records
            except Exception as exc:
                logger.info(
                    'BGP vendor SNMP table unavailable for %s (%s); trying BGP4-MIB',
                    ip, type(exc).__name__,
                )
        columns = await _snmp_walk_columns_complete(
            ip, community_or_profile,
            {
                'peer_identifier': BGP4_PEER_IDENTIFIER,
                'state': BGP4_PEER_STATE,
                'admin_status': BGP4_PEER_ADMIN_STATUS,
                'local_address': BGP4_PEER_LOCAL_ADDRESS,
                'remote_address': BGP4_PEER_REMOTE_ADDRESS,
                'remote_as': BGP4_PEER_REMOTE_AS,
            },
            port, version=version, timeout=timeout, allow_empty=True,
        )
        try:
            established_time_rows = await _snmp_bulk_walk_complete(
                ip, community_or_profile, BGP4_PEER_FSM_ESTABLISHED_TIME, port,
                timeout=timeout, version=version,
            )
        except Exception:
            established_time_rows = []
        established_time_by_suffix = {
            str(suffix).strip('.'): value for suffix, value in established_time_rows
        }
        state_names = {
            1: 'idle', 2: 'connect', 3: 'active',
            4: 'opensent', 5: 'openconfirm', 6: 'established',
        }
        admin_names = {1: 'stopped', 2: 'started'}
        local_as_raw = await _snmp_get(
            ip, community_or_profile, BGP4_LOCAL_AS, port,
            timeout=min(SNMP_COLLECTION_TIMEOUT_SECONDS, max(1.0, float(timeout))), version=version,
        )
        local_as = _snmp_integer_value(local_as_raw)
        if local_as is not None and local_as < 0:
            local_as = None
        records: list[dict[str, Any]] = []
        for suffix in sorted(columns['state']):
            parts = suffix.split('.')
            if len(parts) != 4:
                raise RuntimeError('BGP4-MIB peer index is not an IPv4 address')
            try:
                peer_ip = str(ipaddress.IPv4Address(bytes(int(part) for part in parts)))
            except (ValueError, OverflowError) as exc:
                raise RuntimeError('BGP4-MIB peer index contains invalid IPv4 octets') from exc
            state = _snmp_integer_value(columns['state'][suffix])
            admin_status = _snmp_integer_value(columns['admin_status'][suffix])
            remote_as = _snmp_integer_value(columns['remote_as'][suffix])
            if state not in state_names or admin_status not in admin_names:
                raise RuntimeError('BGP4-MIB peer has an unknown state or administrative status')
            if remote_as is None or remote_as < 0:
                raise RuntimeError('BGP4-MIB peer has an invalid remote AS number')
            indexed_peer_ip = _snmp_ipv4_value(columns['remote_address'][suffix], 'BGP peer remote address')
            if indexed_peer_ip != peer_ip:
                raise RuntimeError('BGP4-MIB remote-address column conflicts with its peer index')
            records.append({
                'protocol': 'bgp',
                'neighbor_ip': peer_ip,
                'peer_ip': peer_ip,
                'router_id': _snmp_ipv4_value(columns['peer_identifier'][suffix], 'BGP peer identifier'),
                'local_ip': _snmp_ipv4_value(columns['local_address'][suffix], 'BGP peer local address'),
                'local_as': local_as,
                'remote_as': remote_as,
                'uptime_seconds': _snmp_integer_value(established_time_by_suffix.get(suffix)),
                'state': state_names[state],
                'admin_status': admin_names[admin_status],
                'if_index': None,
                'interface': None,
                'peer_key': peer_ip,
                'snmp_mib': 'BGP4-MIB',
            })
        if 'h3c' in platform_key or 'comware' in platform_key:
            # Comware's BGP4-MIB has the RFC 4273 IPv4-indexed peer table;
            # HH3C-BGP4V2-MIB adds its IPv6 transport peers.
            try:
                ipv6_records = await _collect_h3c_bgp_ipv6_peers(
                    ip, community_or_profile, port, version=version, timeout=timeout,
                )
                records.extend(ipv6_records)
            except Exception as exc:
                if not records:
                    raise
                logger.info('H3C IPv6 BGP SNMP table unavailable for %s (%s)', ip, type(exc).__name__)
        return SNMPRoutingNeighborRecords(
            records,
            collection_status='success' if records else 'no_neighbors',
        )

    if normalized_protocol == 'rip':
        columns = await _snmp_walk_columns_complete(
            ip, community_or_profile,
            {
                'peer_address': RIP2_PEER_ADDRESS,
                'peer_domain': RIP2_PEER_DOMAIN,
                'last_update': RIP2_PEER_LAST_UPDATE,
                'version': RIP2_PEER_VERSION,
                'bad_packets': RIP2_PEER_BAD_PACKETS,
                'bad_routes': RIP2_PEER_BAD_ROUTES,
            },
            port, version=version, timeout=timeout,
        )
        records = []
        for suffix in sorted(columns['peer_address']):
            parts = suffix.split('.')
            if len(parts) != 6:
                raise RuntimeError('RIPv2-MIB peer index is not an IPv4 address/domain pair')
            try:
                index_octets = [int(part) for part in parts]
                address_octets = index_octets[:4]
                domain_octets = index_octets[4:]
                if any(octet < 0 or octet > 255 for octet in index_octets):
                    raise ValueError('RIPv2 peer index is outside its valid range')
                peer_ip = str(ipaddress.IPv4Address(bytes(address_octets)))
                domain = int.from_bytes(bytes(domain_octets), 'big')
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('RIPv2-MIB peer index contains invalid values') from exc
            indexed_peer_ip = _snmp_ipv4_value(columns['peer_address'][suffix], 'RIP peer address')
            version_value = _snmp_integer_value(columns['version'][suffix])
            last_update = _snmp_integer_value(columns['last_update'][suffix])
            bad_packets = _snmp_integer_value(columns['bad_packets'][suffix])
            bad_routes = _snmp_integer_value(columns['bad_routes'][suffix])
            if indexed_peer_ip != peer_ip:
                raise RuntimeError('RIPv2-MIB peer-address column conflicts with its table index')
            if version_value not in {1, 2} or last_update is None or last_update < 0:
                raise RuntimeError('RIPv2-MIB peer has an invalid version or last-update time')
            if bad_packets is None or bad_packets < 0 or bad_routes is None or bad_routes < 0:
                raise RuntimeError('RIPv2-MIB peer has invalid error counters')
            domain_value = _snmp_octets_value(columns['peer_domain'][suffix], 'RIP peer domain')
            if len(domain_value) != 2:
                raise RuntimeError('RIPv2-MIB peer domain must contain two octets')
            indexed_domain = int.from_bytes(domain_value, 'big')
            if indexed_domain != domain:
                raise RuntimeError('RIPv2-MIB peer-domain column conflicts with its table index')
            records.append({
                'protocol': 'rip',
                'neighbor_id': peer_ip,
                'neighbor_ip': peer_ip,
                'state': 'active',
                'rip_domain': domain,
                'rip_version': version_value,
                'last_update_ticks': last_update,
                'bad_packets': bad_packets,
                'bad_routes': bad_routes,
                'interface': '',
            })
        return records

    if normalized_protocol == 'eigrp':
        columns = await _snmp_walk_columns_complete(
            ip, community_or_profile,
            {
                'address_type': EIGRP_PEER_ADDRESS_TYPE,
                'address': EIGRP_PEER_ADDRESS,
                'if_index': EIGRP_PEER_IF_INDEX,
                'hold_time': EIGRP_PEER_HOLD_TIME,
            },
            port, version=version, timeout=timeout,
        )
        parsed_rows: list[tuple[str, str, int, int]] = []
        interface_indexes: set[int] = set()
        for suffix in sorted(columns['address']):
            index_parts = suffix.split('.')
            if len(index_parts) != 3:
                raise RuntimeError('CISCO-EIGRP-MIB peer index is not a VPN/AS/handle tuple')
            try:
                vpn_id, autonomous_system, peer_handle = (int(part) for part in index_parts)
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('CISCO-EIGRP-MIB peer index contains non-numeric values') from exc
            if vpn_id < 0 or autonomous_system <= 0 or peer_handle <= 0:
                raise RuntimeError('CISCO-EIGRP-MIB peer index contains invalid values')
            address_type = _snmp_integer_value(columns['address_type'][suffix])
            raw_address = _snmp_octets_value(columns['address'][suffix], 'EIGRP peer address')
            if address_type == 1 and len(raw_address) == 4:
                peer_ip = str(ipaddress.IPv4Address(raw_address))
            elif address_type == 2 and len(raw_address) == 16:
                peer_ip = str(ipaddress.IPv6Address(raw_address))
            else:
                raise RuntimeError('CISCO-EIGRP-MIB peer address has an unsupported type or length')
            if_index = _snmp_integer_value(columns['if_index'][suffix])
            hold_time = _snmp_integer_value(columns['hold_time'][suffix])
            if if_index is None or if_index < 0 or hold_time is None or hold_time < 0:
                raise RuntimeError('CISCO-EIGRP-MIB peer has an invalid ifIndex or hold timer')
            if if_index:
                interface_indexes.add(if_index)
            parsed_rows.append((suffix, peer_ip, if_index, autonomous_system))

        interface_names = await _snmp_map_if_indexes(
            ip, community_or_profile, interface_indexes, port,
            version=version, timeout=timeout,
        )
        records = []
        for suffix, peer_ip, if_index, autonomous_system in parsed_rows:
            if if_index and if_index not in interface_names:
                raise RuntimeError('CISCO-EIGRP-MIB did not map every peer ifIndex')
            records.append({
                'protocol': 'eigrp',
                'neighbor_id': f'{peer_ip}/AS{autonomous_system}',
                'neighbor_ip': peer_ip,
                'state': 'up',
                'local_as': autonomous_system,
                'hold_time': _snmp_integer_value(columns['hold_time'][suffix]),
                'if_index': if_index or None,
                'interface': interface_names.get(if_index, ''),
                'vpn_id': int(suffix.split('.')[0]),
            })
        return records

    if normalized_protocol == 'ospf':
        columns = await _snmp_walk_columns_complete(
            ip, community_or_profile,
            {
                'router_id': OSPF_NBR_ROUTER_ID,
                'priority': OSPF_NBR_PRIORITY,
                'state': OSPF_NBR_STATE,
                'events': OSPF_NBR_EVENTS,
                'retransmit_queue': OSPF_NBR_RETRANS_QUEUE,
            },
            port, version=version, timeout=timeout,
        )
        state_names = {
            1: 'down', 2: 'attempt', 3: 'init', 4: 'two_way',
            5: 'exchange_start', 6: 'exchange', 7: 'loading', 8: 'full',
        }
        parsed_rows: list[tuple[str, str, int, int, int, int]] = []
        interface_indexes: set[int] = set()
        for suffix in sorted(columns['state']):
            parts = suffix.split('.')
            if len(parts) != 5:
                raise RuntimeError('OSPF-MIB neighbor index has an invalid IPv4/interface shape')
            try:
                address_octets = [int(part) for part in parts[:4]]
                if any(octet < 0 or octet > 255 for octet in address_octets):
                    raise ValueError('neighbor IPv4 octet out of range')
                neighbor_ip = str(ipaddress.IPv4Address(bytes(address_octets)))
                addressless_if_index = int(parts[4])
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('OSPF-MIB neighbor index contains invalid values') from exc
            router_id = _snmp_ipv4_value(columns['router_id'][suffix], 'OSPF neighbor router ID')
            priority = _snmp_integer_value(columns['priority'][suffix])
            state = _snmp_integer_value(columns['state'][suffix])
            events = _snmp_integer_value(columns['events'][suffix])
            retransmit_queue = _snmp_integer_value(columns['retransmit_queue'][suffix])
            if addressless_if_index < 0 or priority is None or not 0 <= priority <= 255:
                raise RuntimeError('OSPF-MIB neighbor has an invalid interface index or priority')
            if state not in state_names or events is None or events < 0 or retransmit_queue is None or retransmit_queue < 0:
                raise RuntimeError('OSPF-MIB neighbor has an invalid state or counter')
            interface_indexes.add(addressless_if_index)
            parsed_rows.append((suffix, neighbor_ip, addressless_if_index, router_id, priority, state))
        interface_names = await _snmp_map_if_indexes(
            ip, community_or_profile, interface_indexes, port,
            version=version, timeout=timeout,
        )
        return [{
            'protocol': 'ospf',
            'neighbor_ip': neighbor_ip,
            'peer_ip': neighbor_ip,
            'router_id': router_id,
            'state': state_names[state],
            'priority': priority,
            'events': _snmp_integer_value(columns['events'][suffix]),
            'retransmit_queue_length': _snmp_integer_value(columns['retransmit_queue'][suffix]),
            # OSPF-MIB's addressless index is zero on addressed interfaces;
            # in that case the standard table does not expose a local ifIndex.
            'if_index': addressless_if_index or None,
            'interface': interface_names.get(addressless_if_index),
        } for suffix, neighbor_ip, addressless_if_index, router_id, priority, state in parsed_rows]

    if normalized_protocol == 'ospfv3':
        columns = await _snmp_walk_columns_complete(
            ip, community_or_profile,
            {
                'address_type': OSPFV3_NBR_ADDRESS_TYPE,
                'address': OSPFV3_NBR_ADDRESS,
                'priority': OSPFV3_NBR_PRIORITY,
                'state': OSPFV3_NBR_STATE,
                'events': OSPFV3_NBR_EVENTS,
            },
            port, version=version, timeout=timeout,
        )
        state_names = {
            1: 'down', 2: 'attempt', 3: 'init', 4: 'two_way',
            5: 'exchange_start', 6: 'exchange', 7: 'loading', 8: 'full',
        }
        parsed_rows: list[tuple[str, str, int, int, int, int, int]] = []
        interface_indexes: set[int] = set()
        for suffix in sorted(columns['state']):
            parts = suffix.split('.')
            if len(parts) != 3:
                raise RuntimeError('OSPFV3-MIB neighbor index has an invalid shape')
            try:
                if_index, instance_id, router_id_value = (int(part) for part in parts)
                router_id = str(ipaddress.IPv4Address(router_id_value))
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError('OSPFV3-MIB neighbor index contains invalid values') from exc
            address_type = _snmp_integer_value(columns['address_type'][suffix])
            address_bytes = _snmp_octets_value(columns['address'][suffix], 'OSPFv3 neighbor address')
            if if_index <= 0 or instance_id < 0 or instance_id > 255 or router_id_value <= 0:
                raise RuntimeError('OSPFV3-MIB neighbor index has an invalid interface, instance, or router ID')
            if address_type != 2 or len(address_bytes) != 16:
                raise RuntimeError('OSPFV3-MIB neighbor address is not an IPv6 address')
            neighbor_ip = str(ipaddress.IPv6Address(address_bytes))
            priority = _snmp_integer_value(columns['priority'][suffix])
            state = _snmp_integer_value(columns['state'][suffix])
            events = _snmp_integer_value(columns['events'][suffix])
            if priority is None or not 0 <= priority <= 255 or state not in state_names or events is None or events < 0:
                raise RuntimeError('OSPFV3-MIB neighbor has an invalid priority, state, or event counter')
            interface_indexes.add(if_index)
            parsed_rows.append((suffix, neighbor_ip, if_index, instance_id, router_id_value, priority, state))
        interface_names = await _snmp_map_if_indexes(
            ip, community_or_profile, interface_indexes, port,
            version=version, timeout=timeout,
        )
        return [{
            'protocol': 'ospfv3',
            'neighbor_ip': neighbor_ip,
            'peer_ip': neighbor_ip,
            'router_id': str(ipaddress.IPv4Address(router_id_value)),
            'state': state_names[state],
            'priority': priority,
            'events': _snmp_integer_value(columns['events'][suffix]),
            'instance_id': instance_id,
            'if_index': if_index,
            'interface': interface_names[if_index],
        } for suffix, neighbor_ip, if_index, instance_id, router_id_value, priority, state in parsed_rows]

    columns = await _snmp_walk_columns_complete(
        ip, community_or_profile,
        {
            'state': ISIS_ADJ_STATE,
            'three_way_state': ISIS_ADJ_THREE_WAY_STATE,
            'snpa_address': ISIS_ADJ_SNPA_ADDRESS,
            'neighbor_type': ISIS_ADJ_NEIGHBOR_TYPE,
            'neighbor_system_id': ISIS_ADJ_NEIGHBOR_SYSTEM_ID,
            'usage': ISIS_ADJ_USAGE,
            'hold_timer': ISIS_ADJ_HOLD_TIMER,
            'priority': ISIS_ADJ_NEIGHBOR_PRIORITY,
        },
        port, version=version, timeout=timeout,
    )
    circuit_rows = await _snmp_bulk_walk_complete(
        ip, community_or_profile, ISIS_CIRC_IF_INDEX, port,
        timeout=timeout, version=version,
    )
    if not circuit_rows:
        raise RuntimeError('ISIS-MIB circuit-to-ifIndex table returned no rows')
    circuit_if_indexes: dict[int, int] = {}
    for suffix, raw_if_index in circuit_rows:
        try:
            circuit_index = int(str(suffix).strip('.'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('ISIS-MIB circuit table has an invalid circuit index') from exc
        if_index = _snmp_integer_value(raw_if_index)
        if circuit_index <= 0 or if_index is None or if_index <= 0:
            raise RuntimeError('ISIS-MIB circuit table has an invalid interface mapping')
        if circuit_index in circuit_if_indexes:
            raise RuntimeError('ISIS-MIB circuit table contains a duplicate circuit index')
        circuit_if_indexes[circuit_index] = if_index

    state_names = {1: 'down', 2: 'initializing', 3: 'up', 4: 'failed'}
    three_way_state_names = {0: 'up', 1: 'initializing', 2: 'down', 3: 'failed'}
    neighbor_type_names = {1: 'level1', 2: 'level2', 3: 'level1_and_level2', 4: 'unknown'}
    usage_names = {1: 'level1', 2: 'level2', 3: 'level1_and_level2'}
    parsed_rows: list[dict[str, Any]] = []
    interface_indexes: set[int] = set()
    for suffix in sorted(columns['state']):
        parts = suffix.split('.')
        if len(parts) != 2:
            raise RuntimeError('ISIS-MIB adjacency index has an invalid circuit/neighbor shape')
        try:
            circuit_index, adjacency_index = (int(part) for part in parts)
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError('ISIS-MIB adjacency index contains non-numeric values') from exc
        if circuit_index <= 0 or adjacency_index <= 0:
            raise RuntimeError('ISIS-MIB adjacency index contains a non-positive value')
        if_index = circuit_if_indexes.get(circuit_index)
        if if_index is None:
            raise RuntimeError('ISIS-MIB did not map an adjacency circuit to ifIndex')
        state = _snmp_integer_value(columns['state'][suffix])
        three_way_state = _snmp_integer_value(columns['three_way_state'][suffix])
        neighbor_type = _snmp_integer_value(columns['neighbor_type'][suffix])
        usage = _snmp_integer_value(columns['usage'][suffix])
        hold_timer = _snmp_integer_value(columns['hold_timer'][suffix])
        priority = _snmp_integer_value(columns['priority'][suffix])
        if state not in state_names or three_way_state not in three_way_state_names:
            raise RuntimeError('ISIS-MIB adjacency has an unknown state')
        if neighbor_type not in neighbor_type_names or usage not in usage_names:
            raise RuntimeError('ISIS-MIB adjacency has an unknown level/type')
        if hold_timer is None or hold_timer < 0 or priority is None or not 0 <= priority <= 127:
            raise RuntimeError('ISIS-MIB adjacency has an invalid hold timer or priority')
        system_id_octets = _snmp_octets_value(columns['neighbor_system_id'][suffix], 'IS-IS neighbor system ID')
        if len(system_id_octets) != 6:
            raise RuntimeError('ISIS-MIB neighbor system ID must contain six octets')
        system_hex = system_id_octets.hex()
        system_id = '.'.join(system_hex[offset:offset + 4] for offset in range(0, 12, 4))
        snpa_octets = _snmp_octets_value(columns['snpa_address'][suffix], 'IS-IS neighbor SNPA')
        snpa = snpa_octets.hex(':') if snpa_octets else ''
        interface_indexes.add(if_index)
        parsed_rows.append({
            'protocol': 'isis',
            'neighbor_id': system_id,
            'neighbor_system_id': system_id,
            'neighbor_ip': None,
            'peer_ip': None,
            'state': state_names[state],
            'three_way_state': three_way_state_names[three_way_state],
            'neighbor_type': neighbor_type_names[neighbor_type],
            'level': usage_names[usage],
            'hold_time': hold_timer,
            'priority': priority,
            'snpa': snpa,
            'circuit_index': circuit_index,
            'adjacency_index': adjacency_index,
            'if_index': if_index,
        })
    interface_names = await _snmp_map_if_indexes(
        ip, community_or_profile, interface_indexes, port,
        version=version, timeout=timeout,
    )
    for record in parsed_rows:
        record['interface'] = interface_names[record['if_index']]
    return parsed_rows


async def collect_device_info(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    version: str = '2c',
) -> dict:
    """
    Collect standard MIB-2 system information.
    Returns: { sys_name, sys_descr, sys_object_id, uptime, sys_location, sys_contact }
    """
    import asyncio as _aio
    result = {'sys_name': None, 'sys_descr': None, 'sys_object_id': None, 'uptime': None,
              'sys_location': None, 'sys_contact': None}
    try:
        vals = await _aio.gather(
            _snmp_get(ip, community, SYS_NAME, port, version=version),
            _snmp_get(ip, community, SYS_DESCR, port, version=version),
            _snmp_get(ip, community, SYS_OBJECT_ID, port, version=version),
            _snmp_get(ip, community, SYS_UPTIME, port, version=version),
            _snmp_get(ip, community, SYS_LOCATION, port, version=version),
            _snmp_get(ip, community, SYS_CONTACT, port, version=version),
        )
        result['sys_name'] = vals[0]
        result['sys_descr'] = vals[1]
        result['sys_object_id'] = vals[2]
        # sysUpTime is in hundredths of a second → human readable
        if vals[3]:
            try:
                ticks = int(vals[3])
                secs = ticks // 100
                days, rem = divmod(secs, 86400)
                hours, rem = divmod(rem, 3600)
                mins, _ = divmod(rem, 60)
                result['uptime'] = f"{days}d {hours}h {mins}m"
            except (ValueError, TypeError):
                result['uptime'] = vals[3]
        result['sys_location'] = vals[4]
        result['sys_contact'] = vals[5]
    except Exception as e:
        logger.warning(f"SNMP device info collection failed for {ip}: {e}")
    return result


async def collect_snmp_lldp_neighbors(
    ip: str,
    community: str | Mapping[str, Any],
    port: int = 161,
    version: str = '2c',
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    max_rows: Optional[int] = 10000,
) -> list[dict[str, Any]]:
    """Collect LLDP neighbor relationships via the standard IEEE 802.1AB LLDP-MIB.

    Uses lightweight, zero-SSH SNMP walks. A usable neighbor table survives
    failures in optional LLDP columns; the caller records it as partial and
    merges the evidence without expiring unseen links. If no usable neighbor
    can be formed, a failed walk remains an error so it cannot be mistaken for
    a complete empty topology snapshot.
    Returns a list of neighbor dicts with:
        local_interface, neighbor_name, neighbor_interface, mgmt_address,
        chassis_id, neighbor_platform, protocol ('lldp')
    """
    # LLDP discovery must use the credential resolved for the target asset.
    # Never silently probe with the well-known ``public`` community: callers
    # that do not have an SNMP secret should skip this path and use their
    # configured fallback (for example, SSH) instead. SNMPv3 uses the resolved
    # profile mapping in the same transport helper as the other collectors.
    version_key = _normalize_snmp_version(version)
    if version_key == '3':
        if not isinstance(community, Mapping):
            raise ValueError('SNMPv3 profile is required for LLDP discovery')
        _snmpv3_credentials(community)
    elif not str(community or '').strip():
        raise ValueError('SNMP community is required for LLDP discovery')

    class _SnmpLLDPBatch(list[dict[str, Any]]):
        def __init__(
            self,
            records: list[dict[str, Any]],
            collection_status: str,
            *,
            truncated_oids: Optional[list[str]] = None,
            max_rows: Optional[int] = 10000,
        ) -> None:
            super().__init__(records)
            self.collection_status = collection_status
            self.truncated_oids = list(truncated_oids or [])
            self.max_rows = max_rows

    neighbors: list[dict[str, Any]] = []

    def _clean_host(raw_name: str) -> str:
        if not raw_name:
            return ''
        s = str(raw_name).strip().split('\r')[0].split('\n')[0].strip()
        if '.' in s:
            candidate = s.split('.')[0].strip()
            if len(candidate) >= 2 and re.match(r'^[A-Za-z0-9_-]+$', candidate):
                return candidate
        return s

    def _parse_lldp_suffix(suffix: str) -> tuple[str, str]:
        # Suffix is timeMark.localPortNum.remIndex
        parts = suffix.strip('.').split('.')
        if len(parts) >= 3:
            return parts[1], parts[2]
        if len(parts) == 2:
            return parts[0], parts[1]
        return parts[0] if parts else '1', '1'

    # Read the related IEEE 802.1AB LLDP-MIB columns in parallel.
    lldp_chassis_id_oid = '1.0.8802.1.1.2.1.4.1.1.5'
    lldp_port_id_oid = '1.0.8802.1.1.2.1.4.1.1.7'
    lldp_port_id_subtype_oid = '1.0.8802.1.1.2.1.4.1.1.6'
    walk_errors: list[BaseException] = []
    truncated_oids: list[str] = []
    truncated_rows: dict[str, int] = {}
    walk_signature_target = getattr(_snmp_walk, 'side_effect', None)
    if not callable(walk_signature_target):
        walk_signature_target = _snmp_walk
    try:
        walk_parameters = tuple(inspect.signature(walk_signature_target).parameters.values())
        supports_error_flag = any(
            item.name == 'raise_on_error' or item.kind == inspect.Parameter.VAR_KEYWORD
            for item in walk_parameters
        )
        supports_max_rows = any(
            item.name == 'max_rows' or item.kind == inspect.Parameter.VAR_KEYWORD
            for item in walk_parameters
        )
        supports_octet_preservation = any(
            item.name == 'preserve_octets' or item.kind == inspect.Parameter.VAR_KEYWORD
            for item in walk_parameters
        )
        supports_bulk_preference = any(
            item.name == 'prefer_bulk' or item.kind == inspect.Parameter.VAR_KEYWORD
            for item in walk_parameters
        )
    except (TypeError, ValueError):
        supports_error_flag = False
        supports_max_rows = False
        supports_octet_preservation = False
        supports_bulk_preference = False

    async def _walk_lldp_column(oid: str) -> list[tuple[str, str]]:
        # The LLDP collector needs to distinguish an empty table from a failed
        # walk. Keep compatibility with older test doubles and plugins that
        # expose the historical _snmp_walk signature without newer keywords.
        kwargs: dict[str, Any] = {'timeout': timeout, 'version': version}
        if supports_error_flag:
            kwargs['raise_on_error'] = True
        if supports_max_rows:
            kwargs['max_rows'] = max_rows
        if supports_octet_preservation and oid in {lldp_chassis_id_oid, lldp_port_id_oid}:
            kwargs['preserve_octets'] = True
        if supports_bulk_preference:
            kwargs['prefer_bulk'] = version_key not in {'1', 'v1'}
        return await _snmp_walk(ip, community, oid, port, **kwargs)

    try:
        walk_specs = [
            ('1.0.8802.1.1.2.1.4.1.1.9', 'lldpRemSysName'),
            (lldp_port_id_oid, 'lldpRemPortId'),
            ('1.0.8802.1.1.2.1.4.1.1.8', 'lldpRemPortDesc'),
            (lldp_chassis_id_oid, 'lldpRemChassisId'),
            ('1.0.8802.1.1.2.1.4.1.1.4', 'lldpRemChassisIdSubtype'),
            ('1.0.8802.1.1.2.1.4.1.1.10', 'lldpRemSysDesc'),
            ('1.0.8802.1.1.2.1.4.2.1', 'lldpRemManAddrTable'),
            ('1.0.8802.1.1.2.1.3.7.1.3', 'lldpLocPortId'),
            ('1.3.6.1.2.1.31.1.1.1.1', 'ifName'),
            ('1.0.8802.1.1.2.1.4.1.1.6', 'lldpRemPortIdSubtype'),
        ]
        lldp_tasks = [_walk_lldp_column(oid) for oid, _label in walk_specs]
        results = await asyncio.gather(*lldp_tasks, return_exceptions=True)
        if any(isinstance(result, asyncio.CancelledError) for result in results):
            raise asyncio.CancelledError
        walk_errors = [result for result in results if isinstance(result, Exception)]

        def _row_count(value: Any) -> int:
            if isinstance(value, (list, tuple)):
                return len(value)
            return 0

        for (oid, _label), result in zip(walk_specs, results):
            partial_rows = getattr(result, 'partial_results', None)
            result_truncated = bool(getattr(result, 'truncated', False))
            partial_truncated = bool(getattr(partial_rows, 'truncated', False))
            if result_truncated or partial_truncated:
                truncated_oids.append(oid)
                truncated_rows[oid] = _row_count(partial_rows if partial_rows is not None else result)

        if walk_errors:
            error_types = ','.join(sorted({type(error).__name__ for error in walk_errors}))
            failure_oids = [
                oid for (oid, _label), result in zip(walk_specs, results)
                if isinstance(result, Exception)
            ]
            logger.warning(
                'SNMP LLDP MIB walks had failures on %s (oids=%s, %s/%s, error_types=%s)',
                ip,
                ','.join(failure_oids),
                len(walk_errors),
                len(results),
                error_types,
            )
        if truncated_oids:
            logger.warning(
                'SNMP LLDP MIB walks reached row budget on %s (oids=%s, rows=%s, max_rows=%s)',
                ip,
                ','.join(truncated_oids),
                ','.join(f'{oid}={truncated_rows.get(oid, 0)}' for oid in truncated_oids),
                max_rows,
            )

        def _rows_at(index: int) -> list[tuple[str, str]]:
            result = results[index]
            if isinstance(result, list):
                return result
            partial_rows = getattr(result, 'partial_results', None)
            return partial_rows if isinstance(partial_rows, list) else []

        rem_sys_names = _rows_at(0)
        rem_port_ids = _rows_at(1)
        rem_port_descs = _rows_at(2)
        rem_chassis_ids = _rows_at(3)
        rem_chassis_subtypes = _rows_at(4)
        rem_sys_descs = _rows_at(5)
        rem_man_addrs = _rows_at(6)
        loc_port_ids = dict(_rows_at(7))
        if_names = dict(_rows_at(8))
        rem_port_id_subtypes = _rows_at(9)

        sys_name_map = { _parse_lldp_suffix(s): v for s, v in rem_sys_names }
        port_id_map = { _parse_lldp_suffix(s): v for s, v in rem_port_ids }
        port_desc_map = { _parse_lldp_suffix(s): v for s, v in rem_port_descs }
        chassis_id_map = { _parse_lldp_suffix(s): v for s, v in rem_chassis_ids }
        chassis_subtype_map = { _parse_lldp_suffix(s): v for s, v in rem_chassis_subtypes }
        port_id_subtype_map = { _parse_lldp_suffix(s): v for s, v in rem_port_id_subtypes }
        sys_desc_map = { _parse_lldp_suffix(s): v for s, v in rem_sys_descs }

        def _octets_at(index: int) -> dict[str, bytes]:
            result = results[index]
            if not isinstance(result, list):
                result = getattr(result, 'partial_results', None)
            octets = getattr(result, 'octet_values', None)
            if not isinstance(octets, Mapping):
                return {}
            return {
                str(suffix): bytes(value)
                for suffix, value in octets.items()
                if isinstance(value, (bytes, bytearray))
            }

        chassis_octet_values = {
            _parse_lldp_suffix(suffix): value
            for suffix, value in _octets_at(3).items()
        }
        port_id_octet_values = {
            _parse_lldp_suffix(suffix): value
            for suffix, value in _octets_at(1).items()
        }

        def _parse_chassis_subtype(value: Any) -> Optional[int]:
            try:
                return int(str(value).strip())
            except (TypeError, ValueError):
                return None

        def _format_chassis_id(key: tuple[str, str]) -> str:
            raw_value = chassis_octet_values.get(key)
            fallback = chassis_id_map.get(key) or ''
            if raw_value is None:
                return str(fallback).strip()
            if not raw_value:
                return ''
            subtype = _parse_chassis_subtype(chassis_subtype_map.get(key))
            if subtype == 4:
                return raw_value.hex(':')
            try:
                text_value = raw_value.decode('utf-8', errors='strict').strip('\r\n \x00')
            except UnicodeDecodeError:
                return raw_value.hex(':')
            return text_value if text_value and text_value.isprintable() else raw_value.hex(':')

        def _parse_port_id_subtype(value: Any) -> Optional[int]:
            try:
                return int(str(value).strip())
            except (TypeError, ValueError):
                return None

        def _printable_port_id(value: str) -> str:
            candidate = str(value or '').strip()
            return candidate if candidate and all(char.isprintable() for char in candidate) else ''

        def _format_port_id(key: tuple[str, str]) -> tuple[str, int | None, str]:
            """Return an interface label, subtype, and safe evidence for LLDP Port ID.

            IEEE Port ID is an OCTET STRING whose meaning comes from its
            subtype. In particular, subtype 3 is a six-byte MAC address, not
            UTF-8 interface text; a zero byte inside it is valid data.
            """
            subtype = _parse_port_id_subtype(port_id_subtype_map.get(key))
            raw_octets = port_id_octet_values.get(key)
            raw_value = str(port_id_map.get(key) or '')
            evidence = (
                raw_octets.hex(':')
                if raw_octets is not None
                else raw_value if all(char.isprintable() for char in raw_value)
                else raw_value.encode('utf-8', errors='replace').hex(':')
            )

            def usable_description() -> str:
                description = str(port_desc_map.get(key) or '').strip()
                if not description or not all(char.isprintable() for char in description):
                    return ''
                compact = description.replace(':', '').replace('-', '').replace('.', '')
                if compact.isdigit() or (
                    len(compact) == 12
                    and all(char in '0123456789abcdefABCDEF' for char in compact)
                ):
                    return ''
                if re.match(r'^(?:to[-_ ]|uplink|downlink|peer)', description, re.I):
                    return ''
                return description

            # Port ID subtype 3 is a six-octet MAC address. Subtype 4 is a
            # network address; subtype 2 is a component number; subtype 6 is
            # an agent circuit ID. None identifies a remote interface name.
            # Use a readable port description when it looks like an interface.
            if subtype in {2, 3, 4, 6}:
                return usable_description(), subtype, evidence

            if raw_octets is not None:
                try:
                    decoded = raw_octets.decode('utf-8', errors='strict')
                except UnicodeDecodeError:
                    decoded = ''
                if decoded and all(char.isprintable() for char in decoded):
                    return decoded.strip(), subtype, evidence
                return usable_description(), subtype, evidence

            # Older transports may not expose original OCTET STRING bytes.
            # Never allow embedded control characters from their text view to
            # become SQL parameters or topology interface identities.
            if raw_value and all(char.isprintable() for char in raw_value):
                return raw_value.strip(), subtype, evidence
            return usable_description(), subtype, evidence

        # Extract management IP addresses from lldpRemManAddrTable
        # IEEE 802.1AB Index: timeMark.localPortNum.remIndex.manAddrSubtype(1).manAddrLen(4).a.b.c.d
        man_addr_map: dict[Any, str] = {}
        for s, _ in rem_man_addrs:
            parts = s.strip('.').split('.')
            found = False
            for k in range(len(parts) - 5):
                if parts[k] == '1' and parts[k+1] == '4' and len(parts) - (k + 2) == 4:
                    ip_cand = '.'.join(parts[k+2:])
                    if k >= 2:
                        man_addr_map[(parts[k-2], parts[k-1])] = ip_cand
                        man_addr_map[parts[k-2]] = ip_cand
                    found = True
                    break
            if not found and len(parts) >= 4:
                last4 = parts[-4:]
                if all(x.isdigit() and 0 <= int(x) <= 255 for x in last4):
                    ip_cand = '.'.join(last4)
                    if len(parts) >= 6:
                        man_addr_map[(parts[-6], parts[-5])] = ip_cand
                        man_addr_map[parts[-6]] = ip_cand

        all_keys = set(sys_name_map.keys()) | set(port_id_map.keys()) | set(chassis_id_map.keys())
        chassis_value_map = {key: _format_chassis_id(key) for key in all_keys}
        for key in all_keys:
            loc_port_num, rem_idx = key
            loc_port = loc_port_ids.get(loc_port_num) or if_names.get(loc_port_num) or f"Port-{loc_port_num}"
            raw_peer_name = sys_name_map.get(key) or chassis_value_map.get(key) or ''
            peer_name = _clean_host(raw_peer_name)
            if not peer_name:
                continue

            r_desc = _printable_port_id(port_desc_map.get(key) or '')
            r_id, port_id_subtype, port_id_evidence = _format_port_id(key)

            def _is_mac_or_pure_number(val: str) -> bool:
                if not val:
                    return True
                cleaned = val.replace(':', '').replace('-', '').replace('.', '')
                if cleaned.isdigit():
                    return True
                if len(cleaned) == 12 and all(c in '0123456789abcdefABCDEF' for c in cleaned):
                    return True
                return False

            if port_id_subtype in {2, 3, 4, 6}:
                # _format_port_id has already replaced these non-interface
                # identifiers with a usable description or an empty value.
                remote_port = r_id
            elif r_id and not _is_mac_or_pure_number(r_id):
                remote_port = r_id
            elif r_desc and not _is_mac_or_pure_number(r_desc) and not re.match(r'^(?:to[-_ ]|uplink|downlink|peer)', r_desc, re.I):
                remote_port = r_desc
            else:
                remote_port = ''

            sys_desc = sys_desc_map.get(key) or ''
            chassis_val = chassis_value_map.get(key) or ''
            mgmt_ip = man_addr_map.get(key) or man_addr_map.get(loc_port_num) or ''

            neighbors.append({
                'protocol': 'lldp',
                'local_interface': loc_port,
                'neighbor_name': peer_name,
                'neighbor_interface': remote_port,
                'neighbor_port_id_subtype': port_id_subtype,
                'neighbor_port_id': port_id_evidence,
                'mgmt_address': mgmt_ip,
                'chassis_id': chassis_val,
                'neighbor_platform': sys_desc,
                'system_description': sys_desc,
            })
    except Exception as exc:
        logger.debug("SNMP LLDP walk encounter error on %s (%s)", ip, type(exc).__name__)

    if walk_errors or truncated_oids:
        error_types = ','.join(sorted({type(error).__name__ for error in walk_errors}))
        if not truncated_oids:
            # Keep the established machine-readable error suffix unchanged for
            # ordinary walk failures; row-limit details are additive only for
            # the new truncation condition.
            anomaly_detail = error_types or 'unknown'
        else:
            anomaly_parts: list[str] = []
            if error_types:
                anomaly_parts.append(f'error_types={error_types}')
            anomaly_parts.append('row_limit_exceeded:' + ','.join(truncated_oids))
            anomaly_detail = ':'.join(anomaly_parts)
        if neighbors:
            logger.warning(
                'Using %d SNMP LLDP neighbor(s) from partial MIB data on %s; '
                'the topology snapshot will be merged without aging old links (%s)',
                len(neighbors), ip, anomaly_detail,
            )
            return _SnmpLLDPBatch(
                neighbors,
                'partial',
                truncated_oids=truncated_oids,
                max_rows=max_rows,
            )
        failure_scope = (
            'all_mib_walks_failed'
            if walk_errors and len(walk_errors) == len(results)
            else 'partial_mib_walks_failed'
            if walk_errors
            else 'row_limit_exceeded'
        )
        raise RuntimeError(f'snmp_lldp_walk_failed:{failure_scope}:{anomaly_detail}')

    return _SnmpLLDPBatch(neighbors, 'success', max_rows=max_rows)


async def collect_interface_inventory(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    interface_config: Mapping[str, Any] | None = None,
    *,
    version: str = '2c',
) -> SnmpInterfaceResult:
    """Read only interface names and IF-MIB indexes for a device inventory refresh."""
    version_key = _normalize_snmp_version(version)
    config = normalize_interface_config(interface_config) if interface_config else dict(DEFAULT_INTERFACE_CONFIG)
    if not config.get('enabled', True):
        return SnmpInterfaceResult([], collection_status="disabled")

    walk_results: dict[str, SnmpWalkResult] = {}
    deadline = _time.monotonic() + INTERFACE_INVENTORY_TOTAL_TIMEOUT_SECONDS
    # Device/model-scoped override of Walk capacity (doc ch.5.2/P1-01); falls
    # back to today's hardcoded safe defaults when no profile override exists.
    walk_capacity = resolve_walk_capacity(config)

    async def _identity_walk(oid: str) -> SnmpWalkResult:
        if not oid:
            return SnmpWalkResult([], status="skipped", complete=True, reason_code="not_configured")
        walk_started = _time.monotonic()
        remaining = deadline - _time.monotonic()
        if remaining <= 0:
            result = SnmpWalkResult(
                [], status="timeout", complete=False,
                reason_code="collection_budget_exhausted", oid=oid,
            )
        else:
            try:
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk(
                        ip, community, oid, port,
                        timeout=walk_capacity['walk_timeout_seconds'],
                        max_repetitions=walk_capacity['max_repetitions'],
                        max_rows=walk_capacity['max_rows'],
                        version=version_key,
                    ),
                    timeout=remaining,
                )
                result = _as_snmp_walk_result(rows, oid)
            except asyncio.TimeoutError:
                result = SnmpWalkResult([], status="timeout", complete=False, reason_code="timeout", oid=oid)
            except Exception as exc:
                result = SnmpWalkResult(
                    [],
                    status=_snmp_walk_failure_status(type(exc).__name__),
                    complete=False,
                    reason_code=type(exc).__name__.strip().lower(),
                    oid=oid,
                )
        result = _finalize_snmp_walk_result(result, oid, started_at=walk_started)
        walk_results[oid] = result
        return result

    name_oid = config.get('if_name_oid') or ''
    name_walk = await _identity_walk(name_oid)
    name_rows = name_walk
    if (
        not name_rows
        and config.get('if_descr_oid')
        and (
            not name_oid
            or (
                walk_results.get(name_oid) is not None
                and walk_results[name_oid].status in {"complete_empty", "unsupported"}
            )
        )
    ):
        name_oid = config['if_descr_oid']
        name_walk = await _identity_walk(name_oid)
        name_rows = name_walk

    interfaces: list[dict[str, Any]] = []
    for raw_index, raw_name in name_rows:
        name = str(raw_name or '').strip()
        try:
            if_index = int(raw_index)
        except (TypeError, ValueError, OverflowError):
            continue
        if name and if_index > 0:
            interfaces.append({
                'name': name,
                'if_index': if_index,
                'status': 'unknown',
                'admin_status': 'unknown',
                'description': '',
            })
    observed_interface_count = len({iface['if_index'] for iface in interfaces})

    # ifNumber.0 is an independent count *reference* (doc ch.4.1/4.2) -- a
    # failed/unsupported read must never block the identity walk above, and
    # must never be coerced into an expected count of 0.
    remaining = deadline - _time.monotonic()
    if remaining <= 0:
        if_number_reading: dict[str, Any] = {
            'status': 'timeout', 'value': None, 'raw': None, 'error': 'collection_budget_exhausted',
        }
    else:
        try:
            if_number_reading = await asyncio.wait_for(
                _read_if_number(ip, community, port, version_key), timeout=remaining,
            )
        except asyncio.TimeoutError:
            if_number_reading = {'status': 'timeout', 'value': None, 'raw': None, 'error': 'timeout'}
    expected_interface_count = (
        if_number_reading['value'] if if_number_reading['status'] == 'ok' else None
    )

    # Some agents expose a partial ifName column while ifDescr still contains
    # the complete IF-MIB index set. When ifNumber proves that ifName is short,
    # walk ifDescr and fill only missing indexes; preserve ifName as the
    # preferred label wherever both columns returned the same index.
    descr_oid = str(config.get('if_descr_oid') or '').strip()
    recovery_oid = ''
    if_descr_recovery: SnmpWalkResult | None = None
    if (
        descr_oid
        and descr_oid != name_oid
        and expected_interface_count is not None
        and (observed_interface_count < expected_interface_count or not name_walk.complete)
    ):
        recovery_oid = descr_oid
        if_descr_recovery = await _identity_walk(recovery_oid)
        known_ifindices = {iface['if_index'] for iface in interfaces}
        for raw_index, raw_name in if_descr_recovery:
            name = str(raw_name or '').strip()
            try:
                if_index = int(raw_index)
            except (TypeError, ValueError, OverflowError):
                continue
            if name and if_index > 0 and if_index not in known_ifindices:
                interfaces.append({
                    'name': name,
                    'if_index': if_index,
                    'status': 'unknown',
                    'admin_status': 'unknown',
                    'description': '',
                })
                known_ifindices.add(if_index)
        observed_interface_count = len(known_ifindices)

    # P2-01 (doc ch.2.4): classify the merged identity snapshot into the
    # independent physical/logical/unknown buckets. Unrecognized names stay
    # explicit instead of being silently folded into the physical count.
    from services.normalizers.common import classify_interface_category
    physical_interface_count = 0
    logical_interface_count = 0
    unknown_interface_count = 0
    for iface in interfaces:
        category = classify_interface_category(iface['name'])
        if category == 'physical':
            physical_interface_count += 1
        elif category == 'logical':
            logical_interface_count += 1
        else:
            unknown_interface_count += 1

    incomplete_oids = [
        oid for oid, result in walk_results.items()
        if not result.complete
    ]
    required_identity_oid = recovery_oid or name_oid
    required_incomplete_oids = [
        required_identity_oid
    ] if required_identity_oid and (
        required_identity_oid not in walk_results or not walk_results[required_identity_oid].complete
    ) else []
    incomplete_status = _uniform_walk_failure_status(walk_results, required_incomplete_oids)
    collection_status = (
        incomplete_status if required_incomplete_oids and not interfaces and incomplete_status
        else 'partial' if required_incomplete_oids
        else 'empty_unverified' if not interfaces
        else 'success'
    )
    # P0-03 cross-validation (doc ch.4.2/4.3): this endpoint deliberately
    # walks only the identity table (ifName/ifDescr) to stay lean for an
    # on-demand inventory refresh -- it does not also walk ifAdminStatus/
    # ifOperStatus. With a single table there is nothing for it to disagree
    # with, so index_sets_consistent is trivially true; this call keeps that
    # fact explicit and traceable instead of leaving it implicit, and gives
    # determine_coverage_status() the same evidence it would get from any
    # other caller. Callers that *do* have independent admin/oper ifIndex
    # sets (e.g. collect_interface_status_data, _collect_interface_data_uncached)
    # must call _cross_validate_interface_indices() themselves with their own
    # three sets -- this function has no way to fabricate evidence it never
    # collected.
    name_ifindex_set = {iface['if_index'] for iface in interfaces}
    cross_validation = _cross_validate_interface_indices(
        name_ifindex_set, name_ifindex_set, name_ifindex_set,
    )
    result = SnmpInterfaceResult(
        interfaces,
        collection_status=collection_status,
        incomplete_oids=incomplete_oids,
        required_incomplete_oids=required_incomplete_oids,
        optional_incomplete_oids=[
            oid for oid in incomplete_oids if oid not in required_incomplete_oids
        ],
        truncated_oids=[
            oid for oid, result in walk_results.items() if result.truncated
        ],
        walk_results=walk_results,
        expected_interface_count=expected_interface_count,
        observed_interface_count=observed_interface_count,
        physical_interface_count=physical_interface_count,
        logical_interface_count=logical_interface_count,
        unknown_interface_count=unknown_interface_count,
        missing_ifindices=cross_validation["missing_ifindices"],
        unexpected_ifindices=cross_validation["unexpected_ifindices"],
    )
    # P1-07 (doc ch.9.1): low-cardinality coverage outcome counter only.
    SNMP_OBSERVABILITY.record_interface_coverage(result.coverage_status)
    return result


async def collect_interface_data(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    interface_config: Mapping[str, Any] | None = None,
    *,
    template_only: bool = False,
    version: str = '2c',
    cache_scope: str | Mapping[str, Any] | None = None,
) -> list[dict]:
    """Collect IF-MIB rows through a scope-aware cache and single-flight gate."""
    if template_only and not interface_config:
        return []
    version_key = _normalize_snmp_version(version)
    config = normalize_interface_config(interface_config) if interface_config else dict(DEFAULT_INTERFACE_CONFIG)
    if not config.get('enabled', True):
        return SnmpInterfaceResult([], collection_status="disabled")
    cache_key = _interface_result_cache_key(
        ip,
        community,
        port,
        version_key,
        template_only,
        config,
        cache_scope,
    )
    cached = _get_result_cache(cache_key)
    if cached is not None:
        return cached

    async def collect_once():
        started_at = datetime.now(timezone.utc)
        result = await _collect_interface_data_uncached(
            ip,
            community,
            port,
            interface_config,
            template_only=template_only,
            version=version_key,
        )
        if isinstance(result, SnmpInterfaceResult):
            result.collection_started_at = started_at
            result.collection_finished_at = datetime.now(timezone.utc)
        return result

    return await _collect_interface_single_flight(
        cache_key,
        _interface_cache_device_token(cache_scope),
        collect_once,
    )


async def _collect_interface_data_uncached(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    interface_config: Mapping[str, Any] | None = None,
    *,
    template_only: bool = False,
    version: str = '2c',
) -> list[dict]:
    """
    Collect interface table via standard IF-MIB (works for all vendors).
    Returns: [{ name, status, speed_mbps, in_octets, out_octets, description }, ...]

    Performance: after obtaining interface index (ifName), all remaining OID
    walks are issued in parallel via asyncio.gather to reduce per-device
    collection latency. Uses GetBulk to drastically reduce UDP packets.
    """
    if template_only and not interface_config:
        return []
    version_key = _normalize_snmp_version(version)
    config = normalize_interface_config(interface_config) if interface_config else dict(DEFAULT_INTERFACE_CONFIG)
    if not config.get('enabled', True):
        return SnmpInterfaceResult([], collection_status="disabled")

    collection_deadline = _time.monotonic() + INTERFACE_DATA_TOTAL_TIMEOUT_SECONDS
    version_kwargs = {} if version_key == '2c' else {'version': version_key}
    interfaces = {}
    walk_results: dict[str, SnmpWalkResult] = {}
    identity_oid = config.get('if_name_oid') or ''
    legacy_fallback_attempted = False

    def _record_walk(oid: str, rows: Any) -> SnmpWalkResult:
        result = _as_snmp_walk_result(rows, oid)
        if oid:
            walk_results[oid] = result
        return result

    try:
        async def _walk(oid: str):
            if not oid:
                return SnmpWalkResult(
                    [],
                    status="skipped",
                    complete=True,
                    reason_code="not_configured",
                )
            remaining = collection_deadline - _time.monotonic()
            if remaining <= 0:
                return _record_walk(oid, SnmpWalkResult(
                    [], status="timeout", complete=False,
                    reason_code="collection_budget_exhausted", oid=oid,
                ))
            try:
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk(ip, community, oid, port, **version_kwargs), timeout=remaining,
                )
            except asyncio.TimeoutError:
                rows = SnmpWalkResult([], status="timeout", complete=False, reason_code="timeout", oid=oid)
            except Exception as exc:
                rows = SnmpWalkResult(
                    [],
                    status=_snmp_walk_failure_status(type(exc).__name__),
                    complete=False,
                    reason_code=type(exc).__name__.strip().lower(),
                    oid=oid,
                )
            return _record_walk(oid, rows)

        async def _typed_walk(oid: str):
            if not oid:
                return SnmpWalkResult(
                    [],
                    status="skipped",
                    complete=True,
                    reason_code="not_configured",
                )
            remaining = collection_deadline - _time.monotonic()
            if remaining <= 0:
                return _record_walk(oid, SnmpWalkResult(
                    [], status="timeout", complete=False,
                    reason_code="collection_budget_exhausted", oid=oid,
                ))
            try:
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk_typed(ip, community, oid, port, **version_kwargs), timeout=remaining,
                )
            except asyncio.TimeoutError:
                rows = SnmpWalkResult([], status="timeout", complete=False, reason_code="timeout", oid=oid)
            except Exception as exc:
                rows = SnmpWalkResult(
                    [],
                    status=_snmp_walk_failure_status(type(exc).__name__),
                    complete=False,
                    reason_code=type(exc).__name__.strip().lower(),
                    oid=oid,
                )
            return _record_walk(oid, rows)

        async def _get_with_budget(oid: str):
            remaining = collection_deadline - _time.monotonic()
            if not oid or remaining <= 0:
                return None
            try:
                return await asyncio.wait_for(
                    _snmp_get_versioned(ip, community, oid, port, version_key), timeout=remaining,
                )
            except Exception:
                return None

        def _record_interface_names(rows: Any) -> bool:
            for raw_index, raw_name in rows or []:
                try:
                    if_index = int(str(raw_index).strip('.'))
                except (TypeError, ValueError, OverflowError):
                    continue
                name = _snmp_text_value(raw_name)
                if if_index > 0 and name:
                    interfaces[str(if_index)] = {'name': name, 'index': str(if_index)}
            return bool(interfaces)

        discontinuity_oid = config.get('if_counter_discontinuity_time_oid') or (
            '' if template_only else IF_COUNTER_DISCONTINUITY_TIME
        )

        # Step 1: ifName (preferred) or ifDescr — must be first to build index
        name_rows = await _walk(config['if_name_oid'])
        has_valid_names = _record_interface_names(name_rows)
        name_result = walk_results.get(identity_oid)
        if (
            not has_valid_names
            and name_result is not None
            and name_result.status in {"complete_empty", "unsupported"}
        ):
            identity_oid = config['if_descr_oid']
            name_rows = await _walk(identity_oid)
            has_valid_names = _record_interface_names(name_rows)

        if not has_valid_names:
            incomplete_oids = [
                oid for oid, walk_result in walk_results.items()
                if not walk_result.complete
            ]
            required_incomplete_oids = (
                [identity_oid]
                if identity_oid and (
                    identity_oid not in walk_results or not walk_results[identity_oid].complete
                )
                else []
            )
            collection_status = (
                _uniform_walk_failure_status(walk_results, required_incomplete_oids) or 'partial'
                if required_incomplete_oids
                else 'empty_unverified'
            )
            result = SnmpInterfaceResult(
                [],
                collection_status=collection_status,
                incomplete_oids=incomplete_oids,
                required_incomplete_oids=required_incomplete_oids,
                optional_incomplete_oids=[
                    oid for oid in incomplete_oids if oid not in required_incomplete_oids
                ],
                truncated_oids=[oid for oid, walk_result in walk_results.items() if walk_result.truncated],
                walk_results=walk_results,
            )
            return result

        # Step 2: Parallel fetch of all independent OIDs using GetBulk
        (status_rows, admin_status_rows, hspeed_rows, speed_rows,
         hc_in_rows, hc_out_rows, alias_rows,
         in_err_rows, out_err_rows, in_disc_rows, out_disc_rows,
         in_ucast_rows, out_ucast_rows,
         hc_in_ucast_rows, hc_in_multicast_rows, hc_in_broadcast_rows,
         hc_out_ucast_rows, hc_out_multicast_rows, hc_out_broadcast_rows,
         hc_fcs_rows, hc_frame_too_long_rows, hc_mac_rx_rows, hc_symbol_rows,
         fcs32_rows,
         sys_uptime_raw, lc_rows, discontinuity_rows) = await asyncio.gather(
            _walk(config['if_oper_status_oid']),
            _walk(config.get('if_admin_status_oid') or IF_ADMIN_STATUS),
            _walk(config['if_high_speed_oid']),
            _walk(config['if_speed_oid']),
            _typed_walk(config['if_hc_in_octets_oid']) if config['counter_mode'] in {'auto', '64'} else asyncio.sleep(0, result=[]),
            _typed_walk(config['if_hc_out_octets_oid']) if config['counter_mode'] in {'auto', '64'} else asyncio.sleep(0, result=[]),
            _walk(config['if_alias_oid']),
            _walk(config['if_in_errors_oid']),
            _walk(config['if_out_errors_oid']),
            _walk(config['if_in_discards_oid']),
            _walk(config['if_out_discards_oid']),
            _walk(config['if_in_ucast_oid']),
            _walk(config['if_out_ucast_oid']),
            _typed_walk(config['if_hc_in_ucast_pkts_oid']),
            _typed_walk(config['if_hc_in_multicast_pkts_oid']),
            _typed_walk(config['if_hc_in_broadcast_pkts_oid']),
            _typed_walk(config['if_hc_out_ucast_pkts_oid']),
            _typed_walk(config['if_hc_out_multicast_pkts_oid']),
            _typed_walk(config['if_hc_out_broadcast_pkts_oid']),
            _walk(config['dot3_hc_fcs_errors_oid']),
            _walk(config['dot3_hc_frame_too_long_oid']),
            _walk(config['dot3_hc_internal_mac_rx_errors_oid']),
            _walk(config['dot3_hc_symbol_errors_oid']),
            _walk(config['dot3_fcs_errors_oid']),
            _get_with_budget(config.get('sys_uptime_oid', '')),
            _walk(config['if_last_change_oid']),
            _walk(discontinuity_oid),
        )

        # IF-HC-MIB is semantically Counter64 and IF-MIB is Counter32.  Do
        # not infer width from the magnitude of a value and do not mix one
        # direction's 64-bit counter with the other direction's 32-bit value.
        def _counter_rows(rows, expected_bits: int) -> list[tuple[str, int]]:
            values: list[tuple[str, int]] = []
            for idx, value in rows:
                if value.snmp_type != 'counter' or value.counter_bits != expected_bits:
                    continue
                number = parse_counter_value(value.number, expected_bits)
                if number is not None:
                    values.append((str(idx), number))
            return values

        hc_in_valid = _counter_rows(hc_in_rows, 64)
        hc_out_valid = _counter_rows(hc_out_rows, 64)
        hc_in_map = dict(hc_in_valid)
        hc_out_map = dict(hc_out_valid)
        hc_pair_indices = set(hc_in_map).intersection(hc_out_map)

        def _typed_counter_map(rows, expected_bits: int = 64) -> dict[str, int]:
            values: dict[str, int] = {}
            for idx, value in rows:
                if not isinstance(value, SnmpTypedValue):
                    continue
                if value.snmp_type != 'counter' or value.counter_bits != expected_bits or value.number is None:
                    continue
                number = parse_counter_value(value.number, expected_bits)
                if number is not None:
                    values[str(idx)] = number
            return values

        def _numeric_counter_map(rows, expected_bits: int) -> dict[str, int]:
            values: dict[str, int] = {}
            for idx, raw in rows:
                number = parse_counter_value(raw, expected_bits)
                if number is not None:
                    values[str(idx)] = number
            return values

        # Prefer the documented Counter64 packet counters and retain the old
        # IF-MIB unicast counters only as a per-interface compatibility
        # fallback for agents that do not expose ifHC*Pkts.
        hc_in_ucast_map = _typed_counter_map(hc_in_ucast_rows)
        hc_in_multicast_map = _typed_counter_map(hc_in_multicast_rows)
        hc_in_broadcast_map = _typed_counter_map(hc_in_broadcast_rows)
        hc_out_ucast_map = _typed_counter_map(hc_out_ucast_rows)
        hc_out_multicast_map = _typed_counter_map(hc_out_multicast_rows)
        hc_out_broadcast_map = _typed_counter_map(hc_out_broadcast_rows)
        legacy_in_ucast_map = _numeric_counter_map(in_ucast_rows, 32)
        legacy_out_ucast_map = _numeric_counter_map(out_ucast_rows, 32)
        fcs_map = _numeric_counter_map(hc_fcs_rows, 64)
        fcs32_map = _numeric_counter_map(fcs32_rows, 32)
        frame_too_long_map = _numeric_counter_map(hc_frame_too_long_rows, 64)
        mac_rx_map = _numeric_counter_map(hc_mac_rx_rows, 64)
        symbol_map = _numeric_counter_map(hc_symbol_rows, 64)
        discontinuity_map = _numeric_counter_map(discontinuity_rows, 32)

        legacy_in_valid: list[tuple[str, str]] = []
        legacy_out_valid: list[tuple[str, str]] = []
        if config['counter_mode'] in {'auto', '32'} and set(interfaces) - hc_pair_indices:
            legacy_fallback_attempted = True
            fb_in, fb_out = await asyncio.gather(
                _typed_walk(config['if_in_octets_oid']),
                _typed_walk(config['if_out_octets_oid']),
            )
            legacy_in_valid = _counter_rows(fb_in, 32)
            legacy_out_valid = _counter_rows(fb_out, 32)
        legacy_in_map = dict(legacy_in_valid)
        legacy_out_map = dict(legacy_out_valid)

        # ── Apply collected data to interfaces dict ──

        # ifOperStatus
        for idx, val in status_rows:
            if idx in interfaces:
                interfaces[idx]['status'] = _interface_status_from_if_mib(val)
                interfaces[idx]['oper_status_code'] = _interface_status_code_from_if_mib(val)
                interfaces[idx]['oper_status_quality'] = _interface_status_quality_from_if_mib(val)

        # ifAdminStatus
        for idx, val in admin_status_rows:
            if idx in interfaces:
                interfaces[idx]['admin_status'] = _interface_admin_status_from_if_mib(val)
                interfaces[idx]['admin_status_code'] = _interface_status_code_from_if_mib(val)
                interfaces[idx]['admin_status_quality'] = _interface_status_quality_from_if_mib(
                    val, admin=True,
                )

        # P0-03 cross-validation (doc ch.4.2/4.3): compare ifIndex sets across
        # the identity (ifName/ifDescr), ifAdminStatus and ifOperStatus tables
        # *before* the loops above silently drop any admin/oper row whose
        # index is absent from the identity table. A walk that "completes"
        # at the protocol level for all three tables does not by itself
        # prove they describe the same interface set.
        def _ifindex_set_from_rows(rows: Any) -> set[int]:
            parsed: set[int] = set()
            for raw_idx, _value in rows:
                try:
                    parsed_idx = int(str(raw_idx).strip('.'))
                except (TypeError, ValueError, OverflowError):
                    continue
                if parsed_idx > 0:
                    parsed.add(parsed_idx)
            return parsed

        identity_ifindex_set = {int(idx) for idx in interfaces if str(idx).lstrip('-').isdigit()}
        oper_ifindex_set = _ifindex_set_from_rows(status_rows)
        admin_ifindex_set = _ifindex_set_from_rows(admin_status_rows)
        cross_validation = _cross_validate_interface_indices(
            identity_ifindex_set, admin_ifindex_set, oper_ifindex_set,
        )

        for idx, iface in interfaces.items():
            if 'admin_status' not in iface:
                iface['admin_status'] = 'unknown'
                iface['admin_status_code'] = None
                iface['admin_status_quality'] = 'not_collected'
            if 'status' not in iface:
                iface['status'] = 'unknown'
                iface['oper_status_code'] = None
                iface['oper_status_quality'] = 'not_collected'

        # Speed
        speed_map = {idx: int(val) // 1_000_000 for idx, val in speed_rows if val.isdigit()}
        for idx, val in hspeed_rows:
            if idx in interfaces and val.isdigit():
                hs = int(val)
                interfaces[idx]['speed_mbps'] = hs if hs > 0 else speed_map.get(idx, hs)
                interfaces[idx]['speed_quality'] = 'observed'
        for idx, spd in speed_map.items():
            if idx in interfaces and 'speed_mbps' not in interfaces[idx]:
                interfaces[idx]['speed_mbps'] = spd
                interfaces[idx]['speed_quality'] = 'observed'

        # Octets: select one common width per interface.
        for idx in interfaces:
            if config['counter_mode'] in {'auto', '64'} and idx in hc_pair_indices:
                in_value = int(hc_in_map[idx])
                out_value = int(hc_out_map[idx])
                interfaces[idx]['in_octets_hc'] = in_value
                interfaces[idx]['out_octets_hc'] = out_value
                interfaces[idx]['in_octets'] = in_value
                interfaces[idx]['out_octets'] = out_value
                interfaces[idx]['counter_width'] = 64
            elif config['counter_mode'] in {'auto', '32'} and idx in legacy_in_map and idx in legacy_out_map:
                interfaces[idx]['in_octets'] = int(legacy_in_map[idx])
                interfaces[idx]['out_octets'] = int(legacy_out_map[idx])
                interfaces[idx]['counter_width'] = 32

        # Alias
        for idx, val in alias_rows:
            if idx in interfaces:
                interfaces[idx]['description'] = val

        # Error / discard / unicast counters
        for oid_name, rows in [
            ('in_errors', in_err_rows), ('out_errors', out_err_rows),
            ('in_discards', in_disc_rows), ('out_discards', out_disc_rows),
        ]:
            for idx, val in rows:
                number = parse_counter_value(val, 32)
                if idx in interfaces and number is not None:
                    interfaces[idx][oid_name] = number

        # Packet counters are kept individually. A direction total is only
        # complete when unicast, multicast, and broadcast were all observed;
        # partial classes remain visible without being presented as a total.
        for idx in interfaces:
            in_ucast = hc_in_ucast_map.get(idx, legacy_in_ucast_map.get(idx))
            out_ucast = hc_out_ucast_map.get(idx, legacy_out_ucast_map.get(idx))
            in_multicast = hc_in_multicast_map.get(idx)
            in_broadcast = hc_in_broadcast_map.get(idx)
            out_multicast = hc_out_multicast_map.get(idx)
            out_broadcast = hc_out_broadcast_map.get(idx)
            in_components = (in_ucast, in_multicast, in_broadcast)
            out_components = (out_ucast, out_multicast, out_broadcast)
            if in_ucast is not None:
                interfaces[idx]['in_ucast_pkts'] = in_ucast
            if out_ucast is not None:
                interfaces[idx]['out_ucast_pkts'] = out_ucast
            if in_multicast is not None:
                interfaces[idx]['in_multicast_pkts'] = in_multicast
            if in_broadcast is not None:
                interfaces[idx]['in_broadcast_pkts'] = in_broadcast
            if out_multicast is not None:
                interfaces[idx]['out_multicast_pkts'] = out_multicast
            if out_broadcast is not None:
                interfaces[idx]['out_broadcast_pkts'] = out_broadcast
            if all(value is not None for value in in_components):
                interfaces[idx]['in_packets_total'] = sum(in_components)
                interfaces[idx]['in_packet_counter_quality'] = 'complete'
            elif in_ucast is not None and in_multicast is None and in_broadcast is None:
                interfaces[idx]['in_packet_counter_quality'] = 'partial_unicast_only'
            elif any(value is not None for value in in_components):
                interfaces[idx]['in_packet_counter_quality'] = 'partial'
            else:
                interfaces[idx]['in_packet_counter_quality'] = 'not_collected'
            if all(value is not None for value in out_components):
                interfaces[idx]['out_packets_total'] = sum(out_components)
                interfaces[idx]['out_packet_counter_quality'] = 'complete'
            elif out_ucast is not None and out_multicast is None and out_broadcast is None:
                interfaces[idx]['out_packet_counter_quality'] = 'partial_unicast_only'
            elif any(value is not None for value in out_components):
                interfaces[idx]['out_packet_counter_quality'] = 'partial'
            else:
                interfaces[idx]['out_packet_counter_quality'] = 'not_collected'

            in_sources = []
            if in_ucast is not None:
                in_sources.append('ifHCInUcastPkts' if idx in hc_in_ucast_map else 'ifInUcastPkts')
            if in_multicast is not None:
                in_sources.append('ifHCInMulticastPkts')
            if in_broadcast is not None:
                in_sources.append('ifHCInBroadcastPkts')
            out_sources = []
            if out_ucast is not None:
                out_sources.append('ifHCOutUcastPkts' if idx in hc_out_ucast_map else 'ifOutUcastPkts')
            if out_multicast is not None:
                out_sources.append('ifHCOutMulticastPkts')
            if out_broadcast is not None:
                out_sources.append('ifHCOutBroadcastPkts')
            in_source = '+'.join(in_sources) or 'not_collected'
            out_source = '+'.join(out_sources) or 'not_collected'
            interfaces[idx]['in_packet_counter_source'] = in_source
            interfaces[idx]['out_packet_counter_source'] = out_source
            if (
                interfaces[idx]['in_packet_counter_quality'] == 'complete'
                and interfaces[idx]['out_packet_counter_quality'] == 'complete'
                and all(source.startswith('ifHC') for source in in_sources + out_sources)
            ):
                interfaces[idx]['packet_counter_source'] = 'ifHCIn/Out{Ucast,Multicast,Broadcast}Pkts'
            elif in_source == out_source:
                interfaces[idx]['packet_counter_source'] = in_source
            elif in_source == 'not_collected' and out_source == 'not_collected':
                interfaces[idx]['packet_counter_source'] = 'not_collected'
            else:
                interfaces[idx]['packet_counter_source'] = 'mixed'

            if idx in fcs_map:
                interfaces[idx]['fcs_errors'] = fcs_map[idx]
                interfaces[idx]['fcs_source'] = 'dot3HCStatsFCSErrors'
            elif idx in fcs32_map:
                interfaces[idx]['fcs_errors'] = fcs32_map[idx]
                interfaces[idx]['fcs_source'] = 'dot3StatsFCSErrors'
            if idx in frame_too_long_map:
                interfaces[idx]['frame_too_long_errors'] = frame_too_long_map[idx]
            if idx in mac_rx_map:
                interfaces[idx]['mac_rx_errors'] = mac_rx_map[idx]
            if idx in symbol_map:
                interfaces[idx]['symbol_errors'] = symbol_map[idx]
            if idx in discontinuity_map:
                interfaces[idx]['counter_discontinuity_time'] = discontinuity_map[idx]

        # Keep every numeric value returned by the device.  Some agents expose
        # vendor-specific or placeholder-looking values for physical
        # interfaces; the monitoring view must not replace those returned
        # values with zero or an "unavailable" marker.
        for data in interfaces.values():
            if data.get('counter_width') in (32, 64):
                data['counter_quality'] = (
                    'hc64_typed' if data.get('counter_width') == 64 else 'legacy32_typed'
                )
                data['counter_discontinuity_quality'] = (
                    'observed' if data.get('counter_discontinuity_time') is not None else 'unknown'
                )

        # A valid ASN.1 Counter64 type does not guarantee valid telemetry.  A
        # few Comware SNMP agents/views return one identical non-zero pair for
        # every physical port while the aggregate row has a different value.
        # Preserve those raw counters, but tag them so health scoring does not
        # turn an agent/view defect into a false interface-error alarm.
        def _is_virtual_or_aggregate(name: object) -> bool:
            lowered = str(name or '').strip().casefold()
            return (
                not lowered
                or lowered.startswith(('lo', 'loopback', 'inloopback', 'vl', 'vlan', 'tu', 'tunnel'))
                or 'tunnel' in lowered
                or any(skip in lowered for skip in ('null', 'nu0', 'unrouted', 'stack', 'cpu', 'async', 'voip', 'vo0'))
                or any(token in lowered for token in ('bridge-aggregation', 'route-aggregation', 'eth-trunk', 'port-channel', 'portchannel', 'lag'))
            )

        physical_counter_rows = [
            data for data in interfaces.values()
            if data.get('counter_width') in (32, 64)
            and not _is_virtual_or_aggregate(data.get('name'))
            and data.get('in_octets') is not None
            and data.get('out_octets') is not None
        ]
        if len(physical_counter_rows) >= 3:
            in_values = {int(data['in_octets']) for data in physical_counter_rows}
            out_values = {int(data['out_octets']) for data in physical_counter_rows}
            if len(in_values) == 1 and len(out_values) == 1:
                in_value = next(iter(in_values))
                out_value = next(iter(out_values))
                if in_value > 0 and out_value > 0:
                    reason = (
                        'SNMP returned the same non-zero byte counter for '
                        f'{len(physical_counter_rows)} physical interfaces '
                        f'(IN={in_value}, OUT={out_value}); raw values are preserved '
                        'but should be checked against the device SNMP view.'
                    )
                    for data in physical_counter_rows:
                        data['counter_quality'] = 'suspicious_uniform'
                        data['counter_quality_reason'] = reason

        # ifLastChange
        sys_uptime_hs = int(sys_uptime_raw) if sys_uptime_raw and sys_uptime_raw.isdigit() else 0
        for idx, val in lc_rows:
            if idx in interfaces and val.isdigit():
                lc_hs = int(val)
                # ifLastChange=0 does not prove the interface has remained
                # stable for the full device uptime; keep its duration unknown.
                if sys_uptime_hs > 0 and 0 < lc_hs <= sys_uptime_hs:
                    secs_ago = (sys_uptime_hs - lc_hs) // 100
                    interfaces[idx]['last_change_secs'] = secs_ago
        if sys_uptime_hs > 0:
            for data in interfaces.values():
                data['device_uptime_cs'] = sys_uptime_hs

    except Exception as e:
        logger.warning(f"SNMP interface collection failed for {ip}: {e}")

    # Filter: skip virtual interfaces (loopback, vlan, tunnel, null, etc.) to only keep physical interfaces
    result = []
    for data in interfaces.values():
        name = data.get('name', '').lower()
        if (name.startswith('lo') or name.startswith('loopback') or
            name.startswith('inloopback') or
            name.startswith('vl') or name.startswith('vlan') or
            name.startswith('tu') or name.startswith('tunnel') or
            'tunnel' in name or
            any(skip in name for skip in ('null', 'nu0', 'unrouted', 'stack', 'cpu', 'async', 'voip', 'vo0'))):
            continue
        optional_metric_keys = (
            'speed_mbps', 'in_errors', 'out_errors', 'in_discards', 'out_discards',
            'in_ucast_pkts', 'out_ucast_pkts', 'in_multicast_pkts', 'out_multicast_pkts',
            'in_broadcast_pkts', 'out_broadcast_pkts', 'fcs_errors',
            'frame_too_long_errors', 'mac_rx_errors', 'symbol_errors',
        )
        metric_quality = {
            key: 'observed' if data.get(key) is not None else 'not_collected'
            for key in optional_metric_keys
        }
        metric_quality['speed_mbps'] = data.get('speed_quality', metric_quality['speed_mbps'])
        metric_quality['in_packets_total'] = data.get('in_packet_counter_quality', 'not_collected')
        metric_quality['out_packets_total'] = data.get('out_packet_counter_quality', 'not_collected')
        packet_qualities = {
            data.get('in_packet_counter_quality', 'not_collected'),
            data.get('out_packet_counter_quality', 'not_collected'),
        }
        packet_quality = (
            'complete' if packet_qualities == {'complete'}
            else 'not_collected' if packet_qualities == {'not_collected'}
            else 'partial'
        )
        result.append({
            'name': data.get('name', 'Unknown'),
            'if_index': int(data.get('index') or 0) if str(data.get('index') or '').isdigit() else None,
            'status': data.get('status', 'unknown'),
            'oper_status_code': data.get('oper_status_code'),
            'oper_status_quality': data.get('oper_status_quality', 'not_collected'),
            'admin_status': data.get('admin_status', 'unknown'),
            'admin_status_code': data.get('admin_status_code'),
            'admin_status_quality': data.get('admin_status_quality', 'not_collected'),
            'speed_mbps': data.get('speed_mbps'),
            'speed_quality': data.get('speed_quality', 'not_collected'),
            'in_octets': data.get('in_octets') if data.get('counter_width') in (32, 64) else None,
            'out_octets': data.get('out_octets') if data.get('counter_width') in (32, 64) else None,
            'in_octets_hc': data.get('in_octets_hc'),
            'out_octets_hc': data.get('out_octets_hc'),
            'in_octets_32': data.get('in_octets') if data.get('in_octets_hc') is None else None,
            'out_octets_32': data.get('out_octets') if data.get('out_octets_hc') is None else None,
            'counter_width': data.get('counter_width'),
            'counter_source': 'ifHCInOctets/ifHCOutOctets' if data.get('counter_width') == 64 else 'ifInOctets/ifOutOctets' if data.get('counter_width') == 32 else 'not_collected',
            'counter_quality': data.get('counter_quality') or (
                'hc64_typed' if data.get('counter_width') == 64 else
                'legacy32_typed' if data.get('counter_width') == 32 else
                'not_collected'
            ),
             'counter_quality_reason': data.get('counter_quality_reason'),
            'counter_mode': config['counter_mode'],
            'counter_discontinuity_time': data.get('counter_discontinuity_time'),
            'counter_discontinuity_quality': data.get('counter_discontinuity_quality', 'not_collected'),
            'device_uptime_cs': data.get('device_uptime_cs'),
            'description': data.get('description', ''),
            'in_errors': data.get('in_errors'),
            'out_errors': data.get('out_errors'),
            'in_discards': data.get('in_discards'),
            'out_discards': data.get('out_discards'),
            'in_ucast_pkts': data.get('in_ucast_pkts'),
            'out_ucast_pkts': data.get('out_ucast_pkts'),
            'in_multicast_pkts': data.get('in_multicast_pkts'),
            'out_multicast_pkts': data.get('out_multicast_pkts'),
            'in_broadcast_pkts': data.get('in_broadcast_pkts'),
            'out_broadcast_pkts': data.get('out_broadcast_pkts'),
            'in_packets_total': data.get('in_packets_total'),
            'out_packets_total': data.get('out_packets_total'),
            'packet_counter_source': data.get('packet_counter_source', 'not_collected'),
            'in_packet_counter_source': data.get('in_packet_counter_source', 'not_collected'),
            'out_packet_counter_source': data.get('out_packet_counter_source', 'not_collected'),
            'in_packet_counter_quality': data.get('in_packet_counter_quality', 'not_collected'),
            'out_packet_counter_quality': data.get('out_packet_counter_quality', 'not_collected'),
            'packet_counter_quality': packet_quality,
            'metric_quality': metric_quality,
            'fcs_errors': data.get('fcs_errors'),
            'fcs_source': data.get('fcs_source', 'not_collected'),
            'frame_too_long_errors': data.get('frame_too_long_errors'),
            'mac_rx_errors': data.get('mac_rx_errors'),
            'symbol_errors': data.get('symbol_errors'),
            'last_change_secs': data.get('last_change_secs'),
        })

    required_oids = [identity_oid, config.get('if_oper_status_oid') or '']
    if config['counter_mode'] == '64':
        required_oids.extend([
            config['if_hc_in_octets_oid'],
            config['if_hc_out_octets_oid'],
        ])
    elif config['counter_mode'] == '32':
        required_oids.extend([
            config['if_in_octets_oid'],
            config['if_out_octets_oid'],
        ])
    else:
        required_oids.extend([
            config['if_hc_in_octets_oid'],
            config['if_hc_out_octets_oid'],
        ])
        if legacy_fallback_attempted:
            required_oids.extend([
                config['if_in_octets_oid'],
                config['if_out_octets_oid'],
            ])
    required_oids = list(dict.fromkeys(oid for oid in required_oids if oid))
    required_incomplete_oids = [
        oid for oid in required_oids
        if oid not in walk_results or not walk_results[oid].complete
    ]
    incomplete_oids = [
        oid for oid, walk_result in walk_results.items()
        if not walk_result.complete
    ]
    truncated_oids = [
        oid for oid, walk_result in walk_results.items()
        if walk_result.truncated
    ]
    optional_incomplete_oids = [
        oid for oid in incomplete_oids
        if oid not in set(required_oids)
    ]
    if required_incomplete_oids:
        failure_status = _uniform_walk_failure_status(walk_results, required_incomplete_oids)
        if not result and failure_status:
            collection_status = failure_status
        else:
            collection_status = 'partial'
    elif not result:
        # A fully exhausted empty OID does not prove the device supports the
        # table or that an SNMP view exposed it.
        collection_status = 'empty_unverified'
    else:
        collection_status = 'success'
    result = SnmpInterfaceResult(
        result,
        collection_status=collection_status,
        incomplete_oids=incomplete_oids,
        required_incomplete_oids=required_incomplete_oids,
        optional_incomplete_oids=optional_incomplete_oids,
        truncated_oids=truncated_oids,
        walk_results=walk_results,
        missing_ifindices=cross_validation["missing_ifindices"],
        unexpected_ifindices=cross_validation["unexpected_ifindices"],
    )
    return result


async def collect_interface_health(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    interface_config: Mapping[str, Any] | None = None,
    *,
    template_only: bool = False,
    version: str = '2c',
    cache_scope: str | Mapping[str, Any] | None = None,
) -> list[dict]:
    """Collect health-only IF-MIB rows with scope-aware caching."""
    if template_only and not interface_config:
        return []
    version_key = _normalize_snmp_version(version)
    config = normalize_interface_config(interface_config) if interface_config else dict(DEFAULT_INTERFACE_CONFIG)
    if not config.get('enabled', True):
        return SnmpInterfaceResult([], collection_status="disabled")
    community_token_source = (
        json.dumps(community, sort_keys=True, ensure_ascii=False, default=str)
        if isinstance(community, Mapping)
        else str(community or '')
    )
    cache_key = _interface_result_cache_key(
        ip,
        community,
        port,
        version_key,
        template_only,
        config,
        cache_scope,
        collection_type="health",
        community_token_source=community_token_source,
    )
    cached = _get_result_cache(cache_key)
    if cached is not None:
        return cached

    async def collect_once():
        return await _collect_interface_health_uncached(
            ip,
            community,
            port,
            interface_config,
            template_only=template_only,
            version=version_key,
        )

    return await _collect_interface_single_flight(
        cache_key,
        _interface_cache_device_token(cache_scope),
        collect_once,
    )


async def _collect_interface_health_uncached(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    interface_config: Mapping[str, Any] | None = None,
    *,
    template_only: bool = False,
    version: str = '2c',
) -> list[dict]:
    """Collect only interface identity and oper state for device health.

    The regular interface collector is intentionally richer because topology,
    WAN, and inspection views need counters and utilization.  The periodic
    device-health path only needs to know which physical interfaces exist and
    whether they are up/down.  This function therefore performs at most three
    bulk walks (ifName, ifDescr fallback, and ifOperStatus) and returns the
    legacy row shape with counter fields left unset for safe consumers.
    """
    if template_only and not interface_config:
        return []
    version_key = _normalize_snmp_version(version)
    config = normalize_interface_config(interface_config) if interface_config else dict(DEFAULT_INTERFACE_CONFIG)
    if not config.get('enabled', True):
        return SnmpInterfaceResult([], collection_status="disabled")

    health_deadline = _time.monotonic() + INTERFACE_HEALTH_TOTAL_TIMEOUT_SECONDS
    interfaces: dict[str, dict[str, Any]] = {}
    walk_results: dict[str, SnmpWalkResult] = {}
    try:
        async def _walk(oid: str):
            if not oid:
                return SnmpWalkResult([], status="skipped", complete=True, reason_code="not_configured")
            walk_started = _time.monotonic()
            remaining = health_deadline - _time.monotonic()
            if remaining <= 0:
                return _finalize_snmp_walk_result(SnmpWalkResult(
                    [], status="timeout", complete=False,
                    reason_code="collection_budget_exhausted", oid=oid,
                ), oid, started_at=walk_started)
            try:
                async def _read():
                    if version_key == '2c':
                        return await _snmp_bulk_walk(ip, community, oid, port)
                    return await _snmp_bulk_walk(ip, community, oid, port, version=version_key)

                rows = await asyncio.wait_for(_read(), timeout=remaining)
                return _as_snmp_walk_result(rows, oid)
            except asyncio.TimeoutError:
                return _finalize_snmp_walk_result(
                    SnmpWalkResult([], status="timeout", complete=False, reason_code="timeout", oid=oid),
                    oid,
                    started_at=walk_started,
                )
            except Exception as exc:
                return _finalize_snmp_walk_result(
                    SnmpWalkResult(
                        [],
                        status=_snmp_walk_failure_status(type(exc).__name__),
                        complete=False,
                        reason_code=type(exc).__name__.strip().lower(),
                        oid=oid,
                    ),
                    oid,
                    started_at=walk_started,
                )

        name_rows = await _walk(config['if_name_oid'])
        walk_results[config['if_name_oid']] = name_rows
        def _record_health_names(rows: Any) -> bool:
            for raw_index, raw_name in rows or []:
                try:
                    if_index = int(str(raw_index).strip('.'))
                except (TypeError, ValueError, OverflowError):
                    continue
                if if_index <= 0:
                    continue
                name = _snmp_text_value(raw_name) or f'ifIndex {if_index}'
                interfaces[str(if_index)] = {
                    'name': name,
                    'index': if_index,
                    'status': 'unknown',
                    'oper_status_code': None,
                    'oper_status_quality': 'not_collected',
                }
            return bool(interfaces)

        has_valid_names = _record_health_names(name_rows)
        if (
            not has_valid_names
            and name_rows.status in {"complete_empty", "unsupported"}
        ):
            name_rows = await _walk(config['if_descr_oid'])
            walk_results[config['if_descr_oid']] = name_rows
            has_valid_names = _record_health_names(name_rows)

        if not has_valid_names:
            required = [oid for oid, rows in walk_results.items() if not rows.complete]
            status = (
                _uniform_walk_failure_status(walk_results, required) or 'partial'
                if required else 'empty_unverified'
            )
            return SnmpInterfaceResult(
                [],
                collection_status=status,
                incomplete_oids=[oid for oid, rows in walk_results.items() if not rows.complete],
                required_incomplete_oids=required,
                walk_results=walk_results,
            )

        status_rows = await _walk(config['if_oper_status_oid'])
        walk_results[config['if_oper_status_oid']] = status_rows
        for idx, value in status_rows:
            key = str(idx)
            if key not in interfaces:
                continue
            interfaces[key]['status'] = _interface_status_from_if_mib(value)
            interfaces[key]['oper_status_code'] = _interface_status_code_from_if_mib(value)
            interfaces[key]['oper_status_quality'] = _interface_status_quality_from_if_mib(value)
    except Exception as exc:
        logger.warning("SNMP interface health collection failed for %s (%s)", ip, type(exc).__name__)

    result: list[dict[str, Any]] = []
    for data in interfaces.values():
        name = str(data.get('name') or '').strip()
        lowered = name.casefold()
        if (
            lowered.startswith(('lo', 'loopback', 'vl', 'vlan', 'tu', 'tunnel'))
            or any(skip in lowered for skip in ('null', 'nu0', 'unrouted', 'stack', 'cpu', 'async', 'voip', 'vo0'))
        ):
            continue
        index = data.get('index')
        result.append({
            'name': name or 'Unknown',
            'if_index': int(index) if str(index or '').isdigit() else None,
            'status': data.get('status', 'unknown'),
            'oper_status_code': data.get('oper_status_code'),
            'oper_status_quality': data.get('oper_status_quality', 'not_collected'),
            'admin_status': 'unknown',
            'admin_status_code': None,
            'admin_status_quality': 'not_collected',
            'speed_mbps': None,
            'in_octets': None,
            'out_octets': None,
            'in_octets_hc': None,
            'out_octets_hc': None,
            'in_octets_32': None,
            'out_octets_32': None,
            'counter_width': None,
            'counter_source': 'not_collected',
            'counter_quality': 'not_collected',
            'counter_mode': 'disabled',
            'device_uptime_cs': None,
            'description': '',
            'in_errors': None,
            'out_errors': None,
            'in_discards': None,
            'out_discards': None,
            'in_ucast_pkts': None,
            'out_ucast_pkts': None,
            'in_packets_total': None,
            'out_packets_total': None,
            'packet_counter_quality': 'not_collected',
            'packet_counter_source': 'not_collected',
            'metric_quality': {
                'speed_mbps': 'not_collected',
                'in_errors': 'not_collected',
                'out_errors': 'not_collected',
                'in_discards': 'not_collected',
                'out_discards': 'not_collected',
                'in_ucast_pkts': 'not_collected',
                'out_ucast_pkts': 'not_collected',
                'in_packets_total': 'not_collected',
                'out_packets_total': 'not_collected',
            },
            'last_change_secs': None,
            'collection_mode': 'health_only',
        })

    required_oids = [oid for oid in (config.get('if_name_oid'), config.get('if_oper_status_oid')) if oid]
    required_incomplete = [
        oid for oid in required_oids
        if oid not in walk_results or not walk_results[oid].complete
    ]
    incomplete_oids = [oid for oid, rows in walk_results.items() if not rows.complete]
    collection_status = (
        _uniform_walk_failure_status(walk_results, required_incomplete) or 'partial'
        if required_incomplete
        else 'success' if interfaces and all(
            row.get('oper_status_quality') == 'observed' for row in interfaces.values()
        )
        else 'partial' if interfaces
        else 'empty_unverified'
    )
    result_with_status = SnmpInterfaceResult(
        result,
        collection_status=collection_status,
        incomplete_oids=incomplete_oids,
        required_incomplete_oids=required_incomplete,
        optional_incomplete_oids=[oid for oid in incomplete_oids if oid not in required_oids],
        walk_results=walk_results,
    )
    return result_with_status


async def probe_interface_definition(
    ip: str,
    community: str | Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
    port: int = 161,
    version: str = '2c',
) -> dict[str, Any]:
    """Validate an interface template without changing throughput baselines.

    Identity and a paired counter width are the mandatory checks.  Status,
    speed, alias and error/packet columns are reported individually because
    restricted SNMP views commonly omit one of those optional columns while
    still exposing usable traffic counters.
    """
    try:
        normalized = normalize_interface_config(config)
    except ValueError as exc:
        return {
            'passed': False,
            'status': 'invalid_config',
            'message': str(exc),
            'checks': {},
            'counter_mode': None,
            'interfaces': 0,
            'counter_supported': 0,
        }
    if not normalized:
        normalized = dict(DEFAULT_INTERFACE_CONFIG)
    try:
        version_key = _normalize_snmp_version(version)
    except ValueError as exc:
        return {
            'passed': False,
            'status': 'invalid_version',
            'message': str(exc),
            'checks': {},
            'interface_config': normalized,
            'counter_mode': normalized['counter_mode'],
            'interfaces': 0,
            'counter_supported': 0,
        }
    if not normalized.get('enabled', True):
        return {
            'passed': True,
            'status': 'disabled',
            'message': 'Interface profile is disabled; no interface OIDs were collected',
            'checks': {},
            'interface_config': normalized,
            'counter_mode': normalized['counter_mode'],
            'interfaces': 0,
            'counter_supported': 0,
            'version': version_key,
        }

    probe_deadline = _time.monotonic() + INTERFACE_PROBE_TOTAL_TIMEOUT_SECONDS

    async def _walk(oid: str):
        if not oid:
            return SnmpWalkResult([], status="skipped", complete=True, reason_code="not_configured", oid=oid)
        walk_started = _time.monotonic()
        remaining = min(
            INTERFACE_PROBE_OID_TIMEOUT_SECONDS,
            probe_deadline - _time.monotonic(),
        )
        if remaining <= 0:
            return _finalize_snmp_walk_result(SnmpWalkResult(
                [], status="timeout", complete=False,
                reason_code="collection_budget_exhausted", oid=oid,
            ), oid, started_at=walk_started)
        try:
            # Keep the legacy four-argument call for the default v2c path so
            # existing collectors and tests that replace the walker remain
            # compatible. Other versions use the profile-aware transport.
            if version_key == '2c':
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk(ip, community, oid, port),
                    timeout=remaining,
                )
            else:
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk(ip, community, oid, port, version=version_key),
                    timeout=remaining,
                )
            return _as_snmp_walk_result(rows, oid)
        except asyncio.TimeoutError:
            return _finalize_snmp_walk_result(
                SnmpWalkResult([], status="timeout", complete=False, reason_code="timeout", oid=oid),
                oid,
                started_at=walk_started,
            )
        except Exception as exc:
            return _finalize_snmp_walk_result(
                SnmpWalkResult(
                    [],
                    status=_snmp_walk_failure_status(type(exc).__name__),
                    complete=False,
                    reason_code=type(exc).__name__.strip().lower(),
                    oid=oid,
                ),
                oid,
                started_at=walk_started,
            )

    async def _typed_walk(oid: str):
        if not oid:
            return SnmpWalkResult([], status="skipped", complete=True, reason_code="not_configured", oid=oid)
        walk_started = _time.monotonic()
        remaining = min(
            INTERFACE_PROBE_OID_TIMEOUT_SECONDS,
            probe_deadline - _time.monotonic(),
        )
        if remaining <= 0:
            return _finalize_snmp_walk_result(SnmpWalkResult(
                [], status="timeout", complete=False,
                reason_code="collection_budget_exhausted", oid=oid,
            ), oid, started_at=walk_started)
        try:
            if version_key == '2c':
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk_typed(ip, community, oid, port),
                    timeout=remaining,
                )
            else:
                rows = await asyncio.wait_for(
                    _snmp_bulk_walk_typed(ip, community, oid, port, version=version_key),
                    timeout=remaining,
                )
            return _as_snmp_walk_result(rows, oid)
        except asyncio.TimeoutError:
            return _finalize_snmp_walk_result(
                SnmpWalkResult([], status="timeout", complete=False, reason_code="timeout", oid=oid),
                oid,
                started_at=walk_started,
            )
        except Exception as exc:
            return _finalize_snmp_walk_result(
                SnmpWalkResult(
                    [],
                    status=_snmp_walk_failure_status(type(exc).__name__),
                    complete=False,
                    reason_code=type(exc).__name__.strip().lower(),
                    oid=oid,
                ),
                oid,
                started_at=walk_started,
            )

    def _has_valid_identity_rows(rows: Any) -> bool:
        for raw_index, raw_name in rows or []:
            try:
                if_index = int(str(raw_index).strip('.'))
            except (TypeError, ValueError, OverflowError):
                continue
            if if_index > 0 and _snmp_text_value(raw_name):
                return True
        return False

    identity_rows = await _walk(normalized['if_name_oid'])
    descr_rows = SnmpWalkResult([], status="skipped", complete=True, reason_code="not_required")
    has_identity = _has_valid_identity_rows(identity_rows)
    if not has_identity and identity_rows.status in {"complete_empty", "unsupported"}:
        descr_rows = await _walk(normalized['if_descr_oid'])
        has_identity = _has_valid_identity_rows(descr_rows)
        if has_identity and descr_rows.complete:
            identity_rows = descr_rows
    elif has_identity and identity_rows.status in {"partial", "truncated"}:
        identity_remaining = max(
            0.0,
            min(
                INTERFACE_PROBE_OID_TIMEOUT_SECONDS - (identity_rows.duration_ms / 1000.0),
                probe_deadline - _time.monotonic(),
            ),
        )
        if identity_remaining > 0 and normalized['if_descr_oid']:
            descr_started = _time.monotonic()
            try:
                descr_rows = await asyncio.wait_for(
                    _walk(normalized['if_descr_oid']), timeout=identity_remaining,
                )
            except asyncio.TimeoutError:
                descr_rows = _finalize_snmp_walk_result(
                    SnmpWalkResult(
                        [], status="timeout", complete=False, reason_code="timeout",
                        oid=normalized['if_descr_oid'],
                    ),
                    normalized['if_descr_oid'],
                    started_at=descr_started,
                )
            if _has_valid_identity_rows(descr_rows) and descr_rows.complete:
                identity_rows = descr_rows

    identity_complete = bool(
        (
            identity_rows.complete
            and identity_rows.status == "success"
            and _has_valid_identity_rows(identity_rows)
        )
        or (
            descr_rows.complete
            and descr_rows.status == "success"
            and _has_valid_identity_rows(descr_rows)
        )
    )
    if not has_identity or not identity_complete:
        missing_identity_rows = identity_rows if identity_rows else descr_rows
        identity_status = missing_identity_rows.status
        identity_oid = missing_identity_rows.oid or normalized['if_name_oid'] or normalized['if_descr_oid']
        return {
            'passed': False,
            'status': 'missing',
            'message': f'Interface identity table unavailable ({identity_status})',
            'checks': {
                'identity': {
                    'oid': identity_oid,
                    'passed': False,
                    'rows': len(missing_identity_rows),
                    'status': identity_status,
                    'reason_code': missing_identity_rows.reason_code,
                    'sample': [
                        {'index': str(index), 'value': str(value)}
                        for index, value in missing_identity_rows[:3]
                    ],
                },
            },
            'interface_config': normalized,
            'counter_mode': normalized['counter_mode'],
            'selected_counter_bits': None,
            'interfaces': 0,
            'counter_supported': 0,
            'version': version_key,
            'warnings': [],
        }

    (
        status_rows,
        high_speed_rows,
        speed_rows,
        alias_rows,
        last_change_rows,
        in_error_rows,
        out_error_rows,
        in_discard_rows,
        out_discard_rows,
        in_ucast_rows,
        out_ucast_rows,
        hc_in_ucast_rows,
        hc_in_multicast_rows,
        hc_in_broadcast_rows,
        hc_out_ucast_rows,
        hc_out_multicast_rows,
        hc_out_broadcast_rows,
        hc_fcs_rows,
        hc_frame_too_long_rows,
        hc_mac_rx_rows,
        hc_symbol_rows,
        fcs32_rows,
        hc_in_rows,
        hc_out_rows,
        legacy_in_rows,
        legacy_out_rows,
    ) = await asyncio.gather(
        _walk(normalized['if_oper_status_oid']),
        _walk(normalized['if_high_speed_oid']),
        _walk(normalized['if_speed_oid']),
        _walk(normalized['if_alias_oid']),
        _walk(normalized['if_last_change_oid']),
        _walk(normalized['if_in_errors_oid']),
        _walk(normalized['if_out_errors_oid']),
        _walk(normalized['if_in_discards_oid']),
        _walk(normalized['if_out_discards_oid']),
        _walk(normalized['if_in_ucast_oid']),
        _walk(normalized['if_out_ucast_oid']),
        _typed_walk(normalized['if_hc_in_ucast_pkts_oid']),
        _typed_walk(normalized['if_hc_in_multicast_pkts_oid']),
        _typed_walk(normalized['if_hc_in_broadcast_pkts_oid']),
        _typed_walk(normalized['if_hc_out_ucast_pkts_oid']),
        _typed_walk(normalized['if_hc_out_multicast_pkts_oid']),
        _typed_walk(normalized['if_hc_out_broadcast_pkts_oid']),
        _walk(normalized['dot3_hc_fcs_errors_oid']),
        _walk(normalized['dot3_hc_frame_too_long_oid']),
        _walk(normalized['dot3_hc_internal_mac_rx_errors_oid']),
        _walk(normalized['dot3_hc_symbol_errors_oid']),
        _walk(normalized['dot3_fcs_errors_oid']),
        _typed_walk(normalized['if_hc_in_octets_oid']) if normalized['counter_mode'] in {'auto', '64'} else asyncio.sleep(0, result=[]),
        _typed_walk(normalized['if_hc_out_octets_oid']) if normalized['counter_mode'] in {'auto', '64'} else asyncio.sleep(0, result=[]),
        _typed_walk(normalized['if_in_octets_oid']) if normalized['counter_mode'] in {'auto', '32'} else asyncio.sleep(0, result=[]),
        _typed_walk(normalized['if_out_octets_oid']) if normalized['counter_mode'] in {'auto', '32'} else asyncio.sleep(0, result=[]),
    )

    def _valid_counter_rows(rows: list[tuple[str, SnmpTypedValue]], bits: int) -> dict[str, int]:
        values: dict[str, int] = {}
        for index, value in rows:
            if value.snmp_type != 'counter' or value.counter_bits != bits or value.number is None:
                continue
            number = parse_counter_value(value.number, bits)
            if number is not None:
                values[str(index)] = number
        return values

    hc_in = _valid_counter_rows(hc_in_rows, 64)
    hc_out = _valid_counter_rows(hc_out_rows, 64)
    legacy_in = _valid_counter_rows(legacy_in_rows, 32)
    legacy_out = _valid_counter_rows(legacy_out_rows, 32)
    hc_pairs = set(hc_in).intersection(hc_out)
    legacy_pairs = set(legacy_in).intersection(legacy_out)

    # A structurally valid table can still be a bad telemetry source.  Some
    # Comware agents return the same non-zero placeholder for every physical
    # port while returning a changing value for an aggregation interface.  Do
    # not rewrite or discard those device values—the collector contract is to
    # expose exactly what SNMP returned—but surface the anomaly during OID
    # verification so a template is not mistaken for a trustworthy source.
    identity_by_index = {
        str(index): str(value or '').strip()
        for index, value in (identity_rows or descr_rows)
    }

    def _looks_virtual_or_aggregate(name: str) -> bool:
        normalized_name = str(name or '').strip().lower()
        return any(
            token in normalized_name
            for token in (
                'bridge-aggregation', 'route-aggregation', 'eth-trunk',
                'port-channel', 'portchannel', 'lag', 'loopback',
                'inloopback', 'vlan', 'tunnel', 'register-', 'null',
            )
        )

    physical_counter_indices = {
        index for index in hc_pairs
        if index in identity_by_index
        and not _looks_virtual_or_aggregate(identity_by_index[index])
    }
    verification_warnings: list[dict[str, Any]] = []
    if len(physical_counter_indices) >= 3:
        physical_in_values = {hc_in[index] for index in physical_counter_indices}
        physical_out_values = {hc_out[index] for index in physical_counter_indices}
        if (
            len(physical_in_values) == 1
            and len(physical_out_values) == 1
            and next(iter(physical_in_values), 0) > 0
            and next(iter(physical_out_values), 0) > 0
        ):
            verification_warnings.append({
                'code': 'uniform_nonzero_counter64',
                'severity': 'warning',
                'message': (
                    'Counter64 octet counters returned the same non-zero value '
                    f'for {len(physical_counter_indices)} physical interfaces; '
                    'verify the device SNMP Agent/view or vendor MIB.'
                ),
                'physical_interfaces': len(physical_counter_indices),
                'in_value': next(iter(physical_in_values)),
                'out_value': next(iter(physical_out_values)),
            })

    def _valid_optional_counter_rows(rows: list[tuple[str, SnmpTypedValue]]) -> dict[str, int]:
        return _valid_counter_rows(rows, 64)

    hc_packet_maps = {
        'in_ucast': _valid_optional_counter_rows(hc_in_ucast_rows),
        'in_multicast': _valid_optional_counter_rows(hc_in_multicast_rows),
        'in_broadcast': _valid_optional_counter_rows(hc_in_broadcast_rows),
        'out_ucast': _valid_optional_counter_rows(hc_out_ucast_rows),
        'out_multicast': _valid_optional_counter_rows(hc_out_multicast_rows),
        'out_broadcast': _valid_optional_counter_rows(hc_out_broadcast_rows),
    }
    mode = normalized['counter_mode']
    selected_width = 64 if mode == '64' and hc_pairs else 32 if mode == '32' and legacy_pairs else None
    if mode == 'auto':
        selected_width = 64 if hc_pairs else 32 if legacy_pairs else None
    selected_pairs = hc_pairs if selected_width == 64 else legacy_pairs if selected_width == 32 else set()

    def _sample_text_rows(rows: list[tuple[str, str]], limit: int = 3) -> list[dict[str, str]]:
        return [
            {'index': str(index), 'value': str(value)}
            for index, value in rows[:limit]
        ]

    def _sample_counter_rows(values: Mapping[str, int], limit: int = 3) -> list[dict[str, int | str]]:
        return [
            {'index': str(index), 'value': int(value)}
            for index, value in list(values.items())[:limit]
        ]

    checks = {
        'identity': {
            'oid': normalized['if_name_oid'] or normalized['if_descr_oid'],
            'passed': bool(identity_rows or descr_rows),
            'rows': len(identity_rows or descr_rows),
            'message': 'ifName/ifDescr table available' if (identity_rows or descr_rows) else 'No interface identity rows returned',
            'sample': _sample_text_rows(identity_rows or descr_rows),
        },
        'oper_status': {'oid': normalized['if_oper_status_oid'], 'passed': bool(status_rows), 'rows': len(status_rows), 'sample': _sample_text_rows(status_rows)},
        'high_speed': {'oid': normalized['if_high_speed_oid'], 'passed': bool(high_speed_rows), 'rows': len(high_speed_rows), 'sample': _sample_text_rows(high_speed_rows)},
        'speed': {'oid': normalized['if_speed_oid'], 'passed': bool(speed_rows), 'rows': len(speed_rows), 'sample': _sample_text_rows(speed_rows)},
        'alias': {'oid': normalized['if_alias_oid'], 'passed': bool(alias_rows), 'rows': len(alias_rows), 'sample': _sample_text_rows(alias_rows)},
        'last_change': {'oid': normalized['if_last_change_oid'], 'passed': bool(last_change_rows), 'rows': len(last_change_rows), 'sample': _sample_text_rows(last_change_rows)},
        'in_errors': {'oid': normalized['if_in_errors_oid'], 'passed': bool(in_error_rows), 'rows': len(in_error_rows), 'sample': _sample_text_rows(in_error_rows)},
        'out_errors': {'oid': normalized['if_out_errors_oid'], 'passed': bool(out_error_rows), 'rows': len(out_error_rows), 'sample': _sample_text_rows(out_error_rows)},
        'in_discards': {'oid': normalized['if_in_discards_oid'], 'passed': bool(in_discard_rows), 'rows': len(in_discard_rows), 'sample': _sample_text_rows(in_discard_rows)},
        'out_discards': {'oid': normalized['if_out_discards_oid'], 'passed': bool(out_discard_rows), 'rows': len(out_discard_rows), 'sample': _sample_text_rows(out_discard_rows)},
        'in_ucast': {'oid': normalized['if_in_ucast_oid'], 'passed': bool(in_ucast_rows), 'rows': len(in_ucast_rows), 'sample': _sample_text_rows(in_ucast_rows)},
        'out_ucast': {'oid': normalized['if_out_ucast_oid'], 'passed': bool(out_ucast_rows), 'rows': len(out_ucast_rows), 'sample': _sample_text_rows(out_ucast_rows)},
        'counter64_in_ucast': {'oid': normalized['if_hc_in_ucast_pkts_oid'], 'passed': bool(hc_packet_maps['in_ucast']), 'rows': len(hc_packet_maps['in_ucast']), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_packet_maps['in_ucast'])},
        'counter64_in_multicast': {'oid': normalized['if_hc_in_multicast_pkts_oid'], 'passed': bool(hc_packet_maps['in_multicast']), 'rows': len(hc_packet_maps['in_multicast']), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_packet_maps['in_multicast'])},
        'counter64_in_broadcast': {'oid': normalized['if_hc_in_broadcast_pkts_oid'], 'passed': bool(hc_packet_maps['in_broadcast']), 'rows': len(hc_packet_maps['in_broadcast']), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_packet_maps['in_broadcast'])},
        'counter64_out_ucast': {'oid': normalized['if_hc_out_ucast_pkts_oid'], 'passed': bool(hc_packet_maps['out_ucast']), 'rows': len(hc_packet_maps['out_ucast']), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_packet_maps['out_ucast'])},
        'counter64_out_multicast': {'oid': normalized['if_hc_out_multicast_pkts_oid'], 'passed': bool(hc_packet_maps['out_multicast']), 'rows': len(hc_packet_maps['out_multicast']), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_packet_maps['out_multicast'])},
        'counter64_out_broadcast': {'oid': normalized['if_hc_out_broadcast_pkts_oid'], 'passed': bool(hc_packet_maps['out_broadcast']), 'rows': len(hc_packet_maps['out_broadcast']), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_packet_maps['out_broadcast'])},
        'dot3_hc_fcs_errors': {'oid': normalized['dot3_hc_fcs_errors_oid'], 'passed': bool(hc_fcs_rows), 'rows': len(hc_fcs_rows), 'sample': _sample_text_rows(hc_fcs_rows)},
        'dot3_hc_frame_too_long': {'oid': normalized['dot3_hc_frame_too_long_oid'], 'passed': bool(hc_frame_too_long_rows), 'rows': len(hc_frame_too_long_rows), 'sample': _sample_text_rows(hc_frame_too_long_rows)},
        'dot3_hc_internal_mac_rx_errors': {'oid': normalized['dot3_hc_internal_mac_rx_errors_oid'], 'passed': bool(hc_mac_rx_rows), 'rows': len(hc_mac_rx_rows), 'sample': _sample_text_rows(hc_mac_rx_rows)},
        'dot3_hc_symbol_errors': {'oid': normalized['dot3_hc_symbol_errors_oid'], 'passed': bool(hc_symbol_rows), 'rows': len(hc_symbol_rows), 'sample': _sample_text_rows(hc_symbol_rows)},
        'dot3_fcs_errors_32_fallback': {'oid': normalized['dot3_fcs_errors_oid'], 'passed': bool(fcs32_rows), 'rows': len(fcs32_rows), 'sample': _sample_text_rows(fcs32_rows)},
        'counter64_in': {'oid': normalized['if_hc_in_octets_oid'], 'passed': bool(hc_in), 'rows': len(hc_in), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_in)},
        'counter64_out': {'oid': normalized['if_hc_out_octets_oid'], 'passed': bool(hc_out), 'rows': len(hc_out), 'counter_bits': 64, 'sample': _sample_counter_rows(hc_out)},
        'counter32_in': {'oid': normalized['if_in_octets_oid'], 'passed': bool(legacy_in), 'rows': len(legacy_in), 'counter_bits': 32, 'sample': _sample_counter_rows(legacy_in)},
        'counter32_out': {'oid': normalized['if_out_octets_oid'], 'passed': bool(legacy_out), 'rows': len(legacy_out), 'counter_bits': 32, 'sample': _sample_counter_rows(legacy_out)},
    }
    passed = bool(identity_rows or descr_rows) and bool(selected_pairs)
    if passed:
        message = f'Interface table and paired Counter{selected_width} counters passed validation'
    elif not (identity_rows or descr_rows):
        message = 'Interface identity table validation failed'
    else:
        message = f'No paired Counter{mode if mode in {"32", "64"} else "32/64"} octet counters returned'
    if verification_warnings:
        message += ' Warning: ' + ' '.join(item['message'] for item in verification_warnings)
    return {
        'passed': passed,
        'status': 'ok' if passed else 'missing',
        'message': message,
        'checks': checks,
        'interface_config': normalized,
        'counter_mode': mode,
        'selected_counter_bits': selected_width,
        'interfaces': len(identity_rows or descr_rows),
        'counter_supported': len(selected_pairs),
        'version': version_key,
        'warnings': verification_warnings,
    }


async def collect_interface_data_detailed(
    ip: str,
    community: str | Mapping[str, Any] = 'public',
    port: int = 161,
    interface_config: Mapping[str, Any] | None = None,
    *,
    template_only: bool = False,
    version: str = '2c',
    cache_scope: str | Mapping[str, Any] | None = None,
) -> dict:
    """Return IF-MIB data with an explicit, secret-free collection outcome.

    The legacy collector intentionally returns a best-effort list for existing
    callers. WAN monitoring needs to distinguish a complete walk from a
    missing/partial walk so that a failed poll cannot be interpreted as an
    interface-down sample. This wrapper keeps the old API stable while adding
    the stricter contract for the WAN domain.
    """
    if template_only and not interface_config:
        return {
            'status': 'template_not_applied',
            'items': [],
            'error_code': 'snmp_template_not_applied',
            'error_message': 'No applied SNMP interface template is available for this device model',
        }
    try:
        version_key = _normalize_snmp_version(version)
    except ValueError as exc:
        return {
            'status': 'invalid_version',
            'items': [],
            'error_code': 'invalid_version',
            'error_message': str(exc),
        }
    try:
        scope_kwargs = {} if cache_scope is None else {'cache_scope': cache_scope}
        if version_key == '2c':
            result = await collect_interface_data(
                ip,
                community,
                port,
                interface_config,
                template_only=template_only,
                **scope_kwargs,
            )
        else:
            result = await collect_interface_data(
                ip,
                community,
                port,
                interface_config,
                template_only=template_only,
                version=version_key,
                **scope_kwargs,
            )
    except Exception as exc:  # pragma: no cover - defensive boundary
        message = str(exc).lower()
        status = 'auth_failed' if any(token in message for token in ('authentication', 'authorization', 'community')) else 'timeout' if 'timeout' in message else 'device_unreachable'
        return {'status': status, 'items': [], 'error_code': status, 'error_message': type(exc).__name__}
    collection_status = str(
        getattr(result, 'collection_status', getattr(result, 'status', 'success')) or 'unknown'
    ).strip().lower()
    timing = {
        key: timestamp.isoformat()
        for key in ('collection_started_at', 'collection_finished_at')
        if isinstance(timestamp := getattr(result, key, None), datetime)
    }
    if collection_status == 'disabled':
        return {
            'status': 'disabled',
            'items': [],
            'error_code': '',
            'error_message': 'Interface profile is disabled; no interface OIDs were collected',
        }
    if collection_status in {'partial', 'timeout', 'transport_error', 'truncated'}:
        return {
            **timing,
            'status': collection_status,
            'items': result,
            'error_code': 'partial_walk' if collection_status in {'partial', 'truncated'} else collection_status,
            'error_message': 'SNMP interface walk did not complete the required table scope',
            'incomplete_oids': list(getattr(result, 'incomplete_oids', []) or []),
            'required_incomplete_oids': list(getattr(result, 'required_incomplete_oids', []) or []),
            'truncated_oids': list(getattr(result, 'truncated_oids', []) or []),
            'optional_incomplete_oids': list(getattr(result, 'optional_incomplete_oids', []) or []),
        }
    if result:
        # A non-empty IF-MIB response is not automatically a complete poll:
        # restricted SNMP views often return identity rows while omitting
        # oper-status or one side of the octet counter pair.  Treat the walk
        # as partial unless every returned physical interface has the minimum
        # status + paired counter evidence required by WAN rate calculation.
        def _oper_status_observed(item: Mapping[str, Any]) -> bool:
            quality = item.get('oper_status_quality')
            if quality is not None:
                return quality == 'observed'
            return (
                item.get('oper_status_code') is not None
                or str(item.get('status') or '').lower() in {'up', 'down'}
            )

        complete_items = [
            item for item in result
            if _oper_status_observed(item)
            and item.get('counter_width') in {32, 64}
            and item.get('in_octets') is not None
            and item.get('out_octets') is not None
        ]
        if len(complete_items) != len(result):
            return {
                **timing,
                'status': 'partial',
                'items': result,
                'error_code': 'partial_data',
                'error_message': 'SNMP IF-MIB walk returned incomplete interface evidence',
                'complete_items': len(complete_items),
                'total_items': len(result),
            }
        return {
            **timing,
            'status': 'success',
            'items': result,
            'error_code': '',
            'error_message': '',
            'optional_incomplete_oids': list(getattr(result, 'optional_incomplete_oids', []) or []),
        }
    # An exhausted empty table does not prove the device supports the OID or
    # that its SNMP view exposes it, so keep it distinct from both timeout and
    # authoritative complete-empty snapshots.
    return {
        **timing,
        'status': 'empty_unverified',
        'items': [],
        'error_code': 'empty_walk_unverified',
        'error_message': 'SNMP IF-MIB walk returned no rows and table capability is unverified',
        'incomplete_oids': list(getattr(result, 'incomplete_oids', []) or []),
    }
