"""Low-cardinality SNMP collector metrics shared by transport and API layers."""
from __future__ import annotations
from bisect import bisect_left
from collections import Counter
from threading import Lock
from typing import Any, Mapping
_WALK_STATUSES = frozenset({
    "success", "complete_empty", "partial", "timeout", "transport_error",
    "auth_failed", "access_denied", "unsupported", "truncated",
    "invalid_response", "other",
})
_GET_OUTCOMES = frozenset({
    "success", "queue_timeout", "device_timeout", "deadline_exceeded", "security_error",
    "endpoint_quarantined", "admission_unavailable", "owner_lost", "plan_stale",
    "security_blocked", "access_denied", "no_such_oid", "too_big", "invalid_response", "invalid_response_id",
    "transport_error", "internal_error", "other",
})
_QUEUE_OUTCOMES = frozenset({"acquired", "timeout", "cancelled", "error"})
_COVERAGE_STATUSES = frozenset({"verified", "unverified", "mismatch", "partial", "unknown"})
_LATENCY_BOUNDS = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10, 15, 30, 45, 60, 120)

class _Latency:
    """One bin increment per observation. Caller holds the metrics lock."""
    def __init__(self):
        self.bins = [0] * (len(_LATENCY_BOUNDS) + 1)
        self.total = 0.0
    def observe(self, seconds: float) -> None:
        self.bins[bisect_left(_LATENCY_BOUNDS, seconds)] += 1
        self.total += seconds
    def snapshot(self):
        return tuple(self.bins), self.total

def _render_latency(name, help_text, snapshot):
    bins, total = snapshot
    yield f"# HELP {name} {help_text}"
    yield f"# TYPE {name} histogram"
    count = 0
    for bound, size in zip((*_LATENCY_BOUNDS, "+Inf"), bins, strict=True):
        count += size
        yield f'{name}_bucket{{le="{bound}"}} {count}'
    yield f"{name}_sum {total:.12g}"
    yield f"{name}_count {count}"

