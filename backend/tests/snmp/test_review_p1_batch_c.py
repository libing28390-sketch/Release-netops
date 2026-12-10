"""Regression tests for review P1 batch C (#20 #23 #43)."""
from __future__ import annotations

import time

import pytest

from collectors.telemetry import server
from collectors.telemetry.normalizer import mapping_allowed_by_path_filters, path_filters_match
from services import background_monitor_service as monitor
from services import telemetry_alert_service as alerts


# ── #20 series TTL eviction ───────────────────────────────────────────────

class _Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def _line(name: str) -> str:
    return f'nexora_telemetry_test{{series="{name}"}} 1 {int(time.time() * 1000)}'


def _state(monkeypatch, *, limit: int) -> tuple[server.ReceiverState, _Clock]:
    clock = _Clock()
    monkeypatch.setattr(server.time, "monotonic", clock)
    monkeypatch.delenv("TELEMETRY_SERIES_TTL_SECONDS", raising=False)
    state = server.ReceiverState()
    state.limits = {"series": float(limit), "samples_per_second": 100000.0}
    state.global_sample_tokens = 100000.0
    return state, clock


def test_p1c_20_idle_series_are_evicted_and_free_the_budget(monkeypatch):
    state, clock = _state(monkeypatch, limit=2)
    sub = {"id": "sub-1", "interval_seconds": 5}

    assert len(state.accept_samples(sub, [_line("a"), _line("b")])) == 2
    clock.now += 5
    assert state.accept_samples(sub, [_line("c")]) == []  # budget full, nothing idle yet
    assert state.subscription_stats["sub-1"]["error_code"] == "SERIES_LIMIT_EXCEEDED"

    clock.now += server._series_ttl_seconds(5) + 1
    assert len(state.accept_samples(sub, [_line("c")])) == 1
    assert state.series_evicted_total == 2
    assert len(state.global_series) == 1
    assert state.subscription_stats["sub-1"]["active_series"] == 1
    metrics = "\n".join(state.prometheus_series_budget_metrics())
    assert "nexora_telemetry_receiver_active_series 1" in metrics
    assert "nexora_telemetry_receiver_series_limit 2" in metrics
    assert "nexora_telemetry_receiver_series_evicted_total 2" in metrics
    assert "nexora_telemetry_receiver_series_limited_samples_total 1" in metrics


def test_p1c_20_active_series_are_kept(monkeypatch):
    state, clock = _state(monkeypatch, limit=10)
    sub = {"id": "sub-1", "interval_seconds": 5}
    ttl = server._series_ttl_seconds(5)
    state.accept_samples(sub, [_line("a"), _line("b")])
    for _ in range(3):
        clock.now += ttl * 0.6
        state.accept_samples(sub, [_line("a")])  # a keeps reporting, b goes quiet
    assert state.series_evicted_total == 1
    assert len(state.global_series) == 1


def test_p1c_20_ttl_scales_with_interval_and_env(monkeypatch):
    monkeypatch.delenv("TELEMETRY_SERIES_TTL_SECONDS", raising=False)
    assert server._series_ttl_seconds(5) == 600
    assert server._series_ttl_seconds(300) == 3000
    monkeypatch.setenv("TELEMETRY_SERIES_TTL_SECONDS", "900")
    assert server._series_ttl_seconds(5) == 900


def test_p1c_20_removed_subscription_keeps_series_owned_by_another(monkeypatch):
    state, _clock = _state(monkeypatch, limit=10)
    shared = _line("shared")
    state.accept_samples({"id": "sub-1", "interval_seconds": 5}, [shared, _line("only-1")])
    state.accept_samples({"id": "sub-2", "interval_seconds": 5}, [shared])
    monkeypatch.setattr(state, "reload_config", lambda: None)
    state.config = {"sources": [{"subscriptions": [{"id": "sub-2", "interval_seconds": 5}]}]}

    state.status_snapshot()

    assert "sub-1" not in state.series_by_subscription
    assert len(state.global_series) == 1  # only-1 forgotten, shared kept for sub-2
    assert len(state.series_by_subscription["sub-2"]) == 1


# ── #43 one path matching rule ────────────────────────────────────────────

@pytest.mark.parametrize("filters, received, expected", [
    ([], "anything", True),
    (["/Cisco-IOS-XE-process-cpu-oper:cpu-usage/cpu-utilization"], "cisco-ios-xe-process-cpu-oper:cpu-usage/cpu-utilization/", True),
    (["/ifm/interfaces/interface[name='GE1/0/1']/state"], "ifm/interfaces/interface/state", True),
    (["huawei-cpu:cpu|huawei-mem:mem"], "/Huawei-Mem:mem", True),
    (["huawei-cpu:cpu"], "huawei-mem:mem", False),
])
def test_p1c_43_path_filters_match(filters, received, expected):
    assert path_filters_match(filters, received) is expected


