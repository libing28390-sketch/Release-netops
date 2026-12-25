"""Independent gRPC Dial-out receiver for Huawei, H3C, and Cisco network devices.

The receiver loads asset-to-peer authorization from the shared monitoring
artifact volume. Device names in telemetry payloads are informational only;
asset identity comes exclusively from the authenticated transport peer map.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import logging
import math
import os
import re
import ssl
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable
try:
    import grpc
except ImportError:  # pragma: no cover - allow ReceiverState unit tests without grpcio installed
    grpc = None  # type: ignore[assignment]
import httpx
from collectors.telemetry.normalizer import ( TelemetryPayloadError,  _timestamp_ms as _telemetry_timestamp_ms,  normalize_message,  path_filters_match,)
from collectors.telemetry.wire import (
    ProtobufWireError,
    decode_cisco_mdt_dialout_args,
    decode_cisco_telemetry_gpbkv,
    decode_h3c_v2_dialout,
    decode_h3c_v3_data,
    decode_h3c_v3_envelope,
    decode_huawei_gpb_payload,
    decode_huawei_service_args_with_req_id,
    encode_cisco_mdt_response,
    encode_h3c_v2_response,
    encode_h3c_v3_response,
    encode_huawei_service_args,
)
logger = logging.getLogger("telemetry.receiver")
_CONFIG = Path(os.environ.get("TELEMETRY_RECEIVER_CONFIG", "/etc/nexora-collector/runtime/telemetry/receiver.json"))


class SampleTooLargeError(ValueError):
    """Raised when a single normalized telemetry sample exceeds the remote-write batch byte cap."""
_CONFIG_LIMIT_BYTES = 8 * 1024 * 1024
_MAX_BATCH_SAMPLES = 1000
_MAX_BATCH_BYTES = 1024 * 1024
_MAX_GRPC_MESSAGE_BYTES = 4 * 1024 * 1024
_MAX_GLOBAL_FRAGMENT_BYTES = 32 * 1024 * 1024
_MAX_GLOBAL_SERIES = 25_000
_MAX_GLOBAL_SAMPLE_RATE = 5_000.0
# Review #20: series not seen for this long are forgotten so churn (AP
# roaming, interface rebuilds, label changes) cannot fill the series budget.
_SERIES_TTL_MIN_SECONDS = 600.0
_SERIES_TTL_INTERVAL_MULTIPLIER = 10
_SERIES_SWEEP_INTERVAL_SECONDS = 30.0
_SERIES_FORCED_SWEEP_MIN_GAP_SECONDS = 1.0

def _series_ttl_seconds(interval_seconds: Any) -> float:
    try:
        configured = float(os.environ.get("TELEMETRY_SERIES_TTL_SECONDS", "") or _SERIES_TTL_MIN_SECONDS)
    except (TypeError, ValueError):
        configured = _SERIES_TTL_MIN_SECONDS
    try:
        interval = max(1.0, float(interval_seconds or 5))
    except (TypeError, ValueError):
        interval = 5.0
    return max(60.0, configured, interval * _SERIES_TTL_INTERVAL_MULTIPLIER)

def _prometheus_label_value(value: Any) -> str:
    return str(value or "").replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')

def _subscription_runtime_states( stats: dict[str, Any], interval_seconds: int, now_mono: float) -> tuple[str, str]:
    interval = max(1, int(interval_seconds or 1))
    last_received = stats.get("last_received_mono")
    last_valid = stats.get("last_valid_mono")
    connection_state = "AWAITING_DEVICE" if last_received is None else ( "CONNECTED" if now_mono - float(last_received) <= interval * 3 else "ERROR")
    data_state = ("INVALID" if stats.get("error_code") else "NO_DATA") if last_valid is None else ( "FRESH" if now_mono - float(last_valid) <= interval * 3 else "STALE")
    if stats.get("error_code") and data_state == "FRESH":
        data_state = "PARTIAL"
    return connection_state, data_state

def _prometheus_number(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "0"
    if not math.isfinite(number) or number < 0:
        return "0"
    return f"{number:.6f}"
# Relaxed HTTP/2 Keepalive options prevent network devices that send frequent
# keepalive PING frames from being disconnected with GOAWAY ENHANCE_YOUR_CALM.
GRPC_SERVER_OPTIONS: tuple[tuple[str, int], ...] = (
    ("grpc.max_receive_message_length", _MAX_GRPC_MESSAGE_BYTES),
    ("grpc.max_send_message_length", 64 * 1024),
    ("grpc.max_concurrent_streams", 64),
    ("grpc.http2.min_recv_ping_interval_without_data_ms", 5000),
    ("grpc.http2.max_pings_without_data", 0),
    ("grpc.keepalive_permit_without_calls", 1),
)
_HTTP_CLIENT: httpx.AsyncClient | None = None

def _env_truthy(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().casefold() in {"1", "true", "yes", "on"}

def _get_http_client() -> httpx.AsyncClient:
    """Return a shared pooled AsyncClient reused across remote-write batches."""
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None or _HTTP_CLIENT.is_closed:
        _HTTP_CLIENT = httpx.AsyncClient( timeout=httpx.Timeout(5.0, connect=2.0),  limits=httpx.Limits(max_connections=64, max_keepalive_connections=16),  trust_env=False,)
    return _HTTP_CLIENT
_VOLATILE_IDENTITY_LABELS = frozenset({"quality", "unit", "value_type", "source_path"})
_LABEL_PAIR = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:[^"\\]|\\.)*)"')

def _stable_series_identity(identity: str) -> str:
    """Review #21: metric name + labels without descriptive attributes."""
    name, _, rest = identity.partition("{")
    if not rest:
        return identity
    pairs = [ (key, value) for key, value in _LABEL_PAIR.findall(rest)  if key not in _VOLATILE_IDENTITY_LABELS]
    return name + "{" + ",".join(f'{key}="{value}"' for key, value in sorted(pairs)) + "}"

def _clock_rewind_reset_ms() -> int:
    """Review #24: ``TELEMETRY_CLOCK_REWIND_RESET_SECONDS`` (default 30)."""
    try:
        seconds = float(os.environ.get("TELEMETRY_CLOCK_REWIND_RESET_SECONDS", "30"))
    except (TypeError, ValueError):
        seconds = 30.0
    return int(max(1.0, seconds) * 1000)

async def _close_http_client() -> None:
    global _HTTP_CLIENT
    client = _HTTP_CLIENT
    _HTTP_CLIENT = None
    if client is not None and not client.is_closed:
        await client.aclose()

def _safe_key_paths(payload: bytes, *, max_keys: int = 24, max_depth: int = 5) -> list[str]:
    """Extract only structural JSON key paths (never values) for diagnostic logs."""
    try:
        doc = json.loads(payload.decode("utf-8"))
    except Exception:
        return []
    paths: list[str] = []
    def _walk(node: Any, prefix: str, depth: int) -> None:
        if len(paths) >= max_keys or depth > max_depth:
            return
        if isinstance(node, dict):
            for key, val in node.items():
                if len(paths) >= max_keys:
                    break
                seg = str(key)[:48]
                next_prefix = f"{prefix}.{seg}" if prefix else seg
                if isinstance(val, (dict, list)):
                    _walk(val, next_prefix, depth + 1)
                else:
                    paths.append(next_prefix)
        elif isinstance(node, list) and node:
            _walk(node[0], f"{prefix}[*]" if prefix else "[*]", depth + 1)
    _walk(doc, "", 0)
    return paths

def _unwrap_yang_namespaces(document: dict[str, Any]) -> dict[str, Any]:
    """Lift YANG module-prefixed root containers (e.g. ``huawei-devm:devm``)."""
    merged: dict[str, Any] = dict(document)
    for key, val in list(document.items()):
        if isinstance(key, str) and ":" in key and isinstance(val, dict):
            for inner_key, inner_val in val.items():
                merged.setdefault(inner_key, inner_val)
                if isinstance(inner_key, str) and ":" in inner_key and isinstance(inner_val, dict):
                    for deep_key, deep_val in inner_val.items():
                        merged.setdefault(deep_key, deep_val)
    return merged

