"""Docker and host metrics collection for the bounded capacity runner.

Queries Docker Engine through its Unix socket and supplements runtime state via
read-only ``docker inspect`` / ``docker events``.  Missing counters stay ``None``
and are recorded in ``missing_metrics``; Engine stats memory limits are ignored.
"""
from __future__ import annotations

import csv
import datetime as _datetime
import http.client
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from typing import Any, Callable, Mapping, Optional
from urllib.parse import quote

PROC_ROOT = Path("/proc")
STATS_TIMEOUT_SECONDS = 4.0
INSPECT_INTERVAL_SECONDS = 10.0
CONTAINER_CSV_COLUMNS = [
    "timestamp_utc", "phase", "container", "service", "role", "cpu_percent",
    "cpu_limit_cores", "cpu_limit_percent", "memory_usage_bytes", "memory_working_set_bytes",
    "memory_limit_bytes", "memory_percent", "net_rx_bytes", "net_tx_bytes",
    "net_rx_bytes_per_second", "net_tx_bytes_per_second", "block_read_bytes",
    "block_write_bytes", "block_read_bytes_per_second", "block_write_bytes_per_second",
    "pids", "cpu_throttled_periods_delta", "cpu_periods_delta",
    "cpu_throttled_ratio_percent", "cpu_throttled_seconds_delta", "oom_killed",
    "restart_count", "status", "error",
]
HOST_CSV_COLUMNS = [
    "timestamp_utc", "phase", "available_bytes", "total_bytes", "available_percent",
    "swap_total_bytes", "swap_free_bytes", "cpu_busy_seconds", "cpu_iowait_seconds",
    "cpu_busy_delta_seconds", "cpu_iowait_delta_seconds", "cpu_busy_percent",
    "load_1m", "load_5m", "load_15m", "disk_free_bytes", "disk_total_bytes", "status", "error",
]
_ROW_SERIES_MAP = (
    ("cpu_percent", "cpu_values"), ("memory_usage_bytes", "memory_values"),
    ("memory_working_set_bytes", "working_set_values"), ("memory_percent", "memory_percent_values"),
    ("net_rx_bytes", "net_rx_values"), ("net_tx_bytes", "net_tx_values"),
    ("block_read_bytes", "block_read_values"), ("block_write_bytes", "block_write_values"),
)
_THROTTLE_DELTA_MAP = (
    ("cpu_throttled_periods_delta", "cpu_throttled_periods"),
    ("cpu_periods_delta", "cpu_periods"),
    ("cpu_throttled_seconds_delta", "cpu_throttled_seconds"),
)
_PHASE_COUNTER_MAP = (
    ("_net_rx_phase_delta", "net_rx_delta_total", "net_rx_bytes"),
    ("_net_tx_phase_delta", "net_tx_delta_total", "net_tx_bytes"),
    ("_block_read_phase_delta", "block_read_delta_total", "block_read_bytes"),
    ("_block_write_phase_delta", "block_write_delta_total", "block_write_bytes"),
)


class _DockerHTTPError(RuntimeError):
    def __init__(self, status: int, body: str = "") -> None:
        self.status, self.body = status, body
        super().__init__(f"docker HTTP {status}")


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:  # pragma: no cover
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.socket_path)
        except Exception:
            sock.close()
            raise
        self.sock = sock


def _utc_now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _utc_since_arg() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        try:
            result = float(value.strip())
        except (TypeError, ValueError):
            return None
        return result if math.isfinite(result) else None
    return None


def _integer(value: Any, default: Optional[int] = None) -> Optional[int]:
    num = _number(value)
    if num is None:
        return default
    try:
        return int(num)
    except (TypeError, ValueError, OverflowError):
        return default


def _positive_float(value: Any) -> Optional[float]:
    result = _number(value)
    return result if result is not None and result > 0 else None


def _bool(value: Any, default: Optional[bool] = None) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off"}:
            return False
    return default


def _nested(mapping: Any, *keys: str) -> Any:
    cur = mapping
    for key in keys:
        if not isinstance(cur, Mapping):
            return None
        cur = cur.get(key)
    return cur


def _nonnegative_delta(current: Optional[float], previous: Optional[float], reset: bool = False) -> Optional[float]:
    if current is None or previous is None or reset:
        return None
    delta = current - previous
    return delta if delta >= 0 else None


def _rate(current: Optional[float], previous: Optional[float], elapsed: Optional[float], reset: bool = False) -> Optional[float]:
    if elapsed is None or elapsed <= 0:
        return None
    delta = _nonnegative_delta(current, previous, reset=reset)
    return delta / elapsed if delta is not None else None


def _working_set(memory_stats: Mapping[str, Any]) -> tuple[Optional[float], Optional[float]]:
    usage = _number(memory_stats.get("usage"))
    if usage is None:
        return None, None
    nested = memory_stats.get("stats") if isinstance(memory_stats.get("stats"), Mapping) else {}
    for src, keys in ((memory_stats, ("cache",)), (nested, ("cache", "inactive_file", "total_inactive_file")), (memory_stats, ("inactive_file", "total_inactive_file"))):
        for k in keys:
            cache = _number(src.get(k))
            if cache is not None:
                return usage, max(0.0, usage - max(0.0, cache))
    return usage, usage


def _sum_networks(networks: Any) -> tuple[Optional[float], Optional[float]]:
    if not isinstance(networks, Mapping):
        return None, None
    totals, found = [0.0, 0.0], [False, False]
    for net in networks.values():
        if not isinstance(net, Mapping):
            continue
        for idx, key in enumerate(("rx_bytes", "tx_bytes")):
            if (val := _number(net.get(key))) is not None:
                totals[idx] += max(0.0, val)
                found[idx] = True
    return (totals[0] if found[0] else None, totals[1] if found[1] else None)


