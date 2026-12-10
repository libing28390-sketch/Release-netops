"""Internal aggregate and per-device hardware Prometheus metrics for Grafana.

Shared interface capacity uses stable asset and interface identifiers.
Hardware inventory is exported from a separate route. Neither route
exports device addresses, raw sysDescr, alert text, recipient data, credentials,
or raw errors; both are intended for the internal monitoring network only.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, Response

from database import _USE_PG, get_db_connection


logger = logging.getLogger(__name__)
router = APIRouter(tags=["internal metrics"])

_METRICS_CACHE_LOCK = threading.Lock()
_METRICS_CACHE: dict[tuple[str, str, str], tuple[float, bytes, str]] = {}
_METRICS_INFLIGHT: dict[tuple[str, str, str], threading.Event] = {}
_METRICS_SOURCE_NAMES = ("outbound", "outbound_protocols", "wan", "wan_overview", "wan_endpoints", "wan_probe_quality", "wan_probe_queue", "wan_nqa", "alerts", "delivery", "interface_capacity")
_METRICS_SOURCE_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar(
    "grafana_metrics_source_context",
    default=None,
)
_METRICS_SOURCE_LAST_SUCCESS_LOCK = threading.Lock()
_METRICS_SOURCE_LAST_SUCCESS: dict[str, float] = {}


def _metrics_cache_ttl_seconds() -> float:
    raw = os.environ.get("GRAFANA_METRICS_CACHE_TTL_SECONDS")
    if raw is None:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return 0.0
        return 10.0
    try:
        return max(0.0, min(60.0, float(raw)))
    except (TypeError, ValueError):
        return 10.0


def clear_grafana_metrics_cache() -> None:
    """Clear short-lived Prometheus scrape cache (used in tests)."""
    with _METRICS_CACHE_LOCK:
        _METRICS_CACHE.clear()


def _cached_scrape_response(
    cache_name: str,
    builder: Callable[[], tuple[bytes, int, str]],
) -> Response:
    ttl = _metrics_cache_ttl_seconds()
    if ttl <= 0:
        body, status_code, media_type = builder()
        return Response(content=body, status_code=status_code, media_type=media_type)

    cache_key = (cache_name, os.environ.get("DATABASE_URL", ""), str(id(get_db_connection)))
    while True:
        now_mono = time.monotonic()
        with _METRICS_CACHE_LOCK:
            cached = _METRICS_CACHE.get(cache_key)
            if cached is not None and cached[0] > now_mono:
                return Response(content=cached[1], status_code=200, media_type=cached[2])
            inflight = _METRICS_INFLIGHT.get(cache_key)
            if inflight is None:
                inflight = threading.Event()
                _METRICS_INFLIGHT[cache_key] = inflight
                owns = True
            else:
                owns = False
        if owns:
            break
        inflight.wait(timeout=15.0)

    try:
        body, status_code, media_type = builder()
        if status_code == 200:
            with _METRICS_CACHE_LOCK:
                _METRICS_CACHE[cache_key] = (time.monotonic() + ttl, body, media_type)
        return Response(content=body, status_code=status_code, media_type=media_type)
    finally:
        with _METRICS_CACHE_LOCK:
            event = _METRICS_INFLIGHT.pop(cache_key, None)
            if event is not None:
                event.set()

_ALERT_SEVERITIES = (
    "critical",
    "major",
    "warning",
    "minor",
    "high",
    "medium",
    "low",
    "info",
    "unknown",
)
_DELIVERY_CHANNELS = (
    "workspace",
    "feishu",
    "dingtalk",
    "wechat",
    "email",
    "global_webhook",
    "unknown",
)
_DELIVERY_STATUSES = ("queued", "sending", "retrying", "succeeded", "failed", "skipped", "unknown")
_OUTBOX_STATUSES = ("pending", "processing", "succeeded", "failed", "unknown")
_PROBE_TYPES = ("TCP_CONNECT", "HTTP_GET", "HTTPS_GET", "DNS_RESOLVE", "ICMP_PING", "unknown")
_WAN_HEALTH_STATES = ("healthy", "degraded", "warning", "critical", "unavailable", "unknown")


def _label(value: str) -> str:
    """Escape a Prometheus label value even though all values are allowlisted."""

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
        rendered = ",".join(f'{key}="{_label(value)}"' for key, value in labels.items())
        return f"{name}{{{rendered}}} {number}"
    return f"{name} {number}"


def _append_header(lines: list[str], name: str, help_text: str) -> None:
    lines.append(f"# HELP {name} {help_text}")
    lines.append(f"# TYPE {name} gauge")


def _metric_query_error_category(exc: Exception) -> str:
    """Return a bounded label for query failures without exposing SQL details."""

    sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    message = str(exc).lower()
    if sqlstate == "42P01" or "table missing" in message or "does not exist" in message:
        return "missing_relation"
    if sqlstate == "42501" or "permission denied" in message:
        return "permission_denied"
    if sqlstate == "57014" or "timeout" in message or "timed out" in message:
        return "query_timeout"
    if (sqlstate or "").startswith("08") or "connection" in message:
        return "connection_error"
    return "query_error"


def _collect_metric_source(source: str, collect: Callable[[], None]) -> dict[str, Any]:
    state: dict[str, Any] = {
        "query_count": 0,
        "successful_query_count": 0,
        "error_category": None,
        "duration_seconds": 0.0,
        "up": 0,
    }
    token = _METRICS_SOURCE_CONTEXT.set(state)
    started = time.perf_counter()
    try:
        collect()
    except Exception as exc:
        state["error_category"] = state["error_category"] or _metric_query_error_category(exc)
        logger.warning(
            "Grafana metrics source collection failed (source=%s, error=%s)",
            source,
            type(exc).__name__,
        )
    finally:
        state["duration_seconds"] = max(0.0, time.perf_counter() - started)
        _METRICS_SOURCE_CONTEXT.reset(token)

    if state["query_count"] == 0 and state["error_category"] is None:
        state["error_category"] = "no_queries"
    state["up"] = int(
        state["query_count"] > 0
        and state["successful_query_count"] == state["query_count"]
        and state["error_category"] is None
    )
    if state["up"]:
        with _METRICS_SOURCE_LAST_SUCCESS_LOCK:
            _METRICS_SOURCE_LAST_SUCCESS[source] = time.time()
    return state


def _append_metric_source_health(
    lines: list[str],
    source_states: dict[str, dict[str, Any]],
) -> None:
    _append_header(lines, "nexora_metrics_source_up", "Whether every required SQL projection query succeeded for a source in this scrape.")
    _append_header(
        lines,
        "nexora_metrics_source_last_success_timestamp_seconds",
        "Unix timestamp of the last scrape where every required SQL projection query succeeded for a source.",
    )
    _append_header(lines, "nexora_metrics_source_duration_seconds", "SQL projection and rendering duration per metrics source in seconds.")
    _append_header(
        lines,
        "nexora_metrics_source_query_coverage_ratio",
        "Fraction of required SQL projection queries completed successfully; this does not assert row-level data completeness.",
    )
    _append_header(lines, "nexora_metrics_source_error", "Current bounded failure category for a metrics source, when unavailable.")

    for source in _METRICS_SOURCE_NAMES:
        state = source_states[source]
        with _METRICS_SOURCE_LAST_SUCCESS_LOCK:
            last_success = _METRICS_SOURCE_LAST_SUCCESS.get(source, 0.0)
        query_count = int(state["query_count"])
        successful_query_count = int(state["successful_query_count"])
        coverage_ratio = successful_query_count / query_count if query_count else 0.0
        labels = {"source": source}
        lines.append(_metric_line("nexora_metrics_source_up", int(state["up"]), labels))
        lines.append(
            _metric_line(
                "nexora_metrics_source_last_success_timestamp_seconds",
                last_success,
                labels,
            )
        )
        lines.append(
            _metric_line(
                "nexora_metrics_source_duration_seconds",
                float(state["duration_seconds"]),
                labels,
            )
        )
        lines.append(
            _metric_line(
                "nexora_metrics_source_query_coverage_ratio",
                coverage_ratio,
                labels,
            )
        )
        if state["error_category"]:
            lines.append(
                _metric_line(
                    "nexora_metrics_source_error",
                    1,
                    {"source": source, "category": str(state["error_category"])},
                )
            )


def _append_backend_runtime_metrics(lines: list[str]) -> None:
    """Export existing bounded runtime snapshots without adding SQL reads."""
    from api.health import _get_db_pool_status
    from core.metrics import metrics_registry
    from database.core import get_pg_transaction_metrics_snapshot

    pool = _get_db_pool_status()
    pool_metrics = (
        ("nexora_pg_pool_connections_active", "Checked-out PostgreSQL pool connections.", "active"),
        ("nexora_pg_pool_connections_max", "Configured PostgreSQL pool connection capacity.", "max"),
        ("nexora_pg_pool_overflow_connections_active", "Active bounded PostgreSQL overflow connections.", "overflow_active"),
        ("nexora_pg_pool_overflow_connections_max", "Maximum bounded PostgreSQL overflow connections.", "overflow_max"),
    )
    for name, help_text, key in pool_metrics:
        lines.extend((f"# HELP {name} {help_text}", f"# TYPE {name} gauge"))
        lines.append(_metric_line(name, max(0, int(pool.get(key, 0) or 0))))

    transaction_metrics = get_pg_transaction_metrics_snapshot()
    finishes_name = "nexora_pg_transaction_finishes_total"
    duration_sum_name = "nexora_pg_transaction_finish_duration_seconds_sum"
    duration_count_name = "nexora_pg_transaction_finish_duration_seconds_count"
    lines.extend((
        f"# HELP {finishes_name} Explicit PostgreSQL transaction commit and rollback calls by bounded outcome.",
        f"# TYPE {finishes_name} counter",
        f"# HELP {duration_sum_name} Time spent in explicit PostgreSQL commit and rollback calls.",
        f"# TYPE {duration_sum_name} counter",
        f"# HELP {duration_count_name} Number of explicit PostgreSQL commit and rollback calls.",
        f"# TYPE {duration_count_name} counter",
    ))
    for operation in ("commit", "rollback"):
        for outcome in ("success", "error"):
            state = transaction_metrics.get(operation, {}).get(outcome, {})
            labels = {"operation": operation, "outcome": outcome}
            count = max(0, int(state.get("count", 0) or 0))
            duration_sum = max(0.0, float(state.get("duration_seconds_sum", 0.0) or 0.0))
            lines.append(_metric_line(finishes_name, count, labels))
            lines.append(_metric_line(duration_sum_name, duration_sum, labels))
            lines.append(_metric_line(duration_count_name, count, labels))

    event_loop_metrics = metrics_registry.get_metrics()
    event_lag_name = "nexora_backend_event_loop_lag_max_seconds"
    event_samples_name = "nexora_backend_event_loop_lag_sample_count"
    lines.extend((
        f"# HELP {event_lag_name} Maximum event loop delay in the most recent bounded sample window.",
        f"# TYPE {event_lag_name} gauge",
        f"# HELP {event_samples_name} Event loop lag samples available in the bounded sample window.",
        f"# TYPE {event_samples_name} gauge",
        _metric_line(event_lag_name, event_loop_metrics.get("event_loop_lag_max_seconds", 0.0)),
        _metric_line(event_samples_name, event_loop_metrics.get("event_loop_lag_sample_count", 0)),
    ))


def _safe_query(
    conn: Any,
    sql: str,
    params: tuple[Any, ...] = (),
) -> list[Any] | None:
    """Run one optional source query without exposing DB failures to scrapers."""

    source_state = _METRICS_SOURCE_CONTEXT.get()
    if source_state is not None:
        source_state["query_count"] += 1
    try:
        rows = conn.execute(sql, params).fetchall()
        if source_state is not None:
            source_state["successful_query_count"] += 1
        return rows
    except Exception as exc:  # source tables may not exist on older installs
        if source_state is not None and source_state["error_category"] is None:
            source_state["error_category"] = _metric_query_error_category(exc)
        try:
            conn.rollback()
        except Exception:
            pass
        logger.debug("Grafana metrics source unavailable (%s)", type(exc).__name__)
        return None


def _safe_scalar(
    conn: Any,
    sql: str,
    params: tuple[Any, ...] = (),
) -> Any | None:
    rows = _safe_query(conn, sql, params)
    if rows is None or not rows:
        return None
    row = rows[0]
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    try:
        return row[0]
    except (IndexError, TypeError):
        return None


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
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _duration_values(rows: list[Any], now: datetime, start_key: str, end_key: str | None = None) -> list[float]:
    values: list[float] = []
    for row in rows:
        start = _parse_utc(_row_value(row, start_key, 0))
        end = _parse_utc(_row_value(row, end_key, 1)) if end_key else now
        if start is None or end is None:
            continue
        seconds = (end - start).total_seconds()
        if math.isfinite(seconds) and seconds >= 0:
            values.append(seconds)
    return values


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def _severity_case(column: str = "severity") -> str:
    values = ", ".join(f"'{severity}'" for severity in _ALERT_SEVERITIES[:-1])
    return f"CASE WHEN LOWER(COALESCE({column}, '')) IN ({values}) THEN LOWER({column}) ELSE 'unknown' END"


def _allowlist_case(column: str, values: tuple[str, ...]) -> str:
    known = values[:-1]
    quoted = ", ".join(f"'{value}'" for value in known)
    return f"CASE WHEN LOWER(COALESCE({column}, '')) IN ({quoted}) THEN LOWER({column}) ELSE 'unknown' END"


def _collect_outbound(lines: list[str], conn: Any, cutoffs: dict[str, str]) -> None:
    names = {
        "samples": "nexora_outbound_probe_samples",
        "availability": "nexora_outbound_probe_availability_ratio",
        "avg": "nexora_outbound_probe_latency_avg_ms",
        "max": "nexora_outbound_probe_latency_max_ms",
    }
    family_lines: list[str] = []
    _append_header(family_lines, names["samples"], "Aggregate outbound probe result samples in the rolling window.")
    _append_header(
        family_lines,
        names["availability"],
        "Aggregate outbound probe success ratio in the rolling window; this is not per-circuit WAN SLA.",
    )
    _append_header(
        family_lines,
        names["avg"],
        "Success-weighted average of per-run outbound probe execution timing in milliseconds.",
    )
    _append_header(
        family_lines,
        names["max"],
        "Maximum per-run average outbound probe execution timing in milliseconds.",
    )

    sql = """
        SELECT SUM(total_targets) AS sample_count,
               SUM(success_count) AS success_count,
               SUM(CASE WHEN success_count > 0 AND avg_latency_ms IS NOT NULL
                        THEN avg_latency_ms * success_count ELSE 0 END)
                   / NULLIF(SUM(CASE WHEN success_count > 0 AND avg_latency_ms IS NOT NULL
                                     THEN success_count ELSE 0 END), 0)
                   AS avg_latency_ms,
               MAX(CASE WHEN success_count > 0 THEN avg_latency_ms END) AS max_latency_ms
          FROM outbound_probe_samples
         WHERE timestamp >= ?
    """
    for window in ("1h", "24h"):
        rows = _safe_query(conn, sql, (cutoffs[window],))
        if rows is None:
            # The source family may be unavailable on an older deployment.
            return
        row = rows[0] if rows else None
        sample_count = int(_numeric(_row_value(row, "sample_count", 0, 0), 0)) if row else 0
        success_count = int(_numeric(_row_value(row, "success_count", 1, 0), 0)) if row else 0
        family_lines.append(_metric_line(names["samples"], sample_count, {"window": window}))
        if sample_count > 0:
            family_lines.append(
                _metric_line(
                    names["availability"],
                    success_count / sample_count,
                    {"window": window},
                )
            )
        avg_latency = _row_value(row, "avg_latency_ms", 2) if row else None
        max_latency = _row_value(row, "max_latency_ms", 3) if row else None
        if avg_latency is not None:
            family_lines.append(_metric_line(names["avg"], _numeric(avg_latency), {"window": window}))
        if max_latency is not None:
            family_lines.append(_metric_line(names["max"], _numeric(max_latency), {"window": window}))
    lines.extend(family_lines)


def _collect_outbound_protocols(lines: list[str], conn: Any, cutoffs: dict[str, str]) -> None:
    metric_names = {
        "samples": "nexora_outbound_probe_samples_by_type",
        "success": "nexora_outbound_probe_success_ratio_by_type",
        "timeouts": "nexora_outbound_probe_timeouts_by_type",
        "timeout_ratio": "nexora_outbound_probe_timeout_ratio_by_type",
        "latency_avg": "nexora_outbound_probe_latency_avg_ms_by_type",
        "latency_max": "nexora_outbound_probe_latency_max_ms_by_type",
        "icmp_loss": "nexora_outbound_probe_icmp_packet_loss_ratio",
        "icmp_jitter": "nexora_outbound_probe_icmp_jitter_avg_ms",
    }
    family_lines: list[str] = []
    help_texts = {
        "samples": "Outbound probe result samples in the rolling window by fixed protocol type.",
        "success": "Successful outbound probe ratio in the rolling window by fixed protocol type.",
        "timeouts": "Outbound probe timeout samples in the rolling window by fixed protocol type.",
        "timeout_ratio": "Outbound probe timeout ratio in the rolling window by fixed protocol type.",
        "latency_avg": "Average successful probe response latency in milliseconds by fixed protocol type.",
        "latency_max": "Maximum successful probe response latency in milliseconds by fixed protocol type.",
        "icmp_loss": "Average packet loss ratio measured across each multi-echo ICMP sample.",
        "icmp_jitter": "Average per-sample mean absolute delay variation between consecutive ICMP echo replies.",
    }
    for key, name in metric_names.items():
        _append_header(family_lines, name, help_texts[key])

    sql = """
        SELECT UPPER(COALESCE(probe_type, 'UNKNOWN')) AS probe_type,
               COUNT(*) AS sample_count,
               SUM(CASE WHEN success = TRUE THEN 1 ELSE 0 END) AS success_count,
               SUM(CASE WHEN UPPER(COALESCE(error_type, '')) = 'CONNECT_TIMEOUT' THEN 1 ELSE 0 END) AS timeout_count,
               AVG(CASE WHEN success = TRUE THEN latency_ms END) AS latency_avg_ms,
               MAX(CASE WHEN success = TRUE THEN latency_ms END) AS latency_max_ms,
               AVG(packet_loss_percent) AS packet_loss_percent_avg,
               AVG(rtt_jitter_ms) AS rtt_jitter_avg_ms
          FROM outbound_probe_results
         WHERE sampled_at >= ?
            AND success IS NOT NULL
         GROUP BY 1
    """
    collected: list[tuple[str, dict[str, dict[str, float]]]] = []
    for window in ("1h", "24h"):
        rows = _safe_query(conn, sql, (cutoffs[window],))
        if rows is None:
            return
        counts = {
            probe_type: {
                "samples": 0,
                "success_count": 0,
                "timeouts": 0,
            }
            for probe_type in _PROBE_TYPES
        }
        for row in rows:
            probe_type = str(_row_value(row, "probe_type", 0, "unknown") or "unknown").upper()
            if probe_type not in _PROBE_TYPES[:-1]:
                probe_type = "unknown"
            item = counts[probe_type]
            for key, column, index in (
                ("samples", "sample_count", 1),
                ("success_count", "success_count", 2),
                ("timeouts", "timeout_count", 3),
            ):
                item[key] = int(_numeric(_row_value(row, column, index, 0), 0))
            for key, column, index in (
                ("latency_avg", "latency_avg_ms", 4),
                ("latency_max", "latency_max_ms", 5),
                ("icmp_loss_percent", "packet_loss_percent_avg", 6),
                ("icmp_jitter", "rtt_jitter_avg_ms", 7),
            ):
                value = _row_value(row, column, index)
                if value is not None:
                    item[key] = _numeric(value)
        collected.append((window, counts))

    for window, counts in collected:
        for probe_type, item in counts.items():
            labels = {"window": window, "probe_type": probe_type.lower()}
            samples = int(item["samples"])
            family_lines.append(_metric_line(metric_names["samples"], samples, labels))
            if samples > 0:
                family_lines.append(_metric_line(metric_names["timeouts"], int(item["timeouts"]), labels))
                family_lines.append(_metric_line(metric_names["timeout_ratio"], item["timeouts"] / samples, labels))
                family_lines.append(_metric_line(metric_names["success"], item["success_count"] / samples, labels))
            if "latency_avg" in item:
                family_lines.append(_metric_line(metric_names["latency_avg"], item["latency_avg"], labels))
            if "latency_max" in item:
                family_lines.append(_metric_line(metric_names["latency_max"], item["latency_max"], labels))
            if probe_type == "ICMP_PING" and "icmp_loss_percent" in item:
                family_lines.append(
                    _metric_line(metric_names["icmp_loss"], item["icmp_loss_percent"] / 100, {"window": window})
                )
            if probe_type == "ICMP_PING" and "icmp_jitter" in item:
                family_lines.append(_metric_line(metric_names["icmp_jitter"], item["icmp_jitter"], {"window": window}))
    lines.extend(family_lines)


def _collect_wan_overview(lines: list[str], conn: Any) -> None:
    from services.wan_circuit_service import WAN_OVERVIEW_DIMENSIONS, wan_overview_rows

    overview = wan_overview_rows(conn)
    for metric, label in WAN_OVERVIEW_DIMENSIONS.values():
        _append_header(lines, metric, f"Current WAN circuit count grouped by {label}.")
    for row in overview:
        metric, label = WAN_OVERVIEW_DIMENSIONS[row["dimension"]]
        lines.append(_metric_line(metric, row["count"], {label: row["label"]}))
    _collect_wan_circuit_catalog(lines, conn)


WAN_SERVICE_TYPE_LABELS = {
    "dia": "互联网专线", "broadband": "宽带", "mpls_l3vpn": "MPLS L3VPN", "mpls_l2vpn": "MPLS L2VPN",
    "ethernet_private": "以太网专线", "cloud_private": "云专线", "dark_fiber": "裸光纤",
    "other": "其他", "unknown": "待确认",
}
WAN_LINK_ROLE_LABELS = {"standalone": "单线", "primary": "主用", "backup": "备用", "load_balanced": "负载分担"}
_WAN_HEALTH_LABELS = {"healthy": "正常", "unavailable": "不可用", "unknown": "未知"}


def _catalog_label_value(value: Any) -> str:
    text = re.sub(r'[\"\\\\\x00-\x1f]+', ' ', str(value or "")).strip()
    return text or "未填写"


def _endpoint_labels(ends: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Name the device and interface on each side so the dashboard never shows a bare "A/Z 端"."""
    labels = {}
    for side in ("A", "Z"):
        device, interface = ends.get(side, ("未配置", "未配置"))
        labels[f"{side.lower()}_device"] = _catalog_label_value(device)
        labels[f"{side.lower()}_interface"] = _catalog_label_value(interface)
    return labels