def _unwrap_huawei_json_records(document: dict[str, Any]) -> list[tuple[str, Any, dict[str, Any]]]:
    """Unwrap Huawei real JSON envelopes (``data_str``, ``data_gpb.row[*].content``, YANG wrappers)."""
    sensor_path = str( document.get("sensor_path")  or document.get("path")  or document.get("proto_path")  or "").strip()
    msg_ts = document.get("msg_timestamp") or document.get("timestamp")
    records: list[tuple[str, Any, dict[str, Any]]] = []
    # 1. data_str JSON string (or pre-parsed dict)
    raw_data_str = document.get("data_str")
    if isinstance(raw_data_str, str) and raw_data_str.strip():
        parsed = json.loads(raw_data_str)
        if isinstance(parsed, dict):
            body = _unwrap_yang_namespaces(parsed)
            body.setdefault("sensor_path", sensor_path)
            if msg_ts is not None:
                body.setdefault("msg_timestamp", msg_ts)
            records.append((sensor_path, body.get("msg_timestamp") or msg_ts, body))
            return records
    elif isinstance(raw_data_str, dict):
        body = _unwrap_yang_namespaces(raw_data_str)
        body.setdefault("sensor_path", sensor_path)
        if msg_ts is not None:
            body.setdefault("msg_timestamp", msg_ts)
        records.append((sensor_path, body.get("msg_timestamp") or msg_ts, body))
        return records
    # 2. data_gpb.row[*].content (stringified JSON or dict)
    data_gpb = document.get("data_gpb")
    if isinstance(data_gpb, dict) and isinstance(data_gpb.get("row"), list):
        for row in data_gpb["row"]:
            if not isinstance(row, dict):
                continue
            row_ts = row.get("timestamp") or msg_ts
            content = row.get("content")
            if isinstance(content, str) and content.strip():
                try:
                    content = json.loads(content)
                except json.JSONDecodeError:
                    continue
            if isinstance(content, dict):
                body = _unwrap_yang_namespaces(content)
                body.setdefault("sensor_path", sensor_path)
                if row_ts is not None:
                    body.setdefault("msg_timestamp", row_ts)
                records.append((sensor_path, row_ts, body))
        if records:
            return records
    # 3. Direct object (with optional YANG module namespace wrapper)
    body = _unwrap_yang_namespaces(document)
    records.append((sensor_path, msg_ts, body))
    return records

