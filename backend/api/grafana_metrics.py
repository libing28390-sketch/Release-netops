"""Internal aggregate and per-device hardware Prometheus metrics for Grafana."""
from __future__ import annotations
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import json
import logging
import math
import os
import re
import threading
import time
from typing import Any, Callable
from fastapi import APIRouter, Response
from database import _USE_PG, get_db_connection
logger = logging.getLogger(__name__)
router = APIRouter(tags=["internal metrics"])
_METRICS_CACHE_LOCK = threading.Lock()
_METRICS_CACHE: dict[tuple[str, str, str], tuple[float, bytes, str]] = {}
_METRICS_INFLIGHT: dict[tuple[str, str, str], threading.Event] = {}
_METRICS_SOURCE_NAMES = ( "outbound", "outbound_protocols", "wan", "wan_overview", "wan_endpoints", "wan_probe_quality", "wan_probe_queue", "wan_nqa", "alerts", "delivery", "interface_capacity", )
_METRICS_SOURCE_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar("grafana_metrics_source_context", default=None)
_METRICS_SOURCE_LAST_SUCCESS_LOCK = threading.Lock()
_METRICS_SOURCE_LAST_SUCCESS: dict[str, float] = {}
_ALERT_SEVERITIES = ("critical", "major", "warning", "minor", "high", "medium", "low", "info", "unknown")
_DELIVERY_CHANNELS = ("workspace", "feishu", "dingtalk", "wechat", "email", "global_webhook", "unknown")
_DELIVERY_STATUSES = ("queued", "sending", "retrying", "succeeded", "failed", "skipped", "unknown")
_OUTBOX_STATUSES = ("pending", "processing", "succeeded", "failed", "unknown")
_PROBE_TYPES = ("TCP_CONNECT", "HTTP_GET", "HTTPS_GET", "DNS_RESOLVE", "ICMP_PING", "unknown")
_WAN_HEALTH_STATES = ("healthy", "degraded", "warning", "critical", "unavailable", "unknown")
WAN_SERVICE_TYPE_LABELS = { "dia": "互联网专线", "broadband": "宽带", "mpls_l3vpn": "MPLS L3VPN", "mpls_l2vpn": "MPLS L2VPN", "ethernet_private": "以太网专线", "cloud_private": "云专线", "dark_fiber": "裸光纤", "other": "其他", "unknown": "待确认", }
WAN_LINK_ROLE_LABELS = {"standalone": "单线", "primary": "主用", "backup": "备用", "load_balanced": "负载分担"}
_WAN_HEALTH_LABELS = {"healthy": "正常", "unavailable": "不可用", "unknown": "未知"}
def _metrics_cache_ttl_seconds() -> float:
    raw = os.environ.get("GRAFANA_METRICS_CACHE_TTL_SECONDS")
    if raw is None:
        return 0.0 if os.environ.get("PYTEST_CURRENT_TEST") else 10.0
    try:
        return max(0.0, min(60.0, float(raw)))
    except (TypeError, ValueError):
        return 10.0
def clear_grafana_metrics_cache() -> None:
    with _METRICS_CACHE_LOCK:
        _METRICS_CACHE.clear()
class _MetricsFlight:
    """Single-flight state sharing one build outcome with coalesced waiters."""
    __slots__ = ("event", "result", "error")
    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: tuple[bytes, int, str] | None = None
        self.error: BaseException | None = None
def _timeout_response() -> Response:
    return Response(content=b"metrics build timed out\n", status_code=503, media_type="text/plain; charset=utf-8")
def _close_quietly(conn: Any) -> None:
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
def _cached_scrape_response(cache_name: str, builder: Callable[[], tuple[bytes, int, str]]) -> Response:
    ttl = _metrics_cache_ttl_seconds()
    if ttl <= 0:
        body, status_code, media_type = builder()
        return Response(content=body, status_code=status_code, media_type=media_type)
    cache_key = (cache_name, os.environ.get("DATABASE_URL", ""), str(id(get_db_connection)))
    deadline = time.monotonic() + 15.0
    while True:
        now_mono = time.monotonic()
        with _METRICS_CACHE_LOCK:
            cached = _METRICS_CACHE.get(cache_key)
            if cached is not None and cached[0] > now_mono:
                return Response(content=cached[1], status_code=200, media_type=cached[2])
            flight = _METRICS_INFLIGHT.get(cache_key)
            owns = flight is None
            if owns:
                flight = _METRICS_INFLIGHT[cache_key] = _MetricsFlight()
        if owns:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not flight.event.wait(timeout=remaining):
            return _timeout_response()
        if flight.result is not None:
            return Response(content=flight.result[0], status_code=flight.result[1], media_type=flight.result[2])
        if flight.error is not None:
            raise flight.error
        if time.monotonic() >= deadline:
            return _timeout_response()
    try:
        flight.result = builder()
        if flight.result[1] == 200:
            with _METRICS_CACHE_LOCK:
                _METRICS_CACHE[cache_key] = (time.monotonic() + ttl, flight.result[0], flight.result[2])
        return Response(content=flight.result[0], status_code=flight.result[1], media_type=flight.result[2])
    except BaseException as exc:
        flight.error = exc
        raise
    finally:
        with _METRICS_CACHE_LOCK:
            if _METRICS_INFLIGHT.get(cache_key) is flight:
                _METRICS_INFLIGHT.pop(cache_key, None)
        flight.event.set()
def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
def _metric_line(name: str, value: Any, labels: dict[str, str] | None = None) -> str:
    if isinstance(value, bool):
        number = "1" if value else "0"
    elif isinstance(value, int):
        number = str(value)
    else:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return ""
        if not math.isfinite(numeric):
            return ""
        number = f"{numeric:.6f}".rstrip("0").rstrip(".")
        if number in {"", "-0"}:
            number = "0"
    if labels:
        rendered_labels = ",".join(f'{k}="{_label(v)}"' for k, v in labels.items())
        return f"{name}{{{rendered_labels}}} {number}"
    return f"{name} {number}"
def _append_header(lines: list[str], name: str, help_text: str, metric_type: str = "gauge") -> None:
    lines.extend((f"# HELP {name} {help_text}", f"# TYPE {name} {metric_type}"))
def _append_headers(lines: list[str], specs: tuple[tuple[str, str], ...], metric_type: str = "gauge") -> None:
    for name, help_text in specs:
        _append_header(lines, name, help_text, metric_type)
def _metric_query_error_category(exc: Exception) -> str:
    sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    msg = str(exc).lower()
    if sqlstate == "42P01" or "table missing" in msg or "does not exist" in msg:
        return "missing_relation"
    if sqlstate == "42501" or "permission denied" in msg:
        return "permission_denied"
    if sqlstate == "57014" or "timeout" in msg or "timed out" in msg:
        return "query_timeout"
    if (sqlstate or "").startswith("08") or "connection" in msg:
        return "connection_error"
    return "query_error"
def _collect_metric_source(source: str, collect: Callable[[], None]) -> dict[str, Any]:
    state: dict[str, Any] = {"query_count": 0, "successful_query_count": 0, "error_category": None, "duration_seconds": 0.0, "up": 0}
    token = _METRICS_SOURCE_CONTEXT.set(state)
    started = time.perf_counter()
    try:
        collect()
    except Exception as exc:
        state["error_category"] = state["error_category"] or _metric_query_error_category(exc)
        logger.warning("Grafana metrics source collection failed (source=%s, error=%s)", source, type(exc).__name__)
    finally:
        state["duration_seconds"] = max(0.0, time.perf_counter() - started)
        _METRICS_SOURCE_CONTEXT.reset(token)
    if state["query_count"] == 0 and state["error_category"] is None:
        state["error_category"] = "no_queries"
    state["up"] = int(state["query_count"] > 0 and state["successful_query_count"] == state["query_count"] and state["error_category"] is None)
    if state["up"]:
        with _METRICS_SOURCE_LAST_SUCCESS_LOCK:
            _METRICS_SOURCE_LAST_SUCCESS[source] = time.time()
    return state
def _emit_gauge(lines: list[str], name: str, help_text: str, value: Any, labels: dict[str, str] | None = None) -> None:
    _append_header(lines, name, help_text)
    lines.append(_metric_line(name, value, labels))
