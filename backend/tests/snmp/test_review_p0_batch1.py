"""Regression tests for code review P0 batch 1 (#1, #2, #3, #4, #33)."""

from __future__ import annotations

import asyncio
import importlib
from contextlib import asynccontextmanager

import pytest

from services import background_monitor_service as bms
from services import snmp_hardware_poller_service as poller
from services import snmp_hardware_probe_service as probe
from services import snmp_service
from services import snmp_standard_hardware_service as std_hw
from services import librenms_source_policy as policy


# --------------------------------------------------------------------- #1
def test_reachability_timeout_defaults_short_and_is_bounded(monkeypatch) -> None:
    monkeypatch.delenv("SNMP_REACHABILITY_TIMEOUT_SECONDS", raising=False)
    assert bms._snmp_reachability_timeout_seconds() == 3.0
    monkeypatch.setenv("SNMP_REACHABILITY_TIMEOUT_SECONDS", "not-a-number")
    assert bms._snmp_reachability_timeout_seconds() == 3.0
    monkeypatch.setenv("SNMP_REACHABILITY_TIMEOUT_SECONDS", "999")
    assert bms._snmp_reachability_timeout_seconds() == float(bms.SNMP_COLLECTION_TIMEOUT_SECONDS)


def test_reachability_probe_uses_short_snmp_timeout(monkeypatch) -> None:
    monkeypatch.delenv("SNMP_REACHABILITY_TIMEOUT_SECONDS", raising=False)
    seen: dict = {}

    async def fake_get(ip, community, oid, port, timeout=None, version="2c", queue_timeout=None):
        seen["timeout"] = timeout
        seen["queue_timeout"] = queue_timeout
        return "12345"

    monkeypatch.setattr(snmp_service, "_snmp_get", fake_get)
    monkeypatch.setattr(
        bms,
        "resolve_collector_credentials",
        lambda _device: {"snmp": {"configured": True, "community": "public", "version": "2c", "port": 161}},
    )
    reachable, method, _creds, attempted = asyncio.run(
        bms._probe_device_reachability_snmp_first(
            {"id": "d1", "ip_address": "192.0.2.1", "snmp_community": "enc"}
        )
    )
    assert reachable is True and method == "snmp" and attempted is True
    assert seen["timeout"] == 3.0
    assert seen["queue_timeout"] == 3.0


# --------------------------------------------------------------------- #2
class _SlowQueueLimiter:
    """Limiter whose permit wait is longer than the device timeout."""

    def __init__(self, wait: float) -> None:
        self.wait = wait

    @asynccontextmanager
    async def async_snmp(self, *, device=None, port=None, timeout=None):
        await asyncio.sleep(self.wait)
        yield


class _FastClient:
    def __init__(self, _client) -> None:
        pass

    async def get(self, _oid):
        await asyncio.sleep(0.01)
        return "42"

    async def multiget(self, oids):
        await asyncio.sleep(0.01)
        return ["42" for _ in oids]


def test_snmp_get_device_timeout_excludes_queue_wait(monkeypatch) -> None:
    puresnmp = importlib.import_module("puresnmp")
    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _SlowQueueLimiter(0.3))
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *a, **k: object())
    monkeypatch.setattr(puresnmp, "PyWrapper", _FastClient)
    value = asyncio.run(snmp_service._snmp_get("192.0.2.1", "public", "1.3.6.1.2.1.1.3.0", 161, timeout=0.1))
    assert value is not None and "42" in value


def test_snmp_get_many_budget_starts_after_permit(monkeypatch) -> None:
    puresnmp = importlib.import_module("puresnmp")
    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _SlowQueueLimiter(0.3))
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *a, **k: object())
    monkeypatch.setattr(puresnmp, "PyWrapper", _FastClient)
    monkeypatch.setattr(snmp_service, "SNMP_COLLECTION_TIMEOUT_SECONDS", 0.2)
    result = asyncio.run(
        snmp_service._snmp_get_many_versioned("192.0.2.1", "public", ["1.3.6.1.2.1.1.3.0"], 161, "2c")
    )
    assert result.get("1.3.6.1.2.1.1.3.0") is not None


# --------------------------------------------------------------------- #3
def test_b_loop_keeps_maintenance_when_one_device_fails(monkeypatch) -> None:
    from engine.orchestrator import TelemetryOrchestrator

    calls: list[str] = []

    async def fake_slow(device, cycle_tick=0):
        if device["id"] == "bad":
            raise RuntimeError("boom")
        calls.append(device["id"])

    async def fake_sync(function, *args, **kwargs):
        calls.append("lldp-sync")

    monkeypatch.setattr(bms, "_db_quick", lambda *a, **k: [{"id": "bad"}, {"id": "good"}])
    monkeypatch.setattr(bms, "process_device_slow", fake_slow)
    monkeypatch.setattr(bms, "_run_monitoring_sync_work", fake_sync)

    async def run_once() -> None:
        try:
            await asyncio.wait_for(TelemetryOrchestrator().b_loop(), timeout=0.5)
        except asyncio.TimeoutError:
            pass

    asyncio.run(run_once())
    assert "good" in calls
    assert "lldp-sync" in calls


