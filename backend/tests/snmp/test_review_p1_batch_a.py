"""Regression tests for review P1 batch A (#5 #6 #12 #13 #32 #34)."""
from __future__ import annotations

import asyncio
import contextvars
import threading
from unittest.mock import AsyncMock

import psycopg2.pool
import pytest

from database import core as db_core
from engine.orchestrator import TelemetryOrchestrator
from services import background_monitor_service as monitor


def _device(**overrides) -> dict:
    device = {
        "id": "p1a-device",
        "hostname": "p1a-sw",
        "ip_address": "192.0.2.50",
        "status": "online",
        "cpu_history": "[]",
        "memory_history": "[]",
        "platform": "cisco_ios",
        "role": "access",
        "model": "",
        "version": "",
    }
    device.update(overrides)
    return device


class _SideEffects:
    def __init__(self, monkeypatch, *, update_result=None, update_error=None):
        self.db_calls: list[tuple[str, tuple, dict]] = []
        self.tags: list[tuple] = []
        self.reachability_alerts: list[dict] = []
        self.protocol_offline: list[tuple] = []
        self.syncs: list[tuple] = []
        self.records: list[tuple[tuple, dict]] = []

        def fake_db(sql, params=(), **kwargs):
            self.db_calls.append((sql, params, kwargs))
            if "UPDATE devices" in sql:
                if update_error is not None:
                    raise update_error
                return update_result
            return None

        monkeypatch.setattr(monitor, "_db_quick", fake_db)
        monkeypatch.setattr(monitor, "_sync_device_status_tag", lambda *args: self.tags.append(args))
        monkeypatch.setattr(
            monitor, "_set_device_reachability_alert",
            lambda *args, **kwargs: self.reachability_alerts.append(kwargs),
        )
        monkeypatch.setattr(
            monitor, "_set_protocol_alerts_for_device_offline",
            lambda *args: self.protocol_offline.append(args),
        )
        monkeypatch.setattr(monitor, "_schedule_monitoring_target_sync", lambda *args: self.syncs.append(args))
        monkeypatch.setattr(
            monitor, "record_collection_result",
            lambda *args, **kwargs: self.records.append((args, kwargs)),
        )

    def status_updates(self):
        return [call for call in self.db_calls if "UPDATE devices" in call[0]]


# ── #34 compare-and-set status ────────────────────────────────────────────

def test_p1a_34_status_transition_is_compare_and_set_and_committed(monkeypatch):
    effects = _SideEffects(monkeypatch, update_result={"id": "p1a-device"})

    assert monitor._transition_device_status("p1a-device", "online", "offline") is True

    sql, params, kwargs = effects.status_updates()[0]
    assert "IS NOT DISTINCT FROM ?" in sql and "RETURNING id" in sql
    assert params == ("offline", "p1a-device", "offline", "online")
    assert kwargs == {"fetch": True, "commit": True}


def test_p1a_34_lost_status_race_skips_alerts_tags_and_sync(monkeypatch):
    effects = _SideEffects(monkeypatch, update_result=None)
    monkeypatch.setattr(
        monitor, "_probe_device_reachability_snmp_first",
        AsyncMock(return_value=(False, "unreachable", None, False)),
    )

    reachable = asyncio.run(monitor.process_device_fast(_device()))

    assert reachable is False
    assert len(effects.status_updates()) == 1
    assert effects.tags == []
    assert effects.reachability_alerts == []
    assert effects.protocol_offline == []
    assert effects.syncs == []


def test_p1a_34_won_status_race_emits_transition_side_effects_once(monkeypatch):
    effects = _SideEffects(monkeypatch, update_result={"id": "p1a-device"})
    monkeypatch.setattr(
        monitor, "_probe_device_reachability_snmp_first",
        AsyncMock(return_value=(True, "icmp", None, False)),
    )

    reachable = asyncio.run(monitor.process_device_fast(_device(status="offline")))

    assert reachable is True
    assert effects.tags == [("p1a-device", "online")]
    assert effects.reachability_alerts == [{"reachable": True}]
    # P1 #39: offline<->online keeps the same scrape targets, no recompile.
    assert effects.syncs == []