def _unwrap_h3c_document(document: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    """Normalize Comware V7 multi-shape JSON (``notification.data.*`` + inner Timestamp)."""
    doc = dict(document)
    source_time = doc.get("Timestamp") or doc.get("timestamp")
    notif_key = next((k for k in doc if isinstance(k, str) and k.casefold() == "notification"), None)
    if notif_key and isinstance(doc.get(notif_key), dict):
        notif = dict(doc[notif_key])
        if source_time is None:
            source_time = ( notif.get("Timestamp")  or notif.get("timestamp")  or notif.get("EventTime")  or notif.get("eventTime"))
        data_key = next((k for k in notif if isinstance(k, str) and k.casefold() == "data"), None)
        if data_key and isinstance(notif.get(data_key), dict):
            inner_data = notif[data_key]
            if source_time is None:
                source_time = inner_data.get("Timestamp") or inner_data.get("timestamp")
            for k, v in inner_data.items():
                notif.setdefault(k, v)
        doc[notif_key] = notif
        if notif_key != "notification":
            doc.setdefault("notification", notif)
    return doc, source_time

def _safe_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None

def _enrich_cisco_row_content(content: dict[str, Any]) -> None:
    """Derive memory used-percent when Cisco platforms emit raw total/used bytes."""
    if not isinstance(content, dict):
        return
    if "used-percent" not in content and "used-memory-percent" not in content:
        used_mem = _safe_float(content.get("used-memory"))
        total_mem = _safe_float(content.get("total-memory"))
        if used_mem is not None and total_mem is not None and total_mem > 0:
            content["used-percent"] = round((used_mem / total_mem) * 100.0, 2)
        else:
            ram_mem = _safe_float(content.get("ram-memory"))
            free_mem = _safe_float( content.get("free-physical-memory")  if content.get("free-physical-memory") is not None  else content.get("free-application-memory"))
            if ram_mem is not None and free_mem is not None and ram_mem > 0:
                content["used-percent"] = round(((ram_mem - free_mem) / ram_mem) * 100.0, 2)
    if "memUsedPct" not in content:
        nx_used = _safe_float(content.get("memUsed"))
        nx_total = _safe_float(content.get("memTotal"))
        if nx_used is not None and nx_total is not None and nx_total > 0:
            content["memUsedPct"] = round((nx_used / nx_total) * 100.0, 2)

def _unwrap_cisco_json_document(document: dict[str, Any]) -> tuple[str, Any, dict[str, Any]]:
    """Normalize Cisco MDT ``encode-json`` payloads into the canonical ``rows`` shape."""
    encoding_path = str(document.get("encoding_path") or document.get("sensor_path") or "").strip()
    msg_ts = document.get("msg_timestamp") or document.get("timestamp")
    raw_rows = document.get("rows")
    if not isinstance(raw_rows, list):
        raw_rows = document.get("data_json")
    if not isinstance(raw_rows, list):
        raw_rows = document.get("data_gpbkv")
    rows: list[dict[str, Any]] = []
    if isinstance(raw_rows, list):
        for entry in raw_rows:
            if not isinstance(entry, dict):
                continue
            entry_ts = entry.get("timestamp") or msg_ts
            if "keys" in entry or "content" in entry:
                keys_obj = dict(entry.get("keys") or {}) if isinstance(entry.get("keys"), dict) else {}
                content_obj = dict(entry.get("content") or {}) if isinstance(entry.get("content"), dict) else {}
            else:
                keys_obj = {}
                content_obj = dict(entry)
            _enrich_cisco_row_content(content_obj)
            rows.append({"timestamp": entry_ts, "keys": keys_obj, "content": content_obj})
    else:
        meta = {"node_id_str", "subscription_id_str", "encoding_path", "sensor_path", "collection_id", "collection_start_time", "collection_end_time", "msg_timestamp", "timestamp"}
        content_obj = {k: v for k, v in document.items() if k not in meta}
        if content_obj:
            _enrich_cisco_row_content(content_obj)
            rows.append({"timestamp": msg_ts, "keys": {}, "content": content_obj})
    canonical = {
        "node_id_str": str(document.get("node_id_str") or ""),
        "subscription_id_str": str(document.get("subscription_id_str") or ""),
        "encoding_path": encoding_path,
        "msg_timestamp": msg_ts,
        "rows": rows,
    }
    return encoding_path, msg_ts, canonical

class ReceiverState:
    def __init__(self) -> None:
        self.config: dict[str, Any] = {"sources": [], "accept_insecure": False}
        self.limits: dict[str, float] = { "series": float(_MAX_GLOBAL_SERIES),  "samples_per_second": _MAX_GLOBAL_SAMPLE_RATE,}
        self.config_mtime_ns = -1
        self.accepted_messages = 0
        self.rejected_messages = 0
        self.forwarded_samples = 0
        self.write_failures = 0
        self.last_error_code = ""
        self.started_at = time.time()
        self.lock = asyncio.Lock()
        self.subscription_stats: dict[str, dict[str, Any]] = {}
        self.series_by_subscription: dict[str, set[str]] = {}
        self.global_series: set[str] = set()
        self.latest_timestamp_by_series: dict[str, int] = {}
        self.last_counter_value_by_series: dict[str, float] = {}
        self.counter_offset_by_series: dict[str, float] = {}
        self.counter_bits_by_subscription: dict[str, dict[str, int]] = {}
        # Review #20: series lifecycle (fingerprint -> expiry / owning subscriptions).
        self.series_expires_at: dict[str, float] = {}
        self.series_owners: dict[str, set[str]] = {}
        self.series_evicted_total = 0
        self.series_limited_total = 0
        self.skipped_bad_frames = 0  # review #22
        self.remote_write_retries = 0  # review #22
        self.clock_rewind_resets = 0  # review #24
        self._last_series_sweep = time.monotonic()
        self._last_forced_series_sweep = 0.0
        self.global_sample_tokens = _MAX_GLOBAL_SAMPLE_RATE * 2
        self.global_sample_tokens_updated = time.monotonic()
        self.subscription_sample_buckets: dict[str, dict[str, float]] = {}
        self.fragment_buffered_bytes = 0
    def reload_config(self) -> None:
        try:
            stat = _CONFIG.stat()
            if stat.st_size > _CONFIG_LIMIT_BYTES:
                self.config = {"sources": [], "accept_insecure": False}
                self.config_mtime_ns = stat.st_mtime_ns
                self.last_error_code = "CONFIG_TOO_LARGE"
                return
            if stat.st_mtime_ns == self.config_mtime_ns:
                return
            body = _CONFIG.read_bytes()
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("sources", []), list):
                raise ValueError("invalid receiver configuration")
            self.config = payload
            configured_limits = payload.get("limits") if isinstance(payload.get("limits"), dict) else {}
            self.limits = {
                "series": float(max(1, int(configured_limits.get("series") or _MAX_GLOBAL_SERIES))),
                "samples_per_second": max(1.0, float(configured_limits.get("samples_per_second") or _MAX_GLOBAL_SAMPLE_RATE)),
            }
            self.global_sample_tokens = min( self.global_sample_tokens,  self.limits["samples_per_second"] * 2,)
            self.config_mtime_ns = stat.st_mtime_ns
            self.last_error_code = ""
            counter_bits_by_subscription: dict[str, dict[str, int]] = {}
            for source in self.config.get("sources", []):
                for subscription in source.get("subscriptions", []):
                    subscription_id = str(subscription.get("id") or "")
                    if subscription_id:
                        self.subscription_stats.setdefault(subscription_id, {
                            "last_received_at": None, "last_valid_at": None,
                            "last_received_timestamp_seconds": None,
                            "last_valid_timestamp_seconds": None,
                            "sample_rate": 0.0, "samples_since_status": 0,
                            "dropped_samples": 0, "error_code": "",
                            "last_status_at": time.monotonic(),
                            "state": "AWAITING_DEVICE", "interval_seconds": int(subscription.get("interval_seconds") or 5),
                        })
                    counter_metrics: dict[str, int] = {}
                    for mapping in subscription.get("metric_mappings", []):
                        if not isinstance(mapping, dict):
                            continue
                        try:
                            if str(mapping.get("value_type") or "").casefold() != "counter" or not mapping.get("counter_bits"):
                                continue
                            bits = int(mapping["counter_bits"])
                            if not 1 <= bits <= 64:
                                continue
                            metric_key = re.sub(r"[^a-zA-Z0-9_]", "_", str(mapping.get("metric_key") or "")).lower()
                            metric_name = metric_key if metric_key.startswith("nexora_telemetry_") else f"nexora_telemetry_{metric_key}"
                            counter_metrics[metric_name] = bits
                        except (TypeError, ValueError):
                            continue
                    counter_bits_by_subscription[subscription_id] = counter_metrics
            self.counter_bits_by_subscription = counter_bits_by_subscription
        except FileNotFoundError:
            self.config = {"sources": [], "accept_insecure": False}
            self.limits = {"series": float(_MAX_GLOBAL_SERIES), "samples_per_second": _MAX_GLOBAL_SAMPLE_RATE}
            self.config_mtime_ns = -1
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            self.config = {"sources": [], "accept_insecure": False}
            self.limits = {"series": float(_MAX_GLOBAL_SERIES), "samples_per_second": _MAX_GLOBAL_SAMPLE_RATE}
            try:
                self.config_mtime_ns = _CONFIG.stat().st_mtime_ns
            except OSError:
                self.config_mtime_ns = -1
            self.last_error_code = "CONFIG_INVALID"
            logger.error("Telemetry receiver configuration could not be loaded")
    def _forget_series(self, fingerprint: str) -> None:
        for owner in self.series_owners.pop(fingerprint, set()):
            owned = self.series_by_subscription.get(owner)
            if owned is not None:
                owned.discard(fingerprint)
                owner_stats = self.subscription_stats.get(owner)
                if owner_stats is not None:
                    owner_stats["active_series"] = len(owned)
        self.global_series.discard(fingerprint)
        self.series_expires_at.pop(fingerprint, None)
        self.latest_timestamp_by_series.pop(fingerprint, None)
        self.last_counter_value_by_series.pop(fingerprint, None)
        self.counter_offset_by_series.pop(fingerprint, None)
    def evict_expired_series(self, *, now: float | None = None, force: bool = False) -> int:
        """Forget series whose TTL expired (review #20). Returns the evicted count."""
        current = time.monotonic() if now is None else now
        if force:
            if current - self._last_forced_series_sweep < _SERIES_FORCED_SWEEP_MIN_GAP_SECONDS:
                return 0
            self._last_forced_series_sweep = current
        elif current - self._last_series_sweep < _SERIES_SWEEP_INTERVAL_SECONDS:
            return 0
        self._last_series_sweep = current
        expired = [fp for fp, expires_at in self.series_expires_at.items() if expires_at <= current]
        for fingerprint in expired:
            self._forget_series(fingerprint)
        if expired:
            self.series_evicted_total += len(expired)
            logger.info("Telemetry receiver evicted %d idle series (active=%d)", len(expired), len(self.global_series))
        return len(expired)
    def accept_samples(self, subscription: dict[str, Any], samples: list[str]) -> list[str]:
        accepted, _rollback = self.accept_samples_with_rollback(subscription, samples)
        return accepted

    def accept_samples_with_rollback(self, subscription: dict[str, Any], samples: list[str]) -> tuple[list[str], Callable[[], None]]:
        subscription_id = str(subscription.get("id") or "")
        if not subscription_id:
            return [], lambda: None
        stats = self.subscription_stats.setdefault(subscription_id, {
            "last_received_at": None, "last_received_mono": None,
            "last_valid_at": None, "last_valid_mono": None,
            "last_received_timestamp_seconds": None,
            "last_valid_timestamp_seconds": None,
            "sample_rate": 0.0, "samples_since_status": 0,
            "dropped_samples": 0, "error_code": "",
            "clock_skew_ms": None,
            "last_status_at": time.monotonic(), "state": "AWAITING_DEVICE",
            "interval_seconds": int(subscription.get("interval_seconds") or 5),
        })
        now = time.monotonic()
        now_epoch = time.time()
        now_iso = datetime.fromtimestamp(now_epoch, timezone.utc).replace(microsecond=0).isoformat()
        stats["last_received_at"] = now_iso
        stats["last_received_mono"] = now
        stats["last_received_timestamp_seconds"] = now_epoch
        stats["interval_seconds"] = int(subscription.get("interval_seconds") or 5)
        fingerprints = self.series_by_subscription.setdefault(subscription_id, set())
        reservation = int(subscription.get("reserved_series") or 0)
        max_series = max(1, int(self.limits.get("series") or _MAX_GLOBAL_SERIES))
        sample_rate_limit = max(1.0, float(self.limits.get("samples_per_second") or _MAX_GLOBAL_SAMPLE_RATE))
        limit = min(max_series, reservation) if reservation > 0 else max_series
        now = time.monotonic()
        elapsed = max(0.0, now - self.global_sample_tokens_updated)
        self.global_sample_tokens = min( sample_rate_limit * 2,  self.global_sample_tokens + elapsed * sample_rate_limit,)
        self.global_sample_tokens_updated = now
        reserved_rate = max(0.0, float(subscription.get("reserved_sample_rate") or 0))
        bucket = self.subscription_sample_buckets.get(subscription_id)
        if bucket is None:
            burst = max(10.0, reserved_rate * 5)
            bucket = {"tokens": burst, "updated": now, "burst": burst}
            self.subscription_sample_buckets[subscription_id] = bucket
        else:
            burst = max(10.0, reserved_rate * 5)
            bucket["tokens"] = min( burst,  bucket["tokens"] + max(0.0, now - bucket["updated"]) * reserved_rate,)
            bucket["updated"] = now
            bucket["burst"] = burst
        accepted: list[str] = []
        rate_limited_samples = 0
        series_limited = 0
        out_of_order_samples = 0
        rewind_resets = 0
        now_ms = int(time.time() * 1000)
        counter_metrics = self.counter_bits_by_subscription.get(subscription_id, {})
        self.evict_expired_series(now=now)
        series_ttl = _series_ttl_seconds(subscription.get("interval_seconds"))
        prev_last_valid = (stats.get("last_valid_at"), stats.get("last_valid_mono"), stats.get("last_valid_timestamp_seconds"))
        prev_clock_skew = stats.get("clock_skew_ms")
        fp_deltas: dict[str, dict[str, Any]] = {}
        def _capture_fp(fp: str) -> dict[str, Any]:
            rec = fp_deltas.get(fp)
            if rec is None:
                rec = {
                    "existed_in_sub": fp in fingerprints,
                    "has_prev_ts": fp in self.latest_timestamp_by_series,
                    "prev_ts": self.latest_timestamp_by_series.get(fp),
                    "has_prev_counter": fp in self.last_counter_value_by_series,
                    "prev_counter": self.last_counter_value_by_series.get(fp),
                    "has_prev_offset": fp in self.counter_offset_by_series,
                    "prev_offset": self.counter_offset_by_series.get(fp),
                    "has_prev_expires": fp in self.series_expires_at,
                    "prev_expires": self.series_expires_at.get(fp),
                    "ts_written": False,
                    "counter_written": False,
                    "offset_written": False,
                    "expires_written": False,
                    "written_ts": None,
                    "written_counter": None,
                    "written_offset": None,
                    "written_expires": None,
                }
                fp_deltas[fp] = rec
            return rec
        for line in samples:
            identity, raw_value_text, timestamp_text = line.rsplit(" ", 2)
            timestamp_ms = int(timestamp_text)
            raw_value = float(raw_value_text)
            # Review #21: quality/unit/value_type/source_path describe a series
            # but are not its identity; keep them out of the receiver's
            # fingerprint so a mapping change does not create a second series
            # in the budget, TTL, ordering and counter-wrap state.
            fingerprint = hashlib.sha256(_stable_series_identity(identity).encode("utf-8")).hexdigest()
            is_new = fingerprint not in fingerprints
            previous_timestamp = self.latest_timestamp_by_series.get(fingerprint)
            # Allow equal-timestamp updates (e.g. second-precision or packed frames);
            # drop only strictly older samples.
            if previous_timestamp is not None and timestamp_ms < previous_timestamp:
                rewind_ms = previous_timestamp - timestamp_ms
                if rewind_ms >= _clock_rewind_reset_ms():
                    # Review #24: a large backwards step is a device clock
                    # correction, not reordering. Reset this series' baseline
                    # instead of silently dropping data until time catches up.
                    rec = _capture_fp(fingerprint)
                    self.latest_timestamp_by_series.pop(fingerprint, None)
                    self.last_counter_value_by_series.pop(fingerprint, None)
                    rec["ts_written"] = True
                    rec["written_ts"] = None
                    rec["counter_written"] = True
                    rec["written_counter"] = None
                    self.clock_rewind_resets += 1
                    rewind_resets += 1
                    stats["clock_rewind_resets"] = int(stats.get("clock_rewind_resets") or 0) + 1
                    logger.warning( "Telemetry series clock moved back %.1fs for subscription %s; baseline reset",  rewind_ms / 1000.0, subscription_id,)
                else:
                    out_of_order_samples += 1
                    continue
            is_rate_limited = self.global_sample_tokens < 1 or ( reserved_rate > 0 and bucket["tokens"] < 1)
            if is_rate_limited:
                rate_limited_samples += 1
                continue
            if is_new and (len(fingerprints) >= limit or len(self.global_series) >= max_series):
                # Budget full: drop idle series first, then re-check.
                if self.evict_expired_series(now=now, force=True):
                    is_new = fingerprint not in fingerprints
                if is_new and (len(fingerprints) >= limit or len(self.global_series) >= max_series):
                    series_limited += 1
                    continue
            rec = _capture_fp(fingerprint)
            self.global_sample_tokens -= 1
            if reserved_rate > 0:
                bucket["tokens"] -= 1
            metric_name = identity.split("{", 1)[0]
            counter_bits = counter_metrics.get(metric_name)
            offset = self.counter_offset_by_series.get(fingerprint, 0.0)
            if counter_bits:
                previous_value = self.last_counter_value_by_series.get(fingerprint)
                modulus = float(1 << counter_bits)
                if previous_value is not None and raw_value < previous_value:
                    if previous_value >= modulus * 0.9 and raw_value <= modulus * 0.1:
                        offset += modulus
                        self.counter_offset_by_series[fingerprint] = offset
                        rec["offset_written"] = True
                        rec["written_offset"] = offset
                self.last_counter_value_by_series[fingerprint] = raw_value
                rec["counter_written"] = True
                rec["written_counter"] = raw_value
            adjusted_value = raw_value + offset if counter_bits else raw_value
            accepted.append(f"{identity} {adjusted_value:.15g} {timestamp_text}")
            self.latest_timestamp_by_series[fingerprint] = timestamp_ms
            rec["ts_written"] = True
            rec["written_ts"] = timestamp_ms
            stats["clock_skew_ms"] = timestamp_ms - now_ms
            if is_new:
                fingerprints.add(fingerprint)
                self.global_series.add(fingerprint)
            self.series_owners.setdefault(fingerprint, set()).add(subscription_id)
            new_expires = max(self.series_expires_at.get(fingerprint, 0.0), now + series_ttl)
            self.series_expires_at[fingerprint] = new_expires
            rec["expires_written"] = True
            rec["written_expires"] = new_expires
        if series_limited:
            self.series_limited_total += series_limited
        dropped = rate_limited_samples + series_limited + out_of_order_samples
        if dropped:
            stats["dropped_samples"] += dropped
            stats["error_code"] = ( "SAMPLE_RATE_LIMIT_EXCEEDED" if rate_limited_samples else  "OUT_OF_ORDER_SAMPLE" if out_of_order_samples else  "SERIES_LIMIT_EXCEEDED")
        elif accepted:
            stats["error_code"] = ""
        written_clock_skew = stats.get("clock_skew_ms")
        if accepted:
            stats["last_valid_at"] = now_iso
            stats["last_valid_mono"] = now
            stats["last_valid_timestamp_seconds"] = now_epoch
            stats["samples_since_status"] += len(accepted)
        stats["active_series"] = len(fingerprints)
        accepted_count = len(accepted)
        def _rollback() -> None:
            if accepted_count:
                self.global_sample_tokens = min(sample_rate_limit * 2, self.global_sample_tokens + accepted_count)
                if reserved_rate > 0:
                    bucket["tokens"] = min(burst, bucket["tokens"] + accepted_count)
                stats["samples_since_status"] = max(0, int(stats.get("samples_since_status") or 0) - accepted_count)
                if stats.get("last_valid_mono") == now:
                    stats["last_valid_at"], stats["last_valid_mono"], stats["last_valid_timestamp_seconds"] = prev_last_valid
                if stats.get("clock_skew_ms") == written_clock_skew:
                    stats["clock_skew_ms"] = prev_clock_skew
            if series_limited:
                self.series_limited_total = max(0, self.series_limited_total - series_limited)
            if dropped:
                stats["dropped_samples"] = max(0, int(stats.get("dropped_samples") or 0) - dropped)
            if rewind_resets:
                self.clock_rewind_resets = max(0, self.clock_rewind_resets - rewind_resets)
                stats["clock_rewind_resets"] = max(0, int(stats.get("clock_rewind_resets") or 0) - rewind_resets)
            for fp, rec in fp_deltas.items():
                ts_reverted = False
                if rec["ts_written"] and self.latest_timestamp_by_series.get(fp) == rec["written_ts"]:
                    if rec["has_prev_ts"]:
                        self.latest_timestamp_by_series[fp] = rec["prev_ts"]
                    else:
                        self.latest_timestamp_by_series.pop(fp, None)
                    ts_reverted = True
                if rec["counter_written"] and self.last_counter_value_by_series.get(fp) == rec["written_counter"]:
                    if rec["has_prev_counter"]:
                        self.last_counter_value_by_series[fp] = rec["prev_counter"]
                    else:
                        self.last_counter_value_by_series.pop(fp, None)
                if rec["offset_written"] and self.counter_offset_by_series.get(fp) == rec["written_offset"]:
                    if rec["has_prev_offset"]:
                        self.counter_offset_by_series[fp] = rec["prev_offset"]
                    else:
                        self.counter_offset_by_series.pop(fp, None)
                if rec["expires_written"] and self.series_expires_at.get(fp) == rec["written_expires"]:
                    if rec["has_prev_expires"]:
                        self.series_expires_at[fp] = rec["prev_expires"]
                    else:
                        self.series_expires_at.pop(fp, None)
                if not rec["existed_in_sub"] and ts_reverted:
                    fingerprints.discard(fp)
                    owners = self.series_owners.get(fp)
                    if owners is not None:
                        owners.discard(subscription_id)
                        if not owners:
                            self.series_owners.pop(fp, None)
                            self.global_series.discard(fp)
            stats["active_series"] = len(fingerprints)
        return accepted, _rollback
    def status_snapshot(self) -> list[dict[str, Any]]:
        self.reload_config()
        now = time.monotonic()
        rows: list[dict[str, Any]] = []
        live_subscription_ids: set[str] = set()
        for source in self.config.get("sources", []):
            for subscription in source.get("subscriptions", []):
                subscription_id = str(subscription.get("id") or "")
                if not subscription_id:
                    continue
                live_subscription_ids.add(subscription_id)
                interval = max(1, int(subscription.get("interval_seconds") or 5))
                stats = self.subscription_stats.setdefault(subscription_id, {
                    "last_received_at": None, "last_received_mono": None,
                    "last_valid_at": None, "last_valid_mono": None,
                    "last_received_timestamp_seconds": None,
                    "last_valid_timestamp_seconds": None,
                    "sample_rate": 0.0, "samples_since_status": 0,
                    "dropped_samples": 0, "error_code": "",
                    "last_status_at": now, "state": "AWAITING_DEVICE",
                    "interval_seconds": interval, "active_series": 0,
                })
                elapsed = max(1.0, now - float(stats.get("last_status_at") or now))
                stats["sample_rate"] = float(stats.get("samples_since_status") or 0) / elapsed
                stats["samples_since_status"] = 0
                stats["last_status_at"] = now
                connection_state, data_state = _subscription_runtime_states(stats, interval, now)
                rows.append({
                    "subscription_id": subscription_id,
                    "last_received_at": stats.get("last_received_at"),
                    "last_valid_at": stats.get("last_valid_at"),
                    "active_series": int(stats.get("active_series") or 0),
                    "sample_rate": max(0.0, float(stats.get("sample_rate") or 0)),
                    "dropped_samples": int(stats.get("dropped_samples") or 0),
                    "clock_skew_ms": stats.get("clock_skew_ms"),
                    "error_code": str(stats.get("error_code") or ""),
                    "connection_state": connection_state,
                    "data_state": data_state,
                })
        for stale_id in set(self.subscription_stats) - live_subscription_ids:
            self.subscription_stats.pop(stale_id, None)
            self.subscription_sample_buckets.pop(stale_id, None)
            fingerprints = self.series_by_subscription.pop(stale_id, set())
            for fingerprint in fingerprints:
                owners = self.series_owners.get(fingerprint)
                if owners is not None:
                    owners.discard(stale_id)
                if not owners:
                    self._forget_series(fingerprint)
            self.counter_bits_by_subscription.pop(stale_id, None)
        self.evict_expired_series(now=now)
        return rows
    def prometheus_subscription_metrics(self, *, now_mono: float | None = None) -> list[str]:
        """Expose current per-subscription freshness without dashboard-range semantics."""
        self.reload_config()
        now = time.monotonic() if now_mono is None else now_mono
        families: dict[str, tuple[str, list[str]]] = {
            "nexora_telemetry_subscription_connection_state": ( "One-hot receiver connection state for each enabled telemetry subscription.", []),
            "nexora_telemetry_subscription_data_state": ( "One-hot valid-data freshness state for each enabled telemetry subscription.", []),
            "nexora_telemetry_subscription_last_received_timestamp_seconds": (
                "Unix timestamp when the receiver last received a message for the subscription; zero means never.", []
            ),
            "nexora_telemetry_subscription_last_valid_timestamp_seconds": ( "Unix timestamp when the receiver last accepted valid samples; zero means never.", []),
            "nexora_telemetry_subscription_expected_interval_seconds": ( "Configured expected telemetry sample interval for the subscription.", []),
        }
        for source in self.config.get("sources", []):
            for subscription in source.get("subscriptions", []):
                subscription_id = str(subscription.get("id") or "")
                if not subscription_id:
                    continue
                interval = max(1, int(subscription.get("interval_seconds") or 5))
                stats = self.subscription_stats.setdefault(subscription_id, {
                    "last_received_at": None,
                    "last_received_mono": None,
                    "last_valid_at": None,
                    "last_valid_mono": None,
                    "last_received_timestamp_seconds": None,
                    "last_valid_timestamp_seconds": None,
                    "sample_rate": 0.0,
                    "samples_since_status": 0,
                    "dropped_samples": 0,
                    "error_code": "",
                    "last_status_at": now,
                    "state": "AWAITING_DEVICE",
                    "interval_seconds": interval,
                    "active_series": 0,
                })
                stats["interval_seconds"] = interval
                connection_state, data_state = _subscription_runtime_states(stats, interval, now)
                labels = {
                    "tenant_id": source.get("tenant_id"),
                    "asset_id": source.get("asset_id"),
                    "device_id": source.get("device_id"),
                    "subscription_id": subscription_id,
                    "hostname": source.get("hostname"),
                    "vendor": source.get("vendor"),
                }
                rendered_labels = ",".join( f'{name}="{_prometheus_label_value(value)}"'  for name, value in labels.items())
                families["nexora_telemetry_subscription_connection_state"][1].append(
                    f'nexora_telemetry_subscription_connection_state{{{rendered_labels},state="{connection_state}"}} 1'
                )
                families["nexora_telemetry_subscription_data_state"][1].append( f'nexora_telemetry_subscription_data_state{{{rendered_labels},state="{data_state}"}} 1')
                families["nexora_telemetry_subscription_last_received_timestamp_seconds"][1].append(
                    "nexora_telemetry_subscription_last_received_timestamp_seconds"
                    f"{{{rendered_labels}}} {_prometheus_number(stats.get('last_received_timestamp_seconds'))}"
                )
                families["nexora_telemetry_subscription_last_valid_timestamp_seconds"][1].append(
                    "nexora_telemetry_subscription_last_valid_timestamp_seconds"
                    f"{{{rendered_labels}}} {_prometheus_number(stats.get('last_valid_timestamp_seconds'))}"
                )
                families["nexora_telemetry_subscription_expected_interval_seconds"][1].append(
                    "nexora_telemetry_subscription_expected_interval_seconds"
                    f"{{{rendered_labels}}} {interval}"
                )
        rows: list[str] = []
        for metric_name, (help_text, samples) in families.items():
            rows.extend((  f"# HELP {metric_name} {help_text}",  f"# TYPE {metric_name} gauge",  *samples, ))
        rows.extend(self.prometheus_series_budget_metrics())
        return rows
    def prometheus_series_budget_metrics(self) -> list[str]:
        """Review #20: expose the receiver's series budget for dashboards and alerts."""
        limit = max(1, int(self.limits.get("series") or _MAX_GLOBAL_SERIES))
        return [
            "# HELP nexora_telemetry_receiver_active_series Series currently tracked by the telemetry receiver.",
            "# TYPE nexora_telemetry_receiver_active_series gauge",
            f"nexora_telemetry_receiver_active_series {len(self.global_series)}",
            "# HELP nexora_telemetry_receiver_series_limit Configured global series budget of the telemetry receiver.",
            "# TYPE nexora_telemetry_receiver_series_limit gauge",
            f"nexora_telemetry_receiver_series_limit {limit}",
            "# HELP nexora_telemetry_receiver_series_evicted_total Idle series evicted after their TTL.",
            "# TYPE nexora_telemetry_receiver_series_evicted_total counter",
            f"nexora_telemetry_receiver_series_evicted_total {self.series_evicted_total}",
            "# HELP nexora_telemetry_receiver_skipped_bad_frames_total Undecodable frames skipped without closing the stream.",
            "# TYPE nexora_telemetry_receiver_skipped_bad_frames_total counter",
            f"nexora_telemetry_receiver_skipped_bad_frames_total {self.skipped_bad_frames}",
            "# HELP nexora_telemetry_receiver_remote_write_retries_total Remote-write retries that later succeeded.",
            "# TYPE nexora_telemetry_receiver_remote_write_retries_total counter",
            f"nexora_telemetry_receiver_remote_write_retries_total {self.remote_write_retries}",
            "# HELP nexora_telemetry_receiver_clock_rewind_resets_total Series baselines reset after a device clock moved back.",
            "# TYPE nexora_telemetry_receiver_clock_rewind_resets_total counter",
            f"nexora_telemetry_receiver_clock_rewind_resets_total {self.clock_rewind_resets}",
            "# HELP nexora_telemetry_receiver_series_limited_samples_total Samples dropped because the series budget was full.",
            "# TYPE nexora_telemetry_receiver_series_limited_samples_total counter",
            f"nexora_telemetry_receiver_series_limited_samples_total {self.series_limited_total}",
        ]