def _wan_circuit_health_labels(conn: Any) -> dict[str, str]:
    """Current circuit health, computed the same way as the circuit list and overview."""
    from services.wan_circuit_service import _CIRCUIT_HEALTH_JOIN

    rows = _safe_query(conn, f"""
        SELECT l.id AS circuit_id, health.effective_health
          FROM wan_links l {_CIRCUIT_HEALTH_JOIN}
         WHERE l.archived_at IS NULL AND l.enabled
    """)
    return {row["circuit_id"]: _WAN_HEALTH_LABELS.get(row["effective_health"], "未知") for row in rows or []}


def _collect_wan_circuit_catalog(lines: list[str], conn: Any) -> None:
    """Publish circuit search metadata without duplicating interface measurements."""
    rows = _safe_query(conn, """
        SELECT l.id AS circuit_id, l.link_name, l.site_name, l.circuit_number, l.enabled, l.tenant_id,
               l.provider, l.service_type, l.link_role,
               e.side, e.endpoint_type, e.endpoint_name, dn.hostname AS device_name,
               COALESCE(NULLIF(inm.name_display, ''), inm.interface_name) AS interface_name,
               COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, i.id AS interface_id, i.if_index
          FROM wan_links l
          LEFT JOIN wan_link_endpoints e ON e.link_id = l.id AND e.tenant_id = l.tenant_id
          LEFT JOIN devices d ON d.id = e.device_id AND d.tenant_id = l.tenant_id AND d.snmp_collection_enabled
                 AND e.endpoint_type = 'managed'
          LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = d.id AND i.if_index = e.if_index
          LEFT JOIN devices dn ON dn.id = e.device_id AND dn.tenant_id = l.tenant_id
          LEFT JOIN interfaces inm ON inm.id = e.interface_id
         WHERE l.archived_at IS NULL
         ORDER BY l.id, e.side
    """)
    if rows is None:
        return
    catalog = "nexora_wan_circuit_catalog_timestamp_seconds"
    binding = "nexora_wan_circuit_binding_timestamp_seconds"
    _append_header(lines, catalog, "Time of the current circuit catalog entry for Grafana search.")
    _append_header(lines, binding, "Time of the current circuit to sampled interface association.")
    observed_at = time.time()
    lines.append(_metric_line(catalog, observed_at, {"circuit_id": "__unset__", "circuit_label": "— 选择线路 —"}))
    labels_by_id: dict[str, str] = {}
    meta_by_id: dict[str, dict[str, str]] = {}
    endpoints_by_id: dict[str, dict[str, tuple[str, str]]] = {}
    health_by_id = _wan_circuit_health_labels(conn)
    for row in rows:
        circuit_id = row["circuit_id"]
        if circuit_id not in labels_by_id:
            parts = [row[key] for key in ("link_name", "site_name", "circuit_number") if row[key]]
            if not row["enabled"]:
                parts.append("停用")
            display = re.sub(r'["\\\x00-\x1f]+', ' ', " · ".join(parts)).strip()
            labels_by_id[circuit_id] = display or circuit_id
            # Search filters for the WAN circuits dashboard; one series per circuit.
            meta_by_id[circuit_id] = {
                "site_name": _catalog_label_value(row["site_name"]),
                "provider": _catalog_label_value(row["provider"]),
                "service_type": _catalog_label_value(WAN_SERVICE_TYPE_LABELS.get(row["service_type"], row["service_type"])),
                "link_role": _catalog_label_value(WAN_LINK_ROLE_LABELS.get(row["link_role"], row["link_role"])),
                "health": health_by_id.get(circuit_id, "未知") if row["enabled"] else "已停用",
            }
        if row["side"] in ("A", "Z"):
            managed = row["endpoint_type"] == "managed"
            device = row["device_name"] or row["endpoint_name"] or ("" if managed else "运营商侧")
            interface = row["interface_name"] if managed else "未纳管"
            endpoints_by_id.setdefault(circuit_id, {})[row["side"]] = (device, interface)
        if row["enabled"] and row["interface_id"] and row["asset_id"] and row["if_index"]:
            lines.append(_metric_line(binding, observed_at, {
                "circuit_id": circuit_id, "side": row["side"], "tenant_id": row["tenant_id"],
                "asset_id": row["asset_id"], "interface_id": row["interface_id"], "ifIndex": str(row["if_index"]),
                "device_name": _catalog_label_value(row["device_name"]),
                "interface_name": _catalog_label_value(row["interface_name"]),
            }))
    counts = Counter(labels_by_id.values())
    for circuit_id, display in labels_by_id.items():
        label = f"{display} · {circuit_id[-8:]}" if counts[display] > 1 else display
        lines.append(_metric_line(catalog, observed_at, {"circuit_id": circuit_id, "circuit_label": label, **meta_by_id[circuit_id], **_endpoint_labels(endpoints_by_id.get(circuit_id, {}))}))