def test_p1c_43_control_plane_and_receiver_agree():
    mapping = {"source_path": "/Huawei-CPU:cpu|huawei-mem:mem", "metric": "x"}
    filters = ["HUAWEI-MEM:mem/"]
    assert mapping_allowed_by_path_filters(mapping, filters)
    assert not mapping_allowed_by_path_filters({"source_path": "other:path"}, filters)
    assert mapping_allowed_by_path_filters({"source_path": "", "source_paths": ["/huawei-mem:mem"]}, filters)

    source = {"subscriptions": [
        {"id": "s1", "enabled": True, "path_filters": filters},
        {"id": "s2", "enabled": True, "path_filters": ["other:path"]},
        {"id": "s3", "enabled": False, "path_filters": []},
    ]}
    assert [item["id"] for item in server._source_subscriptions(source, "/huawei-mem:mem")] == ["s1"]


# ── #23 Telemetry alerts: quality, stale, SNMP dedupe ─────────────────────

def _run_alerts(monkeypatch, *, vm, open_keys=(), snmp=None, reachable=True, defer="1"):
    calls: list[dict] = []
    monkeypatch.setenv("TELEMETRY_ALERT_DEFER_TO_SNMP", defer)
    queries: list[str] = []

    def fake_query(promql, base_url=None):
        queries.append(promql)
        for spec in alerts._METRIC_SPECS:
            if spec["promql"] == promql:
                return reachable, dict(vm.get(spec["kind"], {}))
        return reachable, {}

    monkeypatch.setattr(alerts, "_query_vm_instant", fake_query)
    monkeypatch.setattr(alerts, "_load_devices_by_id", lambda ids: {
        device_id: {"id": device_id, "hostname": device_id, "ip_address": "192.0.2.1"} for device_id in ids
    })
    monkeypatch.setattr(alerts, "_load_snmp_metric_presence", lambda ids: dict(snmp or {}))
    monkeypatch.setattr(monitor, "open_alerts", {key: "2026-12-09 15:00:00" for key in open_keys})
    monkeypatch.setattr(monitor, "resolve_alert_rule", lambda *_a, **_k: {"threshold": 85, "severity": "major"})
    monkeypatch.setattr(
        monitor, "set_alert_state",
        lambda key, active, *args, **kwargs: calls.append({"key": key, "active": active, **kwargs}),
    )
    result = alerts.evaluate_telemetry_alerts(base_url="http://vm.invalid")
    return result, calls, queries


def test_p1c_23_queries_only_good_quality_non_simulated_samples():
    for spec in alerts._METRIC_SPECS:
        assert 'quality="good"' in spec["promql"]
        assert 'simulated!="true"' in spec["promql"]


def test_p1c_23_open_alert_without_fresh_data_is_resolved_as_stale(monkeypatch):
    result, calls, _ = _run_alerts(monkeypatch, vm={}, open_keys=["cpu_high:telemetry:dev-x"])
    assert result["alerts_stale_resolved"] == 1
    assert calls == [{
        "key": "cpu_high:telemetry:dev-x", "active": False, "ip_address": "192.0.2.1",
        "status": "resolved", "rule": {"threshold": 85, "severity": "major"},
        "notify": False, "source": "telemetry_monitor",
    }]


def test_p1c_23_vm_unreachable_never_resolves(monkeypatch):
    result, calls, _ = _run_alerts(monkeypatch, vm={}, open_keys=["cpu_high:telemetry:dev-x"], reachable=False)
    assert result["vm_available"] is False
    assert calls == []


def test_p1c_23_snmp_value_takes_priority_and_closes_telemetry_alert(monkeypatch):
    result, calls, _ = _run_alerts(
        monkeypatch,
        vm={"cpu": {"dev-y": 97.0}, "memory": {"dev-z": 90.0}},
        open_keys=["cpu_high:telemetry:dev-y"],
        snmp={"dev-y": {"cpu_usage_max": 96.0}, "dev-z": {"memory_usage_max": None}},
    )
    by_key = {call["key"]: call for call in calls}
    assert by_key["cpu_high:telemetry:dev-y"]["active"] is False
    assert by_key["cpu_high:telemetry:dev-y"]["notify"] is False
    assert by_key["mem_high:telemetry:dev-z"]["active"] is True  # no SNMP value: Telemetry alerts
    assert result["deferred_to_snmp"] == 1


def test_p1c_23_defer_can_be_disabled(monkeypatch):
    _result, calls, _ = _run_alerts(
        monkeypatch, vm={"cpu": {"dev-y": 97.0}}, snmp={"dev-y": {"cpu_usage_max": 96.0}}, defer="0",
    )
    assert [(c["key"], c["active"]) for c in calls] == [("cpu_high:telemetry:dev-y", True)]
