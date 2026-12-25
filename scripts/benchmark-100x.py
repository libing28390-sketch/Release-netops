#!/usr/bin/env python3
"""Reproducible 5-dimension performance & hardware resource benchmark harness for Nexora.

Measures on an isolated disposable PostgreSQL database (`nexora_pytest_bench_*`):
  - D1: Heavy API & service query latency (P50/P95/max ms + SQL statement counts + CPU/RAM/GC)
  - D2: Bulk write & compute throughput (+ CPU/RAM/GC)
  - D3: Frontend build time, dist bundle size, and Node/Vite peak RSS & CPU (`--with-frontend`)
  - D4: Backend app cold import latency & isolated test DB initialization time (+ CPU/RAM/GC)
  - D5: Hardware resource summary (RSS checkpoints, tracemalloc peak, CPU, GC, PG pool)

Safety invariants: never mutates configured dev/prod DB; always drops `nexora_pytest_bench_*`
in `finally` and verifies zero leaked benchmark DBs.

Usage:
  .venv/Scripts/python.exe scripts/benchmark-100x.py [--scale 1.0] [--samples 7] [--with-frontend] [--output <file.json>]
"""
from __future__ import annotations

import argparse
import gc
import ipaddress
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Callable
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import psutil

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCH_DB_PURPOSE = "bench"
BENCH_DB_PREFIX = "nexora_pytest_bench_"
_THIS_PROCESS = psutil.Process()


def _resolve_main_repo_root(repo_root: Path) -> Path | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=str(repo_root), capture_output=True, text=True, check=True, timeout=5)
        common_dir = Path(out.stdout.strip())
        common_dir = (common_dir if common_dir.is_absolute() else repo_root / common_dir).resolve()
        return common_dir.parent if common_dir.name == ".git" else None
    except Exception:
        return None


def _ensure_env(repo_root: Path) -> None:
    os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "bench-only-credential-placeholder")
    os.environ.setdefault("ENVIRONMENT", "test")
    os.environ.setdefault("AI_RETRIEVAL_ENGINE", "v1")
    if os.environ.get("DATABASE_URL", "").strip():
        return
    candidates = [repo_root / ".env", repo_root / ".env.local"]
    main_root = _resolve_main_repo_root(repo_root)
    if main_root and main_root != repo_root:
        candidates.extend([main_root / ".env", main_root / ".env.local"])
    try:
        from dotenv import load_dotenv
        for env_file in candidates:
            if env_file.is_file():
                load_dotenv(env_file, override=False)
                if os.environ.get("DATABASE_URL", "").strip():
                    return
    except ImportError:
        pass
    if not os.environ.get("DATABASE_URL", "").strip():
        raise RuntimeError("DATABASE_URL is not configured. Export DATABASE_URL or provide a local .env file.")


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return float(ordered[max(0, min(len(ordered) - 1, math.ceil(p * len(ordered)) - 1))])


def _normalize_sql_key(sql_text: str) -> str:
    return " ".join(str(sql_text).split())[:220]


