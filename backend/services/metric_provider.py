"""Metric Provider abstraction for the native -> shadow -> VM migration."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote, urlencode, urlparse, urlunparse
from urllib.request import Request, ProxyHandler, build_opener

try:
    import httpx
except ImportError:  # pragma: no cover - fallback when httpx is absent
    httpx = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_VM_CLIENT_LOCK = threading.Lock()
_VM_HTTP_CLIENTS: dict[tuple[str, float], Any] = {}
_VM_CIRCUIT_LOCK = threading.Lock()
_VM_UNREACHABLE_UNTIL: dict[str, float] = {}
_VM_QUERY_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="vm-query")


def _vm_cooldown_seconds() -> float:
    raw = os.environ.get("VICTORIAMETRICS_UNREACHABLE_COOLDOWN_SECONDS", "15")
    try:
        return max(0.0, min(120.0, float(raw)))
    except (TypeError, ValueError):
        return 15.0


def reset_vm_circuit_breaker(base_url: str | None = None) -> None:
    """Clear VictoriaMetrics unreachable cooldown state (used by tests/recovery)."""
    with _VM_CIRCUIT_LOCK:
        if base_url:
            _VM_UNREACHABLE_UNTIL.pop(base_url, None)
        else:
            _VM_UNREACHABLE_UNTIL.clear()


def _get_vm_http_client(base_url: str, timeout_seconds: float) -> Any:
    if httpx is None:
        return None
    key = (base_url, float(timeout_seconds))
    with _VM_CLIENT_LOCK:
        client = _VM_HTTP_CLIENTS.get(key)
        if client is None or getattr(client, "is_closed", False):
            # trust_env=False mirrors ProxyHandler({}) so ambient HTTP(S)_PROXY
            # never intercepts internal Docker/localhost VictoriaMetrics calls.
            client = httpx.Client(
                base_url=base_url,
                timeout=httpx.Timeout(timeout_seconds, connect=min(2.5, timeout_seconds)),
                limits=httpx.Limits(
                    max_connections=32,
                    max_keepalive_connections=16,
                    keepalive_expiry=30.0,
                ),
                headers={"Accept": "application/json", "User-Agent": "nexora-monitoring/1"},
                trust_env=False,
            )
            _VM_HTTP_CLIENTS[key] = client
        return client


def _default_connection_factory():
    from database import get_db_connection
    return get_db_connection()

ALLOWED_METRICS = {
    "cpu_usage_percent", "memory_usage_percent", "temperature_celsius",
    "interface_admin_status", "interface_oper_status", "interface_speed_bps",
    "interface_rx_bps", "interface_tx_bps", "interface_in_errors_rate",
    "interface_out_errors_rate", "interface_in_discards_rate", "interface_out_discards_rate",
    "device_uptime_seconds", "in_bps", "out_bps", "bw_in_pct", "bw_out_pct",
    "wireless_ap_online_count", "wireless_client_online_count",
}

CANONICAL_PROMQL = {
    "device_uptime_seconds": "sysUpTime",
    "cpu_usage_percent": "nexora_hw_cpu_usage_percent",
    "memory_usage_percent": "nexora_hw_memory_usage_percent",
    "temperature_celsius": "nexora_hw_temperature_celsius",
    "wireless_ap_online_count": "nexora_wireless_sensor_value",
    "wireless_client_online_count": "nexora_wireless_sensor_value",
    "interface_admin_status": "ifAdminStatus",
    "interface_oper_status": "ifOperStatus",
    "interface_speed_bps": "ifHighSpeed * 1000000",
    "interface_rx_bps": "rate(ifHCInOctets[5m]) * 8",
    "interface_tx_bps": "rate(ifHCOutOctets[5m]) * 8",
    "interface_in_errors_rate": "rate(ifInErrors[5m])",
    "interface_out_errors_rate": "rate(ifOutErrors[5m])",
    "interface_in_discards_rate": "rate(ifInDiscards[5m])",
    "interface_out_discards_rate": "rate(ifOutDiscards[5m])",
}
HARDWARE_METRIC_KEYS = frozenset({
    "cpu_usage_percent", "memory_usage_percent", "temperature_celsius",
})
NORMALIZED_PROVIDER_METRIC_KEYS = HARDWARE_METRIC_KEYS | frozenset({
    "wireless_ap_online_count", "wireless_client_online_count",
    # sysUpTime is scraped by the generic SNMP system module.  It has no
    # trusted PostgreSQL snapshot source, so native mode must leave it empty
    # and shadow mode must query VictoriaMetrics.
    "device_uptime_seconds",
})
LIBRENMS_WIRELESS_SOURCE_MATCHER = 'source_type=~"librenms_rule|librenms_mib_rule"'
LIBRENMS_HARDWARE_SOURCE_MATCHER = 'source_type=~"librenms_rule|librenms_os_rule|librenms_mib_rule"'
SYSUPTIME_LOOKBACK = "20m"
LEGACY_HARDWARE_METRIC_NAMES = frozenset({
    "cpmCPUTotal1minRev", "hh3cEntityExtCpuUsage", "hwEntityCpuUsage",
    "ruijieCpuCostRate", "jnxOperatingCPU", "fnSysCpuUsage", "zteCpuRate",
    "mpCpuUtilization5Min", "dptechCpuUsage", "hillstoneCPUUtilization",
    "sangforCpuUsage", "dcnCpuUsage", "hh3cEntityExtMemUsage",
    "hwEntityMemUsage", "ruijieMemoryPoolCurrentUtilization",
    "jnxOperatingBuffer", "fnSysMemUsage", "zteMemRate", "mpMemoryUtilization",
    "dptechMemUsage", "hillstoneMemoryUtilization", "sangforMemUsage",
    "dcnMemUsage", "hh3cEntityExtTemperature", "hwEntityTemperature",
    "ruijieDeviceTemperature", "jnxOperatingTemp", "entSensorValue",
    "zteTemperature", "mpTemperature", "dptechTemperature",
    "dcnTemperature", "hwWlanCurJointApNum", "hh3cDot11CurrOnlineAPNum",
    "ruijieApcOnlineApNum", "ruijieApcTotalApNum", "cLApTotalUpAPs",
    "wlsxSysExtAccessPointsNum", "ruckusZDTotalNumAP",
    "hh3cDot11CurrAssocUserNum", "ruijieApcTotalStaNum",
    "cLSysTotalNumOfClients", "wlsxSysExtStationsNum", "ruckusZDTotalNumSta",
    "hwWlanSsid2gStaCnt", "hwWlanSsid5gStaCnt",
})


def _uses_normalized_external_metric(metric_key: str) -> bool:
    return (
        metric_key in NORMALIZED_PROVIDER_METRIC_KEYS
        or metric_key.startswith(("nexora_hw_", "nexora_wireless_"))
    )


def _promql_string(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=True)


def _asset_matcher(asset_ids: Sequence[str], *, label: str = "asset_id") -> str:
    if label not in {"asset_id", "nexora_asset_id"}:
        raise ValueError("Unsupported telemetry asset label")
    values = sorted({str(value).strip() for value in asset_ids if str(value).strip()})
    if not values:
        raise ValueError("Telemetry asset scope must not be empty")
    if len(values) == 1:
        return f"{label}={_promql_string(values[0])}"
    pattern = "^(?:" + "|".join(re.escape(value) for value in values) + ")$"
    return f"{label}=~{_promql_string(pattern)}"


def build_scoped_metric_selector(
    metric_name: str,
    *,
    tenant_id: str,
    asset_ids: Sequence[str],
    asset_label: str = "asset_id",
) -> str:
    """Build a selector scoped to server-authorized tenant and asset IDs."""
    if not isinstance(metric_name, str) or not re.fullmatch(r"[a-zA-Z_:][a-zA-Z0-9_:]*", metric_name):
        raise ValueError("Unsupported metric name")
    normalized_tenant = str(tenant_id or "").strip()
    if not normalized_tenant:
        raise ValueError("Telemetry tenant scope must not be empty")
    return (
        f"{metric_name}{{tenant_id={_promql_string(normalized_tenant)},"
        f"{_asset_matcher(asset_ids, label=asset_label)}}}"
    )


def normalized_hardware_metric_query(
    metric_key: str,
    *,
    asset_id: str | None = None,
    tenant_id: str | None = None,
    asset_ids: Sequence[str] | None = None,
    asset_label: str = "asset_id",
) -> str:
    metric_name = CANONICAL_PROMQL.get(metric_key, metric_key)
    if not isinstance(metric_name, str) or not re.fullmatch(r"nexora_hw_[A-Za-z0-9_]+", metric_name):
        raise ValueError("Unsupported normalized hardware metric")
    if tenant_id is not None or asset_ids is not None:
        if tenant_id is None or asset_ids is None:
            raise ValueError("Tenant and asset scopes must be supplied together")
        selector = build_scoped_metric_selector(
            metric_name,
            tenant_id=tenant_id,
            asset_ids=asset_ids,
            asset_label=asset_label,
        )
        return f"{selector[:-1]},{LIBRENMS_HARDWARE_SOURCE_MATCHER}}}"

    matchers: list[str] = []
    if asset_id:
        escaped_asset_id = str(asset_id).replace("\\", "\\\\").replace('"', '\\"')
        match_op = "=~" if "|" in str(asset_id) else "="
        matchers.append(f'asset_id{match_op}"{escaped_asset_id}"')
    matchers.append(LIBRENMS_HARDWARE_SOURCE_MATCHER)
    return f"{metric_name}{{{','.join(matchers)}}}"


def counter_delta(current: int | float | None, previous: int | float | None, *, bits: int = 64) -> int | None:
    """Return a safe monotonic counter delta, including genuine wrap-around."""
    if current is None or previous is None or bits not in {32, 64}:
        return None
    try:
        current_i, previous_i = int(current), int(previous)
    except (TypeError, ValueError):
        return None
    if current_i < 0 or previous_i < 0:
        return None
    if current_i >= previous_i:
        return current_i - previous_i
    modulus = 1 << bits
    # A value near zero after a value near the modulus is a rollover.  A
    # backwards jump in the middle of the range is normally a device reset;
    # discard it rather than manufacturing a huge rate.
    if previous_i >= int(modulus * 0.75) and current_i <= int(modulus * 0.25):
        return modulus - previous_i + current_i
    return None


def counter_rate(current: int | float | None, previous: int | float | None, elapsed_seconds: float, *, bits: int = 64) -> float | None:
    if elapsed_seconds <= 0:
        return None
    delta = counter_delta(current, previous, bits=bits)
    return None if delta is None else delta / float(elapsed_seconds)


def _utc(value: datetime | None = None) -> datetime:
    value = value or datetime.now(timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _normalize_result(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {"value": value}


class MetricProvider(ABC):
    """Backend-neutral query contract used by API and UI."""

    name: str = "unknown"

    @abstractmethod
    def instant(self, *, query: str, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def range(
        self,
        *,
        query: str,
        start: datetime,
        end: datetime,
        step_seconds: int,
        asset_id: str | None = None,
        metric_key: str | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def latest(self, *, asset_id: str, metric_key: str) -> dict[str, Any]:
        return self.instant(query=metric_key, asset_id=asset_id, metric_key=metric_key)

    def batch_instant(
        self,
        items: Sequence[tuple[str, str | None, str | None]],
    ) -> list[dict[str, Any]]:
        """Execute multiple instant queries; providers may run them concurrently."""
        return [
            self.instant(query=query, asset_id=asset_id, metric_key=metric_key)
            for query, asset_id, metric_key in items
        ]

    def batch_range(
        self,
        items: Sequence[tuple[str, datetime, datetime, int, str | None, str | None]],
    ) -> list[dict[str, Any]]:
        """Execute multiple range queries; providers may run them concurrently."""
        return [
            self.range(
                query=query,
                start=start,
                end=end,
                step_seconds=step_seconds,
                asset_id=asset_id,
                metric_key=metric_key,
            )
            for query, start, end, step_seconds, asset_id, metric_key in items
        ]

    def availability(self, *, asset_id: str, metric_key: str, window_seconds: int = 300) -> dict[str, Any]:
        end = datetime.now(timezone.utc)
        response = self.range(
            query=metric_key,
            start=end - timedelta(seconds=window_seconds),
            end=end,
            step_seconds=max(1, min(window_seconds, 60)),
            asset_id=asset_id,
            metric_key=metric_key,
        )
        values = response.get("data") or response.get("result") or []
        return {"available": bool(values), "sample_count": len(values) if isinstance(values, list) else 0, "provider": self.name}


class NativeMetricProvider(MetricProvider):
    """Read the existing PostgreSQL telemetry tables during migration."""

    name = "native"

    def __init__(self, connection_factory: Callable[[], Any] | None = None):
        self.connection_factory = connection_factory or _default_connection_factory

    @staticmethod
    def _metric_column(metric_key: str) -> tuple[str, str]:
        metric = str(metric_key or "").strip()
        if metric not in ALLOWED_METRICS:
            raise ValueError(f"Unsupported metric key: {metric}")
        if metric in {"wireless_ap_online_count", "wireless_client_online_count"}:
            return "wireless", metric
        if metric in HARDWARE_METRIC_KEYS:
            return "hardware", CANONICAL_PROMQL[metric]
        mapping = {
            "in_bps": "avg_in_bps", "interface_rx_bps": "avg_in_bps",
            "out_bps": "avg_out_bps", "interface_tx_bps": "avg_out_bps",
            "bw_in_pct": "avg_bw_in_pct", "bw_out_pct": "avg_bw_out_pct",
            "interface_in_errors_rate": "err_delta_sum",
            "interface_out_errors_rate": "err_delta_sum",
            "interface_in_discards_rate": "discard_delta_sum",
            "interface_out_discards_rate": "discard_delta_sum",
        }
        return "interface", mapping.get(metric, metric)

    def instant(self, *, query: str, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        key = metric_key or query
        if _uses_normalized_external_metric(key):
            # Native device columns are historical snapshots with no verified
            # LibreNMS-rule provenance. These values come from the normalized
            # Nexora metric families exported to VictoriaMetrics only.
            return {"provider": self.name, "metric_key": key, "data": []}
        if key in {"interface_admin_status", "interface_oper_status", "interface_speed_bps"}:
            if not asset_id:
                return {"provider": self.name, "metric_key": key, "data": []}
            conn = self.connection_factory()
            try:
                column = {"interface_admin_status": "admin_status", "interface_oper_status": "oper_status", "interface_speed_bps": "speed"}[key]
                rows = conn.execute(f"SELECT device_id, interface_name, {column} AS value FROM interfaces WHERE device_id = ? ORDER BY interface_name", (asset_id,)).fetchall()
                data = []
                for row in rows:
                    raw_value = row["value"]
                    if key != "interface_speed_bps":
                        normalized = str(raw_value or "").strip().lower()
                        raw_value = 1 if normalized in {"up", "enabled", "1", "true"} else 2 if normalized in {"down", "disabled", "0", "false"} else 0
                    data.append({"asset_id": asset_id, "interface_name": row["interface_name"], "value": _float(raw_value)})
                return {"provider": self.name, "metric_key": key, "data": data}
            finally:
                conn.close()
        source, column = self._metric_column(key)
        if not asset_id:
            return {"provider": self.name, "metric_key": key, "data": []}
        conn = self.connection_factory()
        try:
            # Keep the lookup bounded and use the latest native rollup.
            row = conn.execute(
                f"SELECT device_id, ts_minute, {column} AS value FROM interface_telemetry_1m WHERE device_id = ? ORDER BY ts_minute DESC LIMIT 1",
                (asset_id,),
            ).fetchone()
            data = [] if not row else [{"asset_id": asset_id, "timestamp": row["ts_minute"], "value": _float(row["value"])}]
            return {"provider": self.name, "metric_key": key, "data": data}
        finally:
            conn.close()

    def range(self, *, query: str, start: datetime, end: datetime, step_seconds: int, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        key = metric_key or query
        if _uses_normalized_external_metric(key):
            return {"provider": self.name, "metric_key": key, "step_seconds": step_seconds, "data": []}
        if key in {"interface_admin_status", "interface_oper_status", "interface_speed_bps"}:
            return self.instant(query=key, asset_id=asset_id, metric_key=key)
        source, column = self._metric_column(key)
        if not asset_id:
            return {"provider": self.name, "metric_key": key, "data": []}
        conn = self.connection_factory()
        try:
            start_s, end_s = _utc(start).isoformat(), _utc(end).isoformat()
            rows = conn.execute(
                f"SELECT device_id, ts_minute, {column} AS value FROM interface_telemetry_1m WHERE device_id = ? AND ts_minute >= ? AND ts_minute <= ? ORDER BY ts_minute ASC",
                (asset_id, start_s, end_s),
            ).fetchall()
            rate_metric = key in {
                "interface_in_errors_rate", "interface_out_errors_rate",
                "interface_in_discards_rate", "interface_out_discards_rate",
            }
            data = [{
                "asset_id": asset_id,
                "timestamp": row["ts_minute"],
                "value": (_float(row["value"]) / max(1, int(step_seconds))) if rate_metric and _float(row["value"]) is not None else _float(row["value"]),
            } for row in rows]
            return {"provider": self.name, "metric_key": key, "step_seconds": step_seconds, "data": data}
        finally:
            conn.close()


def extract_instant_metric_value(result_data: Any) -> float | None:
    """Extract a scalar float value from Prometheus/VictoriaMetrics instant query result data."""
    if not isinstance(result_data, list) or not result_data:
        return None
    values: list[float] = []
    for item in result_data:
        if isinstance(item, Mapping):
            val_pair = item.get("value")
            if isinstance(val_pair, (list, tuple)) and len(val_pair) > 1:
                try:
                    val = float(val_pair[1])
                    if val == val:  # not NaN
                        values.append(val)
                except (ValueError, TypeError):
                    pass
    if not values:
        return None
    return round(max(values), 1)


@dataclass(frozen=True)
class InstantVectorSample:
    labels: Mapping[str, str]
    evaluated_at: datetime
    value: float


class MetricQueryError(ValueError):
    def __init__(self, reason_code: str):
        self.reason_code = reason_code
        super().__init__(reason_code)


class VictoriaMetricsMetricProvider(MetricProvider):
    """Query VictoriaMetrics through its internal HTTP API."""

    name = "victoriametrics"

    def __init__(self, base_url: str | None = None, *, timeout_seconds: float = 5.0, opener=None):
        raw = (base_url or os.environ.get("VICTORIAMETRICS_URL") or "http://victoriametrics:8428").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or not parsed.hostname:
            raise ValueError("VICTORIAMETRICS_URL must be an http(s) URL without embedded credentials")
        configured_hosts = {item.strip().lower().rstrip(".") for item in str(os.environ.get("VICTORIAMETRICS_ALLOWED_HOSTS", "victoriametrics,localhost,127.0.0.1")).split(",") if item.strip()}
        if parsed.hostname.lower().rstrip(".") not in configured_hosts:
            raise ValueError("VICTORIAMETRICS_URL host is not allowlisted")
        if parsed.port not in (None, 8428):
            raise ValueError("VICTORIAMETRICS_URL must use port 8428")
        self.base_url = urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "", ""))
        self.timeout_seconds = timeout_seconds
        self._custom_opener = opener is not None
        # Bypass ambient HTTP(S)_PROXY variables.  VM is an internal service;
        # only the explicitly allowlisted host and port above are reachable.
        self.opener = opener or build_opener(ProxyHandler({})).open

    def _is_circuit_open(self) -> bool:
        if self._custom_opener:
            return False
        cooldown = _vm_cooldown_seconds()
        if cooldown <= 0:
            return False
        with _VM_CIRCUIT_LOCK:
            deadline = _VM_UNREACHABLE_UNTIL.get(self.base_url, 0.0)
            if deadline > time.monotonic():
                return True
            if deadline:
                _VM_UNREACHABLE_UNTIL.pop(self.base_url, None)
            return False

    def _record_unreachable(self) -> None:
        if self._custom_opener:
            return
        cooldown = _vm_cooldown_seconds()
        if cooldown <= 0:
            return
        with _VM_CIRCUIT_LOCK:
            _VM_UNREACHABLE_UNTIL[self.base_url] = time.monotonic() + cooldown

    def _record_success(self) -> None:
        if self._custom_opener:
            return
        with _VM_CIRCUIT_LOCK:
            _VM_UNREACHABLE_UNTIL.pop(self.base_url, None)

    def _request(self, path: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if self._is_circuit_open():
            return {
                "status": "error",
                "errorType": "CircuitOpen",
                "error": "VictoriaMetrics temporarily unreachable (cooldown)",
                "data": [],
            }

        clean_params = {k: v for k, v in params.items() if v is not None}
        encoded_params = urlencode(clean_params)
        use_post = len(encoded_params) > 6000
        if not self._custom_opener:
            client = _get_vm_http_client(self.base_url, self.timeout_seconds)
            if client is not None:
                try:
                    response = (
                        client.post(path, data=clean_params)
                        if use_post
                        else client.get(path, params=clean_params)
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload, dict):
                        raise ValueError("VictoriaMetrics returned a non-object response")
                    self._record_success()
                    return payload
                except Exception as exc:
                    if httpx is not None and isinstance(
                        exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.PoolTimeout)
                    ):
                        self._record_unreachable()
                    elif isinstance(exc, (TimeoutError, OSError)):
                        self._record_unreachable()
                    logger.warning("VictoriaMetrics query failed: %s", exc)
                    return {"status": "error", "errorType": type(exc).__name__, "error": str(exc), "data": []}

        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json", "User-Agent": "nexora-monitoring/1"}
        if use_post:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            request = Request(url, data=encoded_params.encode("utf-8"), headers=headers, method="POST")
        else:
            request = Request(f"{url}?{encoded_params}", headers=headers, method="GET")
        try:
            with self.opener(request, timeout=self.timeout_seconds) as response:
                body = response.read()
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("VictoriaMetrics returned a non-object response")
            self._record_success()
            return payload
        except Exception as exc:
            if isinstance(exc, (TimeoutError, OSError)):
                self._record_unreachable()
            logger.warning("VictoriaMetrics query failed: %s", exc)
            return {"status": "error", "errorType": type(exc).__name__, "error": str(exc), "data": []}

    def query_instant(
        self,
        query: str,
        *,
        evaluated_at: datetime,
    ) -> list[InstantVectorSample]:
        """Return a validated instant vector evaluated at one fixed UTC time."""
        if not isinstance(query, str) or not query.strip():
            raise MetricQueryError("INVALID_QUERY")
        if evaluated_at.tzinfo is None:
            raise MetricQueryError("EVALUATION_TIME_MUST_BE_TIMEZONE_AWARE")

        expected_time = evaluated_at.astimezone(timezone.utc)
        payload = self._request(
            "/api/v1/query",
            {"query": query, "time": expected_time.timestamp()},
        )
        if payload.get("status") != "success":
            raise MetricQueryError("VICTORIAMETRICS_QUERY_FAILED")

        data = payload.get("data")
        if not isinstance(data, dict) or data.get("resultType") != "vector":
            raise MetricQueryError("INVALID_INSTANT_VECTOR_RESPONSE")
        result = data.get("result")
        if not isinstance(result, list):
            raise MetricQueryError("INVALID_INSTANT_VECTOR_RESPONSE")

        samples: list[InstantVectorSample] = []
        for item in result:
            if not isinstance(item, dict):
                raise MetricQueryError("INVALID_INSTANT_VECTOR_SAMPLE")
            labels = item.get("metric")
            value_pair = item.get("value")
            if not isinstance(labels, dict) or not isinstance(value_pair, (list, tuple)) or len(value_pair) != 2:
                raise MetricQueryError("INVALID_INSTANT_VECTOR_SAMPLE")
            try:
                query_timestamp = float(value_pair[0])
                value = float(value_pair[1])
                sample_evaluated_at = datetime.fromtimestamp(query_timestamp, tz=timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError) as exc:
                raise MetricQueryError("INVALID_INSTANT_VECTOR_SAMPLE") from exc
            if abs((sample_evaluated_at - expected_time).total_seconds()) > 0.01:
                raise MetricQueryError("INSTANT_QUERY_TIME_MISMATCH")
            if not all(isinstance(key, str) and isinstance(label, str) for key, label in labels.items()):
                raise MetricQueryError("INVALID_INSTANT_VECTOR_LABELS")
            samples.append(
                InstantVectorSample(
                    labels=dict(labels),
                    evaluated_at=sample_evaluated_at,
                    value=value,
                )
            )
        return samples

    @staticmethod
    def _selector(query: str, asset_id: str | None) -> str:
        key = str(query or "").strip()
        escaped = str(asset_id or "").replace('\\', '\\\\').replace('"', '\\"')
        is_regex = bool(asset_id and "|" in asset_id)
        match_op = "=~" if is_regex else "="
        selector = f'{{asset_id{match_op}"{escaped}"}}' if asset_id else ""

        if key in LEGACY_HARDWARE_METRIC_NAMES:
            raise ValueError("Raw vendor hardware metrics are unsupported; use normalized Nexora metrics")

        if key in HARDWARE_METRIC_KEYS or key.startswith("nexora_hw_"):
            return normalized_hardware_metric_query(key, asset_id=asset_id)

        if key == "device_uptime_seconds":
            # SNMPv2-MIB::sysUpTime is a TimeTicks value in centiseconds.
            # generic_system_std is sampled every five minutes, close to the
            # PromQL instant-selector lookback. Read its latest sample within a
            # bounded window and advance the TimeTicks value by its sample age
            # before converting to seconds, so uptime remains visible and
            # current when a scheduled SNMP scrape is delayed or missed.
            uptime_sample = (
                f"last_over_time(sysUpTime{selector}[{SYSUPTIME_LOOKBACK}])"
                if selector
                else f"last_over_time(sysUpTime[{SYSUPTIME_LOOKBACK}])"
            )
            estimated_ticks = (
                f"({uptime_sample} + (time() - timestamp({uptime_sample})) * 100)"
            )
            # TimeTicks is a modulo-2^32 counter. If advancing the last sample
            # would cross a wrap, return no sample rather than inventing uptime.
            return f"({estimated_ticks} < 4294967296) / 100"

        def normalized_wireless_selector(component_class: str, sensor_class: str) -> str:
            matchers = [selector[1:-1]] if asset_id else []
            matchers.extend((
                f'component_class="{component_class}"',
                f'sensor_class="{sensor_class}"',
                LIBRENMS_WIRELESS_SOURCE_MATCHER,
            ))
            return f"nexora_wireless_sensor_value{{{','.join(matchers)}}}"

        if key == "wireless_ap_online_count":
            ap_count = normalized_wireless_selector("wireless_controller", "ap-count")
            return f"sum by (asset_id) ({ap_count})"

        if key == "wireless_client_online_count":
            controller_clients = normalized_wireless_selector("wireless_controller", "clients")
            ssid_clients = normalized_wireless_selector("wireless_ssid", "clients")
            radio_clients = normalized_wireless_selector("wireless_radio", "clients")
            access_point_clients = normalized_wireless_selector("wireless_access_point", "clients")
            controller_total = f"sum by (asset_id) ({controller_clients})"
            ssid_total = f"sum by (asset_id) ({ssid_clients})"
            radio_total = f"sum by (asset_id) ({radio_clients})"
            access_point_total = f"sum by (asset_id) ({access_point_clients})"
            return (
                f"({controller_total}) or on (asset_id) (({ssid_total}) or on (asset_id) "
                f"(({radio_total}) or on (asset_id) ({access_point_total})))"
            )

        if key.startswith("nexora_wireless_"):
            if not re.fullmatch(r"nexora_wireless_[A-Za-z0-9_]+", key):
                raise ValueError("Metric query contains unsupported characters")
            if key != "nexora_wireless_sensor_value":
                raise ValueError("Unsupported normalized wireless metric")
            metric_matchers = [selector[1:-1]] if asset_id else []
            metric_matchers.append(LIBRENMS_WIRELESS_SOURCE_MATCHER)
            return f"{key}{{{','.join(metric_matchers)}}}"

        metric = CANONICAL_PROMQL.get(key)
        if metric is None:
            if not key or not re.fullmatch(r"[A-Za-z_:][A-Za-z0-9_:]*", key):
                raise ValueError("Metric query contains unsupported characters")
            metric = key
        if not asset_id:
            return metric
        # Apply the stable asset selector inside rate() expressions; a label
        # matcher appended after the expression would be invalid PromQL.
        for raw_metric in ("ifHCInOctets", "ifHCOutOctets", "ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards"):
            metric = metric.replace(f"{raw_metric}[", f"{raw_metric}{selector}[")
        if metric == CANONICAL_PROMQL.get(key):
            if "{" not in metric and " " not in metric:
                metric = f"{metric}{selector}"
            elif metric.startswith("ifHighSpeed"):
                metric = metric.replace("ifHighSpeed", f"ifHighSpeed{selector}", 1)
            elif "{" not in metric:
                # Gauge expressions without a known raw selector are kept
                # bounded to a canonical metric name.
                metric = f"{metric}{selector}"
        return metric

    def instant(self, *, query: str, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        selector = self._selector(query, asset_id)
        payload = self._request("/api/v1/query", {"query": selector})
        return {"provider": self.name, "metric_key": metric_key or query, "data": payload.get("data", {}).get("result", []) if isinstance(payload.get("data"), dict) else [], "status": payload.get("status", "error"), "error": payload.get("error")}

    def range(self, *, query: str, start: datetime, end: datetime, step_seconds: int, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        selector = self._selector(query, asset_id)
        payload = self._request("/api/v1/query_range", {"query": selector, "start": _utc(start).timestamp(), "end": _utc(end).timestamp(), "step": int(step_seconds)})
        return {"provider": self.name, "metric_key": metric_key or query, "data": payload.get("data", {}).get("result", []) if isinstance(payload.get("data"), dict) else [], "status": payload.get("status", "error"), "error": payload.get("error")}

    def batch_instant(
        self,
        items: Sequence[tuple[str, str | None, str | None]],
    ) -> list[dict[str, Any]]:
        if len(items) <= 1 or self._is_circuit_open():
            return super().batch_instant(items)
        futures = [
            _VM_QUERY_EXECUTOR.submit(self.instant, query=query, asset_id=asset_id, metric_key=metric_key)
            for query, asset_id, metric_key in items
        ]
        return [fut.result() for fut in futures]

    def batch_range(
        self,
        items: Sequence[tuple[str, datetime, datetime, int, str | None, str | None]],
    ) -> list[dict[str, Any]]:
        if len(items) <= 1 or self._is_circuit_open():
            return super().batch_range(items)
        futures = [
            _VM_QUERY_EXECUTOR.submit(
                self.range,
                query=query,
                start=start,
                end=end,
                step_seconds=step_seconds,
                asset_id=asset_id,
                metric_key=metric_key,
            )
            for query, start, end, step_seconds, asset_id, metric_key in items
        ]
        return [fut.result() for fut in futures]


class ShadowMetricProvider(MetricProvider):
    """Expose the native result while recording VM parity observations."""

    name = "shadow"

    def __init__(self, primary: MetricProvider, shadow: MetricProvider, *, tolerance: float = 0.05, sink: Callable[[dict[str, Any]], None] | None = None):
        self.primary = primary
        self.shadow = shadow
        self.tolerance = max(0.0, float(tolerance))
        self.sink = sink

    def _compare(self, native: dict[str, Any], vm: dict[str, Any], *, asset_id: str | None, metric_key: str | None) -> dict[str, Any]:
        native_values = native.get("data") or []
        vm_values = vm.get("data") or []
        def value(items: Any) -> float | None:
            if not isinstance(items, list) or not items:
                return None
            item = items[-1]
            if isinstance(item, Mapping):
                if "value" in item: return _float(item.get("value"))
                if isinstance(item.get("value"), list) and len(item["value"]) > 1: return _float(item["value"][1])
                if isinstance(item.get("values"), list) and item["values"]: return _float(item["values"][-1][1])
            return None
        left, right = value(native_values), value(vm_values)
        delta = None if left is None or right is None else abs(left - right)
        allowed = self.tolerance * max(abs(left or 0.0), 1.0)
        comparison = {"asset_id": asset_id, "metric_key": metric_key, "native_value": left, "vm_value": right, "delta": delta, "tolerance": allowed, "status": "MATCH" if delta is not None and delta <= allowed else "MISMATCH", "sampled_at": datetime.now(timezone.utc).isoformat()}
        if self.sink:
            self.sink(comparison)
        return comparison

    def instant(self, *, query: str, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        key = metric_key or query
        if _uses_normalized_external_metric(key):
            # These metrics have no trustworthy native-device snapshot source;
            # the normalized exporter is their only current provider.
            result = self.shadow.instant(query=query, asset_id=asset_id, metric_key=metric_key)
            result["provider"] = self.name
            return result
        native = self.primary.instant(query=query, asset_id=asset_id, metric_key=metric_key)
        vm = self.shadow.instant(query=query, asset_id=asset_id, metric_key=metric_key)
        comparison = self._compare(native, vm, asset_id=asset_id, metric_key=metric_key or query)
        native["provider"] = self.name
        native["shadow"] = comparison
        return native

    def range(self, *, query: str, start: datetime, end: datetime, step_seconds: int, asset_id: str | None = None, metric_key: str | None = None) -> dict[str, Any]:
        key = metric_key or query
        if _uses_normalized_external_metric(key):
            result = self.shadow.range(
                query=query,
                start=start,
                end=end,
                step_seconds=step_seconds,
                asset_id=asset_id,
                metric_key=metric_key,
            )
            result["provider"] = self.name
            return result
        native = self.primary.range(query=query, start=start, end=end, step_seconds=step_seconds, asset_id=asset_id, metric_key=metric_key)
        vm = self.shadow.range(query=query, start=start, end=end, step_seconds=step_seconds, asset_id=asset_id, metric_key=metric_key)
        comparison = self._compare(native, vm, asset_id=asset_id, metric_key=metric_key or query)
        native["provider"] = self.name
        native["shadow"] = comparison
        return native

    def compare_metrics(self, *, asset_id: str, metric_keys: tuple[str, ...] | list[str] = ()) -> list[dict[str, Any]]:
        """Run the PoC parity set in one call (CPU, memory, oper, traffic, errors)."""
        keys = tuple(metric_keys) or (
            "cpu_usage_percent", "memory_usage_percent", "interface_oper_status",
            "interface_rx_bps", "interface_in_errors_rate",
        )
        results = []
        for metric_key in keys:
            result = self.instant(query=metric_key, asset_id=asset_id, metric_key=metric_key)
            if result.get("shadow"):
                results.append(result["shadow"])
        return results


def persist_shadow_comparison(connection: Any, comparison: Mapping[str, Any]) -> None:
    """Persist a secret-free comparison row for the migration audit trail."""
    connection.execute(
        """INSERT INTO monitoring_shadow_comparisons
           (id, asset_id, metric_key, native_value, vm_value, delta, tolerance,
            status, sampled_at, details_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            f"shadow-{uuid.uuid4().hex[:20]}",
            str(comparison.get("asset_id") or ""),
            str(comparison.get("metric_key") or ""),
            comparison.get("native_value"), comparison.get("vm_value"),
            comparison.get("delta"), comparison.get("tolerance") or 0,
            str(comparison.get("status") or "UNKNOWN"),
            str(comparison.get("sampled_at") or datetime.now(timezone.utc).isoformat()),
            json.dumps({"provider": "shadow"}, ensure_ascii=False),
        ),
    )


def _default_shadow_sink(comparison: Mapping[str, Any]) -> None:
    """Best-effort durable sink used by the API's shadow mode."""
    try:
        from database import get_db_connection
        conn = get_db_connection()
        try:
            persist_shadow_comparison(conn, comparison)
            conn.commit()
        finally:
            conn.close()
    except Exception:
        logger.warning("Unable to persist monitoring shadow comparison", exc_info=True)


def provider_from_environment(*, connection_factory: Callable[[], Any] | None = None, mode: str | None = None) -> MetricProvider:
    mode = str(mode or os.environ.get("MONITORING_METRIC_BACKEND", "native")).strip().lower()
    native = NativeMetricProvider(connection_factory)
    if mode == "victoriametrics":
        return VictoriaMetricsMetricProvider()
    if mode == "shadow":
        return ShadowMetricProvider(native, VictoriaMetricsMetricProvider(), sink=_default_shadow_sink)
    if mode != "native":
        logger.warning("Unknown MONITORING_METRIC_BACKEND=%s; using native", mode)
    return native