# ── #13 internal errors are not "device offline" ──────────────────────────

def test_p1a_13_internal_probe_error_keeps_status_and_returns_none(monkeypatch):
    effects = _SideEffects(monkeypatch)
    monkeypatch.setattr(
        monitor, "_probe_device_reachability_snmp_first",
        AsyncMock(side_effect=TimeoutError("limiter queue timeout")),
    )

    reachable = asyncio.run(monitor.process_device_fast(_device()))

    assert reachable is None
    assert effects.status_updates() == []
    assert effects.reachability_alerts == [] and effects.protocol_offline == []
    _args, kwargs = effects.records[-1]
    assert kwargs["error_code"] == "internal_error"
    assert kwargs["source"] == "nexora_internal"


def test_p1a_13_failed_status_write_does_not_raise_or_alert(monkeypatch):
    effects = _SideEffects(monkeypatch, update_error=RuntimeError("db down"))
    monkeypatch.setattr(
        monitor, "_probe_device_reachability_snmp_first",
        AsyncMock(return_value=(False, "unreachable", None, False)),
    )

    reachable = asyncio.run(monitor.process_device_fast(_device()))

    assert reachable is False
    assert effects.reachability_alerts == []
    assert effects.syncs == []


def test_p1a_13_a_loop_does_not_count_internal_error_as_probe_failure(monkeypatch):
    orchestrator = TelemetryOrchestrator()
    orchestrator._offline_fast_probe_next_at = {}
    orchestrator._offline_fast_probe_failures = {}
    monkeypatch.setattr(monitor, "_db_quick", lambda *_a, **_k: [{"id": "dev-x", "ip_address": "192.0.2.9", "status": "offline"}])
    monkeypatch.setattr(monitor, "process_device_fast", AsyncMock(return_value=None))

    async def stop(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(orchestrator.a_loop())

    assert "dev-x" not in orchestrator._offline_fast_probe_failures
    assert "dev-x" not in orchestrator._offline_fast_probe_next_at


# ── #6 the 60s loop never writes status ───────────────────────────────────

@pytest.mark.parametrize("probe", [
    AsyncMock(return_value=(False, "unreachable", None, False)),
    AsyncMock(side_effect=TimeoutError("limiter queue timeout")),
])
def test_p1a_6_slow_loop_leaves_status_to_reachability_loop(monkeypatch, probe):
    effects = _SideEffects(monkeypatch)
    monkeypatch.setattr(monitor, "_get_semaphore", lambda: asyncio.Semaphore(2))
    monkeypatch.setattr(monitor, "_probe_device_reachability_snmp_first", probe)

    asyncio.run(monitor._process_device_raw(_device(), cycle_tick=0))

    assert effects.status_updates() == []
    assert effects.tags == []
    assert effects.reachability_alerts == [] and effects.protocol_offline == []
    assert effects.syncs == []


def test_p1a_6_slow_loop_skips_missing_management_ip_without_status_write(monkeypatch):
    effects = _SideEffects(monkeypatch)
    monkeypatch.setattr(monitor, "_get_semaphore", lambda: asyncio.Semaphore(2))
    probe = AsyncMock()
    monkeypatch.setattr(monitor, "_probe_device_reachability_snmp_first", probe)

    asyncio.run(monitor._process_device_raw(_device(ip_address=""), cycle_tick=0))

    probe.assert_not_awaited()
    assert effects.status_updates() == []


# ── #5 cross-process lease for the collection loops ──────────────────────

class _FakeLease:
    def __init__(self, heartbeats):
        self._heartbeats = list(heartbeats)
        self.released = 0

    def heartbeat(self):
        return self._heartbeats.pop(0) if self._heartbeats else False

    def release(self):
        self.released += 1
        return True


def test_p1a_5_loops_start_only_with_lease_and_stop_before_it_expires(monkeypatch):
    monkeypatch.setenv("TELEMETRY_LOOPS_LEASE_SECONDS", "30")  # renew 10s, margin 5s
    lease = _FakeLease([True, False, False, False, False])
    acquire_calls = []

    def fake_acquire(name, seconds):
        acquire_calls.append((name, seconds))
        if len(acquire_calls) == 1:
            return None  # another process holds it
        if len(acquire_calls) == 2:
            return lease
        raise asyncio.CancelledError

    monkeypatch.setattr("core.scheduler_lock.acquire_scheduler_lock", fake_acquire)
    orchestrator = TelemetryOrchestrator()
    clock = {"now": 1000.0}
    monkeypatch.setattr(orchestrator, "_clock", lambda: clock["now"])
    events: list[tuple[str, float]] = []
    monkeypatch.setattr(orchestrator, "_start_worker_loops", lambda: events.append(("start", clock["now"])))
    monkeypatch.setattr(orchestrator, "_stop_worker_loops", lambda: events.append(("stop", clock["now"])))

    real_sleep = asyncio.sleep

    async def fake_sleep(seconds):
        clock["now"] += seconds
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(orchestrator._leader_loop())

    assert [name for name, _ in acquire_calls] == ["telemetry_orchestrator_loops"] * 3
    assert acquire_calls[0][1] == 30
    assert [kind for kind, _ in events] == ["start", "stop"]
    started, stopped = events[0][1], events[1][1]
    # one successful renewal at +10s, then failures; stop once 25s (30 - 5) passed
    assert 25 <= stopped - (started + 10) < 30
    assert lease.released == 1
    assert orchestrator._loops_lease is None


def test_p1a_5_stop_loops_releases_held_lease(monkeypatch):
    orchestrator = TelemetryOrchestrator()
    lease = _FakeLease([])
    orchestrator._loops_lease = lease
    orchestrator.leader_task = None
    orchestrator.stop_loops()
    assert lease.released == 1
    assert orchestrator._loops_lease is None


def test_p1a_5_lease_can_be_disabled_for_single_process_dev(monkeypatch):
    monkeypatch.setenv("TELEMETRY_LOOPS_REQUIRE_LEASE", "0")
    orchestrator = TelemetryOrchestrator()
    started = []
    monkeypatch.setattr(orchestrator, "_start_worker_loops", lambda: started.append(True))
    orchestrator.leader_task = None
    orchestrator.start_loops()
    assert started == [True]
    assert orchestrator.leader_task is None


# ── #32 background DB connection budget ──────────────────────────────────

def test_p1a_32_background_budget_caps_background_but_not_web(monkeypatch):
    monkeypatch.setattr(db_core, "_background_db_permits", threading.BoundedSemaphore(1))
    monkeypatch.setattr(db_core, "_BACKGROUND_ACQUIRE_TIMEOUT", 0.05)
    monkeypatch.setattr(db_core, "_background_db_active", 0)

    def background_work():
        db_core.mark_background_db_context()
        assert db_core._acquire_background_db_permit() is True
        with pytest.raises(psycopg2.pool.PoolError):
            db_core._acquire_background_db_permit()
        assert db_core.get_background_db_budget_snapshot()["active_connections"] == 1
        db_core._release_background_db_permit()
        assert db_core._acquire_background_db_permit() is True
        db_core._release_background_db_permit()

    contextvars.copy_context().run(background_work)
    # Web context is never limited and never takes a permit.
    assert contextvars.copy_context().run(db_core._acquire_background_db_permit) is False
    assert db_core.get_background_db_budget_snapshot()["active_connections"] == 0


def test_p1a_32_background_context_propagates_to_worker_threads(monkeypatch):
    seen = []

    async def scenario():
        db_core.mark_background_db_context()
        await asyncio.to_thread(lambda: seen.append(db_core._DB_POOL_PURPOSE.get()))

    asyncio.run(scenario())
    assert seen == ["background"]
    assert db_core._DB_POOL_PURPOSE.get() == "web"


# ── #12 credential resolution off the event loop ─────────────────────────

def test_p1a_12_hardware_credential_lookup_runs_off_event_loop(monkeypatch):
    from services import snmp_hardware_poller_service as poller

    loop_thread = threading.get_ident()
    seen = []

    def fake_resolve(_device):
        seen.append(threading.get_ident())
        raise RuntimeError("vault unavailable")

    monkeypatch.setattr("services.vault_service.resolve_collector_credentials", fake_resolve)
    result = asyncio.run(poller.inspect_librenms_hardware_rules({"id": "dev-hw", "ip_address": "192.0.2.3"}))

    assert result["status"] == "credential_error"
    assert seen and seen[0] != loop_thread


# ── #34 import identity keeps concurrent / operator values ───────────────

class _ImportCursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def _run_import_identity(monkeypatch, *, device, asset, item_extra=None, concurrent_edit=None):
    from services import snmp_import_identification_service as importer

    state = {"device": dict(device), "asset": dict(asset)}
    writes: list[tuple[str, tuple]] = []
    persisted: dict = {}

    class Conn:
        def execute(self, statement, params=()):
            sql = " ".join(str(statement).split()).casefold()
            if "select * from devices" in sql:
                return _ImportCursor([dict(state["device"])])
            if sql.startswith("select vendor, platform from devices"):
                return _ImportCursor([{k: state["device"][k] for k in ("vendor", "platform")}])
            if sql.startswith("select model, version from devices"):
                return _ImportCursor([{k: state["device"].get(k, "") for k in ("model", "version")}])
            if sql.startswith("select model from physical_assets"):
                return _ImportCursor([{"model": state["asset"]["model"]}])
            if sql.startswith("select vendor, platform from physical_assets"):
                return _ImportCursor([{k: state["asset"][k] for k in ("vendor", "platform")}])
            if sql.startswith("update devices") or sql.startswith("update physical_assets"):
                writes.append((sql, tuple(params)))
            return _ImportCursor([])

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(importer, "get_db_connection", lambda: Conn())
    monkeypatch.setattr(importer, "_resolve_probe_settings", lambda *_a, **_k: ({
        "server": device["ip_address"], "port": 161, "version": "2c", "community": "test"
    }, None))
    monkeypatch.setattr(importer, "_read_identity", lambda *_a, **_k: asyncio.sleep(0, result={
        "sys_object_id": ".1.3.6.1.4.1.9.1.1", "sys_descr": "Cisco IOS", "sys_name": "p1a-34",
        "sys_contact": "", "sys_location": "",
    }))
    monkeypatch.setattr(importer, "_sync_hostname_from_sys_name", lambda *_a: {
        "status": "synced", "hostname": "p1a-34", "error": ""
    })
    monkeypatch.setattr(importer, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(importer, "identity_snmp_probe_plan", lambda *_a, **_k: [{
        "field": "snmp_get", "oid": "1.3.6.1.4.1.9.1.1"
    }])
    monkeypatch.setattr(importer, "resolve_snmp_vendor_identity", lambda *_a, **_k: {
        "status": "identified", "vendor": "Cisco", "platform": "ios", "os_key": "cisco_ios",
        "model": "", "software_version": "17.9", "source": "librenms", "reason": "test",
    })
    monkeypatch.setattr(
        importer, "_persist_import_identity_discovery",
        lambda *_a, **kwargs: persisted.update(kwargs),
    )
    monkeypatch.setattr(importer, "_snmp_auth_from_settings", lambda _settings: ("test", "2c"))

    async def live_probe(**_kwargs):
        # The operator edits the record while the device is being probed.
        if concurrent_edit:
            concurrent_edit(state)
        await asyncio.sleep(0)
        return {"vendor": "Cisco", "platform": "ios", "os_key": "cisco_ios"}

    live_probe.__module__ = "services.snmp_discovery_service"
    monkeypatch.setattr(importer, "_resolve_live_librenms_rule", live_probe)

    item = {"device_id": device["id"], "snmp_configured": True, "declared_model": "C9300-48P"}
    item.update(item_extra or {})
    result = asyncio.run(importer._identify_imported_device_core(item, asyncio.Semaphore(1)))
    return result, writes, persisted, state


def _device_update(writes):
    sql, params = next(w for w in writes if w[0].startswith("update devices"))
    return dict(zip(("vendor", "platform", "model", "version"), params[:4]))


def _asset_update(writes):
    match = [w for w in writes if w[0].startswith("update physical_assets")]
    if not match:
        return {}
    sql, params = match[0]
    fields = [part.split("=")[0].strip() for part in sql.split(" set ", 1)[1].split(" where ")[0].split(",")]
    return dict(zip(fields, params))


def test_p1a_34_vendor_and_platform_edited_during_probe_are_kept(monkeypatch):
    device = {"id": "dev-34a", "ip_address": "192.0.2.34", "vendor": "", "platform": "ios",
              "model": "", "version": "", "asset_id": "asset-34a"}
    asset = {"vendor": "", "platform": "ios", "model": ""}

    def edit(state):
        state["device"].update(vendor="Huawei", platform="huawei_vrp")

    result, writes, persisted, _state = _run_import_identity(
        monkeypatch, device=device, asset=asset,
        item_extra={"declared_vendor": "", "declared_platform": ""}, concurrent_edit=edit,
    )

    assert result["status"] == "identified"
    written = _device_update(writes)
    assert written["vendor"] == "Huawei"
    assert written["platform"] == "huawei_vrp"
    diffs = {(d["table"], d["field"]): d for d in result["identity_differences"]}
    assert diffs[("devices", "vendor")]["kept"] == "Huawei"
    assert diffs[("devices", "vendor")]["snmp_detected"] == "Cisco"
    assert ("devices", "platform") in diffs
    assert persisted["identity_differences"] == result["identity_differences"]


def test_p1a_34_import_default_platform_is_still_replaced_without_concurrent_edit(monkeypatch):
    device = {"id": "dev-34b", "ip_address": "192.0.2.35", "vendor": "Cisco", "platform": "default_platform",
              "model": "", "version": "", "asset_id": "asset-34b"}
    asset = {"vendor": "Cisco", "platform": "default_platform", "model": ""}

    result, writes, _persisted, _state = _run_import_identity(
        monkeypatch, device=device, asset=asset,
        item_extra={"declared_vendor": "Cisco", "declared_platform": ""},
    )

    written = _device_update(writes)
    assert written["platform"] != "default_platform"
    asset_written = _asset_update(writes)
    assert asset_written["platform"] == written["platform"]
    assert not [d for d in result["identity_differences"] if d["field"] == "platform"]


def test_p1a_34_asset_page_value_is_not_overwritten_by_device_value(monkeypatch):
    device = {"id": "dev-34c", "ip_address": "192.0.2.36", "vendor": "Cisco", "platform": "ios",
              "model": "", "version": "", "asset_id": "asset-34c"}
    asset = {"vendor": "", "platform": "asset-chosen-platform", "model": ""}

    result, writes, _persisted, _state = _run_import_identity(
        monkeypatch, device=device, asset=asset,
        item_extra={"declared_vendor": "Cisco", "declared_platform": "ios"},
    )

    asset_written = _asset_update(writes)
    assert "platform" not in asset_written
    assert asset_written["vendor"] == "Cisco"  # blank asset field is filled
    kept = [d for d in result["identity_differences"] if d["table"] == "physical_assets"]
    assert kept == [{
        "table": "physical_assets", "field": "platform", "kept": "asset-chosen-platform",
        "device_value": "ios", "reason": "asset_value_kept",
    }]
