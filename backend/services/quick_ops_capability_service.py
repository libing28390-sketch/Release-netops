"""Dynamic capability evaluation and runtime capability memory for Quick-Ops."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any, Callable

from database import get_db_connection

logger = logging.getLogger(__name__)

DEFAULT_CAPABILITY_TTL_DAYS = 7
MAX_CAPABILITY_DEVICES = 200

_FEATURE_DISABLED_KEYWORDS = (
    "not enabled",
    "is not enabled",
    "not configured",
    "has not been configured",
    "not running",
    "is disabled",
    "not started",
    "not active",
    "bgp is not",
    "ospf is not",
    "bfd is not",
    "isis is not",
    "lldp is not",
    "stp is not",
    "ntp is not",
    "no bgp",
    "no ospf",
    "no bfd",
    "no isis",
)

_SERVER_PLATFORMS = frozenset({"linux", "ubuntu", "centos", "rhel", "debian", "suse", "windows", "esxi", "generic_server"})
_SERVER_ROLES = frozenset({"server", "host", "vm", "hypervisor", "linux", "windows"})

QUICK_OPS_ACTION_CATALOG: tuple[dict[str, Any], ...] = (
    # Basic Network Queries (group = "net")
    {"operational_category": "interfaces", "action_code": "get_interface_brief", "group": "net", "icon": "📡", "label_zh": "接口状态", "label_en": "Interfaces", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "neighbors", "action_code": "get_lldp_neighbors", "group": "net", "icon": "🤝", "label_zh": "LLDP邻居", "label_en": "LLDP Neighbors", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "arp", "action_code": "get_arp_table", "group": "net", "icon": "🔗", "label_zh": "ARP表", "label_en": "ARP Table", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "mac_table", "action_code": "get_mac_table", "group": "net", "icon": "🏷️", "label_zh": "MAC表", "label_en": "MAC Table", "channel": "cli", "exclude_roles": ("router",)},
    {"operational_category": "vlan", "action_code": "get_vlan_table", "group": "net", "icon": "🗂️", "label_zh": "VLAN", "label_en": "VLANs", "channel": "cli", "exclude_roles": ("router",)},
    {"operational_category": "transceiver", "action_code": "get_transceivers", "group": "net", "icon": "🔦", "label_zh": "光模块", "label_en": "Transceivers", "channel": "snmp", "exclude_roles": ()},
    {"operational_category": "eth_trunk", "action_code": "get_link_aggregation", "group": "net", "icon": "🔗", "label_zh": "Eth-Trunk/链路聚合", "label_en": "Link Aggregation", "channel": "cli", "exclude_roles": ()},
    # Routing & Protocol Analysis (group = "route")
    {"operational_category": "routing_table", "action_code": "get_route_table", "group": "route", "icon": "🗺️", "label_zh": "路由表", "label_en": "Routing Table", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "bgp", "action_code": "get_bgp_neighbors", "group": "route", "icon": "🌐", "label_zh": "BGP邻居", "label_en": "BGP Neighbors", "channel": "cli", "exclude_roles": ("access",)},
    {"operational_category": "bgp_routes", "action_code": "get_bgp_routes", "group": "route", "icon": "🛤️", "label_zh": "BGP路由", "label_en": "BGP Routes", "channel": "cli", "exclude_roles": ("access",)},
    {"operational_category": "ospf", "action_code": "get_ospf_neighbors", "group": "route", "icon": "🔄", "label_zh": "OSPF邻居", "label_en": "OSPF Neighbors", "channel": "cli", "exclude_roles": ("access",)},
    {"operational_category": "isis", "action_code": "get_isis_neighbors", "group": "route", "icon": "🧭", "label_zh": "IS-IS邻居", "label_en": "IS-IS Neighbors", "channel": "cli", "exclude_roles": ("access",)},
    {"operational_category": "stp", "action_code": "get_stp", "group": "route", "icon": "🌳", "label_zh": "STP状态", "label_en": "STP Status", "channel": "cli", "exclude_roles": ("router",)},
    {"operational_category": "bfd", "action_code": "get_bfd_sessions", "group": "route", "icon": "⚡", "label_zh": "BFD会话", "label_en": "BFD Sessions", "channel": "cli", "exclude_roles": ("access",)},
    {"operational_category": "ntp", "action_code": "get_ntp_status", "group": "route", "icon": "🕒", "label_zh": "NTP同步", "label_en": "NTP Sync", "channel": "cli", "exclude_roles": ()},
    # System Status Monitoring (group = "sys")
    {"operational_category": "version", "action_code": "get_version", "group": "sys", "icon": "💻", "label_zh": "设备信息", "label_en": "Device Info", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "uptime", "action_code": "get_uptime", "group": "sys", "icon": "⏱️", "label_zh": "运行时间", "label_en": "Uptime", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "cpu", "action_code": "get_cpu", "group": "sys", "icon": "📊", "label_zh": "CPU状态", "label_en": "CPU Status", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "memory", "action_code": "get_memory", "group": "sys", "icon": "🧠", "label_zh": "内存状态", "label_en": "Memory Status", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "environment", "action_code": "get_temperature", "group": "sys", "icon": "🌡️", "label_zh": "环境温度", "label_en": "Temperature", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "fan", "action_code": "get_fans", "group": "sys", "icon": "🌀", "label_zh": "风扇状态", "label_en": "Fan Status", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "power", "action_code": "get_power", "group": "sys", "icon": "🔌", "label_zh": "电源状态", "label_en": "Power Status", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "stack", "action_code": "get_irf", "group": "sys", "icon": "📚", "label_zh": "堆叠/IRF状态", "label_en": "Stack / IRF", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "interface_description", "action_code": "get_interface_description", "group": "sys", "icon": "📝", "label_zh": "接口描述", "label_en": "Interface Description", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "logs", "action_code": "get_logbuffer", "group": "sys", "icon": "📜", "label_zh": "最近日志", "label_en": "Recent Logs", "channel": "cli", "exclude_roles": ()},
    {"operational_category": "clock", "action_code": "get_clock", "group": "sys", "icon": "🕰️", "label_zh": "系统时钟", "label_en": "System Clock", "channel": "cli", "exclude_roles": ()},
)

_SENSITIVE_ACTION_CODES = frozenset({"get_running_config", "get_startup_config"})
_OPTICAL_GROUP_RE = re.compile(r"(transceiver|xcvr|optic|dom|sfp|qsfp|xfp)", re.IGNORECASE)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.replace(microsecond=0).isoformat()


def _is_server_device(device: dict[str, Any]) -> bool:
    category = str(device.get("device_category") or "").strip().lower()
    if category == "server":
        return True
    platform = str(device.get("platform") or "").strip().lower()
    role = str(device.get("role") or "").strip().lower()
    return platform in _SERVER_PLATFORMS or role in _SERVER_ROLES


def classify_device_error(error_message: str) -> tuple[str, str]:
    """Classify a device CLI error into runtime capability status and user-facing reason."""
    raw = str(error_message or "").strip()
    low = raw.lower()
    if any(kw in low for kw in _FEATURE_DISABLED_KEYWORDS):
        return "feature_disabled", "设备侧未开启该功能"
    return "unsupported", "设备不支持该命令或型号不适用"


def record_device_action_capability(
    conn=None,
    *,
    device_id: str,
    action_code: str,
    tenant_id: str = "",
    status: str,
    reason: str = "",
    command: str = "",
    error_snippet: str = "",
    ttl_days: int = DEFAULT_CAPABILITY_TTL_DAYS,
) -> bool:
    """Persist or refresh a device-level runtime capability observation with TTL."""
    dev_id = str(device_id or "").strip()
    act = str(action_code or "").strip()
    if not dev_id or not act or status not in {"supported", "unsupported", "feature_disabled"}:
        return False
    now = _utc_now()
    expires = now + timedelta(days=max(1, min(90, int(ttl_days or DEFAULT_CAPABILITY_TTL_DAYS))))
    snippet = str(error_snippet or "").strip()[:300]
    own_conn = conn is None
    db = conn or get_db_connection()
    savepoint = "sp_device_action_cap"
    try:
        if not own_conn:
            db.execute(f"SAVEPOINT {savepoint}")
        db.execute(
            """
            INSERT INTO device_action_capabilities
                (device_id, action_code, tenant_id, status, reason, command, error_snippet, observed_at, expires_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (device_id, action_code) DO UPDATE SET
                tenant_id = EXCLUDED.tenant_id,
                status = EXCLUDED.status,
                reason = EXCLUDED.reason,
                command = EXCLUDED.command,
                error_snippet = EXCLUDED.error_snippet,
                observed_at = EXCLUDED.observed_at,
                expires_at = EXCLUDED.expires_at,
                updated_at = EXCLUDED.updated_at
            """,
            (
                dev_id,
                act,
                str(tenant_id or ""),
                status,
                str(reason or "")[:200],
                str(command or "")[:240],
                snippet,
                now,
                expires,
                now,
            ),
        )
        if own_conn:
            db.commit()
        else:
            db.execute(f"RELEASE SAVEPOINT {savepoint}")
        return True
    except Exception:
        if own_conn:
            try:
                db.rollback()
            except Exception:
                pass
        else:
            try:
                db.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            except Exception:
                pass
        logger.debug("Skipping device_action_capabilities persistence for %s/%s", dev_id, act, exc_info=True)
        return False
    finally:
        if own_conn:
            try:
                db.close()
            except Exception:
                pass


def clear_device_action_capabilities(device_ids: list[str], action_code: str | None = None) -> int:
    """Clear learned runtime capability entries so devices will be re-probed on next run."""
    clean_ids = [str(d).strip() for d in device_ids if str(d or "").strip()]
    if not clean_ids:
        return 0
    placeholders = ", ".join(["?"] * len(clean_ids))
    conn = get_db_connection()
    try:
        if action_code and str(action_code).strip():
            cur = conn.execute(
                f"DELETE FROM device_action_capabilities WHERE device_id IN ({placeholders}) AND action_code = ?",
                (*clean_ids, str(action_code).strip()),
            )
        else:
            cur = conn.execute(
                f"DELETE FROM device_action_capabilities WHERE device_id IN ({placeholders})",
                tuple(clean_ids),
            )
        conn.commit()
        return int(getattr(cur, "rowcount", 0) or 0)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.exception("Failed to clear device_action_capabilities")
        raise
    finally:
        conn.close()


def _load_optical_readiness(conn, device_ids: list[str]) -> tuple[set[str], set[str]]:
    """Return (devices_with_optical_sensors, devices_marked_optical_unsupported)."""
    with_sensors: set[str] = set()
    marked_unsupported: set[str] = set()
    if not device_ids:
        return with_sensors, marked_unsupported
    placeholders = ", ".join(["?"] * len(device_ids))
    try:
        sensor_rows = conn.execute(
            f"""
            SELECT DISTINCT device_id, component_class, measurement_type, COALESCE(group_name, '') AS group_name
              FROM snmp_hardware_sensors
             WHERE device_id IN ({placeholders})
               AND lifecycle_status = 'active'
            """,
            tuple(device_ids),
        ).fetchall()
        for row in sensor_rows:
            c_cls = str(row["component_class"] or "").lower()
            m_type = str(row["measurement_type"] or "").lower()
            grp = str(row["group_name"] or "")
            if "optical" in c_cls or "optical" in m_type or _OPTICAL_GROUP_RE.search(grp):
                with_sensors.add(str(row["device_id"]))
    except Exception:
        logger.debug("Unable to inspect snmp_hardware_sensors for optical readiness", exc_info=True)

    try:
        cap_rows = conn.execute(
            f"""
            SELECT device_id, last_status
              FROM snmp_hardware_capabilities
             WHERE device_id IN ({placeholders})
               AND LOWER(COALESCE(component_class, '')) IN ('optical_power', 'transceiver', 'optical')
            """,
            tuple(device_ids),
        ).fetchall()
        status_by_device: dict[str, set[str]] = {}
        for row in cap_rows:
            status_by_device.setdefault(str(row["device_id"]), set()).add(str(row["last_status"] or "").lower())
        for dev_id, statuses in status_by_device.items():
            if dev_id not in with_sensors and statuses and statuses <= {"unsupported", "not_found"}:
                marked_unsupported.add(dev_id)
    except Exception:
        logger.debug("Unable to inspect snmp_hardware_capabilities for optical readiness", exc_info=True)

    return with_sensors, marked_unsupported


def _load_runtime_capabilities(conn, device_ids: list[str]) -> dict[tuple[str, str], dict[str, Any]]:
    if not device_ids:
        return {}
    placeholders = ", ".join(["?"] * len(device_ids))
    now = _utc_now()
    result: dict[tuple[str, str], dict[str, Any]] = {}
    try:
        rows = conn.execute(
            f"""
            SELECT device_id, action_code, status, reason, command, error_snippet, observed_at, expires_at
              FROM device_action_capabilities
             WHERE device_id IN ({placeholders})
               AND expires_at > ?
            """,
            (*device_ids, now),
        ).fetchall()
        for row in rows:
            item = dict(row)
            result[(str(item["device_id"]), str(item["action_code"]))] = item
    except Exception:
        logger.debug("device_action_capabilities query skipped", exc_info=True)
    return result


def evaluate_quick_ops_capabilities(
    device_ids: list[str],
    *,
    user: dict[str, Any],
    authorize_device: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Compute static + runtime Quick-Ops capabilities for a set of devices."""
    from core.textfsm import list_templates
    from services.operational_data_service import (
        COMMAND_CATALOG,
        _normalize_platform,
        resolve_device_platform_context,
        resolve_textfsm_operation_fallback,
    )
    from services.platform_registry_service import ACTION_DEFINITIONS

    deduped_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in device_ids:
        clean = str(raw_id or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            deduped_ids.append(clean)
    if not deduped_ids:
        return {
            "devices": [],
            "actions": [],
            "published_commands": [],
            "runtime_capability_count": 0,
        }
    if len(deduped_ids) > MAX_CAPABILITY_DEVICES:
        raise ValueError(f"At most {MAX_CAPABILITY_DEVICES} devices may be queried at once")

    action_defs_by_code = {str(d["action_code"]): d for d in ACTION_DEFINITIONS}
    is_admin = str(user.get("role") or "") == "Administrator"

    placeholders = ", ".join(["?"] * len(deduped_ids))
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT d.*,
                   p.id AS profile_id,
                   p.platform_code AS profile_platform_code,
                   p.parser_platform AS profile_parser_platform,
                   p.connection_driver AS profile_connection_driver,
                   p.vendor AS profile_vendor,
                   p.current_release_id,
                   r.release_number,
                   r.status AS release_status
              FROM devices d
              LEFT JOIN platform_profiles p ON p.id = d.platform_profile_id
              LEFT JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
             WHERE d.id IN ({placeholders})
            """,
            tuple(deduped_ids),
        ).fetchall()
        devices_by_id = {str(r["id"]): dict(r) for r in rows}
        ordered_devices = [devices_by_id[did] for did in deduped_ids if did in devices_by_id]

        for dev in ordered_devices:
            if authorize_device is not None:
                authorize_device(user, dev)

        release_ids = sorted({str(d["current_release_id"]) for d in ordered_devices if d.get("current_release_id")})
        release_actions: dict[str, dict[str, str]] = {}
        if release_ids:
            rel_ph = ", ".join(["?"] * len(release_ids))
            act_rows = conn.execute(
                f"SELECT release_id, action_code, command FROM platform_release_actions WHERE release_id IN ({rel_ph})",
                tuple(release_ids),
            ).fetchall()
            for r in act_rows:
                cmd = str(r["command"] or "").strip()
                if cmd:
                    release_actions.setdefault(str(r["release_id"]), {})[str(r["action_code"])] = cmd

        runtime_caps = _load_runtime_capabilities(conn, [str(d["id"]) for d in ordered_devices])
        optical_sensors_devs, optical_unsupported_devs = _load_optical_readiness(conn, [str(d["id"]) for d in ordered_devices])
    finally:
        conn.close()

    # Load TextFSM templates catalog once if any bound device needs fallback evaluation
    templates_catalog: list[dict[str, Any]] | None = None
    device_contexts: dict[str, dict[str, Any]] = {}
    for dev in ordered_devices:
        device_contexts[str(dev["id"])] = resolve_device_platform_context(dev)

    def _get_templates_catalog() -> list[dict[str, Any]]:
        nonlocal templates_catalog
        if templates_catalog is None:
            try:
                templates_catalog = list_templates()
            except Exception:
                templates_catalog = []
        return templates_catalog

    device_summaries = [
        {
            "id": str(dev["id"]),
            "hostname": str(dev.get("hostname") or dev.get("ip_address") or dev["id"]),
            "ip_address": str(dev.get("ip_address") or ""),
            "platform": str(dev.get("platform") or ""),
            "profile_platform_code": str(dev.get("profile_platform_code") or ""),
            "role": str(dev.get("role") or ""),
            "is_server": _is_server_device(dev),
            "registry_bound": bool(dev.get("platform_profile_id") and dev.get("current_release_id")),
        }
        for dev in ordered_devices
    ]

    total_devices = len(ordered_devices)
    actions_out: list[dict[str, Any]] = []
    runtime_blocked_count = 0

    for item in QUICK_OPS_ACTION_CATALOG:
        category = item["operational_category"]
        action_code = item["action_code"]
        channel = item["channel"]
        exclude_roles = set(item.get("exclude_roles") or ())

        supported_device_ids: list[str] = []
        unsupported_devices: list[dict[str, Any]] = []
        commands_by_device: dict[str, str] = {}
        sources_used: set[str] = set()
        has_runtime_block = False

        for dev in ordered_devices:
            dev_id = str(dev["id"])
            hostname = str(dev.get("hostname") or dev.get("ip_address") or dev_id)
            role = str(dev.get("role") or "").strip().lower()
            ctx = device_contexts[dev_id]

            # 1. Server / non-network check
            if _is_server_device(dev):
                unsupported_devices.append({
                    "device_id": dev_id,
                    "hostname": hostname,
                    "reason": "服务器节点不支持网络设备快捷操作",
                    "source": "device_type",
                    "runtime_detected": False,
                })
                continue

            # 2. Role exclusion check
            if role and role in exclude_roles:
                unsupported_devices.append({
                    "device_id": dev_id,
                    "hostname": hostname,
                    "reason": f"设备角色 ({role}) 不适用该查询",
                    "source": "role_policy",
                    "runtime_detected": False,
                })
                continue

            # 3. Runtime learned block check (takes precedence over static optimism)
            rt = runtime_caps.get((dev_id, action_code))
            if rt and str(rt.get("status") or "") in {"unsupported", "feature_disabled"}:
                has_runtime_block = True
                runtime_blocked_count += 1
                unsupported_devices.append({
                    "device_id": dev_id,
                    "hostname": hostname,
                    "reason": str(rt.get("reason") or "运行时检测到设备不支持"),
                    "error_snippet": str(rt.get("error_snippet") or ""),
                    "source": "runtime",
                    "status": str(rt.get("status")),
                    "runtime_detected": True,
                    "observed_at": _iso(rt.get("observed_at")) if isinstance(rt.get("observed_at"), datetime) else str(rt.get("observed_at") or ""),
                    "expires_at": _iso(rt.get("expires_at")) if isinstance(rt.get("expires_at"), datetime) else str(rt.get("expires_at") or ""),
                })
                continue

            # 4. Static channel/platform check
            if channel == "snmp" and category == "transceiver":
                if dev_id in optical_sensors_devs:
                    supported_device_ids.append(dev_id)
                    sources_used.add("snmp_inventory")
                elif dev.get("snmp_collection_enabled") is False:
                    unsupported_devices.append({
                        "device_id": dev_id,
                        "hostname": hostname,
                        "reason": "设备已关闭 SNMP 采集",
                        "source": "snmp_policy",
                        "runtime_detected": False,
                    })
                elif dev_id in optical_unsupported_devs:
                    unsupported_devices.append({
                        "device_id": dev_id,
                        "hostname": hostname,
                        "reason": "SNMP 硬件探测未发现光模块传感器",
                        "source": "snmp_inventory",
                        "runtime_detected": False,
                    })
                elif str(dev.get("snmp_credential_id") or "").strip() or str(dev.get("snmp_community") or "").strip():
                    supported_device_ids.append(dev_id)
                    sources_used.add("snmp")
                else:
                    unsupported_devices.append({
                        "device_id": dev_id,
                        "hostname": hostname,
                        "reason": "未配置 SNMP 凭据且无本地光模块采集记录",
                        "source": "snmp_policy",
                        "runtime_detected": False,
                    })
                continue

            # CLI action static resolution
            release_id = str(dev.get("current_release_id") or "")
            is_bound = bool(dev.get("platform_profile_id"))
            if is_bound:
                if not release_id:
                    unsupported_devices.append({
                        "device_id": dev_id,
                        "hostname": hostname,
                        "reason": "设备绑定的平台 Profile 尚无已发布版本",
                        "source": "platform_registry",
                        "runtime_detected": False,
                    })
                    continue
                pub_cmd = (release_actions.get(release_id) or {}).get(action_code)
                if pub_cmd:
                    supported_device_ids.append(dev_id)
                    commands_by_device[dev_id] = pub_cmd
                    sources_used.add("platform_registry")
                    continue
                # Check exact safe TextFSM fallback (matches runtime _collect_registry_categories behavior)
                fb_plan = resolve_textfsm_operation_fallback(
                    dev,
                    operational_category=category,
                    action_code=action_code,
                    templates_catalog=_get_templates_catalog(),
                )
                fb_cmds = fb_plan.get("commands") or []
                if fb_plan.get("status") == "supported" and fb_cmds:
                    supported_device_ids.append(dev_id)
                    commands_by_device[dev_id] = str(fb_cmds[0].get("command") or "")
                    sources_used.add("textfsm_fallback")
                else:
                    unsupported_devices.append({
                        "device_id": dev_id,
                        "hostname": hostname,
                        "reason": "当前平台发布版本未配置该动作",
                        "source": "platform_registry",
                        "runtime_detected": False,
                    })
            else:
                norm_plat = _normalize_platform(ctx.get("catalog_platform") or ctx.get("public_platform") or str(dev.get("platform") or ""))
                legacy_cmds = (COMMAND_CATALOG.get(norm_plat) or {}).get(category) or []
                if legacy_cmds:
                    supported_device_ids.append(dev_id)
                    commands_by_device[dev_id] = str(legacy_cmds[0])
                    sources_used.add("legacy_catalog")
                else:
                    unsupported_devices.append({
                        "device_id": dev_id,
                        "hostname": hostname,
                        "reason": f"平台 {norm_plat or 'unknown'} 未配置该命令",
                        "source": "legacy_catalog",
                        "runtime_detected": False,
                    })

        sup_count = len(supported_device_ids)
        if sup_count == total_devices and total_devices > 0:
            support_status = "all"
        elif sup_count > 0:
            support_status = "partial"
        else:
            support_status = "none"

        sample_command = next((c for c in commands_by_device.values() if c), "")
        actions_out.append({
            "operational_category": category,
            "action_code": action_code,
            "group": item["group"],
            "icon": item["icon"],
            "label_zh": item["label_zh"],
            "label_en": item["label_en"],
            "channel": channel,
            "support_status": support_status,
            "supported_count": sup_count,
            "total_count": total_devices,
            "supported_device_ids": supported_device_ids,
            "unsupported_devices": unsupported_devices,
            "sample_command": sample_command,
            "commands_by_device": commands_by_device,
            "sources": sorted(sources_used),
            "runtime_detected": has_runtime_block,
        })

    # Aggregate published read-only commands for custom command autocomplete
    exclude_roles_by_action: dict[str, set[str]] = {
        str(item["action_code"]): set(item.get("exclude_roles") or ())
        for item in QUICK_OPS_ACTION_CATALOG
    }
    cmd_agg: dict[str, dict[str, Any]] = {}
    for dev in ordered_devices:
        if _is_server_device(dev):
            continue
        dev_id = str(dev["id"])
        role = str(dev.get("role") or "").strip().lower()
        release_id = str(dev.get("current_release_id") or "")
        if not release_id:
            continue
        for act_code, cmd_str in (release_actions.get(release_id) or {}).items():
            if act_code in _SENSITIVE_ACTION_CODES and not is_admin:
                continue
            if role and role in exclude_roles_by_action.get(act_code, set()):
                continue
            rt = runtime_caps.get((dev_id, act_code))
            if rt and str(rt.get("status") or "") in {"unsupported", "feature_disabled"}:
                continue
            if "{{" in cmd_str:
                # Skip parameterized templates requiring runtime VRF parameters in direct free-text runner
                continue
            key = f"{act_code}::{cmd_str.lower()}"
            defn = action_defs_by_code.get(act_code) or {}
            entry = cmd_agg.setdefault(
                key,
                {
                    "command": cmd_str,
                    "action_code": act_code,
                    "name_zh": str(defn.get("name_zh") or act_code),
                    "name_en": str(defn.get("name_en") or act_code),
                    "supported_device_ids": [],
                },
            )
            if dev_id not in entry["supported_device_ids"]:
                entry["supported_device_ids"].append(dev_id)

    published_commands = sorted(
        [
            {
                **entry,
                "supported_count": len(entry["supported_device_ids"]),
                "total_count": total_devices,
            }
            for entry in cmd_agg.values()
        ],
        key=lambda x: (-x["supported_count"], x["command"].lower()),
    )

    return {
        "devices": device_summaries,
        "actions": actions_out,
        "published_commands": published_commands,
        "runtime_capability_count": runtime_blocked_count,
    }


__all__ = [
    "DEFAULT_CAPABILITY_TTL_DAYS",
    "QUICK_OPS_ACTION_CATALOG",
    "classify_device_error",
    "clear_device_action_capabilities",
    "evaluate_quick_ops_capabilities",
    "record_device_action_capability",
]
