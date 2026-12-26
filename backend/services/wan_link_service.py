"""WAN circuit monitoring with endpoint-scoped IF-MIB samples."""
from __future__ import annotations
from contextlib import contextmanager
import asyncio, inspect, json, logging, math, re, time, uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from database import _USE_PG, get_db_connection
from services.rack_scope_service import RackScope, device_scope_predicate
from services.snmp_counter_service import calculate_counter_delta, parse_counter_value

logger = logging.getLogger(__name__)


def _topology_entitlement_allowed(*, protocol: str | None = "snmp") -> tuple[bool, Any, str]:
    """Check live policy_revision-aware topology entitlement (fail closed)."""
    from core.device_access_policy import can_access_device
    from core.license import get_license_status, get_live_policy_revision

    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        return False, None, "policy_state_unavailable"
    try:
        status = get_license_status(force_refresh=False)
        if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
            if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
                return False, status, "policy_revision_mismatch"
    except Exception:
        return False, None, "license_status_unavailable"
    eff_state = str(getattr(status, "effective_state", "") or "")
    if not eff_state and callable(getattr(status, "_resolved_effective_state", None)):
        eff_state = str(status._resolved_effective_state() or "")
    if not bool(getattr(status, "valid", False)) or eff_state in {"minimal_recovery", "expired_readonly"}:
        return False, status, eff_state or str(getattr(status, "error_code", "") or "license_invalid")
    has_mod = getattr(status, "has_module", None)
    if not callable(has_mod) or not has_mod("topology"):
        return False, status, "missing_module:topology"
    if protocol is not None and not can_access_device(status, "topology", protocol=protocol, write=False):
        return False, status, f"device_access_denied:{protocol}"
    return True, status, eff_state or "active"
_WAN_RECOMMENDED_ROLES = (
    "core", "distribution", "access", "edge", "border", "gateway", "router", "firewall", "sd-wan",
    "wan_edge", "internet_edge", "ce", "pe", "cpe", "dc_edge", "sdwan_edge", "security_edge", "cloud_gateway",
)
_WAN_DEVICE_ROLES = _WAN_RECOMMENDED_ROLES
_WAN_DEVICE_CATEGORIES = ("network", "router", "firewall", "gateway", "edge", "security-gateway", "sd-wan")
_IFACE_PREFIX_MAP = {"hundredgigabitethernet": "hu", "tengigabitethernet": "te", "gigabitethernet": "gi", "fastethernet": "fa", "ethernet": "et", "loopback": "lo", "portchannel": "po"}
_COUNTER_KEYS = (
    "in_octets", "out_octets", "speed_mbps", "in_errors", "out_errors", "in_discards", "out_discards",
    "in_octets_hc", "out_octets_hc", "in_octets_32", "out_octets_32", "counter_width", "counter_source",
    "counter_quality", "counter_discontinuity_time", "device_uptime_cs",
)
_WAN_LINK_SELECT = (
    "SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope, "
    "COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version, "
    "c.sampled_at, c.download_bps, c.upload_bps, c.download_util_pct, c.upload_util_pct, c.admin_status, "
    "c.oper_status, c.collection_status, c.health_status, c.active_alert_count, c.last_success_at "
    "FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id "
    "LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A'"
)
_TYPE_ROLES = {
    "dia": ("internet_edge", "wan_edge", "edge", "gateway"), "broadband": ("internet_edge", "wan_edge", "edge", "gateway"),
    "mpls_l3vpn": ("ce", "pe", "cpe", "wan_edge"), "mpls_l2vpn": ("ce", "pe", "cpe", "wan_edge"),
    "ethernet_private": ("ce", "pe", "wan_edge", "dc_edge"), "cloud_private": ("cloud_gateway", "wan_edge", "dc_edge"),
}

@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)

def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()

def _empty_rates() -> dict[str, Any]:
    return {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}

def _sample_time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None