def _collect_wan_circuit_probe_quality(lines: list[str], conn: Any) -> None:
    from services.wan_line_probe_service import _load_contexts

    # Use the same current identities as the scheduler and the circuit detail page.
    try:
        current_contexts = _load_contexts(conn)
    except Exception:
        conn.rollback()
        raise
    contexts = [
        {key: context[key] for key in ("tenant_id", "link_id", "context_id")}
        for context in current_contexts if not context["tenant_mismatch"]
    ]
    rows = _safe_query(conn, """
        SELECT c.link_id, c.context_id AS series_id, s.endpoint_side AS side,
               s.protocol AS source, s.target_name AS target,
               CASE WHEN s.protocol = 'ICMP_PING' THEN s.latency_ms END AS rtt_ms,
               CASE WHEN s.protocol <> 'ICMP_PING' THEN s.latency_ms END AS latency_ms,
               CASE WHEN s.protocol = 'ICMP_PING' THEN s.rtt_jitter_ms END AS jitter_ms
          FROM jsonb_to_recordset(?::jsonb) AS c(tenant_id TEXT, link_id TEXT, context_id TEXT)
          JOIN LATERAL (
              SELECT protocol, endpoint_side, target_name, latency_ms, rtt_jitter_ms, success, execution_status
                FROM wan_line_probe_samples
               WHERE context_id = c.context_id AND tenant_id = c.tenant_id AND link_id = c.link_id
                 AND scheduled_at BETWEEN CURRENT_TIMESTAMP - INTERVAL '150 seconds' AND CURRENT_TIMESTAMP
               ORDER BY scheduled_at DESC LIMIT 1
          ) s ON s.success IS TRUE AND s.execution_status = 'completed'
        UNION ALL
        SELECT b.link_id, b.id, e.side, b.adapter, b.instance_id, s.rtt_ms, NULL, NULL
          FROM wan_nqa_bindings b
          JOIN wan_links l ON l.id = b.link_id AND l.tenant_id = b.tenant_id
                         AND l.enabled IS TRUE AND l.archived_at IS NULL
          JOIN wan_link_endpoints e ON e.id = b.endpoint_id AND e.tenant_id = b.tenant_id
                         AND e.link_id = b.link_id AND e.device_id = b.device_id
                         AND e.measurement_binding_version = b.endpoint_version
          JOIN LATERAL (
              SELECT rtt_ms, outcome FROM wan_nqa_samples
               WHERE binding_id = b.id AND generation = b.sample_generation
                 AND sampled_at BETWEEN CURRENT_TIMESTAMP - INTERVAL '120 seconds' AND CURRENT_TIMESTAMP
               ORDER BY sampled_at DESC LIMIT 1
          ) s ON s.outcome = 'reply'
         WHERE b.poll_status IN ('current', 'unchanged')
    """, (json.dumps(contexts),))
    if rows is None:
        return
    fields = {
        "rtt_ms": "ICMP round-trip time reported by platform probes or device NQA/IP SLA.",
        "latency_ms": "Response time measured by a configured non-ICMP circuit probe.",
        "jitter_ms": "RTT jitter reported by a configured circuit ICMP probe.",
    }
    for field, description in fields.items():
        _append_header(lines, f"nexora_wan_circuit_probe_{field}", description)
    for row in rows:
        labels = {"circuit_id": row["link_id"], **{key: row[key] for key in ("series_id", "side", "source", "target")}}
        for field in fields:
            if row[field] is not None:
                lines.append(_metric_line(f"nexora_wan_circuit_probe_{field}", row[field], labels))


