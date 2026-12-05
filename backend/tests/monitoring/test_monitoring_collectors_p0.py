from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

from api import monitoring_v1
from core.crypto import encrypt_credential
from services.collector_artifact_service import (
    CollectorArtifactStore,
    collector_artifact_root,
    safe_collector_dir_name,
)
from services.monitoring_compiler import render_vmagent_config


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _seed_snmp_credential(conn, cred_id: str, community: str = "public-test") -> None:
    now = monitoring_v1._now()
    conn.execute(
        """INSERT INTO credentials
           (id, credential_name, credential_type, username, encrypted_password, snmp_community, created_at)
           VALUES (?, ?, 'snmpv2', '', '', ?, ?)
           ON CONFLICT (id) DO NOTHING""",
        (cred_id, f"SNMP {cred_id}", encrypt_credential(community), now),
    )


def _seed_site(conn, site_id: str, name: str | None = None) -> None:
    conn.execute(
        """INSERT INTO sites (id, site_code, site_name, status)
           VALUES (?, ?, ?, 'active')
           ON CONFLICT (id) DO NOTHING""",
        (site_id, site_id, name or site_id),
    )


def _seed_device(
    conn,
    *,
    device_id: str,
    asset_id: str = "",
    site_id: str = "",
    ip_address: str = "192.0.2.10",
    snmp_credential_id: str = "",
    hostname: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO devices
           (id, asset_id, hostname, ip_address, platform, status, role, site, site_id,
            device_category, snmp_credential_id)
           VALUES (?, ?, ?, ?, 'h3c_comware', 'online', 'access', ?, ?, 'network_device', ?)""",
        (
            device_id,
            asset_id,
            hostname or f"sw-{device_id}",
            ip_address,
            site_id,
            site_id,
            snmp_credential_id,
        ),
    )


def _seed_collector(
    conn,
    *,
    collector_id: str,
    code: str,
    site_id: str = "",
    collector_type: str = "REMOTE",
    enabled: int = 1,
) -> None:
    now = monitoring_v1._now()
    conn.execute(
        """INSERT INTO monitoring_collectors
           (id, name, code, site_id, collector_type, enabled, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (collector_id, f"Collector {code}", code, site_id, collector_type, enabled, now, now),
    )


def _restricted_site_user(conn, make_user, site_id: str, *, role: str = "Operator") -> dict:
    row = make_user(_uid("scoped-op"), role=role, tenant_id="tenant-default")
    user_id = row["user_id"]
    conn.execute("UPDATE users SET scope_mode = 'restricted' WHERE id = ?", (user_id,))
    conn.execute(
        """INSERT INTO user_resource_scopes
           (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
           VALUES (?, ?, 'asset', 'site', ?, '["view", "update"]', CURRENT_TIMESTAMP)""",
        (_uid("scope"), user_id, site_id),
    )
    return {**row, "id": user_id, "scope_mode": "restricted"}


# ---------------------------------------------------------------------------
# COL-P0-1: Global collector scope guard + collector-scoped compile inputs
# ---------------------------------------------------------------------------


def test_col_p0_1_restricted_user_blocked_from_global_collector_mutations_and_plan_apply(
    isolated_db, make_user, monkeypatch, tmp_path
):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)
    monkeypatch.setattr(monitoring_v1, "_audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(monitoring_v1, "_reload_snmp_exporter_config", lambda: True)
    monkeypatch.setattr(monitoring_v1, "_reload_vmagent_config", lambda: True)
    monkeypatch.setenv("MONITORING_ARTIFACT_ROOT", str(tmp_path))

    site_a = _uid("site-a")
    site_b = _uid("site-b")
    cred_id = _uid("cred")
    remote_global_id = _uid("collector-global")
    site_a_collector_id = _uid("collector-site-a")
    site_b_collector_id = _uid("collector-site-b")

    conn = database.get_db_connection()
    try:
        _seed_site(conn, site_a)
        _seed_site(conn, site_b)
        _seed_snmp_credential(conn, cred_id)
        _seed_device(conn, device_id=_uid("dev-a"), site_id=site_a, ip_address="192.0.2.11", snmp_credential_id=cred_id)
        _seed_device(conn, device_id=_uid("dev-b"), site_id=site_b, ip_address="192.0.2.12", snmp_credential_id=cred_id)
        _seed_collector(conn, collector_id=remote_global_id, code=remote_global_id, site_id="", collector_type="REMOTE")
        _seed_collector(conn, collector_id=site_a_collector_id, code=site_a_collector_id, site_id=site_a, collector_type="REMOTE")
        _seed_collector(conn, collector_id=site_b_collector_id, code=site_b_collector_id, site_id=site_b, collector_type="REMOTE")
        restricted_user = _restricted_site_user(conn, make_user, site_a)
        conn.commit()
    finally:
        conn.close()

    # Restricted user must be rejected with 403 on collector-local compile/publish/rollback and plan apply
    for fn, arg in (
        (monitoring_v1.compile_collector, "collector-local"),
        (monitoring_v1.publish_collector, "collector-local"),
        (monitoring_v1.rollback_collector, "collector-local"),
        (monitoring_v1.compile_collector, remote_global_id),
        (monitoring_v1.apply_monitoring_plan, monitoring_v1.CANONICAL_PLAN_ID),
    ):
        with pytest.raises(HTTPException) as exc:
            fn(arg, _user=restricted_user)
        assert exc.value.status_code == 403
        assert exc.value.detail == "GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE"

    # Restricted user for site-a is rejected on site-b collector, allowed on site-a collector
    with pytest.raises(HTTPException) as exc:
        monitoring_v1.compile_collector(site_b_collector_id, _user=restricted_user)
    assert exc.value.status_code == 403
    assert exc.value.detail == "COLLECTOR_SCOPE_FORBIDDEN"

    site_a_compile = monitoring_v1.compile_collector(site_a_collector_id, _user=restricted_user)
    assert site_a_compile["status"] == "COMPILED"
    assert site_a_compile["assignment_count"] >= 1

    # Unrestricted admin compiling collector-local gets the complete fleet across site_a + site_b
    admin = {"id": "admin-p0", "role": "Administrator"}
    local_compile = monitoring_v1.compile_collector("collector-local", _user=admin)
    assert local_compile["status"] == "COMPILED"
    conn = database.get_db_connection()
    try:
        inputs = monitoring_v1._load_compile_inputs(conn, "collector-local", restricted_user)
        ips = {d["ip_address"] for d in inputs.snmp_devices}
        assert {"192.0.2.11", "192.0.2.12"} <= ips
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# COL-P0-2: asset_id JOIN fixes & collection-health real signals
# ---------------------------------------------------------------------------


def test_col_p0_2_asset_id_joins_and_collection_health_signals(isolated_db, make_user, monkeypatch):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)

    site_id = _uid("site")
    dev_id = _uid("dev")
    asset_id = _uid("asset")
    dev_hw_id = _uid("dev-hw")
    asset_hw_id = _uid("asset-hw")
    now = monitoring_v1._now()

    conn = database.get_db_connection()
    try:
        _seed_site(conn, site_id)
        _seed_device(conn, device_id=dev_id, asset_id=asset_id, site_id=site_id, ip_address="192.0.2.21")
        _seed_device(conn, device_id=dev_hw_id, asset_id=asset_hw_id, site_id=site_id, ip_address="192.0.2.22")
        variant_row = conn.execute(
            "SELECT id, variant_key FROM snmp_module_variants WHERE variant_key = 'generic_ifmib_interface_std'"
        ).fetchone()
        variant_id = variant_row["id"]
        variant_key = variant_row["variant_key"]

        # Assignments keyed by d.asset_id (distinct from d.id)
        for assign_id, aid in ((_uid("assign-vm"), asset_id), (_uid("assign-hw"), asset_hw_id)):
            conn.execute(
                """INSERT INTO monitoring_collection_assignments
                   (id, asset_id, collector_id, module_variant_id, credential_id, auth_alias,
                    interval_seconds, scrape_timeout_seconds, enabled, source_type, source_plan_id,
                    assignment_hash, last_compiled_at, last_config_version, created_at, updated_at)
                   VALUES (?, ?, 'collector-local', ?, 'cred-1', 'auth_deadbeef', 60, 20, 1, 'PLAN', 'plan-1',
                           ?, ?, 1, ?, ?)""",
                (assign_id, aid, variant_id, _uid("hash"), now, now, now),
            )

        # Retired device_collection_status rows that previously triggered MODULE_ERROR -> FAILED
        conn.execute(
            """INSERT INTO device_collection_status
               (device_id, collector, status, error_code, updated_at)
               VALUES (?, 'snmp_interfaces', 'unsupported', 'librenms_interface_rule_unsupported', ?)""",
            (dev_id, now),
        )
        conn.execute(
            """INSERT INTO device_collection_status
               (device_id, collector, status, error_code, updated_at)
               VALUES (?, 'snmp_metrics', 'skipped', 'hardware_sampling_scheduled', ?)""",
            (dev_hw_id, now),
        )

        # Hardware discovery run for dev_hw_id
        conn.execute(
            """INSERT INTO snmp_hardware_discovery_runs
               (attempt_id, run_id, device_id, tenant_id, asset_id, source_type, component_class,
                status, coverage_complete, discovered_count, rule_version, discovery_version,
                artifact_version, reason_code, reason, started_at, finished_at)
               VALUES (?, ?, ?, 'tenant-default', ?, 'librenms_rule', 'temperature',
                       'success', TRUE, 2, 'v1', 'v1', 'v1', '', '', ?, ?)""",
            (_uid("att"), _uid("run"), dev_hw_id, asset_hw_id, now, now),
        )

        # Shadow comparison row keyed by asset_id (distinct from dev_id)
        conn.execute(
            """INSERT INTO monitoring_shadow_comparisons
               (id, asset_id, metric_key, native_value, vm_value, delta, tolerance, status, sampled_at)
               VALUES (?, ?, 'cpu_usage_percent', 12.0, 12.5, 0.5, 0.05, 'MATCH', ?)""",
            (_uid("shadow"), asset_id, now),
        )
        scoped_viewer = _restricted_site_user(conn, make_user, site_id, role="Viewer")
        conn.commit()
    finally:
        conn.close()

    # 1. GET /assignments & GET /devices/{device_id}/assignments
    by_asset = monitoring_v1.list_assignments(collector_id=None, asset_id=asset_id, _user=scoped_viewer)
    assert len(by_asset["items"]) == 1
    assert by_asset["items"][0]["asset_id"] == asset_id

    by_dev_id = monitoring_v1.device_assignments(dev_id, _user=scoped_viewer)
    assert len(by_dev_id["items"]) == 1
    assert by_dev_id["items"][0]["asset_id"] == asset_id

    # 2. GET /shadow-comparisons joined via COALESCE(NULLIF(d.asset_id, ''), d.id)
    shadows = monitoring_v1.shadow_comparisons(asset_id=dev_id, metric_key=None, limit=50, _user=scoped_viewer)
    assert len(shadows["items"]) == 1
    assert shadows["items"][0]["asset_id"] == asset_id

    # 3. GET /collection-health with live vmagent UP target + hardware discovery status
    fresh_ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr(
        monitoring_v1,
        "_fetch_vmagent_active_targets",
        lambda: (
            True,
            [
                {
                    "labels": {"asset_id": asset_id},
                    "discoveredLabels": {"nexora_module": variant_key},
                    "health": "up",
                    "lastScrape": fresh_ts,
                    "lastScrapeDuration": 0.125,
                    "lastError": "",
                }
            ],
        ),
    )
    health = monitoring_v1.collection_health(collector_id="collector-local", _user=scoped_viewer)
    by_aid = {item["asset_id"]: item for item in health["items"]}
    assert set(by_aid) == {asset_id, asset_hw_id}
    assert by_aid[asset_id]["status"] == "OK"
    assert by_aid[asset_id]["error_code"] is None
    assert by_aid[asset_id]["duration_ms"] == 125.0
    # Retired hardware_sampling_scheduled must NOT map to MODULE_ERROR -> FAILED
    assert by_aid[asset_hw_id]["status"] == "OK"
    assert by_aid[asset_hw_id]["error_code"] is None
    assert by_aid[asset_hw_id]["hardware_status"]["discovery_status"] == "success"

    # When vmagent target is down with timeout, reflect real SCRAPE_TIMEOUT -> FAILED
    monkeypatch.setattr(
        monitoring_v1,
        "_fetch_vmagent_active_targets",
        lambda: (
            True,
            [
                {
                    "labels": {"asset_id": asset_id},
                    "discoveredLabels": {"nexora_module": variant_key},
                    "health": "down",
                    "lastScrape": fresh_ts,
                    "lastError": "context deadline exceeded",
                }
            ],
        ),
    )
    degraded = monitoring_v1.collection_health(collector_id="collector-local", _user=scoped_viewer)
    by_aid_down = {item["asset_id"]: item for item in degraded["items"]}
    assert by_aid_down[asset_id]["status"] == "FAILED"
    assert by_aid_down[asset_id]["error_code"] == "SCRAPE_TIMEOUT"


