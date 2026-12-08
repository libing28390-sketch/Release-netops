"""WAN circuit monitoring with endpoint-scoped IF-MIB samples.

Raw counters and derived rates are stored together so a failed collection
never turns a valid previous rate into a misleading zero. Managed endpoints
share one IF-MIB snapshot per device and require a current CMDB binding.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from database import _USE_PG, get_db_connection
from services.rack_scope_service import RackScope, device_scope_predicate
from services.snmp_counter_service import calculate_counter_delta, parse_counter_value


logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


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
    number = _num(value)
    return None if number is None else max(0, int(round(number)))


def _counter_width(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        width = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return width if width in (32, 64) else None


def _measurement_scope(item: dict[str, Any] | None) -> str:
    """Return the verified A-side counter scope, failing closed when absent."""
    if not item:
        return "shared_interface"
    flags = _json_object(item.get("quality_flags"))
    flagged_scope = str(flags.get("measurement_scope") or "").strip().lower()
    if flagged_scope in {"dedicated", "shared_interface"}:
        return flagged_scope
    if flags.get("measurement_scope_shared_interface"):
        return "shared_interface"
    explicit = str(item.get("measurement_scope") or "").strip().lower()
    if explicit in {"dedicated", "shared_interface"}:
        return explicit
    endpoints = item.get("endpoints") or []
    if isinstance(endpoints, list):
        a_endpoint = next((endpoint for endpoint in endpoints if isinstance(endpoint, dict) and str(endpoint.get("side") or "").upper() == "A"), None)
        if a_endpoint:
            scope = str(a_endpoint.get("measurement_scope") or "").strip().lower()
            if scope in {"dedicated", "shared_interface"}:
                return scope
    return "shared_interface"


def _apply_contract_utilization(
    item: dict[str, Any],
    *,
    preserve_observed_utilization: bool = False,
) -> dict[str, Any]:
    """Calculate circuit utilization only for an explicitly dedicated A port."""
    if "health_status" in item and str(item.get("transport_status") or "unknown").lower() == "unknown":
        item["health_status"] = "unknown"
    if _measurement_scope(item) != "dedicated":
        item["download_util_pct"] = None
        item["upload_util_pct"] = None
        item["measurement_scope"] = _measurement_scope(item)
        return item
    item["measurement_scope"] = "dedicated"
    if preserve_observed_utilization:
        # History rows already carry utilization calculated with the contract
        # version active at sample time. They do not include the contract
        # bandwidth columns, so recalculating here would erase valid values.
        return item
    for direction in ("download", "upload"):
        rate = _num(item.get(f"{direction}_bps"))
        contract = _num(item.get(f"contracted_{direction}_bps"))
        item[f"{direction}_util_pct"] = round(rate * 100 / contract, 3) if rate is not None and contract and contract > 0 else None
    return item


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


_WAN_RECOMMENDED_ROLES = (
    "core", "distribution", "access", "edge", "border", "gateway", "router", "firewall", "sd-wan",
    "wan_edge", "internet_edge", "ce", "pe", "cpe", "dc_edge", "sdwan_edge", "security_edge", "cloud_gateway",
)
# Kept as an import-compatible alias; roles now only affect recommendation order.
_WAN_DEVICE_ROLES = _WAN_RECOMMENDED_ROLES
_WAN_DEVICE_CATEGORIES = (
    "network", "router", "firewall", "gateway", "edge", "security-gateway", "sd-wan",
)


def _normalize_interface_name(value: Any) -> str:
    """Normalize common vendor aliases so Et0/0 and Ethernet0/0 deduplicate."""
    name = re.sub(r"[\s_-]+", "", str(value or "").strip().lower())
    for prefix in (
        "hundredgigabitethernet", "tengigabitethernet", "gigabitethernet",
        "fastethernet", "ethernet", "loopback", "portchannel",
    ):
        if name.startswith(prefix):
            return {"hundredgigabitethernet": "hu", "tengigabitethernet": "te", "gigabitethernet": "gi", "fastethernet": "fa", "ethernet": "et", "loopback": "lo", "portchannel": "po"}[prefix] + name[len(prefix):]
    return name


def _deduplicate_interface_options(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, Any]] = []
    for row in rows:
        try:
            if_index = int(row.get("if_index"))
        except (TypeError, ValueError):
            continue
        if if_index <= 0:
            continue
        key = (str(row.get("device_id") or ""), _normalize_interface_name(row.get("interface_name")))
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


def _interface_status(item: dict[str, Any]) -> str:
    status = str(item.get("status") or "unknown").lower()
    return "up" if status in {"up", "1", "operup"} else "down" if status in {"down", "2", "operdown"} else "unknown"


def _directional_counters(link: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Apply the configured logical direction without changing raw evidence."""
    if str(link.get("direction_mode") or "normal") == "reversed":
        return {
            **current,
            "in_octets": current.get("out_octets"),
            "out_octets": current.get("in_octets"),
            "in_octets_hc": current.get("out_octets_hc"),
            "out_octets_hc": current.get("in_octets_hc"),
            "in_octets_32": current.get("out_octets_32"),
            "out_octets_32": current.get("in_octets_32"),
        }
    return current