def _collect_wan(lines: list[str], conn: Any, cutoffs: dict[str, str]) -> None:
    sample_table = "wan_link_samples_1m_partitioned" if _USE_PG else "wan_link_samples_1m"
    status_name = "nexora_wan_links_by_health_status"
    status_rows = _safe_query(
        conn,
        f"""
            SELECT LOWER(COALESCE(s.health_status, 'unknown')) AS status, COUNT(*) AS link_count
              FROM wan_link_current_status s
              JOIN wan_links l ON l.id = s.link_id
             WHERE l.enabled = TRUE
             GROUP BY 1
        """,
    )
    if status_rows is not None:
        _append_header(lines, status_name, "Aggregate enabled WAN link interface health state counts.")
        counts = {state: 0 for state in _WAN_HEALTH_STATES}
        for row in status_rows:
            status = str(_row_value(row, "status", 0, "unknown") or "unknown").lower()
            if status not in counts:
                status = "unknown"
            counts[status] += int(_numeric(_row_value(row, "link_count", 1, 0), 0))
        for status, value in counts.items():
            lines.append(_metric_line(status_name, value, {"status": status}))

    modes = _safe_query(conn, """
        SELECT managed, COUNT(*) AS link_count FROM (
            SELECT l.id, COUNT(e.id) FILTER (WHERE e.endpoint_type = 'managed') AS managed
              FROM wan_links l LEFT JOIN wan_link_endpoints e ON e.link_id = l.id AND e.tenant_id = l.tenant_id
             WHERE l.enabled IS TRUE GROUP BY l.id
        ) circuits GROUP BY managed
    """)
    if modes is not None:
        name = "nexora_wan_enabled_links_by_monitoring_mode"
        _append_header(lines, name, "Enabled circuits by number of managed endpoints.")
        counts = {int(row["managed"]): row["link_count"] for row in modes}
        for managed, mode in ((0, "probe_only"), (1, "single_endpoint"), (2, "dual_endpoint")):
            lines.append(_metric_line(name, counts.get(managed, 0), {"mode": mode}))

    outage_rows = _safe_query(
        conn,
        """
            SELECT c.oper_status, c.admin_status, c.collection_status,
                   c.consecutive_down_count, c.sampled_at, l.collection_interval_sec
              FROM wan_link_current_status c
              JOIN wan_links l ON l.id = c.link_id
             WHERE l.enabled = TRUE
        """,
    )
    if outage_rows is not None:
        active_down = 0
        outage_seconds: list[float] = []
        for row in outage_rows:
            if str(_row_value(row, "collection_status", 2, "") or "").lower() != "success":
                continue
            if str(_row_value(row, "admin_status", 1, "") or "").lower() not in {"up", "1"}:
                continue
            if str(_row_value(row, "oper_status", 0, "") or "").lower() not in {"down", "2"}:
                continue
            sampled_at = _parse_utc(_row_value(row, "sampled_at", 4))
            if sampled_at is None:
                continue
            interval = max(1, int(_numeric(_row_value(row, "collection_interval_sec", 5, 60), 60)))
            sample_age = max(0.0, (datetime.now(timezone.utc) - sampled_at).total_seconds())
            if sample_age > max(interval * 2, 180):
                continue
            down_count = max(1, int(_numeric(_row_value(row, "consecutive_down_count", 3, 0), 0)))
            active_down += 1
            outage_seconds.append(float(down_count * interval))
        active_name = "nexora_wan_interface_active_down_links"
        duration_name = "nexora_wan_interface_continuous_down_estimate_max_seconds"
        _append_header(lines, active_name, "Enabled WAN interfaces with a fresh successful sample reporting admin-up and oper-down.")
        _append_header(lines, duration_name, "Maximum estimated continuous WAN interface outage based on consecutive down samples and collection interval.")
        lines.append(_metric_line(active_name, active_down))
        lines.append(_metric_line(duration_name, max(outage_seconds, default=0)))

    zero_traffic_rows = _safe_query(
        conn,
        """
            SELECT COUNT(DISTINCT e.link_id) AS active_link_count
              FROM wan_alert_events e
              JOIN wan_links l ON l.id = e.link_id
             WHERE l.enabled = TRUE
               AND e.metric = 'zero_traffic'
               AND e.status IN ('firing', 'acknowledged')
        """,
    )
    if zero_traffic_rows is not None:
        metric_name = "nexora_wan_zero_traffic_alert_links"
        _append_header(
            lines,
            metric_name,
            "Count of enabled WAN circuits with an active zero-traffic alert; aggregate only, without circuit identifiers.",
        )
        row = zero_traffic_rows[0] if zero_traffic_rows else {}
        lines.append(_metric_line(metric_name, _numeric(_row_value(row, "active_link_count", 0, 0), 0)))

    metric_names = {
        "samples": "nexora_wan_interface_samples",
        "collection_success": "nexora_wan_interface_collection_success_ratio",
        "oper_up": "nexora_wan_interface_oper_up_ratio",
        "download": "nexora_wan_interface_avg_download_bps",
        "upload": "nexora_wan_interface_avg_upload_bps",
        "errors": "nexora_wan_interface_errors_total",
        "discards": "nexora_wan_interface_discards_total",
    }
    family_lines: list[str] = []
    for key, name in metric_names.items():
        _append_header(family_lines, name, f"Aggregate enabled WAN interface {key} over the rolling window.")

    sql = f"""
        SELECT COUNT(*) AS sample_count,
               SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN 1 ELSE 0 END) AS collected_count,
               SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success'
                          AND LOWER(COALESCE(s.admin_status, '')) IN ('up', '1') THEN 1 ELSE 0 END) AS admin_up_count,
               SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success'
                          AND LOWER(COALESCE(s.admin_status, '')) IN ('up', '1')
                          AND LOWER(COALESCE(s.oper_status, '')) IN ('up', '1') THEN 1 ELSE 0 END) AS oper_up_count,
               AVG(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN s.download_bps END) AS avg_download_bps,
               AVG(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success' THEN s.upload_bps END) AS avg_upload_bps,
               SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success'
                        THEN COALESCE(s.in_error_delta, 0) + COALESCE(s.out_error_delta, 0) ELSE 0 END) AS errors_total,
               SUM(CASE WHEN LOWER(COALESCE(s.collection_status, '')) = 'success'
                        THEN COALESCE(s.in_discard_delta, 0) + COALESCE(s.out_discard_delta, 0) ELSE 0 END) AS discards_total
          FROM {sample_table} s
         WHERE s.sampled_at >= ?
           AND EXISTS (SELECT 1 FROM wan_links l WHERE l.id = s.link_id AND l.enabled = TRUE)
    """
    for window in ("1h", "24h"):
        rows = _safe_query(conn, sql, (cutoffs[window],))
        if rows is None:
            return
        row = rows[0] if rows else None
        if not row:
            continue
        labels = {"window": window}
        sample_count = int(_numeric(_row_value(row, "sample_count", 0, 0), 0))
        collected_count = int(_numeric(_row_value(row, "collected_count", 1, 0), 0))
        admin_up_count = int(_numeric(_row_value(row, "admin_up_count", 2, 0), 0))
        oper_up_count = int(_numeric(_row_value(row, "oper_up_count", 3, 0), 0))
        family_lines.append(_metric_line(metric_names["samples"], sample_count, labels))
        if sample_count:
            family_lines.append(_metric_line(metric_names["collection_success"], collected_count / sample_count, labels))
        if admin_up_count:
            family_lines.append(_metric_line(metric_names["oper_up"], oper_up_count / admin_up_count, labels))
        for key, column, index in (
            ("download", "avg_download_bps", 4),
            ("upload", "avg_upload_bps", 5),
            ("errors", "errors_total", 6),
            ("discards", "discards_total", 7),
        ):
            value = _row_value(row, column, index)
            if value is not None:
                family_lines.append(_metric_line(metric_names[key], _numeric(value), labels))
    lines.extend(family_lines)