# ---------------------------------------------------------------------------
# COL-P0-3: CompileInputs dataclass & preview-assignments crash fix
# ---------------------------------------------------------------------------


def test_col_p0_3_compile_inputs_dataclass_and_preview_assignments_with_interface_profiles(
    isolated_db, monkeypatch
):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)

    dev_id = _uid("dev-preview")
    asset_id = _uid("asset-preview")
    cred_id = _uid("cred-preview")
    tenant_id = "tenant-preview"

    conn = database.get_db_connection()
    try:
        _seed_snmp_credential(conn, cred_id, community="preview-comm")
        _seed_device(
            conn,
            device_id=dev_id,
            asset_id=asset_id,
            ip_address="192.0.2.31",
            snmp_credential_id=cred_id,
        )
        conn.execute("UPDATE devices SET tenant_id = ? WHERE id = ?", (tenant_id, dev_id))
        # Seed an interface profile so inputs.interface_profiles is non-empty!
        # Previously preview-assignments passed inputs[-1] (a list!) as credential_aliases and crashed.
        conn.execute(
            """INSERT INTO interfaces
               (id, device_id, interface_name, if_index, interface_role, utilization_warn_pct,
                utilization_high_pct, utilization_critical_pct)
               VALUES (?, ?, 'GigabitEthernet0/0/1', 7, 'uplink', 65, 80, 92)""",
            (_uid("if"), dev_id),
        )
        conn.commit()

        inputs = monitoring_v1._load_compile_inputs(conn, "collector-local")
        assert isinstance(inputs, monitoring_v1.CompileInputs)
        assert isinstance(inputs.credential_aliases, dict)
        assert cred_id in inputs.credential_aliases
        assert len(inputs.interface_profiles) >= 1
        profile = inputs.interface_profiles[0]
        initial_config = render_vmagent_config(
            interface_profiles=[profile],
            collector_id="collector-local",
        )
        network_job = next(
            job for job in initial_config["scrape_configs"]
            if job["job_name"] == "network_snmp"
        )
        profile_key = f"ifName;{tenant_id};{asset_id};7"
        initial_thresholds = {
            rule["target_label"]: rule["replacement"]
            for rule in network_job["metric_relabel_configs"]
            if rule.get("source_labels") == ["__name__", "tenant_id", "asset_id", "ifIndex"]
            and re.fullmatch(rule["regex"], profile_key)
            and rule.get("target_label") in {
                "utilization_warn_pct",
                "utilization_high_pct",
                "utilization_critical_pct",
            }
        }
        assert initial_thresholds == {
            "utilization_warn_pct": "65",
            "utilization_high_pct": "80",
            "utilization_critical_pct": "92",
        }
    finally:
        conn.close()

    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE interfaces SET utilization_warn_pct = 70, utilization_high_pct = 85, "
            "utilization_critical_pct = 95 WHERE device_id = ? AND interface_name = ?",
            (dev_id, "GigabitEthernet0/0/1"),
        )
        conn.commit()
        updated_inputs = monitoring_v1._load_compile_inputs(conn, "collector-local")
    finally:
        conn.close()
    updated_config = render_vmagent_config(
        interface_profiles=updated_inputs.interface_profiles,
        collector_id="collector-local",
    )
    updated_network_job = next(
        job for job in updated_config["scrape_configs"]
        if job["job_name"] == "network_snmp"
    )
    updated_thresholds = {
        rule["target_label"]: rule["replacement"]
        for rule in updated_network_job["metric_relabel_configs"]
        if rule.get("source_labels") == ["__name__", "tenant_id", "asset_id", "ifIndex"]
        and re.fullmatch(rule["regex"], profile_key)
        and rule.get("target_label") in {
            "utilization_warn_pct",
            "utilization_high_pct",
            "utilization_critical_pct",
        }
    }
    assert updated_thresholds == {
        "utilization_warn_pct": "70",
        "utilization_high_pct": "85",
        "utilization_critical_pct": "95",
    }

    admin = {"id": "admin-preview", "role": "Administrator"}
    preview = monitoring_v1.preview_device_assignments(dev_id, _user=admin)
    assert preview["device_id"] == dev_id
    assert len(preview["items"]) >= 1
    assert all(item["auth_alias"] == inputs.credential_aliases[cred_id] for item in preview["items"])
    assert all(item["asset_id"] == asset_id for item in preview["items"])