def _sum_block_io(block_stats: Mapping[str, Any]) -> tuple[Optional[float], Optional[float]]:
    entries = block_stats.get("io_service_bytes_recursive")
    if entries is None:
        entries = block_stats.get("io_service_bytes")
    if not isinstance(entries, list):
        return None, None
    totals, found = {"read": 0.0, "write": 0.0}, {"read": False, "write": False}
    for item in entries:
        if isinstance(item, Mapping) and (op := str(item.get("op") or "").strip().lower()) in totals and (val := _number(item.get("value"))) is not None:
            totals[op] += max(0.0, val)
            found[op] = True
    return (totals["read"] if found["read"] else None, totals["write"] if found["write"] else None)


def _sanitize_stats(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _sanitize_stats(v) for k, v in value.items() if str(k).lower() not in {"env", "environment", "config"}}
    return [_sanitize_stats(item) for item in value] if isinstance(value, list) else value


def _stable_error(error: Any) -> str:
    if isinstance(error, _DockerHTTPError):
        return f"docker_http_{error.status}"
    if isinstance(error, subprocess.TimeoutExpired):
        return "command_timeout"
    lines = str(error).splitlines()
    text = lines[0] if lines else type(error).__name__
    return f"{type(error).__name__}: {text[:180 if isinstance(error, OSError) else 200]}"