def _collect_alerts(
    lines: list[str],
    conn: Any,
    cutoff_24h: str,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(timezone.utc)
    open_name = "nexora_alert_open_events"
    _append_header(lines, open_name, "Currently open aggregate alert events by normalized severity.")
    severity_sql = _severity_case("severity")
    open_rows = _safe_query(
        conn,
        f"""
            SELECT {severity_sql} AS severity, COUNT(*) AS event_count
              FROM alert_events
             WHERE resolved_at IS NULL
               AND COALESCE(workflow_status, 'open') <> 'suppressed'
             GROUP BY 1
        """,
    )
    if open_rows is None:
        del lines[-2:]
    else:
        counts = {severity: 0 for severity in _ALERT_SEVERITIES}
        for row in open_rows:
            severity = str(_row_value(row, "severity", 0, "unknown") or "unknown").lower()
            if severity not in counts:
                severity = "unknown"
            counts[severity] += int(_numeric(_row_value(row, "event_count", 1, 0), 0))
        for severity in _ALERT_SEVERITIES:
            lines.append(_metric_line(open_name, counts[severity], {"severity": severity}))

    count_specs = (
        ("nexora_alert_events_created_24h", "created_at"),
        ("nexora_alert_events_acknowledged_24h", "ack_at"),
        ("nexora_alert_events_resolved_24h", "resolved_at"),
    )
    for name, column in count_specs:
        _append_header(lines, name, f"Aggregate alert events with {column} in the last 24 hours.")
        value = _safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM alert_events WHERE {column} IS NOT NULL AND {column} >= ?",
            (cutoff_24h,),
        )
        if value is not None:
            lines.append(_metric_line(name, int(_numeric(value)), None))
        else:
            del lines[-2:]

    open_duration_rows = _safe_query(
        conn,
        """
            SELECT created_at
              FROM alert_events
             WHERE resolved_at IS NULL
               AND COALESCE(workflow_status, 'open') <> 'suppressed'
        """,
    )
    if open_duration_rows is not None:
        durations = _duration_values(open_duration_rows, now, "created_at")
        oldest_name = "nexora_alert_open_duration_oldest_seconds"
        p95_name = "nexora_alert_open_duration_p95_seconds"
        _append_header(lines, oldest_name, "Age in seconds of the oldest currently open, non-suppressed alert.")
        _append_header(lines, p95_name, "95th percentile age in seconds of currently open, non-suppressed alerts.")
        lines.append(_metric_line(oldest_name, max(durations, default=0)))
        lines.append(_metric_line(p95_name, _percentile(durations, 0.95) or 0))

    lifecycle_specs = (
        (
            "mtta",
            "ack_at",
            "nexora_alert_mtta_seconds_24h",
            "nexora_alert_mtta_samples_24h",
            "nexora_alert_mtta_p95_seconds_24h",
        ),
        (
            "mttr",
            "resolved_at",
            "nexora_alert_mttr_seconds_24h",
            "nexora_alert_mttr_samples_24h",
            "nexora_alert_mttr_p95_seconds_24h",
        ),
    )
    for _metric_key, event_column, duration_name, samples_name, p95_name in lifecycle_specs:
        rows = _safe_query(
            conn,
            f"""
                SELECT created_at, {event_column}
                  FROM alert_events
                 WHERE {event_column} IS NOT NULL
                   AND {event_column} >= ?
                   AND created_at IS NOT NULL
            """,
            (cutoff_24h,),
        )
        if rows is None:
            continue
        durations = _duration_values(rows, now, "created_at", event_column)
        _append_header(lines, samples_name, f"Number of alert events used to calculate {duration_name}.")
        lines.append(_metric_line(samples_name, len(durations)))
        if durations:
            _append_header(lines, duration_name, f"Mean seconds from alert creation to {event_column} in the last 24 hours.")
            lines.append(_metric_line(duration_name, sum(durations) / len(durations)))
            _append_header(lines, p95_name, f"95th percentile seconds from alert creation to {event_column} in the last 24 hours.")
            lines.append(_metric_line(p95_name, _percentile(durations, 0.95) or 0))

    duplicate_name = "nexora_alert_duplicate_open_events"
    _append_header(lines, duplicate_name, "Extra unresolved alert rows beyond one per dedupe key, excluding suppressed alerts.")
    duplicate_count = _safe_scalar(
        conn,
        """
            SELECT COALESCE(SUM(duplicate_count - 1), 0)
              FROM (
                    SELECT COUNT(*) AS duplicate_count
                      FROM alert_events
                     WHERE resolved_at IS NULL
                       AND COALESCE(workflow_status, 'open') <> 'suppressed'
                     GROUP BY dedupe_key
                    HAVING COUNT(*) > 1
              ) duplicate_groups
        """,
    )
    if duplicate_count is None:
        del lines[-2:]
    else:
        lines.append(_metric_line(duplicate_name, int(_numeric(duplicate_count, 0))))


def _collect_delivery(lines: list[str], conn: Any, cutoff_24h: str) -> None:
    attempts_name = "nexora_alert_delivery_attempts_24h"
    outbox_name = "nexora_alert_outbox_items"
    _append_header(lines, attempts_name, "Aggregate alert delivery attempts created in the last 24 hours.")
    attempts_rows = _safe_query(
        conn,
        f"""
            SELECT {_allowlist_case('channel', _DELIVERY_CHANNELS)} AS channel,
                   {_allowlist_case('status', _DELIVERY_STATUSES)} AS status,
                   COUNT(*) AS item_count
              FROM alert_delivery_attempts
             WHERE created_at >= ?
             GROUP BY 1, 2
        """,
        (cutoff_24h,),
    )
    if attempts_rows is None:
        del lines[-2:]
    else:
        counts = {
            (channel, status): 0
            for channel in _DELIVERY_CHANNELS
            for status in _DELIVERY_STATUSES
        }
        for row in attempts_rows:
            channel = str(_row_value(row, "channel", 0, "unknown") or "unknown").lower()
            status = str(_row_value(row, "status", 1, "unknown") or "unknown").lower()
            if channel not in _DELIVERY_CHANNELS:
                channel = "unknown"
            if status not in _DELIVERY_STATUSES:
                status = "unknown"
            counts[(channel, status)] += int(_numeric(_row_value(row, "item_count", 2, 0)))
        for channel in _DELIVERY_CHANNELS:
            for status in _DELIVERY_STATUSES:
                lines.append(
                    _metric_line(
                        attempts_name,
                        counts[(channel, status)],
                        {"channel": channel, "status": status},
                    )
                )

    retried_name = "nexora_alert_retried_deliveries_24h"
    _append_header(lines, retried_name, "Alert delivery IDs with more than one recorded attempt in the last 24 hours.")
    retried_count = _safe_scalar(
        conn,
        """
            SELECT COUNT(*)
              FROM (
                    SELECT delivery_id
                      FROM alert_delivery_attempts
                     WHERE created_at >= ?
                     GROUP BY delivery_id
                    HAVING COUNT(*) > 1
              ) retried_deliveries
        """,
        (cutoff_24h,),
    )
    if retried_count is None:
        del lines[-2:]
    else:
        lines.append(_metric_line(retried_name, int(_numeric(retried_count, 0))))

    _append_header(lines, outbox_name, "Aggregate alert delivery outbox items by normalized status.")
    outbox_rows = _safe_query(
        conn,
        f"""
            SELECT {_allowlist_case('status', _OUTBOX_STATUSES)} AS status,
                   COUNT(*) AS item_count
              FROM alert_delivery_outbox
             GROUP BY 1
        """,
    )
    if outbox_rows is None:
        del lines[-2:]
    else:
        counts = {status: 0 for status in _OUTBOX_STATUSES}
        for row in outbox_rows:
            status = str(_row_value(row, "status", 0, "unknown") or "unknown").lower()
            if status not in _OUTBOX_STATUSES:
                status = "unknown"
            counts[status] += int(_numeric(_row_value(row, "item_count", 1, 0)))
        for status in _OUTBOX_STATUSES:
            lines.append(
                _metric_line(
                    outbox_name,
                    counts[status],
                    {"status": status},
                )
            )

    backlog_name = "nexora_alert_outbox_backlog_items"
    oldest_pending_name = "nexora_alert_outbox_oldest_pending_age_seconds"
    oldest_processing_name = "nexora_alert_outbox_oldest_processing_age_seconds"
    expired_execution_leases_name = "nexora_alert_outbox_expired_execution_leases"
    expired_publish_leases_name = "nexora_alert_outbox_expired_publish_leases"
    unpublished_name = "nexora_alert_outbox_unpublished_items"
    for name, help_text in (
        (backlog_name, "Pending alert outbox items by fixed priority."),
        (oldest_pending_name, "Age of the oldest pending alert intent by fixed priority."),
        (oldest_processing_name, "Age of the oldest currently processing alert delivery."),
        (expired_execution_leases_name, "Processing alert deliveries whose PostgreSQL execution lease expired."),
        (expired_publish_leases_name, "Pending alert deliveries whose PostgreSQL broker-publish lease expired."),
        (unpublished_name, "Pending alert deliveries not yet confirmed published for the current generation."),
    ):
        _append_header(lines, name, help_text)

    backlog_rows = _safe_query(
        conn,
        """
            SELECT CASE WHEN priority IN ('critical', 'normal') THEN priority ELSE 'unknown' END AS priority,
                   COUNT(*) FILTER (WHERE status = 'pending') AS pending_count,
                   COALESCE(MAX(GREATEST(EXTRACT(EPOCH FROM (clock_timestamp() - created_at)), 0))
                       FILTER (WHERE status = 'pending'), 0) AS oldest_pending_age_seconds,
                   COUNT(*) FILTER (WHERE status = 'pending'
                       AND (published_generation < dispatch_generation OR published_at IS NULL))
                       AS unpublished_count,
                   COUNT(*) FILTER (WHERE status = 'pending'
                       AND publish_lease_until IS NOT NULL
                       AND publish_lease_until <= clock_timestamp()) AS expired_publish_lease_count,
                   COUNT(*) FILTER (WHERE status = 'processing'
                       AND lease_until <= clock_timestamp()) AS expired_execution_lease_count,
                   COALESCE(MAX(GREATEST(EXTRACT(EPOCH FROM (clock_timestamp() - updated_at)), 0))
                       FILTER (WHERE status = 'processing'), 0) AS oldest_processing_age_seconds
              FROM alert_delivery_outbox
             WHERE status IN ('pending', 'processing')
             GROUP BY 1
        """,
    )
    if backlog_rows is None:
        del lines[-12:]
    else:
        counts = {
            priority: {
                "pending_count": 0,
                "oldest_pending_age_seconds": 0.0,
                "unpublished_count": 0,
                "expired_publish_lease_count": 0,
                "expired_execution_lease_count": 0,
                "oldest_processing_age_seconds": 0.0,
            }
            for priority in ("critical", "normal", "unknown")
        }
        for row in backlog_rows:
            priority = str(_row_value(row, "priority", 0, "unknown") or "unknown").lower()
            if priority not in counts:
                priority = "unknown"
            item = counts[priority]
            for key, index in (
                ("pending_count", 1),
                ("unpublished_count", 3),
                ("expired_publish_lease_count", 4),
                ("expired_execution_lease_count", 5),
            ):
                item[key] = int(_numeric(_row_value(row, key, index, 0), 0))
            for key, index in (
                ("oldest_pending_age_seconds", 2),
                ("oldest_processing_age_seconds", 6),
            ):
                item[key] = max(0.0, _numeric(_row_value(row, key, index, 0), 0))

        for priority, item in counts.items():
            labels = {"priority": priority}
            lines.append(_metric_line(backlog_name, item["pending_count"], labels))
            lines.append(_metric_line(oldest_pending_name, item["oldest_pending_age_seconds"], labels))
            lines.append(_metric_line(unpublished_name, item["unpublished_count"], labels))
            lines.append(_metric_line(expired_publish_leases_name, item["expired_publish_lease_count"], labels))
            lines.append(_metric_line(expired_execution_leases_name, item["expired_execution_lease_count"], labels))
            lines.append(_metric_line(oldest_processing_name, item["oldest_processing_age_seconds"], labels))