# ---------------------------------------------------------------------------
# COL-P0-4: Collector directory isolation, runtime guard, device claim, probe isolation
# ---------------------------------------------------------------------------


def test_col_p0_4_multi_collector_isolation_device_claim_and_probe_isolation(
    isolated_db, monkeypatch, tmp_path
):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)
    monkeypatch.setattr(monitoring_v1, "_audit", lambda *args, **kwargs: None)
    monkeypatch.setenv("MONITORING_ARTIFACT_ROOT", str(tmp_path))

    reload_calls: list[str] = []
    monkeypatch.setattr(monitoring_v1, "_reload_snmp_exporter_config", lambda: reload_calls.append("snmp") or True)
    monkeypatch.setattr(monitoring_v1, "_reload_vmagent_config", lambda: reload_calls.append("vmagent") or True)

    site_a = _uid("site-a")
    site_b = _uid("site-b")
    cred_id = _uid("cred-iso")
    remote_site_a = _uid("collector-edge-a")
    remote_unscoped = _uid("collector-remote-free")
    secondary_local = _uid("collector-local-2")

    conn = database.get_db_connection()
    try:
        _seed_site(conn, site_a)
        _seed_site(conn, site_b)
        _seed_snmp_credential(conn, cred_id)
        _seed_device(conn, device_id=_uid("dev-a"), site_id=site_a, ip_address="192.0.2.41", snmp_credential_id=cred_id)
        _seed_device(conn, device_id=_uid("dev-b"), site_id=site_b, ip_address="192.0.2.42", snmp_credential_id=cred_id)
        _seed_collector(conn, collector_id=remote_site_a, code=remote_site_a, site_id=site_a, collector_type="EDGE")
        _seed_collector(conn, collector_id=remote_unscoped, code=remote_unscoped, site_id="", collector_type="REMOTE")
        _seed_collector(conn, collector_id=secondary_local, code=secondary_local, site_id=site_b, collector_type="LOCAL")
        conn.commit()
    finally:
        conn.close()

    admin = {"id": "admin-iso", "role": "Administrator"}

    # Primary local collector writes to root/versions/<v> and updates shared runtime/ + reloads both services
    c_local = monitoring_v1.compile_collector("collector-local", _user=admin)
    assert Path(c_local["artifact_path"]).parent == tmp_path.resolve() / "versions"
    p_local = monitoring_v1.publish_collector("collector-local", _user=admin)
    assert p_local["snmp_exporter_reload"] is True
    assert p_local["vmagent_reload"] is True
    assert reload_calls == ["snmp", "vmagent"]
    primary_runtime_targets = (tmp_path / "runtime" / "vmagent" / "targets" / "snmp_targets.yml").read_text(encoding="utf-8")
    assert "192.0.2.41" in primary_runtime_targets
    assert "192.0.2.42" in primary_runtime_targets

    reload_calls.clear()

    # Non-primary site-a collector isolates under collectors/<safe_id>/, claims ONLY site_a device,
    # NEVER touches shared runtime/, and NEVER reloads local snmp-exporter or vmagent!
    c_edge_1 = monitoring_v1.compile_collector(remote_site_a, _user=admin)
    expected_edge_root = collector_artifact_root(tmp_path, remote_site_a)
    assert Path(c_edge_1["artifact_path"]).parent == expected_edge_root / "versions"
    edge_targets_v1 = (Path(c_edge_1["artifact_path"]) / "vmagent" / "targets" / "snmp_targets.yml").read_text(encoding="utf-8")
    assert "192.0.2.41" in edge_targets_v1
    assert "192.0.2.42" not in edge_targets_v1

    p_edge_1 = monitoring_v1.publish_collector(remote_site_a, _user=admin)
    assert p_edge_1["status"] == "APPLIED"
    assert p_edge_1["snmp_exporter_reload"] is None
    assert p_edge_1["vmagent_reload"] is None
    assert reload_calls == []
    assert not (expected_edge_root / "runtime").exists()
    assert (tmp_path / "runtime" / "vmagent" / "targets" / "snmp_targets.yml").read_text(encoding="utf-8") == primary_runtime_targets

    # Compile + publish a v2 on edge collector, then rollback: still zero shared runtime writes or local reloads
    c_edge_2 = monitoring_v1.compile_collector(remote_site_a, body=monitoring_v1.CompileRequest(config_version=2), _user=admin)
    assert c_edge_2["config_version"] == 2
    monitoring_v1.publish_collector(remote_site_a, _user=admin)
    rb_edge = monitoring_v1.rollback_collector(remote_site_a, _user=admin)
    assert rb_edge["status"] == "ROLLED_BACK"
    assert rb_edge["config_version"] == 1
    assert rb_edge["snmp_exporter_reload"] is None
    assert rb_edge["vmagent_reload"] is None
    assert reload_calls == []
    assert (tmp_path / "runtime" / "vmagent" / "targets" / "snmp_targets.yml").read_text(encoding="utf-8") == primary_runtime_targets

    # Non-primary unscoped collector grabs ZERO unbound CMDB devices
    c_free = monitoring_v1.compile_collector(remote_unscoped, _user=admin)
    assert c_free["assignment_count"] == 0

    # Secondary LOCAL collector does NOT share primary local runtime / vmagent target probe
    probe_result = {
        "runtime_status": "ONLINE",
        "runtime_probe": "LOCAL_COMPONENT_HEALTH",
        "runtime_checked_at": "2026-12-02T00:00:00+00:00",
        "runtime_components": {"vmagent": "ONLINE", "snmp_exporter": "ONLINE"},
        "_collection_probe_data": {
            "api_ok": True,
            "api_error_code": None,
            "target_count": 2,
            "healthy_count": 2,
            "failed_count": 0,
            "waiting_count": 0,
            "stale_count": 0,
            "last_scrape_at": "2026-12-02T00:00:00Z",
            "vmagent_online": True,
            "snmp_exporter_online": True,
        },
    }
    monkeypatch.setattr(monitoring_v1, "_probe_local_collector_runtime", lambda **_kwargs: dict(probe_result))
    listed = monitoring_v1.list_collectors(_user=admin)
    by_id = {item["id"]: item for item in listed["items"]}
    assert by_id["collector-local"]["runtime_status"] == "ONLINE"
    assert by_id["collector-local"]["collection_probe"]["state"] == "HEALTHY"
    assert by_id[secondary_local]["runtime_status"] == "UNKNOWN"
    assert by_id[secondary_local]["runtime_probe"] == "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED"
    assert by_id[secondary_local]["collection_probe"]["state"] == "UNKNOWN"
    assert by_id[secondary_local]["collection_probe"]["error_code"] == "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED"

    sec_test = monitoring_v1.test_collector(secondary_local, _user=admin)
    assert sec_test["status"] == "UNKNOWN"
    assert sec_test["runtime_probe"] == "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED"

    # Path traversal safety check
    assert ".." not in safe_collector_dir_name("../etc/passwd")


