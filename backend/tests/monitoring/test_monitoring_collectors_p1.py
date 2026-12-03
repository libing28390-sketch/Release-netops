from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi import HTTPException

from api import monitoring_storage as storage_api
from api import monitoring_v1
from core.crypto import encrypt_credential
from services.collector_artifact_service import CollectorArtifactStore, collector_artifact_root
from services.monitoring_compiler import CompileError, compile_artifact, render_auth_aliases


def _uid(prefix: str) -> str:
    import uuid
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def test_post_and_patch_collector_validation_safe_view_and_single_db_connection(isolated_db, monkeypatch):
    database = isolated_db["module"]
    conn_count = {"opened": 0}

    def counting_conn():
        conn_count["opened"] += 1
        return database.get_db_connection()

    monkeypatch.setattr(monitoring_v1, "get_db_connection", counting_conn)
    monkeypatch.setattr(monitoring_v1, "_audit", lambda *args, **kwargs: None)

    admin = {"id": "admin-p1", "role": "Administrator"}
    code = _uid("edge-code")

    # POST /collectors rejects invalid collector_type
    with pytest.raises(HTTPException) as bad_type:
        monitoring_v1.create_collector(
            monitoring_v1.CollectorRequest(name="Bad", code=_uid("bad"), collector_type="INVALID"),
            _user=admin,
        )
    assert bad_type.value.status_code == 422

    # POST /collectors passes through _safe_collector_view (accurate runtime_status/probe)
    created = monitoring_v1.create_collector(
        monitoring_v1.CollectorRequest(
            name="Edge East",
            code=code,
            site_id="site-east",
            collector_type="edge",
            management_address="10.20.0.10",
            remote_write_endpoint="https://vm.example.com/api/v1/write",
            enabled=True,
        ),
        _user=admin,
    )
    assert created["collector_type"] == "EDGE"
    assert created["runtime_status"] == "UNKNOWN"
    assert created["runtime_probe"] == "HEARTBEAT_NOT_CONFIGURED"

    # PATCH /collectors validates CollectorUpdateRequest before DB access
    conn_count["opened"] = 0
    for invalid_payload in (
        {"collector_type": "BOGUS"},
        {"name": "   "},
        {"max_concurrency": 0},
        {"queue_disk_limit_mb": 32},
    ):
        with pytest.raises(HTTPException) as exc:
            monitoring_v1.update_collector(created["id"], invalid_payload, _user=admin)
        assert exc.value.status_code == 422
    assert conn_count["opened"] == 0

    # Valid PATCH opens ONLY 1 DB connection (no nested get_collector())
    conn_count["opened"] = 0
    updated = monitoring_v1.update_collector(
        created["id"],
        monitoring_v1.CollectorUpdateRequest(
            name="Edge East Renamed",
            collector_type="remote",
            remote_write_endpoint="[REDACTED]",
        ),
        _user=admin,
    )
    assert conn_count["opened"] == 1
    assert updated["name"] == "Edge East Renamed"
    assert updated["collector_type"] == "REMOTE"
    assert updated["remote_write_endpoint"] == "https://vm.example.com/api/v1/write"


