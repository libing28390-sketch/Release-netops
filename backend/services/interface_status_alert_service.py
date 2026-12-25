"""Poll complete IF-MIB snapshots (VictoriaMetrics-first with SNMP fallback) and evaluate interface alert rules."""
from __future__ import annotations
import json
import logging
import math
import os
import time
import urllib.parse
import urllib.request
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
_IF_STATUS_CODE_MAP = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notpresent", 7: "lowerlayerdown"}


def _vm_base_url() -> str:
    return os.environ.get("VICTORIAMETRICS_URL", "http://victoriametrics:8428").strip().rstrip("/")


def _query_vm_vector(promql: str, *, base_url: str | None = None, timeout: float = 3.0) -> tuple[bool, list[dict[str, Any]]]:
    """Query VictoriaMetrics /api/v1/query and return ``(reachable, result_entries)``."""
    target_base = (base_url if base_url is not None else _vm_base_url()).strip().rstrip("/")
    if not target_base:
        return False, []
    url = f"{target_base}/api/v1/query?{urllib.parse.urlencode({'query': promql})}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if not (200 <= int(getattr(resp, "status", 200)) < 300):
                return False, []
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        logger.debug("VictoriaMetrics query unreachable for interface alert evaluation", exc_info=True)
        return False, []
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return False, []
    data = payload.get("data")
    results = data.get("result") if isinstance(data, dict) else None
    return True, results if isinstance(results, list) else []


def _build_vm_identity_map(devices_by_id: dict[str, dict[str, Any]] | None) -> dict[tuple[str, str], str | None]:
    """Map unique ``(tenant_id, asset_id) -> device_id``; collisions map to ``None``."""
    mapping: dict[tuple[str, str], str | None] = {}
    for dev_id, dev in (devices_by_id or {}).items():
        did = str(dev_id or "").strip()
        if not did:
            continue
        tid = str(dev.get("tenant_id") or "").strip() or "tenant-default"
        aid = str(dev.get("asset_id") or dev.get("id") or did).strip()
        if not aid:
            continue
        key = (tid, aid)
        if key in mapping and mapping[key] != did:
            mapping[key] = None  # ambiguous shared asset_id
        else:
            mapping[key] = did
    return mapping

def _resolve_vm_metric_device_id(
    metric: dict[str, Any],
    *,
    devices_by_id: dict[str, dict[str, Any]] | None = None,
    identity_map: dict[tuple[str, str], str | None] | None = None,
) -> str:
    explicit = str(metric.get("device_id") or "").strip()
    tid = str(metric.get("tenant_id") or "").strip() or "tenant-default"
    aid = str(metric.get("asset_id") or "").strip()
    mapped = ""
    if identity_map is not None and aid:
        cand = identity_map.get((tid, aid))
        if cand is None and (tid, aid) in identity_map:
            return ""  # ambiguous shared asset_id
        mapped = cand or ""
    if explicit:
        if devices_by_id is not None and explicit not in devices_by_id:
            return ""
        if mapped and mapped != explicit:
            return ""  # explicit label disagrees with (tenant_id, asset_id)
        return explicit
    return mapped

def _parse_strict_status_code(value: float, valid_codes: set[int]) -> int | None:
    if not math.isfinite(value) or not value.is_integer():
        return None
    code = int(value)
    return code if code in valid_codes else None

def _parse_vm_sample_timestamp(raw: Any) -> float | None:
    try:
        ts = float(raw)
    except (TypeError, ValueError):
        return None
    return ts if math.isfinite(ts) and ts > 0 else None

