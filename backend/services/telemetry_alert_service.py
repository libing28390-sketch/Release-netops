"""VictoriaMetrics-backed alert evaluation for Huawei, H3C, and Cisco gRPC Telemetry metrics."""

from __future__ import annotations

import json
import logging
import math
import os
import urllib.parse
import urllib.request
from typing import Any

from database import get_db_connection
from database.core import _USE_PG

logger = logging.getLogger("services.telemetry_alert")

_METRIC_SPECS: tuple[dict[str, Any], ...] = (
    {
        "kind": "cpu",
        "rule_metric_type": "cpu",
        "dedupe_prefix": "cpu_high:telemetry",
        "title": "Telemetry CPU Usage High",
        "unit": "%",
        "label_zh": "Telemetry CPU 利用率",
        "promql": (
            'max by (device_id) (last_over_time({'
            '__name__=~"nexora_telemetry_(huawei_cpu_system_usage|h3c_cpu_usage_percent|cisco_cpu_usage_percent)",'
            'simulated!="true"'
            '}[5m]))'
        ),
    },
    {
        "kind": "memory",
        "rule_metric_type": "memory",
        "dedupe_prefix": "mem_high:telemetry",
        "title": "Telemetry Memory Usage High",
        "unit": "%",
        "label_zh": "Telemetry 内存利用率",
        "promql": (
            'max by (device_id) (last_over_time({'
            '__name__=~"nexora_telemetry_(huawei_memory_os_usage|h3c_memory_usage_percent|cisco_memory_usage_percent)",'
            'simulated!="true"'
            '}[5m]))'
        ),
    },
    {
        "kind": "temperature",
        "rule_metric_type": "temperature_high",
        "dedupe_prefix": "temp_high:telemetry",
        "title": "Telemetry Temperature High",
        "unit": "°C",
        "label_zh": "Telemetry 板卡温度",
        "promql": (
            'max by (device_id) (last_over_time({'
            '__name__=~"nexora_telemetry_(huawei_board_temperature_celsius|h3c_board_temperature_celsius|cisco_board_temperature_celsius)",'
            'simulated!="true"'
            '}[5m]))'
        ),
    },
)


def _vm_base_url() -> str:
    return os.environ.get("VICTORIAMETRICS_URL", "http://victoriametrics:8428").strip().rstrip("/")


def _query_vm_instant(promql: str, *, base_url: str | None = None, timeout: float = 3.0) -> tuple[bool, dict[str, float]]:
    """Query VictoriaMetrics /api/v1/query and return ``(reachable, {device_id: float_value})``."""
    target_base = (base_url if base_url is not None else _vm_base_url()).strip().rstrip("/")
    if not target_base:
        return False, {}
    url = f"{target_base}/api/v1/query?{urllib.parse.urlencode({'query': promql})}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if not (200 <= int(getattr(resp, "status", 200)) < 300):
                return False, {}
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        logger.debug("VictoriaMetrics query unreachable for telemetry alert evaluation", exc_info=True)
        return False, {}

    if not isinstance(payload, dict) or payload.get("status") != "success":
        return False, {}
    data = payload.get("data")
    results = data.get("result") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return True, {}

    values: dict[str, float] = {}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        metric = entry.get("metric")
        raw_val = entry.get("value")
        if not isinstance(metric, dict) or not isinstance(raw_val, (list, tuple)) or len(raw_val) < 2:
            continue
        device_id = str(metric.get("device_id") or "").strip()
        if not device_id:
            continue
        try:
            numeric = float(raw_val[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(numeric):
            values[device_id] = numeric
    return True, values


def _load_devices_by_id(device_ids: set[str]) -> dict[str, dict[str, Any]]:
    if not device_ids or not _USE_PG:
        return {}
    ordered_ids = sorted(device_ids)
    placeholders = ",".join("?" for _ in ordered_ids)
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM devices WHERE id IN ({placeholders})",
            tuple(ordered_ids),
        ).fetchall()
        devices: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(row) if isinstance(row, dict) else {k: row[k] for k in row.keys()}
            dev_id = str(item.get("id") or "")
            if dev_id:
                devices[dev_id] = item
        return devices
    finally:
        conn.close()


def evaluate_telemetry_alerts(*, base_url: str | None = None) -> dict[str, Any]:
    """Evaluate fresh non-simulated Telemetry CPU/memory/temperature metrics against platform alert rules."""
    from services.background_monitor_service import resolve_alert_rule, set_alert_state

    samples_by_kind: dict[str, dict[str, float]] = {}
    all_device_ids: set[str] = set()
    vm_available = False

    for spec in _METRIC_SPECS:
        reachable, values = _query_vm_instant(spec["promql"], base_url=base_url)
        if not reachable:
            return {
                "vm_available": False,
                "evaluated": 0,
                "alerts_active": 0,
                "alerts_resolved": 0,
            }
        vm_available = True
        samples_by_kind[spec["kind"]] = values
        all_device_ids.update(values.keys())

    if not all_device_ids:
        return {
            "vm_available": vm_available,
            "evaluated": 0,
            "alerts_active": 0,
            "alerts_resolved": 0,
        }

    devices = _load_devices_by_id(all_device_ids)
    evaluated = 0
    alerts_active = 0
    alerts_resolved = 0

    for spec in _METRIC_SPECS:
        values = samples_by_kind.get(spec["kind"], {})
        for device_id, metric_value in values.items():
            device = devices.get(device_id)
            if not device:
                continue
            ip = str(device.get("ip_address") or "")
            hostname = str(device.get("hostname") or device_id)
            dev_label = f"{hostname} ({ip})" if ip else hostname
            rule = resolve_alert_rule(spec["rule_metric_type"], device_row=device, ip_address=ip)
            threshold = float(rule["threshold"]) if rule and rule.get("threshold") is not None else None
            if not rule or threshold is None:
                continue
            evaluated += 1
            dedupe_key = f"{spec['dedupe_prefix']}:{device_id}"
            is_active = float(metric_value) >= threshold
            severity = str(rule.get("severity") or "major")
            unit = spec["unit"]
            if is_active:
                alerts_active += 1
                message = f"{dev_label} {spec['label_zh']}达到 {metric_value:.1f}{unit}，超过阈值 {threshold:g}{unit}"
            else:
                alerts_resolved += 1
                message = f"{dev_label} {spec['label_zh']}已恢复（当前 {metric_value:.1f}{unit}）"
            set_alert_state(
                dedupe_key,
                is_active,
                severity,
                spec["title"],
                message,
                device_id,
                ip_address=ip,
                status="active" if is_active else "resolved",
                rule=rule,
                source="telemetry_monitor",
            )

    return {
        "vm_available": vm_available,
        "evaluated": evaluated,
        "alerts_active": alerts_active,
        "alerts_resolved": alerts_resolved,
    }