def _hardware_stale_after_seconds(sensor: dict[str, Any]) -> float:
    from services.snmp_hardware_poller_service import hardware_stale_after_seconds

    return hardware_stale_after_seconds(sensor)


def _collect_hardware(lines: list[str], conn: Any, now: datetime) -> dict[str, Any]:
    """Expose current normalized hardware samples and per-category capability."""
    from services.snmp_hardware_inventory_service import (
        list_hardware_metric_rows,
        render_hardware_metrics,
    )
    from services.librenms_source_policy import (
        hardware_sensor_trust_cache_key,
        is_trusted_hardware_sensor,
    )
    from services.snmp_hardware_poller_service import DISCOVERY_VERSION

    timings: dict[str, float] = {}
    rows = list_hardware_metric_rows(conn, timings=timings, collection_version=DISCOVERY_VERSION)

    preparation_started = time.perf_counter()
    by_device: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    trust_cache: dict[tuple[Any, ...], bool] = {}
    trust_cache_hits = 0
    trust_cache_misses = 0
    trust_validation_seconds = 0.0
    for row in rows:
        trust_started = time.perf_counter()
        trust_key = hardware_sensor_trust_cache_key(row)
        trusted = trust_cache.get(trust_key)
        if trusted is None:
            trusted = is_trusted_hardware_sensor(row)
            trust_cache[trust_key] = trusted
            trust_cache_misses += 1
        else:
            trust_cache_hits += 1
        trust_validation_seconds += time.perf_counter() - trust_started
        if not trusted:
            continue
        device_id = str(row.get("device_id") or "")
        if not device_id:
            continue
        labels = {
            "tenant_id": row.get("tenant_id"),
            "asset_id": row.get("asset_id") or device_id,
            "device_id": device_id,
            "hostname": row.get("hostname"),
            "site_name": row.get("site_name"),
            "vendor": row.get("vendor"),
            "platform": row.get("platform"),
            "role": row.get("role"),
        }
        if device_id not in by_device:
            by_device[device_id] = (labels, [])
        sensor = row
        last_success = _parse_utc(row.get("last_success"))
        if last_success is not None:
            stale_age_seconds = max(0.0, (now - last_success).total_seconds())
            sensor = dict(row)
            sensor["stale_age_seconds"] = stale_age_seconds
            if (
                str(row.get("last_quality") or "").casefold() == "good"
                and stale_age_seconds > _hardware_stale_after_seconds(row)
            ):
                sensor["last_quality"] = "stale"
        by_device[device_id][1].append(sensor)
    timings["source_validation_ms"] = trust_validation_seconds * 1000
    timings["group_and_stale_ms"] = (time.perf_counter() - preparation_started) * 1000

    render_started = time.perf_counter()
    seen_headers: set[tuple[str, str]] = set()
    render_errors = 0
    for device_id in sorted(by_device):
        labels, sensors = by_device[device_id]
        try:
            rendered = render_hardware_metrics(sensors, labels)
        except Exception as exc:
            logger.warning("Grafana hardware renderer failed for device %s (%s)", device_id, type(exc).__name__)
            render_errors += 1
            continue
        for line in rendered.splitlines():
            if line.startswith("# HELP ") or line.startswith("# TYPE "):
                parts = line.split(" ", 3)
                key = (parts[1], parts[2]) if len(parts) >= 3 else (line, "")
                if key in seen_headers:
                    continue
                seen_headers.add(key)
            lines.append(line)
    timings["device_render_ms"] = (time.perf_counter() - render_started) * 1000

    capability_query_started = time.perf_counter()
    capability_rows = _safe_query(
        conn,
        """
        SELECT c.tenant_id, c.asset_id, c.device_id, d.hostname,
               COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), NULLIF(d.site, ''), '') AS site_name,
               d.vendor, d.platform, d.role, c.source_type, c.component_class,
               c.last_status, c.coverage_complete, c.active_sensor_count,
               c.last_discovered_count, c.reason, c.reason_code, c.rule_version,
               c.discovery_version, c.artifact_version, c.last_success_at
          FROM snmp_hardware_capabilities c
          JOIN devices d ON d.id = c.device_id
          LEFT JOIN physical_assets pa ON pa.id = d.asset_id
         LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
         WHERE (
                c.discovery_version = ?
                -- Review #7: keep the previous version's capability rows until
                -- this device completes a current-version discovery.
                OR (
                    NOT EXISTS (
                        SELECT 1 FROM snmp_hardware_capabilities cv_cur
                         WHERE cv_cur.device_id = c.device_id AND cv_cur.discovery_version = ?
                           AND cv_cur.last_status IN ('success', 'partial', 'not_found')
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM snmp_hardware_sensors cv_sensor
                         WHERE cv_sensor.device_id = c.device_id
                           AND cv_sensor.metadata_json->>'collection_version' = ?
                           AND cv_sensor.lifecycle_status <> 'retired'
                    )
                )
           )
           AND c.source_type IN ('librenms_rule', 'librenms_os_rule', 'librenms_mib_rule', 'standard_mib_fallback')
         ORDER BY c.device_id, c.component_class, c.source_type
        """,
        (DISCOVERY_VERSION, DISCOVERY_VERSION, DISCOVERY_VERSION),
    )
    timings["capability_query_ms"] = (time.perf_counter() - capability_query_started) * 1000
    if capability_rows is None:
        raise RuntimeError("hardware capability inventory query failed")
    capability_render_started = time.perf_counter()
    capability_name = "nexora_hw_capability_status"
    _append_header(lines, capability_name, "Last discovery status for one hardware source and component category.")
    active_count_name = "nexora_hw_capability_active_sensor_count"
    _append_header(lines, active_count_name, "Number of currently active discovered sensors in one hardware category.")
    discovered_count_name = "nexora_hw_capability_last_discovered_count"
    _append_header(lines, discovered_count_name, "Number of sensors in the latest accepted hardware discovery for one category.")
    capability_info_name = "nexora_hw_capability_info"
    _append_header(lines, capability_info_name, "Hardware capability versions and the last discovery reason code.")
    capability_success_name = "nexora_hw_capability_last_success_timestamp_seconds"
    _append_header(lines, capability_success_name, "Unix timestamp of the last complete successful hardware category discovery.")
    allowed_statuses = {"success", "partial", "failed", "unsupported", "not_found"}
    for row in capability_rows:
        status = str(_row_value(row, "last_status", 10, "unknown") or "unknown").casefold()
        if status not in allowed_statuses:
            status = "unknown"
        labels = {
            "tenant_id": _row_value(row, "tenant_id", 0),
            "asset_id": _row_value(row, "asset_id", 1) or _row_value(row, "device_id", 2),
            "device_id": _row_value(row, "device_id", 2),
            "hostname": _row_value(row, "hostname", 3),
            "site_name": _row_value(row, "site_name", 4),
            "vendor": _row_value(row, "vendor", 5),
            "platform": _row_value(row, "platform", 6),
            "role": _row_value(row, "role", 7),
            "source_type": _row_value(row, "source_type", 8),
            "component_class": _row_value(row, "component_class", 9),
            "status": status,
            "coverage_complete": str(bool(_row_value(row, "coverage_complete", 11))).lower(),
        }
        # Review #16: free-text ``reason`` is no longer a label (unbounded
        # cardinality, new series on every wording change). Counts and the
        # success timestamp use only the stable identity so they stay one
        # series across status changes; versions and reason_code live on the
        # info metric.
        identity_labels = {
            key: value for key, value in labels.items()
            if key not in {"status", "coverage_complete"}
        }
        info_labels = {
            **labels,
            "reason_code": str(_row_value(row, "reason_code", 15, "") or ""),
            "rule_version": str(_row_value(row, "rule_version", 16, "") or ""),
            "discovery_version": str(_row_value(row, "discovery_version", 17, "") or ""),
            "artifact_version": str(_row_value(row, "artifact_version", 18, "") or ""),
        }
        lines.append(_metric_line(capability_name, 1, {**labels, "reason_code": info_labels["reason_code"]}))
        active_count = max(0, int(_numeric(_row_value(row, "active_sensor_count", 12, 0))))
        discovered_count = max(0, int(_numeric(_row_value(row, "last_discovered_count", 13, 0))))
        lines.append(_metric_line(active_count_name, active_count, identity_labels))
        lines.append(_metric_line(discovered_count_name, discovered_count, identity_labels))
        lines.append(_metric_line(capability_info_name, 1, info_labels))
        successful_at = _parse_utc(_row_value(row, "last_success_at", 19))
        if successful_at is not None:
            lines.append(_metric_line(capability_success_name, successful_at.timestamp(), identity_labels))

    render_error_name = "nexora_hw_sensor_render_errors"
    _append_header(lines, render_error_name, "Number of devices whose hardware metrics could not be rendered during this scrape.")
    lines.append(_metric_line(render_error_name, render_errors))
    timings["capability_render_ms"] = (time.perf_counter() - capability_render_started) * 1000
    return {
        **timings,
        "sensor_rows": len(rows),
        "device_count": len(by_device),
        "capability_rows": len(capability_rows),
        "render_errors": render_errors,
        "trust_cache_hits": trust_cache_hits,
        "trust_cache_misses": trust_cache_misses,
    }