class MetricsCollector:
    """Collect Docker container and host metrics into durable CSV/JSONL files."""

    def __init__(
        self, containers: dict[str, dict], output_dir: Path, interval: float = 2.0,
        socket_path: str = "/var/run/docker.sock", stop_callback: Optional[Callable[[str], None]] = None,
        min_host_available_bytes: int = 256 * 1024**2, min_host_available_percent: float = 10.0,
        max_container_memory_percent: float = 95.0, max_host_cpu_percent: float = 90.0,
        host_cpu_stop_samples: int = 5,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.interval = max(0.05, float(interval))
        self.socket_path = str(socket_path)
        self.stop_callback = stop_callback
        self.min_host_available_bytes = max(0, int(min_host_available_bytes))
        self.min_host_available_percent = float(min_host_available_percent)
        self.max_container_memory_percent = float(max_container_memory_percent)
        self.max_host_cpu_percent = float(max_host_cpu_percent)
        self.host_cpu_stop_samples = max(1, int(host_cpu_stop_samples))
        self._host_cpu_high_samples = 0
        self._lock = threading.RLock()
        self._containers: dict[str, dict[str, Any]] = {}
        self._states: dict[str, dict[str, Any]] = {}
        for cid, meta in (containers or {}).items():
            self._register_container_locked(str(cid), meta or {})
        self._phase, self._stop_event, self._running, self._start_utc = "init", threading.Event(), False, ""
        self._sample_thread = self._host_thread = self._inspect_thread = self._event_thread = None
        self._event_process: Optional[subprocess.Popen[str]] = None
        self._container_file = self._container_writer = self._raw_file = self._host_file = self._host_writer = None
        self._missing_metrics: list[str] = []
        self._stop_reasons: list[str] = []
        self._callback_reasons: set[str] = set()
        self._host_previous: Optional[dict[str, float]] = None
        self._host_summary: dict[str, Any] = {
            "samples": 0, "available_values": [], "available_percent_values": [], "swap_free_values": [],
            "disk_free_values": [], "load_1m_values": [], "load_5m_values": [], "load_15m_values": [],
            "cpu_busy_seconds": 0.0, "cpu_iowait_seconds": 0.0, "cpu_busy_percent_values": [], "errors": [],
        }

    def _normalise_metadata(self, container_id: str, metadata: Mapping[str, Any]) -> dict[str, Any]:
        mem_limit = max(0, _integer(metadata.get("memory_limit_bytes"), 0) or 0)
        init_restart = max(0, _integer(metadata.get("initial_restart_count"), 0) or 0)
        role = str(metadata.get("role") or "source")
        return {
            "name": str(metadata.get("name") or container_id),
            "service": str(metadata.get("service") or metadata.get("name") or container_id),
            "role": role if role in {"lab", "source", "generator"} else "source",
            "status": str(metadata.get("status") or "unknown"),
            "memory_limit_bytes": mem_limit, "cpu_limit_cores": _positive_float(metadata.get("cpu_limit_cores")),
            "initial_restart_count": init_restart, "initial_oom_killed": bool(_bool(metadata.get("initial_oom_killed"), False)),
        }

    def _new_state(self, metadata: Mapping[str, Any]) -> dict[str, Any]:
        init_oom = bool(metadata.get("initial_oom_killed"))
        return {
            "current_restart_count": int(metadata.get("initial_restart_count") or 0),
            "current_oom_killed": init_oom, "status": str(metadata.get("status") or "unknown"),
            "runtime_seen": False, "running_sample_count": 0, "oom_seen": init_oom,
            "oom_events": 0, "event_restart_count": 0, "last_sample_mono": None,
            "last_sample_restart_count": None, "last_cpu_total": None, "last_cpu_system": None,
            "cpu_unavailable_streak": 0, "last_net_rx": None, "last_net_tx": None,
            "last_block_read": None, "last_block_write": None, "last_throttled_periods": None,
            "last_periods": None, "last_throttled_time": None, "last_sample_phase": None,
            "phases": {}, "samples": 0, "errors": [],
        }

    def _register_container_locked(self, container_id: str, metadata: Mapping[str, Any]) -> None:
        normalised = self._normalise_metadata(container_id, metadata)
        if container_id in self._containers:
            self._containers[container_id].update(normalised)
            return
        self._containers[container_id] = normalised
        self._states[container_id] = self._new_state(normalised)

    def add_container(self, container_id: str, metadata: dict) -> None:
        with self._lock:
            self._register_container_locked(str(container_id), metadata or {})

    def set_phase(self, phase: str) -> None:
        with self._lock:
            self._phase = str(phase or "unknown")

    def _ensure_output_files_locked(self) -> None:
        if self._container_file is not None:
            return
        self.output_dir.mkdir(parents=True, exist_ok=True)
        c_path, h_path, r_path = self.output_dir / "container-stats.csv", self.output_dir / "host-stats.csv", self.output_dir / "rawstats.jsonl"
        c_exists, h_exists = c_path.exists() and c_path.stat().st_size > 0, h_path.exists() and h_path.stat().st_size > 0
        self._container_file = c_path.open("a", encoding="utf-8", newline="")
        self._container_writer = csv.DictWriter(self._container_file, fieldnames=CONTAINER_CSV_COLUMNS, extrasaction="ignore")
        if not c_exists:
            self._container_writer.writeheader()
        self._raw_file = r_path.open("a", encoding="utf-8")
        self._host_file = h_path.open("a", encoding="utf-8", newline="")
        self._host_writer = csv.DictWriter(self._host_file, fieldnames=HOST_CSV_COLUMNS, extrasaction="ignore")
        if not h_exists:
            self._host_writer.writeheader()
        self._container_file.flush()
        self._host_file.flush()

    def start(self) -> "MetricsCollector":
        with self._lock:
            if self._running:
                return self
            self._ensure_output_files_locked()
            self._stop_event.clear()
            self._start_utc, self._running = _utc_since_arg(), True
        self._start_events_reader()
        self._sample_thread = threading.Thread(target=self._sample_loop, name="capacity-container-metrics", daemon=True)
        self._host_thread = threading.Thread(target=self._host_loop, name="capacity-host-metrics", daemon=True)
        self._inspect_thread = threading.Thread(target=self._inspect_loop, name="capacity-container-inspect", daemon=True)
        for t in (self._sample_thread, self._host_thread, self._inspect_thread):
            t.start()
        return self

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._stop_event.set()
            process, self._event_process = self._event_process, None
        if process is not None:
            try:
                process.terminate()
            except Exception:
                pass
            try:
                process.wait(timeout=1.5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        deadline = time.monotonic() + 8.5
        for thread in (self._sample_thread, self._host_thread, self._inspect_thread, self._event_thread):
            if thread is None or thread is threading.current_thread():
                continue
            remaining = max(0.0, deadline - time.monotonic())
            if remaining <= 0:
                break
            thread.join(timeout=min(remaining, 2.5))
        with self._lock:
            for name in ("_container_file", "_raw_file", "_host_file"):
                handle = getattr(self, name)
                if handle is not None:
                    try:
                        handle.flush()
                        handle.close()
                    except Exception:
                        pass
                    setattr(self, name, None)
            self._container_writer = self._host_writer = None

    def _docker_get_json(self, path: str) -> Any:
        conn = _UnixHTTPConnection(self.socket_path, timeout=STATS_TIMEOUT_SECONDS)
        try:
            conn.request("GET", path, headers={"Host": "localhost", "Connection": "close"})
            resp = conn.getresponse()
            body = resp.read()
            if resp.status >= 400:
                raise _DockerHTTPError(resp.status, body.decode("utf-8", errors="replace")[:200])
            if not body:
                raise RuntimeError("empty docker response")
            return json.loads(body.decode("utf-8"))
        finally:
            conn.close()

    def _fetch_stats(self, container_id: str) -> Mapping[str, Any]:
        encoded = quote(container_id, safe="")
        errors: list[Exception] = []
        for suffix in ("?stream=false&one-shot=true", "?stream=false"):
            try:
                result = self._docker_get_json(f"/containers/{encoded}/stats{suffix}")
                if not isinstance(result, Mapping):
                    raise RuntimeError("docker stats response is not an object")
                return result
            except Exception as err:
                errors.append(err)
        raise RuntimeError(f"stats unavailable ({'; '.join(_stable_error(e) for e in errors)})") from errors[-1]

    def _cpu_online(self, stats: Mapping[str, Any]) -> float:
        online = _number(_nested(stats, "cpu_stats", "online_cpus"))
        if online is None or online <= 0:
            per_cpu = _nested(stats, "cpu_stats", "cpu_usage", "percpu_usage")
            online = float(len(per_cpu)) if isinstance(per_cpu, list) and per_cpu else float(os.cpu_count() or 1)
        return online

    def _cpu_values(self, stats: Mapping[str, Any]) -> tuple[Optional[float], Optional[float], Optional[float]]:
        cur_total = _number(_nested(stats, "cpu_stats", "cpu_usage", "total_usage"))
        prev_total = _number(_nested(stats, "precpu_stats", "cpu_usage", "total_usage"))
        cur_sys = _number(_nested(stats, "cpu_stats", "system_cpu_usage"))
        prev_sys = _number(_nested(stats, "precpu_stats", "system_cpu_usage"))
        td, sd = _nonnegative_delta(cur_total, prev_total), _nonnegative_delta(cur_sys, prev_sys)
        if td is None or sd is None or sd <= 0:
            return None, cur_total, cur_sys
        return td / sd * self._cpu_online(stats) * 100.0, cur_total, cur_sys

    def _throttle_values(self, stats: Mapping[str, Any]) -> tuple[Optional[float], Optional[float], Optional[float]]:
        t = _nested(stats, "cpu_stats", "throttling_data")
        return (_number(t.get("throttled_periods")), _number(t.get("periods")), _number(t.get("throttled_time"))) if isinstance(t, Mapping) else (None, None, None)

    def _record_raw_locked(self, container_id: str, metadata: Mapping[str, Any], stats: Mapping[str, Any]) -> None:
        self._ensure_output_files_locked()
        payload = {"timestamp_utc": _utc_now(), "phase": self._phase, "container": metadata.get("name", container_id), "container_id": container_id, "stats": _sanitize_stats(stats)}
        self._raw_file.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._raw_file.flush()

    def _csv_value(self, value: Any) -> Any:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, float):
            return round(value, 6) if math.isfinite(value) else ""
        return value if value is not None else ""

    def _record_aggregate_locked(self, state: dict[str, Any], row: Mapping[str, Any]) -> None:
        state["samples"] += 1
        if row.get("error") and (err := str(row["error"])) not in state["errors"]:
            state["errors"].append(err)
        phase_state = state["phases"].setdefault(str(row.get("phase") or "unknown"), {
            "samples": 0, "cpu_values": [], "memory_values": [], "working_set_values": [],
            "memory_percent_values": [], "cpu_throttled_periods": None, "cpu_periods": None,
            "cpu_throttled_seconds": None, "net_rx_values": [], "net_tx_values": [],
            "block_read_values": [], "block_write_values": [], "net_rx_delta_total": None,
            "net_tx_delta_total": None, "block_read_delta_total": None, "block_write_delta_total": None,
        })
        phase_state["samples"] += 1
        for rk, ak in _ROW_SERIES_MAP:
            if (val := _number(row.get(rk))) is not None:
                phase_state[ak].append(val)
        for rk, ak in _THROTTLE_DELTA_MAP:
            if (val := _number(row.get(rk))) is not None and val >= 0:
                phase_state[ak] = (phase_state[ak] or 0.0) + val
        for rk, ak, ck in _PHASE_COUNTER_MAP:
            if _number(row.get(ck)) is not None and phase_state[ak] is None:
                phase_state[ak] = 0.0
            if (delta := _number(row.get(rk))) is not None and delta >= 0:
                phase_state[ak] = (phase_state[ak] or 0.0) + delta

    def _append_container_row_locked(self, row: dict[str, Any]) -> None:
        self._ensure_output_files_locked()
        self._container_writer.writerow({k: self._csv_value(row.get(k)) for k in CONTAINER_CSV_COLUMNS})
        self._container_file.flush()

    def _record_stats_locked(self, container_id: str, stats: Mapping[str, Any], sample_mono: Optional[float] = None) -> dict[str, Any]:
        if container_id not in self._containers:
            self._register_container_locked(container_id, {})
        meta, state = self._containers[container_id], self._states[container_id]
        now_mono = sample_mono if sample_mono is not None else time.monotonic()
        cur_restart, last_restart = state.get("current_restart_count"), state.get("last_sample_restart_count")
        reset_boundary = last_restart is not None and cur_restart is not None and cur_restart != last_restart
        elapsed = (now_mono - float(state["last_sample_mono"])) if (state.get("last_sample_mono") is not None and not reset_boundary) else None
        state["running_sample_count"] = (int(state.get("running_sample_count") or 0) + 1) if state.get("status") == "running" else 0

        _, cpu_total, cpu_system = self._cpu_values(stats)
        last_ct, last_cs = _number(state.get("last_cpu_total")), _number(state.get("last_cpu_system"))
        cpu_reset = (cpu_total is not None and last_ct is not None and cpu_total < last_ct) or (cpu_system is not None and last_cs is not None and cpu_system < last_cs)
        cpu_percent = None
        if not reset_boundary and not cpu_reset and all(v is not None for v in (cpu_total, cpu_system, last_ct, last_cs)):
            ct_d, cs_d = cpu_total - last_ct, cpu_system - last_cs  # type: ignore[operator]
            if ct_d >= 0 and cs_d > 0:
                cpu_percent = ct_d / cs_d * self._cpu_online(stats) * 100.0
        cpu_limit = meta.get("cpu_limit_cores")
        memory_usage, memory_working_set = _working_set(stats.get("memory_stats") if isinstance(stats.get("memory_stats"), Mapping) else {})
        memory_limit = int(meta.get("memory_limit_bytes") or 0)
        net_rx, net_tx = _sum_networks(stats.get("networks"))
        blk_r, blk_w = _sum_block_io(stats.get("blkio_stats") if isinstance(stats.get("blkio_stats"), Mapping) else {})
        pids = _number(_nested(stats, "pids_stats", "current"))
        thr_p, periods, thr_t = self._throttle_values(stats)
        thr_p_d = _nonnegative_delta(thr_p, state.get("last_throttled_periods"), reset_boundary)
        periods_d = _nonnegative_delta(periods, state.get("last_periods"), reset_boundary)
        thr_t_d = _nonnegative_delta(thr_t, state.get("last_throttled_time"), reset_boundary)
        same_phase = state.get("last_sample_phase") == self._phase and not reset_boundary
        row = {
            "timestamp_utc": _utc_now(), "phase": self._phase, "container": meta["name"],
            "service": meta["service"], "role": meta["role"], "cpu_percent": cpu_percent,
            "cpu_limit_cores": cpu_limit,
            "cpu_limit_percent": (cpu_percent / float(cpu_limit)) if cpu_percent is not None and cpu_limit else None,
            "memory_usage_bytes": memory_usage, "memory_working_set_bytes": memory_working_set,
            "memory_limit_bytes": memory_limit,
            "memory_percent": (memory_usage / memory_limit * 100.0) if memory_usage is not None and memory_limit > 0 else None,
            "net_rx_bytes": net_rx, "net_tx_bytes": net_tx,
            "net_rx_bytes_per_second": _rate(net_rx, state.get("last_net_rx"), elapsed, reset_boundary),
            "net_tx_bytes_per_second": _rate(net_tx, state.get("last_net_tx"), elapsed, reset_boundary),
            "block_read_bytes": blk_r, "block_write_bytes": blk_w,
            "block_read_bytes_per_second": _rate(blk_r, state.get("last_block_read"), elapsed, reset_boundary),
            "block_write_bytes_per_second": _rate(blk_w, state.get("last_block_write"), elapsed, reset_boundary),
            "pids": pids, "cpu_throttled_periods_delta": thr_p_d, "cpu_periods_delta": periods_d,
            "cpu_throttled_ratio_percent": (thr_p_d / periods_d * 100.0) if thr_p_d is not None and periods_d and periods_d > 0 else None,
            "cpu_throttled_seconds_delta": (thr_t_d / 1_000_000_000.0) if thr_t_d is not None else None,
            "oom_killed": state.get("current_oom_killed"), "restart_count": cur_restart,
            "status": state.get("status") or "unknown", "error": None,
            "_net_rx_phase_delta": _nonnegative_delta(net_rx, state.get("last_net_rx"), reset=not same_phase),
            "_net_tx_phase_delta": _nonnegative_delta(net_tx, state.get("last_net_tx"), reset=not same_phase),
            "_block_read_phase_delta": _nonnegative_delta(blk_r, state.get("last_block_read"), reset=not same_phase),
            "_block_write_phase_delta": _nonnegative_delta(blk_w, state.get("last_block_write"), reset=not same_phase),
        }
        cpu_payload = stats.get("cpu_stats") if isinstance(stats.get("cpu_stats"), Mapping) else {}
        cpu_has_counters = _number(_nested(cpu_payload, "cpu_usage", "total_usage")) is not None and _number(cpu_payload.get("system_cpu_usage")) is not None
        if not cpu_has_counters:
            self._record_container_missing_locked(container_id, f"container:{container_id}:cpu")
            state["cpu_unavailable_streak"] = 0
        elif cpu_percent is None and last_ct is not None and last_cs is not None and not reset_boundary and not cpu_reset:
            state["cpu_unavailable_streak"] = int(state.get("cpu_unavailable_streak") or 0) + 1
            if state["cpu_unavailable_streak"] >= 2:
                self._record_container_missing_locked(container_id, f"container:{container_id}:cpu")
        else:
            state["cpu_unavailable_streak"] = 0
        for missing, suffix in (
            (memory_usage is None, "memory"), (net_rx is None or net_tx is None, "network"),
            (blk_r is None or blk_w is None, "block_io"), (pids is None, "pids"),
            (thr_p is None or periods is None or thr_t is None, "cpu_throttling"),
        ):
            if missing:
                self._record_container_missing_locked(container_id, f"container:{container_id}:{suffix}")
        self._record_raw_locked(container_id, meta, stats)
        self._append_container_row_locked(row)
        self._record_aggregate_locked(state, row)
        state.update(
            last_net_rx=net_rx, last_net_tx=net_tx, last_block_read=blk_r, last_block_write=blk_w,
            last_throttled_periods=thr_p, last_periods=periods, last_throttled_time=thr_t,
            last_cpu_total=(cpu_total if cpu_total is not None and cpu_system is not None else None),
            last_cpu_system=(cpu_system if cpu_total is not None and cpu_system is not None else None),
            last_sample_mono=now_mono, last_sample_restart_count=cur_restart, last_sample_phase=self._phase,
        )
        return row

    def record_stats(self, container_id: str, stats: Mapping[str, Any], sample_mono: Optional[float] = None) -> dict[str, Any]:
        with self._lock:
            cid = str(container_id)
            row = self._record_stats_locked(cid, stats, sample_mono=sample_mono)
            should_stop = self._containers[cid].get("role") == "lab" and row.get("memory_percent") is not None and row["memory_percent"] >= self.max_container_memory_percent
        if should_stop:
            self._request_stop(cid, f"container_memory_percent_threshold:{cid}")
        return row

    def _record_error_locked(self, container_id: str, error: Any) -> dict[str, Any]:
        if container_id not in self._containers:
            self._register_container_locked(container_id, {})
        meta, state = self._containers[container_id], self._states[container_id]
        if meta.get("role") == "generator" or state.get("status") != "running":
            return {}
        row = {
            "timestamp_utc": _utc_now(), "phase": self._phase, "container": meta["name"],
            "service": meta["service"], "role": meta["role"],
            "oom_killed": state.get("current_oom_killed"),
            "restart_count": state.get("current_restart_count"),
            "status": str(state.get("status") or "unknown"), "error": _stable_error(error),
        }
        self._append_container_row_locked(row)
        self._record_aggregate_locked(state, row)
        self._record_missing_locked(f"docker_stats:{container_id}")
        return row

    def _sample_container(self, container_id: str) -> None:
        try:
            stats = self._fetch_stats(container_id)
        except Exception as error:
            with self._lock:
                if container_id in self._containers:
                    self._record_error_locked(container_id, error)
            return
        with self._lock:
            if container_id not in self._containers:
                return
            row = self._record_stats_locked(container_id, stats)
            mem_pct = row.get("memory_percent")
            should_stop = self._containers[container_id].get("role") == "lab" and mem_pct is not None and mem_pct >= self.max_container_memory_percent
        if should_stop:
            self._request_stop(container_id, f"container_memory_percent_threshold:{container_id}")

    def _sample_all_once(self) -> None:
        with self._lock:
            cids = list(self._containers)
        if not cids:
            return
        workers = [threading.Thread(target=self._sample_container, args=(cid,), daemon=True) for cid in cids]
        for w in workers:
            w.start()
        deadline = time.monotonic() + max(0.5, min(STATS_TIMEOUT_SECONDS * 2.5, self.interval + STATS_TIMEOUT_SECONDS))
        for w in workers:
            w.join(timeout=max(0.0, deadline - time.monotonic()))

    def _sample_loop(self) -> None:
        while not self._stop_event.is_set():
            self._sample_all_once()
            self._stop_event.wait(self.interval)

    def _record_missing_locked(self, metric: str) -> None:
        if metric not in self._missing_metrics:
            self._missing_metrics.append(metric)

    def _record_container_missing_locked(self, container_id: str, metric: str) -> None:
        state = self._states.get(container_id)
        if self._containers.get(container_id, {}).get("role") == "generator" or not state or state.get("status") != "running" or int(state.get("running_sample_count") or 0) < 2:
            return
        self._record_missing_locked(metric)

    def _record_missing(self, metric: str) -> None:
        with self._lock:
            self._record_missing_locked(metric)

    def _record_host_error_locked(self, error: Any) -> None:
        text = _stable_error(error)
        if text not in self._host_summary["errors"]:
            self._host_summary["errors"].append(text)

    def _request_stop(self, identifier: str, reason: str) -> None:
        with self._lock:
            if reason in self._callback_reasons:
                return
            self._callback_reasons.add(reason)
            if reason not in self._stop_reasons:
                self._stop_reasons.append(reason)
            callback = self.stop_callback
        if callback is None:
            return
        try:
            callback(reason)
        except Exception as error:
            with self._lock:
                self._record_host_error_locked(f"stop_callback:{_stable_error(error)}")

    def _match_container_id(self, event_id: str, candidates: Any) -> Optional[str]:
        return next((c for c in candidates if c == event_id or event_id.startswith(c) or c.startswith(event_id)), None)

    def _inspect_once(self) -> None:
        with self._lock:
            cids = list(self._containers)
        if not cids:
            return
        try:
            result = subprocess.run(["docker", "inspect", *cids], capture_output=True, text=True, timeout=5, check=False)
        except Exception as error:
            self._record_missing("docker_inspect")
            with self._lock:
                self._record_host_error_locked(error)
            return
        if result.returncode != 0 or not result.stdout.strip():
            self._record_missing("docker_inspect")
            return
        try:
            payload = json.loads(result.stdout)
        except (TypeError, ValueError):
            self._record_missing("docker_inspect")
            return
        payload = [payload] if isinstance(payload, Mapping) else payload
        if not isinstance(payload, list):
            self._record_missing("docker_inspect")
            return
        callbacks: list[tuple[str, str]] = []
        with self._lock:
            for item in payload:
                if not isinstance(item, Mapping):
                    continue
                target_id = self._match_container_id(str(item.get("Id") or item.get("ID") or ""), cids)
                if target_id is None:
                    continue
                sp = item.get("State") if isinstance(item.get("State"), Mapping) else {}
                restart_count, oom_killed, status = _integer(item.get("RestartCount"), None), _bool(sp.get("OOMKilled"), None), str(sp.get("Status") or "unknown")
                state = self._states[target_id]
                prev_status = str(state.get("status") or "unknown")
                if restart_count is not None and restart_count >= 0:
                    state["current_restart_count"] = restart_count
                state["status"], state["runtime_seen"] = status, True
                if status != "running" or prev_status != "running":
                    state["running_sample_count"] = 0
                if status in {"exited", "dead"} and prev_status not in {"exited", "dead"} and self._containers[target_id].get("role") == "lab":
                    callbacks.append((target_id, f"container_unexpected_exit:{target_id}"))
                if oom_killed is not None:
                    old_oom = bool(state.get("oom_seen"))
                    state["current_oom_killed"] = state["oom_seen"] = oom_killed
                    if oom_killed and not old_oom:
                        state["oom_events"] += 1
                        callbacks.append((target_id, f"container_oom:{target_id}"))
        for identifier, reason in callbacks:
            self._request_stop(identifier, reason)

    def _inspect_loop(self) -> None:
        while not self._stop_event.is_set():
            self._inspect_once()
            self._stop_event.wait(INSPECT_INTERVAL_SECONDS)

    def _start_events_reader(self) -> None:
        try:
            self._event_process = subprocess.Popen(
                ["docker", "events", "--since", self._start_utc, "--format", "{{json .}}", "--filter", "type=container"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
            )
        except Exception as error:
            self._record_missing("docker_events")
            with self._lock:
                self._record_host_error_locked(error)
            return
        self._event_thread = threading.Thread(target=self._event_loop, name="capacity-docker-events", daemon=True)
        self._event_thread.start()

    def _event_loop(self) -> None:
        process = self._event_process
        if process is None or process.stdout is None:
            return
        try:
            for line in process.stdout:
                if self._stop_event.is_set():
                    break
                self.process_event_line(line)
        except Exception as error:
            if not self._stop_event.is_set():
                with self._lock:
                    self._record_host_error_locked(error)
        finally:
            try:
                process.stdout.close()
            except Exception:
                pass

    def process_event_line(self, line: str | bytes) -> bool:
        try:
            event = json.loads(line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line))
        except (TypeError, ValueError):
            return False
        if not isinstance(event, Mapping):
            return False
        action = str(event.get("Action") or event.get("action") or event.get("status") or "").lower()
        actor = event.get("Actor") if isinstance(event.get("Actor"), Mapping) else {}
        event_id = str(event.get("id") or event.get("ID") or actor.get("ID") or "")
        if not event_id or action not in {"oom", "restart", "start", "die", "stop"}:
            return False
        with self._lock:
            target_id = self._match_container_id(event_id, self._containers)
            if target_id is None:
                return False
            state = self._states[target_id]
            state.setdefault("event_actions", []).append({"action": action, "id": event_id, "time": event.get("time") or event.get("Time")})
            if action == "restart":
                state["event_restart_count"] += 1
            if action == "oom":
                state["oom_events"] += 1
                state["current_oom_killed"] = state["oom_seen"] = True
            role = self._containers[target_id].get("role") if action in {"oom", "die"} else None
        if action == "oom":
            self._request_stop(target_id, f"container_oom:{target_id}")
        elif action == "die" and role == "lab":
            self._request_stop(target_id, f"container_unexpected_exit:{target_id}")
        return True

    def _read_meminfo(self) -> dict[str, int]:
        values: dict[str, int] = {}
        for line in (PROC_ROOT / "meminfo").read_text(encoding="utf-8").splitlines():
            if ":" not in line:
                continue
            key, raw = line.split(":", 1)
            pieces = raw.strip().split()
            if pieces and (num := _integer(pieces[0])) is not None:
                values[key.strip()] = num * (1024 if len(pieces) > 1 and pieces[1].lower() == "kb" else 1)
        return values

    def _read_proc_cpu(self) -> dict[str, float]:
        line = next((item for item in (PROC_ROOT / "stat").read_text(encoding="utf-8").splitlines() if item.startswith("cpu ")), "")
        fields = line.split()
        ticks = [v for item in fields[1:] if (v := _number(item)) is not None] if len(fields) >= 6 else []
        if len(ticks) < 5:
            raise RuntimeError("cpu stat unavailable")
        hz = _number(os.sysconf("SC_CLK_TCK")) if hasattr(os, "sysconf") else None
        hz = hz if hz and hz > 0 else 100.0
        return {"busy_seconds": (sum(ticks[:3]) + sum(ticks[5:])) / hz, "iowait_seconds": ticks[4] / hz, "total_seconds": sum(ticks) / hz}

    def _read_proc_load(self) -> tuple[float, float, float]:
        fields = (PROC_ROOT / "loadavg").read_text(encoding="utf-8").split()
        if len(fields) < 3 or any((v := _number(x)) is None for x in fields[:3]):
            raise RuntimeError("loadavg unavailable")
        return tuple(float(_number(x)) for x in fields[:3])  # type: ignore[return-value]

    def _sample_host_once(self) -> None:
        errors: list[str] = []
        available = total = swap_total = swap_free = busy_s = iowait_s = total_cpu_s = disk_free = disk_total = None
        loads: tuple[float, float, float] | None = None

        def _guard(metric: str, err_msg: str, fn: Callable[[], None]) -> None:
            try:
                fn()
            except Exception:
                self._record_missing(metric)
                errors.append(err_msg)

        def _load_mem() -> None:
            nonlocal available, total, swap_total, swap_free
            mem = self._read_meminfo()
            available, total, swap_total, swap_free = mem.get("MemAvailable"), mem.get("MemTotal"), mem.get("SwapTotal"), mem.get("SwapFree")
            if available is None or total is None:
                raise RuntimeError("missing meminfo fields")

        def _load_cpu() -> None:
            nonlocal busy_s, iowait_s, total_cpu_s
            cpu = self._read_proc_cpu()
            busy_s, iowait_s, total_cpu_s = cpu["busy_seconds"], cpu["iowait_seconds"], cpu["total_seconds"]

        def _load_load() -> None:
            nonlocal loads
            loads = self._read_proc_load()

        def _load_disk() -> None:
            nonlocal disk_free, disk_total
            usage = shutil.disk_usage(self.output_dir)
            disk_free, disk_total = int(usage.free), int(usage.total)

        _guard("host_meminfo", "host_meminfo_unavailable", _load_mem)
        _guard("host_proc_stat", "host_proc_stat_unavailable", _load_cpu)
        _guard("host_loadavg", "host_loadavg_unavailable", _load_load)
        _guard("host_disk", "host_disk_unavailable", _load_disk)

        avail_pct = available / total * 100.0 if available is not None and total else None
        prev = self._host_previous
        busy_d = _nonnegative_delta(busy_s, prev.get("busy_seconds") if prev else None)
        iowait_d = _nonnegative_delta(iowait_s, prev.get("iowait_seconds") if prev else None)
        tot_cpu_d = _nonnegative_delta(total_cpu_s, prev.get("total_cpu_seconds") if prev else None)
        cpu_busy_pct = min(100.0, max(0.0, busy_d / tot_cpu_d * 100.0)) if busy_d is not None and tot_cpu_d and tot_cpu_d > 0 else None
        with self._lock:
            self._ensure_output_files_locked()
            row = {
                "timestamp_utc": _utc_now(), "phase": self._phase, "available_bytes": available,
                "total_bytes": total, "available_percent": avail_pct, "swap_total_bytes": swap_total,
                "swap_free_bytes": swap_free, "cpu_busy_seconds": busy_s, "cpu_iowait_seconds": iowait_s,
                "cpu_busy_delta_seconds": busy_d, "cpu_iowait_delta_seconds": iowait_d,
                "cpu_busy_percent": cpu_busy_pct, "load_1m": loads[0] if loads else None,
                "load_5m": loads[1] if loads else None, "load_15m": loads[2] if loads else None,
                "disk_free_bytes": disk_free, "disk_total_bytes": disk_total,
                "status": "ok" if not errors else ("unavailable" if all(v is None for v in (available, total, busy_s, loads, disk_free)) else "partial"),
                "error": ";".join(errors) if errors else None,
            }
            self._host_writer.writerow({k: self._csv_value(row.get(k)) for k in HOST_CSV_COLUMNS})
            self._host_file.flush()
            summary = self._host_summary
            summary["samples"] += 1
            for val, key in (
                (available, "available_values"), (avail_pct, "available_percent_values"),
                (swap_free, "swap_free_values"), (disk_free, "disk_free_values"),
                (loads[0] if loads else None, "load_1m_values"), (loads[1] if loads else None, "load_5m_values"),
                (loads[2] if loads else None, "load_15m_values"), (cpu_busy_pct, "cpu_busy_percent_values"),
            ):
                if val is not None:
                    summary[key].append(val)
            summary["cpu_busy_seconds"] += busy_d or 0.0
            summary["cpu_iowait_seconds"] += iowait_d or 0.0
            for err in errors:
                self._record_host_error_locked(err)
            self._host_previous = {"busy_seconds": busy_s, "iowait_seconds": iowait_s, "total_cpu_seconds": total_cpu_s} if all(v is not None for v in (busy_s, iowait_s, total_cpu_s)) else None
            self._host_cpu_high_samples = (self._host_cpu_high_samples + 1) if (cpu_busy_pct is not None and cpu_busy_pct >= self.max_host_cpu_percent) else 0
            stop_for_cpu = self._host_cpu_high_samples >= self.host_cpu_stop_samples
        if stop_for_cpu:
            self._request_stop("__host__", "host_cpu_above_threshold")
        if (available is not None and available < self.min_host_available_bytes) or (avail_pct is not None and avail_pct < self.min_host_available_percent):
            with self._lock:
                lab_ids = [cid for cid, m in self._containers.items() if m.get("role") == "lab"]
            for cid in (lab_ids or ["__host__"]):
                self._request_stop(cid, "host_available_below_threshold")

    def sample_host_once(self) -> None:
        self._sample_host_once()

    def _host_loop(self) -> None:
        while not self._stop_event.is_set():
            self._sample_host_once()
            self._stop_event.wait(self.interval)

    @staticmethod
    def _percentile(values: list[float], fraction: float) -> Optional[float]:
        if not values:
            return None
        ordered = sorted(values)
        return ordered[max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))]

    @staticmethod
    def _max_or_none(values: list[float]) -> Optional[float]:
        return max(values) if values else None

    @staticmethod
    def _min_or_none(values: list[float]) -> Optional[float]:
        return min(values) if values else None

    def _public_phase_summary(self, ps: Mapping[str, Any]) -> dict[str, Any]:
        periods, throttled = float(ps.get("cpu_periods") or 0.0), float(ps.get("cpu_throttled_periods") or 0.0)
        cpu_vals = list(ps.get("cpu_values") or [])
        return {
            "samples": int(ps.get("samples") or 0),
            "cpu_max_percent": self._max_or_none(cpu_vals), "cpu_p95_percent": self._percentile(cpu_vals, 0.95),
            "memory_max_bytes": self._max_or_none(list(ps.get("memory_values") or [])),
            "memory_working_set_max_bytes": self._max_or_none(list(ps.get("working_set_values") or [])),
            "memory_max_percent": self._max_or_none(list(ps.get("memory_percent_values") or [])),
            "cpu_throttled_periods": throttled if ps.get("cpu_throttled_periods") is not None else None,
            "cpu_periods": periods if ps.get("cpu_periods") is not None else None,
            "cpu_throttled_ratio_percent": (throttled / periods * 100.0) if periods > 0 else None,
            "cpu_throttled_seconds": float(ps.get("cpu_throttled_seconds") or 0.0) if ps.get("cpu_throttled_seconds") is not None else None,
            "net_rx_total_bytes": ps.get("net_rx_delta_total"), "net_tx_total_bytes": ps.get("net_tx_delta_total"),
            "block_read_total_bytes": ps.get("block_read_delta_total"), "block_write_total_bytes": ps.get("block_write_delta_total"),
        }

    def summary(self) -> dict[str, Any]:
        with self._lock:
            for handle in (self._container_file, self._raw_file, self._host_file):
                if handle is not None:
                    try:
                        handle.flush()
                    except Exception:
                        pass
            grouped: dict[str, dict[str, Any]] = {}
            for cid, meta in self._containers.items():
                state = self._states[cid]
                item = grouped.setdefault(str(meta.get("name") or cid), {
                    "service": meta.get("service"), "role": meta.get("role"),
                    "samples": 0, "phases": {}, "oom_events": 0, "restart_delta": 0, "errors": [],
                })
                item["samples"] += int(state.get("samples") or 0)
                item["oom_events"] += int(state.get("oom_events") or 0)
                item["restart_delta"] += max(max(0, int(state.get("current_restart_count") or 0) - int(meta.get("initial_restart_count") or 0)), int(state.get("event_restart_count") or 0))
                for err in state.get("errors", []):
                    if err not in item["errors"]:
                        item["errors"].append(err)
                for phase, ps in state.get("phases", {}).items():
                    public = self._public_phase_summary(ps)
                    if phase not in item["phases"]:
                        item["phases"][phase] = public
                        continue
                    ex = item["phases"][phase]
                    ex["samples"] += public["samples"]
                    for k in ("cpu_max_percent", "cpu_p95_percent", "memory_max_bytes", "memory_working_set_max_bytes", "memory_max_percent"):
                        vals = [v for v in (ex.get(k), public.get(k)) if v is not None]
                        ex[k] = max(vals) if vals else None
                    for k in ("net_rx_total_bytes", "net_tx_total_bytes", "block_read_total_bytes", "block_write_total_bytes", "cpu_throttled_periods", "cpu_periods", "cpu_throttled_seconds"):
                        vals = [v for v in (ex.get(k), public.get(k)) if v is not None]
                        ex[k] = sum(vals) if vals else None
                    ex["cpu_throttled_ratio_percent"] = (ex["cpu_throttled_periods"] / ex["cpu_periods"] * 100.0) if ex.get("cpu_periods") else None
            hs = self._host_summary
            host_summary = {
                "samples": hs["samples"],
                "minimum_available_bytes": self._min_or_none(hs["available_values"]),
                "minimum_available_percent": self._min_or_none(hs["available_percent_values"]),
                "minimum_swap_free_bytes": self._min_or_none(hs["swap_free_values"]),
                "minimum_disk_free_bytes": self._min_or_none(hs["disk_free_values"]),
                "maximum_load_1m": self._max_or_none(hs["load_1m_values"]),
                "maximum_load_5m": self._max_or_none(hs["load_5m_values"]),
                "maximum_load_15m": self._max_or_none(hs["load_15m_values"]),
                "maximum_cpu_busy_percent": self._max_or_none(hs["cpu_busy_percent_values"]),
                "cpu_busy_seconds": hs["cpu_busy_seconds"], "cpu_iowait_seconds": hs["cpu_iowait_seconds"],
                "errors": list(hs["errors"]),
            }
            critical_missing = [
                m for m in self._missing_metrics
                if m in {"host_meminfo", "host_proc_stat", "docker_inspect"}
                or ((parts := m.split(":")) and (
                    (len(parts) == 3 and parts[0] == "container" and parts[2] in {"cpu", "memory"} and self._containers.get(parts[1], {}).get("role") in {"source", "lab"})
                    or (len(parts) == 2 and parts[0] == "docker_stats" and self._containers.get(parts[1], {}).get("role") in {"source", "lab"})
                ))
            ]
            return {
                "containers": grouped, "host": host_summary,
                "missing_metrics": list(self._missing_metrics),
                "critical_missing_metrics": critical_missing,
                "optional_missing_metrics": [item for item in self._missing_metrics if item not in critical_missing],
                "stop_reasons": list(self._stop_reasons),
            }


__all__ = ["MetricsCollector", "CONTAINER_CSV_COLUMNS", "HOST_CSV_COLUMNS", "PROC_ROOT"]