def test_delete_collector_lifecycle_cascade_and_guards(isolated_db, monkeypatch, tmp_path):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)
    monkeypatch.setenv("MONITORING_ARTIFACT_ROOT", str(tmp_path))
    audit_events = []
    monkeypatch.setattr(monitoring_v1, "_audit", lambda *args, **kwargs: audit_events.append((args, kwargs)))

    admin = {"id": "admin-del", "role": "Administrator"}

    # Primary local collector cannot be deleted
    with pytest.raises(HTTPException) as primary_exc:
        monitoring_v1.delete_collector("collector-local", _user=admin)
    assert primary_exc.value.status_code == 409

    # Create non-primary collector, compile it (creating config history + artifact dir)
    created = monitoring_v1.create_collector(
        monitoring_v1.CollectorRequest(
            name="Temp Edge",
            code=_uid("tmp-edge"),
            site_id="site-temp",
            collector_type="EDGE",
            enabled=True,
        ),
        _user=admin,
    )
    cid = created["id"]
    compiled = monitoring_v1.compile_collector(cid, _user=admin)
    assert compiled["status"] == "COMPILED"
    isolated_dir = collector_artifact_root(tmp_path, cid)
    assert isolated_dir.is_dir()

    # Enabled collector with history cannot be deleted until disabled
    with pytest.raises(HTTPException) as enabled_exc:
        monitoring_v1.delete_collector(cid, _user=admin)
    assert enabled_exc.value.status_code == 409

    # Disable collector, add an active assignment -> still blocked
    conn = database.get_db_connection()
    try:
        conn.execute("UPDATE monitoring_collectors SET enabled = 0 WHERE id = ?", (cid,))
        variant_id = conn.execute(
            "SELECT id FROM snmp_module_variants WHERE variant_key = 'generic_ifmib_interface_std'"
        ).fetchone()["id"]
        now = monitoring_v1._now()
        conn.execute(
            """INSERT INTO monitoring_collection_assignments
               (id, asset_id, collector_id, module_variant_id, credential_id, auth_alias,
                interval_seconds, scrape_timeout_seconds, enabled, source_type, source_plan_id,
                assignment_hash, last_compiled_at, last_config_version, created_at, updated_at)
               VALUES (?, 'asset-active', ?, ?, 'cred-1', 'auth_1234', 60, 20, 1, 'PLAN', 'plan-1',
                       ?, ?, 1, ?, ?)""",
            (_uid("asgn"), cid, variant_id, _uid("h"), now, now, now),
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(HTTPException) as active_exc:
        monitoring_v1.delete_collector(cid, _user=admin)
    assert active_exc.value.status_code == 409

    # Deactivate assignment -> now deletion cascades history, snapshots, and removes artifact dir
    conn = database.get_db_connection()
    try:
        conn.execute("UPDATE monitoring_collection_assignments SET enabled = 0 WHERE collector_id = ?", (cid,))
        conn.commit()
    finally:
        conn.close()

    deleted = monitoring_v1.delete_collector(cid, _user=admin)
    assert deleted == {"id": cid, "deleted": True}
    assert not isolated_dir.exists()

    conn = database.get_db_connection()
    try:
        assert conn.execute("SELECT 1 FROM monitoring_collectors WHERE id = ?", (cid,)).fetchone() is None
        assert conn.execute("SELECT COUNT(*) AS c FROM monitoring_config_versions WHERE collector_id = ?", (cid,)).fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM monitoring_target_snapshots WHERE collector_id = ?", (cid,)).fetchone()["c"] == 0
    finally:
        conn.close()
    assert any(args[1] == "MONITORING_COLLECTOR_DELETED" and kwargs["details"]["artifact_dir_cleaned"] is True for args, kwargs in audit_events)


def test_load_compile_inputs_filters_credentials_strictly_to_snmp(isolated_db):
    database = isolated_db["module"]
    ssh_id = _uid("cred-ssh")
    snmp_id = _uid("cred-snmp")
    now = monitoring_v1._now()

    conn = database.get_db_connection()
    try:
        conn.execute(
            """INSERT INTO credentials
               (id, credential_name, credential_type, username, encrypted_password, snmp_community, created_at)
               VALUES (?, ?, 'ssh', 'root', ?, '', ?)""",
            (ssh_id, ssh_id, encrypt_credential("top-secret-ssh"), now),
        )
        conn.execute(
            """INSERT INTO credentials
               (id, credential_name, credential_type, username, encrypted_password, snmp_community, created_at)
               VALUES (?, ?, 'snmpv2', '', '', ?, ?)""",
            (snmp_id, snmp_id, encrypt_credential("snmp-comm"), now),
        )
        conn.commit()
        inputs = monitoring_v1._load_compile_inputs(conn, "collector-local")
    finally:
        conn.close()

    cred_ids = {item["id"] for item in inputs.credentials}
    assert snmp_id in cred_ids
    assert ssh_id not in cred_ids
    assert ssh_id not in inputs.credential_aliases


def test_hardware_poller_summary_and_device_snmp_discovery_native_status(isolated_db, monkeypatch):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)
    monkeypatch.setattr(
        monitoring_v1,
        "_probe_local_collector_runtime",
        lambda include_collection_probe_data=False: {
            "runtime_status": "ONLINE",
            "runtime_probe": "LOCAL_COMPONENT_HEALTH",
            "runtime_checked_at": monitoring_v1._now(),
            "runtime_components": {"vmagent": "ONLINE", "snmp_exporter": "ONLINE"},
            **(
                {
                    "_collection_probe_data": {
                        "api_ok": True,
                        "api_error_code": None,
                        "target_count": 1,
                        "healthy_count": 1,
                        "failed_count": 0,
                        "waiting_count": 0,
                        "stale_count": 0,
                        "last_scrape_at": monitoring_v1._now(),
                        "vmagent_online": True,
                        "snmp_exporter_online": True,
                    }
                }
                if include_collection_probe_data
                else {}
            ),
        },
    )

    dev_id = _uid("dev-disc")
    asset_id = _uid("asset-disc")
    now = monitoring_v1._now()
    conn = database.get_db_connection()
    try:
        conn.execute(
            """INSERT INTO devices
               (id, asset_id, hostname, ip_address, vendor, platform, model, version, status, role, device_category)
               VALUES (?, ?, 'core-sw-1', '192.0.2.99', 'Cisco', 'iosxe', 'C9300', '17.9.4', 'online', 'core', 'network_device')""",
            (dev_id, asset_id),
        )
        conn.execute(
            """INSERT INTO collector_sweep_state
               (collector, cursor_position, last_run_id, last_started_at, last_completed_at,
                last_eligible, last_selected, last_batch_size, last_successful, last_failed, last_collected, updated_at)
               VALUES ('snmp_hardware_poll', 0, 'run-1', ?, ?, 10, 10, 10, 9, 1, 9, ?)
               ON CONFLICT (collector) DO UPDATE SET last_successful = 9, last_failed = 1, last_completed_at = excluded.last_completed_at""",
            (now, now, now),
        )
        conn.execute(
            """INSERT INTO snmp_hardware_discovery_runs
               (attempt_id, run_id, device_id, tenant_id, asset_id, source_type, component_class,
                status, coverage_complete, discovered_count, rule_version, discovery_version,
                artifact_version, reason_code, reason, started_at, finished_at)
               VALUES (?, ?, ?, 'tenant-default', ?, 'librenms_rule', 'cpu',
                       'success', TRUE, 4, 'v1', 'v1', 'v1', '', '', ?, ?)""",
            (_uid("att"), _uid("run"), dev_id, asset_id, now, now),
        )
        conn.commit()
    finally:
        conn.close()

    admin = {"id": "admin-hw", "role": "Administrator"}
    listed = monitoring_v1.list_collectors(_user=admin)
    local = next(item for item in listed["items"] if item["id"] == "collector-local")
    hw_poller = local["collection_probe"]["hardware_poller"]
    assert hw_poller["state"] == "DEGRADED"
    assert hw_poller["last_successful"] >= 9
    assert hw_poller["last_failed"] >= 1

    # GET /devices/{id}/snmp-discovery returns native Python poller status (not delegated_to_librenms)
    disc = monitoring_v1.device_snmp_discovery(dev_id, _user=admin)
    assert disc["status"] == "discovered"
    assert disc["engine"] == "nexora_python_snmp_poller"
    assert "librenms" not in disc["status"].lower()
    assert disc["identity"]["vendor"] == "Cisco"
    assert len(disc["hardware_discovery"]["runs"]) == 1
    assert disc["hardware_discovery"]["runs"][0]["component_class"] == "cpu"


