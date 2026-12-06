"""Poll complete IF-MIB snapshots and evaluate interface state alert rules."""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from typing import Any

from core.interface_utils import normalize_interface_name
from database import get_db_connection

logger = logging.getLogger(__name__)

_FLAP_WINDOW_SECONDS = 600
_FLAP_TRANSITION_THRESHOLD = 4
_flap_transitions: dict[str, list[float]] = {}
_flap_lock = Lock()


def _load_previous_statuses(device_id: str) -> dict[str, dict[str, str]]:
    connection = get_db_connection()
    try:
        rows = connection.execute(
            """SELECT interface_name, admin_status, oper_status, interface_type
               FROM interfaces WHERE device_id = ?""",
            (device_id,),
        ).fetchall()
        return {
            normalize_interface_name(str(row["interface_name"] or "")): {
                "interface_name": str(row["interface_name"] or ""),
                "admin_status": str(row["admin_status"] or "unknown").strip().lower(),
                "oper_status": str(row["oper_status"] or "unknown").strip().lower(),
                "interface_type": str(row["interface_type"] or "").strip().lower(),
            }
            for row in rows
            if normalize_interface_name(str(row["interface_name"] or ""))
        }
    finally:
        connection.close()


def _load_interconnect_names(device_id: str) -> set[str] | None:
    """Return topology endpoint ports; None means topology could not be read."""
    connection = get_db_connection()
    try:
        rows = connection.execute(
            """SELECT source_device_id, source_port, target_device_id, target_port
               FROM topology_links
               WHERE source_device_id = ? OR target_device_id = ?""",
            (device_id, device_id),
        ).fetchall()
        names: set[str] = set()
        for row in rows:
            if str(row["source_device_id"] or "") == device_id:
                name = normalize_interface_name(str(row["source_port"] or ""))
                if name:
                    names.add(name)
            if str(row["target_device_id"] or "") == device_id:
                name = normalize_interface_name(str(row["target_port"] or ""))
                if name:
                    names.add(name)
        return names
    except Exception:
        logger.warning("Could not read topology endpoints for interface alerts on %s", device_id, exc_info=True)
        return None
    finally:
        connection.close()


def _collect_device_snapshot(device: dict[str, Any]) -> dict[str, Any]:
    device_id = str(device.get("id") or "")
    previous = _load_previous_statuses(device_id)
    from services.collection_plan_service import should_collect
    from services.interface_collection_service import (
        _collect_snmp_interface_domains,
        _upsert_snmp_interfaces,
        is_online_network_device_for_interface_collection,
    )

    if not is_online_network_device_for_interface_collection(device):
        return {"device_id": device_id, "status": "skipped", "reason": "not_online_network_device"}
    if not should_collect(device, "interface_status"):
        return {"device_id": device_id, "status": "skipped", "reason": "collection_policy_disabled"}

    domains = _collect_snmp_interface_domains(
        device,
        collect_interfaces=True,
        collect_vlans=False,
    )
    interfaces = domains.get("interfaces") or []
    if not domains.get("complete", {}).get("interface_status") or not interfaces:
        errors = domains.get("errors") or {}
        return {
            "device_id": device_id,
            "status": "failed",
            "reason": str(errors.get("interface_status") or "incomplete_if_mib_snapshot"),
        }

    # Only complete IF-MIB snapshots replace persisted state. Partial/error
    # responses must not resolve or create interface alerts.
    _upsert_snmp_interfaces(device, interfaces)
    return {
        "device_id": device_id,
        "status": "success",
        "device": device,
        "previous": previous,
        "interfaces": interfaces,
        "interconnect_names": _load_interconnect_names(device_id),
    }


def _status(value: Any) -> str:
    return " ".join(str(value or "unknown").strip().lower().replace("_", " ").replace("-", " ").split())


def _operational_down(value: str) -> bool:
    return value in {"down", "lower layer down", "lowerlayerdown"}


def _record_flap_transition(key: str, previous: str, current: str) -> int:
    now = time.monotonic()
    with _flap_lock:
        recent = [stamp for stamp in _flap_transitions.get(key, []) if now - stamp <= _FLAP_WINDOW_SECONDS]
        if previous in {"up", "down"} and current in {"up", "down"} and previous != current:
            recent.append(now)
        _flap_transitions[key] = recent
        return len(recent)


