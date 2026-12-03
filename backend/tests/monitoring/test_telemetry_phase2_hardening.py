"""Phase 2C Telemetry backend hardening tests: runtime_health, server-side filters/summary,
simulation isolation, publish job recovery, and VictoriaMetrics alert evaluation.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import uuid

from api import telemetry as telemetry_api
from database import get_db_connection
from engine.orchestrator import TelemetryOrchestrator
from schemas.telemetry import TelemetryDeviceConfigUpsert, TelemetrySubscriptionCreate
from services import telemetry_alert_service as alert_svc
from services import telemetry_config_service as svc


def test_receiver_runtime_health_probe_online_and_offline(monkeypatch):
    metrics_body = (
        "# HELP nexora_telemetry_receiver_messages_total Messages accepted.\n"
        "# TYPE nexora_telemetry_receiver_messages_total counter\n"
        'nexora_telemetry_receiver_messages_total{status="accepted"} 128\n'
        'nexora_telemetry_receiver_messages_total{status="rejected"} 3\n'
        "nexora_telemetry_receiver_samples_total 4096\n"
        "nexora_telemetry_receiver_uptime_seconds 3600\n"
    ).encode("utf-8")

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"ok\n")
            elif self.path == "/metrics":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.end_headers()
                self.wfile.write(metrics_body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, _format, *_args):  # noqa: A002
            return None

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("TELEMETRY_HEALTH_URL", f"http://127.0.0.1:{port}")
        health = svc._probe_receiver_runtime_health()
        assert health["listener_online"] is True
        assert health["checked_at"]
        assert health["accepted_messages"] == 128
        assert health["rejected_messages"] == 3
        assert health["forwarded_samples"] == 4096
        assert health["uptime_seconds"] == 3600
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    # Now probe the closed port -> fail-safe offline snapshot
    monkeypatch.setenv("TELEMETRY_HEALTH_URL", f"http://127.0.0.1:{port}")
    offline = svc._probe_receiver_runtime_health()
    assert offline["listener_online"] is False
    assert offline["checked_at"]
    assert offline["accepted_messages"] is None
    assert offline["rejected_messages"] is None
    assert offline["forwarded_samples"] is None
    assert offline["uptime_seconds"] is None


def test_telemetry_alert_service_promql_fail_safe_and_threshold_evaluation(monkeypatch):
    # 1. Verify all PromQL specs strictly exclude simulated samples and cover all 3 vendors
    for spec in alert_svc._METRIC_SPECS:
        q = spec["promql"]
        assert 'simulated!="true"' in q
        assert "last_over_time" in q
        assert "huawei" in q and "h3c" in q and "cisco" in q

    # 2. Fail-safe no-op when VictoriaMetrics is unreachable
    res_offline = alert_svc.evaluate_telemetry_alerts(base_url="http://127.0.0.1:1")
    assert res_offline["vm_available"] is False
    assert res_offline["evaluated"] == 0

    # 3. Active & resolved evaluation via mocked VM responses + platform alert hooks
    from services import background_monitor_service as bms

    def _fake_vm_query(promql: str, **_kwargs):
        if "cpu" in promql:
            return True, {"dev-cisco-1": 92.5}
        if "memory" in promql:
            return True, {"dev-cisco-1": 45.0}
        if "temperature" in promql:
            return True, {"dev-cisco-1": 78.0}
        return True, {}

    monkeypatch.setattr(alert_svc, "_query_vm_instant", _fake_vm_query)
    monkeypatch.setattr(
        alert_svc,
        "_load_devices_by_id",
        lambda _ids: {
            "dev-cisco-1": {
                "id": "dev-cisco-1",
                "hostname": "C9300-CORE-01",
                "ip_address": "192.0.2.88",
                "tenant_id": "tenant-default",
                "platform": "cisco_xe",
            }
        },
    )

    rules = {
        "cpu": {"id": "r-cpu", "threshold": 85.0, "severity": "critical"},
        "memory": {"id": "r-mem", "threshold": 85.0, "severity": "major"},
        "temperature_high": {"id": "r-temp", "threshold": 70.0, "severity": "major"},
    }
    monkeypatch.setattr(bms, "resolve_alert_rule", lambda mtype, **_kw: rules.get(mtype))

    recorded: list[dict[str, object]] = []

    def _capture_set_alert_state(
        dedupe_key, is_active, severity, title, message, device_id, **kwargs
    ):
        recorded.append({
            "dedupe_key": dedupe_key,
            "is_active": is_active,
            "severity": severity,
            "title": title,
            "message": message,
            "device_id": device_id,
            **kwargs,
        })

    monkeypatch.setattr(bms, "set_alert_state", _capture_set_alert_state)

    summary = alert_svc.evaluate_telemetry_alerts(base_url="http://127.0.0.1:8428")
    assert summary["vm_available"] is True
    assert summary["evaluated"] == 3
    assert summary["alerts_active"] == 2
    assert summary["alerts_resolved"] == 1

    by_key = {row["dedupe_key"]: row for row in recorded}
    assert by_key["cpu_high:telemetry:dev-cisco-1"]["is_active"] is True
    assert by_key["cpu_high:telemetry:dev-cisco-1"]["severity"] == "critical"
    assert by_key["cpu_high:telemetry:dev-cisco-1"]["source"] == "telemetry_monitor"
    assert by_key["mem_high:telemetry:dev-cisco-1"]["is_active"] is False
    assert by_key["mem_high:telemetry:dev-cisco-1"]["status"] == "resolved"
    assert by_key["temp_high:telemetry:dev-cisco-1"]["is_active"] is True


def test_orchestrator_telemetry_control_cycle_runs_off_event_loop(monkeypatch):
    loop_tid = threading.get_ident()
    recovery_tids: list[int] = []
    alert_tids: list[int] = []

    def _fake_recover():
        recovery_tids.append(threading.get_ident())
        return {"checked": 1, "recovered": 1, "failed": 0}

    def _fake_alerts():
        alert_tids.append(threading.get_ident())
        return {"vm_available": True, "evaluated": 2, "alerts_active": 1, "alerts_resolved": 1}

    monkeypatch.setattr(svc, "recover_pending_publish_jobs", _fake_recover)
    monkeypatch.setattr(alert_svc, "evaluate_telemetry_alerts", _fake_alerts)

    orch = TelemetryOrchestrator()
    res = asyncio.run(orch._run_telemetry_control_cycle())
    assert res["recovery"]["recovered"] == 1
    assert res["alerts"]["evaluated"] == 2
    assert recovery_tids and recovery_tids[0] != loop_tid
    assert alert_tids and alert_tids[0] != loop_tid


def test_phase2_db_collectors_health_filters_summary_sim_isolation_and_job_recovery(isolated_db, monkeypatch, tmp_path):
    from api import assets
    from fastapi import BackgroundTasks
    from services import collector_sync_service

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("TELEMETRY_GRPC_BIND_IP", "0.0.0.0")
    monkeypatch.setenv("TELEMETRY_DEVICE_TARGET_ADDRESS", "192.0.2.100")
    monkeypatch.setenv("TELEMETRY_GRPC_BIND_PORT", "10051")
    monkeypatch.setenv("MONITORING_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setattr(collector_sync_service, "trigger_async_monitoring_sync", lambda: None)
    monkeypatch.setattr(
        svc,
        "_probe_receiver_runtime_health",
        lambda: {
            "listener_online": True,
            "checked_at": "2026-12-02T15:00:00+00:00",
            "accepted_messages": 42,
            "rejected_messages": 1,
            "forwarded_samples": 900,
            "uptime_seconds": 1200,
        },
    )

    admin_user = {"id": "user-admin", "username": "admin", "role": "Administrator", "tenant_id": "tenant-default"}

    # 1. GET /collectors includes runtime_health matching shared contract
    collectors = svc.list_telemetry_collectors(admin_user)["items"]
    assert collectors
    rh = collectors[0]["runtime_health"]
    assert rh["listener_online"] is True
    assert rh["accepted_messages"] == 42
    assert rh["forwarded_samples"] == 900

    # 2. Provision 2 devices and 4 subscriptions across distinct states
    import_res = assets.import_assets(
        [
            assets.AssetImportCreate(
                asset_type="network_device", hostname="p2-cisco-c9300",
                asset_tag="p2-cisco-c9300", management_ip="192.0.2.111",
                vendor="Cisco", model="C9300-48P", platform="cisco_xe",
                snmp_collection_enabled=False,
            ),
            assets.AssetImportCreate(
                asset_type="network_device", hostname="p2-h3c-s6850",
                asset_tag="p2-h3c-s6850", management_ip="192.0.2.112",
                vendor="H3C", model="S6850-56HF", platform="h3c_comware",
                snmp_collection_enabled=False,
            ),
        ],
        detailed=True,
        background_tasks=BackgroundTasks(),
    )
    assert import_res["created"] == 2, import_res

    with get_db_connection() as conn:
        conn.execute("UPDATE devices SET version = ? WHERE hostname = ?", ("Cisco IOS XE 17.9.4a", "p2-cisco-c9300"))
        conn.execute("UPDATE devices SET version = ? WHERE hostname = ?", ("7.1.070, Release 6717P01", "p2-h3c-s6850"))
        conn.commit()
        cisco_id = str(conn.execute("SELECT id FROM devices WHERE hostname = 'p2-cisco-c9300'").fetchone()["id"])
        h3c_id = str(conn.execute("SELECT id FROM devices WHERE hostname = 'p2-h3c-s6850'").fetchone()["id"])

    svc.reset_official_seed_cache()
    profiles = {p["profile_key"]: p for p in svc.list_profiles()["items"]}
    published = [t for t in svc.list_templates(admin_user)["items"] if t["status"] == "PUBLISHED"]
    cisco_prof = profiles["cisco_iosxe_mdt_grpc"]
    h3c_prof = profiles["h3c_grpc_dialout_json_v2_s6850_r6717"]
    cisco_tpl = next(t for t in published if t["profile_id"] == cisco_prof["id"])
    h3c_tpl = next(t for t in published if t["profile_id"] == h3c_prof["id"])

    svc.upsert_device_config(
        cisco_id,
        TelemetryDeviceConfigUpsert(
            profile_id=cisco_prof["id"], collector_id="telemetry-collector-local",
            device_source_address="192.0.2.111", allowed_sources=["192.0.2.111"],
            enabled=True, revision=1,
        ),
        admin_user,
    )
    svc.upsert_device_config(
        h3c_id,
        TelemetryDeviceConfigUpsert(
            profile_id=h3c_prof["id"], collector_id="telemetry-collector-local",
            device_source_address="192.0.2.112", allowed_sources=["192.0.2.112"],
            enabled=True, revision=1,
        ),
        admin_user,
    )

    sub_conn = svc.create_subscription(
        cisco_id,
        TelemetrySubscriptionCreate(name="sub-alpha-connected", template_id=cisco_tpl["id"], template_version=1, interval_seconds=10),
        admin_user,
    )
    sub_await = svc.create_subscription(
        cisco_id,
        TelemetrySubscriptionCreate(name="sub-beta-awaiting", template_id=cisco_tpl["id"], template_version=1, interval_seconds=10),
        admin_user,
    )
    sub_dis = svc.create_subscription(
        h3c_id,
        TelemetrySubscriptionCreate(name="sub-gamma-disabled", template_id=h3c_tpl["id"], template_version=1, interval_seconds=10),
        admin_user,
    )
    sub_fail = svc.create_subscription(
        h3c_id,
        TelemetrySubscriptionCreate(name="sub-delta-failed", template_id=h3c_tpl["id"], template_version=1, interval_seconds=10),
        admin_user,
    )

    # Enable sub_conn, sub_await, sub_fail; set sub_conn=CONNECTED, sub_fail=ERROR
    j1 = svc.set_subscription_enabled(sub_conn["id"], True, admin_user)
    svc.process_publish_job(j1["job_id"])
    j2 = svc.set_subscription_enabled(sub_await["id"], True, admin_user)
    # Leave j2 QUEUED deliberately so we can also test job recovery below!
    j3 = svc.set_subscription_enabled(sub_fail["id"], True, admin_user)
    svc.process_publish_job(j3["job_id"])

    svc.record_receiver_status(
        "telemetry-collector-local",
        [
            {"subscription_id": sub_conn["id"], "connection_state": "CONNECTED", "data_state": "FRESH", "active_series": 7, "sample_rate": 0.7},
            {"subscription_id": sub_fail["id"], "connection_state": "ERROR", "data_state": "INVALID", "error_code": "NO_MATCHING_FIELDS"},
        ],
    )

    # 3. Verify pagination + server-side q & state filters + full-dataset summary
    page1 = telemetry_api.telemetry_subscriptions(page=1, page_size=1, q=None, state="all", _user=admin_user)
    assert len(page1["items"]) == 1
    assert page1["total"] == 4
    assert page1["summary"] == {
        "total": 4,
        "enabled": 3,
        "connected": 1,
        "awaiting": 1,
        "disabled": 1,
        "failed": 1,
    }

    only_connected = telemetry_api.telemetry_subscriptions(page=1, page_size=10, q=None, state="connected", _user=admin_user)
    assert only_connected["total"] == 1
    assert only_connected["items"][0]["id"] == sub_conn["id"]
    assert only_connected["summary"]["total"] == 4

    only_failed = telemetry_api.telemetry_subscriptions(page=1, page_size=10, q=None, state="failed", _user=admin_user)
    assert only_failed["total"] == 1
    assert only_failed["items"][0]["id"] == sub_fail["id"]

    only_disabled = telemetry_api.telemetry_subscriptions(page=1, page_size=10, q=None, state="disabled", _user=admin_user)
    assert only_disabled["total"] == 1
    assert only_disabled["items"][0]["id"] == sub_dis["id"]

    only_awaiting = telemetry_api.telemetry_subscriptions(page=1, page_size=10, q=None, state="awaiting", _user=admin_user)
    assert only_awaiting["total"] == 1
    assert only_awaiting["items"][0]["id"] == sub_await["id"]

    search_cisco = telemetry_api.telemetry_subscriptions(page=1, page_size=10, q="p2-cisco-c9300", state="all", _user=admin_user)
    assert search_cisco["total"] == 2
    assert {item["id"] for item in search_cisco["items"]} == {sub_conn["id"], sub_await["id"]}

    # 4. Verify simulate_subscription_push isolation on sub_dis (DISABLED)
    posted_vm_bodies: list[str] = []

    class _FakeResp:
        status = 204
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    class _FakeOpener:
        def open(self, req, timeout=2.0):  # noqa: ARG002
            posted_vm_bodies.append(req.data.decode("utf-8"))
            return _FakeResp()

    import urllib.request
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: _FakeOpener())

    sim = svc.simulate_subscription_push(sub_dis["id"], admin_user)
    assert sim["simulated_only"] is True
    assert sim["active_series"] >= 5
    assert sim["runtime"]["connection_state"] == "CONNECTED"
    assert sim["runtime"]["data_state"] == "FRESH"
    assert all('simulated="true"' in line for line in sim["normalized_samples"])
    assert posted_vm_bodies
    assert all('simulated="true"' in line for line in posted_vm_bodies[0].strip().splitlines())

    # Production DB runtime for sub_dis must remain DISABLED / NO_DATA (NOT polluted!)
    after_sim_sub = svc._subscription_by_id(sub_dis["id"], admin_user)
    assert after_sim_sub["desired_enabled"] is False
    assert after_sim_sub["runtime"]["connection_state"] == "DISABLED"
    assert after_sim_sub["runtime"]["data_state"] == "NO_DATA"

    # 5. Verify recover_pending_publish_jobs picks up stuck QUEUED (j2) + stale RUNNING, skips fresh RUNNING
    stale_running_id = str(uuid.uuid4())
    fresh_running_id = str(uuid.uuid4())
    old_iso = (datetime.now(timezone.utc) - timedelta(seconds=600)).replace(microsecond=0).isoformat()
    fresh_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with get_db_connection() as conn:
        conn.execute(
            """INSERT INTO telemetry_config_jobs (
                   id, tenant_id, collector_id, subscription_id, action,
                   desired_version, idempotency_key, state, created_at, updated_at
               ) VALUES (?, 'tenant-default', 'telemetry-collector-local', ?, 'PUBLISH', 901, ?, 'RUNNING', ?, ?)""",
            (stale_running_id, sub_await["id"], f"stale-run-{uuid.uuid4().hex[:6]}", old_iso, old_iso),
        )
        conn.execute(
            """INSERT INTO telemetry_config_jobs (
                   id, tenant_id, collector_id, subscription_id, action,
                   desired_version, idempotency_key, state, created_at, updated_at
               ) VALUES (?, 'tenant-default', 'telemetry-collector-local', ?, 'PUBLISH', 902, ?, 'RUNNING', ?, ?)""",
            (fresh_running_id, sub_await["id"], f"fresh-run-{uuid.uuid4().hex[:6]}", fresh_iso, fresh_iso),
        )
        conn.commit()

    rec = svc.recover_pending_publish_jobs(stale_running_seconds=120)
    assert rec["failed"] == 0
    assert j2["job_id"] in rec["job_ids"]
    assert stale_running_id in rec["job_ids"]
    assert fresh_running_id not in rec["job_ids"]
    assert (tmp_path / "artifacts" / "runtime" / "telemetry" / "receiver.json").is_file()

    with get_db_connection() as conn:
        states = {
            r["id"]: r["state"]
            for r in conn.execute(
                "SELECT id, state FROM telemetry_config_jobs WHERE id IN (?, ?, ?)",
                (j2["job_id"], stale_running_id, fresh_running_id),
            ).fetchall()
        }
    assert states[j2["job_id"]] == "SUCCEEDED"
    assert states[stale_running_id] == "SUCCEEDED"
    assert states[fresh_running_id] == "RUNNING"