def test_snmpv3_aes192_aes256_auth_mapping_in_monitoring_compiler():
    creds = [
        {
            "id": "c-192",
            "credential_type": "snmpv3",
            "username": "netops",
            "security_level": "authPriv",
            "auth_protocol": "sha-256",
            "password": "auth-password",
            "priv_protocol": "aes-192",
            "priv_password": "priv-password",
        },
        {
            "id": "c-256c",
            "credential_type": "snmpv3",
            "username": "netops",
            "security_level": "authPriv",
            "auth_protocol": "SHA512",
            "password": "auth-password",
            "priv_protocol": "aes256c",
            "priv_password": "priv-password",
        },
    ]
    rendered = render_auth_aliases(creds, {"c-192": "auth_192", "c-256c": "auth_256c"})["auths"]
    assert rendered["auth_192"]["auth_protocol"] == "SHA256"
    assert rendered["auth_192"]["priv_protocol"] == "AES192"
    assert rendered["auth_256c"]["auth_protocol"] == "SHA512"
    assert rendered["auth_256c"]["priv_protocol"] == "AES256C"

    with pytest.raises(CompileError, match="unsupported SNMPv3 priv_protocol"):
        render_auth_aliases(
            [{**creds[0], "id": "c-bad", "priv_protocol": "RC4"}],
            {"c-bad": "auth_bad"},
        )