# ---------------------------------------------------------------------------
# COL-P0-5: Env endpoints, vmagent /-/reload, and artifact + DB snapshot GC
# ---------------------------------------------------------------------------


def test_col_p0_5_env_urls_and_vmagent_reload_on_publish_and_rollback(isolated_db, monkeypatch, tmp_path):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)
    monkeypatch.setattr(monitoring_v1, "_audit", lambda *args, **kwargs: None)
    monkeypatch.setenv("MONITORING_ARTIFACT_ROOT", str(tmp_path))
    monkeypatch.setenv("MONITORING_VMAGENT_URL", "http://127.0.0.1:18429/")
    monkeypatch.setenv("MONITORING_SNMP_EXPORTER_URL", "http://127.0.0.1:19116/")

    http_calls: list[tuple[str, str]] = []
    vmagent_reload_should_fail = {"fail": False}

    class _FakeResp:
        def __init__(self, status: int = 200, body: bytes = b"ok"):
            self.status = status
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeOpener:
        def open(self, req, timeout=3):
            http_calls.append((req.get_method(), req.full_url))
            if req.full_url.endswith("18429/-/reload") and vmagent_reload_should_fail["fail"]:
                return _FakeResp(status=503)
            return _FakeResp(status=200)

    monkeypatch.setattr(monitoring_v1, "build_opener", lambda *args: _FakeOpener())

    assert monitoring_v1._reload_snmp_exporter_config() is True
    assert monitoring_v1._reload_vmagent_config() is True
    assert ("POST", "http://127.0.0.1:19116/-/reload") in http_calls
    assert ("POST", "http://127.0.0.1:18429/-/reload") in http_calls

    http_calls.clear()
    admin = {"id": "admin-reload", "role": "Administrator"}
    c1 = monitoring_v1.compile_collector("collector-local", body=monitoring_v1.CompileRequest(config_version=1), _user=admin)
    assert c1["config_version"] == 1
    p1 = monitoring_v1.publish_collector("collector-local", _user=admin)
    assert p1["snmp_exporter_reload"] is True
    assert p1["vmagent_reload"] is True
    assert ("POST", "http://127.0.0.1:19116/-/reload") in http_calls
    assert ("POST", "http://127.0.0.1:18429/-/reload") in http_calls

    # If vmagent reload fails on v2 publish, return 503 VMAGENT_RELOAD_PENDING and keep marker RELOAD_PENDING
    monitoring_v1.compile_collector("collector-local", body=monitoring_v1.CompileRequest(config_version=2), _user=admin)
    vmagent_reload_should_fail["fail"] = True
    with pytest.raises(HTTPException) as exc:
        monitoring_v1.publish_collector("collector-local", _user=admin)
    assert exc.value.status_code == 503
    assert isinstance(exc.value.detail, dict)
    assert exc.value.detail["code"] == "VMAGENT_RELOAD_PENDING"
    assert exc.value.detail["artifact_written"] is True
    assert exc.value.detail["reload_status"] == {"snmp_exporter": True, "vmagent": False}
    marker = json.loads((tmp_path / "runtime" / "current_version.json").read_text(encoding="utf-8"))
    assert marker["status"] == "RELOAD_PENDING"

    # Once vmagent recovers, publish succeeds and rollback reloads BOTH snmp-exporter and vmagent
    vmagent_reload_should_fail["fail"] = False
    p2 = monitoring_v1.publish_collector("collector-local", _user=admin)
    assert p2["status"] == "APPLIED"
    assert p2["vmagent_reload"] is True

    http_calls.clear()
    rb = monitoring_v1.rollback_collector("collector-local", _user=admin)
    assert rb["status"] == "ROLLED_BACK"
    assert rb["config_version"] == 1
    assert rb["snmp_exporter_reload"] is True
    assert rb["vmagent_reload"] is True
    assert ("POST", "http://127.0.0.1:19116/-/reload") in http_calls
    assert ("POST", "http://127.0.0.1:18429/-/reload") in http_calls