STATE = ReceiverState()

def _peer_ip(context: grpc.aio.ServicerContext) -> str:
    peer = str(context.peer() or "")
    for prefix in ("ipv4:", "ipv6:"):
        if peer.startswith(prefix):
            address = peer[len(prefix):].rsplit(":", 1)[0]
            if address.startswith("[") and address.endswith("]"):
                address = address[1:-1]
            return address
    return ""

def _peer_cert_id(context: grpc.aio.ServicerContext) -> set[str]:
    try:
        auth = context.auth_context() or {}
    except Exception:
        return set()
    identities: set[str] = set()
    for key in ("x509_common_name", "x509_subject_alternative_name"):
        for value in auth.get(key, ()):
            if isinstance(value, bytes):
                identities.add(value.decode("utf-8", "replace"))
    for value in auth.get("x509_pem_cert", ()):
        if isinstance(value, bytes):
            identities.add("sha256:" + hashlib.sha256(value).hexdigest())
            try:
                der = ssl.PEM_cert_to_DER_cert(value.decode("ascii"))
                identities.add("sha256:" + hashlib.sha256(der).hexdigest())
            except (UnicodeDecodeError, ValueError):
                pass
    return identities

def _resolve_source(context: grpc.aio.ServicerContext, vendor: str, protocol: str) -> dict[str, Any] | None:
    STATE.reload_config()
    remote_ip = _peer_ip(context)
    certificate_ids = _peer_cert_id(context)
    is_secure = bool(certificate_ids)
    allow_insecure = str(STATE.config.get("accept_insecure", "false")).strip().casefold() in {"1", "true", "yes", "on"}
    if not is_secure and not allow_insecure:
        return None
    for source in STATE.config.get("sources", []):
        if not isinstance(source, dict) or not source.get("enabled", True):
            continue
        if str(source.get("vendor") or "").casefold() != vendor.casefold():
            continue
        if str(source.get("protocol") or "").casefold() != protocol.casefold():
            continue
        if is_secure:
            allowed_ids = {str(value) for value in source.get("certificate_ids", [])}
            if not certificate_ids.intersection(allowed_ids):
                continue
            allowed_ips = {str(value) for value in source.get("allowed_source_ips", [])}
            if allowed_ips and (not remote_ip or remote_ip not in allowed_ips):
                continue
        else:
            allowed_ips = {str(value) for value in source.get("allowed_source_ips", [])}
            if not remote_ip or remote_ip not in allowed_ips:
                continue
        return source
    return None