def test_two_phase_atomic_swap_restores_destination_on_replace_failure_and_prunes_old(tmp_path, monkeypatch):
    root = tmp_path / "collector"
    store = CollectorArtifactStore(root)
    art1 = compile_artifact([], collector_id="collector-local", config_version=1, output_root=root, use_version_subdir=True)
    art2 = compile_artifact([], collector_id="collector-local", config_version=2, output_root=root, use_version_subdir=True)
    store.publish(art1["artifact_path"], config_version=1)
    assert store.current_version() == 1

    # Simulate failure on the second os.replace (moving temp -> destination) after destination -> .old succeeded
    real_replace = os.replace
    calls = {"count": 0}

    def flaky_replace(src, dst):
        calls["count"] += 1
        if Path(dst) == store.current and ".tmp-" in Path(src).name:
            raise OSError("simulated atomic swap failure")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(OSError, match="simulated atomic swap failure"):
        store._copy_tree_atomic(Path(art2["artifact_path"]), store.current)

    # Original current (v1) must be restored intact and no temp dir left behind
    assert store.current.is_dir()
    assert store.current_version() == 1
    assert not any(".tmp-" in p.name for p in root.iterdir())

    # Orphan .old-* dir is cleaned up by prune()
    orphan_old = root / ".current.old-deadbeef"
    orphan_old.mkdir()
    stats = store.prune(keep_count=5)
    assert stats["pruned_temps"] >= 1
    assert not orphan_old.exists()


def test_storage_protection_concurrency_lock_audit_and_supervisor_health_check(tmp_path, monkeypatch):
    runtime_dir = tmp_path / "vm-runtime"
    runtime_dir.mkdir()
    (runtime_dir / storage_api._RUNTIME_ENV_SYNC_READY_NAME).write_text("READY\n", encoding="ascii")
    (runtime_dir / storage_api._RUNTIME_ENV_SYNC_TRIGGER_NAME).write_text("\n", encoding="ascii")
    monkeypatch.setattr(storage_api, "_runtime_directory", lambda: runtime_dir)

    audits = []
    monkeypatch.setattr(storage_api, "log_audit_event", lambda **kwargs: audits.append(kwargs))

    # Concurrency lock rejects overlapping update with 409
    assert storage_api._storage_update_lock.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as exc:
            storage_api.update_storage_protection(
                storage_api.StorageProtectionUpdate(min_free_disk_space_bytes=5 * 1024**3),
                user={"id": "u-1", "username": "admin", "role": "Administrator"},
            )
        assert exc.value.status_code == 409
        assert exc.value.detail == "STORAGE_PROTECTION_UPDATE_IN_PROGRESS"
    finally:
        storage_api._storage_update_lock.release()

    # Successful update emits MONITORING_STORAGE_PROTECTION_UPDATED audit event
    def fake_sync(_seconds: float):
        lines = (runtime_dir / storage_api._RUNTIME_ENV_SYNC_REQUEST_NAME).read_text(encoding="ascii").splitlines()
        val, req_id = lines[0], lines[1]
        (runtime_dir / storage_api._RUNTIME_CONFIG_NAME).write_text(f"{val}\n{req_id}\n", encoding="ascii")
        (runtime_dir / storage_api._RUNTIME_ENV_SYNC_STATUS_NAME).write_text(
            f'{{"request_id": "{req_id}", "state": "SYNCED"}}',
            encoding="ascii",
        )

    monkeypatch.setattr(storage_api.time, "sleep", fake_sync)
    payload = storage_api.update_storage_protection(
        storage_api.StorageProtectionUpdate(min_free_disk_space_bytes=5 * 1024**3),
        user={"id": "u-1", "username": "admin", "role": "Administrator"},
    )
    assert payload["runtime_state"] == "RESTART_REQUESTED"
    assert any(a["event_type"] == "MONITORING_STORAGE_PROTECTION_UPDATED" and a["status"] == "success" for a in audits)

    # Supervisor script checks http://127.0.0.1:8428/health before write_state RUNNING and uses pure LF
    supervisor_path = Path(__file__).resolve().parents[3] / "monitoring" / "victoriametrics" / "supervisor.sh"
    raw = supervisor_path.read_bytes()
    assert b"\r" not in raw
    text = raw.decode("utf-8")
    assert "http://127.0.0.1:8428/health" in text
    assert text.index("http://127.0.0.1:8428/health") < text.index("write_state RUNNING")