def test_col_p0_5_retention_gc_prunes_old_versions_temps_legacy_and_db_snapshots(
    isolated_db, monkeypatch, tmp_path
):
    database = isolated_db["module"]
    monkeypatch.setattr(monitoring_v1, "get_db_connection", database.get_db_connection)
    monkeypatch.setattr(monitoring_v1, "_audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(monitoring_v1, "_reload_snmp_exporter_config", lambda: True)
    monkeypatch.setattr(monitoring_v1, "_reload_vmagent_config", lambda: True)
    monkeypatch.setenv("MONITORING_ARTIFACT_ROOT", str(tmp_path))
    monkeypatch.setenv("MONITORING_ARTIFACT_RETENTION_COUNT", "2")

    admin = {"id": "admin-gc", "role": "Administrator"}

    # Compile & publish v1 and v2 (so previous=1, current=2)
    for ver in (1, 2):
        monitoring_v1.compile_collector("collector-local", body=monitoring_v1.CompileRequest(config_version=ver), _user=admin)
        monitoring_v1.publish_collector("collector-local", _user=admin)

    # Plant leftover .tmp-* dirs and a legacy duplicate artifact-v00000001 outside versions/
    leftover_root_tmp = tmp_path / ".current.tmp-deadbeef"
    leftover_ver_tmp = tmp_path / "versions" / ".00000001.tmp-cafebabe"
    legacy_dup = tmp_path / "artifact-v00000001"
    for path in (leftover_root_tmp, leftover_ver_tmp, legacy_dup):
        path.mkdir(parents=True, exist_ok=True)
        (path / "stale.txt").write_text("stale", encoding="utf-8")

    # Compile v3, v4, v5 (without publishing) -> v1(previous) & v2(current/APPLIED) stay protected,
    # while v3 is pruned when v5 runs (retention=2 keeps {4, 5} + protected {1, 2})!
    for ver in (3, 4, 5):
        res = monitoring_v1.compile_collector("collector-local", body=monitoring_v1.CompileRequest(config_version=ver), _user=admin)
        assert res["config_version"] == ver

    # No duplicate artifact-v* outside versions/, and temp leftovers cleaned
    assert not leftover_root_tmp.exists()
    assert not leftover_ver_tmp.exists()
    assert not legacy_dup.exists()
    assert list(tmp_path.glob("artifact-v*")) == []

    # Version dirs on disk: 00000001 (previous), 00000002 (current/APPLIED), 00000004 & 00000005 (top 2); 00000003 pruned!
    remaining_dirs = sorted(p.name for p in (tmp_path / "versions").iterdir() if p.is_dir())
    assert remaining_dirs == ["00000001", "00000002", "00000004", "00000005"]

    # DB snapshots: v3 pruned, while v1(previous), v2(current/LKG), v4, v5 preserved
    conn = database.get_db_connection()
    try:
        snap_versions = [
            int(row["config_version"])
            for row in conn.execute(
                "SELECT config_version FROM monitoring_target_snapshots WHERE collector_id = 'collector-local' ORDER BY config_version"
            ).fetchall()
        ]
    finally:
        conn.close()
    assert 3 not in snap_versions
    assert {1, 2, 4, 5} <= set(snap_versions)

    # Publish v5 -> now previous=2, current=5; v1 is no longer protected and gets pruned!
    monitoring_v1.publish_collector("collector-local", _user=admin)
    remaining_after_publish = sorted(p.name for p in (tmp_path / "versions").iterdir() if p.is_dir())
    assert "00000001" not in remaining_after_publish
    assert remaining_after_publish == ["00000002", "00000004", "00000005"]
    store = CollectorArtifactStore(tmp_path)
    assert store.current_version() == 5
    assert store.previous_version() == 2
