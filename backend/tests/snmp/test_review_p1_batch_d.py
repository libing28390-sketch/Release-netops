"""Regression tests for review P1 batch D (#39 #40 #41 #42 + P0 follow-ups #2 #33 #38)."""
from __future__ import annotations

import sys

import pytest

import database
from api import monitoring_v1
from services import background_monitor_service as monitor
from services import collector_sync_service as sync


# ── #40 debounce has a maximum wait ───────────────────────────────────────

def test_p1d_40_repeated_triggers_cannot_postpone_sync_forever(monkeypatch):
    delays: list[float] = []

    class FakeTimer:
        def __init__(self, delay, _fn):
            delays.append(delay)
            self.daemon = False

        def start(self):
            pass

        def cancel(self):
            pass

    clock = {"now": 100.0}
    monkeypatch.delitem(sys.modules, "pytest")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setattr(sync.threading, "Timer", FakeTimer)
    monkeypatch.setattr(sync.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(sync, "_debounce_timer", None)
    monkeypatch.setattr(sync, "_debounce_pending_since", None)

    for _ in range(8):  # a trigger every 10s, each asking for 15s
        sync.trigger_async_monitoring_sync(delay_seconds=15.0)
        clock["now"] += 10.0

    assert delays[0] == 15.0
    # 100 + 60 = deadline; the 7th trigger (t=160) fires immediately.
    assert delays[5] == pytest.approx(10.0)
    assert delays[6] == 0.0 and delays[7] == 0.0
    assert all(d <= 15.0 for d in delays)


# ── #39 status flips keep the target set ──────────────────────────────────

@pytest.mark.parametrize("old, new, expected", [
    ("online", "offline", False),
    ("offline", "online", False),
    (None, "offline", False),
    ("pending", "online", True),
    ("online", "maintenance", True),
])
def test_p1d_39_only_entering_or_leaving_the_compiled_set_triggers_sync(old, new, expected):
    assert monitor._status_change_needs_target_sync(old, new) is expected


class _Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _CompileConn:
    def __init__(self, devices=(), credentials=()):
        self.devices = list(devices)
        self.credentials = list(credentials)
        self.statements: list[str] = []

    def execute(self, sql, params=()):
        text = " ".join(str(sql).split())
        self.statements.append(text)
        if "FROM devices d LEFT JOIN snmp_metric_profiles" in text:
            return _Cursor(self.devices)
        if "FROM credentials" in text:
            return _Cursor(self.credentials)
        return _Cursor([])

    def rollback(self):
        pass


def _v3_resolved(server="10.20.30.40"):
    return {"snmp": {
        "version": "3", "configured": True, "server": server, "community": "", "port": 161,
        "username": "vault-user", "security_level": "authPriv",
        "auth_protocol": "SHA256", "auth_password": "vault-auth",
        "priv_protocol": "AES", "priv_password": "vault-priv", "context_name": "",
    }}


def _patch_compile(monkeypatch, resolved):
    monkeypatch.setattr(monitoring_v1, "resolve_collector_credentials", lambda _device: resolved)
    monkeypatch.setattr("services.tag_service.get_device_tags", lambda *_a, **_k: [])


def test_p1d_39_compile_inputs_include_offline_devices(monkeypatch):
    _patch_compile(monkeypatch, _v3_resolved())
    conn = _CompileConn()
    monitoring_v1._load_compile_inputs(conn, monitoring_v1.PRIMARY_LOCAL_COLLECTOR_ID)
    device_sql = next(s for s in conn.statements if "FROM devices d LEFT JOIN snmp_metric_profiles" in s)
    interface_sql = next(s for s in conn.statements if "FROM interfaces i" in s)
    assert "IN ('online', 'offline')" in device_sql
    assert "IN ('online', 'offline')" in interface_sql


# ── #41 target address, #42 SNMPv3 from the Vault-aware resolver ─────────

def test_p1d_41_42_bound_v3_credential_and_target_come_from_resolver(monkeypatch):
    _patch_compile(monkeypatch, _v3_resolved())
    device = {"id": "dev-v3", "asset_id": "asset-v3", "hostname": "core-v3", "ip_address": "192.0.2.10",
              "status": "offline", "snmp_credential_id": "cred-v3"}
    cred = {"id": "cred-v3", "credential_type": "snmpv3", "username": "local-user",
            "snmp_community": "", "encrypted_password": "", "snmp_security_level": "authPriv",
            "snmp_auth_protocol": "SHA", "snmp_auth_password": "", "snmp_priv_protocol": "AES",
            "snmp_priv_password": "", "snmp_context_name": ""}
    inputs = monitoring_v1._load_compile_inputs(
        _CompileConn([device], [cred]), monitoring_v1.PRIMARY_LOCAL_COLLECTOR_ID,
    )

    assert [d["id"] for d in inputs.snmp_devices] == ["dev-v3"]  # offline still compiled
    assert inputs.snmp_devices[0]["snmp_target_address"] == "10.20.30.40"
    item = next(c for c in inputs.credentials if c["id"] == "cred-v3")
    assert item["username"] == "vault-user"
    assert item["auth_password"] == "vault-auth" and item["password"] == "vault-auth"
    assert item["priv_password"] == "vault-priv"
    assert item["auth_protocol"] == "SHA256"


def test_p1d_42_unbound_v3_profile_gets_inline_credential(monkeypatch):
    _patch_compile(monkeypatch, _v3_resolved(server="192.0.2.11"))
    device = {"id": "dev-inline", "asset_id": "asset-inline", "hostname": "edge", "ip_address": "192.0.2.11",
              "status": "online"}
    inputs = monitoring_v1._load_compile_inputs(
        _CompileConn([device]), monitoring_v1.PRIMARY_LOCAL_COLLECTOR_ID,
    )
    assert len(inputs.snmp_devices) == 1
    credential_id = inputs.snmp_devices[0]["snmp_credential_id"]
    assert credential_id.startswith("inline-snmpv3-")
    item = next(c for c in inputs.credentials if c["id"] == credential_id)
    assert item["credential_type"] == "snmpv3" and item["username"] == "vault-user"
    assert credential_id in inputs.credential_aliases


def test_p1d_41_compiler_prefers_snmp_target_address():
    from services import monitoring_compiler as compiler
    import inspect

    source = inspect.getsource(compiler.build_assignments)
    assert 'device.get("snmp_target_address") or device.get("ip_address")' in source


# ── #38 skipped devices raise and resolve alerts ──────────────────────────

def test_p1d_38_skipped_devices_raise_alerts_and_recovered_ones_close(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(monitor, "set_alert_state", lambda key, active, *a, **k: calls.append((key, active, k.get("notify", True))))
    monkeypatch.setattr(monitor, "_db_quick", lambda *_a, **_k: [
        {"dedupe_key": "collector_target_skipped:col-1:dev-old", "device_id": "dev-old"},
        {"dedupe_key": "collector_target_skipped:col-1:dev-bad", "device_id": "dev-bad"},
    ])
    monitoring_v1._sync_compile_skip_alerts("col-1", [
        {"device_id": "dev-bad", "asset_id": "asset-bad", "hostname": "bad", "error": "AUTH_NOT_CONFIGURED"},
    ])
    assert ("collector_target_skipped:col-1:dev-bad", True, True) in calls
    assert ("collector_target_skipped:col-1:dev-old", False, False) in calls
    assert len(calls) == 2


def test_p1d_38_alerting_errors_never_break_compile(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(monitor, "set_alert_state", boom)
    monkeypatch.setattr(monitor, "_db_quick", boom)
    monitoring_v1._sync_compile_skip_alerts("col-1", [{"device_id": "d", "error": "x"}])


# ── #33 the database decides, the cache only mirrors ─────────────────────

def test_p1d_33_stale_cache_entry_does_not_suppress_a_new_alert(isolated_db, monkeypatch):
    conn = database.get_db_connection()
    try:
        conn.execute(
            "INSERT INTO devices (id, hostname, tenant_id, asset_id) VALUES (?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
            ("p1d-dev", "p1d-edge", "tenant-default", "asset-p1d"),
        )
        conn.commit()
    finally:
        conn.close()
    key = "cpu_high:p1d-dev"
    monkeypatch.setattr(monitor, "open_alerts", {key: "2026-12-09 10:00:00"})  # stale: no DB row
    monkeypatch.setattr(monitor, "alert_transition_states", {})

    monitor.set_alert_state(key, True, "major", "CPU High", "cpu 99%", "p1d-dev", notify=False)

    conn = database.get_db_connection()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM alert_events WHERE dedupe_key = ? AND resolved_at IS NULL", (key,),
        ).fetchone()
    finally:
        conn.close()
    assert int(row["n"]) == 1


def test_p1d_33_reconcile_realigns_cache_with_database(monkeypatch):
    monkeypatch.setattr(monitor, "open_alerts", {"gone": "x", "kept": "y"})
    monkeypatch.setattr(monitor, "_db_quick", lambda *_a, **_k: [
        {"dedupe_key": "kept", "created_at": "2026-12-09T02:00:00+00:00"},
        {"dedupe_key": "new", "created_at": "2026-12-09T02:00:00+00:00"},
    ])
    assert monitor._reconcile_open_alerts_cache() == 2
    assert monitor.open_alerts == {"kept": "y", "new": "2026-12-09 10:00:00"}


# ── #2 global SNMP concurrency default ────────────────────────────────────

def test_p1d_2_global_snmp_concurrency_default_covers_loop_peak():
    from core.config import Settings

    assert Settings.model_fields["NETWORK_SNMP_GLOBAL_CONCURRENCY"].default == 64