@router.get("/metrics", include_in_schema=False)
def grafana_metrics() -> Response:
    """Return monitoring aggregates and asset-scoped metrics for the internal scraper."""
    return _cached_scrape_response("metrics", _build_grafana_metrics)


def _collect_wan_endpoint_metrics(lines: list[str], conn) -> None:
    """Publish port evidence through the existing global asset datasource scope."""
    from services.wan_link_service import endpoint_packet_rates

    rows = _safe_query(conn, """
        SELECT DISTINCT ON (e.tenant_id, i.id)
               e.tenant_id, COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, e.if_index,
               i.id AS interface_id, e.side, e.measurement_scope,
               s.admin_status, s.oper_status, s.collection_status, s.counter_orientation,
               s.download_bps, s.upload_bps, s.download_util_pct, s.upload_util_pct,
               s.sampled_at, EXTRACT(EPOCH FROM s.sampled_at) AS sampled_timestamp,
               GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) AS max_gap,
               s.device_uptime_cs, s.counter_discontinuity_time, s.in_errors, s.out_errors, s.in_discards, s.out_discards,
               p.sampled_at AS prev_sampled_at, p.collection_status AS prev_collection_status,
               p.device_uptime_cs AS prev_device_uptime_cs, p.counter_discontinuity_time AS prev_counter_discontinuity_time,
               p.in_errors AS prev_in_errors, p.out_errors AS prev_out_errors, p.in_discards AS prev_in_discards, p.out_discards AS prev_out_discards,
               s.sampled_at BETWEEN CURRENT_TIMESTAMP
                   - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                   AND CURRENT_TIMESTAMP AS fresh
          FROM wan_link_endpoints e
          JOIN wan_links l ON l.id = e.link_id AND l.tenant_id = e.tenant_id AND l.enabled
          JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id AND d.snmp_collection_enabled
          JOIN interfaces i ON i.id = e.interface_id AND i.device_id = e.device_id AND i.if_index = e.if_index
          JOIN LATERAL (
              SELECT s.*
                FROM wan_endpoint_samples s
               WHERE s.link_id = e.link_id AND s.tenant_id = e.tenant_id AND s.side = e.side
                 AND s.endpoint_id = e.id AND s.measurement_binding_version = e.measurement_binding_version
               ORDER BY s.sampled_at DESC LIMIT 1
          ) s ON TRUE
          LEFT JOIN LATERAL (
              SELECT p.sampled_at, p.collection_status, p.device_uptime_cs, p.counter_discontinuity_time,
                     p.in_errors, p.out_errors, p.in_discards, p.out_discards
                FROM wan_endpoint_samples p
               WHERE p.link_id = e.link_id AND p.tenant_id = e.tenant_id AND p.side = e.side
                 AND p.endpoint_id = e.id AND p.measurement_binding_version = e.measurement_binding_version
                 AND p.sampled_at < s.sampled_at
               ORDER BY p.sampled_at DESC LIMIT 1
          ) p ON TRUE
         WHERE e.endpoint_type = 'managed' AND s.sampled_at <= CURRENT_TIMESTAMP
         ORDER BY e.tenant_id, i.id, s.sampled_at DESC, e.id
    """)
    if rows is None:
        return
    traffic_name = "nexora_wan_endpoint_port_bps"
    status_name = "nexora_wan_endpoint_port_up"
    timestamp_name = "nexora_wan_endpoint_last_sample_timestamp_seconds"
    utilization_name = "nexora_wan_endpoint_contract_utilization_percent"
    packets_name = "nexora_wan_endpoint_packet_rate"
    total_name = "nexora_wan_dedicated_a_port_traffic_bps"
    _append_header(lines, traffic_name, "WAN endpoint interface ingress or egress rate in bits per second.")
    _append_header(lines, status_name, "WAN endpoint interface state, 1 up and 0 explicitly down.")
    _append_header(lines, timestamp_name, "Timestamp of the latest sample for the current WAN endpoint binding.")
    _append_header(lines, utilization_name, "Contract utilization percent for a dedicated A endpoint only.")
    _append_header(lines, packets_name, "Current interface error or discard rate in packets per second.")
    totals: dict[str, float] = {}
    for sample in rows:
        labels = {"tenant_id": sample["tenant_id"], "asset_id": sample["asset_id"],
                  "interface_id": sample["interface_id"], "ifIndex": str(sample["if_index"])}
        lines.append(_metric_line(timestamp_name, sample["sampled_timestamp"], labels))
        if not sample["fresh"] or sample["collection_status"] != "success":
            continue
        admin = str(sample["admin_status"]).lower().replace(" ", "_").replace("-", "_")
        oper = sample["oper_status"]
        if admin in {"down", "administratively_down"} or oper == "down":
            lines.append(_metric_line(status_name, 0, labels))
        elif admin in {"up", "1"} and oper in {"up", "1"}:
            lines.append(_metric_line(status_name, 1, labels))
        ingress, egress = sample["download_bps"], sample["upload_bps"]
        if sample["counter_orientation"] == "reversed":
            ingress, egress = egress, ingress
        for direction, rate in (("in", ingress), ("out", egress)):
            if rate is not None:
                lines.append(_metric_line(traffic_name, rate, {**labels, "direction": direction}))
        if sample["side"] == "A" and sample["measurement_scope"] == "dedicated":
            for direction, rate in (("a_to_z", egress), ("z_to_a", ingress)):
                if rate is not None:
                    totals[direction] = totals.get(direction, 0) + float(rate)
            for direction in ("download", "upload"):
                if sample[f"{direction}_util_pct"] is not None:
                    lines.append(_metric_line(utilization_name, sample[f"{direction}_util_pct"], {**labels, "direction": direction}))
        fields = ("sampled_at", "collection_status", "device_uptime_cs", "counter_discontinuity_time", "in_errors", "out_errors", "in_discards", "out_discards")
        previous = {field: sample[f"prev_{field}"] for field in fields} if sample["prev_sampled_at"] else None
        rates = endpoint_packet_rates(sample, previous, sample["max_gap"])
        for direction in ("in", "out"):
            for kind in ("error", "discard"):
                rate = rates.get(f"{direction}_{kind}_rate")
                if rate is not None:
                    lines.append(_metric_line(packets_name, rate, {**labels, "direction": direction, "kind": kind}))
    _append_header(lines, total_name, "Traffic for fresh dedicated A ports, each physical interface counted once.")
    for direction, total in totals.items():
        lines.append(_metric_line(total_name, total, {"direction": direction}))


def _collect_interface_capacity(lines: list[str], conn, now: datetime) -> None:
    from services.interface_carrier_capacity import (
        MEMBER_SPEED_METRIC_NAME, MEMBER_SPEED_UNKNOWN_METRIC_NAME, METRIC_NAME, REASON_METRIC_NAME,
        REFRESH_INTERVAL_MINUTES, SNAPSHOT_DOMAIN,
    )

    cutoff = (now - timedelta(minutes=REFRESH_INTERVAL_MINUTES * 2)).replace(microsecond=0).isoformat()
    rows = _safe_query(conn, """
        SELECT COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') AS tenant_id,
               COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, d.ip_address, s.metadata_json
          FROM cmdb_collection_snapshots s JOIN devices d ON d.id = s.device_id
         WHERE s.domain = ? AND s.attempt_status = 'success' AND s.transport = 'snmp'
           AND s.observed_at >= ? AND s.record_count > 0
           AND d.snmp_collection_enabled AND LOWER(d.status) = 'online'
    """, (SNAPSHOT_DOMAIN, cutoff))
    if rows is None:
        return
    _append_header(lines, METRIC_NAME, "Observed shared aggregate capacity for a VLAN interface in bits per second.")
    _append_header(lines, REASON_METRIC_NAME, "Reason why a VLAN interface has no verified carrier capacity.")
    _append_header(lines, MEMBER_SPEED_METRIC_NAME, "SNMP interface speed in bits per second for an observed carrier member.")
    _append_header(lines, MEMBER_SPEED_UNKNOWN_METRIC_NAME, "Observed carrier member without a reported speed.")
    for snapshot in rows:
        metadata = json.loads(snapshot["metadata_json"])
        if metadata["device_ip"] != str(snapshot["ip_address"] or ""):
            continue
        for capacity in metadata["capacities"]:
            identity = {
                "tenant_id": snapshot["tenant_id"],
                "asset_id": snapshot["asset_id"],
                "ifIndex": str(capacity["if_index"]),
                "ifName": capacity["interface_name"],
            }
            if "reason" in capacity:
                lines.append(_metric_line(REASON_METRIC_NAME, 1, {
                    **identity, "capacity_status": capacity["reason"],
                }))
            else:
                lines.append(_metric_line(METRIC_NAME, capacity["capacity_bps"], {
                    **identity, "carrier_ifName": capacity["carrier_ifName"],
                }))
            for member in capacity.get("members", []):
                speed_bps = member["speed_bps"]
                name = MEMBER_SPEED_METRIC_NAME if speed_bps is not None else MEMBER_SPEED_UNKNOWN_METRIC_NAME
                lines.append(_metric_line(name, speed_bps if speed_bps is not None else 1, {
                    **identity,
                    "carrier_ifName": capacity["carrier_ifName"],
                    "member_ifName": member["member_ifName"],
                    "member_state": member["state"],
                }))