class SnmpObservability:
    """Process-local aggregate measurements; never retain endpoint/OID labels."""
    def __init__(self) -> None:
        self._lock = Lock()
        self._udp_rtt = _Latency()
        self._permit_wait = _Latency()
        self._batch_get: Counter[str] = Counter()
        self._walk_results: Counter[str] = Counter()
        self._walk_duration_seconds: Counter[str] = Counter()
        self._walk_duration_count: Counter[str] = Counter()
        self._walk_rows = 0
        self._walk_decoded_bytes = 0
        self._walk_truncated = 0
        self._pdu_sent = 0
        self._pdu_retries = 0
        self._walk_fallbacks = 0
        self._cache_hits = 0
        self._cache_misses = 0
        self._read_need_cache_hits = 0
        self._read_need_inflight_hits = 0
        self._read_need_misses = 0
        self._queue_wait_seconds: Counter[str] = Counter()
        self._queue_wait_count: Counter[str] = Counter()
        self._queue_timeouts = 0
        # P1-07 (doc ch.9.1/9.2): interface-coverage observability, counted by
        # coverage_status only -- never per-device, per-ifIndex, or per-OID,
        # so cardinality stays bounded regardless of fleet size.
        self._interface_coverage: Counter[str] = Counter()
    def record_walk( self,  *,  status: str,  duration_ms: float,  rows: int,  decoded_bytes: int,  truncated: bool,) -> None:
        normalized_status = str(status or "other").casefold()
        if normalized_status not in _WALK_STATUSES:
            normalized_status = "other"
        duration_seconds = max(0.0, float(duration_ms or 0.0)) / 1000.0
        with self._lock:
            self._walk_results[normalized_status] += 1
            self._walk_duration_seconds[normalized_status] += duration_seconds
            self._walk_duration_count[normalized_status] += 1
            self._walk_rows += max(0, int(rows))
            self._walk_decoded_bytes += max(0, int(decoded_bytes))
            self._walk_truncated += int(bool(truncated))
    def record_batch_get(self, requested: int, errors: Mapping[str, str]) -> None:
        counts = Counter(code if code in _GET_OUTCOMES else "other" for code in errors.values())
        counts["success"] = requested - len(errors)
        with self._lock:
            self._batch_get.update(counts)
    def record_udp_response(self, seconds: float) -> None:
        with self._lock:
            self._udp_rtt.observe(max(0.0, seconds))
    def record_pdu_sent(self) -> None:
        with self._lock:
            self._pdu_sent += 1
    def record_pdu_retry(self) -> None:
        with self._lock:
            self._pdu_retries += 1
    def record_walk_fallback(self) -> None:
        with self._lock:
            self._walk_fallbacks += 1
    def record_cache_lookup(self, *, hit: bool) -> None:
        with self._lock:
            if hit:
                self._cache_hits += 1
            else:
                self._cache_misses += 1
    def record_read_need_lookup(self, outcome: str) -> None:
        with self._lock:
            if outcome == "cache_hit":
                self._read_need_cache_hits += 1
            elif outcome == "inflight_hit":
                self._read_need_inflight_hits += 1
            else:
                self._read_need_misses += 1
    def record_queue_wait(self, duration_seconds: float, outcome: str) -> None:
        normalized_outcome = str(outcome or "error").casefold()
        if normalized_outcome not in _QUEUE_OUTCOMES:
            normalized_outcome = "error"
        with self._lock:
            elapsed = max(0.0, float(duration_seconds))
            self._queue_wait_seconds[normalized_outcome] += elapsed
            if normalized_outcome == "acquired":
                self._permit_wait.observe(elapsed)
            self._queue_wait_count[normalized_outcome] += 1
            if normalized_outcome == "timeout":
                self._queue_timeouts += 1
    def record_interface_coverage(self, coverage_status: str) -> None:
        """Count one interface-inventory collection round by its coverage
        outcome (doc ch.3.1's verified/unverified/mismatch/partial/unknown).
        Intentionally has no expected/observed-count labels: per-device
        counts belong in structured logs/DB diagnostics (doc ch.9.2), never
        as a high-cardinality metric label.
        """
        normalized = str(coverage_status or "unknown").casefold()
        if normalized not in _COVERAGE_STATUSES:
            normalized = "unknown"
        with self._lock:
            self._interface_coverage[normalized] += 1
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "udp_rtt": self._udp_rtt.snapshot(),
                "permit_wait": self._permit_wait.snapshot(),
                "batch_get": dict(self._batch_get),
                "walk_results": dict(self._walk_results),
                "walk_duration_seconds": dict(self._walk_duration_seconds),
                "walk_duration_count": dict(self._walk_duration_count),
                "walk_rows": self._walk_rows,
                "walk_decoded_bytes": self._walk_decoded_bytes,
                "walk_truncated": self._walk_truncated,
                "pdu_sent": self._pdu_sent,
                "pdu_retries": self._pdu_retries,
                "walk_fallbacks": self._walk_fallbacks,
                "cache_hits": self._cache_hits,
                "cache_misses": self._cache_misses,
                "read_need_cache_hits": self._read_need_cache_hits,
                "read_need_inflight_hits": self._read_need_inflight_hits,
                "read_need_misses": self._read_need_misses,
                "queue_wait_seconds": dict(self._queue_wait_seconds),
                "queue_wait_count": dict(self._queue_wait_count),
                "queue_timeouts": self._queue_timeouts,
                "interface_coverage": dict(self._interface_coverage),
            }
    def reset(self) -> None:
        with self._lock:
            self._udp_rtt = _Latency()
            self._permit_wait = _Latency()
            self._batch_get.clear()
            self._walk_results.clear()
            self._walk_duration_seconds.clear()
            self._walk_duration_count.clear()
            self._walk_rows = 0
            self._walk_decoded_bytes = 0
            self._walk_truncated = 0
            self._pdu_sent = 0
            self._pdu_retries = 0
            self._walk_fallbacks = 0
            self._cache_hits = 0
            self._cache_misses = 0
            self._read_need_cache_hits = 0
            self._read_need_inflight_hits = 0
            self._read_need_misses = 0
            self._queue_wait_seconds.clear()
            self._queue_wait_count.clear()
            self._queue_timeouts = 0
            self._interface_coverage.clear()
SNMP_OBSERVABILITY = SnmpObservability()