def _append_metric_source_health(lines: list[str], source_states: dict[str, dict[str, Any]]) -> None:
    _append_headers(lines, (
        ("nexora_metrics_source_up", "Whether every required SQL projection query succeeded for a source in this scrape."),
        ("nexora_metrics_source_last_success_timestamp_seconds", "Unix timestamp of the last scrape where every required SQL projection query succeeded for a source."),
        ("nexora_metrics_source_duration_seconds", "SQL projection and rendering duration per metrics source in seconds."),
        ("nexora_metrics_source_query_coverage_ratio", "Fraction of required SQL projection queries completed successfully; this does not assert row-level data completeness."),
        ("nexora_metrics_source_error", "Current bounded failure category for a metrics source, when unavailable."),
    ))
    for source in _METRICS_SOURCE_NAMES:
        state = source_states[source]
        with _METRICS_SOURCE_LAST_SUCCESS_LOCK:
            last_success = _METRICS_SOURCE_LAST_SUCCESS.get(source, 0.0)
        qcount, labels = int(state["query_count"]), {"source": source}
        lines.extend((_metric_line("nexora_metrics_source_up", int(state["up"]), labels), _metric_line("nexora_metrics_source_last_success_timestamp_seconds", last_success, labels), _metric_line("nexora_metrics_source_duration_seconds", float(state["duration_seconds"]), labels), _metric_line("nexora_metrics_source_query_coverage_ratio", int(state["successful_query_count"]) / qcount if qcount else 0.0, labels)))
        if state["error_category"]:
            lines.append(_metric_line("nexora_metrics_source_error", 1, {"source": source, "category": str(state["error_category"])}))
def _append_backend_runtime_metrics(lines: list[str]) -> None:
    from api.health import _get_db_pool_status
    from core.metrics import metrics_registry
    from database.core import get_pg_transaction_metrics_snapshot
    pool = _get_db_pool_status()
    for name, help_text, key in (
        ("nexora_pg_pool_connections_active", "Checked-out PostgreSQL pool connections.", "active"),
        ("nexora_pg_pool_connections_max", "Configured PostgreSQL pool connection capacity.", "max"),
        ("nexora_pg_pool_overflow_connections_active", "Active bounded PostgreSQL overflow connections.", "overflow_active"),
        ("nexora_pg_pool_overflow_connections_max", "Maximum bounded PostgreSQL overflow connections.", "overflow_max"),
    ):
        _emit_gauge(lines, name, help_text, max(0, int(pool.get(key, 0) or 0)))
    tx = get_pg_transaction_metrics_snapshot()
    finishes, dur_sum, dur_cnt = "nexora_pg_transaction_finishes_total", "nexora_pg_transaction_finish_duration_seconds_sum", "nexora_pg_transaction_finish_duration_seconds_count"
    _append_headers(lines, ((finishes, "Explicit PostgreSQL transaction commit and rollback calls by bounded outcome."), (dur_sum, "Time spent in explicit PostgreSQL commit and rollback calls."), (dur_cnt, "Number of explicit PostgreSQL commit and rollback calls.")), metric_type="counter")
    for op in ("commit", "rollback"):
        for outcome in ("success", "error"):
            st, labels = tx.get(op, {}).get(outcome, {}), {"operation": op, "outcome": outcome}
            count = max(0, int(st.get("count", 0) or 0))
            lines.extend((_metric_line(finishes, count, labels), _metric_line(dur_sum, max(0.0, float(st.get("duration_seconds_sum", 0.0) or 0.0)), labels), _metric_line(dur_cnt, count, labels)))
    ev = metrics_registry.get_metrics()
    _emit_gauge(lines, "nexora_backend_event_loop_lag_max_seconds", "Maximum event loop delay in the most recent bounded sample window.", ev.get("event_loop_lag_max_seconds", 0.0))
    _emit_gauge(lines, "nexora_backend_event_loop_lag_sample_count", "Event loop lag samples available in the bounded sample window.", ev.get("event_loop_lag_sample_count", 0))
