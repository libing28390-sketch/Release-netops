"""SNMP-only evidence for a VLAN interface's shared aggregate capacity."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

SNAPSHOT_DOMAIN = "svi_carrier_capacity"
METRIC_NAME = "nexora_svi_carrier_capacity_bps"
REASON_METRIC_NAME = "nexora_svi_carrier_capacity_unavailable"
MEMBER_SPEED_METRIC_NAME = "nexora_svi_carrier_member_speed_bps"
MEMBER_SPEED_UNKNOWN_METRIC_NAME = "nexora_svi_carrier_member_speed_unknown"
REFRESH_INTERVAL_MINUTES = 15
LACP_ACTOR_STATE_OID = "1.2.840.10006.300.43.1.2.1.1.21"
# Receive and transmit must both be active to use a common directional capacity.
_FORWARDING_BITS = 0x0C
_VLAN_INTERFACE = re.compile(r"(?:vlan(?:if|[-_ ]?interface)?|svi)[-_ ]*(\d+)", re.I)
logger = logging.getLogger(__name__)


def _actor_states(rows) -> dict[int, int]:
    states = {}
    for suffix, raw in rows:
        index = int(str(suffix).strip("."))
        if index in states or not isinstance(raw, (bytes, bytearray, memoryview)) or len(raw) != 1:
            raise ValueError("Invalid LACP actor state")
        states[index] = bytes(raw)[0]
    return states


def _member_observation(member: dict[str, Any], actor_state: int | None) -> dict[str, Any]:
    speed = member.get("member_speed_mbps")
    speed_bps = int(speed * 1_000_000) if speed is not None and math.isfinite(speed) and speed > 0 else None
    detail = {
        "member_ifName": member["member_interface"],
        "speed_bps": speed_bps,
    }
    if actor_state is None:
        return {**detail, "state": "状态未知", "reason": "缺少成员 LACP 状态"}
    forwarding = actor_state & _FORWARDING_BITS
    if not forwarding:
        return {**detail, "state": "未转发", "reason": ""}
    if forwarding != _FORWARDING_BITS:
        return {**detail, "state": "单方向转发", "reason": "成员仅在单方向转发"}
    if member.get("member_oper_status") != "up":
        return {**detail, "state": "状态不一致", "reason": "成员 LACP 与接口在线状态不一致"}
    if not speed_bps:
        return {**detail, "state": "双向转发", "reason": "缺少转发成员速率"}
    return {**detail, "state": "双向转发", "reason": ""}


def svi_carrier_capacities(
    interfaces: list[dict[str, Any]],
    vlans: list[dict[str, Any]],
    aggregation: dict[str, Any],
    actor_states: dict[int, int],
    *,
    include_unavailable: bool = False,
    include_members: bool = False,
) -> list[dict[str, Any]]:
    svi_by_vlan = defaultdict(list)
    for interface in interfaces:
        name = str(interface.get("name") or "").strip()
        match = _VLAN_INTERFACE.fullmatch(name)
        if match:
            svi_by_vlan[int(match[1])].append(interface)

    members = defaultdict(list)
    parent_by_port = {}
    for member in aggregation.get("records", []):
        index = member["member_if_index"]
        parent = member["aggregation_if_index"]
        members[parent].append((index, _member_observation(member, actor_states.get(index))))
        parent_by_port[index] = parent

    capacities = {}
    parent_names = {}
    forwarding_members = {}
    parent_issues = {}
    for parent in aggregation.get("parents", []):
        index = parent["if_index"]
        name = parent["interface_name"]
        parent_names[index] = name
        parent_by_port[index] = index
        if parent.get("oper_status") != "up":
            parent_issues[index] = "聚合口未确认在线"
            continue
        if not members[index]:
            parent_issues[index] = "未取得聚合成员"
            continue
        capacity_bps = 0
        forwarding_indexes = set()
        for member_index, observation in members[index]:
            if observation["reason"]:
                parent_issues[index] = observation["reason"]
                break
            if observation["state"] == "双向转发":
                capacity_bps += observation["speed_bps"]
                forwarding_indexes.add(member_index)
        else:
            if capacity_bps:
                capacities[index] = capacity_bps
                forwarding_members[index] = forwarding_indexes
            else:
                parent_issues[index] = "聚合口没有收发成员"

    result = []
    vlans_by_id = {vlan["vlan_id"]: vlan for vlan in vlans}
    for vlan_id, candidates in svi_by_vlan.items():
        vlan = vlans_by_id.get(vlan_id)
        ports = set(vlan["tagged_if_indexes"]) | set(vlan["untagged_if_indexes"]) if vlan else set()
        carriers = {parent_by_port.get(port) for port in ports}
        known_carriers = carriers - {None}
        carrier = next(iter(known_carriers)) if len(known_carriers) == 1 else None
        if (aggregation.get("status") != "success"
                or aggregation.get("membership_source") != "dot3adAggPortAttachedAggID"
                or not aggregation.get("records")):
            reason = "未取得可验证的 LAG 成员表"
        elif len(candidates) != 1:
            reason = "同一 VLAN 对应多个三层接口"
        elif not vlan:
            reason = "SNMP 未返回此 VLAN"
        elif len(known_carriers) > 1:
            reason = "VLAN 对应多个承载聚合口"
        elif carrier is None or None in carriers:
            reason = "VLAN 端口无法完整映射到聚合口"
        elif carrier in parent_issues:
            reason = parent_issues[carrier]
        elif carrier not in capacities:
            reason = "未取得聚合口容量"
        elif carrier not in ports and ports != forwarding_members.get(carrier):
            reason = "VLAN 位图只映射到部分转发成员"
        else:
            reason = ""
        for svi in candidates:
            identity = {"if_index": svi["if_index"], "interface_name": svi["name"]}
            if (include_members and len(candidates) == 1 and len(carriers) == 1
                    and carrier in parent_names and members[carrier]):
                identity["carrier_ifName"] = parent_names[carrier]
                identity["members"] = [
                    {key: value for key, value in observation.items() if key != "reason"}
                    for _, observation in members[carrier]
                ]
            if reason:
                if include_unavailable:
                    result.append({**identity, "reason": reason})
            else:
                result.append({**identity, "carrier_ifName": parent_names[carrier], "capacity_bps": capacities[carrier]})
    return result


async def _collect_svi_carrier_capacities(device, credentials, interfaces, target, profile, port, version):
    from services.snmp_service import _snmp_bulk_walk_complete, _snmp_text_value, collect_qbridge_interface_vlan_data
    from services.topology_snmp_aggregation_service import IF_NAME_OID, collect_snmp_aggregation_inventory

    if interfaces is None:
        interfaces = [
            {"if_index": int(index), "name": _snmp_text_value(value)}
            for index, value in await _snmp_bulk_walk_complete(target, profile, IF_NAME_OID, port, version=version)
        ]
        if not interfaces:
            raise RuntimeError("SNMP interface names unavailable")
    aggregation = await collect_snmp_aggregation_inventory(device, credentials)
    if aggregation.get("status") != "success":
        logger.warning("SNMP aggregation inventory unavailable for %s", device.get("id"))
        return _unavailable_capacity_rows(interfaces, "SNMP 聚合成员表采集失败或不完整")
    if aggregation.get("membership_source") != "dot3adAggPortAttachedAggID" or not aggregation.get("records"):
        return svi_carrier_capacities(interfaces, [], aggregation, {}, include_unavailable=True)
    names = {row["if_index"]: row["name"] for row in interfaces if row.get("if_index") and row.get("name")}
    try:
        vlans = await collect_qbridge_interface_vlan_data(target, profile, names, port, version=version)
    except Exception as exc:
        logger.warning("SNMP VLAN port mapping unavailable for %s (%s)", device.get("id"), type(exc).__name__)
        return _unavailable_capacity_rows(interfaces, "SNMP VLAN 端口映射采集失败或不完整")
    try:
        raw_states = await _snmp_bulk_walk_complete(target, profile, LACP_ACTOR_STATE_OID, port, version=version)
        states = _actor_states(raw_states)
    except Exception as exc:
        logger.warning("SNMP LACP actor states unavailable for %s (%s)", device.get("id"), type(exc).__name__)
        states = {}
    return svi_carrier_capacities(
        interfaces, vlans["vlans"], aggregation, states, include_unavailable=True, include_members=True,
    )


def _unavailable_capacity_rows(interfaces, reason):
    return [
        {"if_index": row["if_index"], "interface_name": row["name"], "reason": reason}
        for row in interfaces if _VLAN_INTERFACE.fullmatch(str(row.get("name") or "").strip())
    ]


def has_vlan_interface(interfaces: list[dict[str, Any]]) -> bool:
    return any(_VLAN_INTERFACE.fullmatch(str(row.get("name") or "").strip()) for row in interfaces)


def refresh_svi_carrier_capacity(device, credentials, interfaces, target, profile, port, version, *, run_async):
    from database import get_db_connection
    from services.cmdb_snapshot_service import begin_snapshot_attempt, complete_snapshot, fail_snapshot_attempt

    attempt = begin_snapshot_attempt(device["id"], SNAPSHOT_DOMAIN)
    try:
        rows = run_async(_collect_svi_carrier_capacities(device, credentials, interfaces, target, profile, port, version))
        observed_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        conn = get_db_connection()
        try:
            completed = complete_snapshot(
                conn, attempt, observed_at=observed_at, transport="snmp",
                record_count=len(rows), metadata={
                    "capacities": rows,
                    "device_ip": str(device.get("ip_address") or ""),
                },
            )
            if not completed:
                conn.rollback()
                return {"status": "superseded"}
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception as exc:
        fail_snapshot_attempt(attempt, error_code=type(exc).__name__)
        raise
    available = sum("capacity_bps" in row for row in rows)
    return {"status": "success" if available else "unavailable", "count": available, "unavailable": len(rows) - available}


def _refresh_scheduled_device(device):
    from services.collection_plan_service import should_collect
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    from services.topology_snmp_aggregation_service import _validated_target
    from services.vault_service import resolve_collector_credentials

    if not is_snmp_collection_enabled(device) or not should_collect(device, "interface_status"):
        return
    try:
        credentials = resolve_collector_credentials(device)
        if not (credentials.get("snmp") or {}).get("configured"):
            return
        target = _validated_target(device, credentials)
        if target:
            refresh_svi_carrier_capacity(device, credentials, None, *target, run_async=asyncio.run)
    except Exception as exc:
        logger.warning("SNMP carrier capacity unavailable for %s (%s)", device["id"], type(exc).__name__)


def run_svi_carrier_capacity_sampler() -> None:
    """Refresh known SVI devices through the bounded SNMP transport."""
    from database import get_db_connection

    due = datetime.now(timezone.utc) - timedelta(minutes=REFRESH_INTERVAL_MINUTES - 1)
    conn = get_db_connection()
    try:
        devices = [dict(row) for row in conn.execute(
            """
            SELECT d.* FROM devices d
              LEFT JOIN cmdb_collection_snapshots s
                ON s.device_id = d.id AND s.domain = ?
             WHERE LOWER(d.status) = 'online'
               AND (s.last_attempt_at IS NULL OR s.last_attempt_at <= ?)
               AND EXISTS (SELECT 1 FROM interfaces i WHERE i.device_id = d.id
                           AND LOWER(i.interface_name) ~ ?)
             ORDER BY s.last_attempt_at NULLS FIRST, d.id
            """, (SNAPSHOT_DOMAIN, due.replace(microsecond=0).isoformat(), f"^{_VLAN_INTERFACE.pattern}$"),
        ).fetchall()]
    finally:
        conn.close()
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(_refresh_scheduled_device, devices))