def _extract_vm_interface_series(
    entries: list[dict[str, Any]],
    *,
    devices_by_id: dict[str, dict[str, Any]] | None = None,
    identity_map: dict[tuple[str, str], str | None] | None = None,
    prefer_if_index: bool = False,
) -> dict[tuple[str, str], tuple[str, float]]:
    """Map ``(device_id, key) -> (raw_if_name, float_value)`` preferring newest timestamp and dropping conflicts."""
    if identity_map is None and devices_by_id is not None:
        identity_map = _build_vm_identity_map(devices_by_id)
    mapped: dict[tuple[str, str], tuple[str, float, float]] = {}
    conflicts: set[tuple[str, str]] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        metric = entry.get("metric")
        raw_val = entry.get("value")
        if not isinstance(metric, dict) or not isinstance(raw_val, (list, tuple)) or len(raw_val) < 2:
            continue
        device_id = _resolve_vm_metric_device_id(metric, devices_by_id=devices_by_id, identity_map=identity_map)
        if_name = str(metric.get("ifName") or metric.get("ifDescr") or "").strip()
        norm_name = normalize_interface_name(if_name)
        if not device_id or not norm_name:
            continue
        try:
            numeric = float(raw_val[1])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(numeric):
            continue
        ts = _parse_vm_sample_timestamp(raw_val[0]) or 0.0
        raw_idx = str(metric.get("ifIndex") or "").strip()
        series_key = raw_idx if (prefer_if_index and raw_idx.isdigit() and int(raw_idx) > 0) else norm_name
        key = (device_id, series_key)
        if key in conflicts:
            continue
        existing = mapped.get(key)
        if existing is None or ts > existing[2]:
            mapped[key] = (if_name, numeric, ts)
        elif ts == existing[2] and numeric != existing[1]:
            conflicts.add(key)
            mapped.pop(key, None)
    return {k: (v[0], v[1]) for k, v in mapped.items()}


def _query_vm_interface_statuses(
    *,
    base_url: str | None = None,
    devices_by_id: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, dict[str, list[dict[str, Any]]]]:
    """Fetch complete, fresh IF-MIB oper/admin status pairs from VictoriaMetrics."""
    from datetime import datetime, timezone
    selector = '{job="network_snmp"}' if devices_by_id is not None else ""
    ok_oper, oper_entries = _query_vm_vector(f"last_over_time(ifOperStatus{selector}[5m])", base_url=base_url)
    if not ok_oper:
        return False, {}
    ok_admin, admin_entries = _query_vm_vector(f"last_over_time(ifAdminStatus{selector}[5m])", base_url=base_url)
    if not ok_admin:
        return False, {}
    ok_oper_ts, oper_ts_entries = _query_vm_vector(f"tlast_over_time(ifOperStatus{selector}[5m])", base_url=base_url)
    ok_admin_ts, admin_ts_entries = _query_vm_vector(f"tlast_over_time(ifAdminStatus{selector}[5m])", base_url=base_url)
    if not (ok_oper_ts and ok_admin_ts):
        return False, {}
    identity_map = _build_vm_identity_map(devices_by_id) if devices_by_id is not None else None
    oper_map = _extract_vm_interface_series(oper_entries, devices_by_id=devices_by_id, identity_map=identity_map, prefer_if_index=True)
    admin_map = _extract_vm_interface_series(admin_entries, devices_by_id=devices_by_id, identity_map=identity_map, prefer_if_index=True)
    oper_ts_map = _extract_vm_interface_series(oper_ts_entries, devices_by_id=devices_by_id, identity_map=identity_map, prefer_if_index=True)
    admin_ts_map = _extract_vm_interface_series(admin_ts_entries, devices_by_id=devices_by_id, identity_map=identity_map, prefer_if_index=True)

    try:
        max_age_sec = max(60.0, min(600.0, float(os.environ.get("INTERFACE_ALERT_VM_MAX_AGE_SECONDS", "150") or "150")))
    except (TypeError, ValueError):
        max_age_sec = 150.0
    max_future_skew_sec = 30.0
    now_ts = datetime.now(timezone.utc).timestamp()

    oper_indices: dict[str, set[str]] = {}
    admin_indices: dict[str, set[str]] = {}
    for dev_id, idx_key in oper_map:
        oper_indices.setdefault(dev_id, set()).add(idx_key)
    for dev_id, idx_key in admin_map:
        admin_indices.setdefault(dev_id, set()).add(idx_key)

    by_device: dict[str, list[dict[str, Any]]] = {}
    for dev_id in set(oper_indices) | set(admin_indices):
        o_set = oper_indices.get(dev_id, set())
        a_set = admin_indices.get(dev_id, set())
        if not o_set or o_set != a_set:
            continue
        rows: list[dict[str, Any]] = []
        valid = True
        for idx_key in sorted(o_set):
            key = (dev_id, idx_key)
            if_name, oper_val = oper_map[key]
            _, admin_val = admin_map[key]
            oper_code = _parse_strict_status_code(oper_val, {1, 2, 3, 4, 5, 6, 7})
            admin_code = _parse_strict_status_code(admin_val, {1, 2, 3})
            o_ts_entry = oper_ts_map.get(key)
            a_ts_entry = admin_ts_map.get(key)
            if oper_code is None or admin_code is None or o_ts_entry is None or a_ts_entry is None:
                valid = False
                break
            obs_ts = min(o_ts_entry[1], a_ts_entry[1])
            age_sec = now_ts - obs_ts
            if age_sec < -max_future_skew_sec or age_sec > max_age_sec:
                valid = False
                break
            rows.append({
                "name": if_name,
                "if_index": int(idx_key) if idx_key.isdigit() else None,
                "status": _IF_STATUS_CODE_MAP[oper_code],
                "oper_status": _IF_STATUS_CODE_MAP[oper_code],
                "admin_status": _IF_STATUS_CODE_MAP[admin_code],
                "oper_status_quality": "observed",
                "observed_at": datetime.fromtimestamp(obs_ts, tz=timezone.utc).isoformat(timespec="seconds"),
            })
        if valid and rows:
            by_device[dev_id] = rows
    return True, by_device