def _num(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None

def _bps(value: Any) -> int | None:
    n = _num(value)
    return None if n is None else max(0, int(round(n)))

def _counter_width(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        w = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return w if w in (32, 64) else None

def _row_dict(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None

def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}

def _sample_table() -> str:
    return "wan_link_samples_1m_partitioned" if _USE_PG else "wan_link_samples_1m"

def _required_samples(duration_sec: int, interval_sec: int) -> int:
    return max(1, math.ceil(max(0, duration_sec) / max(1, interval_sec)))

def _sample_counters(item: dict[str, Any] | None) -> dict[str, Any]:
    src = item or {"counter_source": "unknown", "counter_quality": "unknown"}
    return {k: src.get(k) for k in _COUNTER_KEYS}

def _measurement_scope(item: dict[str, Any] | None) -> str:
    if not item:
        return "shared_interface"
    flags = _json_object(item.get("quality_flags"))
    if (fs := str(flags.get("measurement_scope") or "").strip().lower()) in {"dedicated", "shared_interface"}:
        return fs
    if flags.get("measurement_scope_shared_interface"):
        return "shared_interface"
    if (ex := str(item.get("measurement_scope") or "").strip().lower()) in {"dedicated", "shared_interface"}:
        return ex
    if isinstance(eps := item.get("endpoints"), list):
        a_ep = next((e for e in eps if isinstance(e, dict) and str(e.get("side") or "").upper() == "A"), None)
        if a_ep and (sc := str(a_ep.get("measurement_scope") or "").strip().lower()) in {"dedicated", "shared_interface"}:
            return sc
    return "shared_interface"

def _apply_contract_utilization(item: dict[str, Any], *, preserve_observed_utilization: bool = False) -> dict[str, Any]:
    if "health_status" in item and str(item.get("transport_status") or "unknown").lower() == "unknown":
        item["health_status"] = "unknown"
    scope = _measurement_scope(item)
    item["measurement_scope"] = scope
    if scope != "dedicated":
        item["download_util_pct"] = item["upload_util_pct"] = None
        return item
    if not preserve_observed_utilization:
        for d in ("download", "upload"):
            rate, contract = _num(item.get(f"{d}_bps")), _num(item.get(f"contracted_{d}_bps"))
            item[f"{d}_util_pct"] = round(rate * 100 / contract, 3) if rate is not None and contract and contract > 0 else None
    return item

def _normalize_interface_name(value: Any) -> str:
    name = re.sub(r"[\s_-]+", "", str(value or "").strip().lower())
    for prefix, short in _IFACE_PREFIX_MAP.items():
        if name.startswith(prefix):
            return short + name[len(prefix):]
    return name

def _deduplicate_interface_options(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, result = set(), []
    for row in rows:
        try:
            if int(row.get("if_index")) <= 0:
                continue
        except (TypeError, ValueError):
            continue
        key = (str(row.get("device_id") or ""), _normalize_interface_name(row.get("interface_name")))
        if key not in seen:
            seen.add(key); result.append(row)
    return result

def _interface_status(item: dict[str, Any]) -> str:
    st = str(item.get("status") or "unknown").lower()
    return "up" if st in {"up", "1", "operup"} else "down" if st in {"down", "2", "operdown"} else "unknown"

def _directional_counters(link: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    if str(link.get("direction_mode") or "normal") != "reversed":
        return current
    return {**current, "in_octets": current.get("out_octets"), "out_octets": current.get("in_octets"),
            "in_octets_hc": current.get("out_octets_hc"), "out_octets_hc": current.get("in_octets_hc"),
            "in_octets_32": current.get("out_octets_32"), "out_octets_32": current.get("in_octets_32")}

def _match_interface(link: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not str(link.get("device_id") or "").strip() or not str(link.get("interface_id") or "").strip():
        return None
    wanted = str(link.get("if_index") or "").strip()
    if not wanted.isdigit() or int(wanted) <= 0:
        return None
    matches = [it for it in items if str(it.get("if_index", it.get("index")) or "").strip() == wanted]
    return matches[0] if len(matches) == 1 else None

def _parse_uptime_cs(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw < (1 << 32) else None
    val = _num(raw)
    if val is None or val < 0:
        return None
    iv = int(val)
    return iv if float(iv) == val and iv < (1 << 32) else None

def _calculate_rates(link: dict[str, Any], current: dict[str, Any], previous: dict[str, Any] | None, sampled_at: datetime) -> tuple[dict[str, Any], dict[str, Any]]:
    scope = _measurement_scope(link)
    shared = scope == "shared_interface"
    flags: dict[str, Any] = {"measurement_scope_shared_interface": True} if shared else {}
    if not previous or str(previous.get("collection_status")) != "success":
        flags["baseline"] = True
        return _empty_rates(), flags
    prev_flags = _json_object(previous.get("quality_flags"))
    cur_sv = link.get("measurement_scope_version")
    if prev_flags.get("measurement_scope") != scope or (cur_sv not in (None, "") and str(prev_flags.get("measurement_scope_version") or "") != str(cur_sv)):
        flags["endpoint_binding_baseline"] = True
        return _empty_rates(), flags
    elapsed = (sampled_at - datetime.fromisoformat(str(previous["sampled_at"]).replace("Z", "+00:00"))).total_seconds()
    if elapsed < 10 or elapsed > max(600, int(link.get("collection_interval_sec") or 60) * 3):
        flags["interval_abnormal"] = True
        return _empty_rates(), flags
    cw, pw = _counter_width(current.get("counter_width")), _counter_width(previous.get("counter_width"))
    if cw is None or pw is None:
        flags.update(counter_width_unknown=True, baseline=True)
        return _empty_rates(), flags
    if cw != pw:
        flags.update(counter_width_changed=True, baseline=True)
        return _empty_rates(), flags
    cur_disc, prev_disc = parse_counter_value(current.get("counter_discontinuity_time"), 32), parse_counter_value(prev_flags.get("counter_discontinuity_time"), 32)
    if cur_disc is None or prev_disc is None:
        flags["counter_discontinuity_unknown"] = True
    values: dict[str, Any] = {}
    cur_dir, prev_dir = _directional_counters(link, current), _directional_counters(link, previous)
    speed_bps = max(0.0, (_num(cur_dir.get("speed_mbps")) or 0.0) * 1_000_000)
    max_rate = speed_bps / 8 if cw == 32 and speed_bps > 0 else None
    phys_bps = max(0, int(round(_num(cur_dir.get("speed_mbps")) or 0)) * 1_000_000)
    for direction, col in (("download", "in_octets"), ("upload", "out_octets")):
        rn, ro = cur_dir.get(col), prev_dir.get(col)
        if rn is None or ro is None:
            flags[f"{direction}_counter_missing"] = True; values[f"{direction}_bps"] = values[f"{direction}_util_pct"] = None; continue
        nc, oc = parse_counter_value(rn, cw), parse_counter_value(ro, cw)
        if nc is None or oc is None:
            flags[f"{direction}_counter_invalid"] = True; values[f"{direction}_bps"] = values[f"{direction}_util_pct"] = None; continue
        dr = calculate_counter_delta(nc, oc, elapsed, cw, max_rate_per_sec=max_rate, current_uptime_cs=_parse_uptime_cs(cur_dir.get("device_uptime_cs")), previous_uptime_cs=_parse_uptime_cs(prev_dir.get("device_uptime_cs")), current_discontinuity_time=cur_disc, previous_discontinuity_time=prev_disc)
        cs = str(dr.get("status") or "invalid")
        if dr.get("counter_discontinuity_quality") == "unknown":
            flags["counter_discontinuity_unknown"] = True
        if cs == "counter_discontinuity":
            flags[f"{direction}_counter_discontinuity_changed"] = True; values[f"{direction}_bps"] = values[f"{direction}_util_pct"] = None; continue
        if cs == "wrapped":
            flags[f"{direction}_counter_wrap"] = True
        elif cs in {"ambiguous_wrap_or_reset", "device_restart"}:
            flags[f"{direction}_counter_reset"] = True; values[f"{direction}_bps"] = values[f"{direction}_util_pct"] = None; continue
        elif cs != "ok":
            flags[f"{direction}_counter_{cs}"] = True; values[f"{direction}_bps"] = values[f"{direction}_util_pct"] = None; continue
        rate = int(round(float(dr["rate_per_sec"]) * 8))
        if phys_bps and rate > phys_bps * 1.2:
            flags[f"{direction}_over_interface_speed"] = True
        contracted = _bps(link.get(f"contracted_{direction}_bps")) or 0
        values[f"{direction}_bps"] = rate
        values[f"{direction}_util_pct"] = round(rate / contracted * 100, 3) if contracted else None
    if shared:
        values["download_util_pct"] = values["upload_util_pct"] = None
    return values, flags

def _managed_endpoint_collection_status(expected_count: int, samples: list[dict[str, Any]]) -> str:
    succ = sum(str(s.get("collection_status") or "").lower() == "success" for s in samples)
    if expected_count and succ == expected_count:
        return "success"
    return "partial" if succ else str((samples[0] if samples else {}).get("collection_status") or "failed")

def _derive_interface_link_state(endpoints: list[dict[str, Any]], samples: list[dict[str, Any]]) -> tuple[str, str, str]:
    by_side = {str(s.get("side") or "").upper(): s for s in samples if str(s.get("side") or "").upper() in {"A", "Z"}}
    ep_sides = {str(e.get("side") or "").upper() for e in endpoints if str(e.get("endpoint_type") or "managed").lower() == "managed"}
    for side in ("A", "Z"):
        s = by_side.get(side)
        if s and str(s.get("collection_status") or "").lower() == "success":
            admin = str(s.get("admin_status") or "unknown").strip().lower().replace(" ", "_").replace("-", "_")
            oper = str(s.get("oper_status") or "unknown").strip().lower()
            if admin in {"down", "administratively_down"} or oper == "down":
                return "unavailable", "down", ("interface_admin_down" if admin in {"down", "administratively_down"} else "interface_oper_down")
    if ep_sides != {"A", "Z"}:
        return "unknown", "unknown", "endpoint_pair_incomplete"
    if any(side not in by_side or str(by_side[side].get("collection_status") or "").lower() != "success" for side in ("A", "Z")):
        return "unknown", "unknown", "endpoint_collection_incomplete"
    ded_sides = {str(e.get("side") or "").upper() for e in endpoints if e.get("measurement_scope") == "dedicated"}
    if any(side in ded_sides and str(s.get("collection_status") or "").lower() == "success" and any((_num(s.get(k)) or 0) > 0 for k in ("download_bps", "upload_bps")) for side, s in by_side.items()):
        return "healthy", "up", "dedicated_traffic_observed"
    if all(str(by_side[s].get("admin_status") or "unknown").strip().lower().replace(" ", "_").replace("-", "_") in {"up", "1"} and str(by_side[s].get("oper_status") or "unknown").strip().lower() in {"up", "1"} for s in ("A", "Z")):
        return "healthy", "up", ""
    return "unknown", "unknown", "interface_state_unknown"

def _compare_endpoint_traffic(samples: list[dict[str, Any]]) -> dict[str, Any]:
    by_side = {s.get("side"): s for s in samples}
    a, z = by_side.get("A"), by_side.get("Z")
    if not a or not z or any(s.get("collection_status") != "success" for s in (a, z)):
        return {"status": "unknown", "reason": "endpoint_collection_incomplete"}
    af, zf = _json_object(a.get("quality_flags")), _json_object(z.get("quality_flags"))
    if any(f.get("measurement_scope") != "dedicated" for f in (af, zf)):
        return {"status": "unknown", "reason": "measurement_scope_not_comparable"}
    a_s, a_e = _sample_time(af.get("rate_window_started_at")), _sample_time(af.get("observed_at"))
    z_s, z_e = _sample_time(zf.get("rate_window_started_at")), _sample_time(zf.get("observed_at"))
    if not (a_s and a_e and z_s and z_e and a_s < a_e and z_s < z_e):
        return {"status": "unknown", "reason": "rate_window_unknown"}
    skew = max(abs((a_s - z_s).total_seconds()), abs((a_e - z_e).total_seconds()))
    overlap = max(0.0, (min(a_e, z_e) - max(a_s, z_s)).total_seconds()) / max((a_e - a_s).total_seconds(), (z_e - z_s).total_seconds())
    timing = {"max_skew_seconds": round(skew, 3), "overlap_ratio": round(overlap, 3)}
    if skew > 5 or overlap < 0.9:
        return {"status": "unknown", "reason": "rate_windows_misaligned", **timing}
    phys = lambda s, f: (s.get("upload_bps"), s.get("download_bps")) if f.get("counter_orientation") == "reversed" else (s.get("download_bps"), s.get("upload_bps"))
    a_in, a_out = phys(a, af)
    z_in, z_out = phys(z, zf)
    dirs = {k: {"egress_bps": eg, "ingress_bps": ig, "difference_bps": abs(eg - ig)} for k, eg, ig in (("a_to_z", a_out, z_in), ("z_to_a", z_out, a_in)) if eg is not None and ig is not None}
    return {"status": "comparable", "directions": dirs, **timing} if dirs else {"status": "unknown", "reason": "rate_evidence_incomplete", **timing}

def _ensure_alert_rules(conn, link: dict[str, Any], now: str) -> None:
    for metric, sev, thr, dur, rec, rec_dur in (("interface_down", "critical", None, 180, None, 120), ("zero_traffic", "warning", 0, 0, 0, 60), ("util_70", "info", 70, 600, 60, 300), ("util_85", "warning", 85, 300, 70, 300), ("util_95", "critical", 95, 120, 85, 300)):
        conn.execute(
            "INSERT INTO wan_alert_rules (id, link_id, metric, severity, threshold_value, duration_sec, recovery_threshold, recovery_duration_sec, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE, ?, ?) ON CONFLICT(link_id, metric) DO NOTHING",
            (f"wan-rule-{uuid.uuid4().hex}", link["id"], metric, sev, thr, dur, rec, rec_dur, now, now),
        )

def _sample_value(sample: dict[str, Any], metric: str) -> float | bool | None:
    if metric == "interface_down":
        return str(sample.get("oper_status") or "unknown").lower() == "down" and str(sample.get("collection_status")) == "success"
    if metric == "zero_traffic":
        if _measurement_scope(sample) != "dedicated" or str(sample.get("collection_status") or "").lower() != "success":
            return None
        flags = _json_object(sample.get("quality_flags"))
        if flags.get("endpoint_collection_incomplete") or flags.get("endpoint_pair_incomplete"):
            return None
        d, u = _num(sample.get("download_bps")), _num(sample.get("upload_bps"))
        return None if (d is None or u is None) else (d <= 0 and u <= 0)
    if metric.startswith("util_"):
        if _measurement_scope(sample) == "shared_interface" or _json_object(sample.get("quality_flags")).get("measurement_scope_shared_interface"):
            return None
        vals = [v for v in (_num(sample.get("download_util_pct")), _num(sample.get("upload_util_pct"))) if v is not None]
        return max(vals) if vals else None
    return None

def _evaluate_alerts(conn, link: dict[str, Any], now: str, *, allow_zero_traffic: bool = True) -> int:
    rules = conn.execute("SELECT * FROM wan_alert_rules WHERE link_id = ? AND enabled = TRUE", (link["id"],)).fetchall()
    samples = [dict(r) for r in conn.execute(f"SELECT * FROM {_sample_table()} WHERE link_id = ? ORDER BY sampled_at DESC LIMIT 80", (link["id"],)).fetchall()]
    active_count, interval = 0, int(link.get("collection_interval_sec") or 60)
    from services.wan_p1_service import is_wan_link_in_maintenance
    in_maint = is_wan_link_in_maintenance(conn, str(link["id"]), str(link.get("site_id") or ""), now)
    shared = _measurement_scope(link) == "shared_interface"
    if shared:
        for er in conn.execute("SELECT id, details FROM wan_alert_events WHERE link_id = ? AND (metric LIKE 'util_%' OR metric = 'zero_traffic') AND status IN ('firing', 'acknowledged')", (link["id"],)).fetchall():
            d = {**_json_object(dict(er).get("details")), "resolution_reason": "measurement_scope_shared_interface"}
            conn.execute("UPDATE wan_alert_events SET status = 'resolved', recovered_at = ?, last_seen_at = ?, details = ?, updated_at = ? WHERE id = ?", (now, now, json.dumps(d, ensure_ascii=False), now, er["id"]))
    def _streak(metric: str, check) -> int:
        n = 0
        for s in samples:
            if check(_sample_value(s, metric)):
                n += 1
            else:
                break
        return n
    for rule_row in rules:
        rule = dict(rule_row)
        metric = str(rule["metric"])
        if shared and (metric.startswith("util_") or metric == "zero_traffic"):
            continue
        if not allow_zero_traffic and metric == "zero_traffic":
            continue
        tv, rv = _num(rule.get("threshold_value")), _num(rule.get("recovery_threshold"))
        triggered = _streak(metric, lambda v: v if isinstance(v, bool) else (v is not None and tv is not None and v >= tv))
        recovered = _streak(metric, lambda v: (not v) if isinstance(v, bool) else (v is not None and rv is not None and v <= rv))
        ev = _row_dict(conn.execute("SELECT * FROM wan_alert_events WHERE link_id = ? AND metric = ? AND status IN ('firing', 'acknowledged') ORDER BY started_at DESC LIMIT 1", (link["id"], metric)).fetchone())
        latest = samples[0] if samples else {}
        cur_val = _sample_value(latest, metric)
        if ev:
            if recovered >= _required_samples(int(rule["recovery_duration_sec"]), interval):
                conn.execute("UPDATE wan_alert_events SET status = 'resolved', recovered_at = ?, last_seen_at = ?, updated_at = ? WHERE id = ?", (now, now, now, ev["id"]))
            else:
                det = _json_object(ev.get("details"))
                if in_maint:
                    det.update(suppressed=True, reason="maintenance_window")
                mv = 0 if metric == "zero_traffic" and cur_val is True else cur_val if not isinstance(cur_val, bool) else None
                conn.execute("UPDATE wan_alert_events SET last_seen_at = ?, metric_value = COALESCE(?, metric_value), details = ?, updated_at = ? WHERE id = ?", (now, mv, json.dumps(det, ensure_ascii=False), now, ev["id"]))
                active_count += 1
        elif triggered >= _required_samples(int(rule["duration_sec"]), interval):
            if metric == "interface_down":
                title, msg, direction, mv = "接口 Down", "成功采集到接口运行状态为 DOWN", "", None
            elif metric == "zero_traffic":
                title, msg, direction, mv = "专线零流量", "成功采集到上下行速率均为 0，已触发告警", "both", 0
            else:
                title, msg, mv = f"出口带宽利用率达到 {int(tv or 0)}%", "达到持续时间阈值，已生成出口链路告警", (cur_val if not isinstance(cur_val, bool) else None)
                direction = ("download" if (_num(latest.get("download_util_pct")) or 0) >= (_num(latest.get("upload_util_pct")) or 0) else "upload") if metric.startswith("util_") else ""
            det = {"duration_sec": rule["duration_sec"], "recovery_duration_sec": rule["recovery_duration_sec"], **({"suppressed": True, "reason": "maintenance_window"} if in_maint else {})}
            conn.execute(
                "INSERT INTO wan_alert_events (id, event_key, link_id, metric, severity, status, title, message, metric_value, threshold_value, direction, started_at, last_seen_at, details, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'firing', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"wan-event-{uuid.uuid4().hex}", f"wan:{link['id']}:{metric}:{uuid.uuid4().hex}", link["id"], metric, rule["severity"], title, msg, mv, tv, direction, now, now, json.dumps(det, ensure_ascii=False), now, now),
            )
            active_count += 1
    return active_count

_SYS_UPTIME_OID = "1.3.6.1.2.1.1.3.0"
_WAN_PORT_OIDS = {
    "ifName": "1.3.6.1.2.1.31.1.1.1.1",
    "ifAdminStatus": "1.3.6.1.2.1.2.2.1.7",
    "ifOperStatus": "1.3.6.1.2.1.2.2.1.8",
    "ifHighSpeed": "1.3.6.1.2.1.31.1.1.1.15",
    "ifSpeed": "1.3.6.1.2.1.2.2.1.5",
    "ifHCInOctets": "1.3.6.1.2.1.31.1.1.1.6",
    "ifHCOutOctets": "1.3.6.1.2.1.31.1.1.1.10",
    "ifInOctets": "1.3.6.1.2.1.2.2.1.10",
    "ifOutOctets": "1.3.6.1.2.1.2.2.1.16",
    "ifInErrors": "1.3.6.1.2.1.2.2.1.14",
    "ifOutErrors": "1.3.6.1.2.1.2.2.1.20",
    "ifInDiscards": "1.3.6.1.2.1.2.2.1.13",
    "ifOutDiscards": "1.3.6.1.2.1.2.2.1.19",
    "ifCounterDiscontinuityTime": "1.3.6.1.2.1.31.1.1.1.19",
}
_ADMIN_STATUS_MAP = {1: "up", 2: "down", 3: "testing"}
_OPER_STATUS_MAP = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notPresent", 7: "lowerLayerDown"}
_UNSUPPORTED_HC_CODES = frozenset({"no_such_instance", "no_such_oid"})

def plan_wan_instances(version: str, if_indexes: list[int] | tuple[int, ...]) -> list[str]:
    """Return deduplicated numeric OIDs for targeted WAN port polling."""
    indexes = sorted({int(i) for i in if_indexes if isinstance(i, int) and not isinstance(i, bool) and i > 0})
    if not indexes:
        return []
    use_32bit = str(version or "2c").strip().casefold() in {"1", "v1"}
    in_key, out_key = ("ifInOctets", "ifOutOctets") if use_32bit else ("ifHCInOctets", "ifHCOutOctets")
    oids = [_SYS_UPTIME_OID]
    for idx in indexes:
        for key in ("ifName", "ifAdminStatus", "ifOperStatus", "ifHighSpeed", "ifSpeed", in_key, out_key,
                    "ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards", "ifCounterDiscontinuityTime"):
            oids.append(f"{_WAN_PORT_OIDS[key]}.{idx}")
    return oids

def _exact_nonneg_int(typed_val: Any) -> int | None:
    if typed_val is None:
        return None
    num = getattr(typed_val, "number", typed_val)
    if isinstance(num, bool):
        return None
    if type(num) is int:
        return num if num >= 0 else None
    if isinstance(num, float) and math.isfinite(num) and num >= 0 and num.is_integer():
        return int(num)
    return None

def _decode_wan_port(idx: int, first: Any, fallback: Any, *, version: str, uptime_cs: int | None, reboot_during_poll: bool) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    use_32bit = str(version or "2c").strip().casefold() in {"1", "v1"}
    errors = getattr(first, "errors", {}) or {}
    text_values = getattr(first, "text_values", {}) or {}
    fb_errors = getattr(fallback, "errors", {}) or {} if fallback is not None else {}
    def _oid(key: str) -> str:
        return f"{_WAN_PORT_OIDS[key]}.{idx}"
    name_oid, adm_oid, opr_oid = _oid("ifName"), _oid("ifAdminStatus"), _oid("ifOperStatus")
    if_name = str(text_values.get(name_oid) or "").strip()
    adm_code = _exact_nonneg_int(first.get(adm_oid))
    opr_code = _exact_nonneg_int(first.get(opr_oid))
    req_errs = {k: errors[k] for k in (name_oid, adm_oid, opr_oid) if k in errors}
    if not if_name or adm_code is None or opr_code is None:
        if all(errors.get(o) in _UNSUPPORTED_HC_CODES for o in (name_oid, adm_oid, opr_oid)):
            return None, {"status": "interface_not_found", "error_code": "interface_not_found", "required_incomplete_oids": sorted(req_errs)}
        err_code = next(iter(req_errs.values()), "missing_required_oid")
        return None, {"status": "partial", "error_code": err_code, "required_incomplete_oids": sorted(req_errs or {o for o, v in ((name_oid, if_name), (adm_oid, adm_code), (opr_oid, opr_code)) if v is None or v == ""})}
    high_spd = _exact_nonneg_int(first.get(_oid("ifHighSpeed")))
    raw_spd = _exact_nonneg_int(first.get(_oid("ifSpeed")))
    speed_mbps = float(high_spd) if (high_spd is not None and high_spd > 0) else (float(raw_spd) / 1_000_000.0 if (raw_spd is not None and raw_spd > 0) else None)
    hc_in_oid, hc_out_oid = _oid("ifHCInOctets"), _oid("ifHCOutOctets")
    o32_in_oid, o32_out_oid = _oid("ifInOctets"), _oid("ifOutOctets")
    in_hc = None if use_32bit else parse_counter_value(getattr(first.get(hc_in_oid), "number", None), 64)
    out_hc = None if use_32bit else parse_counter_value(getattr(first.get(hc_out_oid), "number", None), 64)
    in_32 = parse_counter_value(getattr((first if use_32bit else fallback).get(o32_in_oid), "number", None), 32) if (use_32bit or fallback is not None) else None
    out_32 = parse_counter_value(getattr((first if use_32bit else fallback).get(o32_out_oid), "number", None), 32) if (use_32bit or fallback is not None) else None
    if in_hc is not None and out_hc is not None:
        in_oct, out_oct, width, src, qual = in_hc, out_hc, 64, "ifHC", "observed"
    elif in_32 is not None and out_32 is not None:
        in_oct, out_oct, width, src, qual = in_32, out_32, 32, "if32", ("observed" if use_32bit else "fallback_32bit")
    else:
        in_oct = out_oct = width = None
        src, qual = "unknown", "missing"
        miss_oids = [o for o in ((o32_in_oid, o32_out_oid) if (use_32bit or fallback is not None) else (hc_in_oid, hc_out_oid)) if (o in (fb_errors if (not use_32bit and fallback is not None) else errors) or (first.get(o) is None and (fallback is None or fallback.get(o) is None)))]
        return None, {"status": "partial", "error_code": (fb_errors or errors).get(miss_oids[0], "counter_missing") if miss_oids else "counter_missing", "required_incomplete_oids": miss_oids}
    disc_raw = first.get(_oid("ifCounterDiscontinuityTime"))
    disc_val = parse_counter_value(getattr(disc_raw, "number", None), 32) if disc_raw is not None else None
    opt_errs = [o for o in (_oid("ifInErrors"), _oid("ifOutErrors"), _oid("ifInDiscards"), _oid("ifOutDiscards"), _oid("ifCounterDiscontinuityTime")) if o in errors]
    item: dict[str, Any] = {
        "if_index": idx,
        "index": idx,
        "name": if_name,
        "admin_status": _ADMIN_STATUS_MAP.get(adm_code, "unknown"),
        "status": _OPER_STATUS_MAP.get(opr_code, "unknown"),
        "speed_mbps": speed_mbps,
        "in_octets": in_oct,
        "out_octets": out_oct,
        "in_octets_hc": in_hc,
        "out_octets_hc": out_hc,
        "in_octets_32": in_32,
        "out_octets_32": out_32,
        "counter_width": width,
        "counter_source": src,
        "counter_quality": qual,
        "in_errors": parse_counter_value(getattr(first.get(_oid("ifInErrors")), "number", None), 32),
        "out_errors": parse_counter_value(getattr(first.get(_oid("ifOutErrors")), "number", None), 32),
        "in_discards": parse_counter_value(getattr(first.get(_oid("ifInDiscards")), "number", None), 32),
        "out_discards": parse_counter_value(getattr(first.get(_oid("ifOutDiscards")), "number", None), 32),
        "counter_discontinuity_time": disc_val,
        "counter_discontinuity_quality": "observed" if disc_val is not None else ("invalid" if disc_raw is not None else "not_collected"),
        "device_uptime_cs": None if reboot_during_poll else uptime_cs,
    }
    meta: dict[str, Any] = {"status": "success", **({"incomplete_oids": opt_errs} if opt_errs else {}), **({"reboot_during_poll": True} if reboot_during_poll else {})}
    return item, meta

async def read_wan_ports(target: str, comm_or_prof: str | dict[str, Any], port: int, version: str, if_indexes: list[int] | tuple[int, ...], *, deadline: float | None = None, device: dict[str, Any] | None = None) -> dict[str, Any]:
    """Targeted per-ifIndex GET reader with ReadNeed coalescing, bracketed sysUpTime.0, and RFC 2863/3416 HC fallback."""
    indexes = sorted({int(i) for i in if_indexes if isinstance(i, int) and not isinstance(i, bool) and i > 0})
    allowed, _, deny_reason = _topology_entitlement_allowed(protocol="snmp")
    if not allowed:
        return {
            "status": "paused_license",
            "error_code": "topology_license_denied",
            "error_message": deny_reason,
            "items": [],
            "port_statuses": {idx: {"status": "paused_license", "error_code": "topology_license_denied"} for idx in indexes},
            "targeted_get": True,
        }
    from services import snmp_service
    if not indexes:
        return {"status": "success", "items": [], "port_statuses": {}}
    started_at = _now()
    request = plan_wan_instances(version, indexes)
    first_need = snmp_service.build_read_need("wan_ports", target, comm_or_prof, request, port, version, device=device, deadline=deadline, max_age_seconds=0.0, require_complete=True)
    first = await snmp_service.read_instances_coalesced(first_need)
    uptime_start = _parse_uptime_cs(getattr(first.get(_SYS_UPTIME_OID), "number", None))
    reboot_during_poll = False
    uptime_cs = uptime_start
    if len(request) > 20:
        # Keep the closing sysUpTime.0 bracket uncoalesced so mid-poll reboot detection stays live.
        tail = await snmp_service.get_instances_typed(target, comm_or_prof, [_SYS_UPTIME_OID], port=port, version=version, deadline=deadline)
        uptime_end = _parse_uptime_cs(getattr(tail.get(_SYS_UPTIME_OID), "number", None))
        if uptime_start is not None and uptime_end is not None and uptime_end < uptime_start:
            reboot_during_poll = True
            uptime_cs = None
        elif uptime_end is not None:
            uptime_cs = uptime_end
    use_32bit = str(version or "2c").strip().casefold() in {"1", "v1"}
    fallback_oids: list[str] = []
    if not use_32bit:
        errs = getattr(first, "errors", {}) or {}
        tvs = getattr(first, "text_values", {}) or {}
        for idx in indexes:
            confirmed = bool(str(tvs.get(f"{_WAN_PORT_OIDS['ifName']}.{idx}") or "").strip()) and (
                _exact_nonneg_int(first.get(f"{_WAN_PORT_OIDS['ifAdminStatus']}.{idx}")) is not None
                and _exact_nonneg_int(first.get(f"{_WAN_PORT_OIDS['ifOperStatus']}.{idx}")) is not None
            )
            hc_in_oid = f"{_WAN_PORT_OIDS['ifHCInOctets']}.{idx}"
            hc_out_oid = f"{_WAN_PORT_OIDS['ifHCOutOctets']}.{idx}"
            if confirmed and errs.get(hc_in_oid) in _UNSUPPORTED_HC_CODES and errs.get(hc_out_oid) in _UNSUPPORTED_HC_CODES:
                fallback_oids.extend((f"{_WAN_PORT_OIDS['ifInOctets']}.{idx}", f"{_WAN_PORT_OIDS['ifOutOctets']}.{idx}"))
    if fallback_oids:
        fb_need = snmp_service.build_read_need("wan_ports_fallback", target, comm_or_prof, fallback_oids, port, version, device=device, deadline=deadline, max_age_seconds=0.0, require_complete=True)
        fallback = await snmp_service.read_instances_coalesced(fb_need)
    else:
        fallback = None
    items: list[dict[str, Any]] = []
    port_statuses: dict[int, dict[str, Any]] = {}
    for idx in indexes:
        item, pmeta = _decode_wan_port(idx, first, fallback, version=version, uptime_cs=uptime_cs, reboot_during_poll=reboot_during_poll)
        port_statuses[idx] = pmeta
        if item is not None:
            items.append(item)
    finished_at = _now()
    all_ok = all(m.get("status") == "success" for m in port_statuses.values())
    any_ok = any(m.get("status") == "success" for m in port_statuses.values())
    first_err = next((m.get("error_code") for m in port_statuses.values() if m.get("error_code")), "")
    return {
        "status": "success" if all_ok else ("partial" if any_ok else (next(iter(port_statuses.values())).get("status") or "failed")),
        **({"error_code": first_err} if (not all_ok and first_err) else {}),
        "items": items,
        "port_statuses": port_statuses,
        "collection_started_at": _iso(started_at),
        "collection_finished_at": _iso(finished_at),
        "targeted_get": True,
    }

def _detail_for_endpoint(detail: dict[str, Any] | None, target: dict[str, Any]) -> dict[str, Any]:
    if not detail:
        return {"status": "unsupported", "error_code": "librenms_interface_rule_unsupported", "error_message": "No interface snapshot was available for this managed endpoint.", "items": []}
    port_statuses = detail.get("port_statuses")
    if not isinstance(port_statuses, dict):
        return detail
    idx_raw = target.get("if_index")
    try:
        idx = int(idx_raw)
    except (TypeError, ValueError):
        return detail
    pmeta = port_statuses.get(idx)
    if not isinstance(pmeta, dict):
        return detail
    scoped_items = [it for it in (detail.get("items") or []) if int(it.get("if_index", it.get("index")) or -1) == idx]
    out = {k: v for k, v in detail.items() if k not in {"port_statuses", "items", "error_code", "status", "incomplete_oids", "required_incomplete_oids"}}
    out["status"] = str(pmeta.get("status") or detail.get("status") or "failed")
    out["items"] = scoped_items
    for key in ("error_code", "incomplete_oids", "required_incomplete_oids"):
        if pmeta.get(key):
            out[key] = pmeta[key]
    return out

async def _collect_wan_device_snapshot(device: dict[str, Any], semaphore: asyncio.Semaphore, *, if_indexes: list[int] | tuple[int, ...] | None = None) -> dict[str, Any]:
    allowed, _, deny_reason = _topology_entitlement_allowed(protocol="snmp")
    if not allowed:
        return {"status": "paused_license", "error_code": "topology_license_denied", "error_message": deny_reason, "items": []}
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    from services.vault_service import resolve_collector_credentials
    did = str(device.get("id") or "")
    try:
        if not is_snmp_collection_enabled(device):
            return {"status": "disabled", "error_code": "snmp_collection_disabled", "items": []}
    except Exception as exc:
        logger.warning("WAN SNMP policy lookup failed for device %s (%s)", did, type(exc).__name__)
        return {"status": "policy_error", "error_code": "snmp_policy_unavailable", "items": []}
    try:
        resolved = resolve_collector_credentials(device) or {}
    except Exception as exc:
        logger.warning("WAN SNMP credential resolution failed for device %s (%s)", did, type(exc).__name__)
        return {"status": "credentials_unavailable", "error_code": "snmp_credentials_unavailable", "items": []}
    prof = dict(resolved.get("snmp") or {})
    if not prof.get("configured"):
        return {"status": "not_configured", "error_code": "snmp_not_configured", "items": []}
    target = str(prof.get("server") or device.get("ip_address") or "").strip()
    if not target:
        return {"status": "device_ip_missing", "error_code": "device_ip_missing", "items": []}
    try:
        port = int(prof.get("port") or 161)
        if not 1 <= port <= 65535:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        return {"status": "invalid_configuration", "error_code": "snmp_port_invalid", "items": []}
    version = str(prof.get("version") or "2c").strip().casefold()
    comm_or_prof: str | dict[str, Any] = prof if version in {"3", "v3", "snmpv3"} else str(prof.get("community") or "")
    if not comm_or_prof:
        return {"status": "not_configured", "error_code": "snmp_community_missing", "items": []}
    from services import snmp_service
    try:
        async with semaphore:
            if if_indexes is not None:
                return await read_wan_ports(target, comm_or_prof, port, version, if_indexes, device=device)
            return await snmp_service.collect_interface_data_detailed(
                target, community=comm_or_prof, port=port, version=version,
                cache_scope={"collector": "wan_link_service", "tenant_id": str(device.get("tenant_id") or "tenant-default"), "device_id": did, "collector_profile": str(device.get("snmp_metric_profile_id") or device.get("snmp_credential_id") or prof.get("credential_type") or "snmp-default")},
            )
    except Exception as exc:
        logger.warning("WAN IF-MIB collection failed for device %s (%s)", did, type(exc).__name__)
        return {"status": "collection_failed", "error_code": "snmp_collection_failed", "items": []}

def _upsert(conn, table: str, values: dict[str, Any], conflict_cols: tuple[str, ...], skip_update: set[str], jsonb_cols: set[str] | None = None) -> None:
    cols = list(values)
    jb = jsonb_cols or set()
    ph = ", ".join("?::jsonb" if c in jb else "?" for c in cols)
    upd = ", ".join(f"{c} = excluded.{c}" for c in cols if c not in skip_update)
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({ph}) ON CONFLICT ({', '.join(conflict_cols)}) DO UPDATE SET {upd}", tuple(values[c] for c in cols))

async def _collect_link(link: dict[str, Any], collected: dict[str, Any] | None = None, sampled_dt: datetime | None = None, endpoint_snapshots: dict[str, dict[str, Any]] | None = None, scheduler_lease: Any = None) -> dict[str, Any]:
    link = dict(link)
    endpoints = [dict(ep) for ep in link.get("endpoints", []) if isinstance(ep, dict)]
    a_ep = next((ep for ep in endpoints if str(ep.get("side") or "").upper() == "A"), None)
    if a_ep:
        link.update(device_id=a_ep.get("device_id"), interface_id=a_ep.get("interface_id"), if_index=a_ep.get("if_index"),
                    interface_name=a_ep.get("endpoint_name") or link.get("interface_name"), direction_mode=a_ep.get("counter_orientation") or "normal",
                    measurement_scope=a_ep.get("measurement_scope") or "shared_interface", measurement_scope_version=a_ep.get("measurement_binding_version") or a_ep.get("binding_version"))
    started, sampled_dt = time.monotonic(), (sampled_dt or _now()).replace(second=0, microsecond=0)
    sampled_at = _iso(sampled_dt)
    with _db() as conn:
        try:
            _ensure_alert_rules(conn, link, sampled_at)
            previous = _row_dict(conn.execute(f"SELECT * FROM {_sample_table()} WHERE link_id = ? ORDER BY sampled_at DESC LIMIT 1", (link["id"],)).fetchone())
            scope = _measurement_scope(link)
            qflags: dict[str, Any] = {"measurement_scope": scope, **({"measurement_scope_shared_interface": True} if scope == "shared_interface" else {}), **({"measurement_scope_version": link["measurement_scope_version"]} if link.get("measurement_scope_version") not in (None, "") else {})}
            smap = endpoint_snapshots or {}
            raw_detail = (smap.get(str(a_ep.get("device_id") or "")) if (a_ep and smap) else collected)
            detail = _detail_for_endpoint(raw_detail, a_ep or link)
            coll_st = str(detail.get("status") or "unsupported")
            bind_ok = a_ep is None or bool(a_ep.get("binding_valid", True))
            item = _match_interface(link, detail.get("items") or []) if bind_ok else None
            if not bind_ok:
                coll_st, qflags["reason"] = "binding_mismatch", "Configured endpoint no longer matches the current CMDB interface identity and ifIndex"
            if coll_st == "success" and not item:
                coll_st, qflags["reason"] = "interface_not_found", "Configured stable interface binding was not returned by the IF-MIB snapshot"
            for k in ("error_code", "error_message"):
                if detail.get(k):
                    qflags[k] = detail[k]
            current = _sample_counters(item)
            current["admin_status"] = item.get("admin_status") if item else "unknown"
            current["oper_status"] = item.get("status") if item else "unknown"
            cd_time = parse_counter_value(current.get("counter_discontinuity_time"), 32)
            if cd_time is not None:
                qflags["counter_discontinuity_time"] = cd_time
            else:
                qflags["counter_discontinuity_quality"] = "invalid" if current.get("counter_discontinuity_time") is not None else "unknown"
            status, derived = _interface_status(item or {}), _empty_rates()
            if coll_st == "success":
                derived, rf = _calculate_rates(link, current, previous, sampled_dt)
                qflags.update(rf)
            else:
                status = current["admin_status"] = current["oper_status"] = "unknown"
            cw, err_iv = _counter_width(current.get("counter_width")), None
            if previous:
                try:
                    ps = datetime.fromisoformat(str(previous.get("sampled_at")).replace("Z", "+00:00"))
                    ps = ps if ps.tzinfo else ps.replace(tzinfo=timezone.utc)
                    if (iv := (sampled_dt - ps).total_seconds()) > 0:
                        err_iv = iv
                except (TypeError, ValueError):
                    pass
            edeltas, erates = {}, {}
            for key, dname, rname in (("in_errors", "in_error_delta", "in_error_rate"), ("out_errors", "out_error_delta", "out_error_rate"), ("in_discards", "in_discard_delta", "in_discard_rate"), ("out_discards", "out_discard_delta", "out_discard_rate")):
                nc, oc = parse_counter_value(current.get(key), 32), (parse_counter_value(previous.get(key), 32) if previous else None)
                if nc is not None and oc is not None and nc >= oc:
                    edeltas[dname] = int(nc - oc)
                else:
                    edeltas[dname] = None
                    if nc is not None and oc is not None and nc < oc:
                        qflags[f"{key}_counter_reset"] = True
                erates[rname] = round(edeltas[dname] / err_iv, 6) if edeltas[dname] is not None and err_iv else None
            sample_vals = {
                "id": f"wan-sample-{uuid.uuid4().hex}", "link_id": link["id"], "sampled_at": sampled_at,
                "in_octets": parse_counter_value(current.get("in_octets"), cw) if cw else None,
                "out_octets": parse_counter_value(current.get("out_octets"), cw) if cw else None,
                "in_errors": parse_counter_value(current.get("in_errors"), 32), "out_errors": parse_counter_value(current.get("out_errors"), 32),
                "in_discards": parse_counter_value(current.get("in_discards"), 32), "out_discards": parse_counter_value(current.get("out_discards"), 32),
                **derived, **edeltas, **erates,
                "admin_status": current.get("admin_status") or "unknown", "oper_status": current.get("oper_status") or "unknown",
                "collection_status": coll_st, "quality_flags": json.dumps(qflags), "collection_latency_ms": int((time.monotonic() - started) * 1000),
                "created_at": sampled_at, "in_octets_hc": parse_counter_value(current.get("in_octets_hc"), 64),
                "out_octets_hc": parse_counter_value(current.get("out_octets_hc"), 64), "in_octets_32": parse_counter_value(current.get("in_octets_32"), 32),
                "out_octets_32": parse_counter_value(current.get("out_octets_32"), 32), "counter_width": current.get("counter_width"),
                "counter_source": current.get("counter_source"), "counter_quality": current.get("counter_quality"),
                "device_uptime_cs": _parse_uptime_cs(current.get("device_uptime_cs")),
            }
            _upsert(conn, _sample_table(), sample_vals, ("link_id", "sampled_at"), {"id", "link_id", "sampled_at", "created_at"})
            managed_eps = [ep for ep in endpoints if str(ep.get("endpoint_type") or "managed").lower() == "managed"]
            ep_samples = []
            for ep in managed_eps:
                ep_det = smap.get(str(ep.get("device_id") or ""))
                if str(ep.get("side") or "").upper() == "A" and ep_det is None and not endpoint_snapshots:
                    ep_det = collected
                ep_samples.append(_persist_wan_endpoint_sample(conn, link=link, endpoint=ep, detail=_detail_for_endpoint(ep_det, ep) if ep_det is not None else {"status": "unsupported", "items": []}, sampled_dt=sampled_dt, collection_latency_ms=int((time.monotonic() - started) * 1000), previous_compat=previous))
            z_s = next((s for s in ep_samples if s.get("side") == "Z"), None)
            fresh_sec = max(180, int(_num(link.get("collection_interval_sec")) or 60) * 3)
            health, transport_st, h_reason = _derive_interface_link_state(endpoints, ep_samples) if 0 <= (_now() - sampled_dt).total_seconds() <= fresh_sec else ("unknown", "unknown", "interface_status_stale")
            link_coll_st = _managed_endpoint_collection_status(len(managed_eps), ep_samples)
            endpoint_incomplete = h_reason in {"endpoint_pair_incomplete", "endpoint_collection_incomplete"} or link_coll_st != "success"
            if endpoint_incomplete:
                qflags["endpoint_collection_incomplete"] = True
                if h_reason == "endpoint_pair_incomplete":
                    qflags["endpoint_pair_incomplete"] = True
                conn.execute(
                    f"UPDATE {_sample_table()} SET quality_flags = ?, download_bps = NULL, upload_bps = NULL, "
                    "download_util_pct = NULL, upload_util_pct = NULL WHERE link_id = ? AND sampled_at = ?",
                    (json.dumps(qflags), link["id"], sampled_at),
                )
            active_alerts = _evaluate_alerts(conn, link, sampled_at, allow_zero_traffic=not endpoint_incomplete)
            cur_down, cur_up = (None, None) if endpoint_incomplete else (derived["download_bps"], derived["upload_bps"])
            cur_down_u, cur_up_u = (None, None) if endpoint_incomplete else (derived["download_util_pct"], derived["upload_util_pct"])
            prev_cur = conn.execute("SELECT consecutive_down_count FROM wan_link_current_status WHERE link_id = ?", (link["id"],)).fetchone()
            prev_down = int((dict(prev_cur).get("consecutive_down_count") or 0) if prev_cur else 0)
            conn.execute(
                """INSERT INTO wan_link_current_status
                    (link_id, sampled_at, download_bps, upload_bps, download_util_pct, upload_util_pct, admin_status, oper_status,
                     collection_status, health_status, active_alert_count, last_success_at, consecutive_down_count, z_admin_status,
                     z_oper_status, transport_status, application_status, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?)
                   ON CONFLICT(link_id) DO UPDATE SET
                     sampled_at = excluded.sampled_at, download_bps = COALESCE(excluded.download_bps, wan_link_current_status.download_bps),
                     upload_bps = COALESCE(excluded.upload_bps, wan_link_current_status.upload_bps),
                     download_util_pct = CASE WHEN ? = 'shared_interface' THEN NULL ELSE COALESCE(excluded.download_util_pct, wan_link_current_status.download_util_pct) END,
                     upload_util_pct = CASE WHEN ? = 'shared_interface' THEN NULL ELSE COALESCE(excluded.upload_util_pct, wan_link_current_status.upload_util_pct) END,
                     admin_status = excluded.admin_status, oper_status = excluded.oper_status, collection_status = excluded.collection_status,
                     health_status = excluded.health_status, z_admin_status = excluded.z_admin_status, z_oper_status = excluded.z_oper_status,
                     transport_status = excluded.transport_status, active_alert_count = excluded.active_alert_count,
                     last_success_at = COALESCE(excluded.last_success_at, wan_link_current_status.last_success_at),
                     consecutive_down_count = excluded.consecutive_down_count, updated_at = excluded.updated_at
                   WHERE wan_link_current_status.sampled_at IS NULL OR wan_link_current_status.sampled_at <= excluded.sampled_at""",
                (link["id"], sampled_at, cur_down, cur_up, cur_down_u, cur_up_u,
                 current.get("admin_status") or "unknown", status, link_coll_st, health, active_alerts, sampled_at if link_coll_st == "success" else None,
                 prev_down + 1 if transport_st == "down" else 0, str((z_s or {}).get("admin_status") or "unknown"), str((z_s or {}).get("oper_status") or "unknown"),
                 transport_st, sampled_at, scope, scope),
            )
            ch = dict(conn.execute("SELECT health_status, transport_status, application_status FROM wan_link_current_status WHERE link_id = ?", (link["id"],)).fetchone() or {})
            if scheduler_lease is not None:
                scheduler_lease.require_active(conn)
            conn.commit()
            return {"link_id": link["id"], "collection_status": link_coll_st, "health_status": ch.get("health_status") or health,
                    "transport_status": ch.get("transport_status") or transport_st, "application_status": ch.get("application_status") or "unknown",
                    "health_status_reason": h_reason or None, "endpoint_samples": ep_samples, "traffic_comparison": _compare_endpoint_traffic(ep_samples)}
        except Exception:
            conn.rollback()
            logger.exception("WAN link collection transaction failed for link %s", link.get("id"))
            return {"link_id": link["id"], "collection_status": "failed", "error_code": "collection_failed", "error_message": "WAN collection failed"}

def _persist_wan_endpoint_sample(conn, *, link: dict[str, Any], endpoint: dict[str, Any], detail: dict[str, Any], sampled_dt: datetime, collection_latency_ms: int, previous_compat: dict[str, Any] | None = None) -> dict[str, Any]:
    side, ep_type = str(endpoint.get("side") or "").upper(), str(endpoint.get("endpoint_type") or "managed").lower()
    ep_id = str(endpoint.get("id") or f"wan-endpoint-legacy-{side.lower()}-{link['id']}")
    bver = int(_num(endpoint.get("binding_version")) or 1)
    mbver = int(_num(endpoint.get("measurement_binding_version")) or _num(endpoint.get("binding_version")) or 1)
    mscope, orient = str(endpoint.get("measurement_scope") or "shared_interface"), str(endpoint.get("counter_orientation") or "normal")
    coll_st = str(detail.get("status") or "unsupported")
    qflags: dict[str, Any] = {
        "side": side, "endpoint_type": ep_type, "binding_version": bver, "measurement_binding_version": mbver,
        "measurement_scope_version": mbver, "measurement_scope": mscope, "counter_orientation": orient, "scheduled_at": _iso(sampled_dt),
        **({"measurement_scope_shared_interface": True} if mscope == "shared_interface" else {}),
    }
    s_at, f_at = _sample_time(detail.get("collection_started_at")), _sample_time(detail.get("collection_finished_at"))
    obs_at = (s_at + (f_at - s_at) / 2) if (s_at and f_at and s_at <= f_at) else None
    if obs_at:
        qflags.update(collection_started_at=_iso(s_at), collection_finished_at=_iso(f_at), observed_at=_iso(obs_at))
    item = None
    if ep_type != "managed":
        coll_st, qflags["error_code"] = "unsupported", "unmanaged_endpoint"
    elif not endpoint.get("binding_valid", False):
        coll_st, qflags["error_code"] = "binding_mismatch", "endpoint_binding_mismatch"
    elif coll_st == "success":
        item = _match_interface(endpoint, detail.get("items") or [])
        if item is None:
            coll_st, qflags["error_code"] = "interface_not_found", "configured_interface_not_in_snapshot"
    if detail.get("error_code") and "error_code" not in qflags:
        qflags["error_code"] = detail["error_code"]
    for k in ("incomplete_oids", "required_incomplete_oids", "truncated_oids"):
        if detail.get(k):
            qflags[k] = list(detail[k])
    cur = _sample_counters(item)
    cw, disc = _counter_width(cur["counter_width"]), parse_counter_value(cur["counter_discontinuity_time"], 32)
    if disc is not None:
        qflags["counter_discontinuity_time"] = disc
    else:
        qflags["counter_discontinuity_quality"] = str((item.get("counter_discontinuity_quality") if item else None) or "not_collected")
    admin_st = str(item.get("admin_status") or "unknown") if item and coll_st == "success" else "unknown"
    oper_st = _interface_status(item) if item and coll_st == "success" else "unknown"
    ep_link = {**link, "device_id": endpoint.get("device_id"), "interface_id": endpoint.get("interface_id"), "if_index": endpoint.get("if_index"), "direction_mode": orient, "measurement_scope": mscope, "measurement_scope_version": mbver}
    tid = str(endpoint.get("tenant_id") or link.get("tenant_id") or "tenant-default")
    prev = _row_dict(conn.execute("SELECT * FROM wan_endpoint_samples WHERE tenant_id = ? AND link_id = ? AND side = ? AND endpoint_id = ? AND measurement_binding_version = ? ORDER BY sampled_at DESC LIMIT 1", (tid, link["id"], side, ep_id, mbver)).fetchone()) if (ep_type == "managed" and ep_id) else None
    if prev is None and side == "A" and previous_compat:
        prev = previous_compat
    derived = _empty_rates()
    if coll_st == "success" and item:
        prev_obs = _sample_time(_json_object((prev or {}).get("quality_flags")).get("observed_at"))
        if prev and prev_obs and obs_at:
            derived, rf = _calculate_rates(ep_link, cur, {**prev, "sampled_at": prev_obs}, obs_at)
            if derived["download_bps"] is not None or derived["upload_bps"] is not None:
                qflags["rate_window_started_at"] = _iso(prev_obs)
        else:
            derived, rf = _calculate_rates(ep_link, cur, prev, sampled_dt)
        qflags.update(rf)
    vals = {
        "id": f"wan-endpoint-sample-{uuid.uuid4().hex}", "tenant_id": tid, "link_id": str(link["id"]), "side": side, "endpoint_id": ep_id,
        "binding_version": bver, "measurement_binding_version": mbver, "device_id": endpoint.get("device_id"), "interface_id": endpoint.get("interface_id"),
        "if_index": int(_num(endpoint.get("if_index")) or 0) or None, "counter_orientation": orient, "measurement_scope": mscope, "sampled_at": _iso(sampled_dt),
        "in_octets": parse_counter_value(cur.get("in_octets"), cw) if cw else None, "out_octets": parse_counter_value(cur.get("out_octets"), cw) if cw else None,
        "in_octets_hc": parse_counter_value(cur.get("in_octets_hc"), 64), "out_octets_hc": parse_counter_value(cur.get("out_octets_hc"), 64),
        "in_octets_32": parse_counter_value(cur.get("in_octets_32"), 32), "out_octets_32": parse_counter_value(cur.get("out_octets_32"), 32),
        "counter_width": cw, "counter_source": cur.get("counter_source") or "unknown", "counter_quality": cur.get("counter_quality") or "unknown",
        "counter_discontinuity_time": disc, "device_uptime_cs": _parse_uptime_cs(cur.get("device_uptime_cs")), "speed_mbps": _num(cur.get("speed_mbps")),
        "in_errors": parse_counter_value(cur.get("in_errors"), 32), "out_errors": parse_counter_value(cur.get("out_errors"), 32),
        "in_discards": parse_counter_value(cur.get("in_discards"), 32), "out_discards": parse_counter_value(cur.get("out_discards"), 32),
        **derived, "admin_status": admin_st, "oper_status": oper_st, "collection_status": coll_st, "quality_flags": json.dumps(qflags, ensure_ascii=False),
        "collection_latency_ms": round((f_at - s_at).total_seconds() * 1000) if obs_at else max(0, int(collection_latency_ms)), "created_at": _iso(),
    }
    _upsert(conn, "wan_endpoint_samples", vals, ("tenant_id", "link_id", "side", "endpoint_id", "measurement_binding_version", "sampled_at"), {"id", "tenant_id", "link_id", "side", "endpoint_id", "measurement_binding_version", "sampled_at", "created_at"}, {"quality_flags"})
    return {"side": side, "endpoint_id": ep_id, "admin_status": admin_st, "oper_status": oper_st, "collection_status": coll_st, **derived, "sampled_at": _iso(sampled_dt), "quality_flags": qflags}

def _empty_wan_options(mode: str, page: int, page_size: int) -> dict[str, Any]:
    res: dict[str, Any] = {"devices": [], "interfaces": [], "sites": []}
    if mode != "legacy":
        res.update(mode=mode, total=0, page=page, page_size=page_size, has_more=False, **({"device": None} if mode == "interfaces" else {}))
    return res

def list_wan_link_options(*, site_id: str = "", device_id: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None, mode: str = "legacy", page: int = 1, page_size: int = 50, keyword: str = "", service_type: str = "unknown", recommended_only: bool = False, device_scopes: tuple[RackScope, ...] | None = None) -> dict[str, Any]:
    nmode = str(mode or "legacy").strip().lower()
    if nmode not in {"legacy", "sites", "devices", "interfaces"}:
        raise ValueError("mode must be legacy, sites, devices or interfaces")
    try:
        page, page_size = int(page), int(page_size)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("page and page_size must be integers") from exc
    if page < 1 or not 1 <= page_size <= 100:
        raise ValueError("page must be positive and page_size must be between 1 and 100")
    if nmode == "interfaces" and not str(device_id or "").strip():
        raise ValueError("device_id is required for interfaces mode")
    ntenant = str(tenant_id or "").strip()
    scopes = tuple(device_scopes) if device_scopes is not None else None
    if scopes is not None:
        if not scopes:
            return _empty_wan_options(nmode, page, page_size)
        if any(not isinstance(s, RackScope) for s in scopes):
            raise ValueError("device_scopes must contain server-derived RackScope values")
        st = {str(s.tenant_id).strip() for s in scopes if s.tenant_id}
        if len(st) > 1 or (ntenant and st and ntenant not in st):
            return _empty_wan_options(nmode, page, page_size)
        ntenant = ntenant or (next(iter(st)) if st else "")
    nsites = None
    if site_ids is not None:
        nsites = tuple(sorted({str(v).strip() for v in site_ids if str(v).strip()}))
        if not nsites:
            return _empty_wan_options(nmode, page, page_size)
    if nmode == "sites":
        device_id = ""
    clauses, params = [], []
    if ntenant:
        clauses.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?"); params.append(ntenant)
    if scopes is not None:
        for sc in scopes:
            pred, ps = device_scope_predicate(sc, device_alias="d")
            if pred:
                clauses.append(pred); params.extend(ps)
    if nsites is not None:
        clauses.append(f"COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) IN ({','.join('?' for _ in nsites)})"); params.extend(nsites)
    if site_id:
        clauses.append("COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) = ?"); params.append(str(site_id).strip())
    if device_id:
        clauses.append("d.id = ?"); params.append(str(device_id).strip())
    search = str(keyword or "").strip()
    if search and nmode != "interfaces":
        pat = f"%{search.replace('!', '!!').replace('%', '!%').replace('_', '!_').lower()}%"
        clauses.append("(LOWER(COALESCE(d.hostname, '')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(d.ip_address, '')) LIKE ? ESCAPE '!')"); params.extend((pat, pat))
    ph = lambda vals: ",".join("?" for _ in vals) or "NULL"
    site_join = "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) AND COALESCE(NULLIF(s.tenant_id, ''), 'tenant-default') = COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default')"
    has_if = "EXISTS (SELECT 1 FROM interfaces wi WHERE wi.device_id = d.id AND wi.if_index IS NOT NULL AND wi.if_index > 0)"
    has_bind = "EXISTS (SELECT 1 FROM wan_link_endpoints e WHERE e.device_id = d.id AND COALESCE(NULLIF(e.tenant_id, ''), 'tenant-default') = COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default'))"
    rel_roles = _TYPE_ROLES.get(str(service_type or "unknown").strip().lower(), ())
    if recommended_only:
        clauses.append(f"({has_bind} OR LOWER(COALESCE(d.role, '')) IN ({ph(_WAN_RECOMMENDED_ROLES)}) OR LOWER(COALESCE(d.device_category, '')) IN ({ph(_WAN_DEVICE_CATEGORIES)}))")
        params.extend((*_WAN_RECOMMENDED_ROLES, *_WAN_DEVICE_CATEGORIES))
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rank_cases, rank_params = [f"WHEN {has_bind} THEN 0"], []
    if rel_roles:
        rank_cases.append(f"WHEN LOWER(COALESCE(d.role, '')) IN ({ph(rel_roles)}) THEN 1"); rank_params.extend(rel_roles)
    rank_cases.append(f"WHEN LOWER(COALESCE(d.role, '')) IN ({ph(_WAN_RECOMMENDED_ROLES)}) OR LOWER(COALESCE(d.device_category, '')) IN ({ph(_WAN_DEVICE_CATEGORIES)}) THEN 2")
    rank_params.extend((*_WAN_RECOMMENDED_ROLES, *_WAN_DEVICE_CATEGORIES))
    dev_sel = f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.role, d.device_category, COALESCE(NULLIF(d.site_id, ''), s.id) AS site_id, COALESCE(s.site_name, NULLIF(d.site, '')) AS site_name, {has_if} AS has_monitorable_interfaces, {has_bind} AS has_wan_binding, CASE {' '.join(rank_cases)} ELSE 3 END AS recommendation_rank FROM devices d {site_join} {where_sql}"
    order_sql = "ORDER BY recommendation_rank, d.hostname, d.id" if nmode == "devices" else "ORDER BY d.hostname, d.ip_address, d.id"
    site_q = f"SELECT DISTINCT s.id, s.site_name, s.site_code, s.timezone FROM devices d {site_join} {f'{where_sql} AND s.id IS NOT NULL' if where_sql else 'WHERE s.id IS NOT NULL'} ORDER BY s.site_name, s.id"
    with _db() as conn:
        if nmode == "sites":
            sites = [dict(r) for r in conn.execute(site_q, tuple(params)).fetchall()]
            return {"devices": [], "interfaces": [], "sites": sites, "total": len(sites), "mode": "sites"}
        dparams_r = [*rank_params, *params]
        if nmode == "devices":
            total = int(conn.execute(f"SELECT COUNT(*) FROM devices d {site_join} {where_sql}", tuple(params)).fetchone()[0])
            devices = [dict(r) for r in conn.execute(f"{dev_sel} {order_sql} LIMIT ? OFFSET ?", tuple([*dparams_r, page_size, (page - 1) * page_size])).fetchall()]
            for d in devices:
                d["has_monitorable_interfaces"], d["has_wan_binding"] = bool(d.get("has_monitorable_interfaces")), bool(d.get("has_wan_binding"))
                role, cat = str(d.get("role") or "").strip().lower(), str(d.get("device_category") or "").strip().lower()
                d["recommendation_reason"] = "already_bound" if d["has_wan_binding"] else "service_role" if role in rel_roles else "recommended_role_or_category" if (role in _WAN_RECOMMENDED_ROLES or cat in _WAN_DEVICE_CATEGORIES) else "authorized_manual_selection"
                d["recommended"] = int(d.get("recommendation_rank") or 0) < 3
            return {"sites": [], "devices": devices, "interfaces": [], "mode": "devices", "page": page, "page_size": page_size, "total": total, "has_more": page * page_size < total}
        devices = [dict(r) for r in conn.execute(f"{dev_sel} {order_sql}", tuple(dparams_r)).fetchall()]
        if nmode == "interfaces" and not devices:
            raise ValueError("device is outside the authorized scope or does not exist")
        dids = [str(d["id"]) for d in devices if d.get("id")]
        if_rows, if_total = [], 0
        if dids:
            ic, ip = [f"device_id IN ({','.join('?' for _ in dids)})", "if_index IS NOT NULL AND if_index > 0"], list(dids)
            if search:
                pat = f"%{search.replace('!', '!!').replace('%', '!%').replace('_', '!_').lower()}%"
                ic.append("(LOWER(COALESCE(interface_name, '')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(description, '')) LIKE ? ESCAPE '!')"); ip.extend((pat, pat))
            dedup = _deduplicate_interface_options([dict(r) for r in conn.execute(f"SELECT id, device_id, interface_name, if_index, description, speed, oper_status FROM interfaces WHERE {' AND '.join(ic)} ORDER BY device_id, interface_name, id", tuple(ip)).fetchall()])
            if_total = len(dedup)
            if nmode == "interfaces":
                if_rows = dedup[(page - 1) * page_size:(page - 1) * page_size + page_size]
                _add_interface_vrf_options(conn, if_rows)
            else:
                if_rows = dedup
        sites = [dict(r) for r in conn.execute(site_q, tuple(params)).fetchall()]
        res = {"devices": devices, "interfaces": if_rows, "sites": sites}
        if nmode == "interfaces":
            res.update(mode="interfaces", device=devices[0], page=page, page_size=page_size, total=if_total, has_more=page * page_size < if_total)
        return res

def _add_interface_vrf_options(conn, interfaces: list[dict[str, Any]]) -> None:
    from core.interface_utils import normalize_interface_name
    from services.ipam_service import _current_cmdb_interface_ip_observations
    dids = sorted({str(r["device_id"]) for r in interfaces})
    if not dids:
        return
    ik = lambda r: (str(r["device_id"]), normalize_interface_name(r["interface_name"]).strip().casefold())
    ctxs: dict[tuple[str, str], set] = {}
    for r in _current_cmdb_interface_ip_observations(conn, device_ids=dids):
        lv, vid = str(r.get("local_context_key") or "").strip(), r.get("mapped_vrf_id")
        ctxs.setdefault(ik(r), set()).add((vid, lv) if vid and lv and r.get("context_type") == "vrf" else None)
    for r in interfaces:
        m = ctxs.get(ik(r), set())
        if len(m) == 1 and (ctx := next(iter(m))) is not None:
            r["vrf_id"], r["vrf_name"] = ctx

def _tenant_site_scope(tenant_id: str, site_ids: tuple[str, ...] | None, alias: str = "l") -> tuple[bool, list[str], list[Any]]:
    clauses, params = [], []
    if tenant_id:
        clauses.append(f"{alias}.tenant_id = ?"); params.append(tenant_id)
    if site_ids is not None:
        ns = tuple(str(v).strip() for v in site_ids if str(v).strip())
        if not ns:
            return False, [], []
        clauses.append(f"{alias}.site_id IN ({','.join('?' for _ in ns)})"); params.extend(ns)
    return True, clauses, params

def list_wan_links(*, page: int = 1, page_size: int = 20, site_id: str = "", provider: str = "", health_status: str = "", link_role: str = "", group_id: str = "", keyword: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any]:
    page, page_size = max(1, int(page)), max(1, min(100, int(page_size)))
    ok, clauses, params = _tenant_site_scope(tenant_id, site_ids)
    if not ok:
        return {"items": [], "total": 0, "summary": {"total_links": 0, "healthy_links": 0, "active_alerts": 0, "download_bps": 0, "upload_bps": 0, "max_util_pct": None}, "page": page, "page_size": page_size, "pages": 1}
    if site_id:
        clauses.append("l.site_id = ?"); params.append(site_id)
    if provider:
        clauses.append("l.provider = ?"); params.append(provider)
    if keyword:
        clauses.append("(LOWER(l.link_name) LIKE LOWER(?) OR LOWER(l.interface_name) LIKE LOWER(?) OR LOWER(l.site_name) LIKE LOWER(?))"); params.extend([f"%{keyword}%"] * 3)
    if health_status:
        clauses.append("COALESCE(c.health_status, 'unknown') = ?"); params.append(health_status)
    if link_role:
        if link_role not in {"standalone", "primary", "backup", "load_balanced"}:
            raise ValueError("link_role must be standalone, primary, backup or load_balanced")
        clauses.append("l.link_role = ?"); params.append(link_role)
    if group_id:
        clauses.append("EXISTS (SELECT 1 FROM wan_link_group_members gm WHERE gm.link_id = l.id AND gm.group_id = ?)"); params.append(group_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _db() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id {where}", tuple(params)).fetchone()[0])
        summary_row = conn.execute(
            f"""SELECT COUNT(*) AS total_links,
                       SUM(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' AND COALESCE(c.health_status, 'unknown') = 'healthy' THEN 1 ELSE 0 END) AS healthy_links,
                       COALESCE(SUM(c.active_alert_count), 0) AS active_alerts,
                       SUM(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' THEN c.download_bps END) AS download_bps,
                       SUM(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' THEN c.upload_bps END) AS upload_bps,
                       MAX(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' THEN GREATEST(c.download_bps * 100.0 / NULLIF(l.contracted_download_bps, 0), c.upload_bps * 100.0 / NULLIF(l.contracted_upload_bps, 0)) END) AS max_util_pct
                  FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A' {where}""",
            tuple(params),
        ).fetchone()
        rows = conn.execute(f"{_WAN_LINK_SELECT} {where} ORDER BY l.site_name, l.link_name LIMIT ? OFFSET ?", tuple(params + [page_size, (page - 1) * page_size])).fetchall()
        return {"items": [_apply_contract_utilization(dict(r)) for r in rows], "total": total, "summary": dict(summary_row or {}), "page": page, "page_size": page_size, "pages": max(1, (total + page_size - 1) // page_size)}

def _history_resolution(history_minutes: int) -> int:
    return 60 if history_minutes <= 60 else 300 if history_minutes <= 360 else 900 if history_minutes <= 1440 else 3600 if history_minutes <= 10080 else 7200

def _aggregate_history(rows: list[dict[str, Any]], step_seconds: int) -> list[dict[str, Any]]:
    if step_seconds <= 60:
        return rows
    buckets: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        try:
            p = datetime.fromisoformat(str(row.get("sampled_at")).replace("Z", "+00:00"))
            p = p if p.tzinfo else p.replace(tzinfo=timezone.utc)
            buckets.setdefault(int(p.timestamp()) // step_seconds * step_seconds, []).append(row)
        except (TypeError, ValueError):
            continue
    avg_k = ("download_bps", "upload_bps", "download_util_pct", "upload_util_pct", "in_error_rate", "out_error_rate", "in_discard_rate", "out_discard_rate")
    sum_k = ("in_error_delta", "out_error_delta", "in_discard_delta", "out_discard_delta")
    out = []
    for bucket, pts in sorted(buckets.items()):
        it = {**pts[-1], "sampled_at": datetime.fromtimestamp(bucket, tz=timezone.utc).replace(microsecond=0).isoformat()}
        for k in avg_k:
            vs = [float(p[k]) for p in pts if p.get(k) is not None]
            it[k] = round(sum(vs) / len(vs), 3) if vs else None
        for k in sum_k:
            vs = [int(p[k]) for p in pts if p.get(k) is not None]
            it[k] = sum(vs) if vs else None
        out.append(it)
    return out

def endpoint_packet_rates(sample: dict[str, Any], baseline: dict[str, Any] | None, max_gap: int) -> dict[str, float | None]:
    elapsed = 0.0
    if baseline and baseline["collection_status"] == sample["collection_status"] == "success":
        elapsed = (sample["sampled_at"] - baseline["sampled_at"]).total_seconds()
        u, ou, d, od = sample["device_uptime_cs"], baseline["device_uptime_cs"], sample["counter_discontinuity_time"], baseline["counter_discontinuity_time"]
        if (u is not None and ou is not None and u < ou) or (d is not None and od is not None and d != od):
            elapsed = 0.0
    return {
        f"{c.removesuffix('s')}_rate": (float(sample[c] - baseline[c]) / elapsed if 0 < elapsed <= max_gap and sample[c] is not None and baseline and baseline[c] is not None and sample[c] >= baseline[c] else None)
        for c in ("in_errors", "out_errors", "in_discards", "out_discards")
    }

def _endpoint_history(conn, link: dict[str, Any], cutoff: str, step_seconds: int) -> dict[str, list[dict[str, Any]]]:
    rows = conn.execute(
        "SELECT e.side, s.sampled_at, s.download_bps, s.upload_bps, s.collection_status, s.device_uptime_cs, s.counter_discontinuity_time, s.in_errors, s.out_errors, s.in_discards, s.out_discards "
        "FROM wan_link_endpoints e JOIN wan_endpoint_samples s ON s.link_id = e.link_id AND s.endpoint_id = e.id AND s.tenant_id = e.tenant_id AND s.side = e.side AND s.measurement_binding_version = e.measurement_binding_version "
        "WHERE e.link_id = ? AND e.tenant_id = ? AND e.endpoint_type = 'managed' AND s.sampled_at >= ? ORDER BY e.side, s.sampled_at",
        (link["id"], link.get("tenant_id") or "tenant-default", cutoff),
    ).fetchall()
    hist: dict[str, list[dict[str, Any]]] = {"A": [], "Z": []}
    prev: dict[str, dict[str, Any]] = {}
    max_gap = max(180, int(link.get("collection_interval_sec") or 60) * 3)
    for r in rows:
        s = dict(r)
        side = s["side"]
        base = prev.get(side)
        prev[side] = s
        hist[side].append({**{k: s[k] for k in ("sampled_at", "download_bps", "upload_bps", "collection_status")}, **endpoint_packet_rates(s, base, max_gap)})
    return {side: _aggregate_history(pts, step_seconds) for side, pts in hist.items()}

def get_wan_link_history(link_id: str, history_hours: int = 1, *, history_minutes: int | None = None, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any] | None:
    ok, clauses, params = _tenant_site_scope(tenant_id, site_ids)
    if not ok:
        return None
    with _db() as conn:
        link = conn.execute(f"SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope, COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version FROM wan_links l LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A' WHERE {' AND '.join(['l.id = ?', *clauses])}", tuple([link_id, *params])).fetchone()
        if not link:
            return None
        dur_m = max(5, min(int(history_minutes if history_minutes is not None else history_hours * 60), 43_200))
        cutoff_dt = _now() - timedelta(minutes=dur_m)
        cutoff = _iso(cutoff_dt)
        h_src = "wan_link_samples_5m" if dur_m <= 1440 else "wan_link_samples_1h"
        rows = []
        if dur_m > 60:
            rows = conn.execute(
                f"SELECT '' AS id, link_id, bucket_start AS sampled_at, avg_download_bps AS download_bps, avg_upload_bps AS upload_bps, avg_download_util_pct AS download_util_pct, avg_upload_util_pct AS upload_util_pct, avg_in_error_rate AS in_error_rate, avg_out_error_rate AS out_error_rate, avg_in_discard_rate AS in_discard_rate, avg_out_discard_rate AS out_discard_rate, in_error_total AS in_error_delta, out_error_total AS out_error_delta, in_discard_total AS in_discard_delta, out_discard_total AS out_discard_delta, CASE WHEN coverage_pct >= 80 THEN 'success' ELSE 'partial' END AS collection_status, quality_flags, NULL AS oper_status FROM {h_src} WHERE link_id = ? AND bucket_start >= ? ORDER BY bucket_start ASC",
                (link_id, cutoff),
            ).fetchall()
        if not rows:
            rows = conn.execute(f"SELECT * FROM {_sample_table()} WHERE link_id = ? AND sampled_at >= ? ORDER BY sampled_at ASC", (link_id, cutoff)).fetchall()
        events = conn.execute("SELECT * FROM wan_alert_events WHERE link_id = ? ORDER BY started_at DESC LIMIT 50", (link_id,)).fetchall()
        ep_vers = [dict(r) for r in conn.execute("SELECT measurement_scope, valid_from, valid_to FROM wan_link_endpoint_history WHERE link_id = ? AND side = 'A' ORDER BY valid_from", (link_id,)).fetchall()]
        h_rows = []
        for sr in rows:
            s = dict(sr)
            st = datetime.fromisoformat(str(s.get("sampled_at")).replace("Z", "+00:00"))
            st = st if st.tzinfo else st.replace(tzinfo=timezone.utc)
            eff = next((v for v in reversed(ep_vers) if datetime.fromisoformat(str(v["valid_from"]).replace("Z", "+00:00")) <= st and (v.get("valid_to") is None or st < datetime.fromisoformat(str(v["valid_to"]).replace("Z", "+00:00")))), None)
            s["measurement_scope"] = str((eff or {}).get("measurement_scope") or "shared_interface")
            h_rows.append(_apply_contract_utilization(s, preserve_observed_utilization=True))
        res, link_d = _history_resolution(dur_m), dict(link)
        return {"link": link_d, "history_hours": round(dur_m / 60, 4), "history_minutes": dur_m, "resolution": res, "start_time": cutoff_dt.isoformat(), "end_time": _iso(), "history": _aggregate_history(h_rows, res), "endpoint_history": _endpoint_history(conn, link_d, cutoff, res), "events": [dict(r) for r in events]}

def get_wan_link(link_id: str, *, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any] | None:
    ok, clauses, params = _tenant_site_scope(tenant_id, site_ids)
    if not ok:
        return None
    with _db() as conn:
        item = _row_dict(conn.execute(f"{_WAN_LINK_SELECT} WHERE {' AND '.join(['l.id = ?', *clauses])}", tuple([link_id, *params])).fetchone())
        return _apply_contract_utilization(item) if item else None

def _normalize_alert_time(value: str, field: str) -> str:
    try:
        p = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    return (p if p.tzinfo else p.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()

def list_wan_alert_events(*, page: int = 1, page_size: int = 20, status: str = "", severity: str = "", site_id: str = "", provider: str = "", link_id: str = "", keyword: str = "", start_at: str = "", end_at: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any]:
    page, page_size = max(1, int(page)), max(1, min(100, int(page_size)))
    ok, clauses, params = _tenant_site_scope(tenant_id, site_ids)
    if not ok:
        return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 1}
    for col, val in (("e.status", status), ("e.severity", severity), ("l.site_id", site_id), ("l.provider", provider), ("e.link_id", link_id)):
        if val:
            clauses.append(f"{col} = ?"); params.append(val)
    sv = _normalize_alert_time(start_at, "start_at") if start_at else None
    ev = _normalize_alert_time(end_at, "end_at") if end_at else None
    if sv:
        clauses.append("e.started_at >= ?"); params.append(sv)
    if ev:
        clauses.append("e.started_at <= ?"); params.append(ev)
    if sv and ev and ev < sv:
        raise ValueError("end_at must be after start_at")
    if keyword:
        clauses.append("(LOWER(e.title) LIKE LOWER(?) OR LOWER(e.message) LIKE LOWER(?) OR LOWER(l.link_name) LIKE LOWER(?))"); params.extend([f"%{keyword}%"] * 3)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _db() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id {where}", tuple(params)).fetchone()[0])
        rows = conn.execute(f"SELECT e.*, l.link_name, l.site_name, l.provider FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id {where} ORDER BY e.started_at DESC LIMIT ? OFFSET ?", tuple(params + [page_size, (page - 1) * page_size])).fetchall()
        return {"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size, "pages": max(1, (total + page_size - 1) // page_size)}

async def test_wan_link_collection(link_id: str) -> dict[str, Any] | None:
    with _db() as conn:
        if not conn.execute("SELECT 1 FROM wan_links WHERE id = ?", (link_id,)).fetchone():
            return None
    return {"link_id": link_id, "status": "unsupported", "error_code": "librenms_interface_rule_unsupported", "error_message": "No supported interface rule exists in the pinned LibreNMS YAML bundle; profile-derived OIDs are not polled.", "items": []}

async def test_wan_link_configuration(payload: dict[str, Any]) -> dict[str, Any]:
    did, iid = str(payload.get("device_id") or "").strip(), str(payload.get("interface_id") or "").strip()
    if not did or not iid:
        return {"status": "invalid_configuration", "error_code": "device_interface_required", "items": []}
    with _db() as conn:
        dev = _row_dict(conn.execute("SELECT id, site, site_id FROM devices WHERE id = ?", (did,)).fetchone())
        if not dev or not conn.execute("SELECT 1 FROM interfaces WHERE id = ? AND device_id = ?", (iid, did)).fetchone():
            return {"status": "invalid_configuration", "error_code": "device_interface_not_found", "items": []}
        if sid := str(payload.get("site_id") or "").strip():
            site = _row_dict(conn.execute("SELECT id, site_name FROM sites WHERE id = ?", (sid,)).fetchone())
            sel_v = {str(site.get(k) or "").strip() for k in ("id", "site_name")} if site else set()
            dev_v = {str(dev.get(k) or "").strip() for k in ("site_id", "site")} - {""}
            if not site or (sel_v and dev_v and not sel_v & dev_v):
                return {"status": "invalid_configuration", "error_code": "device_site_mismatch", "items": []}
    return {"status": "unsupported", "error_code": "librenms_interface_rule_unsupported", "error_message": "No supported interface rule exists in the pinned LibreNMS YAML bundle; profile-derived OIDs are not polled.", "items": [], "complete_items": 0, "total_items": 0}

def upsert_wan_link(payload: dict[str, Any], link_id: str | None = None) -> dict[str, Any]:
    now = _iso()
    with _db() as conn:
        did, iid = str(payload.get("device_id") or "").strip(), str(payload.get("interface_id") or "").strip()
        if not did or not iid:
            raise ValueError("device_id and interface_id are required")
        dev = _row_dict(conn.execute("SELECT id, hostname, site, site_id FROM devices WHERE id = ?", (did,)).fetchone())
        iface = _row_dict(conn.execute("SELECT id, device_id, interface_name, if_index FROM interfaces WHERE id = ? AND device_id = ?", (iid, did)).fetchone())
        if not dev or not iface:
            raise ValueError("Selected device or interface does not exist")
        sid = str(payload.get("site_id") or "").strip()
        site = _row_dict(conn.execute("SELECT id, site_name, timezone FROM sites WHERE id = ?", (sid,)).fetchone()) if sid else None
        if sid and not site:
            raise ValueError("Selected site does not exist")
        sel_v = {str(site.get("id") or "").strip(), str(site.get("site_name") or "").strip()} if site else set()
        dev_v = {v for v in (str(dev.get("site_id") or "").strip(), str(dev.get("site") or "").strip()) if v}
        if sel_v and dev_v and not sel_v & dev_v:
            raise ValueError("Selected device does not belong to the selected site")
        if (cif := iface.get("if_index")) is None:
            raise ValueError("if_index is required; run an SNMP interface sync first")
        if str(payload.get("link_role") or "standalone") not in {"standalone", "primary", "backup", "load_balanced"}:
            raise ValueError("link_role must be standalone, primary, backup or load_balanced")
        if str(payload.get("direction_mode") or "normal") not in {"normal", "reversed"}:
            raise ValueError("direction_mode must be normal or reversed")
        if link_id:
            if not conn.execute("SELECT 1 FROM wan_links WHERE id = ?", (link_id,)).fetchone():
                raise ValueError("WAN link not found")
            cur_a = _row_dict(conn.execute("SELECT device_id, interface_id, if_index, counter_orientation FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'", (link_id,)).fetchone())
            if cur_a and (str(cur_a.get("device_id") or "") != did or str(cur_a.get("interface_id") or "") != iid or int(cur_a.get("if_index") or 0) != int(cif) or str(cur_a.get("counter_orientation") or "normal") != str(payload.get("direction_mode") or "normal")):
                raise ValueError("A endpoint is versioned; update the circuit endpoint through the circuit configuration API")
        link_id = link_id or str(payload.get("id") or f"wan-link-{uuid.uuid4().hex}")
        down_m, up_m = _num(payload.get("contracted_download_mbps")), _num(payload.get("contracted_upload_mbps"))
        if down_m is None or up_m is None or down_m <= 0 or up_m <= 0:
            raise ValueError("contracted download/upload bandwidth must be greater than zero")
        vals = {
            "id": link_id, "link_name": str(payload.get("link_name") or "").strip(), "site_id": sid,
            "site_name": str(payload.get("site_name") or (site.get("site_name") if site else "") or dev.get("site") or "").strip(),
            "device_id": did, "interface_id": iid, "interface_name": str(payload.get("interface_name") or iface.get("interface_name") or ""),
            "if_index": int(cif), "provider": str(payload.get("provider") or ""), "circuit_number": str(payload.get("circuit_number") or ""),
            "public_ip": str(payload.get("public_ip") or ""), "link_type": str(payload.get("link_type") or "Internet"),
            "link_role": str(payload.get("link_role") or "standalone"), "direction_mode": str(payload.get("direction_mode") or "normal"),
            "contracted_download_bps": int(round(down_m * 1_000_000)), "contracted_upload_bps": int(round(up_m * 1_000_000)),
            "collection_interval_sec": int(payload.get("collection_interval_sec") or 60),
            "timezone": str(payload.get("timezone") or (site.get("timezone") if site else None) or "Asia/Shanghai"),
            "enabled": bool(payload.get("enabled", True)), "maintenance_window": str(payload.get("maintenance_window") or ""),
            "notes": str(payload.get("notes") or ""), "created_at": now, "updated_at": now,
        }
        if not vals["link_name"]:
            raise ValueError("link_name is required")
        _upsert(conn, "wan_links", vals, ("id",), {"id", "created_at"})
        _ensure_alert_rules(conn, vals, now)
        a_ep = _row_dict(conn.execute("SELECT measurement_scope FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'", (link_id,)).fetchone())
        if str((a_ep or {}).get("measurement_scope") or "shared_interface") != "dedicated":
            conn.execute("UPDATE wan_link_current_status SET download_util_pct = NULL, upload_util_pct = NULL, health_status = 'unknown', updated_at = ? WHERE link_id = ?", (now, link_id))
        else:
            conn.execute("UPDATE wan_link_current_status SET download_util_pct = CASE WHEN download_bps IS NULL THEN NULL ELSE download_bps * 100.0 / NULLIF(?, 0) END, upload_util_pct = CASE WHEN upload_bps IS NULL THEN NULL ELSE upload_bps * 100.0 / NULLIF(?, 0) END, updated_at = ? WHERE link_id = ?", (vals["contracted_download_bps"], vals["contracted_upload_bps"], now, link_id))
        conn.commit()
        return _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ?", (link_id,)).fetchone()) or vals

def _delete_wan_link_records(conn, link_id: str) -> None:
    if corr_ids := [str(r[0]) for r in conn.execute("SELECT id FROM wan_correlation_events WHERE correlation_group = ?", (f"link:{link_id}",)).fetchall()]:
        ph = ", ".join("?" for _ in corr_ids)
        conn.execute(f"DELETE FROM wan_correlation_evidence WHERE event_id IN ({ph})", corr_ids)
        conn.execute(f"DELETE FROM wan_correlation_events WHERE id IN ({ph})", corr_ids)
    if ev_ids := [str(r[0]) for r in conn.execute("SELECT id FROM wan_alert_events WHERE link_id = ?", (link_id,)).fetchall()]:
        conn.execute(f"DELETE FROM wan_alert_event_audit WHERE event_id IN ({', '.join('?' for _ in ev_ids)})", ev_ids)
    for tbl in ("wan_alert_events", "wan_alert_rules", "wan_probe_bindings", "wan_link_group_members", "wan_maintenance_windows", "wan_baselines", "wan_capacity_recommendations", "wan_link_current_status", "wan_endpoint_samples", _sample_table(), *(["wan_link_samples_1m"] if _USE_PG else []), "wan_link_samples_5m", "wan_link_samples_1h", "wan_link_samples_daily"):
        conn.execute(f"DELETE FROM {tbl} WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_links WHERE id = ?", (link_id,))

def delete_wan_links_for_device(conn, device_id: str) -> int:
    link_ids = [str(r[0]) for r in conn.execute("SELECT id FROM wan_links WHERE device_id = ?", (device_id,)).fetchall()]
    for lid in link_ids:
        _delete_wan_link_records(conn, lid)
    return len(link_ids)

def delete_wan_link(link_id: str) -> bool:
    with _db() as conn:
        if not conn.execute("SELECT 1 FROM wan_links WHERE id = ?", (link_id,)).fetchone():
            return False
        _delete_wan_link_records(conn, link_id)
        conn.commit()
        return True

def run_wan_collection_once(*, scheduler_lease: Any = None) -> dict[str, Any]:
    if scheduler_lease is not None:
        scheduler_lease.require_active()
    allowed, _, deny_reason = _topology_entitlement_allowed(protocol="snmp")
    if not allowed:
        return {"success": True, "status": "paused_license", "reason": deny_reason, "total": 0, "results": []}
    with _db() as conn:
        links = [dict(r) for r in conn.execute("SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope, COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version FROM wan_links l LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A' WHERE l.enabled = TRUE ORDER BY l.id").fetchall()]
        ep_by_link: dict[str, list[dict[str, Any]]] = {}
        devs_by_id: dict[str, dict[str, Any]] = {}
        if links:
            lids = [str(l["id"]) for l in links]
            for r in conn.execute(
                f"SELECT e.*, l.tenant_id AS link_tenant_id, i.id AS cmdb_interface_id, i.device_id AS cmdb_interface_device_id, i.if_index AS cmdb_if_index, d.id AS cmdb_device_id, d.tenant_id AS cmdb_device_tenant_id "
                f"FROM wan_link_endpoints e JOIN wan_links l ON l.id = e.link_id LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = e.device_id LEFT JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id "
                f"WHERE e.link_id IN ({','.join('?' for _ in lids)}) ORDER BY e.link_id, e.side", tuple(lids),
            ).fetchall():
                ep = dict(r)
                ei, ci = _num(ep.get("if_index")), _num(ep.get("cmdb_if_index"))
                ep["binding_valid"] = bool(
                    str(ep.get("endpoint_type") or "").lower() == "managed" and str(ep.get("tenant_id") or "") == str(ep.get("link_tenant_id") or "")
                    and str(ep.get("cmdb_device_id") or "") == str(ep.get("device_id") or "") and str(ep.get("cmdb_device_tenant_id") or "") == str(ep.get("tenant_id") or "")
                    and str(ep.get("cmdb_interface_id") or "") == str(ep.get("interface_id") or "") and str(ep.get("cmdb_interface_device_id") or "") == str(ep.get("device_id") or "")
                    and ei is not None and ei > 0 and ci is not None and ci == ei
                )
                ep_by_link.setdefault(str(ep["link_id"]), []).append(ep)
            vdids = sorted({str(ep.get("device_id")) for eps in ep_by_link.values() for ep in eps if ep.get("binding_valid") and ep.get("device_id")})
            if vdids:
                devs_by_id = {str(r["id"]): dict(r) for r in conn.execute(f"SELECT * FROM devices WHERE id IN ({','.join('?' for _ in vdids)})", tuple(vdids)).fetchall()}
            for l in links:
                l["endpoints"] = ep_by_link.get(str(l["id"]), [])
    if not links:
        return {"success": True, "total": 0, "results": []}
    async def _run() -> list[dict[str, Any]]:
        sdt, sem = _now().replace(second=0, microsecond=0), asyncio.Semaphore(8)
        # Preserve A/Z link-pair order so paired endpoints enter the semaphore window together.
        indexes_by_device: dict[str, set[int]] = {}
        ordered_dids: list[str] = []
        seen_dids: set[str] = set()
        for l in links:
            for ep in sorted(l.get("endpoints", []), key=lambda e: str(e.get("side") or "")):
                if ep.get("binding_valid") and ep.get("device_id"):
                    did = str(ep["device_id"])
                    if did not in seen_dids:
                        seen_dids.add(did)
                        ordered_dids.append(did)
                    idx_val = _num(ep.get("if_index"))
                    if idx_val is not None and idx_val > 0 and float(int(idx_val)) == idx_val:
                        indexes_by_device.setdefault(did, set()).add(int(idx_val))
        async def _poll_device(did: str) -> dict[str, Any]:
            if scheduler_lease is not None:
                scheduler_lease.require_active()
            allowed_now, _, deny_now = _topology_entitlement_allowed(protocol="snmp")
            if not allowed_now:
                return {"status": "paused_license", "error_code": "topology_license_denied", "error_message": deny_now, "items": []}
            if did not in devs_by_id:
                return {"status": "device_not_found", "error_code": "device_not_found", "items": []}
            sig = inspect.signature(_collect_wan_device_snapshot)
            if "if_indexes" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                return await _collect_wan_device_snapshot(devs_by_id[did], sem, if_indexes=sorted(indexes_by_device.get(did) or ()))
            return await _collect_wan_device_snapshot(devs_by_id[did], sem)
        tasks = {did: asyncio.create_task(_poll_device(did)) for did in ordered_dids}
        async def _settle_link(link: dict[str, Any]) -> dict[str, Any]:
            dep_ids = sorted({str(ep.get("device_id")) for ep in link.get("endpoints", []) if ep.get("binding_valid") and ep.get("device_id")})
            if dep_ids:
                dep_results = await asyncio.gather(*(tasks[did] for did in dep_ids))
                link_snaps = dict(zip(dep_ids, dep_results))
            else:
                link_snaps = {}
            return await _collect_link(link, sampled_dt=sdt, endpoint_snapshots=link_snaps, scheduler_lease=scheduler_lease)
        try:
            return await asyncio.gather(*(_settle_link(l) for l in links))
        finally:
            for t in tasks.values():
                if not t.done():
                    t.cancel()
    results = asyncio.run(_run())
    return {"success": True, "total": len(results), "results": results}