def _match_interface(link: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Match only after the caller has verified the stable CMDB binding."""
    if not str(link.get("device_id") or "").strip() or not str(link.get("interface_id") or "").strip():
        return None
    wanted_index = str(link.get("if_index") or "").strip()
    if not wanted_index.isdigit() or int(wanted_index) <= 0:
        return None
    matches = [
        item for item in items
        if str(item.get("if_index", item.get("index")) or "").strip() == wanted_index
    ]
    return matches[0] if len(matches) == 1 else None


def _calculate_rates(link: dict[str, Any], current: dict[str, Any], previous: dict[str, Any] | None, sampled_at: datetime) -> tuple[dict[str, Any], dict[str, Any]]:
    shared_scope = _measurement_scope(link) == "shared_interface"
    flags: dict[str, Any] = {"measurement_scope_shared_interface": True} if shared_scope else {}
    if not previous or str(previous.get("collection_status")) != "success":
        flags["baseline"] = True
        return {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}, flags

    previous_flags = _json_object(previous.get("quality_flags"))
    current_scope = _measurement_scope(link)
    current_scope_version = link.get("measurement_scope_version")
    previous_scope_version = previous_flags.get("measurement_scope_version")
    if previous_flags.get("measurement_scope") != current_scope or (
        current_scope_version not in (None, "") and str(previous_scope_version or "") != str(current_scope_version)
    ):
        flags["endpoint_binding_baseline"] = True
        return {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}, flags

    elapsed = (sampled_at - datetime.fromisoformat(str(previous["sampled_at"]).replace("Z", "+00:00"))).total_seconds()
    if elapsed < 10 or elapsed > max(600, int(link.get("collection_interval_sec") or 60) * 3):
        flags["interval_abnormal"] = True
        return {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}, flags

    current_width = _counter_width(current.get("counter_width"))
    previous_width = _counter_width(previous.get("counter_width"))
    if current_width is None or previous_width is None:
        flags["counter_width_unknown"] = True
        flags["baseline"] = True
        return {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}, flags
    if current_width != previous_width:
        flags["counter_width_changed"] = True
        flags["baseline"] = True
        return {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}, flags

    current_discontinuity_time = parse_counter_value(current.get("counter_discontinuity_time"), 32)
    previous_discontinuity_time = parse_counter_value(
        _json_object(previous.get("quality_flags")).get("counter_discontinuity_time"),
        32,
    )
    if current_discontinuity_time is None or previous_discontinuity_time is None:
        flags["counter_discontinuity_unknown"] = True

    values: dict[str, Any] = {}
    current = _directional_counters(link, current)
    previous = _directional_counters(link, previous)
    counter_width = current_width
    for direction, column in (("download", "in_octets"), ("upload", "out_octets")):
        raw_now = current.get(column)
        raw_old = previous.get(column)
        if raw_now is None or raw_old is None:
            flags[f"{direction}_counter_missing"] = True
            values[f"{direction}_bps"] = None
            values[f"{direction}_util_pct"] = None
            continue
        now_counter = parse_counter_value(raw_now, counter_width)
        old_counter = parse_counter_value(raw_old, counter_width)
        if now_counter is None or old_counter is None:
            flags[f"{direction}_counter_invalid"] = True
            values[f"{direction}_bps"] = None
            values[f"{direction}_util_pct"] = None
            continue
        speed_bps = max(0.0, (_num(current.get("speed_mbps")) or 0.0) * 1_000_000)
        max_counter_rate = speed_bps / 8 if counter_width == 32 and speed_bps > 0 else None
        delta_result = calculate_counter_delta(
            now_counter,
            old_counter,
            elapsed,
            counter_width,
        # The reported interface capacity is used only to detect ambiguous
        # multiple wraps of Counter32. Counter64 rates remain uncapped; a
        # missing speed cannot prove that a Counter32 increment was unique.
            max_rate_per_sec=max_counter_rate,
            current_uptime_cs=int(_num(current.get("device_uptime_cs")) or 0) or None,
            previous_uptime_cs=int(_num(previous.get("device_uptime_cs")) or 0) or None,
            current_discontinuity_time=current_discontinuity_time,
            previous_discontinuity_time=previous_discontinuity_time,
        )
        counter_status = str(delta_result.get("status") or "invalid")
        if delta_result.get("counter_discontinuity_quality") == "unknown":
            flags["counter_discontinuity_unknown"] = True
        if counter_status == "counter_discontinuity":
            flags[f"{direction}_counter_discontinuity_changed"] = True
            values[f"{direction}_bps"] = None
            values[f"{direction}_util_pct"] = None
            continue
        if counter_status == "wrapped":
            flags[f"{direction}_counter_wrap"] = True
        elif counter_status in {"ambiguous_wrap_or_reset", "device_restart"}:
            # Keep the WAN contract stable: a reset/reboot is a quality flag,
            # never a synthetic zero-rate sample.  The shared counter helper
            # uses a more precise status internally, while the WAN API has
            # historically exposed the compact *_counter_reset key.
            flags[f"{direction}_counter_reset"] = True
            values[f"{direction}_bps"] = None
            values[f"{direction}_util_pct"] = None
            continue
        elif counter_status != "ok":
            flags[f"{direction}_counter_{counter_status}"] = True
            values[f"{direction}_bps"] = None
            values[f"{direction}_util_pct"] = None
            continue
        rate = int(round(float(delta_result["rate_per_sec"]) * 8))
        physical_bps = max(0, int(round(_num(current.get("speed_mbps")) or 0)) * 1_000_000)
        if physical_bps and rate > physical_bps * 1.2:
            # A live interface can legitimately report more traffic than the
            # nominal speed stored in IF-MIB (for example, stale speed data,
            # virtual lab links, or a contracted rate that differs from the
            # port's reported speed). Keep the measured rate so the WAN page
            # remains useful; expose the mismatch as quality evidence instead
            # of turning a successful counter delta into a blank sample.
            flags[f"{direction}_over_interface_speed"] = True
        contracted = _bps(link.get(f"contracted_{direction}_bps")) or 0
        values[f"{direction}_bps"] = rate
        values[f"{direction}_util_pct"] = round(rate / contracted * 100, 3) if contracted else None
    if shared_scope:
        values["download_util_pct"] = None
        values["upload_util_pct"] = None
    return values, flags


def _derive_interface_link_state(
    endpoints: list[dict[str, Any]],
    samples: list[dict[str, Any]],
) -> tuple[str, str, str]:
    """Derive transport health from fresh interface state and dedicated traffic."""
    by_side = {
        str(sample.get("side") or "").upper(): sample
        for sample in samples
        if str(sample.get("side") or "").upper() in {"A", "Z"}
    }
    endpoint_sides = {
        str(endpoint.get("side") or "").upper()
        for endpoint in endpoints
        if str(endpoint.get("endpoint_type") or "managed").lower() == "managed"
    }

    # An explicit, successfully collected DOWN at either endpoint is enough
    # to report the circuit unavailable, even if the other poll failed.
    for side in ("A", "Z"):
        sample = by_side.get(side)
        if not sample or str(sample.get("collection_status") or "").lower() != "success":
            continue
        admin = str(sample.get("admin_status") or "unknown").strip().lower().replace(" ", "_").replace("-", "_")
        oper = str(sample.get("oper_status") or "unknown").strip().lower()
        if admin in {"down", "administratively_down"} or oper == "down":
            reason = "interface_admin_down" if admin in {"down", "administratively_down"} else "interface_oper_down"
            return "unavailable", "down", reason

    if endpoint_sides != {"A", "Z"}:
        return "unknown", "unknown", "endpoint_pair_incomplete"
    dedicated_sides = {
        str(endpoint.get("side") or "").upper()
        for endpoint in endpoints if endpoint.get("measurement_scope") == "dedicated"
    }
    if any(
        side in dedicated_sides and str(sample.get("collection_status") or "").lower() == "success"
        and any((_num(sample.get(key)) or 0) > 0 for key in ("download_bps", "upload_bps"))
        for side, sample in by_side.items()
    ):
        return "healthy", "up", "dedicated_traffic_observed"
    if any(
        side not in by_side or str(by_side[side].get("collection_status") or "").lower() != "success"
        for side in ("A", "Z")
    ):
        return "unknown", "unknown", "endpoint_collection_incomplete"

    states = []
    for side in ("A", "Z"):
        sample = by_side[side]
        admin = str(sample.get("admin_status") or "unknown").strip().lower().replace(" ", "_").replace("-", "_")
        oper = str(sample.get("oper_status") or "unknown").strip().lower()
        states.append(admin in {"up", "1"} and oper in {"up", "1"})
    if all(states):
        return "healthy", "up", ""
    return "unknown", "unknown", "interface_state_unknown"


def _compare_endpoint_traffic(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Describe comparable traffic windows without assigning service health."""
    by_side = {sample.get("side"): sample for sample in samples}
    a, z = by_side.get("A"), by_side.get("Z")
    if not a or not z or any(s.get("collection_status") != "success" for s in (a, z)):
        return {"status": "unknown", "reason": "endpoint_collection_incomplete"}
    a_flags, z_flags = (_json_object(s.get("quality_flags")) for s in (a, z))
    if any(flags.get("measurement_scope") != "dedicated" for flags in (a_flags, z_flags)):
        return {"status": "unknown", "reason": "measurement_scope_not_comparable"}
    a_start, a_end = (_sample_time(a_flags.get(key)) for key in ("rate_window_started_at", "observed_at"))
    z_start, z_end = (_sample_time(z_flags.get(key)) for key in ("rate_window_started_at", "observed_at"))
    if not (a_start and a_end and z_start and z_end and a_start < a_end and z_start < z_end):
        return {"status": "unknown", "reason": "rate_window_unknown"}
    max_skew = max(abs((a_start - z_start).total_seconds()), abs((a_end - z_end).total_seconds()))
    overlap = max(0.0, (min(a_end, z_end) - max(a_start, z_start)).total_seconds())
    overlap /= max((a_end - a_start).total_seconds(), (z_end - z_start).total_seconds())
    timing = {"max_skew_seconds": round(max_skew, 3), "overlap_ratio": round(overlap, 3)}
    if max_skew > 5 or overlap < 0.9:
        return {"status": "unknown", "reason": "rate_windows_misaligned", **timing}

    # Undo presentation orientation before comparing physical egress with peer ingress.
    def physical_rates(sample: dict, flags: dict) -> tuple[int | None, int | None]:
        download, upload = sample.get("download_bps"), sample.get("upload_bps")
        return (upload, download) if flags.get("counter_orientation") == "reversed" else (download, upload)

    a_in, a_out = physical_rates(a, a_flags)
    z_in, z_out = physical_rates(z, z_flags)
    directions = {
        key: {"egress_bps": egress, "ingress_bps": ingress, "difference_bps": abs(egress - ingress)}
        for key, egress, ingress in (("a_to_z", a_out, z_in), ("z_to_a", z_out, a_in))
        if egress is not None and ingress is not None
    }
    if not directions:
        return {"status": "unknown", "reason": "rate_evidence_incomplete", **timing}
    return {"status": "comparable", "directions": directions, **timing}


def _ensure_alert_rules(conn, link: dict[str, Any], now: str) -> None:
    defaults = [
        ("interface_down", "critical", None, 180, None, 120),
        ("zero_traffic", "warning", 0, 0, 0, 60),
        ("util_70", "info", 70, 600, 60, 300),
        ("util_85", "warning", 85, 300, 70, 300),
        ("util_95", "critical", 95, 120, 85, 300),
    ]
    for metric, severity, threshold, duration, recovery, recovery_duration in defaults:
        conn.execute(
            """INSERT INTO wan_alert_rules
                (id, link_id, metric, severity, threshold_value, duration_sec,
                 recovery_threshold, recovery_duration_sec, enabled, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE, ?, ?)
               ON CONFLICT(link_id, metric) DO NOTHING""",
            (f"wan-rule-{uuid.uuid4().hex}", link["id"], metric, severity, threshold, duration, recovery, recovery_duration, now, now),
        )


def _sample_value(sample: dict[str, Any], metric: str) -> float | bool | None:
    if metric == "interface_down":
        # Only an explicit IF-MIB ``down`` from a successful walk is a Down
        # observation.  ``unknown``/``testing``/partial walks and transport
        # failures must never be promoted to an interface-down alarm.
        return str(sample.get("oper_status") or "unknown").lower() == "down" and str(sample.get("collection_status")) == "success"
    if metric == "zero_traffic":
        if _measurement_scope(sample) != "dedicated":
            return None
        if str(sample.get("collection_status") or "").lower() != "success":
            return None
        download = _num(sample.get("download_bps"))
        upload = _num(sample.get("upload_bps"))
        if download is None or upload is None:
            return None
        return download <= 0 and upload <= 0
    if metric.startswith("util_"):
        if _measurement_scope(sample) == "shared_interface":
            return None
        flags = _json_object(sample.get("quality_flags"))
        if flags.get("measurement_scope_shared_interface"):
            return None
        download = _num(sample.get("download_util_pct"))
        upload = _num(sample.get("upload_util_pct"))
        values = [value for value in (download, upload) if value is not None]
        return max(values) if values else None
    return None


def _evaluate_alerts(conn, link: dict[str, Any], now: str) -> int:
    rules = conn.execute("SELECT * FROM wan_alert_rules WHERE link_id = ? AND enabled = TRUE", (link["id"],)).fetchall()
    samples = [dict(row) for row in conn.execute(
        f"SELECT * FROM {_sample_table()} WHERE link_id = ? ORDER BY sampled_at DESC LIMIT 80", (link["id"],)
    ).fetchall()]
    active_count = 0
    interval = int(link.get("collection_interval_sec") or 60)
    from services.wan_p1_service import is_wan_link_in_maintenance
    in_maintenance = is_wan_link_in_maintenance(conn, str(link["id"]), str(link.get("site_id") or ""), now)
    shared_scope = _measurement_scope(link) == "shared_interface"
    if shared_scope:
        # Traffic-derived circuit events raised under a previous dedicated
        # binding are no longer actionable once the source counter is known to
        # aggregate multiple circuits.
        active_util_events = conn.execute(
            "SELECT id, details FROM wan_alert_events WHERE link_id = ? AND (metric LIKE 'util_%' OR metric = 'zero_traffic') AND status IN ('firing', 'acknowledged')",
            (link["id"],),
        ).fetchall()
        for event_row in active_util_events:
            event = dict(event_row)
            details = _json_object(event.get("details"))
            details.update({"resolution_reason": "measurement_scope_shared_interface"})
            conn.execute(
                "UPDATE wan_alert_events SET status = 'resolved', recovered_at = ?, last_seen_at = ?, details = ?, updated_at = ? WHERE id = ?",
                (now, now, json.dumps(details, ensure_ascii=False), now, event["id"]),
            )
    for rule_row in rules:
        rule = dict(rule_row)
        metric = str(rule["metric"])
        if shared_scope and (metric.startswith("util_") or metric == "zero_traffic"):
            continue
        trigger_value = _num(rule.get("threshold_value"))
        recovery_value = _num(rule.get("recovery_threshold"))
        triggered = 0
        recovered = 0
        for sample in samples:
            value = _sample_value(sample, metric)
            if isinstance(value, bool):
                is_triggered = value
                is_recovered = not value
            elif value is None:
                is_triggered = False
                is_recovered = False
            else:
                is_triggered = trigger_value is not None and value >= trigger_value
                is_recovered = recovery_value is not None and value <= recovery_value
            if is_triggered:
                triggered += 1
            else:
                break
        for sample in samples:
            value = _sample_value(sample, metric)
            if isinstance(value, bool):
                is_recovered = not value
            elif value is None:
                is_recovered = False
            else:
                is_recovered = recovery_value is not None and value <= recovery_value
            if is_recovered:
                recovered += 1
            else:
                break

        event = conn.execute(
            "SELECT * FROM wan_alert_events WHERE link_id = ? AND metric = ? AND status IN ('firing', 'acknowledged') ORDER BY started_at DESC LIMIT 1",
            (link["id"], metric),
        ).fetchone()
        event_dict = _row_dict(event)
        recovery_required = _required_samples(int(rule["recovery_duration_sec"]), interval)
        trigger_required = _required_samples(int(rule["duration_sec"]), interval)
        latest = samples[0] if samples else {}
        current_value = _sample_value(latest, metric)
        if event_dict:
            if recovered >= recovery_required:
                conn.execute(
                    "UPDATE wan_alert_events SET status = 'resolved', recovered_at = ?, last_seen_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, now, event_dict["id"]),
                )
            else:
                details = _json_object(event_dict.get("details"))
                if in_maintenance:
                    details.update({"suppressed": True, "reason": "maintenance_window"})
                event_metric_value = 0 if metric == "zero_traffic" and current_value is True else current_value if not isinstance(current_value, bool) else None
                conn.execute(
                    "UPDATE wan_alert_events SET last_seen_at = ?, metric_value = COALESCE(?, metric_value), details = ?, updated_at = ? WHERE id = ?",
                    (now, event_metric_value, json.dumps(details, ensure_ascii=False), now, event_dict["id"]),
                )
                active_count += 1
        elif triggered >= trigger_required:
            if metric == "interface_down":
                title = "接口 Down"
                message = "成功采集到接口运行状态为 DOWN"
                direction = ""
                metric_value = None
            elif metric == "zero_traffic":
                title = "专线零流量"
                message = "成功采集到上下行速率均为 0，已触发告警"
                direction = "both"
                metric_value = 0
            else:
                title = f"出口带宽利用率达到 {int(trigger_value or 0)}%"
                message = "达到持续时间阈值，已生成出口链路告警"
                direction = ""
                metric_value = current_value if not isinstance(current_value, bool) else None
            if metric.startswith("util_"):
                down = _num(latest.get("download_util_pct"))
                up = _num(latest.get("upload_util_pct"))
                direction = "download" if (down or 0) >= (up or 0) else "upload"
            event_key = f"wan:{link['id']}:{metric}:{uuid.uuid4().hex}"
            details = {"duration_sec": rule["duration_sec"], "recovery_duration_sec": rule["recovery_duration_sec"]}
            if in_maintenance:
                details.update({"suppressed": True, "reason": "maintenance_window"})
            conn.execute(
                """INSERT INTO wan_alert_events
                    (id, event_key, link_id, metric, severity, status, title, message,
                     metric_value, threshold_value, direction, started_at, last_seen_at, details, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'firing', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (f"wan-event-{uuid.uuid4().hex}", event_key, link["id"], metric, rule["severity"], title,
                 message, metric_value,
                 trigger_value, direction, now, now, json.dumps(details, ensure_ascii=False), now, now),
            )
            active_count += 1
    return active_count


async def _collect_wan_device_snapshot(
    device: dict[str, Any],
    semaphore: asyncio.Semaphore,
) -> dict[str, Any]:
    """Collect one standard IF-MIB snapshot without persisting inventory."""
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    from services.vault_service import resolve_collector_credentials

    device_id = str(device.get("id") or "")
    try:
        if not is_snmp_collection_enabled(device):
            return {"status": "disabled", "error_code": "snmp_collection_disabled", "items": []}
    except Exception as exc:
        logger.warning("WAN SNMP policy lookup failed for device %s (%s)", device_id, type(exc).__name__)
        return {"status": "policy_error", "error_code": "snmp_policy_unavailable", "items": []}

    try:
        resolved = resolve_collector_credentials(device) or {}
    except Exception as exc:
        logger.warning("WAN SNMP credential resolution failed for device %s (%s)", device_id, type(exc).__name__)
        return {"status": "credentials_unavailable", "error_code": "snmp_credentials_unavailable", "items": []}

    profile = dict(resolved.get("snmp") or {})
    if not profile.get("configured"):
        return {"status": "not_configured", "error_code": "snmp_not_configured", "items": []}
    target = str(profile.get("server") or device.get("ip_address") or "").strip()
    if not target:
        return {"status": "device_ip_missing", "error_code": "device_ip_missing", "items": []}
    try:
        port = int(profile.get("port") or 161)
    except (TypeError, ValueError, OverflowError):
        return {"status": "invalid_configuration", "error_code": "snmp_port_invalid", "items": []}
    if not 1 <= port <= 65535:
        return {"status": "invalid_configuration", "error_code": "snmp_port_invalid", "items": []}

    version = str(profile.get("version") or "2c").strip().casefold()
    is_v3 = version in {"3", "v3", "snmpv3"}
    community_or_profile: str | dict[str, Any]
    if is_v3:
        community_or_profile = profile
    else:
        community_or_profile = str(profile.get("community") or "")
        if not community_or_profile:
            return {"status": "not_configured", "error_code": "snmp_community_missing", "items": []}

    from services import snmp_service

    try:
        async with semaphore:
            return await snmp_service.collect_interface_data_detailed(
                target,
                community=community_or_profile,
                port=port,
                version=version,
                cache_scope={
                    "collector": "wan_link_service",
                    "tenant_id": str(device.get("tenant_id") or "tenant-default"),
                    "device_id": device_id,
                    "collector_profile": str(
                        device.get("snmp_metric_profile_id")
                        or device.get("snmp_credential_id")
                        or profile.get("credential_type")
                        or "snmp-default"
                    ),
                },
            )
    except Exception as exc:
        logger.warning("WAN IF-MIB collection failed for device %s (%s)", device_id, type(exc).__name__)
        return {"status": "collection_failed", "error_code": "snmp_collection_failed", "items": []}


async def _collect_link(
    link: dict[str, Any],
    collected: dict[str, Any] | None = None,
    sampled_dt: datetime | None = None,
    endpoint_snapshots: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    link = dict(link)
    endpoints = [dict(endpoint) for endpoint in link.get("endpoints", []) if isinstance(endpoint, dict)]
    a_endpoint = next((endpoint for endpoint in endpoints if str(endpoint.get("side") or "").upper() == "A"), None)
    if a_endpoint:
        link.update({
            "device_id": a_endpoint.get("device_id"),
            "interface_id": a_endpoint.get("interface_id"),
            "if_index": a_endpoint.get("if_index"),
            "interface_name": a_endpoint.get("endpoint_name") or link.get("interface_name"),
            "direction_mode": a_endpoint.get("counter_orientation") or "normal",
            "measurement_scope": a_endpoint.get("measurement_scope") or "shared_interface",
            "measurement_scope_version": a_endpoint.get("measurement_binding_version") or a_endpoint.get("binding_version"),
        })
    started = time.monotonic()
    sampled_dt = (sampled_dt or _now()).replace(second=0, microsecond=0)
    sampled_at = _iso(sampled_dt)
    conn = get_db_connection()
    try:
        _ensure_alert_rules(conn, link, sampled_at)
        previous_row = conn.execute(f"SELECT * FROM {_sample_table()} WHERE link_id = ? ORDER BY sampled_at DESC LIMIT 1", (link["id"],)).fetchone()
        previous = _row_dict(previous_row)
        item: dict[str, Any] | None = None
        collection_status = "success"
        scope = _measurement_scope(link)
        quality_flags: dict[str, Any] = {"measurement_scope": scope}
        if scope == "shared_interface":
            quality_flags["measurement_scope_shared_interface"] = True
        if link.get("measurement_scope_version") not in (None, ""):
            quality_flags["measurement_scope_version"] = link.get("measurement_scope_version")
        snapshot_map = endpoint_snapshots or {}
        if a_endpoint and snapshot_map:
            detail = snapshot_map.get(str(a_endpoint.get("device_id") or ""))
        else:
            detail = collected
        detail = detail or {
            "status": "unsupported",
            "error_code": "librenms_interface_rule_unsupported",
            "error_message": "No interface snapshot was available for this managed endpoint.",
            "items": [],
        }
        collection_status = str(detail.get("status") or "unsupported")
        items = detail.get("items") or []
        binding_valid = a_endpoint is None or bool(a_endpoint.get("binding_valid", True))
        item = _match_interface(link, items) if binding_valid else None
        if not binding_valid:
            collection_status = "binding_mismatch"
            quality_flags["reason"] = "Configured endpoint no longer matches the current CMDB interface identity and ifIndex"
        if collection_status == "success" and not item:
            collection_status = "interface_not_found"
            quality_flags["reason"] = "Configured stable interface binding was not returned by the IF-MIB snapshot"
        if detail.get("error_code"):
            quality_flags["error_code"] = detail.get("error_code")
        if detail.get("error_message"):
            quality_flags["error_message"] = detail.get("error_message")

        current: dict[str, Any] = {
            "in_octets": item.get("in_octets") if item else None,
            "out_octets": item.get("out_octets") if item else None,
            "speed_mbps": item.get("speed_mbps") if item else None,
            "in_errors": item.get("in_errors") if item else None,
            "out_errors": item.get("out_errors") if item else None,
            "in_discards": item.get("in_discards") if item else None,
            "out_discards": item.get("out_discards") if item else None,
            "in_octets_hc": item.get("in_octets_hc") if item else None,
            "out_octets_hc": item.get("out_octets_hc") if item else None,
            "in_octets_32": item.get("in_octets_32") if item else None,
            "out_octets_32": item.get("out_octets_32") if item else None,
            "counter_width": item.get("counter_width") if item else None,
            "counter_discontinuity_time": item.get("counter_discontinuity_time") if item else None,
            "counter_source": item.get("counter_source") if item else "unknown",
            "counter_quality": item.get("counter_quality") if item else "unknown",
            "admin_status": item.get("admin_status") if item else "unknown",
            "oper_status": item.get("status") if item else "unknown",
            "device_uptime_cs": item.get("device_uptime_cs") if item else None,
        }
        counter_discontinuity_time = parse_counter_value(current.get("counter_discontinuity_time"), 32)
        if counter_discontinuity_time is not None:
            quality_flags["counter_discontinuity_time"] = counter_discontinuity_time
        elif current.get("counter_discontinuity_time") is not None:
            quality_flags["counter_discontinuity_quality"] = "invalid"
        else:
            quality_flags["counter_discontinuity_quality"] = "unknown"
        status = _interface_status(item or {})
        derived: dict[str, Any] = {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}
        if collection_status == "success":
            derived, rate_flags = _calculate_rates(link, current, previous, sampled_dt)
            quality_flags.update(rate_flags)
        else:
            status = "unknown"
            current["admin_status"] = "unknown"
            current["oper_status"] = "unknown"

        error_deltas: dict[str, Any] = {}
        error_rates: dict[str, Any] = {}
        current_counter_width = _counter_width(current.get("counter_width"))
        error_rate_interval: float | None = None
        if previous:
            try:
                previous_sampled = datetime.fromisoformat(str(previous.get("sampled_at")).replace("Z", "+00:00"))
                if previous_sampled.tzinfo is None:
                    previous_sampled = previous_sampled.replace(tzinfo=timezone.utc)
                interval_seconds = (sampled_dt - previous_sampled).total_seconds()
                if interval_seconds > 0:
                    error_rate_interval = interval_seconds
            except (TypeError, ValueError):
                error_rate_interval = None
        delta_names = {
            "in_errors": "in_error_delta",
            "out_errors": "out_error_delta",
            "in_discards": "in_discard_delta",
            "out_discards": "out_discard_delta",
        }
        rate_names = {
            "in_errors": "in_error_rate",
            "out_errors": "out_error_rate",
            "in_discards": "in_discard_rate",
            "out_discards": "out_discard_rate",
        }
        for key, delta_name in delta_names.items():
            now_counter = parse_counter_value(current.get(key), 32)
            old_counter = parse_counter_value(previous.get(key), 32) if previous else None
            if now_counter is not None and old_counter is not None and now_counter >= old_counter:
                error_deltas[delta_name] = int(now_counter - old_counter)
            else:
                error_deltas[delta_name] = None
                if now_counter is not None and old_counter is not None and now_counter < old_counter:
                    quality_flags[f"{key}_counter_reset"] = True
            delta_value = error_deltas[delta_name]
            error_rates[rate_names[key]] = round(delta_value / error_rate_interval, 6) if delta_value is not None and error_rate_interval else None

        values = (
            f"""INSERT INTO wan_link_samples_1m
                (id, link_id, sampled_at, in_octets, out_octets, in_errors, out_errors, in_discards, out_discards,
                 download_bps, upload_bps,
                 download_util_pct, upload_util_pct, in_error_delta, out_error_delta,
                 in_discard_delta, out_discard_delta, in_error_rate, out_error_rate,
                 in_discard_rate, out_discard_rate, admin_status, oper_status,
                 collection_status, quality_flags, collection_latency_ms, created_at,
                 in_octets_hc, out_octets_hc, in_octets_32, out_octets_32, counter_width,
                 counter_source, counter_quality)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(link_id, sampled_at) DO UPDATE SET
                 in_octets = excluded.in_octets, out_octets = excluded.out_octets,
                 in_errors = excluded.in_errors, out_errors = excluded.out_errors,
                 in_discards = excluded.in_discards, out_discards = excluded.out_discards,
                 download_bps = excluded.download_bps, upload_bps = excluded.upload_bps,
                 download_util_pct = excluded.download_util_pct, upload_util_pct = excluded.upload_util_pct,
                 in_error_delta = excluded.in_error_delta, out_error_delta = excluded.out_error_delta,
                 in_discard_delta = excluded.in_discard_delta, out_discard_delta = excluded.out_discard_delta,
                 in_error_rate = excluded.in_error_rate, out_error_rate = excluded.out_error_rate,
                 in_discard_rate = excluded.in_discard_rate, out_discard_rate = excluded.out_discard_rate,
                 admin_status = excluded.admin_status, oper_status = excluded.oper_status,
                 collection_status = excluded.collection_status, quality_flags = excluded.quality_flags,
                 collection_latency_ms = excluded.collection_latency_ms,
                 in_octets_hc = excluded.in_octets_hc, out_octets_hc = excluded.out_octets_hc,
                 in_octets_32 = excluded.in_octets_32, out_octets_32 = excluded.out_octets_32,
                 counter_width = excluded.counter_width, counter_source = excluded.counter_source,
                 counter_quality = excluded.counter_quality""",
             (f"wan-sample-{uuid.uuid4().hex}", link["id"], sampled_at,
              parse_counter_value(current.get("in_octets"), current_counter_width) if current_counter_width else None,
              parse_counter_value(current.get("out_octets"), current_counter_width) if current_counter_width else None,
              parse_counter_value(current.get("in_errors"), 32), parse_counter_value(current.get("out_errors"), 32),
              parse_counter_value(current.get("in_discards"), 32), parse_counter_value(current.get("out_discards"), 32),
              derived["download_bps"], derived["upload_bps"], derived["download_util_pct"], derived["upload_util_pct"],
              error_deltas["in_error_delta"], error_deltas["out_error_delta"], error_deltas["in_discard_delta"], error_deltas["out_discard_delta"],
              error_rates["in_error_rate"], error_rates["out_error_rate"], error_rates["in_discard_rate"], error_rates["out_discard_rate"],
              current.get("admin_status") or "unknown", current.get("oper_status") or "unknown", collection_status, json.dumps(quality_flags), int((time.monotonic() - started) * 1000), sampled_at,
             parse_counter_value(current.get("in_octets_hc"), 64), parse_counter_value(current.get("out_octets_hc"), 64),
             parse_counter_value(current.get("in_octets_32"), 32), parse_counter_value(current.get("out_octets_32"), 32),
             current.get("counter_width"), current.get("counter_source"), current.get("counter_quality")),
        )
        values = (values[0].replace("INSERT INTO wan_link_samples_1m", f"INSERT INTO {_sample_table()}"), values[1])
        conn.execute(*values)

        endpoint_samples: list[dict[str, Any]] = []
        for endpoint in endpoints:
            if str(endpoint.get("endpoint_type") or "managed").lower() != "managed":
                continue
            side = str(endpoint.get("side") or "").upper()
            endpoint_detail = snapshot_map.get(str(endpoint.get("device_id") or ""))
            if side == "A" and endpoint_detail is None and not endpoint_snapshots:
                endpoint_detail = collected
            endpoint_samples.append(_persist_wan_endpoint_sample(
                conn,
                link=link,
                endpoint=endpoint,
                detail=endpoint_detail or {"status": "unsupported", "items": []},
                sampled_dt=sampled_dt,
                collection_latency_ms=int((time.monotonic() - started) * 1000),
                previous_compat=previous,
            ))
        a_sample = next((sample for sample in endpoint_samples if sample.get("side") == "A"), None)
        z_sample = next((sample for sample in endpoint_samples if sample.get("side") == "Z"), None)
        freshness_seconds = max(180, int(_num(link.get("collection_interval_sec")) or 60) * 3)
        sample_age = (_now() - sampled_dt).total_seconds()
        if 0 <= sample_age <= freshness_seconds:
            health, transport_status, health_reason = _derive_interface_link_state(endpoints, endpoint_samples)
        else:
            health, transport_status, health_reason = "unknown", "unknown", "interface_status_stale"
        successful_endpoints = sum(
            1 for sample in endpoint_samples
            if str(sample.get("collection_status") or "").lower() == "success"
        )
        if endpoints and successful_endpoints == len(endpoints):
            link_collection_status = "success"
        elif successful_endpoints:
            link_collection_status = "partial"
        else:
            link_collection_status = str((endpoint_samples[0] if endpoint_samples else {}).get("collection_status") or "failed")

        active_alerts = _evaluate_alerts(conn, link, sampled_at)
        previous_current_row = conn.execute(
            "SELECT consecutive_down_count FROM wan_link_current_status WHERE link_id = ?",
            (link["id"],),
        ).fetchone()
        previous_down_count = int((dict(previous_current_row).get("consecutive_down_count") or 0) if previous_current_row else 0)
        z_admin_status = str((z_sample or {}).get("admin_status") or "unknown")
        z_oper_status = str((z_sample or {}).get("oper_status") or "unknown")
        conn.execute(
            """INSERT INTO wan_link_current_status
                (link_id, sampled_at, download_bps, upload_bps, download_util_pct, upload_util_pct,
                 admin_status, oper_status, collection_status, health_status, active_alert_count,
                 last_success_at, consecutive_down_count, z_admin_status, z_oper_status,
                 transport_status, application_status, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?)
               ON CONFLICT(link_id) DO UPDATE SET
                 sampled_at = excluded.sampled_at,
                 download_bps = COALESCE(excluded.download_bps, wan_link_current_status.download_bps),
                 upload_bps = COALESCE(excluded.upload_bps, wan_link_current_status.upload_bps),
                 download_util_pct = CASE WHEN ? = 'shared_interface' THEN NULL ELSE COALESCE(excluded.download_util_pct, wan_link_current_status.download_util_pct) END,
                 upload_util_pct = CASE WHEN ? = 'shared_interface' THEN NULL ELSE COALESCE(excluded.upload_util_pct, wan_link_current_status.upload_util_pct) END,
                 admin_status = excluded.admin_status, oper_status = excluded.oper_status,
                 collection_status = excluded.collection_status, health_status = excluded.health_status,
                 z_admin_status = excluded.z_admin_status, z_oper_status = excluded.z_oper_status,
                 transport_status = excluded.transport_status,
                 active_alert_count = excluded.active_alert_count,
                 last_success_at = COALESCE(excluded.last_success_at, wan_link_current_status.last_success_at),
                 consecutive_down_count = excluded.consecutive_down_count, updated_at = excluded.updated_at
               WHERE wan_link_current_status.sampled_at IS NULL
                  OR wan_link_current_status.sampled_at <= excluded.sampled_at""",
            (link["id"], sampled_at, derived["download_bps"], derived["upload_bps"], derived["download_util_pct"], derived["upload_util_pct"],
             current.get("admin_status") or "unknown", status, link_collection_status, health, active_alerts, sampled_at if link_collection_status == "success" else None,
             previous_down_count + 1 if transport_status == "down" else 0, z_admin_status, z_oper_status, transport_status, sampled_at, scope, scope),
        )
        current_health_row = conn.execute(
            "SELECT health_status, transport_status, application_status FROM wan_link_current_status WHERE link_id = ?",
            (link["id"],),
        ).fetchone()
        current_health = dict(current_health_row or {})
        conn.commit()
        return {
            "link_id": link["id"],
            "collection_status": link_collection_status,
            "health_status": current_health.get("health_status") or health,
            "transport_status": current_health.get("transport_status") or transport_status,
            "application_status": current_health.get("application_status") or "unknown",
            "health_status_reason": health_reason or None,
            "endpoint_samples": endpoint_samples,
            "traffic_comparison": _compare_endpoint_traffic(endpoint_samples),
        }
    except Exception as exc:
        conn.rollback()
        logger.exception("WAN link collection transaction failed for link %s", link.get("id"))
        # Collection results may be returned to an operator or written to an
        # audit record.  Keep database/credential internals out of that
        # boundary and expose only a stable, actionable error code.
        return {"link_id": link["id"], "collection_status": "failed", "error_code": "collection_failed", "error_message": "WAN collection failed"}
    finally:
        conn.close()


def _endpoint_sample_counter_width(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        width = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return width if width in (32, 64) else None


def _persist_wan_endpoint_sample(
    conn,
    *,
    link: dict[str, Any],
    endpoint: dict[str, Any],
    detail: dict[str, Any],
    sampled_dt: datetime,
    collection_latency_ms: int,
    previous_compat: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from services.snmp_counter_service import parse_counter_value as parse_endpoint_counter_value

    side = str(endpoint.get("side") or "").upper()
    endpoint_type = str(endpoint.get("endpoint_type") or "managed").lower()
    endpoint_id = str(endpoint.get("id") or f"wan-endpoint-legacy-{side.lower()}-{link['id']}")
    binding_version = int(_num(endpoint.get("binding_version")) or 1)
    measurement_binding_version = int(
        _num(endpoint.get("measurement_binding_version"))
        or _num(endpoint.get("binding_version"))
        or 1
    )
    measurement_scope = str(endpoint.get("measurement_scope") or "shared_interface")
    orientation = str(endpoint.get("counter_orientation") or "normal")
    collection_status = str(detail.get("status") or "unsupported")
    quality_flags: dict[str, Any] = {
        "side": side,
        "endpoint_type": endpoint_type,
        "binding_version": binding_version,
        "measurement_binding_version": measurement_binding_version,
        # The compatibility A sample and rate calculator still use this key.
        "measurement_scope_version": measurement_binding_version,
        "measurement_scope": measurement_scope,
        "counter_orientation": orientation,
        "scheduled_at": _iso(sampled_dt),
    }
    started_at = _sample_time(detail.get("collection_started_at"))
    finished_at = _sample_time(detail.get("collection_finished_at"))
    observed_at = None
    if started_at and finished_at and started_at <= finished_at:
        observed_at = started_at + (finished_at - started_at) / 2
        quality_flags.update(
            collection_started_at=_iso(started_at),
            collection_finished_at=_iso(finished_at),
            observed_at=_iso(observed_at),
        )
    if measurement_scope == "shared_interface":
        quality_flags["measurement_scope_shared_interface"] = True

    item: dict[str, Any] | None = None
    if endpoint_type != "managed":
        collection_status = "unsupported"
        quality_flags["error_code"] = "unmanaged_endpoint"
    elif not endpoint.get("binding_valid", False):
        collection_status = "binding_mismatch"
        quality_flags["error_code"] = "endpoint_binding_mismatch"
    elif collection_status == "success":
        item = _match_interface(endpoint, detail.get("items") or [])
        if item is None:
            collection_status = "interface_not_found"
            quality_flags["error_code"] = "configured_interface_not_in_snapshot"
    if detail.get("error_code") and "error_code" not in quality_flags:
        quality_flags["error_code"] = detail.get("error_code")
    for key in ("incomplete_oids", "required_incomplete_oids", "truncated_oids"):
        if detail.get(key):
            quality_flags[key] = list(detail[key])

    current: dict[str, Any] = {
        "in_octets": item.get("in_octets") if item else None,
        "out_octets": item.get("out_octets") if item else None,
        "speed_mbps": item.get("speed_mbps") if item else None,
        "in_errors": item.get("in_errors") if item else None,
        "out_errors": item.get("out_errors") if item else None,
        "in_discards": item.get("in_discards") if item else None,
        "out_discards": item.get("out_discards") if item else None,
        "in_octets_hc": item.get("in_octets_hc") if item else None,
        "out_octets_hc": item.get("out_octets_hc") if item else None,
        "in_octets_32": item.get("in_octets_32") if item else None,
        "out_octets_32": item.get("out_octets_32") if item else None,
        "counter_width": item.get("counter_width") if item else None,
        "counter_source": item.get("counter_source") if item else "unknown",
        "counter_quality": item.get("counter_quality") if item else "unknown",
        "counter_discontinuity_time": item.get("counter_discontinuity_time") if item else None,
        "device_uptime_cs": item.get("device_uptime_cs") if item else None,
    }
    discontinuity_time = parse_endpoint_counter_value(current["counter_discontinuity_time"], 32)
    if discontinuity_time is not None:
        quality_flags["counter_discontinuity_time"] = discontinuity_time
    else:
        quality_flags["counter_discontinuity_quality"] = str(
            (item.get("counter_discontinuity_quality") if item else None) or "not_collected"
        )

    admin_status = str(item.get("admin_status") or "unknown") if item and collection_status == "success" else "unknown"
    oper_status = _interface_status(item) if item and collection_status == "success" else "unknown"
    endpoint_link = {
        **link,
        "device_id": endpoint.get("device_id"),
        "interface_id": endpoint.get("interface_id"),
        "if_index": endpoint.get("if_index"),
        "direction_mode": orientation,
        "measurement_scope": measurement_scope,
        "measurement_scope_version": measurement_binding_version,
    }
    previous = None
    if endpoint_type == "managed" and endpoint_id:
        previous = _row_dict(conn.execute(
            """SELECT * FROM wan_endpoint_samples
                 WHERE tenant_id = ? AND link_id = ? AND side = ? AND endpoint_id = ?
                   AND measurement_binding_version = ?
                 ORDER BY sampled_at DESC LIMIT 1""",
            (
                str(endpoint.get("tenant_id") or link.get("tenant_id") or "tenant-default"),
                link["id"], side, endpoint_id, measurement_binding_version,
            ),
        ).fetchone())
    if previous is None and side == "A" and previous_compat:
        previous = previous_compat

    derived: dict[str, Any] = {
        "download_bps": None, "upload_bps": None,
        "download_util_pct": None, "upload_util_pct": None,
    }
    if collection_status == "success" and item:
        previous_observed_at = _sample_time(_json_object((previous or {}).get("quality_flags")).get("observed_at"))
        if previous and previous_observed_at and observed_at:
            derived, rate_flags = _calculate_rates(
                endpoint_link, current, {**previous, "sampled_at": previous_observed_at}, observed_at,
            )
            if derived["download_bps"] is not None or derived["upload_bps"] is not None:
                quality_flags["rate_window_started_at"] = _iso(previous_observed_at)
        else:
            derived, rate_flags = _calculate_rates(endpoint_link, current, previous, sampled_dt)
        quality_flags.update(rate_flags)
    values = {
        "id": f"wan-endpoint-sample-{uuid.uuid4().hex}",
        "tenant_id": str(endpoint.get("tenant_id") or link.get("tenant_id") or "tenant-default"),
        "link_id": str(link["id"]),
        "side": side,
        "endpoint_id": endpoint_id,
        "binding_version": binding_version,
        "measurement_binding_version": measurement_binding_version,
        "device_id": endpoint.get("device_id"),
        "interface_id": endpoint.get("interface_id"),
        "if_index": int(_num(endpoint.get("if_index")) or 0) or None,
        "counter_orientation": orientation,
        "measurement_scope": measurement_scope,
        "sampled_at": _iso(sampled_dt),
        "in_octets": parse_endpoint_counter_value(current.get("in_octets"), _endpoint_sample_counter_width(current.get("counter_width"))) if _endpoint_sample_counter_width(current.get("counter_width")) else None,
        "out_octets": parse_endpoint_counter_value(current.get("out_octets"), _endpoint_sample_counter_width(current.get("counter_width"))) if _endpoint_sample_counter_width(current.get("counter_width")) else None,
        "in_octets_hc": parse_endpoint_counter_value(current.get("in_octets_hc"), 64),
        "out_octets_hc": parse_endpoint_counter_value(current.get("out_octets_hc"), 64),
        "in_octets_32": parse_endpoint_counter_value(current.get("in_octets_32"), 32),
        "out_octets_32": parse_endpoint_counter_value(current.get("out_octets_32"), 32),
        "counter_width": _endpoint_sample_counter_width(current.get("counter_width")),
        "counter_source": current.get("counter_source") or "unknown",
        "counter_quality": current.get("counter_quality") or "unknown",
        "counter_discontinuity_time": discontinuity_time,
        "device_uptime_cs": int(_num(current.get("device_uptime_cs")) or 0) or None,
        "speed_mbps": _num(current.get("speed_mbps")),
        "in_errors": parse_endpoint_counter_value(current.get("in_errors"), 32),
        "out_errors": parse_endpoint_counter_value(current.get("out_errors"), 32),
        "in_discards": parse_endpoint_counter_value(current.get("in_discards"), 32),
        "out_discards": parse_endpoint_counter_value(current.get("out_discards"), 32),
        "download_bps": derived["download_bps"],
        "upload_bps": derived["upload_bps"],
        "download_util_pct": derived["download_util_pct"],
        "upload_util_pct": derived["upload_util_pct"],
        "admin_status": admin_status,
        "oper_status": oper_status,
        "collection_status": collection_status,
        "quality_flags": json.dumps(quality_flags, ensure_ascii=False),
        "collection_latency_ms": (
            round((finished_at - started_at).total_seconds() * 1000)
            if observed_at else max(0, int(collection_latency_ms))
        ),
        "created_at": _iso(),
    }
    columns = list(values)
    placeholders = ", ".join("?::jsonb" if column == "quality_flags" else "?" for column in columns)
    updates = ", ".join(
        f"{column} = excluded.{column}"
        for column in columns
        if column not in {"id", "tenant_id", "link_id", "side", "endpoint_id", "measurement_binding_version", "sampled_at", "created_at"}
    )
    conn.execute(
        f"""INSERT INTO wan_endpoint_samples ({', '.join(columns)}) VALUES ({placeholders})
             ON CONFLICT (tenant_id, link_id, side, endpoint_id, measurement_binding_version, sampled_at)
             DO UPDATE SET {updates}""",
        tuple(values[column] for column in columns),
    )
    return {
        "side": side,
        "endpoint_id": endpoint_id,
        "admin_status": admin_status,
        "oper_status": oper_status,
        "collection_status": collection_status,
        "download_bps": derived["download_bps"],
        "upload_bps": derived["upload_bps"],
        "download_util_pct": derived["download_util_pct"],
        "upload_util_pct": derived["upload_util_pct"],
        "sampled_at": _iso(sampled_dt),
        "quality_flags": quality_flags,
    }


def list_wan_link_options(
    *,
    site_id: str = "",
    device_id: str = "",
    tenant_id: str = "",
    site_ids: tuple[str, ...] | None = None,
    mode: str = "legacy",
    page: int = 1,
    page_size: int = 50,
    keyword: str = "",
    service_type: str = "unknown",
    recommended_only: bool = False,
    device_scopes: tuple[RackScope, ...] | None = None,
) -> dict[str, Any]:
    """Return server-scoped site, device, or single-device interface options.

    ``legacy`` retains the historical all-in-one payload for old callers.
    New callers should use the segmented modes so a device search never loads
    interfaces for every visible device.
    """
    normalized_mode = str(mode or "legacy").strip().lower()
    if normalized_mode not in {"legacy", "sites", "devices", "interfaces"}:
        raise ValueError("mode must be legacy, sites, devices or interfaces")
    try:
        page = int(page)
        page_size = int(page_size)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("page and page_size must be integers") from exc
    if page < 1 or page_size < 1 or page_size > 100:
        raise ValueError("page must be positive and page_size must be between 1 and 100")
    if normalized_mode == "interfaces" and not str(device_id or "").strip():
        raise ValueError("device_id is required for interfaces mode")

    normalized_tenant = str(tenant_id or "").strip()
    scopes = tuple(device_scopes) if device_scopes is not None else None
    if scopes is not None and not scopes:
        return _empty_wan_options(normalized_mode, page, page_size)
    if scopes is not None:
        if any(not isinstance(scope, RackScope) for scope in scopes):
            raise ValueError("device_scopes must contain server-derived RackScope values")
        scoped_tenants = {str(scope.tenant_id).strip() for scope in scopes if scope.tenant_id}
        if len(scoped_tenants) > 1 or (normalized_tenant and scoped_tenants and normalized_tenant not in scoped_tenants):
            return _empty_wan_options(normalized_mode, page, page_size)
        if not normalized_tenant and scoped_tenants:
            normalized_tenant = next(iter(scoped_tenants))

    normalized_site_ids = None
    if site_ids is not None:
        normalized_site_ids = tuple(sorted({str(value).strip() for value in site_ids if str(value).strip()}))
        if not normalized_site_ids:
            return _empty_wan_options(normalized_mode, page, page_size)
    if normalized_mode == "sites":
        device_id = ""

    device_clauses: list[str] = []
    device_params: list[Any] = []
    if normalized_tenant:
        device_clauses.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?")
        device_params.append(normalized_tenant)
    if scopes is not None:
        for scope in scopes:
            predicate, params = device_scope_predicate(scope, device_alias="d")
            if predicate:
                device_clauses.append(predicate)
                device_params.extend(params)
    if normalized_site_ids is not None:
        placeholders = ",".join("?" for _ in normalized_site_ids)
        device_clauses.append(
            f"COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) IN ({placeholders})"
        )
        device_params.extend(normalized_site_ids)
    if site_id:
        device_clauses.append("COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) = ?")
        device_params.append(str(site_id).strip())
    if device_id:
        device_clauses.append("d.id = ?")
        device_params.append(str(device_id).strip())

    search = str(keyword or "").strip()
    if search and normalized_mode != "interfaces":
        # Use ! as the LIKE escape so % and _ in operator input stay literal.
        escaped_search = search.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        search_pattern = f"%{escaped_search.lower()}%"
        device_clauses.append(
            "(LOWER(COALESCE(d.hostname, '')) LIKE ? ESCAPE '!' "
            "OR LOWER(COALESCE(d.ip_address, '')) LIKE ? ESCAPE '!')"
        )
        device_params.extend((search_pattern, search_pattern))

    where_sql = f"WHERE {' AND '.join(device_clauses)}" if device_clauses else ""
    tenant_join = (
        "COALESCE(NULLIF(s.tenant_id, ''), 'tenant-default') = "
        "COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default')"
    )
    site_join = (
        "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
        f"AND {tenant_join}"
    )
    has_interface_sql = (
        "EXISTS (SELECT 1 FROM interfaces wi WHERE wi.device_id = d.id "
        "AND wi.if_index IS NOT NULL AND wi.if_index > 0)"
    )
    existing_binding_sql = (
        "EXISTS (SELECT 1 FROM wan_link_endpoints e WHERE e.device_id = d.id "
        "AND COALESCE(NULLIF(e.tenant_id, ''), 'tenant-default') = "
        "COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default'))"
    )
    category_recommendations = _WAN_DEVICE_CATEGORIES
    generic_roles = _WAN_RECOMMENDED_ROLES
    type_roles = {
        "dia": ("internet_edge", "wan_edge", "edge", "gateway"),
        "broadband": ("internet_edge", "wan_edge", "edge", "gateway"),
        "mpls_l3vpn": ("ce", "pe", "cpe", "wan_edge"),
        "mpls_l2vpn": ("ce", "pe", "cpe", "wan_edge"),
        "ethernet_private": ("ce", "pe", "wan_edge", "dc_edge"),
        "cloud_private": ("cloud_gateway", "wan_edge", "dc_edge"),
    }
    relevant_roles = type_roles.get(str(service_type or "unknown").strip().lower(), ())

    def placeholders(values: tuple[str, ...]) -> str:
        return ",".join("?" for _ in values) or "NULL"

    if recommended_only:
        recommended_clause = (
            f"({existing_binding_sql} OR LOWER(COALESCE(d.role, '')) IN ({placeholders(generic_roles)}) "
            f"OR LOWER(COALESCE(d.device_category, '')) IN ({placeholders(category_recommendations)}))"
        )
        device_clauses.append(recommended_clause)
        device_params.extend((*generic_roles, *category_recommendations))
        where_sql = f"WHERE {' AND '.join(device_clauses)}"

    rank_cases: list[str] = [f"WHEN {existing_binding_sql} THEN 0"]
    rank_params: list[str] = []
    if relevant_roles:
        rank_cases.append(f"WHEN LOWER(COALESCE(d.role, '')) IN ({placeholders(relevant_roles)}) THEN 1")
        rank_params.extend(relevant_roles)
    rank_cases.append(
        f"WHEN LOWER(COALESCE(d.role, '')) IN ({placeholders(generic_roles)}) "
        f"OR LOWER(COALESCE(d.device_category, '')) IN ({placeholders(category_recommendations)}) THEN 2"
    )
    rank_params.extend((*generic_roles, *category_recommendations))
    rank_sql = "CASE " + " ".join(rank_cases) + " ELSE 3 END"
    device_select = f"""SELECT d.id, d.hostname, d.ip_address, d.platform,
                       d.role, d.device_category,
                       COALESCE(NULLIF(d.site_id, ''), s.id) AS site_id,
                       COALESCE(s.site_name, NULLIF(d.site, '')) AS site_name,
                       {has_interface_sql} AS has_monitorable_interfaces,
                       {existing_binding_sql} AS has_wan_binding,
                       {rank_sql} AS recommendation_rank
                  FROM devices d {site_join}
                 {where_sql}"""
    order_sql = (
        "ORDER BY recommendation_rank, d.hostname, d.id"
        if normalized_mode == "devices"
        else "ORDER BY d.hostname, d.ip_address, d.id"
    )
    site_where_sql = (
        f"{where_sql} AND s.id IS NOT NULL" if where_sql else "WHERE s.id IS NOT NULL"
    )
    site_query = f"""SELECT DISTINCT s.id, s.site_name, s.site_code, s.timezone
                       FROM devices d {site_join}
                     {site_where_sql}
                   ORDER BY s.site_name, s.id"""

    conn = get_db_connection()
    try:
        if normalized_mode == "sites":
            sites = [dict(row) for row in conn.execute(
                site_query,
                tuple(device_params),
            ).fetchall()]
            return {"devices": [], "interfaces": [], "sites": sites, "total": len(sites), "mode": "sites"}

        device_params_with_rank = [*rank_params, *device_params]
        if normalized_mode == "devices":
            total = int(conn.execute(
                f"SELECT COUNT(*) FROM devices d {site_join} {where_sql}",
                tuple(device_params),
            ).fetchone()[0])
            offset = (page - 1) * page_size
            devices = [dict(row) for row in conn.execute(
                f"{device_select} {order_sql} LIMIT ? OFFSET ?",
                tuple([*device_params_with_rank, page_size, offset]),
            ).fetchall()]
            for device in devices:
                device["has_monitorable_interfaces"] = bool(device.get("has_monitorable_interfaces"))
                device["has_wan_binding"] = bool(device.get("has_wan_binding"))
                role = str(device.get("role") or "").strip().lower()
                category = str(device.get("device_category") or "").strip().lower()
                if device["has_wan_binding"]:
                    device["recommendation_reason"] = "already_bound"
                elif role in relevant_roles:
                    device["recommendation_reason"] = "service_role"
                elif role in generic_roles or category in category_recommendations:
                    device["recommendation_reason"] = "recommended_role_or_category"
                else:
                    device["recommendation_reason"] = "authorized_manual_selection"
                device["recommended"] = int(device.get("recommendation_rank") or 0) < 3
            return {
                "sites": [], "devices": devices, "interfaces": [], "mode": "devices",
                "page": page, "page_size": page_size, "total": total,
                "has_more": page * page_size < total,
            }

        devices = [dict(row) for row in conn.execute(
            f"{device_select} {order_sql}", tuple(device_params_with_rank),
        ).fetchall()]
        if normalized_mode == "interfaces" and not devices:
            raise ValueError("device is outside the authorized scope or does not exist")
        allowed_device_ids = [str(device.get("id")) for device in devices if device.get("id")]
        interface_rows: list[dict[str, Any]] = []
        interface_total = 0
        if allowed_device_ids:
            interface_clauses = [
                "device_id IN (" + ",".join("?" for _ in allowed_device_ids) + ")",
                "if_index IS NOT NULL AND if_index > 0",
            ]
            interface_params: list[Any] = list(allowed_device_ids)
            if search:
                escaped_search = search.replace("!", "!!").replace("%", "!%").replace("_", "!_")
                search_pattern = f"%{escaped_search.lower()}%"
                interface_clauses.append(
                    "(LOWER(COALESCE(interface_name, '')) LIKE ? ESCAPE '!' "
                    "OR LOWER(COALESCE(description, '')) LIKE ? ESCAPE '!')"
                )
                interface_params.extend((search_pattern, search_pattern))
            interface_where = " WHERE " + " AND ".join(interface_clauses)
            raw_interfaces = [dict(row) for row in conn.execute(
                "SELECT id, device_id, interface_name, if_index, description, speed, oper_status "
                f"FROM interfaces{interface_where} ORDER BY device_id, interface_name, id",
                tuple(interface_params),
            ).fetchall()]
            deduplicated = _deduplicate_interface_options(raw_interfaces)
            interface_total = len(deduplicated)
            if normalized_mode == "interfaces":
                start = (page - 1) * page_size
                interface_rows = deduplicated[start:start + page_size]
                _add_interface_vrf_options(conn, interface_rows)
            else:
                interface_rows = deduplicated
        interfaces = interface_rows

        sites = [dict(row) for row in conn.execute(
            site_query,
            tuple(device_params),
        ).fetchall()]
        result = {"devices": devices, "interfaces": interfaces, "sites": sites}
        if normalized_mode == "interfaces":
            result.update({
                "mode": "interfaces", "device": devices[0], "page": page,
                "page_size": page_size, "total": interface_total,
                "has_more": page * page_size < interface_total,
            })
        return result
    finally:
        conn.close()


def _add_interface_vrf_options(conn, interfaces: list[dict[str, Any]]) -> None:
    """Publish a local VRF only when the current interface evidence agrees."""
    from core.interface_utils import normalize_interface_name
    from services.ipam_service import _current_cmdb_interface_ip_observations

    device_ids = sorted({str(row["device_id"]) for row in interfaces})
    if not device_ids:
        return

    def interface_key(row):
        return (str(row["device_id"]), normalize_interface_name(row["interface_name"]).strip().casefold())

    contexts = {}
    for row in _current_cmdb_interface_ip_observations(conn, device_ids=device_ids):
        local_vrf = str(row.get("local_context_key") or "").strip()
        vrf_id = row.get("mapped_vrf_id")
        context = (vrf_id, local_vrf) if vrf_id and local_vrf and row.get("context_type") == "vrf" else None
        contexts.setdefault(interface_key(row), set()).add(context)
    for row in interfaces:
        matches = contexts.get(interface_key(row), set())
        if len(matches) == 1:
            context = next(iter(matches))
            if context is not None:
                row["vrf_id"], row["vrf_name"] = context


def _empty_wan_options(mode: str, page: int, page_size: int) -> dict[str, Any]:
    result: dict[str, Any] = {"devices": [], "interfaces": [], "sites": []}
    if mode != "legacy":
        result.update({"mode": mode, "total": 0, "page": page, "page_size": page_size, "has_more": False})
        if mode == "interfaces":
            result["device"] = None
    return result


def list_wan_links(*, page: int = 1, page_size: int = 20, site_id: str = "", provider: str = "", health_status: str = "", link_role: str = "", group_id: str = "", keyword: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        page = max(1, int(page))
        page_size = max(1, min(100, int(page_size)))
        if site_ids is not None and len(site_ids) == 0:
            return {"items": [], "total": 0, "summary": {"total_links": 0, "healthy_links": 0, "active_alerts": 0, "download_bps": 0, "upload_bps": 0, "max_util_pct": None}, "page": page, "page_size": page_size, "pages": 1}
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized_sites = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized_sites:
                return {"items": [], "total": 0, "summary": {"total_links": 0, "healthy_links": 0, "active_alerts": 0, "download_bps": 0, "upload_bps": 0, "max_util_pct": None}, "page": page, "page_size": page_size, "pages": 1}
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized_sites) + ")")
            params.extend(normalized_sites)
        if site_id:
            clauses.append("l.site_id = ?")
            params.append(site_id)
        if provider:
            clauses.append("l.provider = ?")
            params.append(provider)
        if keyword:
            clauses.append("(LOWER(l.link_name) LIKE LOWER(?) OR LOWER(l.interface_name) LIKE LOWER(?) OR LOWER(l.site_name) LIKE LOWER(?))")
            token = f"%{keyword}%"
            params.extend([token, token, token])
        if health_status:
            clauses.append("COALESCE(c.health_status, 'unknown') = ?")
            params.append(health_status)
        if link_role:
            if link_role not in {"standalone", "primary", "backup", "load_balanced"}:
                raise ValueError("link_role must be standalone, primary, backup or load_balanced")
            clauses.append("l.link_role = ?")
            params.append(link_role)
        if group_id:
            clauses.append("EXISTS (SELECT 1 FROM wan_link_group_members gm WHERE gm.link_id = l.id AND gm.group_id = ?)")
            params.append(group_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id {where}", tuple(params)).fetchone()[0])
        summary_row = conn.execute(
            f"""SELECT COUNT(*) AS total_links,
                       SUM(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' AND COALESCE(c.health_status, 'unknown') = 'healthy' THEN 1 ELSE 0 END) AS healthy_links,
                       COALESCE(SUM(c.active_alert_count), 0) AS active_alerts,
                       SUM(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' THEN c.download_bps END) AS download_bps,
                       SUM(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated' THEN c.upload_bps END) AS upload_bps,
                       MAX(CASE WHEN COALESCE(a.measurement_scope, 'shared_interface') = 'dedicated'
                                THEN GREATEST(c.download_bps * 100.0 / NULLIF(l.contracted_download_bps, 0), c.upload_bps * 100.0 / NULLIF(l.contracted_upload_bps, 0))
                           END) AS max_util_pct
                  FROM wan_links l
                  LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                  LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A'
                  {where}""",
            tuple(params),
        ).fetchone()
        rows = conn.execute(
            f"""SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope,
                      COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version,
                      c.sampled_at, c.download_bps, c.upload_bps, c.download_util_pct,
                      c.upload_util_pct, c.admin_status, c.oper_status, c.collection_status,
                      c.health_status, c.active_alert_count, c.last_success_at
                 FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                 LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A'
                {where} ORDER BY l.site_name, l.link_name LIMIT ? OFFSET ?""",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
        items = [_apply_contract_utilization(dict(row)) for row in rows]
        return {"items": items, "total": total, "summary": dict(summary_row or {}), "page": page, "page_size": page_size, "pages": max(1, (total + page_size - 1) // page_size)}
    finally:
        conn.close()


def _history_resolution(history_minutes: int) -> int:
    if history_minutes <= 60:
        return 60
    if history_minutes <= 360:
        return 300
    if history_minutes <= 1440:
        return 900
    if history_minutes <= 10080:
        return 3600
    return 7200


def _aggregate_history(rows: list[dict[str, Any]], step_seconds: int) -> list[dict[str, Any]]:
    if step_seconds <= 60:
        return rows
    buckets: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        try:
            parsed = datetime.fromisoformat(str(row.get("sampled_at")).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            bucket = int(parsed.timestamp()) // step_seconds * step_seconds
        except (TypeError, ValueError):
            continue
        buckets.setdefault(bucket, []).append(row)
    average_keys = (
        "download_bps", "upload_bps", "download_util_pct", "upload_util_pct",
        "in_error_rate", "out_error_rate", "in_discard_rate", "out_discard_rate",
    )
    sum_keys = ("in_error_delta", "out_error_delta", "in_discard_delta", "out_discard_delta")
    result: list[dict[str, Any]] = []
    for bucket, points in sorted(buckets.items()):
        item = dict(points[-1])
        item["sampled_at"] = datetime.fromtimestamp(bucket, tz=timezone.utc).replace(microsecond=0).isoformat()
        for key in average_keys:
            values = [float(point[key]) for point in points if point.get(key) is not None]
            item[key] = round(sum(values) / len(values), 3) if values else None
        for key in sum_keys:
            values = [int(point[key]) for point in points if point.get(key) is not None]
            item[key] = sum(values) if values else None
        result.append(item)
    return result


def endpoint_packet_rates(sample: dict[str, Any], baseline: dict[str, Any] | None, max_gap: int) -> dict[str, float | None]:
    elapsed = 0.0
    if baseline and baseline["collection_status"] == sample["collection_status"] == "success":
        elapsed = (sample["sampled_at"] - baseline["sampled_at"]).total_seconds()
        uptime, old_uptime = sample["device_uptime_cs"], baseline["device_uptime_cs"]
        discontinuity, old_discontinuity = sample["counter_discontinuity_time"], baseline["counter_discontinuity_time"]
        if (uptime is not None and old_uptime is not None and uptime < old_uptime) or (
            discontinuity is not None and old_discontinuity is not None and discontinuity != old_discontinuity
        ):
            elapsed = 0.0
    rates = {}
    for counter in ("in_errors", "out_errors", "in_discards", "out_discards"):
        value = sample[counter]
        old = baseline[counter] if baseline else None
        rates[f"{counter.removesuffix('s')}_rate"] = (
            float(value - old) / elapsed
            if 0 < elapsed <= max_gap and value is not None and old is not None and value >= old
            else None
        )
    return rates


def _endpoint_history(conn, link: dict[str, Any], cutoff: str, step_seconds: int) -> dict[str, list[dict[str, Any]]]:
    rows = conn.execute(
        """SELECT e.side, s.sampled_at, s.download_bps, s.upload_bps, s.collection_status,
                  s.device_uptime_cs, s.counter_discontinuity_time,
                  s.in_errors, s.out_errors, s.in_discards, s.out_discards
             FROM wan_link_endpoints e
             JOIN wan_endpoint_samples s ON s.link_id = e.link_id AND s.endpoint_id = e.id
                   AND s.tenant_id = e.tenant_id AND s.side = e.side
                   AND s.measurement_binding_version = e.measurement_binding_version
            WHERE e.link_id = ? AND e.tenant_id = ? AND e.endpoint_type = 'managed'
              AND s.sampled_at >= ?
            ORDER BY e.side, s.sampled_at""",
        (link["id"], link.get("tenant_id") or "tenant-default", cutoff),
    ).fetchall()
    history: dict[str, list[dict[str, Any]]] = {"A": [], "Z": []}
    previous: dict[str, dict[str, Any]] = {}
    max_gap = max(180, int(link.get("collection_interval_sec") or 60) * 3)
    for row in rows:
        sample = dict(row)
        side = sample["side"]
        baseline = previous.get(side)
        previous[side] = sample
        point = {key: sample[key] for key in ("sampled_at", "download_bps", "upload_bps", "collection_status")}
        point.update(endpoint_packet_rates(sample, baseline, max_gap))
        history[side].append(point)
    return {side: _aggregate_history(points, step_seconds) for side, points in history.items()}


def get_wan_link_history(link_id: str, history_hours: int = 1, *, history_minutes: int | None = None, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        if site_ids is not None and len(site_ids) == 0:
            return None
        link_clauses = ["id = ?"]
        link_params: list[Any] = [link_id]
        if tenant_id:
            link_clauses.append("tenant_id = ?")
            link_params.append(tenant_id)
        if site_ids is not None:
            normalized_sites = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized_sites:
                return None
            link_clauses.append("site_id IN (" + ",".join("?" for _ in normalized_sites) + ")")
            link_params.extend(normalized_sites)
        link = conn.execute(
            """SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope,
                      COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version
                 FROM wan_links l LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A'
                WHERE """ + " AND ".join(f"l.{clause}" if clause.startswith("id =") or clause.startswith("tenant_id =") or clause.startswith("site_id IN") else clause for clause in link_clauses),
            tuple(link_params),
        ).fetchone()
        if not link:
            return None
        duration_minutes = max(5, min(int(history_minutes if history_minutes is not None else history_hours * 60), 43_200))
        cutoff_dt = _now() - timedelta(minutes=duration_minutes)
        cutoff = _iso(cutoff_dt)
        # 5-minute rollups feed both the 6h and 24h views; the latter is
        # downsampled to 15-minute buckets below.  Switching directly to the
        # hourly table at 24h would return hourly points while advertising a
        # 15-minute resolution.
        if duration_minutes <= 1440:
            history_source = "wan_link_samples_5m"
        elif duration_minutes <= 10_080:
            history_source = "wan_link_samples_1h"
        else:
            history_source = "wan_link_samples_1h"
        if duration_minutes > 60 and (_USE_PG or history_source != "wan_link_samples_1m"):
            rows = conn.execute(
                f"""SELECT '' AS id, link_id, bucket_start AS sampled_at,
                    avg_download_bps AS download_bps, avg_upload_bps AS upload_bps,
                    avg_download_util_pct AS download_util_pct, avg_upload_util_pct AS upload_util_pct,
                    avg_in_error_rate AS in_error_rate, avg_out_error_rate AS out_error_rate,
                    avg_in_discard_rate AS in_discard_rate, avg_out_discard_rate AS out_discard_rate,
                    in_error_total AS in_error_delta, out_error_total AS out_error_delta,
                    in_discard_total AS in_discard_delta, out_discard_total AS out_discard_delta,
                    CASE WHEN coverage_pct >= 80 THEN 'success' ELSE 'partial' END AS collection_status,
                    quality_flags, NULL AS oper_status
                    FROM {history_source} WHERE link_id = ? AND bucket_start >= ? ORDER BY bucket_start ASC""",
                (link_id, cutoff),
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    f"SELECT * FROM {_sample_table()} WHERE link_id = ? AND sampled_at >= ? ORDER BY sampled_at ASC",
                    (link_id, cutoff),
                ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM {_sample_table()} WHERE link_id = ? AND sampled_at >= ? ORDER BY sampled_at ASC",
                (link_id, cutoff),
            ).fetchall()
        events = conn.execute("SELECT * FROM wan_alert_events WHERE link_id = ? ORDER BY started_at DESC LIMIT 50", (link_id,)).fetchall()
        link_dict = dict(link)
        endpoint_versions = [dict(row) for row in conn.execute(
            """SELECT measurement_scope, valid_from, valid_to
                 FROM wan_link_endpoint_history
                WHERE link_id = ? AND side = 'A'
                ORDER BY valid_from""",
            (link_id,),
        ).fetchall()]
        history_rows = []
        for sample_row in rows:
            sample = dict(sample_row)
            sample_time = datetime.fromisoformat(str(sample.get("sampled_at")).replace("Z", "+00:00"))
            if sample_time.tzinfo is None:
                sample_time = sample_time.replace(tzinfo=timezone.utc)
            effective = next((version for version in reversed(endpoint_versions)
                              if datetime.fromisoformat(str(version["valid_from"]).replace("Z", "+00:00")) <= sample_time
                              and (version.get("valid_to") is None or sample_time < datetime.fromisoformat(str(version["valid_to"]).replace("Z", "+00:00")))), None)
            sample["measurement_scope"] = str((effective or {}).get("measurement_scope") or "shared_interface")
            history_rows.append(_apply_contract_utilization(sample, preserve_observed_utilization=True))
        resolution = _history_resolution(duration_minutes)
        return {
            "link": link_dict, "history_hours": round(duration_minutes / 60, 4), "history_minutes": duration_minutes, "resolution": resolution,
            "start_time": cutoff_dt.isoformat(), "end_time": _iso(),
            "history": _aggregate_history(history_rows, resolution),
            "endpoint_history": _endpoint_history(conn, link_dict, cutoff, resolution),
            "events": [dict(row) for row in events],
        }
    finally:
        conn.close()


def get_wan_link(link_id: str, *, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        if site_ids is not None and len(site_ids) == 0:
            return None
        clauses = ["l.id = ?"]
        params: list[Any] = [link_id]
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized_sites = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized_sites:
                return None
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized_sites) + ")")
            params.extend(normalized_sites)
        row = conn.execute(
            """SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope,
                      COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version,
                      c.sampled_at, c.download_bps, c.upload_bps, c.download_util_pct,
                      c.upload_util_pct, c.admin_status, c.oper_status, c.collection_status,
                      c.health_status, c.active_alert_count, c.last_success_at
                 FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                 LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A'
                WHERE """ + " AND ".join(f"l.{clause}" if clause.startswith("id =") or clause.startswith("tenant_id =") or clause.startswith("site_id IN") else clause for clause in clauses),
            tuple(params),
        ).fetchone()
        item = _row_dict(row)
        return _apply_contract_utilization(item) if item else None
    finally:
        conn.close()


def _normalize_alert_time(value: str, field: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def list_wan_alert_events(
    *,
    page: int = 1,
    page_size: int = 20,
    status: str = "",
    severity: str = "",
    site_id: str = "",
    provider: str = "",
    link_id: str = "",
    keyword: str = "",
    start_at: str = "",
    end_at: str = "",
    tenant_id: str = "",
    site_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        page = max(1, int(page))
        page_size = max(1, min(100, int(page_size)))
        if site_ids is not None and len(site_ids) == 0:
            return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 1}
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized_sites = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized_sites:
                return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 1}
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized_sites) + ")")
            params.extend(normalized_sites)
        for column, value in (("e.status", status), ("e.severity", severity), ("l.site_id", site_id), ("l.provider", provider), ("e.link_id", link_id)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        if start_at:
            clauses.append("e.started_at >= ?")
            params.append(_normalize_alert_time(start_at, "start_at"))
        if end_at:
            clauses.append("e.started_at <= ?")
            params.append(_normalize_alert_time(end_at, "end_at"))
        if start_at and end_at:
            start_value = _normalize_alert_time(start_at, "start_at")
            end_value = _normalize_alert_time(end_at, "end_at")
            if end_value < start_value:
                raise ValueError("end_at must be after start_at")
        if keyword:
            clauses.append("(LOWER(e.title) LIKE LOWER(?) OR LOWER(e.message) LIKE LOWER(?) OR LOWER(l.link_name) LIKE LOWER(?))")
            token = f"%{keyword}%"
            params.extend([token, token, token])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id {where}", tuple(params)).fetchone()[0])
        rows = conn.execute(
            f"""SELECT e.*, l.link_name, l.site_name, l.provider
                 FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id
                {where} ORDER BY e.started_at DESC LIMIT ? OFFSET ?""",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size, "pages": max(1, (total + page_size - 1) // page_size)}
    finally:
        conn.close()


async def test_wan_link_collection(link_id: str) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        link = _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ?", (link_id,)).fetchone())
        if not link:
            return None
    finally:
        conn.close()
    return {
        "link_id": link_id,
        "status": "unsupported",
        "error_code": "librenms_interface_rule_unsupported",
        "error_message": "No supported interface rule exists in the pinned LibreNMS YAML bundle; profile-derived OIDs are not polled.",
        "items": [],
    }


async def test_wan_link_configuration(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a WAN binding and report whether pinned SNMP rules can test it."""
    device_id = str(payload.get("device_id") or "").strip()
    interface_id = str(payload.get("interface_id") or "").strip()
    if not device_id or not interface_id:
        return {"status": "invalid_configuration", "error_code": "device_interface_required", "items": []}
    conn = get_db_connection()
    try:
        device = _row_dict(conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone())
        iface = _row_dict(conn.execute("SELECT * FROM interfaces WHERE id = ? AND device_id = ?", (interface_id, device_id)).fetchone())
        if not device or not iface:
            return {"status": "invalid_configuration", "error_code": "device_interface_not_found", "items": []}
        site_id = str(payload.get("site_id") or "").strip()
        if site_id:
            site = _row_dict(conn.execute("SELECT id, site_name FROM sites WHERE id = ?", (site_id,)).fetchone())
            selected_values = {str(site.get(key) or "").strip() for key in ("id", "site_name")} if site else set()
            device_values = {str(device.get(key) or "").strip() for key in ("site_id", "site")} - {""}
            if not site or (selected_values and device_values and not selected_values.intersection(device_values)):
                return {"status": "invalid_configuration", "error_code": "device_site_mismatch", "items": []}
    finally:
        conn.close()
    return {
        "status": "unsupported",
        "error_code": "librenms_interface_rule_unsupported",
        "error_message": "No supported interface rule exists in the pinned LibreNMS YAML bundle; profile-derived OIDs are not polled.",
        "items": [],
        "complete_items": 0,
        "total_items": 0,
    }


def upsert_wan_link(payload: dict[str, Any], link_id: str | None = None) -> dict[str, Any]:
    conn = get_db_connection()
    now = _iso()
    try:
        device_id = str(payload.get("device_id") or "").strip()
        interface_id = str(payload.get("interface_id") or "").strip()
        if not device_id or not interface_id:
            raise ValueError("device_id and interface_id are required")
        device = _row_dict(conn.execute("SELECT id, hostname, site, site_id FROM devices WHERE id = ?", (device_id,)).fetchone())
        iface = _row_dict(conn.execute("SELECT * FROM interfaces WHERE id = ? AND device_id = ?", (interface_id, device_id)).fetchone())
        if not device or not iface:
            raise ValueError("Selected device or interface does not exist")
        site_id = str(payload.get("site_id") or "").strip()
        site = _row_dict(conn.execute("SELECT id, site_name, timezone FROM sites WHERE id = ?", (site_id,)).fetchone()) if site_id else None
        if site_id and not site:
            raise ValueError("Selected site does not exist")
        device_site_id = str(device.get("site_id") or "").strip()
        device_site_value = str(device.get("site") or "").strip()
        selected_site_values = {
            str(site.get("id") or "").strip(),
            str(site.get("site_name") or "").strip(),
        } if site else set()
        device_site_values = {value for value in (device_site_id, device_site_value) if value}
        if selected_site_values and device_site_values and not selected_site_values & device_site_values:
            raise ValueError("Selected device does not belong to the selected site")
        canonical_if_index = iface.get("if_index")
        if canonical_if_index is None:
            raise ValueError("if_index is required; run an SNMP interface sync first")
        if str(payload.get("link_role") or "standalone") not in {"standalone", "primary", "backup", "load_balanced"}:
            raise ValueError("link_role must be standalone, primary, backup or load_balanced")
        if str(payload.get("direction_mode") or "normal") not in {"normal", "reversed"}:
            raise ValueError("direction_mode must be normal or reversed")
        if link_id:
            existing = _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ?", (link_id,)).fetchone())
            if not existing:
                raise ValueError("WAN link not found")
            current_a_endpoint = _row_dict(conn.execute(
                "SELECT device_id, interface_id, if_index, counter_orientation FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'",
                (link_id,),
            ).fetchone())
            if current_a_endpoint and (
                str(current_a_endpoint.get("device_id") or "") != device_id
                or str(current_a_endpoint.get("interface_id") or "") != interface_id
                or int(current_a_endpoint.get("if_index") or 0) != int(canonical_if_index)
                or str(current_a_endpoint.get("counter_orientation") or "normal") != str(payload.get("direction_mode") or "normal")
            ):
                raise ValueError("A endpoint is versioned; update the circuit endpoint through the circuit configuration API")
        link_id = link_id or str(payload.get("id") or f"wan-link-{uuid.uuid4().hex}")
        site_name = str(payload.get("site_name") or (site.get("site_name") if site else "") or device.get("site") or "").strip()
        down_mbps = _num(payload.get("contracted_download_mbps"))
        up_mbps = _num(payload.get("contracted_upload_mbps"))
        if down_mbps is None or up_mbps is None or down_mbps <= 0 or up_mbps <= 0:
            raise ValueError("contracted download/upload bandwidth must be greater than zero")
        values = {
            "id": link_id, "link_name": str(payload.get("link_name") or "").strip(), "site_id": site_id,
            "site_name": site_name, "device_id": device_id, "interface_id": interface_id,
            "interface_name": str(payload.get("interface_name") or iface.get("interface_name") or ""),
            "if_index": int(canonical_if_index), "provider": str(payload.get("provider") or ""),
            "circuit_number": str(payload.get("circuit_number") or ""), "public_ip": str(payload.get("public_ip") or ""),
            "link_type": str(payload.get("link_type") or "Internet"), "link_role": str(payload.get("link_role") or "standalone"),
            "direction_mode": str(payload.get("direction_mode") or "normal"), "contracted_download_bps": int(round(down_mbps * 1_000_000)),
            "contracted_upload_bps": int(round(up_mbps * 1_000_000)), "collection_interval_sec": int(payload.get("collection_interval_sec") or 60),
            "timezone": str(payload.get("timezone") or (site.get("timezone") if site else None) or "Asia/Shanghai"), "enabled": bool(payload.get("enabled", True)),
            "maintenance_window": str(payload.get("maintenance_window") or ""), "notes": str(payload.get("notes") or ""),
            "created_at": now, "updated_at": now,
        }
        if not values["link_name"]:
            raise ValueError("link_name is required")
        columns = list(values)
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{column} = excluded.{column}" for column in columns if column not in {"id", "created_at"})
        conn.execute(f"INSERT INTO wan_links ({', '.join(columns)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}", tuple(values[column] for column in columns))
        _ensure_alert_rules(conn, values, now)
        a_endpoint = _row_dict(conn.execute(
            "SELECT measurement_scope FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'",
            (link_id,),
        ).fetchone())
        if str((a_endpoint or {}).get("measurement_scope") or "shared_interface") != "dedicated":
            conn.execute(
                "UPDATE wan_link_current_status SET download_util_pct = NULL, upload_util_pct = NULL, health_status = 'unknown', updated_at = ? WHERE link_id = ?",
                (now, link_id),
            )
        else:
            conn.execute(
                """UPDATE wan_link_current_status
                      SET download_util_pct = CASE WHEN download_bps IS NULL THEN NULL ELSE download_bps * 100.0 / NULLIF(?, 0) END,
                          upload_util_pct = CASE WHEN upload_bps IS NULL THEN NULL ELSE upload_bps * 100.0 / NULLIF(?, 0) END,
                          updated_at = ?
                    WHERE link_id = ?""",
                (values["contracted_download_bps"], values["contracted_upload_bps"], now, link_id),
            )
        conn.commit()
        return _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ?", (link_id,)).fetchone()) or values
    finally:
        conn.close()


def _delete_wan_link_records(conn, link_id: str) -> None:
    """Delete a WAN link and every record owned by that link.

    The WAN tables intentionally do not rely on foreign keys because older
    PostgreSQL installations were created without the constraints.  Keep the
    cleanup explicit and, importantly, delete indirect children before their
    parent records.  Correlation events do not have a ``link_id`` column: a
    link-scoped event is identified by ``correlation_group = 'link:<id>'`` and
    its evidence points to the event through ``event_id``.
    """
    correlation_event_ids = [
        str(row[0])
        for row in conn.execute(
            "SELECT id FROM wan_correlation_events WHERE correlation_group = ?",
            (f"link:{link_id}",),
        ).fetchall()
    ]
    if correlation_event_ids:
        placeholders = ", ".join("?" for _ in correlation_event_ids)
        conn.execute(
            f"DELETE FROM wan_correlation_evidence WHERE event_id IN ({placeholders})",
            correlation_event_ids,
        )
        conn.execute(
            f"DELETE FROM wan_correlation_events WHERE id IN ({placeholders})",
            correlation_event_ids,
        )

    alert_event_ids = [
        str(row[0])
        for row in conn.execute(
            "SELECT id FROM wan_alert_events WHERE link_id = ?",
            (link_id,),
        ).fetchall()
    ]
    if alert_event_ids:
        placeholders = ", ".join("?" for _ in alert_event_ids)
        conn.execute(
            f"DELETE FROM wan_alert_event_audit WHERE event_id IN ({placeholders})",
            alert_event_ids,
        )

    conn.execute("DELETE FROM wan_alert_events WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_alert_rules WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_probe_bindings WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_link_group_members WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_maintenance_windows WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_baselines WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_capacity_recommendations WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_link_current_status WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_endpoint_samples WHERE link_id = ?", (link_id,))
    conn.execute(f"DELETE FROM {_sample_table()} WHERE link_id = ?", (link_id,))
    if _USE_PG:
        # The unpartitioned table may still contain rows from a pre-partition
        # deployment, so clean it in addition to the active partitioned table.
        conn.execute("DELETE FROM wan_link_samples_1m WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_link_samples_5m WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_link_samples_1h WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_link_samples_daily WHERE link_id = ?", (link_id,))
    conn.execute("DELETE FROM wan_links WHERE id = ?", (link_id,))


def delete_wan_links_for_device(conn, device_id: str) -> int:
    """Cascade-delete WAN links before a device row is removed.

    Device deletion is supported from both the device API and the asset API,
    and neither path can depend on a database-level WAN foreign key because
    existing installations do not have one.  The caller owns the transaction.
    """
    link_ids = [
        str(row[0])
        for row in conn.execute(
            "SELECT id FROM wan_links WHERE device_id = ?",
            (device_id,),
        ).fetchall()
    ]
    for link_id in link_ids:
        _delete_wan_link_records(conn, link_id)
    return len(link_ids)


def delete_wan_link(link_id: str) -> bool:
    conn = get_db_connection()
    try:
        exists = conn.execute("SELECT 1 FROM wan_links WHERE id = ?", (link_id,)).fetchone()
        if not exists:
            return False
        _delete_wan_link_records(conn, link_id)
        conn.commit()
        return True
    finally:
        conn.close()


def run_wan_collection_once() -> dict[str, Any]:
    conn = get_db_connection()
    try:
        links = [dict(row) for row in conn.execute(
            """SELECT l.*, COALESCE(a.measurement_scope, 'shared_interface') AS measurement_scope,
                      COALESCE(a.measurement_binding_version, a.binding_version, 1) AS measurement_scope_version
                 FROM wan_links l
                 LEFT JOIN wan_link_endpoints a ON a.link_id = l.id AND a.side = 'A'
                WHERE l.enabled = TRUE ORDER BY l.id"""
        ).fetchall()]
        endpoints_by_link: dict[str, list[dict[str, Any]]] = {}
        devices_by_id: dict[str, dict[str, Any]] = {}
        if links:
            link_ids = [str(link["id"]) for link in links]
            placeholders = ",".join("?" for _ in link_ids)
            endpoint_rows = conn.execute(
                f"""SELECT e.*, l.tenant_id AS link_tenant_id,
                           i.id AS cmdb_interface_id, i.device_id AS cmdb_interface_device_id,
                           i.if_index AS cmdb_if_index,
                           d.id AS cmdb_device_id, d.tenant_id AS cmdb_device_tenant_id
                      FROM wan_link_endpoints e
                      JOIN wan_links l ON l.id = e.link_id
                      LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = e.device_id
                      LEFT JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id
                     WHERE e.link_id IN ({placeholders})
                     ORDER BY e.link_id, e.side""",
                tuple(link_ids),
            ).fetchall()
            for row in endpoint_rows:
                endpoint = dict(row)
                expected_index = _num(endpoint.get("if_index"))
                current_index = _num(endpoint.get("cmdb_if_index"))
                endpoint["binding_valid"] = bool(
                    str(endpoint.get("endpoint_type") or "").lower() == "managed"
                    and str(endpoint.get("tenant_id") or "") == str(endpoint.get("link_tenant_id") or "")
                    and str(endpoint.get("cmdb_device_id") or "") == str(endpoint.get("device_id") or "")
                    and str(endpoint.get("cmdb_device_tenant_id") or "") == str(endpoint.get("tenant_id") or "")
                    and str(endpoint.get("cmdb_interface_id") or "") == str(endpoint.get("interface_id") or "")
                    and str(endpoint.get("cmdb_interface_device_id") or "") == str(endpoint.get("device_id") or "")
                    and expected_index is not None and expected_index > 0
                    and current_index is not None and current_index == expected_index
                )
                endpoints_by_link.setdefault(str(endpoint["link_id"]), []).append(endpoint)

            valid_device_ids = sorted({
                str(endpoint.get("device_id"))
                for endpoints in endpoints_by_link.values()
                for endpoint in endpoints
                if endpoint.get("binding_valid") and endpoint.get("device_id")
            })
            if valid_device_ids:
                devices_by_id = {
                    str(row["id"]): dict(row)
                    for row in conn.execute(
                        f"SELECT * FROM devices WHERE id IN ({','.join('?' for _ in valid_device_ids)})",
                        tuple(valid_device_ids),
                    ).fetchall()
                }
            for link in links:
                link["endpoints"] = endpoints_by_link.get(str(link["id"]), [])
    finally:
        conn.close()
    if not links:
        return {"success": True, "total": 0, "results": []}

    async def _run() -> list[dict[str, Any]]:
        sampled_dt = _now().replace(second=0, microsecond=0)
        semaphore = asyncio.Semaphore(8)
        device_ids = sorted({
            str(endpoint.get("device_id"))
            for link in links
            for endpoint in link.get("endpoints", [])
            if endpoint.get("binding_valid") and endpoint.get("device_id")
        })
        collected = await asyncio.gather(*(
            _collect_wan_device_snapshot(devices_by_id[device_id], semaphore)
            if device_id in devices_by_id
            else asyncio.sleep(0, result={"status": "device_not_found", "error_code": "device_not_found", "items": []})
            for device_id in device_ids
        ))
        snapshots = dict(zip(device_ids, collected))
        return await asyncio.gather(*(
            _collect_link(link, sampled_dt=sampled_dt, endpoint_snapshots=snapshots)
            for link in links
        ))

    results = asyncio.run(_run())
    return {"success": True, "total": len(results), "results": results}