def render_snmp_observability_metrics( limiter_snapshot: Mapping[str, Any] | None = None,) -> list[str]:
    """Render bounded Prometheus metrics for the internal metrics endpoint."""
    snapshot = SNMP_OBSERVABILITY.snapshot()
    limiter = limiter_snapshot if isinstance(limiter_snapshot, Mapping) else {}
    lines = [ "# HELP nexora_snmp_walk_results_total Completed SNMP walks by bounded result quality.",  "# TYPE nexora_snmp_walk_results_total counter",]
    for status in sorted(_WALK_STATUSES):
        lines.append( f'nexora_snmp_walk_results_total{{status="{status}"}} '  f'{int(snapshot["walk_results"].get(status, 0))}')
    lines.extend((
        "# HELP nexora_snmp_walk_duration_seconds_sum Aggregate elapsed time for SNMP walks by result quality.",
        "# TYPE nexora_snmp_walk_duration_seconds_sum counter",
        "# HELP nexora_snmp_walk_duration_seconds_count Number of completed SNMP walks by result quality.",
        "# TYPE nexora_snmp_walk_duration_seconds_count counter",
    ))
    for status in sorted(_WALK_STATUSES):
        lines.append( f'nexora_snmp_walk_duration_seconds_sum{{status="{status}"}} '  f'{float(snapshot["walk_duration_seconds"].get(status, 0.0)):.9g}')
        lines.append( f'nexora_snmp_walk_duration_seconds_count{{status="{status}"}} '  f'{int(snapshot["walk_duration_count"].get(status, 0))}')
    lines.extend((  "# HELP nexora_snmp_batch_get_instances_total Unique OID instances per batch job by outcome.",  "# TYPE nexora_snmp_batch_get_instances_total counter", ))
    for outcome in sorted(_GET_OUTCOMES):
        value = snapshot["batch_get"].get(outcome, 0)
        lines.append(f'nexora_snmp_batch_get_instances_total{{outcome="{outcome}"}} {value}')
    lines.extend(_render_latency(  "nexora_snmp_udp_response_seconds",  "Native UDP send to first reply, before decoding. Excludes unanswered requests.",  snapshot["udp_rtt"], ))
    lines.extend(_render_latency(  "nexora_network_access_permit_seconds",  "Queue time of acquired SNMP and probe permits. Excludes rejected waits.",  snapshot["permit_wait"], ))
    scalar_metrics = (
        ("nexora_snmp_walk_rows_total", "Decoded SNMP walk rows.", snapshot["walk_rows"]),
        ("nexora_snmp_walk_decoded_bytes_total", "UTF-8 bytes in decoded OID suffixes and values; excludes BER and transport overhead.", snapshot["walk_decoded_bytes"]),
        ("nexora_snmp_walk_truncated_total", "SNMP walks that reached a configured row limit.", snapshot["walk_truncated"]),
        ("nexora_snmp_pdu_sent_total", "Native SNMP datagrams submitted to UDP, including retries.", snapshot["pdu_sent"]),
        ("nexora_snmp_pdu_retries_total", "SNMP UDP PDU retransmissions after the initial request.", snapshot["pdu_retries"]),
        ("nexora_snmp_walk_fallbacks_total", "SNMP walks that fell back from GETBULK to GETNEXT.", snapshot["walk_fallbacks"]),
        ("nexora_snmp_result_cache_hits_total", "Successful IF-MIB result cache hits.", snapshot["cache_hits"]),
        ("nexora_snmp_result_cache_misses_total", "IF-MIB result cache misses or expirations.", snapshot["cache_misses"]),
        ("nexora_snmp_read_need_cache_hits_total", "Coalesced exact-GET ReadNeed cache hits.", snapshot["read_need_cache_hits"]),
        ("nexora_snmp_read_need_inflight_hits_total", "Coalesced exact-GET ReadNeed in-flight hits.", snapshot["read_need_inflight_hits"]),
        ("nexora_snmp_read_need_misses_total", "Coalesced exact-GET ReadNeed misses.", snapshot["read_need_misses"]),
        ("nexora_network_access_queue_timeouts_total", "SNMP/probe operations that timed out while waiting for a concurrency permit.", snapshot["queue_timeouts"]),
    )
    for name, help_text, value in scalar_metrics:
        lines.extend((f"# HELP {name} {help_text}", f"# TYPE {name} counter", f"{name} {int(value)}"))
    lines.extend((
        "# HELP nexora_network_access_queue_wait_seconds_sum Time waiting for a bounded SNMP/probe concurrency permit.",
        "# TYPE nexora_network_access_queue_wait_seconds_sum counter",
        "# HELP nexora_network_access_queue_wait_seconds_count Number of bounded SNMP/probe concurrency permit waits.",
        "# TYPE nexora_network_access_queue_wait_seconds_count counter",
    ))
    for outcome in sorted(_QUEUE_OUTCOMES):
        labels = f'outcome="{outcome}"'
        lines.append( f"nexora_network_access_queue_wait_seconds_sum{{{labels}}} "  f"{float(snapshot['queue_wait_seconds'].get(outcome, 0.0)):.9g}")
        lines.append( f"nexora_network_access_queue_wait_seconds_count{{{labels}}} "  f"{int(snapshot['queue_wait_count'].get(outcome, 0))}")
    lines.extend((
        "# HELP nexora_network_access_active In-flight bounded SNMP or probe permits held by this process.",
        "# TYPE nexora_network_access_active gauge",
        "# HELP nexora_network_access_limit Configured bounded SNMP or probe concurrency limits.",
        "# TYPE nexora_network_access_limit gauge",
    ))
    for operation, active_key, global_key, device_key in (
        ("snmp", "active_snmp", "snmp_global_limit", "snmp_per_device_limit"),
        ("probe", "active_probes", "probe_global_limit", "probe_per_device_limit"),
    ):
        lines.extend((
            f'nexora_network_access_active{{operation="{operation}"}} '
            f'{int(limiter.get(active_key, 0))}',
            f'nexora_network_access_limit{{operation="{operation}",scope="global"}} '
            f'{int(limiter.get(global_key, 0))}',
            f'nexora_network_access_limit{{operation="{operation}",scope="per_device"}} '
            f'{int(limiter.get(device_key, 0))}',
        ))
    lines.extend((
        "# HELP nexora_snmp_interface_coverage_total Interface-inventory collection rounds by coverage_status (doc ch.3.1).",
        "# TYPE nexora_snmp_interface_coverage_total counter",
    ))
    for status in sorted(_COVERAGE_STATUSES):
        lines.append( f'nexora_snmp_interface_coverage_total{{coverage_status="{status}"}} '  f'{int(snapshot["interface_coverage"].get(status, 0))}')
    return lines
__all__ = ["SNMP_OBSERVABILITY", "SnmpObservability", "render_snmp_observability_metrics"]