class _SQLProfiler:
    """Process-wide active SQL profiler for serial benchmark measurement windows."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[str, Any] | None = None
        self._installed = False
        self._orig_execute: Any = None
        self._orig_executemany: Any = None

    def _run_profiled(self, orig: Any, cursor_self: Any, sql: Any, arg: Any) -> Any:
        active = self._active
        if active is None:
            return orig(cursor_self, sql, arg)
        t0 = time.perf_counter()
        try:
            return orig(cursor_self, sql, arg)
        finally:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            key = _normalize_sql_key(sql)
            with self._lock:
                if self._active is active:
                    active["statements"] += 1
                    active["sql_ms"] += dt_ms
                    entry = active["queries"].setdefault(key, {"sql": key, "count": 0, "execute_ms": 0.0})
                    entry["count"] += 1
                    entry["execute_ms"] += dt_ms

    def install(self, cursor_cls: Any) -> None:
        if self._installed:
            return
        self._orig_execute, self._orig_executemany = cursor_cls.execute, cursor_cls.executemany
        cursor_cls.execute = lambda cursor_self, sql, params=None: self._run_profiled(self._orig_execute, cursor_self, sql, params)
        cursor_cls.executemany = lambda cursor_self, sql, params_list: self._run_profiled(self._orig_executemany, cursor_self, sql, params_list)
        self._installed = True

    def uninstall(self, cursor_cls: Any) -> None:
        if not self._installed:
            return
        cursor_cls.execute, cursor_cls.executemany = self._orig_execute, self._orig_executemany
        self._active, self._installed = None, False

    def start_window(self) -> dict[str, Any]:
        window = {"statements": 0, "sql_ms": 0.0, "queries": {}}
        with self._lock:
            self._active = window
        return window

    def stop_window(self) -> dict[str, Any]:
        with self._lock:
            window, self._active = self._active, None
        return window or {"statements": 0, "sql_ms": 0.0, "queries": {}}


def _admin_url(source_url: str) -> str:
    return urlunparse(urlparse(source_url)._replace(path="/postgres", params="", query="", fragment=""))


def _assert_zero_bench_databases(source_url: str) -> None:
    import psycopg2
    admin = psycopg2.connect(_admin_url(source_url))
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT datname FROM pg_database WHERE datname LIKE %s ORDER BY datname", (f"{BENCH_DB_PREFIX}%",))
            leaked = [row[0] for row in cur.fetchall()]
    finally:
        admin.close()
    if leaked:
        raise RuntimeError(f"Leaked benchmark PostgreSQL databases detected: {leaked}")


def _rss_mb() -> float:
    return round(_THIS_PROCESS.memory_info().rss / 1_048_576.0, 2)


def _gc_counts() -> list[int]:
    return [int(stat.get("collections", 0)) for stat in gc.get_stats()]


def _gc_delta(before: list[int], after: list[int]) -> dict[str, Any]:
    gens = [max(0, a - b) for b, a in zip(before, after)]
    return {"gen0": gens[0] if gens else 0, "gen1": gens[1] if len(gens) > 1 else 0, "gen2": gens[2] if len(gens) > 2 else 0, "total": sum(gens)}


class _PeakRssSampler:
    """Lightweight 50ms background sampler for process RSS peak."""

    def __init__(self, interval_s: float = 0.05) -> None:
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._peak_bytes = 0
        self._thread: threading.Thread | None = None

    def _sample(self) -> None:
        try:
            rss = _THIS_PROCESS.memory_info().rss
            if rss > self._peak_bytes:
                self._peak_bytes = rss
        except Exception:
            pass

    def __enter__(self) -> "_PeakRssSampler":
        self._peak_bytes = _THIS_PROCESS.memory_info().rss
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self._interval_s):
            self._sample()

    def __exit__(self, *_args: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._sample()

    @property
    def peak_mb(self) -> float:
        return round(self._peak_bytes / 1_048_576.0, 2)


def _probe_tracemalloc(fn: Callable[[], Any]) -> dict[str, float]:
    """Run one dedicated pass under tracemalloc without polluting clean timing runs."""
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        current_b, peak_b = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {"tracemalloc_current_mb": round(current_b / 1_048_576.0, 3), "tracemalloc_peak_mb": round(peak_b / 1_048_576.0, 3)}


def _capture_db_pool_snapshot(db_core: Any, source_url: str, bench_db_name: str) -> dict[str, Any]:
    """Capture in-process PG pool state and server-side pg_stat_activity counts for bench DB."""
    import psycopg2
    pool = getattr(db_core, "_pg_pool", None)
    pool_info: dict[str, Any] = {
        "initialized": pool is not None,
        "minconn": getattr(pool, "minconn", 0) if pool is not None else 0,
        "maxconn": getattr(pool, "maxconn", 0) if pool is not None else 0,
        "used_conns": len(getattr(pool, "_used", {})) if pool is not None else 0,
        "idle_conns": len(getattr(pool, "_pool", [])) if pool is not None else 0,
        "overflow_active": int(getattr(db_core, "_pg_overflow_active", 0)),
    }
    pg_states: dict[str, int] = {}
    admin = psycopg2.connect(_admin_url(source_url))
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT COALESCE(state, 'unknown'), COUNT(*) FROM pg_stat_activity WHERE datname = %s GROUP BY COALESCE(state, 'unknown')", (bench_db_name,))
            for state, cnt in cur.fetchall():
                pg_states[str(state)] = int(cnt)
    finally:
        admin.close()
    return {"pool": pool_info, "pg_stat_activity": {"total": sum(pg_states.values()), "active": pg_states.get("active", 0), "idle": pg_states.get("idle", 0), "by_state": pg_states}}


def _measure_backend_cold_import(repo_root: Path, repeats: int = 2) -> dict[str, Any]:
    """Measure cold `import main` wall latency, CPU time, RSS, GC, and tracemalloc peak."""
    backend_repr = repr(str(repo_root / "backend"))
    clean_script = (
        f"import gc, json, sys, time, psutil; sys.path.insert(0, {backend_repr}); p = psutil.Process(); "
        "rss0 = p.memory_info().rss / 1048576.0; gc0 = [s['collections'] for s in gc.get_stats()]; "
        "t0 = time.perf_counter(); c0 = time.process_time(); import main; "
        "dt = (time.perf_counter() - t0) * 1000.0; cpu = (time.process_time() - c0) * 1000.0; "
        "rss1 = p.memory_info().rss / 1048576.0; gc1 = [s['collections'] for s in gc.get_stats()]; "
        "print(json.dumps({'wall_ms': round(dt, 2), 'cpu_ms': round(cpu, 2), 'rss_before_mb': round(rss0, 2), "
        "'rss_after_mb': round(rss1, 2), 'rss_delta_mb': round(rss1 - rss0, 2), 'gc_delta': [max(0, a - b) for b, a in zip(gc0, gc1)]}))"
    )
    tm_script = (
        f"import json, sys, tracemalloc; sys.path.insert(0, {backend_repr}); tracemalloc.start(); import main; "
        "cur, peak = tracemalloc.get_traced_memory(); tracemalloc.stop(); "
        "print(json.dumps({'tracemalloc_current_mb': round(cur / 1048576.0, 3), 'tracemalloc_peak_mb': round(peak / 1048576.0, 3)}))"
    )
    env = {**os.environ}
    env.setdefault("CREDENTIAL_ENCRYPTION_KEY", "bench-only-credential-placeholder")
    env.setdefault("ENVIRONMENT", "test")

    def _run_py(script: str, timeout: int, label: str) -> dict[str, Any]:
        proc = subprocess.run([sys.executable, "-c", script], cwd=str(repo_root), env=env, capture_output=True, text=True, check=False, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"Backend cold import {label}failed (rc={proc.returncode}): {proc.stderr.strip()}")
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if not lines:
            raise RuntimeError(f"Backend cold import {label}produced no timing output")
        return json.loads(lines[-1])

    runs = [_run_py(clean_script, 120, "") for _ in range(max(1, repeats))]
    tm_info = _run_py(tm_script, 180, "tracemalloc probe ")
    wall_runs = [r["wall_ms"] for r in runs]
    last_gc = runs[-1]["gc_delta"]
    return {
        "runs_ms": wall_runs, "median_ms": round(median(wall_runs), 2),
        "min_ms": round(min(wall_runs), 2), "max_ms": round(max(wall_runs), 2),
        "cpu_ms": round(median([r["cpu_ms"] for r in runs]), 2),
        "rss_after_mb": round(median([r["rss_after_mb"] for r in runs]), 2),
        "rss_delta_mb": round(median([r["rss_delta_mb"] for r in runs]), 2),
        "tracemalloc_current_mb": tm_info["tracemalloc_current_mb"],
        "tracemalloc_peak_mb": tm_info["tracemalloc_peak_mb"],
        "gc_collections": {"gen0": last_gc[0], "gen1": last_gc[1], "gen2": last_gc[2], "total": sum(last_gc)},
    }


def _seed_synthetic_dataset(scale: float) -> dict[str, Any]:
    """Seed deterministic multi-domain synthetic enterprise dataset on active isolated DB."""
    import psycopg2.extras
    from database import get_db_connection
    from services.ipam_address_space_service import create_address_space
    from services.ipam_service import create_subnet
    from services.topology_graph_service import build_graph, persist_graph

    rng = random.Random(20261206)
    now_dt = datetime.now(timezone.utc).replace(microsecond=0)
    now_iso, now_ts = now_dt.isoformat(), time.time()
    n_sites, n_racks = 10, max(10, int(round(60 * scale)))
    n_devices = max(40, int(round(300 * scale)))
    n_net_devices = int(n_devices * 0.8)
    intfs_per_device, telemetry_per_intf = 12, 3
    n_child_prefixes = max(40, int(round(250 * scale)))
    n_formal_ips, n_endpoints = max(1000, int(round(10_000 * scale))), max(500, int(round(5_000 * scale)))
    n_links, n_alerts = max(80, int(round(600 * scale))), max(100, int(round(1_500 * scale)))
    t_seed_start = time.perf_counter()

    admin_user_id, admin_token = "bench-admin-user-0001", f"bench-session-{uuid4().hex}"
    ev = psycopg2.extras.execute_values
    with get_db_connection() as conn:
        raw_conn = conn._raw
        with raw_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (id, username, password, role, status, created_at, tenant_id, group_name, change_groups_json, notification_channels, preferred_language, fixed_pin, mfa_enabled, mfa_secret) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (admin_user_id, "bench_admin", "not-a-real-hash", "Administrator", "active", now_iso, "tenant-default", "netops", "[]", "{}", "en", "", 0, ""),
            )
            cur.execute("INSERT INTO sessions (token, user_id, username, role, created_at) VALUES (%s, %s, %s, %s, %s)", (admin_token, admin_user_id, "bench_admin", "Administrator", now_ts))

            site_ids = [f"bench-site-{idx:02d}" for idx in range(n_sites)]
            site_rows = [(sid, f"DC-{idx:02d}", f"Bench Datacenter {idx:02d}", "CN", "Shanghai" if idx % 2 == 0 else "Beijing", "Shanghai" if idx % 2 == 0 else "Beijing", "active", "tenant-default", now_iso, now_iso) for idx, sid in enumerate(site_ids)]
            ev(cur, "INSERT INTO sites (id, site_code, site_name, country, state_province, city, status, tenant_id, created_at, updated_at) VALUES %s ON CONFLICT (id) DO NOTHING", site_rows)

            dt_specs = [
                ("bench-dt-core", "Huawei", "CE12808", 4, "switch", 1200),
                ("bench-dt-agg", "Huawei", "CE6881-48S6CQ", 1, "switch", 350),
                ("bench-dt-acc", "Cisco", "Catalyst 9300-48P", 1, "switch", 250),
                ("bench-dt-rtr", "Cisco", "ASR 1001-X", 1, "router", 300),
                ("bench-dt-fw", "Huawei", "USG6555E", 1, "firewall", 280),
                ("bench-dt-srv", "Dell", "PowerEdge R750", 2, "server", 650),
            ]
            ev(cur, "INSERT INTO device_types (id, vendor, model, u_height, device_role, is_full_depth, power_watts, description, created_at, updated_at) VALUES %s ON CONFLICT (id) DO NOTHING",
               [(dt_id, vendor, model, uh, role, 1, watts, f"Bench {model}", now_iso, now_iso) for dt_id, vendor, model, uh, role, watts in dt_specs])

            rack_ids = [f"bench-rack-{idx:04d}" for idx in range(n_racks)]
            rack_site_map = {rid: site_ids[idx % n_sites] for idx, rid in enumerate(rack_ids)}
            rack_rows = [
                (rid, rack_site_map[rid], f"RACK-{idx:04d}", f"Rack-{idx:04d}", f"Rack-{idx:04d}", f"DC-{idx % n_sites:02d}",
                 f"F{(idx % 3) + 1}", f"Room-{(idx % 4) + 1}", f"Row-{(idx % 5) + 1}", f"Room-{(idx % 4) + 1}", f"Row-{(idx % 5) + 1}",
                 42, 0, 42, 8000, 8000, 2400, 30.0, 1000, 350, "active", 1)
                for idx, rid in enumerate(rack_ids)
            ]
            ev(cur, "INSERT INTO racks (id, site_id, rack_code, rack_name, name, datacenter, floor, room, row, room_name, row_name, total_u, used_u, available_u, power_capacity_w, power_capacity_watts, current_power_w, power_utilization, max_weight_kg, current_weight_kg, status, layout_revision) VALUES %s ON CONFLICT (id) DO NOTHING", rack_rows)

            platforms_net = [
                ("huawei_vrpv8", "Huawei", "CE6881-48S6CQ", "bench-dt-agg", "aggregation_switch"),
                ("cisco_xe", "Cisco", "Catalyst 9300-48P", "bench-dt-acc", "access_switch"),
                ("cisco_nxos", "Cisco", "ASR 1001-X", "bench-dt-rtr", "router"),
                ("huawei_vrp", "Huawei", "CE12808", "bench-dt-core", "core_switch"),
                ("huawei_vrp", "Huawei", "USG6555E", "bench-dt-fw", "firewall"),
            ]
            asset_rows, device_rows, rack_device_rows, device_ids, net_device_ids = [], [], [], [], []
            rack_u_cursor = {rid: 1 for rid in rack_ids}
            for idx in range(n_devices):
                is_net = idx < n_net_devices
                dev_id, asset_id = f"bench-dev-{idx:05d}", f"bench-asset-{idx:05d}"
                device_ids.append(dev_id)
                if is_net:
                    net_device_ids.append(dev_id)
                    platform, vendor, model, dt_id, role = platforms_net[idx % len(platforms_net)]
                    asset_type, u_height, dev_cat = "network_device", (4 if dt_id == "bench-dt-core" else 1), "network"
                else:
                    platform, vendor, model, dt_id, role = ("linux", "Dell", "PowerEdge R750", "bench-dt-srv", "server")
                    asset_type, u_height, dev_cat = "server", 2, "server"
                rid = rack_ids[idx % n_racks]
                sid = rack_site_map[rid]
                mgmt_ip = f"10.200.{(idx // 250) % 256}.{(idx % 250) + 1}"
                hostname = f"{'sw' if is_net else 'srv'}-dc{idx % n_sites:02d}-{idx:04d}"
                serial = f"SN-BENCH-{idx:06d}"
                base_mac = f"00:1a:2b:{(idx >> 16) & 0xFF:02x}:{(idx >> 8) & 0xFF:02x}:{idx & 0xFF:02x}"
                status = "online" if idx % 15 != 0 else "offline"
                cpu, mem, temp = rng.randint(8, 88), rng.randint(15, 92), rng.randint(32, 68)
                start_u = rack_u_cursor[rid]
                placed_rack = rid if start_u + u_height - 1 <= 42 else None
                if placed_rack:
                    rack_u_cursor[rid] = start_u + u_height
                    rack_device_rows.append((f"bench-rd-{idx:05d}", hostname, placed_rack, dt_id, start_u, "front", "rack", u_height, "placed", "manual", "confirmed", "active", serial, asset_id, now_iso, now_iso))
                asset_rows.append((asset_id, asset_type, f"AST-{idx:05d}", serial, vendor, model, hostname, sid, f"Rack-{idx % n_racks:04d}" if placed_rack else "", f"U{start_u}" if placed_rack else "", placed_rack or "", "front", "rack", "placed" if placed_rack else "unplaced", mgmt_ip, role, status, "production", platform, "ssh", 22, 1, u_height, dev_cat, 300 if is_net else 650, now_iso, now_iso))
                device_rows.append((dev_id, hostname, mgmt_ip, platform, status, "compliant" if idx % 5 != 0 else "non-compliant", serial, model, "V200R022C00", role, f"DC-{idx % n_sites:02d}", "42d 12h", "ssh", cpu, mem, temp, "normal", "normal", 1, "tenant-default", sid, placed_rack or "", dt_id, f"AST-{idx:05d}", serial, "production", 1, 1, asset_id, vendor, dev_cat, base_mac, now_iso))
            ev(cur, "INSERT INTO physical_assets (id, asset_type, asset_tag, serial_number, vendor, model, hostname, site_id, rack, rack_unit, rack_id, rack_position, rack_mount_kind, rack_location_status, management_ip, device_role, status, lifecycle_status, platform, connection_method, management_port, is_managed, u_height, device_category, power_watts, created_at, updated_at) VALUES %s ON CONFLICT (id) DO NOTHING", asset_rows, page_size=500)
            ev(cur, "INSERT INTO devices (id, hostname, ip_address, platform, status, compliance, sn, model, version, role, site, uptime, connection_method, cpu_usage, memory_usage, temp, fan_status, psu_status, is_managed, tenant_id, site_id, rack_id, device_type_id, asset_tag, serial_number, lifecycle_status, monitoring_enabled, config_backup_enabled, asset_id, vendor, device_category, base_mac, last_discovered) VALUES %s ON CONFLICT (id) DO NOTHING", device_rows, page_size=500)
            ev(cur, "INSERT INTO rack_devices (id, name, rack_id, device_type_id, start_u, position, mount_kind, height_u, placement_status, placement_source, dimension_status, status, serial_number, asset_id, created_at, updated_at) VALUES %s ON CONFLICT (id) DO NOTHING", rack_device_rows, page_size=500)

            intf_rows, telem_rows = [], []
            ts_points = [(now_dt - timedelta(minutes=10)).isoformat(), (now_dt - timedelta(minutes=5)).isoformat(), now_iso]
            for d_idx, dev_id in enumerate(device_ids):
                for p_idx in range(1, intfs_per_device + 1):
                    if_name = f"GigabitEthernet1/0/{p_idx}"
                    oper, has_ip = ("up" if p_idx <= 10 else "down"), (p_idx <= 2)
                    ip_addr = f"10.{(d_idx % 200) + 1}.{p_idx}.{(d_idx % 250) + 1}" if has_ip else None
                    mac = f"02:bb:{(d_idx >> 8) & 0xFF:02x}:{d_idx & 0xFF:02x}:00:{p_idx:02x}"
                    speed_mbps = 10000.0 if p_idx <= 4 else 1000.0
                    intf_rows.append((f"bench-if-{d_idx:05d}-{p_idx:02d}", dev_id, if_name, f"Uplink/Access port {p_idx}", "up", oper, mac, 1500, speed_mbps * 1_000_000.0, "ethernet", "full", "access" if p_idx > 4 else "trunk", 100 + (p_idx % 20), 1 if has_ip else 0, ip_addr, ip_addr, 24 if has_ip else None, 4 if has_ip else None, has_ip, now_iso))
                    for t_idx in range(telemetry_per_intf):
                        in_bps, out_bps = float(rng.randint(10_000_000, 4_500_000_000)), float(rng.randint(10_000_000, 4_200_000_000))
                        telem_rows.append((ts_points[t_idx], dev_id, if_name, oper, speed_mbps, in_bps, out_bps, round(min(99.0, (in_bps / (speed_mbps * 1_000_000.0)) * 100.0), 2), round(min(99.0, (out_bps / (speed_mbps * 1_000_000.0)) * 100.0), 2), rng.randint(1000, 500000), rng.randint(1000, 500000), rng.randint(0, 3), rng.randint(0, 2), 0, 0))
            ev(cur, "INSERT INTO interfaces (id, device_id, interface_name, description, admin_status, oper_status, mac_address, mtu, speed, interface_type, duplex, switchport_mode, access_vlan, ip_enabled, primary_ip, ip_address, ip_prefix_length, ip_version, is_l3, last_seen) VALUES %s ON CONFLICT (id) DO NOTHING", intf_rows, page_size=1000)
            ev(cur, "INSERT INTO interface_telemetry_raw (ts, device_id, interface_name, status, speed_mbps, in_bps, out_bps, bw_in_pct, bw_out_pct, in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards) VALUES %s", telem_rows, page_size=2000)

            arp_rows, mac_rows, endpoint_rows, ip_inv_rows, sample_target_mac = [], [], [], [], ""
            for idx in range(n_endpoints):
                sw_idx = idx % n_net_devices
                sw_id, port, vlan_id = net_device_ids[sw_idx], f"GigabitEthernet1/0/{(idx % 8) + 5}", 100 + (idx % 20)
                ip_str = f"10.{(idx // (254 * 254)) + 10}.{(idx // 254) % 254}.{(idx % 254) + 1}"
                mac_str = f"aa:bb:{(idx >> 24) & 0xFF:02x}:{(idx >> 16) & 0xFF:02x}:{(idx >> 8) & 0xFF:02x}:{idx & 0xFF:02x}"
                if idx == n_endpoints // 2:
                    sample_target_mac = mac_str
                arp_rows.append((ip_str, mac_str, vlan_id, json.dumps({"device_id": sw_id, "interface": f"Vlanif{vlan_id}"}), now_iso, now_ts + 3600.0, sw_id))
                mac_rows.append((f"bench-mac-{idx:06d}", sw_id, mac_str, port, vlan_id, "dynamic", now_iso))
                endpoint_rows.append((f"bench-ep-{idx:06d}", ip_str, mac_str, f"host-{idx:05d}", "Dell", "Linux", "endpoint", sw_id, port, str(vlan_id), "default", f"DC-{sw_idx % n_sites:02d}", "arp_mac", "high", now_iso, now_iso, 1))
                ip_inv_rows.append((ip_str, "255.255.255.0", sw_id, f"Vlanif{vlan_id}", "arp", now_iso, "default"))
            ev(cur, "INSERT INTO arp_cache (target_ip, mac, vlan_id, arp_source, cached_at, expires_at, source_device_id) VALUES %s ON CONFLICT (target_ip) DO NOTHING", arp_rows, page_size=2000)
            ev(cur, "INSERT INTO mac_table (id, device_id, mac_address, interface_name, vlan_id, entry_type, last_updated) VALUES %s ON CONFLICT (id) DO NOTHING", mac_rows, page_size=2000)
            ev(cur, "INSERT INTO network_endpoints (id, ip, mac, hostname, vendor, os_type, asset_type, switch_id, switch_port, vlan, vrf, site, source_type, confidence, first_seen, last_seen, is_active) VALUES %s ON CONFLICT (id) DO NOTHING", endpoint_rows, page_size=2000)
            ev(cur, "INSERT INTO ip_inventory (ip, mask, device_id, interface, type, last_seen, vrf_name) VALUES %s", ip_inv_rows, page_size=2000)

            graph_nodes_input = [
                {"id": net_device_ids[d_idx], "device_id": net_device_ids[d_idx], "hostname": f"sw-dc{d_idx % n_sites:02d}-{d_idx:04d}",
                 "ip_address": f"10.200.{(d_idx // 250) % 256}.{(d_idx % 250) + 1}", "site_id": site_ids[d_idx % n_sites],
                 "tenant_id": "tenant-default", "role": platforms_net[d_idx % len(platforms_net)][4],
                 "platform": platforms_net[d_idx % len(platforms_net)][0], "device_category": "network"}
                for d_idx in range(n_net_devices)
            ]
            topo_link_rows, topo_obs_rows, graph_obs_input, seen_pairs = [], [], [], set()
            for l_idx in range(n_links):
                src_i = l_idx % n_net_devices
                dst_i = (src_i + 1 + (l_idx // n_net_devices)) % n_net_devices
                if src_i == dst_i:
                    dst_i = (dst_i + 1) % n_net_devices
                pair = (min(src_i, dst_i), max(src_i, dst_i))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                src_id, dst_id = net_device_ids[src_i], net_device_ids[dst_i]
                src_host, dst_host = f"sw-dc{src_i % n_sites:02d}-{src_i:04d}", f"sw-dc{dst_i % n_sites:02d}-{dst_i:04d}"
                src_p_idx, dst_p_idx = (l_idx % 4) + 1, ((l_idx + 1) % 4) + 1
                src_port, dst_port = f"GigabitEthernet1/0/{src_p_idx}", f"GigabitEthernet1/0/{dst_p_idx}"
                src_site, dst_site = site_ids[src_i % n_sites], site_ids[dst_i % n_sites]
                topo_link_rows.append((f"bench-link-{l_idx:05d}", f"{src_id}:{src_port}->{dst_id}:{dst_port}", src_id, f"bench-if-{src_i:05d}-{src_p_idx:02d}", src_host, src_port, src_port.lower(), dst_id, f"bench-if-{dst_i:05d}-{dst_p_idx:02d}", dst_host, dst_port, dst_port.lower(), "lldp", 0.98, "active", 0, 2, "{}", now_iso, now_iso, now_iso, src_site, dst_site, "physical"))
                topo_obs_rows.append((f"bench-obs-{l_idx:05d}", src_id, src_host, src_port, src_port.lower(), dst_host, dst_host.lower(), f"10.200.{(dst_i // 250) % 256}.{(dst_i % 250) + 1}", dst_id, dst_host, dst_port, dst_port.lower(), "lldp", 0.98, "active", None, "{}", now_iso, now_iso, src_site, "exact_hostname", "matched", "[]", now_iso, now_iso, 0, 1))
                graph_obs_input.append({"source_device_id": src_id, "source_hostname": src_host, "source_port": src_port, "target_device_id": dst_id, "target_hostname": dst_host, "target_port": dst_port, "protocol": "lldp", "confidence": 0.98, "source_site_id": src_site, "target_site_id": dst_site, "tenant_id": "tenant-default"})
            ev(cur, "INSERT INTO topology_links (id, link_key, source_device_id, source_interface_id, source_hostname, source_port, source_port_normalized, target_device_id, target_interface_id, target_hostname, target_port, target_port_normalized, discovery_source, confidence, status, is_inferred, evidence_count, metadata_json, created_at, updated_at, last_seen, source_site_id, target_site_id, link_kind) VALUES %s ON CONFLICT (id) DO NOTHING", topo_link_rows, page_size=500)
            ev(cur, "INSERT INTO topology_observations (id, source_device_id, source_hostname, source_port_raw, source_port_normalized, neighbor_name_raw, neighbor_name_normalized, neighbor_ip_address, target_device_id, target_hostname, target_port_raw, target_port_normalized, protocol, confidence, status, discovery_run_id, raw_payload_json, collected_at, updated_at, source_site_id, match_method, match_status, match_candidates_json, first_seen_at, last_seen_at, miss_count, is_active) VALUES %s ON CONFLICT (id) DO NOTHING", topo_obs_rows, page_size=500)

            severities = ("critical", "major", "warning", "info")
            statuses = ("open", "open", "open", "acknowledged", "resolved")
            alert_rows = [
                (f"bench-alert-{idx:06d}", f"cpu_high:{device_ids[idx % n_devices]}:{idx}", "snmp", severities[idx % len(severities)],
                 f"High utilization on {device_ids[idx % n_devices]}", f"Synthetic alert #{idx} for performance benchmarking",
                 device_ids[idx % n_devices], f"GigabitEthernet1/0/{(idx % 12) + 1}", (now_dt - timedelta(minutes=idx % 720)).isoformat(),
                 now_iso if statuses[idx % len(statuses)] == "resolved" else None, statuses[idx % len(statuses)], now_iso, 0, 0)
                for idx in range(n_alerts)
            ]
            ev(cur, "INSERT INTO alert_events (id, dedupe_key, source, severity, title, message, device_id, interface_name, created_at, resolved_at, workflow_status, updated_at, flap_count, is_suppressed) VALUES %s ON CONFLICT (id) DO NOTHING", alert_rows, page_size=1000)
        raw_conn.commit()

    persist_graph(build_graph(graph_nodes_input, graph_obs_input, tenant_id="tenant-default"))

    ip_space = create_address_space(name="bench-ipam-space", kind="global", vrf_id=None, security_tenant_id="tenant-default")
    alloc_prefix = create_subnet(prefix="10.80.0.0/16", address_space_id=ip_space["id"], tenant_id="tenant-default", name="bench-alloc-prefix")
    parent_prefix = create_subnet(prefix="10.96.0.0/14", address_space_id=ip_space["id"], tenant_id="tenant-default", name="bench-parent-prefix")
    alloc_net, parent_net = ipaddress.ip_network(alloc_prefix["prefix"]), ipaddress.ip_network(parent_prefix["prefix"])
    with get_db_connection() as conn:
        raw_conn = conn._raw
        with raw_conn.cursor() as cur:
            ip_rows = [(f"bench-ip-{offset:06d}", alloc_prefix["id"], addr, addr, ip_space["id"], "tenant-default", site_ids[offset % n_sites], "active", now_iso, now_iso)
                       for offset in range(1, n_formal_ips + 1) for addr in (str(ipaddress.ip_address(int(alloc_net.network_address) + offset)),)]
            ev(cur, "INSERT INTO ip_addresses (id, subnet_id, address, address_inet, address_space_id, tenant_id, site_id, status, created_at, updated_at) VALUES %s ON CONFLICT (id) DO NOTHING", ip_rows, template="(%s, %s, %s, %s::inet, %s, %s, %s, %s, %s, %s)", page_size=2000)
            child_rows = [(f"bench-child-pfx-{idx:04d}", str(child), str(child), ip_space["id"], "tenant-default", site_ids[idx % n_sites], "active", f"Bench Prefix {idx:04d}", now_iso, now_iso)
                          for idx, child in enumerate(parent_net.subnets(new_prefix=24)) if idx < n_child_prefixes]
            ev(cur, "INSERT INTO prefixes (id, prefix, prefix_cidr, address_space_id, tenant_id, site_id, status, name, created_at, updated_at) VALUES %s ON CONFLICT (id) DO NOTHING", child_rows, template="(%s, %s, %s::cidr, %s, %s, %s, %s, %s, %s, %s)", page_size=500)
        raw_conn.commit()

    return {
        "seed_elapsed_ms": round((time.perf_counter() - t_seed_start) * 1000.0, 2),
        "admin_token": admin_token, "rack_ids": rack_ids,
        "alloc_prefix_id": alloc_prefix["id"], "parent_prefix_id": parent_prefix["id"],
        "sample_target_mac": sample_target_mac, "graph_nodes_input": graph_nodes_input, "graph_obs_input": graph_obs_input,
        "counts": {
            "sites": n_sites, "racks": n_racks, "devices": n_devices, "network_devices": n_net_devices,
            "interfaces": len(intf_rows), "interface_telemetry_raw": len(telem_rows),
            "ipam_child_prefixes": len(child_rows), "ipam_formal_ips": n_formal_ips,
            "arp_mac_endpoints": n_endpoints, "topology_links": len(topo_link_rows),
            "topology_observations": len(topo_obs_rows), "alert_events": n_alerts,
        },
    }


def _run_d1_suite(client: Any, headers: dict[str, str], seed_ctx: dict[str, Any], profiler: _SQLProfiler, samples: int) -> dict[str, Any]:
    """D1: Heavy API & service query latency (P50/P95 ms + SQL execution counts)."""
    from core.read_cache import invalidate_read_cache
    from services.ipam_service import allocate_next_address, get_next_available_prefix

    def _measure(fn: Callable[[int], int]) -> dict[str, Any]:
        invalidate_read_cache()
        fn(-1)
        durations_ms, cpu_ms_list, sql_counts, sql_ms_list, result_sizes = [], [], [], [], []
        last_queries: dict[str, Any] = {}
        rss_before = rss_peak = _rss_mb()
        gc_before = _gc_counts()
        for i in range(samples):
            invalidate_read_cache()
            profiler.start_window()
            t0, c0 = time.perf_counter(), time.process_time()
            try:
                size = fn(i)
            finally:
                durations_ms.append((time.perf_counter() - t0) * 1000.0)
                cpu_ms_list.append((time.process_time() - c0) * 1000.0)
                win = profiler.stop_window()
            rss_peak = max(rss_peak, _rss_mb())
            sql_counts.append(int(win["statements"]))
            sql_ms_list.append(float(win["sql_ms"]))
            result_sizes.append(size)
            last_queries = win["queries"]
        gc_after, rss_after = _gc_counts(), _rss_mb()
        tm_stats = _probe_tracemalloc(lambda: (invalidate_read_cache(), fn(samples + 100)))
        top_slow = sorted(({"sql": q["sql"], "count": q["count"], "execute_ms": round(q["execute_ms"], 2)} for q in last_queries.values()), key=lambda item: item["execute_ms"], reverse=True)[:5]
        return {
            "samples": samples, "p50_ms": round(median(durations_ms), 2),
            "p95_ms": round(_percentile(durations_ms, 0.95), 2), "max_ms": round(max(durations_ms), 2),
            "cpu_ms": round(median(cpu_ms_list), 2), "cpu_p95_ms": round(_percentile(cpu_ms_list, 0.95), 2),
            "rss_delta_mb": round(rss_after - rss_before, 2), "rss_peak_mb": round(rss_peak, 2),
            "tracemalloc_current_mb": tm_stats["tracemalloc_current_mb"], "tracemalloc_peak_mb": tm_stats["tracemalloc_peak_mb"],
            "gc_collections": _gc_delta(gc_before, gc_after),
            "sql_statements_p50": int(round(median(sql_counts))),
            "sql_statements_p95": int(round(_percentile([float(x) for x in sql_counts], 0.95))),
            "sql_time_p50_ms": round(median(sql_ms_list), 2),
            "result_size": result_sizes[-1] if result_sizes else 0, "top_slow_sql": top_slow,
        }

    def _http_call(method: str, path: str, payload: dict[str, Any] | None = None) -> Callable[[int], int]:
        def _call(_i: int) -> int:
            resp = client.post(path, headers=headers, json=payload) if method == "POST" else client.get(path, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"D1 {method} {path} failed with HTTP {resp.status_code}: {resp.text[:300]}")
            return len(resp.content)
        return _call

    batch_rack_ids_csv = ",".join(seed_ctx["rack_ids"][: min(30, len(seed_ctx["rack_ids"]))])
    sample_rack_id, parent_prefix_id, alloc_prefix_id, target_mac = (
        seed_ctx["rack_ids"][0], seed_ctx["parent_prefix_id"], seed_ctx["alloc_prefix_id"], seed_ctx["sample_target_mac"],
    )

    def _call_next_prefix(_i: int) -> int:
        res = get_next_available_prefix(parent_prefix_id, prefix_len=24)
        candidate = res.get("next_prefix") if isinstance(res, dict) else res
        if not candidate or "/" not in str(candidate):
            raise RuntimeError(f"get_next_available_prefix returned unexpected result: {res}")
        return 1

    def _call_alloc_ip(i: int) -> int:
        res = allocate_next_address(alloc_prefix_id, hostname=f"bench-alloc-{i}-{uuid4().hex[:6]}", purpose="benchmark")
        if not res or not res.get("address"):
            raise RuntimeError(f"allocate_next_address returned unexpected result: {res}")
        return 1

    benchmarks: dict[str, Callable[[int], int]] = {
        "assets_cmdb.list_assets": _http_call("GET", "/api/assets?page=1&page_size=100"),
        "assets_cmdb.cmdb_assets": _http_call("GET", "/api/cmdb/assets?page=1&page_size=100"),
        "assets_cmdb.cmdb_interfaces": _http_call("GET", "/api/cmdb/interfaces?page=1&page_size=100"),
        "ipam.list_subnets": _http_call("GET", "/api/ipam/subnets?page=1&page_size=100"),
        "ipam.next_available_prefix": _call_next_prefix,
        "ipam.allocate_next_address": _call_alloc_ip,
        "ip_locator.locate_mac": _http_call("POST", "/api/ip-locator/locate-mac", {"mac": target_mac, "site_id": ""}),
        "ip_locator.arp_table": _http_call("GET", "/api/ip-locator/arp-table"),
        "ip_locator.network_endpoints": _http_call("GET", "/api/ip-locator/network-endpoints"),
        "topology.get_links": _http_call("GET", "/api/topology/links"),
        "topology.get_graph": _http_call("GET", "/api/topology/graph"),
        "rackvision.racks_summary": _http_call("GET", "/api/racks/summary?page=1&page_size=60"),
        "rackvision.device_index_30": _http_call("GET", f"/api/racks/device-index?rack_ids={batch_rack_ids_csv}"),
        "rackvision.rack_layout": _http_call("GET", f"/api/racks/{sample_rack_id}/layout"),
        "rackvision.dcim_overview_summary": _http_call("GET", "/api/dcim/overview/summary"),
        "monitoring_alerts.monitoring_overview": _http_call("GET", "/api/monitoring/overview?force_refresh=true"),
        "monitoring_alerts.monitoring_network_devices": _http_call("GET", "/api/monitoring/network-devices?page=1&page_size=100"),
        "monitoring_alerts.list_alerts": _http_call("GET", "/api/alerts?status=open&limit=200"),
    }
    return {key: _measure(fn) for key, fn in benchmarks.items()}


def _bench_d2_phase(fn: Callable[[], Any], tm_fn: Callable[[], Any]) -> tuple[Any, dict[str, Any]]:
    rss0, gc0 = _rss_mb(), _gc_counts()
    with _PeakRssSampler() as rss_mon:
        t0, c0 = time.perf_counter(), time.process_time()
        out = fn()
        elapsed_s, cpu_ms = time.perf_counter() - t0, (time.process_time() - c0) * 1000.0
    stats = {
        "elapsed_ms": round(elapsed_s * 1000.0, 2),
        "cpu_ms": round(cpu_ms, 2),
        "rss_delta_mb": round(_rss_mb() - rss0, 2),
        "rss_peak_mb": rss_mon.peak_mb,
        "tracemalloc_peak_mb": _probe_tracemalloc(tm_fn)["tracemalloc_peak_mb"],
        "gc_collections": _gc_delta(gc0, _gc_counts()),
        "_elapsed_s": max(elapsed_s, 1e-9),
    }
    return out, stats


def _run_d2_suite(scale: float, seed_ctx: dict[str, Any]) -> dict[str, Any]:
    """D2: Bulk write & compute throughput."""
    from database import core as db_core, get_db_connection
    from services.ip_locator_service import _normalize_mac, _parse_mac_table_line
    from services.topology_graph_service import build_graph

    bulk_rows_count = max(1_000, int(round(10_000 * scale)))
    now_iso, now_ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat(), time.time() + 3600.0
    bulk_rows = [
        (f"100.64.{(i // 250) % 256}.{(i % 250) + 1}", f"cc:dd:{(i >> 24) & 0xFF:02x}:{(i >> 16) & 0xFF:02x}:{(i >> 8) & 0xFF:02x}:{i & 0xFF:02x}",
         100 + (i % 50), "{}", now_iso, now_ts, "bench-dev-00000")
        for i in range(bulk_rows_count)
    ]
    bulk_sql = (
        "INSERT INTO arp_cache (target_ip, mac, vlan_id, arp_source, cached_at, expires_at, source_device_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (target_ip) DO UPDATE SET "
        "mac = EXCLUDED.mac, vlan_id = EXCLUDED.vlan_id, cached_at = EXCLUDED.cached_at, expires_at = EXCLUDED.expires_at"
    )

    def _exec_bulk(rows: list[tuple[Any, ...]]) -> None:
        with get_db_connection() as conn:
            conn.executemany(bulk_sql, rows)
            conn.commit()

    _, bulk_s = _bench_d2_phase(lambda: _exec_bulk(bulk_rows), lambda: _exec_bulk(bulk_rows[: min(2_000, len(bulk_rows))]))

    adapt_ops = max(10_000, int(round(100_000 * scale)))
    sample_queries = [
        "SELECT * FROM devices WHERE hostname LIKE ? AND site_id = ? AND status != ? ORDER BY hostname LIMIT ?",
        "SELECT i.*, t.in_bps FROM interfaces i LEFT JOIN interface_telemetry_raw t ON i.device_id = t.device_id WHERE i.device_id = ? AND i.description LIKE '%uplink%'",
        "INSERT INTO arp_cache (target_ip, mac, vlan_id, arp_source, cached_at, expires_at, source_device_id) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (target_ip) DO UPDATE SET mac = EXCLUDED.mac",
        "SELECT COUNT(*) FROM alert_events WHERE workflow_status = ? AND severity IN (?, ?) AND title LIKE ?",
        "UPDATE racks SET used_u = ?, available_u = ?, updated_at = ? WHERE id = ?",
    ]
    adapt_fn = db_core._PgCursor._adapt
    _, adapt_s = _bench_d2_phase(
        lambda: [adapt_fn(sample_queries[i % len(sample_queries)], escape_percent=True) for i in range(adapt_ops)],
        lambda: [adapt_fn(sample_queries[i % len(sample_queries)], escape_percent=True) for i in range(5_000)],
    )

    graph_nodes, graph_obs, graph_iters = seed_ctx["graph_nodes_input"], seed_ctx["graph_obs_input"], 5
    def _build_many() -> Any:
        out = None
        for _ in range(graph_iters):
            out = build_graph(graph_nodes, graph_obs, tenant_id="tenant-default")
        return out

    built, graph_s = _bench_d2_phase(_build_many, lambda: build_graph(graph_nodes, graph_obs, tenant_id="tenant-default"))

    mac_lines_count = max(2_000, int(round(20_000 * scale)))
    sample_lines = [f"  {100 + (i % 50):<4d}  {(i >> 16) & 0xFFFF:04x}.{(i >> 8) & 0xFFFF:04x}.{i & 0xFFFF:04x}    DYNAMIC     Gi1/0/{(i % 48) + 1}" for i in range(mac_lines_count)]
    def _parse_macs() -> int:
        return sum(1 for line in sample_lines if (parsed := _parse_mac_table_line(line)) and _normalize_mac(parsed.get("mac", "")))

    parsed_ok, mac_s = _bench_d2_phase(
        _parse_macs,
        lambda: [_normalize_mac((_parse_mac_table_line(line) or {}).get("mac", "")) for line in sample_lines[: min(5_000, len(sample_lines))]],
    )

    def _strip(s: dict[str, Any], **extra: Any) -> dict[str, Any]:
        return {**extra, **{k: v for k, v in s.items() if k != "_elapsed_s"}}

    return {
        "bulk_upsert_executemany": _strip(bulk_s, rows=bulk_rows_count, rows_per_sec=round(bulk_rows_count / bulk_s["_elapsed_s"], 1)),
        "sql_adapt_overhead": _strip(adapt_s, ops=adapt_ops, ops_per_sec=round(adapt_ops / adapt_s["_elapsed_s"], 1), us_per_op=round((adapt_s["_elapsed_s"] * 1_000_000.0) / adapt_ops, 3)),
        "topology_graph_build_compute": _strip(
            graph_s, iterations=graph_iters, observations_per_iter=len(graph_obs),
            nodes_out=len((built or {}).get("nodes") or []), edges_out=len((built or {}).get("edges") or []),
            avg_ms_per_build=round((graph_s["_elapsed_s"] * 1000.0) / graph_iters, 2),
            observations_per_sec=round((len(graph_obs) * graph_iters) / graph_s["_elapsed_s"], 1),
        ),
        "ip_locator_mac_parse_compute": _strip(mac_s, lines=mac_lines_count, parsed_ok=parsed_ok, lines_per_sec=round(mac_lines_count / mac_s["_elapsed_s"], 1)),
    }


def _run_d3_frontend_build(repo_root: Path) -> dict[str, Any]:
    """D3: Measure Vite production build time and dist bundle sizes cleanly."""
    local_node_modules, created_junction = repo_root / "node_modules", False
    try:
        if not local_node_modules.exists():
            main_root = _resolve_main_repo_root(repo_root)
            main_nm = main_root / "node_modules" if main_root else None
            if not main_nm or not main_nm.exists():
                raise RuntimeError(f"node_modules not found in {repo_root} or main repo root; run npm install first.")
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(local_node_modules), str(main_nm)], check=True, capture_output=True, text=True)
            else:
                os.symlink(str(main_nm), str(local_node_modules))
            created_junction = True
        vite_cli = local_node_modules / "vite" / "bin" / "vite.js"
        if not vite_cli.is_file():
            raise RuntimeError(f"Vite CLI not found at {vite_cli}")
        with tempfile.TemporaryDirectory(prefix="nexora-bench-dist-") as tmp_out:
            env = {**os.environ}
            env.setdefault("NODE_OPTIONS", "--max-old-space-size=4096")
            t0 = time.perf_counter()
            proc = subprocess.Popen(["node", str(vite_cli), "build", "--outDir", tmp_out, "--emptyOutDir"], cwd=str(repo_root), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            peak_rss_bytes, per_pid_cpu, stop_mon = 0, {}, threading.Event()

            def _monitor_vite() -> None:
                nonlocal peak_rss_bytes
                try:
                    root_p = psutil.Process(proc.pid)
                except psutil.Error:
                    return
                while not stop_mon.is_set():
                    try:
                        procs = [root_p, *root_p.children(recursive=True)]
                    except psutil.Error:
                        break
                    rss_sum = 0
                    for p in procs:
                        try:
                            rss_sum += p.memory_info().rss
                            ct = p.cpu_times()
                            per_pid_cpu[p.pid] = float(ct.user + ct.system)
                        except psutil.Error:
                            continue
                    peak_rss_bytes = max(peak_rss_bytes, rss_sum)
                    stop_mon.wait(0.05)

            mon_thread = threading.Thread(target=_monitor_vite, daemon=True)
            mon_thread.start()
            try:
                stdout_text, stderr_text = proc.communicate(timeout=600)
            finally:
                stop_mon.set()
                mon_thread.join(timeout=2.0)
            if proc.returncode != 0:
                raise RuntimeError(f"Vite frontend build failed (rc={proc.returncode}): {(stderr_text or stdout_text or '')[-800:]}")
            out_path = Path(tmp_out)
            total_bytes = raw_bytes = js_bytes = css_bytes = gz_bytes = file_count = 0
            chunks: list[dict[str, Any]] = []
            for f in sorted(out_path.rglob("*")):
                if not f.is_file():
                    continue
                sz, lower = f.stat().st_size, f.name.lower()
                total_bytes += sz
                file_count += 1
                if lower.endswith(".gz"):
                    gz_bytes += sz
                else:
                    raw_bytes += sz
                    js_bytes += sz if lower.endswith(".js") else 0
                    css_bytes += sz if lower.endswith(".css") else 0
                    chunks.append({"file": f.relative_to(out_path).as_posix(), "bytes": sz})
            chunks.sort(key=lambda item: (-item["bytes"], item["file"]))
            return {
                "executed": True, "build_time_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "cpu_ms": round(sum(per_pid_cpu.values()) * 1000.0, 2),
                "rss_peak_mb": round(peak_rss_bytes / 1_048_576.0, 2),
                "file_count": file_count, "total_dist_bytes": total_bytes,
                "raw_bundle_bytes": raw_bytes, "precompressed_gz_bytes": gz_bytes,
                "js_bytes": js_bytes, "css_bytes": css_bytes, "largest_files": chunks[:10],
            }
    finally:
        if created_junction and local_node_modules.exists():
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "rmdir", str(local_node_modules)], check=True, capture_output=True, text=True)
            else:
                local_node_modules.unlink()


def _collect_loc_summary(repo_root: Path) -> dict[str, Any]:
    loc_script = repo_root / "scripts" / "loc-snapshot.mjs"
    if not loc_script.is_file():
        raise RuntimeError(f"Missing LOC script: {loc_script}")
    proc = subprocess.run(["node", str(loc_script), "--root", str(repo_root), "--top", "15"], cwd=str(repo_root), capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"loc-snapshot.mjs failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description="Nexora reproducible 4-dimension performance benchmark.")
    parser.add_argument("--scale", type=float, default=1.0, help="Dataset scale multiplier (default: 1.0).")
    parser.add_argument("--samples", type=int, default=7, help="Measured samples per D1 query (default: 7).")
    parser.add_argument("--with-frontend", action="store_true", help="Run D3 Vite production build and measure dist bundle size.")
    parser.add_argument("--skip-loc", action="store_true", help="Skip running loc-snapshot.mjs.")
    parser.add_argument("--output", type=Path, default=None, help="Write benchmark JSON to path.")
    args = parser.parse_args()
    if args.scale <= 0:
        raise ValueError("--scale must be > 0")
    if args.samples < 1:
        raise ValueError("--samples must be >= 1")
    _ensure_env(REPO_ROOT)
    d4_cold_import = _measure_backend_cold_import(REPO_ROOT, repeats=2)
    for p in (str(REPO_ROOT / "backend"), str(REPO_ROOT)):
        if p not in sys.path:
            sys.path.insert(0, p)

    import database
    import database.core as db_core
    import database.schema as db_schema
    from backend.tests.pg_test_utils import (
        capture_database_state, close_database_pool, create_test_database,
        drop_test_database, restore_database_state, switch_database, validate_test_server_url,
    )

    original_state, source_url = capture_database_state(), db_core._DATABASE_URL
    validate_test_server_url(source_url)
    close_database_pool()
    orig_core_root, orig_schema_root = db_core.PROJECT_ROOT, db_schema.PROJECT_ROOT
    bench_target, profiler = None, _SQLProfiler()
    rss_checkpoints: dict[str, float] = {"start_mb": _rss_mb()}
    pool_checkpoints: dict[str, Any] = {}
    try:
        t_create = time.perf_counter()
        bench_target = create_test_database(source_url, purpose=BENCH_DB_PURPOSE)
        create_db_ms = round((time.perf_counter() - t_create) * 1000.0, 2)
        if not bench_target.name.startswith(BENCH_DB_PREFIX):
            raise RuntimeError(f"Unexpected benchmark DB name: {bench_target.name}")
        switch_database(bench_target.url, initialized=False)
        with tempfile.TemporaryDirectory(prefix="nexora-bench-root-") as tmp_root:
            db_core.PROJECT_ROOT = db_schema.PROJECT_ROOT = tmp_root
            init_rss_before, init_gc_before = _rss_mb(), _gc_counts()
            with _PeakRssSampler() as init_rss_mon:
                t_init, c_init = time.perf_counter(), time.process_time()
                database.init_db()
                init_db_ms, init_db_cpu_ms = round((time.perf_counter() - t_init) * 1000.0, 2), round((time.process_time() - c_init) * 1000.0, 2)
            init_gc_delta, init_rss_after = _gc_delta(init_gc_before, _gc_counts()), _rss_mb()
            init_rss_delta, init_rss_peak = round(init_rss_after - init_rss_before, 2), init_rss_mon.peak_mb
            rss_checkpoints["after_init_db_mb"] = init_rss_after
            pool_checkpoints["after_init_db"] = _capture_db_pool_snapshot(db_core, source_url, bench_target.name)
            seed_ctx = _seed_synthetic_dataset(args.scale)
            rss_checkpoints["after_seed_mb"] = _rss_mb()
            import main as backend_main  # type: ignore
            from starlette.testclient import TestClient
            rss_checkpoints["after_app_import_mb"] = _rss_mb()
            profiler.install(db_core._PgCursor)
            try:
                d1_results = _run_d1_suite(TestClient(backend_main.app, raise_server_exceptions=True), {"Authorization": f"Bearer {seed_ctx['admin_token']}"}, seed_ctx, profiler, args.samples)
            finally:
                profiler.uninstall(db_core._PgCursor)
            rss_checkpoints["after_d1_mb"] = _rss_mb()
            pool_checkpoints["after_d1"] = _capture_db_pool_snapshot(db_core, source_url, bench_target.name)
            d2_results = _run_d2_suite(args.scale, seed_ctx)
            rss_checkpoints["after_d2_mb"] = _rss_mb()
            pool_checkpoints["after_d2"] = _capture_db_pool_snapshot(db_core, source_url, bench_target.name)

        d3_results = _run_d3_frontend_build(REPO_ROOT) if args.with_frontend else {"executed": False, "reason": "Pass --with-frontend to measure Vite build and dist bundle size"}
        d4_results = {
            "backend_app_import": d4_cold_import, "isolated_db_create_ms": create_db_ms,
            "isolated_db_init_ms": init_db_ms, "isolated_db_init_cpu_ms": init_db_cpu_ms,
            "isolated_db_init_rss_delta_mb": init_rss_delta, "isolated_db_init_rss_peak_mb": init_rss_peak,
            "isolated_db_init_gc_collections": init_gc_delta,
            "isolated_db_total_bootstrap_ms": round(create_db_ms + init_db_ms, 2),
        }
        rss_checkpoints["peak_mb"] = round(max([*rss_checkpoints.values(), init_rss_peak, *(v["rss_peak_mb"] for v in d1_results.values()), *(v["rss_peak_mb"] for v in d2_results.values())]), 2)
        d5_results = {
            "process_rss_checkpoints_mb": rss_checkpoints,
            "db_pool_and_connections": pool_checkpoints,
            "d1_hardware_summary": {
                "total_p50_cpu_ms": round(sum(v["cpu_ms"] for v in d1_results.values()), 2),
                "max_tracemalloc_peak_mb": round(max(v["tracemalloc_peak_mb"] for v in d1_results.values()), 3),
                "total_gc_collections": sum(v["gc_collections"]["total"] for v in d1_results.values()),
                "top_cpu_benchmarks": sorted(({"benchmark": k, "cpu_ms": v["cpu_ms"], "p50_ms": v["p50_ms"]} for k, v in d1_results.items()), key=lambda x: x["cpu_ms"], reverse=True)[:5],
                "top_heap_benchmarks": sorted(({"benchmark": k, "tracemalloc_peak_mb": v["tracemalloc_peak_mb"], "rss_peak_mb": v["rss_peak_mb"]} for k, v in d1_results.items()), key=lambda x: x["tracemalloc_peak_mb"], reverse=True)[:5],
            },
            "d2_hardware_summary": {k: {f: v[f] for f in ("cpu_ms", "rss_delta_mb", "rss_peak_mb", "tracemalloc_peak_mb", "gc_collections")} for k, v in d2_results.items()},
            "d3_frontend_build_hardware": {"executed": True, "cpu_ms": d3_results["cpu_ms"], "rss_peak_mb": d3_results["rss_peak_mb"]} if d3_results.get("executed") else {"executed": False},
            "d4_startup_and_init_hardware": {
                "cold_import_cpu_ms": d4_cold_import["cpu_ms"], "cold_import_rss_after_mb": d4_cold_import["rss_after_mb"],
                "cold_import_rss_delta_mb": d4_cold_import["rss_delta_mb"], "cold_import_tracemalloc_peak_mb": d4_cold_import["tracemalloc_peak_mb"],
                "cold_import_gc_collections": d4_cold_import["gc_collections"],
                "init_db_cpu_ms": init_db_cpu_ms, "init_db_rss_delta_mb": init_rss_delta,
                "init_db_rss_peak_mb": init_rss_peak, "init_db_gc_collections": init_gc_delta,
            },
        }
        loc_data = None if args.skip_loc else _collect_loc_summary(REPO_ROOT)
        git_sha = ""
        try:
            git_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), text=True, timeout=5).strip()
        except Exception:
            pass
        report: dict[str, Any] = {
            "schema_version": 2, "captured_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "git_commit": git_sha,
            "config": {"scale": args.scale, "samples": args.samples, "with_frontend": bool(args.with_frontend), "isolated_db_name": bench_target.name},
            "dataset": {"seed_elapsed_ms": seed_ctx["seed_elapsed_ms"], "counts": seed_ctx["counts"]},
            "D1_api_service_latency": d1_results, "D2_bulk_write_and_compute": d2_results,
            "D3_frontend_build": d3_results, "D4_startup_and_db_init": d4_results, "D5_hardware_resources": d5_results,
        }
        if loc_data is not None:
            report["loc_snapshot"] = loc_data
    finally:
        db_core.PROJECT_ROOT, db_schema.PROJECT_ROOT = orig_core_root, orig_schema_root
        close_database_pool()
        restore_database_state(original_state)
        if bench_target is not None:
            drop_test_database(bench_target)

    _assert_zero_bench_databases(source_url)
    report["db_cleanup_verified"] = True
    serialized = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
    else:
        sys.stdout.write(serialized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