def _max_bad_frames_per_stream() -> int:
    """Review #22: ``TELEMETRY_MAX_BAD_FRAMES_PER_STREAM`` (default 50)."""
    try:
        return max(0, int(os.environ.get("TELEMETRY_MAX_BAD_FRAMES_PER_STREAM", "50")))
    except (TypeError, ValueError):
        return 50
_REMOTE_WRITE_RETRY_DELAYS = (0.2, 0.5, 1.0)

async def _post_with_retry(client, url: str, content: bytes):
    """Review #22: retry transient remote-write failures before giving up."""
    last_exc: Exception | None = None
    for attempt, delay in enumerate((0.0,) + _REMOTE_WRITE_RETRY_DELAYS):
        if delay:
            await asyncio.sleep(delay)
        try:
            response = await client.post( url,  content=content,  headers={"Content-Type": "text/plain; version=0.0.4"},)
            status = int(getattr(response, "status_code", 200) or 200)
            if status >= 500 or status == 429:
                response.raise_for_status()
            response.raise_for_status()
            if attempt:
                STATE.remote_write_retries += attempt
            return response
        except httpx.HTTPStatusError as exc:
            status = int(getattr(exc.response, "status_code", 0) or 0)
            if status and status < 500 and status != 429:
                raise  # a 4xx will not succeed on retry
            last_exc = exc
        except httpx.TransportError as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc

async def _forward(samples: list[str]) -> None:
    if not samples:
        return
    for line in samples:
        if len(line.encode("utf-8")) + 1 > _MAX_BATCH_BYTES:
            raise SampleTooLargeError("single telemetry sample exceeds the write batch limit")
    url = os.environ.get("TELEMETRY_REMOTE_WRITE_URL", "http://vmagent:8429/api/v1/import/prometheus")
    client = _get_http_client()
    for offset in range(0, len(samples), _MAX_BATCH_SAMPLES):
        batch: list[str] = []
        size = 0
        for line in samples[offset:offset + _MAX_BATCH_SAMPLES]:
            encoded_size = len(line.encode("utf-8")) + 1
            if batch and size + encoded_size > _MAX_BATCH_BYTES:
                await _post_with_retry(client, url, ("\n".join(batch) + "\n").encode("utf-8"))
                STATE.forwarded_samples += len(batch)
                batch, size = [], 0
            batch.append(line)
            size += encoded_size
        if batch:
            await _post_with_retry(client, url, ("\n".join(batch) + "\n").encode("utf-8"))
            STATE.forwarded_samples += len(batch)

def _source_subscriptions(source: dict[str, Any], path: str) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for subscription in source.get("subscriptions", []):
        if not isinstance(subscription, dict) or not subscription.get("enabled", False):
            continue
        # Review #43: shared rule with the control plane and normalizer.
        if not path_filters_match(subscription.get("path_filters") or [], path):
            continue
        matched.append(subscription)
    return matched

def _record_subscription_error(subscription: dict[str, Any], error_code: str) -> None:
    subscription_id = str(subscription.get("id") or "")
    if not subscription_id:
        return
    now_mono = time.monotonic()
    stats = STATE.subscription_stats.setdefault(subscription_id, {
        "last_received_at": None, "last_received_mono": None,
        "last_valid_at": None, "last_valid_mono": None,
        "last_received_timestamp_seconds": None,
        "last_valid_timestamp_seconds": None,
        "sample_rate": 0.0, "samples_since_status": 0,
        "dropped_samples": 0, "error_code": "",
        "clock_skew_ms": None, "last_status_at": now_mono,
        "state": "AWAITING_DEVICE",
    })
    now_epoch = time.time()
    stats["last_received_at"] = datetime.fromtimestamp(now_epoch, timezone.utc).replace(microsecond=0).isoformat()
    stats["last_received_mono"] = now_mono
    stats["last_received_timestamp_seconds"] = now_epoch
    stats["interval_seconds"] = int(subscription.get("interval_seconds") or 5)
    stats["error_code"] = error_code

async def _accept_message(context, *, vendor: str, protocol: str, source_path: str,
                          payload: bytes, source_time: Any = None,
                          source_row_timestamps: dict[int, int | None] | None = None) -> None:
    source = _resolve_source(context, vendor, protocol)
    if source is None:
        STATE.rejected_messages += 1
        STATE.last_error_code = "SOURCE_UNAUTHORIZED"
        status_code = grpc.StatusCode.PERMISSION_DENIED if grpc is not None else "PERMISSION_DENIED"
        await context.abort(status_code, "source is not authorized")
        return
    subscriptions = _source_subscriptions(source, source_path)
    if not subscriptions:
        STATE.rejected_messages += 1
        STATE.last_error_code = "SUBSCRIPTION_UNMAPPED"
        return
    sample_timestamp_ms = _telemetry_timestamp_ms(source_time)
    if sample_timestamp_ms is None:
        error_code = ( "SOURCE_TIMESTAMP_MISSING"  if source_time is None or source_time == ""  else "SOURCE_TIMESTAMP_INVALID")
        STATE.rejected_messages += 1
        STATE.last_error_code = error_code
        for subscription in subscriptions:
            _record_subscription_error(subscription, error_code)
        return
    produced_any = False
    last_err = ""
    row_timestamp_error = ""
    for subscription in subscriptions:
        try:
            samples = normalize_message( payload=payload,  source_path=source_path,  source_timestamp=sample_timestamp_ms,  device=source,  subscription=subscription,)
        except TelemetryPayloadError as exc:
            STATE.rejected_messages += 1
            STATE.last_error_code = exc.code
            last_err = exc.code
            _record_subscription_error(subscription, exc.code)
            continue
        if source_row_timestamps is not None and samples:
            samples, timestamp_error = _align_samples_to_source_row_timestamps( samples, source_row_timestamps,)
            if timestamp_error:
                row_timestamp_error = timestamp_error
                last_err = timestamp_error
                STATE.rejected_messages += 1
                STATE.last_error_code = timestamp_error
                _record_subscription_error(subscription, timestamp_error)
                continue
        if not samples:
            last_err = "NO_MATCHING_FIELDS"
            STATE.last_error_code = "NO_MATCHING_FIELDS"
            _record_subscription_error(subscription, "NO_MATCHING_FIELDS")
            logger.warning(
                "Telemetry frame yielded 0 normalized samples vendor=%s protocol=%s path=%s key_paths=%s",
                vendor,
                protocol,
                str(source_path or "")[:160],
                _safe_key_paths(payload),
            )
            continue
        produced_any = True
        samples, rollback_samples = STATE.accept_samples_with_rollback(subscription, samples)
        if samples:
            try:
                await _forward(samples)
            except SampleTooLargeError:
                rollback_samples()
                stats = STATE.subscription_stats.get(str(subscription.get("id") or ""), {})
                stats["error_code"] = "SAMPLE_TOO_LARGE"
                raise
            except httpx.HTTPError:
                rollback_samples()
                STATE.write_failures += 1
                stats = STATE.subscription_stats.get(str(subscription.get("id") or ""), {})
                stats["error_code"] = "REMOTE_WRITE_FAILED"
                raise
    if produced_any:
        STATE.accepted_messages += 1
        STATE.last_error_code = row_timestamp_error
    elif last_err:
        STATE.last_error_code = last_err

async def _push_runtime_status() -> None:
    token_path = Path(os.environ.get("TELEMETRY_STATUS_TOKEN_FILE", "/run/telemetry-control/status.token"))
    endpoint = os.environ.get("TELEMETRY_STATUS_URL", "http://netops:8003/api/monitoring/telemetry/internal/status")
    while True:
        await asyncio.sleep(10)
        token = ""
        try:
            token = token_path.read_text(encoding="ascii").strip()
        except OSError:
            continue
        config = STATE.config
        collector_id = str(config.get("collector_id") or "")
        if not collector_id:
            continue
        items = STATE.status_snapshot()
        if not items:
            continue
        try:
            client = _get_http_client()
            for offset in range(0, len(items), 500):
                body = {"collector_id": collector_id, "items": items[offset:offset + 500]}
                response = await client.post(endpoint, json=body, headers={"X-Telemetry-Token": token})
                response.raise_for_status()
        except httpx.HTTPError:
            logger.warning("Telemetry receiver runtime status update failed")

async def _huawei_data_publish(request_iterator: AsyncIterator[bytes], context: grpc.aio.ServicerContext):
    bad_frames = 0  # review #22: per-stream count of skipped bad frames
    try:
        async for request in request_iterator:
            req_id = 0
            try:
                req_id, encoding, payload = decode_huawei_service_args_with_req_id(request)
                if encoding == "packed_data_json":
                    document = json.loads(payload.decode("utf-8"))
                    records = document.get("telemetry", []) if isinstance(document, dict) else []
                    if not isinstance(records, list):
                        raise ProtobufWireError("Huawei packed_data_json telemetry must be an array")
                    for record in records:
                        if not isinstance(record, dict):
                            continue
                        for path, msg_ts, unwrapped in _unwrap_huawei_json_records(record):
                            body = json.dumps(unwrapped, separators=(",", ":")).encode("utf-8")
                            await _accept_message( context,  vendor="Huawei",  protocol="huawei_grpc_dialout_json",  source_path=path,  payload=body,  source_time=msg_ts,)
                elif encoding == "data_json":
                    document = json.loads(payload.decode("utf-8"))
                    if not isinstance(document, dict):
                        raise ProtobufWireError("Huawei data_json must contain an object")
                    for path, msg_ts, unwrapped in _unwrap_huawei_json_records(document):
                        body = json.dumps(unwrapped, separators=(",", ":")).encode("utf-8")
                        await _accept_message( context,  vendor="Huawei",  protocol="huawei_grpc_dialout_json",  source_path=path,  payload=body,  source_time=msg_ts,)
                else:
                    # GPB binary (serviceArgs.data field 2 or packed_data field 5)
                    gpb_docs = decode_huawei_gpb_payload(payload, packed=(encoding == "packed_data"))
                    for gpb_doc in gpb_docs:
                        for path, msg_ts, unwrapped in _unwrap_huawei_json_records(gpb_doc):
                            body = json.dumps(unwrapped, separators=(",", ":")).encode("utf-8")
                            await _accept_message( context,  vendor="Huawei",  protocol="huawei_grpc_dialout_json",  source_path=path,  payload=body,  source_time=msg_ts,)
            except SampleTooLargeError:
                STATE.rejected_messages += 1
                STATE.last_error_code = "SAMPLE_TOO_LARGE"
                logger.warning("Telemetry receiver rejected a message containing a sample exceeding %d bytes", _MAX_BATCH_BYTES)
            except (ProtobufWireError, ValueError, UnicodeDecodeError):
                STATE.rejected_messages += 1
                STATE.last_error_code = "PAYLOAD_INVALID"
                status_code = grpc.StatusCode.INVALID_ARGUMENT if grpc is not None else "INVALID_ARGUMENT"
                # Review #22: skip one bad frame instead of dropping the whole stream;
                # abort only when a stream keeps sending undecodable frames.
                bad_frames += 1
                STATE.skipped_bad_frames += 1
                if bad_frames > _max_bad_frames_per_stream():
                    await context.abort(status_code, "invalid telemetry payload")
                logger.warning("Telemetry receiver skipped an undecodable frame (stream total=%d)", bad_frames)
            except httpx.HTTPError:
                STATE.last_error_code = "REMOTE_WRITE_FAILED"
                status_code = grpc.StatusCode.UNAVAILABLE if grpc is not None else "UNAVAILABLE"
                await context.abort(status_code, "telemetry write unavailable")
            yield encode_huawei_service_args(req_id)
    except asyncio.CancelledError:
        raise

