"""Deterministic scheduling model. No real network, DB I/O or wall-clock SLA."""
from datetime import datetime, timedelta, timezone
from heapq import heapify, heappop, heappush
import json
import math
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
os.environ.update(DATABASE_URL="postgresql://localhost:1/nexora_pytest_fabric_offline",  RUN_SCHEDULER="0", CREDENTIAL_ENCRYPTION_KEY="offline-simulation-only")
from services.snmp_fabric_scheduler import ( LANES, REACHABILITY_REFRESH_LEAD_SECONDS, REACHABILITY_RETRY_LIMIT, digest, next_slot,)
from engine.orchestrator import TelemetryOrchestrator
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
DOMAIN = "reachability"
_, PERIOD, WORKERS, _ = LANES[DOMAIN]
BASELINE_WORKERS = 8
WINDOW = 1800

def simulate(size, fabric, reserve=True, *, workers=BASELINE_WORKERS, refresh=False, offset=0):
    """Separate changes to the concurrency budget from scheduling policy."""
    slots = [0] * workers
    retry_slots = [0] * REACHABILITY_RETRY_LIMIT
    retries = []
    renewals = []
    attempts = [0] * size
    legacy = TelemetryOrchestrator()
    legacy._offline_fast_probe_next_at.clear()
    legacy._offline_fast_probe_failures.clear()
    events = []
    samples = [[] for _ in range(size)]
    timeouts = skipped = 0
    for device in range(size):
        key = ("tenant-default", str(device), DOMAIN)
        phase = int(digest(key)[:12], 16) % PERIOD if fabric else 0
        events.append((phase * 1000, device, 0))
    heapify(events)
    while events or retries or renewals:
        # Select oldest eligible work at the next free worker. A retry must
        # also have one of the retry slots. Preserve due time for missed ticks.
        queue = min((q for q in (events, retries, renewals) if q), key=lambda q: (
            max(slots[0], q[0][0], retry_slots[0] if q is retries else 0),
            q[0][0] - (REACHABILITY_REFRESH_LEAD_SECONDS * 1000 if q is renewals else 0),
            q[0][1],
        ))
        retry = queue is retries
        due, device, failures = heappop(queue)
        start = max(due, heappop(slots), retry_slots[0] if retry else 0)
        if start >= WINDOW * 1000:
            break
        slow = device % 20 == offset
        skipped_offline = slow and not fabric and not legacy._should_probe_fast_device( {"id": str(device), "status": "offline"}, now_monotonic=start / 1000,)
        end = start if skipped_offline else start + (8000 if slow else 20)
        heappush(slots, end)
        if retry:
            heappop(retry_slots)
            heappush(retry_slots, end)
        if slow and not skipped_offline:
            attempts[device] += 1
            timeouts += 1
            if not fabric:
                legacy._record_fast_probe_completed(str(device), reachable=False, now_monotonic=end / 1000)
        elif not slow and end <= WINDOW * 1000:
            samples[device].append(end)
        if fabric:
            plan = dict(interval_seconds=PERIOD, failures=failures,  next_due_at=EPOCH + timedelta(milliseconds=due),  attempt_id=f"{device}-{due}")
            following, count, missed = next_slot( plan, EPOCH + timedelta(milliseconds=end), "failed" if slow else "success",)
            skipped += missed
            target = retries if reserve and count else renewals if refresh and not count else events
            heappush(target, (round((following - EPOCH).total_seconds() * 1000), device, count))
        elif not events:
            following = max(slots) + PERIOD * 1000
            events = [(following, i, 0) for i in range(size)]
    healthy = [rows for i, rows in enumerate(samples) if i % 20 != offset]
    if not all(len(rows) >= 2 for rows in healthy):
        raise RuntimeError("Insufficient healthy samples to compare intervals")
    gaps = sorted(b - a for rows in healthy for a, b in zip(rows, rows[1:]))
    later = [b - a for rows in healthy for a, b in zip(rows, rows[1:]) if a >= 300_000]
    mode = "refresh" if refresh else "fabric" if reserve else "uncapped"
    return dict(devices=size, mode=mode if fabric else "round", workers=workers,
                minimum_fault_attempts=min(attempts[offset::20]),
                healthy=len(healthy), minimum_samples=min(map(len, healthy)),
                healthy_samples=sum(map(len, healthy)), timeout_attempts=timeouts,
                latest_first_ms=max(rows[0] for rows in healthy),
                max_gap_after_5min_ms=max(later, default=None),
                over_two_periods=sum(gap > 2 * PERIOD * 1000 for gap in gaps),
                gap_p95_ms=gaps[math.ceil(.95 * len(gaps)) - 1],
                gap_p99_ms=gaps[math.ceil(.99 * len(gaps)) - 1],
                max_gap_ms=max(gaps), missed_slots=skipped if fabric else None)
if __name__ == "__main__":
    for size in (300, 1000, 3000):
        for fabric, reserve in ((False, False), (True, False), (True, True)):
            print(json.dumps(simulate(size, fabric, reserve)))
        for refresh in (False, True):
            print(json.dumps(simulate(size, True, workers=WORKERS, refresh=refresh)))