def _safe_query(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[Any] | None:
    source_state = _METRICS_SOURCE_CONTEXT.get()
    if source_state is not None:
        source_state["query_count"] += 1
    try:
        rows = conn.execute(sql, params).fetchall()
        if source_state is not None:
            source_state["successful_query_count"] += 1
        return rows
    except Exception as exc:
        if source_state is not None and source_state["error_category"] is None:
            source_state["error_category"] = _metric_query_error_category(exc)
        try:
            conn.rollback()
        except Exception:
            pass
        logger.debug("Grafana metrics source unavailable (%s)", type(exc).__name__)
        return None
def _safe_scalar(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any | None:
    rows = _safe_query(conn, sql, params)
    if not rows:
        return None
    row = rows[0]
    return next(iter(row.values()), None) if isinstance(row, dict) else _row_value(row, "", 0)
def _row_value(row: Any, key: str, index: int = 0, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[index]
    except (IndexError, TypeError):
        return default
def _numeric(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default
def _parse_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
def _duration_values(rows: list[Any], now: datetime, start_key: str, end_key: str | None = None) -> list[float]:
    values: list[float] = []
    for row in rows:
        start = _parse_utc(_row_value(row, start_key, 0))
        end = _parse_utc(_row_value(row, end_key, 1)) if end_key else now
        if start is not None and end is not None:
            seconds = (end - start).total_seconds()
            if math.isfinite(seconds) and seconds >= 0:
                values.append(seconds)
    return values
def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))]
def _allowlist_case(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values[:-1])
    return f"CASE WHEN LOWER(COALESCE({column}, '')) IN ({quoted}) THEN LOWER({column}) ELSE 'unknown' END"
def _severity_case(column: str = "severity") -> str:
    return _allowlist_case(column, _ALERT_SEVERITIES)
def _emit_scalar_query(lines: list[str], conn: Any, name: str, help_text: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    if (value := _safe_scalar(conn, sql, params)) is not None:
        _emit_gauge(lines, name, help_text, int(_numeric(value, 0)))
def _emit_bucket_query(lines: list[str], conn: Any, name: str, help_text: str, sql: str, label_name: str, allowed: tuple[str, ...], count_col: str, params: tuple[Any, ...] = ()) -> None:
    if (rows := _safe_query(conn, sql, params)) is None:
        return
    _append_header(lines, name, help_text)
    counts = {v: 0 for v in allowed}
    for row in rows:
        key = str(_row_value(row, label_name, 0, "unknown") or "unknown").lower()
        counts[key if key in counts else "unknown"] += int(_numeric(_row_value(row, count_col, 1, 0), 0))
    lines.extend(_metric_line(name, counts[v], {label_name: v}) for v in allowed)
def _row_int(row: Any, key: str, idx: int) -> int:
    return int(_numeric(_row_value(row, key, idx, 0), 0))
def _collect_outbound(lines: list[str], conn: Any, cutoffs: dict[str, str]) -> None:
    names = {"samples": "nexora_outbound_probe_samples", "availability": "nexora_outbound_probe_availability_ratio", "avg": "nexora_outbound_probe_latency_avg_ms", "max": "nexora_outbound_probe_latency_max_ms"}
    family_lines: list[str] = []
    _append_headers(family_lines, (
        (names["samples"], "Aggregate outbound probe result samples in the rolling window."),
        (names["availability"], "Aggregate outbound probe success ratio in the rolling window; this is not per-circuit WAN SLA."),
        (names["avg"], "Success-weighted average of per-run outbound probe execution timing in milliseconds."),
        (names["max"], "Maximum per-run average outbound probe execution timing in milliseconds."),
    ))
    sql = """SELECT SUM(total_targets) AS sample_count, SUM(success_count) AS success_count, SUM(CASE WHEN success_count > 0 AND avg_latency_ms IS NOT NULL THEN avg_latency_ms * success_count ELSE 0 END) / NULLIF(SUM(CASE WHEN success_count > 0 AND avg_latency_ms IS NOT NULL THEN success_count ELSE 0 END), 0) AS avg_latency_ms, MAX(CASE WHEN success_count > 0 THEN avg_latency_ms END) AS max_latency_ms FROM outbound_probe_samples WHERE timestamp >= ?"""
    for window in ("1h", "24h"):
        if (rows := _safe_query(conn, sql, (cutoffs[window],))) is None:
            return
        row, labels = rows[0] if rows else None, {"window": window}
        sample_count, success_count = (_row_int(row, "sample_count", 0), _row_int(row, "success_count", 1)) if row else (0, 0)
        family_lines.append(_metric_line(names["samples"], sample_count, labels))
        if sample_count > 0:
            family_lines.append(_metric_line(names["availability"], success_count / sample_count, labels))
        for key, col, idx in (("avg", "avg_latency_ms", 2), ("max", "max_latency_ms", 3)):
            if row and (val := _row_value(row, col, idx)) is not None:
                family_lines.append(_metric_line(names[key], _numeric(val), labels))
    lines.extend(family_lines)
def _collect_outbound_protocols(lines: list[str], conn: Any, cutoffs: dict[str, str]) -> None:
    specs = (
        ("samples", "nexora_outbound_probe_samples_by_type", "Outbound probe result samples in the rolling window by fixed protocol type."),
        ("success", "nexora_outbound_probe_success_ratio_by_type", "Successful outbound probe ratio in the rolling window by fixed protocol type."),
        ("timeouts", "nexora_outbound_probe_timeouts_by_type", "Outbound probe timeout samples in the rolling window by fixed protocol type."),
        ("timeout_ratio", "nexora_outbound_probe_timeout_ratio_by_type", "Outbound probe timeout ratio in the rolling window by fixed protocol type."),
        ("latency_avg", "nexora_outbound_probe_latency_avg_ms_by_type", "Average successful probe response latency in milliseconds by fixed protocol type."),
        ("latency_max", "nexora_outbound_probe_latency_max_ms_by_type", "Maximum successful probe response latency in milliseconds by fixed protocol type."),
        ("icmp_loss", "nexora_outbound_probe_icmp_packet_loss_ratio", "Average packet loss ratio measured across each multi-echo ICMP sample."),
        ("icmp_jitter", "nexora_outbound_probe_icmp_jitter_avg_ms", "Average per-sample mean absolute delay variation between consecutive ICMP echo replies."),
    )
    mn, family_lines = {k: n for k, n, _ in specs}, []
    _append_headers(family_lines, tuple((n, h) for _, n, h in specs))
    sql = """SELECT UPPER(COALESCE(probe_type, 'UNKNOWN')) AS probe_type, COUNT(*) AS sample_count, SUM(CASE WHEN success = TRUE THEN 1 ELSE 0 END) AS success_count, SUM(CASE WHEN UPPER(COALESCE(error_type, '')) = 'CONNECT_TIMEOUT' THEN 1 ELSE 0 END) AS timeout_count, AVG(CASE WHEN success = TRUE THEN latency_ms END) AS latency_avg_ms, MAX(CASE WHEN success = TRUE THEN latency_ms END) AS latency_max_ms, AVG(packet_loss_percent) AS packet_loss_percent_avg, AVG(rtt_jitter_ms) AS rtt_jitter_avg_ms FROM outbound_probe_results WHERE sampled_at >= ? AND success IS NOT NULL GROUP BY 1"""
    collected: list[tuple[str, dict[str, dict[str, float]]]] = []
    for window in ("1h", "24h"):
        if (rows := _safe_query(conn, sql, (cutoffs[window],))) is None:
            return
        counts = {pt: {"samples": 0, "success_count": 0, "timeouts": 0} for pt in _PROBE_TYPES}
        for row in rows:
            pt = str(_row_value(row, "probe_type", 0, "unknown") or "unknown").upper()
            item = counts[pt if pt in _PROBE_TYPES[:-1] else "unknown"]
            for k, col, idx in (("samples", "sample_count", 1), ("success_count", "success_count", 2), ("timeouts", "timeout_count", 3)):
                item[k] = _row_int(row, col, idx)
            for k, col, idx in (("latency_avg", "latency_avg_ms", 4), ("latency_max", "latency_max_ms", 5), ("icmp_loss_percent", "packet_loss_percent_avg", 6), ("icmp_jitter", "rtt_jitter_avg_ms", 7)):
                if (val := _row_value(row, col, idx)) is not None:
                    item[k] = _numeric(val)
        collected.append((window, counts))
    for window, counts in collected:
        for pt, item in counts.items():
            labels, samples = {"window": window, "probe_type": pt.lower()}, int(item["samples"])
            family_lines.append(_metric_line(mn["samples"], samples, labels))
            if samples > 0:
                family_lines.extend((_metric_line(mn["timeouts"], int(item["timeouts"]), labels), _metric_line(mn["timeout_ratio"], item["timeouts"] / samples, labels), _metric_line(mn["success"], item["success_count"] / samples, labels)))
            family_lines.extend(_metric_line(mn[k], item[k], labels) for k in ("latency_avg", "latency_max") if k in item)
            if pt == "ICMP_PING":
                if "icmp_loss_percent" in item: family_lines.append(_metric_line(mn["icmp_loss"], item["icmp_loss_percent"] / 100, {"window": window}))
                if "icmp_jitter" in item: family_lines.append(_metric_line(mn["icmp_jitter"], item["icmp_jitter"], {"window": window}))
    lines.extend(family_lines)
def _catalog_label_value(value: Any) -> str:
    return re.sub(r'[\"\\\\\x00-\x1f]+', ' ', str(value or "")).strip() or "未填写"
def _endpoint_labels(ends: dict[str, tuple[str, str]]) -> dict[str, str]:
    labels = {}
    for side in ("A", "Z"):
        device, interface = ends.get(side, ("未配置", "未配置"))
        labels[f"{side.lower()}_device"], labels[f"{side.lower()}_interface"] = _catalog_label_value(device), _catalog_label_value(interface)
    return labels
def _wan_circuit_health_labels(conn: Any) -> dict[str, str]:
    from services.wan_circuit_service import _CIRCUIT_HEALTH_JOIN
    rows = _safe_query(conn, f"SELECT l.id AS circuit_id, health.effective_health FROM wan_links l {_CIRCUIT_HEALTH_JOIN} WHERE l.archived_at IS NULL AND l.enabled")
    return {row["circuit_id"]: _WAN_HEALTH_LABELS.get(row["effective_health"], "未知") for row in rows or []}
def _collect_wan_overview(lines: list[str], conn: Any) -> None:
    from services.wan_circuit_service import WAN_OVERVIEW_DIMENSIONS, wan_overview_rows
    overview = wan_overview_rows(conn)
    for metric, label in WAN_OVERVIEW_DIMENSIONS.values():
        _append_header(lines, metric, f"Current WAN circuit count grouped by {label}.")
    for row in overview:
        metric, label = WAN_OVERVIEW_DIMENSIONS[row["dimension"]]
        lines.append(_metric_line(metric, row["count"], {label: row["label"]}))
    _collect_wan_circuit_catalog(lines, conn)
def _collect_wan_circuit_catalog(lines: list[str], conn: Any) -> None:
    rows = _safe_query(conn, """SELECT l.id AS circuit_id, l.link_name, l.site_name, l.circuit_number, l.enabled, l.tenant_id, l.provider, l.service_type, l.link_role, e.side, e.endpoint_type, e.endpoint_name, dn.hostname AS device_name, COALESCE(NULLIF(inm.name_display, ''), inm.interface_name) AS interface_name, COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, i.id AS interface_id, i.if_index FROM wan_links l LEFT JOIN wan_link_endpoints e ON e.link_id = l.id AND e.tenant_id = l.tenant_id LEFT JOIN devices d ON d.id = e.device_id AND d.tenant_id = l.tenant_id AND d.snmp_collection_enabled AND e.endpoint_type = 'managed' LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = d.id AND i.if_index = e.if_index LEFT JOIN devices dn ON dn.id = e.device_id AND dn.tenant_id = l.tenant_id LEFT JOIN interfaces inm ON inm.id = e.interface_id WHERE l.archived_at IS NULL ORDER BY l.id, e.side""")
    if rows is None:
        return
    catalog, binding = "nexora_wan_circuit_catalog_timestamp_seconds", "nexora_wan_circuit_binding_timestamp_seconds"
    _append_headers(lines, ((catalog, "Time of the current circuit catalog entry for Grafana search."), (binding, "Time of the current circuit to sampled interface association.")))
    observed_at = time.time()
    lines.append(_metric_line(catalog, observed_at, {"circuit_id": "__unset__", "circuit_label": "— 选择线路 —"}))
    labels_by_id, meta_by_id, endpoints_by_id = {}, {}, {}
    health_by_id = _wan_circuit_health_labels(conn)
    for row in rows:
        cid = row["circuit_id"]
        if cid not in labels_by_id:
            parts = [row[k] for k in ("link_name", "site_name", "circuit_number") if row[k]] + ([] if row["enabled"] else ["停用"])
            labels_by_id[cid] = re.sub(r'["\\\x00-\x1f]+', ' ', " · ".join(parts)).strip() or cid
            meta_by_id[cid] = { "site_name": _catalog_label_value(row["site_name"]), "provider": _catalog_label_value(row["provider"]), "service_type": _catalog_label_value(WAN_SERVICE_TYPE_LABELS.get(row["service_type"], row["service_type"])), "link_role": _catalog_label_value(WAN_LINK_ROLE_LABELS.get(row["link_role"], row["link_role"])), "health": health_by_id.get(cid, "未知") if row["enabled"] else "已停用", }
        if row["side"] in ("A", "Z"):
            managed = row["endpoint_type"] == "managed"
            endpoints_by_id.setdefault(cid, {})[row["side"]] = (row["device_name"] or row["endpoint_name"] or ("" if managed else "运营商侧"), row["interface_name"] if managed else "未纳管")
        if row["enabled"] and row["interface_id"] and row["asset_id"] and row["if_index"]:
            lines.append(_metric_line(binding, observed_at, { "circuit_id": cid, "side": row["side"], "tenant_id": row["tenant_id"], "asset_id": row["asset_id"], "interface_id": row["interface_id"], "ifIndex": str(row["if_index"]), "device_name": _catalog_label_value(row["device_name"]), "interface_name": _catalog_label_value(row["interface_name"]), }))
    counts = Counter(labels_by_id.values())
    for cid, display in labels_by_id.items():
        label = f"{display} · {cid[-8:]}" if counts[display] > 1 else display
        lines.append(_metric_line(catalog, observed_at, {"circuit_id": cid, "circuit_label": label, **meta_by_id[cid], **_endpoint_labels(endpoints_by_id.get(cid, {}))}))
def _collect_wan_circuit_probe_quality(lines: list[str], conn: Any) -> None:
    from services.wan_line_probe_service import _load_contexts
    try:
        current_contexts = _load_contexts(conn)
    except Exception:
        conn.rollback()
        raise
    contexts = [{k: ctx[k] for k in ("tenant_id", "link_id", "context_id")} for ctx in current_contexts if not ctx["tenant_mismatch"]]
    rows = _safe_query(conn, """SELECT c.link_id, c.context_id AS series_id, s.endpoint_side AS side, s.protocol AS source, s.target_name AS target, CASE WHEN s.protocol = 'ICMP_PING' THEN s.latency_ms END AS rtt_ms, CASE WHEN s.protocol <> 'ICMP_PING' THEN s.latency_ms END AS latency_ms, CASE WHEN s.protocol = 'ICMP_PING' THEN s.rtt_jitter_ms END AS jitter_ms FROM jsonb_to_recordset(?::jsonb) AS c(tenant_id TEXT, link_id TEXT, context_id TEXT) JOIN LATERAL ( SELECT protocol, endpoint_side, target_name, latency_ms, rtt_jitter_ms, success, execution_status FROM wan_line_probe_samples WHERE context_id = c.context_id AND tenant_id = c.tenant_id AND link_id = c.link_id AND scheduled_at BETWEEN CURRENT_TIMESTAMP - INTERVAL '150 seconds' AND CURRENT_TIMESTAMP ORDER BY scheduled_at DESC LIMIT 1 ) s ON s.success IS TRUE AND s.execution_status = 'completed' UNION ALL SELECT b.link_id, b.id, e.side, b.adapter, b.instance_id, s.rtt_ms, NULL, NULL FROM wan_nqa_bindings b JOIN wan_links l ON l.id = b.link_id AND l.tenant_id = b.tenant_id AND l.enabled IS TRUE AND l.archived_at IS NULL JOIN wan_link_endpoints e ON e.id = b.endpoint_id AND e.tenant_id = b.tenant_id AND e.link_id = b.link_id AND e.device_id = b.device_id AND e.measurement_binding_version = b.endpoint_version JOIN LATERAL ( SELECT rtt_ms, outcome FROM wan_nqa_samples WHERE binding_id = b.id AND generation = b.sample_generation AND sampled_at BETWEEN CURRENT_TIMESTAMP - INTERVAL '120 seconds' AND CURRENT_TIMESTAMP ORDER BY sampled_at DESC LIMIT 1 ) s ON s.outcome = 'reply' WHERE b.poll_status IN ('current', 'unchanged')""", (json.dumps(contexts),))
    if rows is None:
        return
    fields = ( ("rtt_ms", "ICMP round-trip time reported by platform probes or device NQA/IP SLA."), ("latency_ms", "Response time measured by a configured non-ICMP circuit probe."), ("jitter_ms", "RTT jitter reported by a configured circuit ICMP probe."), )
    _append_headers(lines, tuple((f"nexora_wan_circuit_probe_{f}", d) for f, d in fields))
    for row in rows:
        labels = {"circuit_id": row["link_id"], **{k: row[k] for k in ("series_id", "side", "source", "target")}}
        for field, _ in fields:
            if row[field] is not None:
                lines.append(_metric_line(f"nexora_wan_circuit_probe_{field}", row[field], labels))
def _collect_wan(lines: list[str], conn: Any, cutoffs: dict[str, str]) -> None:
    sample_table = "wan_link_samples_1m_partitioned" if _USE_PG else "wan_link_samples_1m"
    _emit_bucket_query( lines, conn, "nexora_wan_links_by_health_status", "Aggregate enabled WAN link interface health state counts.", "SELECT LOWER(COALESCE(s.health_status, 'unknown')) AS status, COUNT(*) AS link_count " "FROM wan_link_current_status s JOIN wan_links l ON l.id = s.link_id WHERE l.enabled = TRUE GROUP BY 1", "status", _WAN_HEALTH_STATES, "link_count", )
    modes = _safe_query(conn, """SELECT managed, COUNT(*) AS link_count FROM ( SELECT l.id, COUNT(e.id) FILTER (WHERE e.endpoint_type = 'managed') AS managed FROM wan_links l LEFT JOIN wan_link_endpoints e ON e.link_id = l.id AND e.tenant_id = l.tenant_id WHERE l.enabled IS TRUE GROUP BY l.id ) circuits GROUP BY managed""")
    if modes is not None:
        name = "nexora_wan_enabled_links_by_monitoring_mode"
        _append_header(lines, name, "Enabled circuits by number of managed endpoints.")
        counts = {int(r["managed"]): r["link_count"] for r in modes}
        for managed, mode in ((0, "probe_only"), (1, "single_endpoint"), (2, "dual_endpoint")):
            lines.append(_metric_line(name, counts.get(managed, 0), {"mode": mode}))
    outage_rows = _safe_query(conn, """SELECT c.oper_status, c.admin_status, c.collection_status, c.consecutive_down_count, c.sampled_at, l.collection_interval_sec FROM wan_link_current_status c JOIN wan_links l ON l.id = c.link_id WHERE l.enabled = TRUE""")
    if outage_rows is not None:
        active_down, outage_seconds, now_utc = 0, [], datetime.now(timezone.utc)
        for row in outage_rows:
            if str(_row_value(row, "collection_status", 2, "") or "").lower() != "success" or str(_row_value(row, "admin_status", 1, "") or "").lower() not in {"up", "1"} or str(_row_value(row, "oper_status", 0, "") or "").lower() not in {"down", "2"}:
                continue
            if (sampled_at := _parse_utc(_row_value(row, "sampled_at", 4))) is None:
                continue
            interval = max(1, _row_int(row, "collection_interval_sec", 5) or 60)
            if max(0.0, (now_utc - sampled_at).total_seconds()) <= max(interval * 2, 180):
                active_down += 1
                outage_seconds.append(float(max(1, _row_int(row, "consecutive_down_count", 3)) * interval))
        _emit_gauge(lines, "nexora_wan_interface_active_down_links", "Enabled WAN interfaces with a fresh successful sample reporting admin-up and oper-down.", active_down)
        _emit_gauge(lines, "nexora_wan_interface_continuous_down_estimate_max_seconds", "Maximum estimated continuous WAN interface outage based on consecutive down samples and collection interval.", max(outage_seconds, default=0))
    if (zero_rows := _safe_query(conn, "SELECT COUNT(DISTINCT e.link_id) AS active_link_count FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id WHERE l.enabled = TRUE AND e.metric = 'zero_traffic' AND e.status IN ('firing', 'acknowledged')")) is not None:
        _emit_gauge(lines, "nexora_wan_zero_traffic_alert_links", "Count of enabled WAN circuits with an active zero-traffic alert; aggregate only, without circuit identifiers.", _numeric(_row_value(zero_rows[0] if zero_rows else {}, "active_link_count", 0, 0), 0))
    metric_names = {"samples": "nexora_wan_interface_samples", "collection_success": "nexora_wan_interface_collection_success_ratio", "oper_up": "nexora_wan_interface_oper_up_ratio", "download": "nexora_wan_interface_avg_download_bps", "upload": "nexora_wan_interface_avg_upload_bps", "errors": "nexora_wan_interface_errors_total", "discards": "nexora_wan_interface_discards_total"}
    family_lines: list[str] = []
    _append_headers(family_lines, tuple((n, f"Aggregate enabled WAN interface {k} over the rolling window.") for k, n in metric_names.items()))
    sql = f"""SELECT COUNT(*) AS sample_count, SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN 1 ELSE 0 END) AS collected_count, SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' AND LOWER(COALESCE(s.admin_status, '')) IN ('up', '1') THEN 1 ELSE 0 END) AS admin_up_count, SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' AND LOWER(COALESCE(s.admin_status, '')) IN ('up', '1') AND LOWER(COALESCE(s.oper_status, '')) IN ('up', '1') THEN 1 ELSE 0 END) AS oper_up_count, AVG(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN s.download_bps END) AS avg_download_bps, AVG(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN s.upload_bps END) AS avg_upload_bps, SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN COALESCE(s.in_error_delta, 0) + COALESCE(s.out_error_delta, 0) ELSE 0 END) AS errors_total, SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN COALESCE(s.in_discard_delta, 0) + COALESCE(s.out_discard_delta, 0) ELSE 0 END) AS discards_total FROM {sample_table} s WHERE s.sampled_at >= ? AND EXISTS (SELECT 1 FROM wan_links l WHERE l.id = s.link_id AND l.enabled = TRUE)"""
    for window in ("1h", "24h"):
        if (rows := _safe_query(conn, sql, (cutoffs[window],))) is None:
            return
        if not (row := rows[0] if rows else None):
            continue
        labels = {"window": window}
        sc, cc, au, ou = _row_int(row, "sample_count", 0), _row_int(row, "collected_count", 1), _row_int(row, "admin_up_count", 2), _row_int(row, "oper_up_count", 3)
        family_lines.append(_metric_line(metric_names["samples"], sc, labels))
        if sc: family_lines.append(_metric_line(metric_names["collection_success"], cc / sc, labels))
        if au: family_lines.append(_metric_line(metric_names["oper_up"], ou / au, labels))
        for k, col, idx in (("download", "avg_download_bps", 4), ("upload", "avg_upload_bps", 5), ("errors", "errors_total", 6), ("discards", "discards_total", 7)):
            if (val := _row_value(row, col, idx)) is not None:
                family_lines.append(_metric_line(metric_names[k], _numeric(val), labels))
    lines.extend(family_lines)
def _collect_alerts(lines: list[str], conn: Any, cutoff_24h: str, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    _emit_bucket_query(lines, conn, "nexora_alert_open_events", "Currently open aggregate alert events by normalized severity.", f"SELECT {_severity_case('severity')} AS severity, COUNT(*) AS event_count FROM alert_events WHERE resolved_at IS NULL AND COALESCE(workflow_status, 'open') <> 'suppressed' GROUP BY 1", "severity", _ALERT_SEVERITIES, "event_count")
    for name, col in (("nexora_alert_events_created_24h", "created_at"), ("nexora_alert_events_acknowledged_24h", "ack_at"), ("nexora_alert_events_resolved_24h", "resolved_at")):
        _emit_scalar_query(lines, conn, name, f"Aggregate alert events with {col} in the last 24 hours.", f"SELECT COUNT(*) FROM alert_events WHERE {col} IS NOT NULL AND {col} >= ?", (cutoff_24h,))
    if (open_dur_rows := _safe_query(conn, "SELECT created_at\n              FROM alert_events WHERE resolved_at IS NULL AND COALESCE(workflow_status, 'open') <> 'suppressed'")) is not None:
        durations = _duration_values(open_dur_rows, now, "created_at")
        _emit_gauge(lines, "nexora_alert_open_duration_oldest_seconds", "Age in seconds of the oldest currently open, non-suppressed alert.", max(durations, default=0))
        _emit_gauge(lines, "nexora_alert_open_duration_p95_seconds", "95th percentile age in seconds of currently open, non-suppressed alerts.", _percentile(durations, 0.95) or 0)
    for col, dur_name, samp_name, p95_name in (("ack_at", "nexora_alert_mtta_seconds_24h", "nexora_alert_mtta_samples_24h", "nexora_alert_mtta_p95_seconds_24h"), ("resolved_at", "nexora_alert_mttr_seconds_24h", "nexora_alert_mttr_samples_24h", "nexora_alert_mttr_p95_seconds_24h")):
        if (rows := _safe_query(conn, f"SELECT created_at, {col} FROM alert_events WHERE {col} IS NOT NULL AND {col} >= ? AND created_at IS NOT NULL", (cutoff_24h,))) is None:
            continue
        durations = _duration_values(rows, now, "created_at", col)
        _emit_gauge(lines, samp_name, f"Number of alert events used to calculate {dur_name}.", len(durations))
        if durations:
            _emit_gauge(lines, dur_name, f"Mean seconds from alert creation to {col} in the last 24 hours.", sum(durations) / len(durations))
            _emit_gauge(lines, p95_name, f"95th percentile seconds from alert creation to {col} in the last 24 hours.", _percentile(durations, 0.95) or 0)
    _emit_scalar_query(lines, conn, "nexora_alert_duplicate_open_events", "Extra unresolved alert rows beyond one per dedupe key, excluding suppressed alerts.", "SELECT COALESCE(SUM(duplicate_count - 1), 0) FROM (SELECT COUNT(*) AS duplicate_count FROM alert_events WHERE resolved_at IS NULL AND COALESCE(workflow_status, 'open') <> 'suppressed' GROUP BY dedupe_key HAVING COUNT(*) > 1) duplicate_groups")
_OUTBOX_BACKLOG_SPECS = (
    ("pending_count", 1, "nexora_alert_outbox_backlog_items", "Pending alert outbox items by fixed priority."),
    ("oldest_pending_age_seconds", 2, "nexora_alert_outbox_oldest_pending_age_seconds", "Age of the oldest pending alert intent by fixed priority."),
    ("unpublished_count", 3, "nexora_alert_outbox_unpublished_items", "Pending alert deliveries not yet confirmed published for the current generation."),
    ("expired_publish_lease_count", 4, "nexora_alert_outbox_expired_publish_leases", "Pending alert deliveries whose PostgreSQL broker-publish lease expired."),
    ("expired_execution_lease_count", 5, "nexora_alert_outbox_expired_execution_leases", "Processing alert deliveries whose PostgreSQL execution lease expired."),
    ("oldest_processing_age_seconds", 6, "nexora_alert_outbox_oldest_processing_age_seconds", "Age of the oldest currently processing alert delivery."),
)
def _collect_delivery(lines: list[str], conn: Any, cutoff_24h: str) -> None:
    attempts_name = "nexora_alert_delivery_attempts_24h"
    if (attempts_rows := _safe_query(conn, f"SELECT {_allowlist_case('channel', _DELIVERY_CHANNELS)} AS channel, {_allowlist_case('status', _DELIVERY_STATUSES)} AS status, COUNT(*) AS item_count FROM alert_delivery_attempts WHERE created_at >= ? GROUP BY 1, 2", (cutoff_24h,))) is not None:
        _append_header(lines, attempts_name, "Aggregate alert delivery attempts created in the last 24 hours.")
        counts = {(c, s): 0 for c in _DELIVERY_CHANNELS for s in _DELIVERY_STATUSES}
        for row in attempts_rows:
            ch = str(_row_value(row, "channel", 0, "unknown") or "unknown").lower()
            st = str(_row_value(row, "status", 1, "unknown") or "unknown").lower()
            counts[(ch if ch in _DELIVERY_CHANNELS else "unknown", st if st in _DELIVERY_STATUSES else "unknown")] += _row_int(row, "item_count", 2)
        lines.extend(_metric_line(attempts_name, counts[(ch, st)], {"channel": ch, "status": st}) for ch in _DELIVERY_CHANNELS for st in _DELIVERY_STATUSES)
    _emit_scalar_query(lines, conn, "nexora_alert_retried_deliveries_24h", "Alert delivery IDs with more than one recorded attempt in the last 24 hours.", "SELECT COUNT(*) FROM (SELECT delivery_id FROM alert_delivery_attempts WHERE created_at >= ? GROUP BY delivery_id HAVING COUNT(*) > 1) retried_deliveries", (cutoff_24h,))
    _emit_bucket_query(lines, conn, "nexora_alert_outbox_items", "Aggregate alert delivery outbox items by normalized status.", f"SELECT {_allowlist_case('status', _OUTBOX_STATUSES)} AS status, COUNT(*) AS item_count FROM alert_delivery_outbox GROUP BY 1", "status", _OUTBOX_STATUSES, "item_count")
    if (backlog_rows := _safe_query(conn, """SELECT CASE WHEN priority IN ('critical', 'normal') THEN priority ELSE 'unknown' END AS priority, COUNT(*) FILTER (WHERE status = 'pending') AS pending_count, COALESCE(MAX(GREATEST(EXTRACT(EPOCH FROM (clock_timestamp() - created_at)), 0)) FILTER (WHERE status = 'pending'), 0) AS oldest_pending_age_seconds, COUNT(*) FILTER (WHERE status = 'pending' AND (published_generation < dispatch_generation OR published_at IS NULL)) AS unpublished_count, COUNT(*) FILTER (WHERE status = 'pending' AND publish_lease_until IS NOT NULL AND publish_lease_until <= clock_timestamp()) AS expired_publish_lease_count, COUNT(*) FILTER (WHERE status = 'processing' AND lease_until <= clock_timestamp()) AS expired_execution_lease_count, COALESCE(MAX(GREATEST(EXTRACT(EPOCH FROM (clock_timestamp() - updated_at)), 0)) FILTER (WHERE status = 'processing'), 0) AS oldest_processing_age_seconds FROM alert_delivery_outbox WHERE status IN ('pending', 'processing') GROUP BY 1""")) is not None:
        _append_headers(lines, tuple((n, h) for _, _, n, h in _OUTBOX_BACKLOG_SPECS))
        counts = {p: {k: 0.0 if "age" in k else 0 for k, _, _, _ in _OUTBOX_BACKLOG_SPECS} for p in ("critical", "normal", "unknown")}
        for row in backlog_rows:
            p = str(_row_value(row, "priority", 0, "unknown") or "unknown").lower()
            item = counts[p if p in counts else "unknown"]
            for k, idx, _, _ in _OUTBOX_BACKLOG_SPECS:
                item[k] = max(0.0, _numeric(_row_value(row, k, idx, 0), 0)) if "age" in k else _row_int(row, k, idx)
        lines.extend(_metric_line(metric_name, item[k], {"priority": p}) for p, item in counts.items() for k, _, metric_name, _ in _OUTBOX_BACKLOG_SPECS)
def _hardware_stale_after_seconds(sensor: dict[str, Any]) -> float:
    from services.snmp_hardware_poller_service import hardware_stale_after_seconds
    return hardware_stale_after_seconds(sensor)
def _collect_hardware(lines: list[str], conn: Any, now: datetime) -> dict[str, Any]:
    from services.librenms_source_policy import hardware_sensor_trust_cache_key, is_trusted_hardware_sensor
    from services.snmp_hardware_inventory_service import list_hardware_metric_rows, render_hardware_metrics
    from services.snmp_hardware_poller_service import DISCOVERY_VERSION
    timings: dict[str, float] = {}
    rows = list_hardware_metric_rows(conn, timings=timings, collection_version=DISCOVERY_VERSION)
    prep_start, by_device, trust_cache, trust_hits, trust_misses, trust_sec = time.perf_counter(), {}, {}, 0, 0, 0.0
    for row in rows:
        t0, tkey = time.perf_counter(), hardware_sensor_trust_cache_key(row)
        if (trusted := trust_cache.get(tkey)) is None:
            trusted = trust_cache[tkey] = is_trusted_hardware_sensor(row)
            trust_misses += 1
        else:
            trust_hits += 1
        trust_sec += time.perf_counter() - t0
        if not trusted or not (device_id := str(row.get("device_id") or "")):
            continue
        by_device.setdefault(device_id, ({"tenant_id": row.get("tenant_id"), "asset_id": row.get("asset_id") or device_id, "device_id": device_id, **{k: row.get(k) for k in ("hostname", "site_name", "vendor", "platform", "role")}}, []))
        sensor = row
        if (last_success := _parse_utc(row.get("last_success"))) is not None:
            age = max(0.0, (now - last_success).total_seconds())
            sensor = {**row, "stale_age_seconds": age}
            if str(row.get("last_quality") or "").casefold() == "good" and age > _hardware_stale_after_seconds(row):
                sensor["last_quality"] = "stale"
        by_device[device_id][1].append(sensor)
    timings["source_validation_ms"], timings["group_and_stale_ms"] = trust_sec * 1000, (time.perf_counter() - prep_start) * 1000
    render_start, seen_headers, render_errors = time.perf_counter(), set(), 0
    for device_id in sorted(by_device):
        labels, sensors = by_device[device_id]
        try:
            rendered = render_hardware_metrics(sensors, labels)
        except Exception as exc:
            logger.warning("Grafana hardware renderer failed for device %s (%s)", device_id, type(exc).__name__)
            render_errors += 1
            continue
        for line in rendered.splitlines():
            if line.startswith(("# HELP ", "# TYPE ")):
                parts = line.split(" ", 3)
                key = (parts[1], parts[2]) if len(parts) >= 3 else (line, "")
                if key in seen_headers:
                    continue
                seen_headers.add(key)
            lines.append(line)
    timings["device_render_ms"] = (time.perf_counter() - render_start) * 1000
    cap_q_start = time.perf_counter()
    capability_rows = _safe_query(conn, """SELECT c.tenant_id, c.asset_id, c.device_id, d.hostname, COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), NULLIF(d.site, ''), '') AS site_name, d.vendor, d.platform, d.role, c.source_type, c.component_class, c.last_status, c.coverage_complete, c.active_sensor_count, c.last_discovered_count, c.reason, c.reason_code, c.rule_version, c.discovery_version, c.artifact_version, c.last_success_at FROM snmp_hardware_capabilities c JOIN devices d ON d.id = c.device_id LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE (c.discovery_version = ? OR ( NOT EXISTS (SELECT 1 FROM snmp_hardware_capabilities cv_cur WHERE cv_cur.device_id = c.device_id AND cv_cur.discovery_version = ? AND cv_cur.last_status IN ('success', 'partial', 'not_found')) AND NOT EXISTS (SELECT 1 FROM snmp_hardware_sensors cv_sensor WHERE cv_sensor.device_id = c.device_id AND cv_sensor.metadata_json->>'collection_version' = ? AND cv_sensor.lifecycle_status <> 'retired') )) AND c.source_type IN ('librenms_rule', 'librenms_os_rule', 'librenms_mib_rule', 'standard_mib_fallback') ORDER BY c.device_id, c.component_class, c.source_type""", (DISCOVERY_VERSION, DISCOVERY_VERSION, DISCOVERY_VERSION))
    timings["capability_query_ms"] = (time.perf_counter() - cap_q_start) * 1000
    if capability_rows is None:
        raise RuntimeError("hardware capability inventory query failed")
    cap_r_start = time.perf_counter()
    _append_headers(lines, (
        ("nexora_hw_capability_status", "Last discovery status for one hardware source and component category."),
        ("nexora_hw_capability_active_sensor_count", "Number of currently active discovered sensors in one hardware category."),
        ("nexora_hw_capability_last_discovered_count", "Number of sensors in the latest accepted hardware discovery for one category."),
        ("nexora_hw_capability_info", "Hardware capability versions and the last discovery reason code."),
        ("nexora_hw_capability_last_success_timestamp_seconds", "Unix timestamp of the last complete successful hardware category discovery."),
    ))
    id_keys = ("tenant_id", "asset_id", "device_id", "hostname", "site_name", "vendor", "platform", "role", "source_type", "component_class")
    allowed_statuses = {"success", "partial", "failed", "unsupported", "not_found"}
    for row in capability_rows:
        status = str(_row_value(row, "last_status", 10, "unknown") or "unknown").casefold()
        id_labels = {k: _row_value(row, k, i) for i, k in enumerate(id_keys)}
        id_labels["asset_id"] = id_labels["asset_id"] or id_labels["device_id"]
        labels = {**id_labels, "status": status if status in allowed_statuses else "unknown", "coverage_complete": str(bool(_row_value(row, "coverage_complete", 11))).lower()}
        reason_code = str(_row_value(row, "reason_code", 15, "") or "")
        info_labels = {**labels, "reason_code": reason_code, **{k: str(_row_value(row, k, i, "") or "") for i, k in ((16, "rule_version"), (17, "discovery_version"), (18, "artifact_version"))}}
        lines.extend((
            _metric_line("nexora_hw_capability_status", 1, {**labels, "reason_code": reason_code}),
            _metric_line("nexora_hw_capability_active_sensor_count", max(0, _row_int(row, "active_sensor_count", 12)), id_labels),
            _metric_line("nexora_hw_capability_last_discovered_count", max(0, _row_int(row, "last_discovered_count", 13)), id_labels),
            _metric_line("nexora_hw_capability_info", 1, info_labels),
        ))
        if (succ := _parse_utc(_row_value(row, "last_success_at", 19))) is not None:
            lines.append(_metric_line("nexora_hw_capability_last_success_timestamp_seconds", succ.timestamp(), id_labels))
    _emit_gauge(lines, "nexora_hw_sensor_render_errors", "Number of devices whose hardware metrics could not be rendered during this scrape.", render_errors)
    timings["capability_render_ms"] = (time.perf_counter() - cap_r_start) * 1000
    return {**timings, "sensor_rows": len(rows), "device_count": len(by_device), "capability_rows": len(capability_rows), "render_errors": render_errors, "trust_cache_hits": trust_hits, "trust_cache_misses": trust_misses}
@router.get("/metrics", include_in_schema=False)
def grafana_metrics() -> Response:
    return _cached_scrape_response("metrics", _build_grafana_metrics)

@router.get("/internal/collector-metrics", include_in_schema=False)
def collector_process_metrics() -> Response:
    """DB-free, cache-free process-local collector and limiter metrics."""
    from services.network_access_limiter import get_network_access_limiter
    from services.snmp_observability import render_snmp_observability_metrics
    run_sched = os.environ.get("RUN_SCHEDULER", "1").strip().lower() in {"1", "true", "yes", "on"}
    role = "scheduler" if run_sched else "web"
    lines = [
        "# HELP nexora_collector_process_info Role of the process exporting local collector metrics.",
        "# TYPE nexora_collector_process_info gauge",
        f'nexora_collector_process_info{{role="{role}"}} 1',
        *render_snmp_observability_metrics(get_network_access_limiter().snapshot()),
    ]
    body = "\n".join(ln for ln in lines if ln) + "\n"
    return Response(content=body.encode("utf-8"), status_code=200, media_type="text/plain; version=0.0.4; charset=utf-8")
def _collect_wan_endpoint_metrics(lines: list[str], conn) -> None:
    from services.wan_link_service import endpoint_packet_rates
    rows = _safe_query(conn, """SELECT DISTINCT ON (e.tenant_id, i.id) e.tenant_id, COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, e.if_index, i.id AS interface_id, e.side, e.measurement_scope, s.admin_status, s.oper_status, s.collection_status, s.counter_orientation, s.download_bps, s.upload_bps, s.download_util_pct, s.upload_util_pct, s.sampled_at, EXTRACT(EPOCH FROM s.sampled_at) AS sampled_timestamp, GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) AS max_gap, s.device_uptime_cs, s.counter_discontinuity_time, s.in_errors, s.out_errors, s.in_discards, s.out_discards, p.sampled_at AS prev_sampled_at, p.collection_status AS prev_collection_status, p.device_uptime_cs AS prev_device_uptime_cs, p.counter_discontinuity_time AS prev_counter_discontinuity_time, p.in_errors AS prev_in_errors, p.out_errors AS prev_out_errors, p.in_discards AS prev_in_discards, p.out_discards AS prev_out_discards, s.sampled_at BETWEEN CURRENT_TIMESTAMP - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second' AND CURRENT_TIMESTAMP AS fresh FROM wan_link_endpoints e JOIN wan_links l ON l.id = e.link_id AND l.tenant_id = e.tenant_id AND l.enabled JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id AND d.snmp_collection_enabled JOIN interfaces i ON i.id = e.interface_id AND i.device_id = e.device_id AND i.if_index = e.if_index JOIN LATERAL (SELECT s.* FROM wan_endpoint_samples s WHERE s.link_id = e.link_id AND s.tenant_id = e.tenant_id AND s.side = e.side AND s.endpoint_id = e.id AND s.measurement_binding_version = e.measurement_binding_version ORDER BY s.sampled_at DESC LIMIT 1) s ON TRUE LEFT JOIN LATERAL (SELECT p.sampled_at, p.collection_status, p.device_uptime_cs, p.counter_discontinuity_time, p.in_errors, p.out_errors, p.in_discards, p.out_discards FROM wan_endpoint_samples p WHERE p.link_id = e.link_id AND p.tenant_id = e.tenant_id AND p.side = e.side AND p.endpoint_id = e.id AND p.measurement_binding_version = e.measurement_binding_version AND p.sampled_at < s.sampled_at ORDER BY p.sampled_at DESC LIMIT 1) p ON TRUE WHERE e.endpoint_type = 'managed' AND s.sampled_at <= CURRENT_TIMESTAMP ORDER BY e.tenant_id, i.id, s.sampled_at DESC, e.id""")
    if rows is None:
        return
    _append_headers(lines, (
        ("nexora_wan_endpoint_port_bps", "WAN endpoint interface ingress or egress rate in bits per second."),
        ("nexora_wan_endpoint_port_up", "WAN endpoint interface state, 1 up and 0 explicitly down."),
        ("nexora_wan_endpoint_last_sample_timestamp_seconds", "Timestamp of the latest sample for the current WAN endpoint binding."),
        ("nexora_wan_endpoint_contract_utilization_percent", "Contract utilization percent for a dedicated A endpoint only."),
        ("nexora_wan_endpoint_packet_rate", "Current interface error or discard rate in packets per second."),
    ))
    totals: dict[str, float] = {}
    prev_fields = ("sampled_at", "collection_status", "device_uptime_cs", "counter_discontinuity_time", "in_errors", "out_errors", "in_discards", "out_discards")
    for s in rows:
        labels = {"tenant_id": s["tenant_id"], "asset_id": s["asset_id"], "interface_id": s["interface_id"], "ifIndex": str(s["if_index"])}
        lines.append(_metric_line("nexora_wan_endpoint_last_sample_timestamp_seconds", s["sampled_timestamp"], labels))
        if not s["fresh"] or s["collection_status"] != "success":
            continue
        admin, oper = str(s["admin_status"]).lower().replace(" ", "_").replace("-", "_"), s["oper_status"]
        if admin in {"down", "administratively_down"} or oper == "down":
            lines.append(_metric_line("nexora_wan_endpoint_port_up", 0, labels))
        elif admin in {"up", "1"} and oper in {"up", "1"}:
            lines.append(_metric_line("nexora_wan_endpoint_port_up", 1, labels))
        ingress, egress = (s["upload_bps"], s["download_bps"]) if s["counter_orientation"] == "reversed" else (s["download_bps"], s["upload_bps"])
        for direction, rate in (("in", ingress), ("out", egress)):
            if rate is not None:
                lines.append(_metric_line("nexora_wan_endpoint_port_bps", rate, {**labels, "direction": direction}))
        if s["side"] == "A" and s["measurement_scope"] == "dedicated":
            for direction, rate in (("a_to_z", egress), ("z_to_a", ingress)):
                if rate is not None:
                    totals[direction] = totals.get(direction, 0) + float(rate)
            for direction in ("download", "upload"):
                if s[f"{direction}_util_pct"] is not None:
                    lines.append(_metric_line("nexora_wan_endpoint_contract_utilization_percent", s[f"{direction}_util_pct"], {**labels, "direction": direction}))
        previous = {f: s[f"prev_{f}"] for f in prev_fields} if s["prev_sampled_at"] else None
        rates = endpoint_packet_rates(s, previous, s["max_gap"])
        for direction in ("in", "out"):
            for kind in ("error", "discard"):
                if (rate := rates.get(f"{direction}_{kind}_rate")) is not None:
                    lines.append(_metric_line("nexora_wan_endpoint_packet_rate", rate, {**labels, "direction": direction, "kind": kind}))
    _append_header(lines, "nexora_wan_dedicated_a_port_traffic_bps", "Traffic for fresh dedicated A ports, each physical interface counted once.")
    for direction, total in totals.items():
        lines.append(_metric_line("nexora_wan_dedicated_a_port_traffic_bps", total, {"direction": direction}))
def _collect_interface_capacity(lines: list[str], conn, now: datetime) -> None:
    from services.interface_carrier_capacity import ( MEMBER_SPEED_METRIC_NAME, MEMBER_SPEED_UNKNOWN_METRIC_NAME, METRIC_NAME, REASON_METRIC_NAME, REFRESH_INTERVAL_MINUTES, SNAPSHOT_DOMAIN, )
    cutoff = (now - timedelta(minutes=REFRESH_INTERVAL_MINUTES * 2)).replace(microsecond=0).isoformat()
    rows = _safe_query(conn, """SELECT COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') AS tenant_id, COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, d.ip_address, s.metadata_json FROM cmdb_collection_snapshots s JOIN devices d ON d.id = s.device_id WHERE s.domain = ? AND s.attempt_status = 'success' AND s.transport = 'snmp' AND s.observed_at >= ? AND s.record_count > 0 AND d.snmp_collection_enabled AND LOWER(d.status) = 'online'""", (SNAPSHOT_DOMAIN, cutoff))
    if rows is None:
        return
    _append_headers(lines, ( (METRIC_NAME, "Observed shared aggregate capacity for a VLAN interface in bits per second."), (REASON_METRIC_NAME, "Reason why a VLAN interface has no verified carrier capacity."), (MEMBER_SPEED_METRIC_NAME, "SNMP interface speed in bits per second for an observed carrier member."), (MEMBER_SPEED_UNKNOWN_METRIC_NAME, "Observed carrier member without a reported speed."), ))
    for snap in rows:
        meta = json.loads(snap["metadata_json"])
        if meta["device_ip"] != str(snap["ip_address"] or ""):
            continue
        for cap in meta["capacities"]:
            identity = {"tenant_id": snap["tenant_id"], "asset_id": snap["asset_id"], "ifIndex": str(cap["if_index"]), "ifName": cap["interface_name"]}
            if "reason" in cap:
                lines.append(_metric_line(REASON_METRIC_NAME, 1, {**identity, "capacity_status": cap["reason"]}))
            else:
                lines.append(_metric_line(METRIC_NAME, cap["capacity_bps"], {**identity, "carrier_ifName": cap["carrier_ifName"]}))
            for m in cap.get("members", []):
                spd = m["speed_bps"]
                lines.append(_metric_line( MEMBER_SPEED_METRIC_NAME if spd is not None else MEMBER_SPEED_UNKNOWN_METRIC_NAME, spd if spd is not None else 1, {**identity, "carrier_ifName": cap["carrier_ifName"], "member_ifName": m["member_ifName"], "member_state": m["state"]}, ))
def _collect_wan_probe_queue(lines: list[str], conn, cutoff: str) -> None:
    rows = _safe_query(conn, """SELECT state, COUNT(*) AS task_count, MAX(EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - ready_at))) FILTER (WHERE state = 'pending' AND ready_at <= CURRENT_TIMESTAMP) AS oldest_seconds, PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (finished_at - started_at))) FILTER (WHERE state = 'completed' AND started_at IS NOT NULL) AS execution_seconds, PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (finished_at - started_at))) FILTER (WHERE state = 'completed' AND started_at IS NOT NULL) AS execution_p99, PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (started_at - ready_at))) FILTER (WHERE state = 'completed' AND started_at >= ready_at) AS schedule_wait_p95 FROM wan_probe_queue_tasks WHERE scheduled_at >= ? OR state IN ('pending', 'running') GROUP BY state""", (cutoff,))
    if rows is None:
        return
    by_state = {r["state"]: r for r in rows}
    _append_header(lines, "nexora_wan_probe_queue_tasks", "WAN probe queue tasks in the last hour, plus outstanding tasks.")
    for st in ("pending", "running", "completed", "expired"):
        lines.append(_metric_line("nexora_wan_probe_queue_tasks", by_state[st]["task_count"] if st in by_state else 0, {"state": st}))
    oldest = by_state.get("pending")
    _append_header(lines, "nexora_wan_probe_queue_oldest_ready_seconds", "Age of the oldest runnable WAN probe task.")
    lines.append(_metric_line("nexora_wan_probe_queue_oldest_ready_seconds", oldest["oldest_seconds"] or 0 if oldest else 0))
    completed = by_state.get("completed")
    if completed:
        for metric, col, desc in (
            ("nexora_wan_probe_execution_p95_seconds", "execution_seconds", "WAN probe execution and persistence P95 in the last hour."),
            ("nexora_wan_probe_execution_p99_seconds", "execution_p99", "WAN probe execution and persistence P99 in the last hour."),
            ("nexora_wan_probe_schedule_wait_p95_seconds", "schedule_wait_p95", "WAN probe P95 time between eligibility and start in the last hour."),
        ):
            if completed[col] is not None:
                _emit_gauge(lines, metric, desc, completed[col])
    if (errors := _safe_query(conn, """SELECT error_type, CASE WHEN execution_status = 'completed' AND success IS TRUE THEN 'reply' WHEN execution_status = 'completed' AND success IS FALSE AND sent_count > 0 AND received_count = 0 THEN 'no_reply' WHEN execution_status IN ('skipped', 'unsupported') THEN execution_status ELSE 'unknown_or_error' END AS outcome, COUNT(*) AS amount FROM wan_line_probe_samples WHERE scheduled_at >= ? AND protocol = 'ICMP_PING' GROUP BY 1, 2""", (cutoff,))) is not None:
        by_error: dict[str, int] = {}
        by_outcome: dict[str, int] = {}
        for row in errors:
            by_error[row["error_type"]] = by_error.get(row["error_type"], 0) + row["amount"]
            by_outcome[row["outcome"]] = by_outcome.get(row["outcome"], 0) + row["amount"]
        _append_header(lines, "nexora_wan_icmp_execution_errors", "ICMP monitoring capability failures in the last hour.")
        lines.extend(_metric_line("nexora_wan_icmp_execution_errors", by_error.get(r, 0), {"reason": r.lower()}) for r in ("ICMP_TOOL_MISSING", "ICMP_PERMISSION_DENIED", "ICMP_EXECUTION_TIMEOUT", "NETWORK_UNREACHABLE", "SOURCE_BIND_UNSUPPORTED", "VRF_UNSUPPORTED", "VRF_UNAVAILABLE"))
        _append_header(lines, "nexora_wan_icmp_probe_outcomes", "Measured ICMP outcomes and separate execution states in the last hour.")
        lines.extend(_metric_line("nexora_wan_icmp_probe_outcomes", by_outcome.get(o, 0), {"outcome": o}) for o in ("reply", "no_reply", "skipped", "unsupported", "unknown_or_error"))
def _collect_wan_nqa(lines: list[str], conn) -> None:
    if (rows := _safe_query(conn, """SELECT b.adapter, COUNT(*) AS configured, COUNT(*) FILTER ( WHERE e.device_id = b.device_id AND e.measurement_binding_version = b.endpoint_version AND b.poll_status IN ('current', 'unchanged') AND s.sampled_at BETWEEN CURRENT_TIMESTAMP - INTERVAL '120 seconds' AND CURRENT_TIMESTAMP ) AS fresh FROM wan_nqa_bindings b JOIN wan_link_endpoints e ON e.id = b.endpoint_id JOIN wan_links l ON l.id = b.link_id AND l.enabled IS TRUE LEFT JOIN LATERAL (SELECT sampled_at FROM wan_nqa_samples WHERE binding_id = b.id AND generation = b.sample_generation ORDER BY sampled_at DESC LIMIT 1) s ON TRUE GROUP BY b.adapter""")) is None:
        return
    metric, by_adapter = "nexora_wan_nqa_instances", {r["adapter"]: r for r in rows}
    _append_header(lines, metric, "Existing WAN NQA or IP SLA instances and fresh observations.")
    lines.extend(_metric_line(metric, by_adapter[a][st] if a in by_adapter else 0, {"adapter": a, "status": st}) for a in ("huawei_icmp", "h3c_icmp", "cisco_echo") for st in ("configured", "fresh"))
def _build_grafana_metrics() -> tuple[bytes, int, str]:
    now = datetime.now(timezone.utc)
    cutoffs = {"1h": (now - timedelta(hours=1)).replace(microsecond=0).isoformat(), "24h": (now - timedelta(hours=24)).replace(microsecond=0).isoformat()}
    lines, database_available, conn = [], 0, None
    source_states = {s: {"query_count": 0, "successful_query_count": 0, "error_category": None, "duration_seconds": 0.0, "up": 0} for s in _METRICS_SOURCE_NAMES}
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1").fetchone()
        database_available = 1
        collectors = (
            ("outbound", lambda: _collect_outbound(lines, conn, cutoffs)),
            ("outbound_protocols", lambda: _collect_outbound_protocols(lines, conn, cutoffs)),
            ("wan", lambda: _collect_wan(lines, conn, cutoffs)),
            ("wan_overview", lambda: _collect_wan_overview(lines, conn)),
            ("wan_probe_quality", lambda: _collect_wan_circuit_probe_quality(lines, conn)),
            ("wan_endpoints", lambda: _collect_wan_endpoint_metrics(lines, conn)),
            ("wan_probe_queue", lambda: _collect_wan_probe_queue(lines, conn, cutoffs["1h"])),
            ("wan_nqa", lambda: _collect_wan_nqa(lines, conn)),
            ("alerts", lambda: _collect_alerts(lines, conn, cutoffs["24h"], now=now)),
            ("delivery", lambda: _collect_delivery(lines, conn, cutoffs["24h"])),
            ("interface_capacity", lambda: _collect_interface_capacity(lines, conn, now)),
        )
        for source, collect in collectors:
            source_states[source] = _collect_metric_source(source, collect)
    except Exception as exc:
        logger.warning("Grafana metrics database unavailable (%s)", type(exc).__name__)
        cat = _metric_query_error_category(exc)
        for st in source_states.values():
            st["error_category"] = cat
    finally:
        _close_quietly(conn)
    health_lines: list[str] = []
    _emit_gauge(health_lines, "nexora_monitoring_database_available", "Whether the application can execute a simple database query.", database_available)
    source_health_lines: list[str] = []
    _append_metric_source_health(source_health_lines, source_states)
    runtime_lines: list[str] = []
    try:
        _append_backend_runtime_metrics(runtime_lines)
    except Exception as exc:
        logger.debug("Backend runtime metrics unavailable (%s)", type(exc).__name__)
    snmp_lines: list[str] = []
    try:
        from services.network_access_limiter import get_network_access_limiter
        from services.snmp_observability import render_snmp_observability_metrics
        snmp_lines = render_snmp_observability_metrics(get_network_access_limiter().snapshot())
    except Exception as exc:
        logger.debug("SNMP observability metrics unavailable (%s)", type(exc).__name__)
    all_lines = health_lines + source_health_lines + runtime_lines + lines + snmp_lines
    body = "\n".join(ln for ln in all_lines if ln) + ("\n" if all_lines else "")
    return body.encode("utf-8"), 200, "text/plain; version=0.0.4; charset=utf-8"
@router.get("/hardware-metrics", include_in_schema=False)
def grafana_hardware_metrics() -> Response:
    return _cached_scrape_response("hardware_metrics", _build_grafana_hardware_metrics)
def _build_grafana_hardware_metrics() -> tuple[bytes, int, str]:
    started, lines, conn, stats = time.perf_counter(), [], None, {}
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1").fetchone()
        stats = _collect_hardware(lines, conn, datetime.now(timezone.utc))
    except Exception as exc:
        logger.warning("Grafana hardware metrics unavailable (%s)", type(exc).__name__)
        return b"hardware metrics temporarily unavailable\n", 503, "text/plain; charset=utf-8"
    finally:
        _close_quietly(conn)
    body_encoded = ("\n".join(ln for ln in lines if ln) + ("\n" if lines else "")).encode("utf-8")
    logger.info("Grafana hardware metrics scrape sensor_rows=%d devices=%d capabilities=%d render_errors=%d sensor_query_ms=%.1f sensor_decode_ms=%.1f source_validation_ms=%.1f trust_cache_hits=%d trust_cache_misses=%d group_stale_ms=%.1f device_render_ms=%.1f capability_query_ms=%.1f capability_render_ms=%.1f total_ms=%.1f response_bytes=%d", *(int(stats.get(k, 0)) for k in ("sensor_rows", "device_count", "capability_rows", "render_errors")), *(float(stats.get(k, 0.0)) for k in ("sensor_query_ms", "sensor_decode_ms", "source_validation_ms")), int(stats.get("trust_cache_hits", 0)), int(stats.get("trust_cache_misses", 0)), *(float(stats.get(k, 0.0)) for k in ("group_and_stale_ms", "device_render_ms", "capability_query_ms", "capability_render_ms")), (time.perf_counter() - started) * 1000, len(body_encoded))
    return body_encoded, 200, "text/plain; version=0.0.4; charset=utf-8"
__all__ = ["router", "grafana_metrics", "grafana_hardware_metrics"]