async def _h3c_dialout(request_iterator: AsyncIterator[bytes], context: grpc.aio.ServicerContext):
    bad_frames = 0  # review #22: per-stream count of skipped bad frames
    try:
        async for request in request_iterator:
            try:
                _producer, _device_name, path, payload = decode_h3c_v2_dialout(request)
                document = json.loads(payload.decode("utf-8"))
                if not isinstance(document, dict):
                    raise ProtobufWireError("H3C jsonData must contain an object")
                normalized_doc, source_time = _unwrap_h3c_document(document)
                body = json.dumps(normalized_doc, separators=(",", ":")).encode("utf-8")
                await _accept_message( context,  vendor="H3C",  protocol="h3c_grpc_dialout_json_v2",  source_path=path,  payload=body,  source_time=source_time,)
            except SampleTooLargeError:
                STATE.rejected_messages += 1
                STATE.last_error_code = "SAMPLE_TOO_LARGE"
                logger.warning("Telemetry receiver rejected an H3C message containing a sample exceeding %d bytes", _MAX_BATCH_BYTES)
            except (ProtobufWireError, ValueError, UnicodeDecodeError):
                STATE.rejected_messages += 1
                STATE.last_error_code = "PAYLOAD_INVALID"
                status_code = grpc.StatusCode.INVALID_ARGUMENT if grpc is not None else "INVALID_ARGUMENT"
                # Review #22: skip one bad frame instead of dropping the whole stream;
                # abort only when a stream keeps sending undecodable frames.
                bad_frames += 1
                STATE.skipped_bad_frames += 1
                if bad_frames > _max_bad_frames_per_stream():
                    await context.abort(status_code, "invalid H3C telemetry payload")
                logger.warning("Telemetry receiver skipped an undecodable frame (stream total=%d)", bad_frames)
            except httpx.HTTPError:
                STATE.last_error_code = "REMOTE_WRITE_FAILED"
                status_code = grpc.StatusCode.UNAVAILABLE if grpc is not None else "UNAVAILABLE"
                await context.abort(status_code, "telemetry write unavailable")
        return encode_h3c_v2_response()
    except asyncio.CancelledError:
        raise

async def _h3c_v3_dialout(request_iterator: AsyncIterator[bytes], context: grpc.aio.ServicerContext):
    fragments: dict[int, tuple[float, int, bytearray]] = {}
    bad_frames = 0  # review #22: per-stream count of skipped bad frames
    try:
        async for request in request_iterator:
            try:
                now = time.monotonic()
                for key, value in list(fragments.items()):
                    if now - value[0] > 5.0:
                        fragments.pop(key, None)
                        STATE.fragment_buffered_bytes = max(0, STATE.fragment_buffered_bytes - len(value[2]))
                request_id, total_size, payload = decode_h3c_v3_envelope(request)
                if total_size:
                    if total_size > _MAX_GRPC_MESSAGE_BYTES or not request_id or not payload:
                        raise ProtobufWireError("invalid H3C fragment declaration")
                    existing = fragments.get(request_id)
                    if existing is None:
                        if len(fragments) >= 8:
                            raise ProtobufWireError("H3C fragment queue is full")
                        existing = (now, total_size, bytearray())
                    elif existing[1] != total_size:
                        fragments.pop(request_id, None)
                        STATE.fragment_buffered_bytes = max(0, STATE.fragment_buffered_bytes - len(existing[2]))
                        raise ProtobufWireError("H3C fragment totalSize changed")
                    if STATE.fragment_buffered_bytes + len(payload) > _MAX_GLOBAL_FRAGMENT_BYTES:
                        prior = fragments.pop(request_id, None)
                        if prior:
                            STATE.fragment_buffered_bytes = max(0, STATE.fragment_buffered_bytes - len(prior[2]))
                        raise ProtobufWireError("global H3C fragment buffer is full")
                    existing[2].extend(payload)
                    STATE.fragment_buffered_bytes += len(payload)
                    if len(existing[2]) > total_size:
                        fragments.pop(request_id, None)
                        STATE.fragment_buffered_bytes = max(0, STATE.fragment_buffered_bytes - len(existing[2]))
                        raise ProtobufWireError("H3C fragment exceeds totalSize")
                    if len(existing[2]) < total_size:
                        fragments[request_id] = existing
                        yield encode_h3c_v3_response(request_id)
                        continue
                    payload = bytes(existing[2])
                    fragments.pop(request_id, None)
                    STATE.fragment_buffered_bytes = max(0, STATE.fragment_buffered_bytes - len(existing[2]))
                records = decode_h3c_v3_data(payload)
                for path, timestamp, record_payload in records:
                    document = json.loads(record_payload.decode("utf-8"))
                    if not isinstance(document, dict):
                        raise ProtobufWireError("H3C v3 data_str must contain a JSON object")
                    normalized_doc, inner_ts = _unwrap_h3c_document(document)
                    body = json.dumps(normalized_doc, separators=(",", ":")).encode("utf-8")
                    await _accept_message( context,  vendor="H3C",  protocol="h3c_grpc_dialout_json_v3",  source_path=path,  payload=body,  source_time=timestamp or inner_ts,)
                yield encode_h3c_v3_response(request_id)
            except SampleTooLargeError:
                STATE.rejected_messages += 1
                STATE.last_error_code = "SAMPLE_TOO_LARGE"
                logger.warning("Telemetry receiver rejected an H3C v3 message containing a sample exceeding %d bytes", _MAX_BATCH_BYTES)
            except (ProtobufWireError, ValueError, UnicodeDecodeError):
                STATE.rejected_messages += 1
                STATE.last_error_code = "PAYLOAD_INVALID"
                status_code = grpc.StatusCode.INVALID_ARGUMENT if grpc is not None else "INVALID_ARGUMENT"
                # Review #22: skip one bad frame instead of dropping the whole stream;
                # abort only when a stream keeps sending undecodable frames.
                bad_frames += 1
                STATE.skipped_bad_frames += 1
                if bad_frames > _max_bad_frames_per_stream():
                    await context.abort(status_code, "invalid H3C three-layer JSON payload")
                logger.warning("Telemetry receiver skipped an undecodable frame (stream total=%d)", bad_frames)
            except httpx.HTTPError:
                STATE.last_error_code = "REMOTE_WRITE_FAILED"
                status_code = grpc.StatusCode.UNAVAILABLE if grpc is not None else "UNAVAILABLE"
                await context.abort(status_code, "telemetry write unavailable")
    finally:
        for value in fragments.values():
            STATE.fragment_buffered_bytes = max(0, STATE.fragment_buffered_bytes - len(value[2]))

def _cisco_source_timestamp_data( canonical: dict[str, Any],) -> tuple[dict[int, int | None] | None, Any]:
    """Return message and per-row Cisco timestamps in the normalizer's ms unit."""
    rows = canonical.get("rows")
    if not isinstance(rows, list) or not rows:
        return None, canonical.get("msg_timestamp")
    message_timestamp = canonical.get("msg_timestamp")
    message_timestamp_ms = _telemetry_timestamp_ms(message_timestamp)
    row_timestamps: dict[int, int | None] = {}
    fallback_source_time: Any = message_timestamp
    for index, row in enumerate(rows):
        raw_timestamp = row.get("timestamp") if isinstance(row, dict) else None
        if raw_timestamp in (None, "", 0):
            raw_timestamp = message_timestamp
        row_timestamp_ms = _telemetry_timestamp_ms(raw_timestamp)
        row_timestamps[index] = row_timestamp_ms
        if message_timestamp_ms is None and row_timestamp_ms is not None:
            message_timestamp_ms = row_timestamp_ms
            fallback_source_time = row_timestamp_ms
        elif fallback_source_time in (None, "") and raw_timestamp not in (None, ""):
            fallback_source_time = raw_timestamp
    return row_timestamps, message_timestamp_ms if message_timestamp_ms is not None else fallback_source_time