def evaluate_vm_interface_metric_alerts(
    devices_by_id: dict[str, dict[str, Any]] | None = None,
    *,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Evaluate interface_util and interface_error_rate_high rules from raw VictoriaMetrics vectors."""
    from services import background_monitor_service as bms

    # Query raw single metrics without cross-series `/ on(...)` or `+` joins so one
    # device's label churn cannot cause a batch-wide many-to-many error or strip ifName.
    ok_in, in_entries = _query_vm_vector("rate(ifHCInOctets[5m])", base_url=base_url)
    if not ok_in:
        return {"vm_available": False, "util_evaluated": 0, "error_rate_evaluated": 0, "alerts_active": 0, "alerts_resolved": 0}
    ok_out, out_entries = _query_vm_vector("rate(ifHCOutOctets[5m])", base_url=base_url)
    ok_hs, hs_entries = _query_vm_vector("ifHighSpeed", base_url=base_url)
    ok_in_err, in_err_entries = _query_vm_vector("rate(ifInErrors[5m])", base_url=base_url)
    ok_out_err, out_err_entries = _query_vm_vector("rate(ifOutErrors[5m])", base_url=base_url)
    ok_hc_in_pkt, hc_in_pkt_entries = _query_vm_vector("rate(ifHCInUcastPkts[5m])", base_url=base_url)
    ok_hc_out_pkt, hc_out_pkt_entries = _query_vm_vector("rate(ifHCOutUcastPkts[5m])", base_url=base_url)
    if not (ok_out and ok_hs and ok_in_err and ok_out_err and ok_hc_in_pkt and ok_hc_out_pkt):
        return {"vm_available": False, "util_evaluated": 0, "error_rate_evaluated": 0, "alerts_active": 0, "alerts_resolved": 0}

    if devices_by_id is None:
        conn = get_db_connection()
        try:
            devices_by_id = {
                str(r["id"]): dict(r)
                for r in conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
            }
        finally:
            conn.close()

    identity_map = _build_vm_identity_map(devices_by_id)
    in_map = _extract_vm_interface_series(in_entries, devices_by_id=devices_by_id, identity_map=identity_map)
    out_map = _extract_vm_interface_series(out_entries, devices_by_id=devices_by_id, identity_map=identity_map)
    hs_map = _extract_vm_interface_series(hs_entries, devices_by_id=devices_by_id, identity_map=identity_map)
    in_err_map = _extract_vm_interface_series(in_err_entries, devices_by_id=devices_by_id, identity_map=identity_map)
    out_err_map = _extract_vm_interface_series(out_err_entries, devices_by_id=devices_by_id, identity_map=identity_map)
    hc_in_pkt_map = _extract_vm_interface_series(hc_in_pkt_entries, devices_by_id=devices_by_id, identity_map=identity_map)
    hc_out_pkt_map = _extract_vm_interface_series(hc_out_pkt_entries, devices_by_id=devices_by_id, identity_map=identity_map)

    util_pairs = {k for k in (set(in_map) & set(out_map))}
    missing_hs = any((hs_map[k][1] if k in hs_map else 0.0) <= 0 for k in util_pairs)
    speed_map: dict[tuple[str, str], tuple[str, float]] = {}
    if missing_hs:
        ok_spd, spd_entries = _query_vm_vector("ifSpeed", base_url=base_url)
        if not ok_spd:
            return {"vm_available": False, "util_evaluated": 0, "error_rate_evaluated": 0, "alerts_active": 0, "alerts_resolved": 0}
        speed_map = _extract_vm_interface_series(spd_entries, devices_by_id=devices_by_id, identity_map=identity_map)

    err_pairs = {k for k in (set(in_err_map) & set(out_err_map))}
    missing_hc_pkts = any(k not in hc_in_pkt_map or k not in hc_out_pkt_map for k in err_pairs)
    u32_in_pkt_map: dict[tuple[str, str], tuple[str, float]] = {}
    u32_out_pkt_map: dict[tuple[str, str], tuple[str, float]] = {}
    if missing_hc_pkts:
        ok_u32_in, u32_in_entries = _query_vm_vector("rate(ifInUcastPkts[5m])", base_url=base_url)
        ok_u32_out, u32_out_entries = _query_vm_vector("rate(ifOutUcastPkts[5m])", base_url=base_url)
        if not (ok_u32_in and ok_u32_out):
            return {"vm_available": False, "util_evaluated": 0, "error_rate_evaluated": 0, "alerts_active": 0, "alerts_resolved": 0}
        u32_in_pkt_map = _extract_vm_interface_series(u32_in_entries, devices_by_id=devices_by_id, identity_map=identity_map)
        u32_out_pkt_map = _extract_vm_interface_series(u32_out_entries, devices_by_id=devices_by_id, identity_map=identity_map)

    open_alerts = bms.open_alerts
    tr_states = getattr(bms, "alert_transition_states", {})

    util_evaluated = 0
    err_evaluated = 0
    alerts_active = 0
    alerts_resolved = 0

    for key in sorted(util_pairs):
        device_id, norm_name = key
        device = devices_by_id.get(device_id)
        if not device:
            continue
        hs_mbps = hs_map[key][1] if key in hs_map else 0.0
        speed_bps = hs_mbps * 1e6 if hs_mbps > 0 else (speed_map[key][1] if key in speed_map and speed_map[key][1] > 0 else 0.0)
        if speed_bps <= 0:
            continue
        in_name, in_bps = in_map[key]
        out_name, out_bps = out_map[key]
        in_pct = (in_bps * 8.0 / speed_bps) * 100.0
        out_pct = (out_bps * 8.0 / speed_bps) * 100.0
        if_name = in_name or out_name
        peak_pct = max(0.0, in_pct, out_pct)
        direction = "入向" if in_pct >= out_pct else "出向"
        ip = str(device.get("ip_address") or "")
        dev_label = str(device.get("hostname") or ip or device_id)
        rule = bms.resolve_alert_rule("interface_util", device_row=device, ip_address=ip, interface_name=if_name)
        thresh = float(rule["threshold"]) if rule and rule.get("threshold") is not None else None
        dedupe_key = f"if_util:{device_id}:{norm_name}"
        if not rule or thresh is None:
            continue
        util_evaluated += 1
        is_active = peak_pct >= thresh
        if is_active or dedupe_key in open_alerts or dedupe_key in tr_states:
            bms.set_alert_state(
                dedupe_key,
                is_active,
                str(rule.get("severity") or "major"),
                "Interface Utilization High",
                (
                    f"{dev_label} 接口 {if_name} {direction}利用率达到 {peak_pct:.1f}%，超过阈值 {thresh:g}%"
                    if is_active
                    else f"{dev_label} 接口 {if_name} 带宽利用率已恢复（当前 {peak_pct:.1f}%）"
                ),
                device_id,
                interface_name=if_name,
                ip_address=ip,
                status="active" if is_active else "resolved",
                rule=rule,
                source="network_monitor",
            )
            alerts_active += int(is_active)
            alerts_resolved += int(not is_active)

    for key in sorted(err_pairs):
        # Missing packet denominator (both HC and 32-bit pairs incomplete) is unknown (E03).
        if key in hc_in_pkt_map and key in hc_out_pkt_map:
            pkt_pps = max(0.0, hc_in_pkt_map[key][1]) + max(0.0, hc_out_pkt_map[key][1])
        elif key in u32_in_pkt_map and key in u32_out_pkt_map:
            pkt_pps = max(0.0, u32_in_pkt_map[key][1]) + max(0.0, u32_out_pkt_map[key][1])
        else:
            continue
        device_id, norm_name = key
        device = devices_by_id.get(device_id)
        if not device:
            continue
        in_err_name, in_err_pps = in_err_map[key]
        out_err_name, out_err_pps = out_err_map[key]
        if_name = in_err_name or out_err_name
        err_pps = max(0.0, in_err_pps) + max(0.0, out_err_pps)
        total_pps = pkt_pps + err_pps
        err_rate_pct = (err_pps / total_pps) * 100.0 if total_pps > 0 else 0.0
        ip = str(device.get("ip_address") or "")
        dev_label = str(device.get("hostname") or ip or device_id)
        rule = bms.resolve_alert_rule("interface_error_rate_high", device_row=device, ip_address=ip, interface_name=if_name)
        thresh = float(rule["threshold"]) if rule and rule.get("threshold") is not None else None
        dedupe_key = f"if_error_rate:{device_id}:{norm_name}"
        if not rule or thresh is None:
            continue
        err_evaluated += 1
        # Idle observed link (err_pps == 0 and pkt_pps == 0) is allowed to resolve.
        is_active = err_pps > 0 and err_rate_pct >= thresh
        if is_active or dedupe_key in open_alerts or dedupe_key in tr_states:
            bms.set_alert_state(
                dedupe_key,
                is_active,
                str(rule.get("severity") or "major"),
                "Interface Error Rate High",
                (
                    f"{dev_label} 接口 {if_name} 错包率达到 {err_rate_pct:.2f}%（{err_pps:.2f} pps），超过阈值 {thresh:g}%"
                    if is_active
                    else f"{dev_label} 接口 {if_name} 错包率已恢复（当前 {err_rate_pct:.2f}%）"
                ),
                device_id,
                interface_name=if_name,
                ip_address=ip,
                status="active" if is_active else "resolved",
                rule=rule,
                source="network_monitor",
            )
            alerts_active += int(is_active)
            alerts_resolved += int(not is_active)

    return {
        "vm_available": True,
        "util_evaluated": util_evaluated,
        "error_rate_evaluated": err_evaluated,
        "alerts_active": alerts_active,
        "alerts_resolved": alerts_resolved,
    }

def _load_previous_statuses(device_id: str) -> dict[str, dict[str, str]]:
    connection = get_db_connection()
    try:
        rows = connection.execute(
            """SELECT interface_name, admin_status, oper_status, interface_type, description
               FROM interfaces WHERE device_id = ?""",
            (device_id,),
        ).fetchall()
        return {
            normalize_interface_name(str(row["interface_name"] or "")): {
                "interface_name": str(row["interface_name"] or ""),
                "admin_status": str(row["admin_status"] or "unknown").strip().lower(),
                "oper_status": str(row["oper_status"] or "unknown").strip().lower(),
                "interface_type": str(row["interface_type"] or "").strip().lower(),
                "description": str(row["description"] or "").strip(),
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
    from services.collection_plan_service import should_collect
    from services.interface_collection_service import ( _collect_snmp_interface_domains,  _upsert_snmp_interfaces,  is_online_network_device_for_interface_collection,)
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    if not is_online_network_device_for_interface_collection(device):
        return {"device_id": device_id, "status": "skipped", "reason": "not_online_network_device"}
    if not is_snmp_collection_enabled(device):
        return {"device_id": device_id, "status": "skipped", "reason": "snmp_collection_disabled"}
    if not should_collect(device, "interface_status"):
        return {"device_id": device_id, "status": "skipped", "reason": "collection_policy_disabled"}
    previous = _load_previous_statuses(device_id)
    domains = _collect_snmp_interface_domains( device,  collect_interfaces=True,  collect_vlans=False, collect_addresses=False,)
    interfaces = domains.get("interfaces") or []
    if not domains.get("complete", {}).get("interface_status") or not interfaces:
        errors = domains.get("errors") or {}
        return { "device_id": device_id,  "status": "failed",  "reason": str(errors.get("interface_status") or "incomplete_if_mib_snapshot"),}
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
    from services import background_monitor_service as bms
    open_alerts, resolve_alert_rule, set_alert_state = bms.open_alerts, bms.resolve_alert_rule, bms.set_alert_state
    tr_states = getattr(bms, "alert_transition_states", {})
    device = snapshot["device"]
    device_id = str(device.get("id") or "")
    ip_address = str(device.get("ip_address") or "")
    device_label = str(device.get("hostname") or ip_address or device_id)
    previous = snapshot["previous"]
    interconnect_names = snapshot["interconnect_names"]
    active_count = 0
    resolved_count = 0
    device_offline = f"dev_offline:{device_id}" in open_alerts
    # Pre-scan interfaces transitioning UP -> DOWN (or already open DOWN) for batch storm aggregation.
    batch_down_names: list[str] = []
    first_down_rule: dict[str, Any] | None = None
    for item in snapshot["interfaces"]:
        if not isinstance(item, dict):
            continue
        iname = str(item.get("name") or item.get("interface") or "").strip()
        nname = normalize_interface_name(iname)
        if not iname or not nname:
            continue
        op = _status(item.get("status") or item.get("oper_status"))
        if op not in {"up", "down", "lower layer down", "lowerlayerdown"} or item.get("oper_status_quality") not in (None, "observed"):
            continue
        if _operational_down(op):
            pr = previous.get(nname) or {}
            if _status(pr.get("oper_status")) == "up" or f"if_down:{device_id}:{nname}" in open_alerts:
                batch_down_names.append(iname)
    agg_threshold = max(2, int(os.environ.get("INTERFACE_ALERT_AGGREGATE_THRESHOLD", "3") or "3"))
    agg_active = len(batch_down_names) >= agg_threshold
    suppress_single_notify = device_offline or agg_active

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
        was_up = previous_oper == "up"
        desc = str(item.get("description") or prior.get("description") or "").strip()
        desc_suffix = f"（{desc}）" if desc else ""
        disabled = admin == "down"
        admin_hint = "（管理状态：down，疑似手工 shutdown）" if disabled else ""
        is_down = _operational_down(oper)
        down_rule = resolve_alert_rule( "interface_down", device_row=device, ip_address=ip_address,  interface_name=interface_name,)
        if down_rule and first_down_rule is None:
            first_down_rule = down_rule
        down_key = f"if_down:{device_id}:{normalized_name}"
        down_open = down_key in open_alerts
        down_tracked = down_open or down_key in tr_states
        if down_rule and ((is_down and (was_up or down_tracked)) or (not is_down and down_tracked)):
            set_alert_state(
                down_key,
                is_down,
                down_rule.get("severity", "warning"),
                "Interface Down",
                (
                    f"{device_label} 接口 {interface_name}{desc_suffix} 状态由 UP 变为 DOWN{admin_hint}"
                    if is_down else
                    f"{device_label} 接口 {interface_name}{desc_suffix} 状态已由 DOWN 恢复为 UP"
                ),
                device_id,
                interface_name=interface_name,
                ip_address=ip_address,
                status="active" if is_down else "resolved",
                rule=down_rule,
                notify=not suppress_single_notify,
                source="network_monitor",
            )
            active_count += int(is_down)
            resolved_count += int(not is_down)
        is_interconnect = interconnect_names is not None and normalized_name in interconnect_names
        interconnect_rule = resolve_alert_rule( "interconnect_down", device_row=device, ip_address=ip_address,  interface_name=interface_name,)
        interconnect_key = f"interconnect_down:{device_id}:{normalized_name}"
        interconnect_active = bool(is_interconnect and is_down)
        interconnect_open = interconnect_key in open_alerts
        interconnect_tracked = interconnect_open or interconnect_key in tr_states
        if interconnect_rule and interconnect_names is not None and (
            (interconnect_active and (was_up or interconnect_tracked))
            or (not interconnect_active and interconnect_tracked)
        ):
            set_alert_state(
                interconnect_key,
                interconnect_active,
                interconnect_rule.get("severity", "major"),
                "Interconnect Down",
                (
                    f"{device_label} 互联接口 {interface_name}{desc_suffix} 状态由 UP 变为 DOWN{admin_hint}"
                    if interconnect_active else
                    f"{device_label} 互联接口 {interface_name}{desc_suffix} 状态已由 DOWN 恢复为 UP"
                ),
                device_id,
                interface_name=interface_name,
                ip_address=ip_address,
                status="active" if interconnect_active else "resolved",
                rule=interconnect_rule,
                notify=not suppress_single_notify,
                source="network_monitor",
            )
            active_count += int(interconnect_active)
            resolved_count += int(not interconnect_active)
        flap_rule = resolve_alert_rule( "interface_flap", device_row=device, ip_address=ip_address,  interface_name=interface_name,)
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
                ( f"{device_label} 接口 {interface_name} 在 10 分钟内发生 {transitions} 次 UP/DOWN 翻转"  if is_flapping else  f"{device_label} 接口 {interface_name} 已停止震荡"),
                device_id,
                interface_name=interface_name,
                ip_address=ip_address,
                status="active" if is_flapping else "resolved",
                rule=flap_rule,
                notify=not device_offline,
                source="network_monitor",
            )
            active_count += int(is_flapping)
            resolved_count += int(not is_flapping)
    agg_key = f"if_down_agg:{device_id}"
    if (agg_active and not device_offline and first_down_rule) or agg_key in open_alerts:
        sample = ", ".join(batch_down_names[:5])
        more = f" 等共 {len(batch_down_names)} 个接口" if len(batch_down_names) > 5 else f"（共 {len(batch_down_names)} 个接口）"
        agg_rule = first_down_rule or resolve_alert_rule("interface_down", device_row=device, ip_address=ip_address)
        if agg_rule:
            set_alert_state(
                agg_key,
                bool(agg_active and not device_offline),
                agg_rule.get("severity", "major"),
                "Interface Down Aggregate",
                (
                    f"{device_label} 发生批量接口 DOWN：{sample}{more}，已合并通知防止告警风暴"
                    if (agg_active and not device_offline) else
                    f"{device_label} 批量接口 DOWN 聚合告警已恢复"
                ),
                device_id,
                interface_name="multiple",
                ip_address=ip_address,
                status="active" if (agg_active and not device_offline) else "resolved",
                rule=agg_rule,
                notify=not device_offline,
                source="network_monitor",
            )
    return active_count, resolved_count

def run_interface_status_alert_monitor() -> dict[str, Any]:
    """Poll enabled interface-status targets (VictoriaMetrics-first, SNMP fallback) and evaluate all interface rules."""
    from services.collection_plan_service import should_collect
    from services.interface_collection_service import (
        apply_interface_observations,
        is_online_network_device_for_interface_collection,
    )
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    connection = get_db_connection()
    try:
        devices = [dict(row) for row in connection.execute(  "SELECT * FROM devices WHERE status = 'online' ORDER BY hostname, ip_address" ).fetchall()]
    finally:
        connection.close()
    targets = [ device for device in devices  if is_online_network_device_for_interface_collection(device)  and should_collect(device, "interface_status")]
    if not targets:
        return {"status": "success", "target_count": 0, "succeeded": 0, "failed": 0, "vm_reused": 0, "alerts_active": 0, "alerts_resolved": 0}

    targets_by_id = {str(d.get("id") or ""): d for d in targets if d.get("id")}
    vm_ok, vm_statuses_by_dev = _query_vm_interface_statuses(devices_by_id=targets_by_id)
    snapshots: list[dict[str, Any]] = []
    snmp_fallback_targets: list[dict[str, Any]] = []
    vm_reused = 0
    failed = 0
    for device in targets:
        device_id = str(device.get("id") or "")
        vm_ifaces = vm_statuses_by_dev.get(device_id) if vm_ok else None
        if vm_ifaces:
            try:
                previous = _load_previous_statuses(device_id)
                apply_interface_observations(device, vm_ifaces, source="snmp")
                snapshots.append({
                    "device_id": device_id,
                    "status": "success",
                    "device": device,
                    "previous": previous,
                    "interfaces": vm_ifaces,
                    "interconnect_names": _load_interconnect_names(device_id),
                })
                vm_reused += 1
                continue
            except Exception:
                logger.debug("VM interface snapshot build failed for %s; falling back to SNMP", device_id, exc_info=True)
        if not is_snmp_collection_enabled(device):
            continue
        snmp_fallback_targets.append(device)

    if snmp_fallback_targets:
        with ThreadPoolExecutor(max_workers=min(5, len(snmp_fallback_targets))) as executor:
            futures = {executor.submit(_collect_device_snapshot, device): device for device in snmp_fallback_targets}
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
            logger.warning( "Interface alert evaluation failed for %s",  snapshot.get("device_id"),  exc_info=True,)
            failed += 1

    vm_metrics_available = False
    try:
        vm_metric_summary = evaluate_vm_interface_metric_alerts(targets_by_id)
        vm_metrics_available = bool(vm_metric_summary.get("vm_available"))
        alerts_active += int(vm_metric_summary.get("alerts_active") or 0)
        alerts_resolved += int(vm_metric_summary.get("alerts_resolved") or 0)
    except Exception:
        logger.warning("VM interface utilization/error-rate alert evaluation failed", exc_info=True)

    return {
        "status": "partial" if failed else "success",
        "target_count": len(targets),
        "succeeded": len(snapshots),
        "failed": failed,
        "vm_reused": vm_reused,
        "vm_metrics_available": vm_metrics_available,
        "alerts_active": alerts_active,
        "alerts_resolved": alerts_resolved,
    }
