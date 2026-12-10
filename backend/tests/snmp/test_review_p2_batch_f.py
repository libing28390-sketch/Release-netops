"""Regression tests for code review P2 batch F (hardware collection: #9 #10 #11 #14 #15 #16 #36)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from services import snmp_hardware_poller_service as poller
from services import snmp_hardware_probe_service as probe
from services import snmp_hardware_status_service as status_service
from services import snmp_standard_hardware_service as std_hw


# --------------------------------------------------------------------- #36
def test_walk_row_cap_is_configurable_and_bounded(monkeypatch) -> None:
    monkeypatch.delenv("SNMP_HARDWARE_WALK_MAX_ROWS", raising=False)
    assert probe.hardware_walk_max_rows() == 5000
    monkeypatch.setenv("SNMP_HARDWARE_WALK_MAX_ROWS", "20000")
    assert probe.hardware_walk_max_rows() == 20000
    monkeypatch.setenv("SNMP_HARDWARE_WALK_MAX_ROWS", "10")
    assert probe.hardware_walk_max_rows() == 500
    monkeypatch.setenv("SNMP_HARDWARE_WALK_MAX_ROWS", "nope")
    assert probe.hardware_walk_max_rows() == 5000


def test_walk_marks_truncated_tables(monkeypatch) -> None:
    async def full_table(*_args, **_kwargs):
        return [(str(i), "1") for i in range(2000)]

    result = asyncio.run(probe._walk("192.0.2.1", "c", "1.3.6.1.2.1.1", 161, "2c", walk_func=full_table))
    assert result.truncated is True
    assert result.complete is False

    async def small_table(*_args, **_kwargs):
        return [("1", "1")]

    result = asyncio.run(probe._walk("192.0.2.1", "c", "1.3.6.1.2.1.1", 161, "2c", walk_func=small_table))
    assert result.truncated is False
    assert result.complete is True


# --------------------------------------------------------------------- #9
def test_standard_fallback_reports_classes_covered_by_other_sources() -> None:
    async def empty_walk(*_args, **_kwargs):
        return []

    result = asyncio.run(std_hw.probe_standard_mib_hardware(
        "192.0.2.2", "c", 161,
        existing_sensors=[{"component_class": "processor", "quality": "good"}],
        identity={"vendor": "Huawei"},
        walk_func=empty_walk,
    ))
    covered = [
        item for item in result["category_results"]
        if item["component_class"] == "processor"
    ]
    assert covered == [{
        "source_type": std_hw.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
        "component_class": "processor",
        "status": "not_found",
        "coverage_complete": True,
        "reason_code": "covered_by_other_source",
        "reason": covered[0]["reason"],
    }]
    # Classes nobody covers are not reported as covered.
    assert all(
        item["reason_code"] != "covered_by_other_source"
        for item in result["category_results"]
        if item["component_class"] != "processor"
    )


# --------------------------------------------------------------------- #10
class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, rows):
        self.rows = rows
        self.closed = False

    def execute(self, _sql, _params=()):
        return _Rows(self.rows)

    def close(self):
        self.closed = True


def test_policy_excluded_stale_sensor_does_not_make_device_due(monkeypatch) -> None:
    optical_only = [{
        "component_class": "optical_power", "measurement_type": "optical_power_dbm",
        "group_name": "transceiver", "os_key": "vrp",
    }]
    monkeypatch.setattr(poller, "get_db_connection", lambda: _Conn(optical_only))
    device = {"id": "dev-vrp", "platform": "huawei_vrp", "collection_policy_json": None}
    assert poller._device_has_policy_due_sensor(device, datetime.now(timezone.utc)) is False

    with_cpu = optical_only + [{
        "component_class": "processor", "measurement_type": "cpu_usage_percent",
        "group_name": "", "os_key": "vrp",
    }]
    monkeypatch.setattr(poller, "get_db_connection", lambda: _Conn(with_cpu))
    assert poller._device_has_policy_due_sensor(device, datetime.now(timezone.utc)) is True


# --------------------------------------------------------------------- #15
def _psu(**overrides):
    sensor = {
        "component_class": "power_supply_state",
        "measurement_type": "component_state",
        "enabled": True,
        "lifecycle_status": "active",
        "discovery_status": "present",
        "last_quality": "good",
        "last_value": 0,
        "last_success": datetime.now(timezone.utc).isoformat(),
        "metadata": {"collection_version": poller.DISCOVERY_VERSION},
    }
    sensor.update(overrides)
    return sensor


def test_removed_redundant_psu_degrades_status_to_warning(monkeypatch) -> None:
    from services import librenms_source_policy

    monkeypatch.setattr(librenms_source_policy, "is_trusted_hardware_sensor", lambda _sensor: True)
    monkeypatch.delenv("HARDWARE_ALERT_ON_COMPONENT_REMOVED", raising=False)
    removed = _psu(sensor_key="psu-2", discovery_status="not_present", enabled=False, last_quality="missing")
    result = status_service.summarize_hardware_component_statuses([_psu(sensor_key="psu-1"), removed])
    assert result["psu_status"] == "warning"

    monkeypatch.setenv("HARDWARE_ALERT_ON_COMPONENT_REMOVED", "0")
    result = status_service.summarize_hardware_component_statuses([_psu(sensor_key="psu-1"), removed])
    assert result["psu_status"] == "ok"


def test_empty_bay_never_sampled_stays_silent(monkeypatch) -> None:
    from services import librenms_source_policy

    monkeypatch.setattr(librenms_source_policy, "is_trusted_hardware_sensor", lambda _sensor: True)
    empty_bay = _psu(sensor_key="psu-2", discovery_status="not_present", last_success=None, last_quality="missing")
    result = status_service.summarize_hardware_component_statuses([_psu(sensor_key="psu-1"), empty_bay])
    assert result["psu_status"] == "ok"


# --------------------------------------------------------------------- #14
def test_slow_device_does_not_block_other_devices_sampling(monkeypatch) -> None:
    from engine.orchestrator import TelemetryOrchestrator
    from services import background_monitor_service

    calls: list[str] = []
    release = None
    cycles = {"count": 0}

    def fetch_devices(_sql, **_kwargs):
        return [{"id": "slow"}, {"id": "fast"}]

    async def collect_device(device, *, discovery_only, poll_only):
        calls.append(device["id"])
        if device["id"] == "slow":
            await release.wait()
        return {"status": "collected"}

    real_wait = asyncio.wait

    async def short_wait(tasks, timeout=None, **kwargs):
        return await real_wait(tasks, timeout=0.05, **kwargs)

    real_sleep = asyncio.sleep

    async def counting_sleep(seconds):
        cycles["count"] += 1
        if cycles["count"] >= 3:
            raise asyncio.CancelledError
        await real_sleep(0)

    monkeypatch.setattr(background_monitor_service, "_db_quick", fetch_devices)
    monkeypatch.setattr("services.snmp_hardware_poller_service.collect_device_hardware", collect_device)
    monkeypatch.setattr(asyncio, "wait", short_wait)
    monkeypatch.setattr(asyncio, "sleep", counting_sleep)

    async def scenario():
        nonlocal release
        release = asyncio.Event()
        await TelemetryOrchestrator().snmp_hardware_loop()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(scenario())

    assert calls.count("fast") == 3
    assert calls.count("slow") == 1


def test_sampling_concurrency_is_configurable(monkeypatch) -> None:
    import inspect

    from engine import orchestrator

    source = inspect.getsource(orchestrator.TelemetryOrchestrator._run_snmp_hardware_loop)
    assert "SNMP_HARDWARE_SAMPLING_CONCURRENCY" in source


# --------------------------------------------------------------------- #16
def test_capability_metrics_have_no_free_text_reason_label() -> None:
    import inspect

    from api import grafana_metrics

    source = inspect.getsource(grafana_metrics)
    assert '"reason": str(_row_value(row, "reason", 14' not in source
    assert "identity_labels" in source