def _align_samples_to_source_row_timestamps( samples: list[str], row_timestamps: dict[int, int | None],) -> tuple[list[str], str | None]:
    """Attach row time by the original wildcard index; reject ambiguous matches."""
    unique_timestamps = set(row_timestamps.values())
    if len(unique_timestamps) == 1 and None not in unique_timestamps:
        timestamp_ms = next(iter(unique_timestamps))
        assert timestamp_ms is not None
        return [ f"{identity} {value} {timestamp_ms}"  for identity, value, _timestamp in (sample.rsplit(" ", 2) for sample in samples)], None
    aligned: list[str] = []
    for sample in samples:
        identity, value, _timestamp = sample.rsplit(" ", 2)
        labels = identity.partition("{")[2].rsplit("}", 1)[0]
        index_match = re.search(r'(?:^|,)telemetry_index="([0-9]+)"(?:,|$)', labels)
        if index_match is None:
            return [], "SOURCE_TIMESTAMP_UNRESOLVED"
        timestamp_ms = row_timestamps.get(int(index_match.group(1)))
        if timestamp_ms is None:
            return [], "SOURCE_TIMESTAMP_INVALID"
        aligned.append(f"{identity} {value} {timestamp_ms}")
    return aligned, None

async def _cisco_mdt_dialout(request_iterator: AsyncIterator[bytes], context: grpc.aio.ServicerContext):
    bad_frames = 0  # review #22: per-stream count of skipped bad frames
    try:
        async for request in request_iterator:
            req_id = 0
            try:
                req_id, payload, errors = decode_cisco_mdt_dialout_args(request)
                if errors and not payload:
                    logger.warning("Cisco MDT dial-out device reported error frame req_id=%s", req_id)
                    yield encode_cisco_mdt_response(req_id)
                    continue
                if payload.lstrip().startswith(b"{"):
                    document = json.loads(payload.decode("utf-8"))
                    if not isinstance(document, dict):
                        raise ProtobufWireError("Cisco MDT JSON payload must be an object")
                    encoding_path, msg_ts, canonical = _unwrap_cisco_json_document(document)
                else:
                    canonical = decode_cisco_telemetry_gpbkv(payload)
                    for row in canonical.get("rows", []):
                        if isinstance(row, dict) and isinstance(row.get("content"), dict):
                            _enrich_cisco_row_content(row["content"])
                    encoding_path = str(canonical.get("encoding_path") or "")
                    msg_ts = canonical.get("msg_timestamp")
                if not encoding_path:
                    raise ProtobufWireError("Cisco MDT payload is missing encoding_path")
                row_timestamps, source_time = _cisco_source_timestamp_data(canonical)
                body = json.dumps(canonical, separators=(",", ":")).encode("utf-8")
                await _accept_message(
                    context,
                    vendor="Cisco",
                    protocol="cisco_mdt_grpc_dialout",
                    source_path=encoding_path,
                    payload=body,
                    source_time=source_time if source_time is not None else msg_ts,
                    source_row_timestamps=row_timestamps,
                )
            except SampleTooLargeError:
                STATE.rejected_messages += 1
                STATE.last_error_code = "SAMPLE_TOO_LARGE"
                logger.warning("Telemetry receiver rejected a Cisco MDT message containing a sample exceeding %d bytes", _MAX_BATCH_BYTES)
            except (ProtobufWireError, ValueError, UnicodeDecodeError):
                STATE.rejected_messages += 1
                STATE.last_error_code = "PAYLOAD_INVALID"
                status_code = grpc.StatusCode.INVALID_ARGUMENT if grpc is not None else "INVALID_ARGUMENT"
                # Review #22: skip one bad frame instead of dropping the whole stream;
                # abort only when a stream keeps sending undecodable frames.
                bad_frames += 1
                STATE.skipped_bad_frames += 1
                if bad_frames > _max_bad_frames_per_stream():
                    await context.abort(status_code, "invalid Cisco MDT telemetry payload")
                logger.warning("Telemetry receiver skipped an undecodable frame (stream total=%d)", bad_frames)
            except httpx.HTTPError:
                STATE.last_error_code = "REMOTE_WRITE_FAILED"
                status_code = grpc.StatusCode.UNAVAILABLE if grpc is not None else "UNAVAILABLE"
                await context.abort(status_code, "telemetry write unavailable")
            yield encode_cisco_mdt_response(req_id)
    except asyncio.CancelledError:
        raise

async def _http_health(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        request = await asyncio.wait_for(reader.readline(), timeout=2.0)
        method, path, _ = request.decode("ascii", "replace").strip().split(" ", 2)
        while await reader.readline() not in (b"\r\n", b"\n", b""):
            pass
        if method != "GET" or path not in {"/health", "/metrics"}:
            status, body, content_type = "404 Not Found", b"not found\n", "text/plain"
        elif path == "/health":
            STATE.reload_config()
            body, content_type = b"ok\n", "text/plain"
            status = "200 OK"
        else:
            uptime = max(0, time.time() - STATE.started_at)
            rows = [
                "# HELP nexora_telemetry_receiver_messages_total Messages accepted by the independent receiver.",
                "# TYPE nexora_telemetry_receiver_messages_total counter",
                f"nexora_telemetry_receiver_messages_total{{status=\"accepted\"}} {STATE.accepted_messages}",
                f"nexora_telemetry_receiver_messages_total{{status=\"rejected\"}} {STATE.rejected_messages}",
                "# HELP nexora_telemetry_receiver_samples_total Normalized samples forwarded to vmagent.",
                "# TYPE nexora_telemetry_receiver_samples_total counter",
                f"nexora_telemetry_receiver_samples_total {STATE.forwarded_samples}",
                "# HELP nexora_telemetry_receiver_write_failures_total Failed writes to vmagent.",
                "# TYPE nexora_telemetry_receiver_write_failures_total counter",
                f"nexora_telemetry_receiver_write_failures_total {STATE.write_failures}",
                "# HELP nexora_telemetry_receiver_uptime_seconds Receiver process uptime.",
                "# TYPE nexora_telemetry_receiver_uptime_seconds gauge",
                f"nexora_telemetry_receiver_uptime_seconds {uptime:.0f}",
            ]
            rows.extend(STATE.prometheus_subscription_metrics())
            body, content_type = ("\n".join(rows) + "\n").encode(), "text/plain; version=0.0.4"
            status = "200 OK"
        writer.write(f"HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii") + body)
        await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

def _load_server_credentials() -> grpc.ServerCredentials | None:
    """Load mTLS credentials only when TELEMETRY_TLS_ENABLED is truthy and all 3 files exist."""
    if not _env_truthy("TELEMETRY_TLS_ENABLED", default=False):
        return None
    cert_path = os.environ.get("TELEMETRY_SERVER_CERT_FILE", "").strip() or "/run/telemetry-certs/server.crt"
    key_path = os.environ.get("TELEMETRY_SERVER_KEY_FILE", "").strip() or "/run/telemetry-certs/server.key"
    ca_path = os.environ.get("TELEMETRY_CLIENT_CA_FILE", "").strip() or "/run/telemetry-certs/client-ca.crt"
    missing = [path for path in (cert_path, key_path, ca_path) if not Path(path).is_file()]
    if missing:
        raise RuntimeError( "TELEMETRY_TLS_ENABLED is enabled, but required TLS files are missing: "  + ", ".join(missing))
    root = Path(ca_path).read_bytes()
    key = Path(key_path).read_bytes()
    cert = Path(cert_path).read_bytes()
    return grpc.ssl_server_credentials( [(key, cert)],  root_certificates=root,  require_client_auth=True,)

async def serve() -> None:
    STATE.reload_config()
    grpc_host = os.environ.get("TELEMETRY_GRPC_BIND", "0.0.0.0:10051")
    metrics_host = os.environ.get("TELEMETRY_HEALTH_BIND", "0.0.0.0:10052")
    server = grpc.aio.server(options=list(GRPC_SERVER_OPTIONS))
    raw = dict( request_deserializer=lambda value: value,  response_serializer=lambda value: value,)
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(
        "huawei_dialout.gRPCDataservice",
        {"dataPublish": grpc.stream_stream_rpc_method_handler(_huawei_data_publish, **raw)},
    ),))
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(
        "grpc_dialout.GRPCDialout",
        {"Dialout": grpc.stream_unary_rpc_method_handler(  _h3c_dialout,  request_deserializer=lambda value: value,  response_serializer=lambda value: value, )},
    ),))
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(
        "grpc_dialout_v3.gRPCDialoutV3",
        {"DialoutV3": grpc.stream_stream_rpc_method_handler(_h3c_v3_dialout, **raw)},
    ),))
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(
        "mdt_grpc_dialout.gRPCMdtDialout",
        {"MdtDialout": grpc.stream_stream_rpc_method_handler(_cisco_mdt_dialout, **raw)},
    ),))
    credentials = _load_server_credentials()
    if credentials is None and not bool(STATE.config.get("accept_insecure")):
        logger.warning("No TLS configured; receiver runs in IP-allowlist mode and rejects unauthorized sources")
    bound_port = server.add_insecure_port(grpc_host) if credentials is None else server.add_secure_port(grpc_host, credentials)
    if not bound_port:
        raise RuntimeError("Telemetry gRPC bind failed")
    await server.start()
    metrics_address, metrics_port = metrics_host.rsplit(":", 1)
    metrics_address = metrics_address.strip("[]")
    health_server = await asyncio.start_server(_http_health, metrics_address, int(metrics_port))
    status_task = asyncio.create_task(_push_runtime_status(), name="telemetry-runtime-status")
    async with health_server:
        try:
            await asyncio.gather(server.wait_for_termination(), health_server.serve_forever(), status_task)
        finally:
            status_task.cancel()
            await server.stop(grace=10)
            await _close_http_client()

def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
if __name__ == "__main__":
    main()