def _emit_interface_alerts(snapshot: dict[str, Any]) -> tuple[int, int]:
    from services.background_monitor_service import open_alerts, resolve_alert_rule, set_alert_state

    device = snapshot["device"]
    device_id = str(device.get("id") or "")
    ip_address = str(device.get("ip_address") or "")
    device_label = str(device.get("hostname") or ip_address or device_id)
    previous = snapshot["previous"]
    interconnect_names = snapshot["interconnect_names"]
    active_count = 0
    resolved_count = 0

    for item in snapshot["interfaces"]:
        if not isinstance(item, dict):
            continue
        interface_name = str(item.get("name") or item.get("interface") or "").strip()
        normalized_name = normalize_interface_name(interface_name)
        if not interface_name or not normalized_name:
            continue

        oper = _status(item.get("status") or item.get("oper_status"))
        admin = _status(item.get("admin_status"))
        if oper not in {"up", "down", "lower layer down", "lowerlayerdown"}:
            continue
        if item.get("oper_status_quality") not in (None, "observed"):
            continue

        prior = previous.get(normalized_name) or {}
        previous_oper = _status(prior.get("oper_status"))
        disabled = admin == "down"
        is_down = _operational_down(oper) and not disabled

        down_rule = resolve_alert_rule(
            "interface_down", device_row=device, ip_address=ip_address,
            interface_name=interface_name,
        )
        down_key = f"if_down:{device_id}:{normalized_name}"
        if down_rule and (is_down or _operational_down(previous_oper) or down_key in open_alerts):
            set_alert_state(
                down_key,
                is_down,
                down_rule.get("severity", "warning"),
                "Interface Down",
                (
                    f"{device_label} 接口 {interface_name} 当前为 DOWN（管理状态：{admin}）"
                    if is_down else
                    f"{device_label} 接口 {interface_name} 已恢复 UP"
                ),
                device_id,
                interface_name=interface_name,
                ip_address=ip_address,
                status="active" if is_down else "resolved",
                rule=down_rule,
                source="network_monitor",
            )
            active_count += int(is_down)
            resolved_count += int(not is_down)

        is_interconnect = interconnect_names is not None and normalized_name in interconnect_names
        interconnect_rule = resolve_alert_rule(
            "interconnect_down", device_row=device, ip_address=ip_address,
            interface_name=interface_name,
        )
        interconnect_key = f"interconnect_down:{device_id}:{normalized_name}"
        interconnect_active = bool(is_interconnect and is_down)
        if interconnect_rule and interconnect_names is not None and (
            interconnect_active
            or _operational_down(previous_oper) and is_interconnect
            or interconnect_key in open_alerts
        ):
            set_alert_state(
                interconnect_key,
                interconnect_active,
                interconnect_rule.get("severity", "major"),
                "Interconnect Down",
                (
                    f"{device_label} 互联接口 {interface_name} 当前为 DOWN"
                    if interconnect_active else
                    f"{device_label} 互联接口 {interface_name} 已恢复 UP"
                ),
                device_id,
                interface_name=interface_name,
                ip_address=ip_address,
                status="active" if interconnect_active else "resolved",
                rule=interconnect_rule,
                source="network_monitor",
            )
            active_count += int(interconnect_active)
            resolved_count += int(not interconnect_active)

        flap_rule = resolve_alert_rule(
            "interface_flap", device_row=device, ip_address=ip_address,
            interface_name=interface_name,
        )
        if not flap_rule:
            continue
        flap_key = f"if_flap:{device_id}:{normalized_name}"
        if disabled:
            with _flap_lock:
                _flap_transitions.pop(flap_key, None)
            transitions = 0
        else:
            previous_flap_state = "down" if _operational_down(previous_oper) else previous_oper
            current_flap_state = "down" if _operational_down(oper) else oper
            transitions = _record_flap_transition(flap_key, previous_flap_state, current_flap_state)
        is_flapping = not disabled and transitions >= _FLAP_TRANSITION_THRESHOLD
        if is_flapping or flap_key in open_alerts:
            set_alert_state(
                flap_key,
                is_flapping,
                flap_rule.get("severity", "major"),
                "Interface Flapping",
                (
                    f"{device_label} 接口 {interface_name} 在 10 分钟内发生 {transitions} 次 UP/DOWN 翻转"
                    if is_flapping else
                    f"{device_label} 接口 {interface_name} 已停止震荡"
                ),
                device_id,
                interface_name=interface_name,
                ip_address=ip_address,
                status="active" if is_flapping else "resolved",
                rule=flap_rule,
                source="network_monitor",
            )
            active_count += int(is_flapping)
            resolved_count += int(not is_flapping)

    return active_count, resolved_count


def run_interface_status_alert_monitor() -> dict[str, Any]:
    """Poll enabled interface-status targets and apply enabled alert rules."""
    from services.collection_plan_service import should_collect
    from services.interface_collection_service import is_online_network_device_for_interface_collection

    connection = get_db_connection()
    try:
        devices = [dict(row) for row in connection.execute(
            "SELECT * FROM devices WHERE status = 'online' ORDER BY hostname, ip_address"
        ).fetchall()]
    finally:
        connection.close()

    targets = [
        device for device in devices
        if is_online_network_device_for_interface_collection(device)
        and should_collect(device, "interface_status")
    ]
    if not targets:
        return {"status": "success", "target_count": 0, "succeeded": 0, "failed": 0, "alerts_active": 0, "alerts_resolved": 0}

    snapshots: list[dict[str, Any]] = []
    failed = 0
    with ThreadPoolExecutor(max_workers=min(5, len(targets))) as executor:
        futures = {executor.submit(_collect_device_snapshot, device): device for device in targets}
        for future in as_completed(futures):
            try:
                result = future.result()
            except Exception as exc:
                failed += 1
                logger.warning(
                    "Interface alert status collection failed for %s (%s)",
                    futures[future].get("hostname") or futures[future].get("id"),
                    type(exc).__name__,
                    exc_info=True,
                )
                continue
            if result.get("status") == "success":
                snapshots.append(result)
            elif result.get("status") == "failed":
                failed += 1

    alerts_active = 0
    alerts_resolved = 0
    for snapshot in snapshots:
        try:
            active, resolved = _emit_interface_alerts(snapshot)
            alerts_active += active
            alerts_resolved += resolved
        except Exception:
            logger.warning(
                "Interface alert evaluation failed for %s",
                snapshot.get("device_id"),
                exc_info=True,
            )
            failed += 1

    return {
        "status": "partial" if failed else "success",
        "target_count": len(targets),
        "succeeded": len(snapshots),
        "failed": failed,
        "alerts_active": alerts_active,
        "alerts_resolved": alerts_resolved,
    }