# --------------------------------------------------------------------- #4
def test_standard_fallback_runs_when_rule_probe_raises(monkeypatch) -> None:
    async def fake_read_identity(*_args, **_kwargs):
        return {"sys_object_id": "1.3.6.1.4.1.99999", "sys_descr": "Linux appliance", "sys_name": "fw1"}

    async def fake_resolve_live(**_kwargs):
        return {"status": "identified", "vendor": "Topsec"}, {"os_key": "review_generic_linux", "vendor": "Topsec"}

    async def failing_rule_probe(*_args, **_kwargs):
        raise RuntimeError("rule walk exploded")

    called: dict = {}

    async def fake_std_probe(*_args, **_kwargs):
        called["fallback"] = True
        return {
            "sensors": [{
                "source_type": policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
                "source_id": "standard:host-resources:cpu:1",
                "component_class": "processor",
                "measurement_type": "cpu_usage_percent",
                "index": [1],
                "index_labels": {"index": "1"},
                "oid": std_hw.OID_HR_PROCESSOR_LOAD,
                "unit": "percent", "scale": 1.0, "offset": 0.0,
                "states": {}, "thresholds": {},
                "metadata": {
                    "source_type": policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
                    "source_commit": policy.PINNED_LIBRENMS_COMMIT,
                    "source_path": "mibs/HOST-RESOURCES-MIB",
                    "mib_source_files": ["mibs/HOST-RESOURCES-MIB"],
                },
                "sensor_name": "Processor 1", "entity_name": "Processor 1", "group_name": "processor",
                "presence_status": "present", "value": 31.0, "raw_value": "31", "quality": "good",
            }],
            "category_results": [{
                "source_type": policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
                "component_class": "processor", "status": "success", "coverage_complete": True,
            }],
        }

    monkeypatch.setattr(poller, "_read_system_identity", fake_read_identity)
    monkeypatch.setattr(poller, "_resolve_identity_and_rule_live", fake_resolve_live)
    monkeypatch.setattr(probe, "probe_librenms_hardware", failing_rule_probe)
    monkeypatch.setattr(std_hw, "probe_standard_mib_hardware", fake_std_probe)
    monkeypatch.setattr(poller, "_allows_wireless_discovery", lambda *_a, **_k: False, raising=False)

    result = asyncio.run(poller._discover_device(
        device={"id": "dev-review-4", "vendor": "Topsec"},
        ip="192.0.2.10", community="public", port=161, version="2c", persist=False,
    ))
    assert called.get("fallback") is True
    assert result["sensor_count"] == 1


# --------------------------------------------------------------------- #33
class _FakeCursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeConnection:
    def __init__(self, insert_row, existing_row):
        self.insert_row = insert_row
        self.existing_row = existing_row
        self.statements: list[str] = []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if "INSERT INTO alert_events" in sql:
            return _FakeCursor(self.insert_row)
        return _FakeCursor(self.existing_row)


def test_create_alert_event_uses_conflict_guard_and_reports_existing() -> None:
    conn = _FakeConnection(insert_row=None, existing_row={"created_at": "2026-12-09T01:00:00+00:00"})
    alert_id, created_at = bms._create_alert_event(
        "dev_offline:d1", "critical", "Device Offline", "msg", "d1", connection=conn,
    )
    assert alert_id is None
    assert created_at == "2026-12-09T01:00:00+00:00"
    assert "ON CONFLICT (dedupe_key) WHERE resolved_at IS NULL DO NOTHING" in conn.statements[0]


def test_create_alert_event_returns_new_id_when_inserted() -> None:
    conn = _FakeConnection(insert_row={"id": "x"}, existing_row=None)
    alert_id, _created = bms._create_alert_event("k", "major", "t", "m", "d1", connection=conn)
    assert alert_id is not None


def test_create_alert_event_requires_transaction_connection() -> None:
    with pytest.raises(ValueError):
        bms._create_alert_event("k", "major", "t", "m", "d1", connection=None)


def test_migration_0371_creates_partial_unique_index() -> None:
    migration = importlib.import_module("database.migrations.m0371_alert_events_single_open_lifecycle")
    executed: list[str] = []

    class Cursor:
        def execute(self, sql, params=()):
            executed.append(" ".join(sql.split()))

    migration.upgrade(Cursor(), True)
    assert migration.VERSION == 371
    assert any("ROW_NUMBER() OVER" in sql and "rn > 1" in sql for sql in executed)
    assert any(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_alert_events_open_dedupe_key" in sql
        and "WHERE resolved_at IS NULL" in sql
        for sql in executed
    )
