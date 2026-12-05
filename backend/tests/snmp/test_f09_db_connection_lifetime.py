from __future__ import annotations

import asyncio

import pytest

from services import snmp_discovery_service as discovery
from services import snmp_service
from services import snmp_import_identification_service as importer


class RecordingConnection:
    def __init__(self, connections: list["RecordingConnection"]) -> None:
        self.closed = False
        connections.append(self)

    def close(self) -> None:
        self.closed = True


def test_live_identity_probe_closes_db_before_snmp_and_rechecks_plan(monkeypatch) -> None:
    connections: list[RecordingConnection] = []
    network_started_with_all_connections_closed: list[bool] = []
    plan_reads = 0
    static_rule = {"vendor": "Cisco", "identity_match": {"score": 10}}
    live_rule = {"vendor": "Cisco", "os_key": "ios", "identity_match": {"score": 1200}}

    monkeypatch.setattr(discovery, "get_db_connection", lambda: RecordingConnection(connections))

    def resolve_rule(_conn, identity):
        return live_rule if identity.get("snmp_get") else static_rule

    def identity_snmp_probe_plan(_conn, _identity, *, minimum_score=0):
        nonlocal plan_reads
        plan_reads += 1
        return [{"field": "snmp_get", "oid": "1.3.6.1.4.1.9.1.1"}]

    monkeypatch.setattr(discovery, "resolve_rule", resolve_rule)
    monkeypatch.setattr(discovery, "identity_snmp_probe_plan", identity_snmp_probe_plan)

    async def fake_get(_ip, _community, _oid, _port, _version):
        network_started_with_all_connections_closed.append(all(conn.closed for conn in connections))
        return "Cisco IOS"

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get)

    result = asyncio.run(
        discovery._resolve_live_librenms_rule(
            ip="192.0.2.90",
            community="test-community",
            port=161,
            snmp_version="2c",
            identity={"sys_object_id": ".1.3.6.1.4.1.9.1.1"},
        )
    )

    assert result is live_rule
    assert plan_reads == 2  # pre-probe plan and post-probe generation check
    assert network_started_with_all_connections_closed == [True]
    assert len(connections) == 2
    assert all(conn.closed for conn in connections)


def test_live_identity_probe_discards_results_when_rule_plan_changes(monkeypatch) -> None:
    connections: list[RecordingConnection] = []
    plan_reads = 0
    static_rule = {"vendor": "Cisco", "identity_match": {"score": 10}}
    live_rule = {"vendor": "Cisco", "os_key": "ios", "identity_match": {"score": 1200}}

    monkeypatch.setattr(discovery, "get_db_connection", lambda: RecordingConnection(connections))
    monkeypatch.setattr(discovery, "resolve_rule", lambda _conn, identity: live_rule if identity.get("snmp_get") else static_rule)

    def identity_snmp_probe_plan(_conn, _identity, *, minimum_score=0):
        nonlocal plan_reads
        plan_reads += 1
        oid = "1.3.6.1.4.1.9.1.1" if plan_reads == 1 else "1.3.6.1.4.1.9.1.2"
        return [{"field": "snmp_get", "oid": oid}]

    monkeypatch.setattr(discovery, "identity_snmp_probe_plan", identity_snmp_probe_plan)

    async def fake_get(_ip, _community, _oid, _port, _version):
        return "Cisco IOS"

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get)

    result = asyncio.run(
        discovery._resolve_live_librenms_rule(
            ip="192.0.2.90",
            community="test-community",
            port=161,
            snmp_version="2c",
            identity={"sys_object_id": ".1.3.6.1.4.1.9.1.1"},
        )
    )

    assert result is static_rule
    assert all(conn.closed for conn in connections)


def test_cancelled_live_identity_probe_has_no_open_db_connection(monkeypatch) -> None:
    connections: list[RecordingConnection] = []
    network_started = asyncio.Event()
    network_cancelled: list[bool] = []
    static_rule = {"vendor": "Cisco", "identity_match": {"score": 10}}

    monkeypatch.setattr(discovery, "get_db_connection", lambda: RecordingConnection(connections))
    monkeypatch.setattr(discovery, "resolve_rule", lambda _conn, _identity: static_rule)
    monkeypatch.setattr(
        discovery,
        "identity_snmp_probe_plan",
        lambda *_args, **_kwargs: [{"field": "snmp_get", "oid": "1.3.6.1.4.1.9.1.1"}],
    )

    async def wait_for_network(_ip, _community, _oid, _port, _version):
        network_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            network_cancelled.append(True)

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", wait_for_network)

    async def run_and_cancel():
        task = asyncio.create_task(
            discovery._resolve_live_librenms_rule(
                ip="192.0.2.90",
                community="test-community",
                port=161,
                snmp_version="2c",
                identity={"sys_object_id": ".1.3.6.1.4.1.9.1.1"},
            )
        )
        await network_started.wait()
        assert connections and all(connection.closed for connection in connections)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_and_cancel())

    assert network_cancelled == [True]
    assert all(connection.closed for connection in connections)


class FakeCursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def test_import_identity_releases_its_db_connection_before_live_probe(monkeypatch) -> None:
    connections: list[RecordingConnection] = []
    network_started_with_all_connections_closed: list[bool] = []
    device = {
        "id": "device-f09",
        "ip_address": "192.0.2.91",
        "vendor": "Cisco",
        "platform": "ios",
        "model": "Catalyst 9300",
        "asset_id": "asset-f09",
    }

    class ImportConnection(RecordingConnection):
        def execute(self, statement, _params=()):
            sql = str(statement).casefold()
            if "select * from devices" in sql:
                return FakeCursor([device])
            if "select model, version from devices" in sql:
                return FakeCursor([{"model": "Catalyst 9300", "version": "17.9"}])
            if "select model from physical_assets" in sql:
                return FakeCursor([{"model": "Catalyst 9300"}])
            return FakeCursor([])

        def commit(self):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr(importer, "get_db_connection", lambda: ImportConnection(connections))
    monkeypatch.setattr(importer, "_resolve_probe_settings", lambda *_args, **_kwargs: ({
        "server": "192.0.2.91", "port": 161, "version": "2c", "community": "test"
    }, None))
    monkeypatch.setattr(importer, "_read_identity", lambda *_args, **_kwargs: asyncio.sleep(0, result={
        "sys_object_id": ".1.3.6.1.4.1.9.1.1",
        "sys_descr": "Cisco IOS",
        "sys_name": "cisco-f09",
        "sys_contact": "",
        "sys_location": "",
    }))
    monkeypatch.setattr(importer, "_sync_hostname_from_sys_name", lambda *_args: {
        "status": "synced", "hostname": "cisco-f09", "error": ""
    })
    monkeypatch.setattr(importer, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(importer, "identity_snmp_probe_plan", lambda *_args, **_kwargs: [{
        "field": "snmp_get", "oid": "1.3.6.1.4.1.9.1.1"
    }])
    monkeypatch.setattr(importer, "resolve_snmp_vendor_identity", lambda *_args, **_kwargs: {
        "status": "identified", "vendor": "Cisco", "platform": "ios", "os_key": "cisco_ios",
        "model": "Catalyst 9300", "software_version": "17.9", "source": "librenms", "reason": "test",
    })
    monkeypatch.setattr(importer, "_persist_import_identity_discovery", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(importer, "_snmp_auth_from_settings", lambda _settings: ("test", "2c"))

    async def fake_live_rule_probe(**_kwargs):
        network_started_with_all_connections_closed.append(all(connection.closed for connection in connections))
        await asyncio.sleep(0)
        return {"vendor": "Cisco", "platform": "ios", "os_key": "cisco_ios"}

    fake_live_rule_probe.__module__ = "services.snmp_discovery_service"
    monkeypatch.setattr(importer, "_resolve_live_librenms_rule", fake_live_rule_probe)

    result = asyncio.run(
        importer._identify_imported_device_core(
            {
                "device_id": "device-f09", "snmp_configured": True,
                "declared_vendor": "Cisco", "declared_platform": "ios", "declared_model": "Cisco Catalyst 9300",
            },
            asyncio.Semaphore(1),
        )
    )

    assert result["status"] == "identified"
    assert network_started_with_all_connections_closed == [True]
    assert connections
    assert all(connection.closed for connection in connections)


def test_live_identity_probe_releases_real_pg_pool_during_fifty_network_waits(
    isolated_db, monkeypatch, record_property,
) -> None:
    import math
    import threading
    import time

    from backend.tests.pg_test_utils import close_database_pool
    from database import core

    close_database_pool()
    monkeypatch.setattr(core, "_POOL_SIZE", 8)
    monkeypatch.setattr(core, "_POOL_MIN_SIZE", 8)
    monkeypatch.setattr(core, "_PG_OVERFLOW_MAX", 0)

    sql_durations_ms: list[float] = []
    checkout_lock = threading.Lock()
    max_checked_out = 0
    original_get_connection = discovery.get_db_connection

    class TimedConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, statement, params=()):
            started = time.perf_counter()
            try:
                return self._connection.execute(statement, params)
            finally:
                sql_durations_ms.append((time.perf_counter() - started) * 1000.0)
                time.sleep(0.002)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    def tracked_get_connection():
        nonlocal max_checked_out
        connection = TimedConnection(original_get_connection())
        with checkout_lock:
            pool = core._pg_pool
            checked_out = len(pool._used) if pool is not None else 0
            max_checked_out = max(max_checked_out, checked_out)
        return connection

    monkeypatch.setattr(discovery, "get_db_connection", tracked_get_connection)
    static_rule = {"vendor": "Cisco", "identity_match": {"score": 10}}
    live_rule = {"vendor": "Cisco", "os_key": "ios", "identity_match": {"score": 1200}}

    def resolve_rule(conn, identity):
        conn.execute("SELECT 1")
        return live_rule if identity.get("snmp_get") else static_rule

    def probe_plan(conn, _identity, *, minimum_score=0):
        conn.execute("SELECT 1")
        return [{"field": "snmp_get", "oid": "1.3.6.1.4.1.9.1.1"}]

    monkeypatch.setattr(discovery, "resolve_rule", resolve_rule)
    monkeypatch.setattr(discovery, "identity_snmp_probe_plan", probe_plan)

    async def run_burst() -> None:
        network_waiters = 0
        all_network_waiters = asyncio.Event()
        release_network = asyncio.Event()
        finished = False
        event_loop_lags_ms: list[float] = []

        async def fake_get(_ip, _community, _oid, _port, _version):
            nonlocal network_waiters
            network_waiters += 1
            if network_waiters == 50:
                all_network_waiters.set()
            await release_network.wait()
            return "Cisco IOS"

        monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get)
        loop = asyncio.get_running_loop()

        async def sample_event_loop_lag():
            last_tick = loop.time()
            while not finished:
                await asyncio.sleep(0.005)
                current_tick = loop.time()
                event_loop_lags_ms.append(max(0.0, current_tick - last_tick - 0.005) * 1000.0)
                last_tick = current_tick

        heartbeat = asyncio.create_task(sample_event_loop_lag())
        calls = [
            asyncio.create_task(discovery._resolve_live_librenms_rule(
                ip="192.0.2.90",
                community="test-community",
                port=161,
                snmp_version="2c",
                identity={"sys_object_id": ".1.3.6.1.4.1.9.1.1"},
            ))
            for _ in range(50)
        ]
        try:
            await asyncio.wait_for(all_network_waiters.wait(), timeout=20.0)
            await asyncio.sleep(0.02)
            pool = core._pg_pool
            checked_out_during_network = len(pool._used) if pool is not None else -1
            overflow_during_network = core._pg_overflow_active
        finally:
            release_network.set()

        results = await asyncio.gather(*calls)
        finished = True
        await heartbeat
        pool = core._pg_pool
        checked_out_after = len(pool._used) if pool is not None else -1
        lag_sorted = sorted(event_loop_lags_ms)
        lag_p95 = lag_sorted[min(len(lag_sorted) - 1, math.ceil(0.95 * len(lag_sorted)) - 1)] if lag_sorted else 0.0
        sql_sorted = sorted(sql_durations_ms)
        sql_p95 = sql_sorted[min(len(sql_sorted) - 1, math.ceil(0.95 * len(sql_sorted)) - 1)]
        record_property("f09_real_pg_max_checked_out", max_checked_out)
        record_property("f09_real_pg_select_p95_ms", round(sql_p95, 3))
        record_property("f09_event_loop_lag_p95_ms", round(lag_p95, 3))
        print(
            "F09 isolated PG: max_checked_out=%s, checked_out_during_network=%s, "
            "overflow_during_network=%s, SELECT 1 p95=%.3f ms, event-loop lag p95=%.3f ms"
            % (max_checked_out, checked_out_during_network, overflow_during_network, sql_p95, lag_p95)
        )
        assert len(results) == 50 and all(result is live_rule for result in results)
        assert 1 <= max_checked_out <= 8
        assert checked_out_during_network == 0
        assert overflow_during_network == 0
        assert checked_out_after == 0
        assert core._pg_overflow_active == 0
        assert event_loop_lags_ms
        assert sql_p95 < 1000.0

    asyncio.run(run_burst())