def _collect_wan_probe_queue(lines: list[str], conn, cutoff: str) -> None:
    rows = _safe_query(conn, """
        SELECT state, COUNT(*) AS task_count,
               MAX(EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - ready_at)))
                   FILTER (WHERE state = 'pending' AND ready_at <= CURRENT_TIMESTAMP) AS oldest_seconds,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (finished_at - started_at)))
                   FILTER (WHERE state = 'completed' AND started_at IS NOT NULL) AS execution_seconds,
               PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (finished_at - started_at)))
                   FILTER (WHERE state = 'completed' AND started_at IS NOT NULL) AS execution_p99,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (started_at - ready_at)))
                   FILTER (WHERE state = 'completed' AND started_at >= ready_at) AS schedule_wait_p95
          FROM wan_probe_queue_tasks
         WHERE scheduled_at >= ? OR state IN ('pending', 'running')
         GROUP BY state
    """, (cutoff,))
    if rows is None:
        return
    by_state = {row["state"]: row for row in rows}
    task_metric = "nexora_wan_probe_queue_tasks"
    _append_header(lines, task_metric, "WAN probe queue tasks in the last hour, plus outstanding tasks.")
    for state in ("pending", "running", "completed", "expired"):
        count = by_state[state]["task_count"] if state in by_state else 0
        lines.append(_metric_line(task_metric, count, {"state": state}))
    oldest = by_state.get("pending")
    name = "nexora_wan_probe_queue_oldest_ready_seconds"
    _append_header(lines, name, "Age of the oldest runnable WAN probe task.")
    lines.append(_metric_line(name, oldest["oldest_seconds"] or 0 if oldest else 0))
    completed = by_state.get("completed")
    if completed and completed["execution_seconds"] is not None:
        name = "nexora_wan_probe_execution_p95_seconds"
        _append_header(lines, name, "WAN probe execution and persistence P95 in the last hour.")
        lines.append(_metric_line(name, completed["execution_seconds"]))
    if completed:
        for metric, column, description in (
            ("nexora_wan_probe_execution_p99_seconds", "execution_p99", "WAN probe execution and persistence P99 in the last hour."),
            ("nexora_wan_probe_schedule_wait_p95_seconds", "schedule_wait_p95", "WAN probe P95 time between eligibility and start in the last hour."),
        ):
            if completed[column] is not None:
                _append_header(lines, metric, description)
                lines.append(_metric_line(metric, completed[column]))

    errors = _safe_query(conn, """
        SELECT error_type, CASE WHEN execution_status = 'completed' AND success IS TRUE THEN 'reply'
                    WHEN execution_status = 'completed' AND success IS FALSE AND sent_count > 0 AND received_count = 0 THEN 'no_reply'
                    WHEN execution_status IN ('skipped', 'unsupported') THEN execution_status ELSE 'unknown_or_error' END AS outcome,
               COUNT(*) AS amount FROM wan_line_probe_samples
         WHERE scheduled_at >= ? AND protocol = 'ICMP_PING' GROUP BY 1, 2
    """, (cutoff,))
    if errors is not None:
        metric = "nexora_wan_icmp_execution_errors"
        _append_header(lines, metric, "ICMP monitoring capability failures in the last hour.")
        by_error: dict[str, int] = {}
        by_outcome: dict[str, int] = {}
        for row in errors:
            by_error[row["error_type"]] = by_error.get(row["error_type"], 0) + row["amount"]
            outcome = row["outcome"]
            by_outcome[outcome] = by_outcome.get(outcome, 0) + row["amount"]
        for reason in ("ICMP_TOOL_MISSING", "ICMP_PERMISSION_DENIED", "ICMP_EXECUTION_TIMEOUT",
                       "NETWORK_UNREACHABLE", "SOURCE_BIND_UNSUPPORTED", "VRF_UNSUPPORTED", "VRF_UNAVAILABLE"):
            lines.append(_metric_line(metric, by_error.get(reason, 0), {"reason": reason.lower()}))
        metric = "nexora_wan_icmp_probe_outcomes"
        _append_header(lines, metric, "Measured ICMP outcomes and separate execution states in the last hour.")
        for outcome in ("reply", "no_reply", "skipped", "unsupported", "unknown_or_error"):
            lines.append(_metric_line(metric, by_outcome.get(outcome, 0), {"outcome": outcome}))


def _collect_wan_nqa(lines: list[str], conn) -> None:
    rows = _safe_query(conn, """
        SELECT b.adapter, COUNT(*) AS configured, COUNT(*) FILTER (
                   WHERE e.device_id = b.device_id AND e.measurement_binding_version = b.endpoint_version
                     AND b.poll_status IN ('current', 'unchanged')
                     AND s.sampled_at BETWEEN CURRENT_TIMESTAMP - INTERVAL '120 seconds' AND CURRENT_TIMESTAMP
               ) AS fresh
          FROM wan_nqa_bindings b JOIN wan_link_endpoints e ON e.id = b.endpoint_id
          JOIN wan_links l ON l.id = b.link_id AND l.enabled IS TRUE
          LEFT JOIN LATERAL (
              SELECT sampled_at FROM wan_nqa_samples
               WHERE binding_id = b.id AND generation = b.sample_generation
               ORDER BY sampled_at DESC LIMIT 1
          ) s ON TRUE
         GROUP BY b.adapter
    """)
    if rows is None:
        return
    metric = "nexora_wan_nqa_instances"
    _append_header(lines, metric, "Existing WAN NQA or IP SLA instances and fresh observations.")
    by_adapter = {row["adapter"]: row for row in rows}
    for adapter in ("huawei_icmp", "h3c_icmp", "cisco_echo"):
        for status in ("configured", "fresh"):
            value = by_adapter[adapter][status] if adapter in by_adapter else 0
            lines.append(_metric_line(metric, value, {"adapter": adapter, "status": status}))


def _build_grafana_metrics() -> tuple[bytes, int, str]:
    now = datetime.now(timezone.utc)
    cutoffs = {
        "1h": (now - timedelta(hours=1)).replace(microsecond=0).isoformat(),
        "24h": (now - timedelta(hours=24)).replace(microsecond=0).isoformat(),
    }
    lines: list[str] = []
    database_available = 0
    conn = None
    source_states = {
        source: {
            "query_count": 0,
            "successful_query_count": 0,
            "error_category": None,
            "duration_seconds": 0.0,
            "up": 0,
        }
        for source in _METRICS_SOURCE_NAMES
    }
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1").fetchone()
        database_available = 1
        collectors: tuple[tuple[str, Callable[[], None]], ...] = (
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
        # Keep scraping healthy if the database is temporarily unavailable.
        logger.warning("Grafana metrics database unavailable (%s)", type(exc).__name__)
        category = _metric_query_error_category(exc)
        for state in source_states.values():
            state["error_category"] = category
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    health_lines: list[str] = []
    _append_header(
        health_lines,
        "nexora_monitoring_database_available",
        "Whether the application can execute a simple database query.",
    )
    health_lines.append(_metric_line("nexora_monitoring_database_available", database_available))
    source_health_lines: list[str] = []
    _append_metric_source_health(source_health_lines, source_states)
    backend_runtime_lines: list[str] = []
    try:
        _append_backend_runtime_metrics(backend_runtime_lines)
    except Exception as exc:
        logger.debug("Backend runtime metrics unavailable (%s)", type(exc).__name__)
    snmp_observability_lines: list[str] = []
    try:
        from services.network_access_limiter import get_network_access_limiter
        from services.snmp_observability import render_snmp_observability_metrics

        snmp_observability_lines = render_snmp_observability_metrics(
            get_network_access_limiter().snapshot()
        )
    except Exception as exc:
        # Internal service metrics must not take down the application scrape.
        logger.debug("SNMP observability metrics unavailable (%s)", type(exc).__name__)
    lines = health_lines + source_health_lines + backend_runtime_lines + lines + snmp_observability_lines
    body = "\n".join(line for line in lines if line) + ("\n" if lines else "")
    return body.encode("utf-8"), 200, "text/plain; version=0.0.4; charset=utf-8"


@router.get("/hardware-metrics", include_in_schema=False)
def grafana_hardware_metrics() -> Response:
    """Export per-device hardware series separately from low-cardinality API metrics."""
    return _cached_scrape_response("hardware_metrics", _build_grafana_hardware_metrics)


def _build_grafana_hardware_metrics() -> tuple[bytes, int, str]:
    scrape_started = time.perf_counter()
    lines: list[str] = []
    conn = None
    scrape_stats: dict[str, Any] = {}
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1").fetchone()
        scrape_stats = _collect_hardware(lines, conn, datetime.now(timezone.utc))
    except Exception as exc:
        logger.warning("Grafana hardware metrics unavailable (%s)", type(exc).__name__)
        return (
            b"hardware metrics temporarily unavailable\n",
            503,
            "text/plain; charset=utf-8",
        )
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    body = "\n".join(line for line in lines if line) + ("\n" if lines else "")
    body_encoded = body.encode("utf-8")
    body_bytes = len(body_encoded)
    logger.info(
        "Grafana hardware metrics scrape sensor_rows=%d devices=%d capabilities=%d "
        "render_errors=%d sensor_query_ms=%.1f sensor_decode_ms=%.1f "
        "source_validation_ms=%.1f trust_cache_hits=%d trust_cache_misses=%d "
        "group_stale_ms=%.1f device_render_ms=%.1f capability_query_ms=%.1f "
        "capability_render_ms=%.1f total_ms=%.1f response_bytes=%d",
        int(scrape_stats.get("sensor_rows", 0)),
        int(scrape_stats.get("device_count", 0)),
        int(scrape_stats.get("capability_rows", 0)),
        int(scrape_stats.get("render_errors", 0)),
        float(scrape_stats.get("sensor_query_ms", 0.0)),
        float(scrape_stats.get("sensor_decode_ms", 0.0)),
        float(scrape_stats.get("source_validation_ms", 0.0)),
        int(scrape_stats.get("trust_cache_hits", 0)),
        int(scrape_stats.get("trust_cache_misses", 0)),
        float(scrape_stats.get("group_and_stale_ms", 0.0)),
        float(scrape_stats.get("device_render_ms", 0.0)),
        float(scrape_stats.get("capability_query_ms", 0.0)),
        float(scrape_stats.get("capability_render_ms", 0.0)),
        (time.perf_counter() - scrape_started) * 1000,
        body_bytes,
    )
    return body_encoded, 200, "text/plain; version=0.0.4; charset=utf-8"


__all__ = ["router", "grafana_metrics", "grafana_hardware_metrics"]
