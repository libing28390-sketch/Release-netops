"""Offline A/B probe and batch GET comparison. No network or database required."""
import asyncio
import gc
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc
from contextlib import asynccontextmanager
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
os.environ.update(DATABASE_URL="postgresql://localhost:1/nexora_pytest_fabric_offline",  RUN_SCHEDULER="0", CREDENTIAL_ENCRYPTION_KEY="offline-simulation-only")
import puresnmp
import psutil
from services import background_monitor_service as monitor, snmp_service as snmp

def baseline(module):
    path = Path(module.__file__).relative_to(ROOT).as_posix()
    source = subprocess.check_output(["git", "show", f"9ce83727:{path}"], cwd=ROOT)
    namespace = {"__name__": "fabric_baseline", "__file__": module.__file__}
    exec(compile(source, path, "exec"), namespace)
    return namespace

async def compare(label, bg, transport, count=300):
    calls = {"uptime": 0, "batch": 0}
    latencies = []
    peak_tasks = 0
    process = psutil.Process()
    gc.collect()
    rss_start = peak_rss = process.memory_info().rss
    gc_start = sum(item["collections"] for item in gc.get_stats())
    outstanding = 0
    gate = asyncio.Semaphore(20)
    class Limiter:
        @asynccontextmanager
        async def async_snmp(self, **kwargs):
            nonlocal outstanding
            outstanding += 1
            try:
                yield
            finally:
                outstanding -= 1
    class Wrapper:
        def __init__(self, client):
            self.index = client
        async def get(self, oid):
            calls["uptime"] += 1
            await asyncio.sleep(0.002)
            return 42
        async def multiget(self, oids):
            nonlocal peak_tasks, peak_rss
            calls["batch"] += 1
            if calls["batch"] % 100 == 1:
                peak_tasks = max(peak_tasks, len(asyncio.all_tasks()))
                peak_rss = max(peak_rss, process.memory_info().rss)
            await asyncio.sleep(0.005 if self.index % 20 == 0 else 0.001)
            if self.index % 20 == 0:
                raise TimeoutError
            return [42] * len(oids)
    oids = [f"1.3.6.1.2.1.2.2.1.8.{i}" for i in range(1, 201)]
    probe = bg["_probe_device_reachability_snmp_first"]
    async def collect(i):
        async with gate:
            start = time.perf_counter()
            device = dict(id=str(i), ip_address=f"mock-{i}", snmp_community="fixture")
            slow_options = {"reuse_recent": True} if label == "working_tree" else {}
            first, second = await asyncio.gather(probe(device), probe(device, **slow_options))
            assert first[:2] == second[:2] == (True, "snmp")
            rows = await transport["_snmp_get_many_versioned"]( device["ip_address"], "fixture", oids + oids[:2], 161, "2c",)
            assert len(rows) == len(oids)
            assert len(rows.failed_oids) == (len(oids) if i % 20 == 0 else 0)
            if i % 20:
                assert all(value == "42" for value in rows.values())
            latencies.append((time.perf_counter() - start) * 1000)
    def creds(_):
        return {"snmp": {"configured": True, "community": "fixture", "version": "2c"}}
    with patch.dict(bg, resolve_collector_credentials=creds), patch.dict(
        transport, get_network_access_limiter=Limiter,
        _build_versioned_snmp_client=lambda ip, *_: int(ip.split("-")[1]),
    ), patch.object(snmp, "_snmp_get", transport["_snmp_get"]), patch.object(puresnmp, "PyWrapper", Wrapper):
        start, cpu = time.perf_counter(), time.process_time()
        tracemalloc.start()
        await asyncio.gather(*(collect(i) for i in range(1, count + 1)))
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert not outstanding
        assert calls["batch"] == count * 10
        assert calls["uptime"] == count * (2 if label == "9ce83727" else 1)
        latencies.sort()
        return dict(version=label, devices=count, **calls, failed_devices=count // 20,
                    elapsed_s=round(time.perf_counter() - start, 3), cpu_s=round(time.process_time() - cpu, 3),
                    gc_collections=sum(item["collections"] for item in gc.get_stats()) - gc_start,
                    sampled_rss_bytes=peak_rss, rss_growth_bytes=peak_rss - rss_start,
                    peak_python_bytes=peak, sampled_tasks=peak_tasks,
                    **{f"p{p}_ms": round(latencies[math.ceil(count * p / 100) - 1], 2) for p in (95, 99)})
if __name__ == "__main__":
    old = baseline(monitor), baseline(snmp)
    versions = [("9ce83727", old), ("working_tree", (vars(monitor), vars(snmp)))]
    for iteration in range(3):
        for name, pair in versions:
            print(json.dumps(dict(run=iteration + 1, **asyncio.run(compare(name, *pair)))))
        versions.reverse()
