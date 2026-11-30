"""PR-02 PostgreSQL regression tests for CMDB asset DTO sanitization (C-01) and scope enforcement (C-05).

Closes:
  - C-01: Explicit safe DTO for CMDB asset inventory/export redacting snmp_community,
    passwords, vault paths, and internal credential references (boolean status flags only).
  - C-05: Tenant/site/device-group scope enforcement across CMDB asset tree, asset list,
    resource search, CMDB device list, interface sync target selection, active job reuse,
    job detail/target inspection, and ODF device-interface lookup.
"""

from __future__ import annotations

import json
from typing import Any

from api import assets
import core.rbac as rbac_module
import core.tenant_policy as tenant_policy
from services import job_service, job_worker, rack_scope_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    seed_two_tenant_topology,
    unique_id,
)


def _enable_tenant_isolation(monkeypatch) -> None:
    monkeypatch.setattr(tenant_policy, "TENANT_ISOLATION_ENABLED", True)
    monkeypatch.setattr(rbac_module, "TENANT_ISOLATION_ENABLED", True)
    monkeypatch.setattr(rack_scope_service, "TENANT_ISOLATION_ENABLED", True)

_FORBIDDEN_SECRET_KEYS = frozenset({
    "password",
    "normal_password",
    "admin_password",
    "enable_password",
    "snmp_community",
    "vault_path",
    "credential_id",
    "admin_credential_id",
    "snmp_credential_id",
    "credential_source",
    "private_key",
    "secret",
})


def _collect_json_keys_and_strings(node: Any, path: str = "$") -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Recursively collect every (json_path, key) and (json_path, string_value)."""
    keys: list[tuple[str, str]] = []
    strings: list[tuple[str, str]] = []
    if isinstance(node, dict):
        for k, v in node.items():
            child_path = f"{path}.{k}"
            keys.append((child_path, str(k)))
            sub_k, sub_s = _collect_json_keys_and_strings(v, child_path)
            keys.extend(sub_k)
            strings.extend(sub_s)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            sub_k, sub_s = _collect_json_keys_and_strings(item, f"{path}[{idx}]")
            keys.extend(sub_k)
            strings.extend(sub_s)
    elif isinstance(node, str):
        strings.append((path, node))
    return keys, strings


def _create_online_network_device(
    isolated_db,
    *,
    site_id: str,
    tenant_id: str,
    hostname: str,
    ip_address: str,
) -> tuple[dict[str, Any], str]:
    """Create a physical asset + online network device row and return (asset, device_id)."""
    asset = assets.create_asset(
        assets.AssetCreate(
            asset_type="network_device",
            asset_tag=unique_id("tag"),
            hostname=hostname,
            site_id=site_id,
            management_ip=ip_address,
            vendor="Huawei",
            model="CE6865",
            platform="huawei_vrp",
            device_role="switch",
            device_category="switch",
        )
    )
    conn = isolated_db["module"].get_db_connection()
    try:
        row = conn.execute(
            "SELECT id FROM devices WHERE asset_id = ? LIMIT 1",
            (asset["id"],),
        ).fetchone()
        if row:
            device_id = str(row["id"])
            conn.execute(
                """UPDATE devices
                      SET status = 'online', tenant_id = ?, site_id = ?, platform = 'huawei_vrp',
                          vendor = 'Huawei', role = 'switch', device_category = 'switch'
                    WHERE id = ?""",
                (tenant_id, site_id, device_id),
            )
        else:
            device_id = unique_id("dev")
            conn.execute(
                """INSERT INTO devices (
                       id, tenant_id, asset_id, hostname, ip_address, platform,
                       status, compliance, site, site_id, vendor, role, device_category
                   ) VALUES (?, ?, ?, ?, ?, 'huawei_vrp', 'online', 'compliant', ?, ?, 'Huawei', 'switch', 'switch')""",
                (device_id, tenant_id, asset["id"], hostname, ip_address, site_id, site_id),
            )
        conn.execute(
            """INSERT INTO interfaces (id, device_id, interface_name, admin_status, oper_status)
               VALUES (?, ?, 'GE1/0/1', 'up', 'up')""",
            (unique_id("if"), device_id),
        )
        conn.commit()
    finally:
        conn.close()
    return asset, device_id


def test_pr02_c01_cmdb_assets_explicit_dto_and_recursive_secret_redaction(isolated_db, make_user, monkeypatch):
    """C-01: /api/cmdb/assets must project only explicit safe DTO fields with recursive zero-secret guarantee."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    secret_sentinels = [
        "SENTINEL_PRIMARY_PASS_991",
        "SENTINEL_NORMAL_PASS_992",
        "SENTINEL_ADMIN_PASS_993",
        "SENTINEL_ENABLE_PASS_994",
        "SENTINEL_SNMP_COMM_995",
        "vault://secret/data/nexora/do-not-leak-996",
        "cred-internal-normal-997",
        "cred-internal-admin-998",
        "cred-internal-snmp-999",
    ]
    expected_hostname = unique_id("c01-sw")
    asset, _ = _create_online_network_device(
        isolated_db,
        site_id=env.site_a1,
        tenant_id=env.tenant_a,
        hostname=expected_hostname,
        ip_address="192.0.2.150",
    )

    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """UPDATE physical_assets
                  SET password = ?, normal_password = ?, admin_password = ?, enable_password = ?,
                      snmp_community = ?, vault_path = ?,
                      credential_id = ?, admin_credential_id = ?, snmp_credential_id = ?,
                      credential_source = 'vault'
                WHERE id = ?""",
            (*secret_sentinels, asset["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    for persona in (env.operator_a1, env.admin_a):
        resp = api_request("GET", "/api/cmdb/assets", headers=env.headers(persona))
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        items = payload["data"]["items"]
        target = next((item for item in items if item["id"] == asset["id"]), None)
        assert target is not None, f"Expected asset {asset['id']} in /api/cmdb/assets response"

        keys, strings = _collect_json_keys_and_strings(payload)
        leaked_keys = [(p, k) for p, k in keys if k.lower() in _FORBIDDEN_SECRET_KEYS]
        assert not leaked_keys, f"Forbidden secret/credential keys leaked in /api/cmdb/assets: {leaked_keys}"

        for sentinel in secret_sentinels:
            leaked_vals = [(p, s) for p, s in strings if sentinel in s]
            assert not leaked_vals, f"Secret sentinel {sentinel!r} leaked at {leaked_vals}"

        # Boolean presence flags must accurately reflect configured secrets/bindings.
        assert target["password_set"] is True
        assert target["normal_password_set"] is True
        assert target["admin_password_set"] is True
        assert target["enable_password_set"] is True
        assert target["snmp_community_set"] is True
        assert target["credential_bound"] is True
        assert target["admin_credential_bound"] is True
        assert target["snmp_credential_bound"] is True
        assert target["hostname"] == expected_hostname
        assert target["site_id"] == env.site_a1


def test_pr02_c05_cmdb_asset_tree_list_resources_devices_and_odf_lookup_scoped(isolated_db, make_user, monkeypatch):
    """C-05: CMDB asset tree, list, resource search, devices, and ODF interface lookup enforce tenant/site scope."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    asset_a1, dev_a1 = _create_online_network_device(
        isolated_db, site_id=env.site_a1, tenant_id=env.tenant_a,
        hostname=unique_id("c05-a1"), ip_address="192.0.2.161",
    )
    asset_a2, dev_a2 = _create_online_network_device(
        isolated_db, site_id=env.site_a2, tenant_id=env.tenant_a,
        hostname=unique_id("c05-a2"), ip_address="192.0.2.162",
    )
    asset_b1, dev_b1 = _create_online_network_device(
        isolated_db, site_id=env.site_b1, tenant_id=env.tenant_b,
        hostname=unique_id("c05-b1"), ip_address="192.0.2.163",
    )

    # 1. /api/cmdb/assets/tree (default single-org site scope + multi-tenant admin isolation)
    tree_op_a1 = api_request("GET", "/api/cmdb/assets/tree", headers=env.headers(env.operator_a1))
    assert tree_op_a1.status_code == 200, tree_op_a1.text
    assert {row["site_id"] for row in tree_op_a1.json()["data"]["items"]} == {env.site_a1}

    tree_op_b1 = api_request("GET", "/api/cmdb/assets/tree", headers=env.headers(env.operator_b1))
    assert tree_op_b1.status_code == 200, tree_op_b1.text
    assert {row["site_id"] for row in tree_op_b1.json()["data"]["items"]} == {env.site_b1}

    # Enable tenant isolation to also prove tenant-scoped Administrator boundaries.
    _enable_tenant_isolation(monkeypatch)
    tree_admin_a = api_request("GET", "/api/cmdb/assets/tree", headers=env.headers(env.admin_a))
    assert tree_admin_a.status_code == 200, tree_admin_a.text
    assert {row["site_id"] for row in tree_admin_a.json()["data"]["items"]} == {env.site_a1, env.site_a2}

    # 2. /api/cmdb/assets (unfiltered + explicit unauthorized site_id query)
    list_op_a1 = api_request("GET", "/api/cmdb/assets", headers=env.headers(env.operator_a1))
    assert list_op_a1.status_code == 200, list_op_a1.text
    assert {item["id"] for item in list_op_a1.json()["data"]["items"]} == {asset_a1["id"]}
    assert list_op_a1.json()["data"]["total"] == 1

    for forbidden_site in (env.site_a2, env.site_b1):
        list_forbidden = api_request(
            "GET",
            f"/api/cmdb/assets?site_id={forbidden_site}",
            headers=env.headers(env.operator_a1),
        )
        assert list_forbidden.status_code == 200, list_forbidden.text
        assert list_forbidden.json()["data"]["items"] == []
        assert list_forbidden.json()["data"]["total"] == 0

    list_admin_a = api_request("GET", "/api/cmdb/assets", headers=env.headers(env.admin_a))
    assert list_admin_a.status_code == 200, list_admin_a.text
    assert {item["id"] for item in list_admin_a.json()["data"]["items"]} == {asset_a1["id"], asset_a2["id"]}

    # 3. /api/cmdb/resources
    res_op_a1 = api_request("GET", "/api/cmdb/resources", headers=env.headers(env.operator_a1))
    assert res_op_a1.status_code == 200, res_op_a1.text
    assert {item["device_id"] for item in res_op_a1.json()["data"]["items"]} == {dev_a1}

    res_admin_a = api_request("GET", "/api/cmdb/resources", headers=env.headers(env.admin_a))
    assert res_admin_a.status_code == 200, res_admin_a.text
    assert {item["device_id"] for item in res_admin_a.json()["data"]["items"]} == {dev_a1, dev_a2}

    # 4. /api/cmdb/devices
    dev_list_a1 = api_request("GET", "/api/cmdb/devices", headers=env.headers(env.operator_a1))
    assert dev_list_a1.status_code == 200, dev_list_a1.text
    assert {item["id"] for item in dev_list_a1.json()["data"]} == {dev_a1}

    dev_list_b1 = api_request("GET", "/api/cmdb/devices", headers=env.headers(env.operator_b1))
    assert dev_list_b1.status_code == 200, dev_list_b1.text
    assert {item["id"] for item in dev_list_b1.json()["data"]} == {dev_b1}

    # 5. /api/odf/lookup/devices/{device_id}/interfaces
    odf_if_ok = api_request(
        "GET",
        f"/api/odf/lookup/devices/{dev_a1}/interfaces",
        headers=env.headers(env.operator_a1),
    )
    assert odf_if_ok.status_code == 200, odf_if_ok.text
    assert len(odf_if_ok.json()["data"]) >= 1

    for forbidden_dev in (dev_a2, dev_b1):
        odf_if_denied = api_request(
            "GET",
            f"/api/odf/lookup/devices/{forbidden_dev}/interfaces",
            headers=env.headers(env.operator_a1),
        )
        assert odf_if_denied.status_code == 403, odf_if_denied.text


def test_pr02_c05_cmdb_interface_sync_scope_isolation_and_job_reuse(isolated_db, make_user, monkeypatch):
    """C-05: Interface sync targets, active job reuse, and job inspection enforce tenant/site boundaries."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    _enable_tenant_isolation(monkeypatch)
    # Keep queued jobs active deterministically without executing SSH background workers.
    monkeypatch.setattr(job_worker, "run_job", lambda job_id: None)

    _, dev_a1 = _create_online_network_device(
        isolated_db, site_id=env.site_a1, tenant_id=env.tenant_a,
        hostname=unique_id("sync-a1"), ip_address="192.0.2.171",
    )
    _, dev_a2 = _create_online_network_device(
        isolated_db, site_id=env.site_a2, tenant_id=env.tenant_a,
        hostname=unique_id("sync-a2"), ip_address="192.0.2.172",
    )
    _, dev_b1 = _create_online_network_device(
        isolated_db, site_id=env.site_b1, tenant_id=env.tenant_b,
        hostname=unique_id("sync-b1"), ip_address="192.0.2.173",
    )

    # 1. operator_a1 starts interface sync -> targets ONLY dev_a1.
    sync_a1 = api_request("POST", "/api/cmdb/interfaces/sync", headers=env.headers(env.operator_a1))
    assert sync_a1.status_code == 202, sync_a1.text
    data_a1 = sync_a1.json()["data"]
    job_a1_id = data_a1["job_id"]
    assert {t["target_id"] for t in data_a1["job"]["targets"]} == {dev_a1}

    # 2. Same-scope repeat call reuses job_a1.
    sync_a1_again = api_request("POST", "/api/cmdb/interfaces/sync", headers=env.headers(env.operator_a1))
    assert sync_a1_again.status_code == 202, sync_a1_again.text
    assert sync_a1_again.json()["data"]["reused"] is True
    assert sync_a1_again.json()["data"]["job_id"] == job_a1_id

    # 3. Cross-tenant operator_b1 MUST NOT reuse job_a1; creates a scoped job targeting ONLY dev_b1.
    sync_b1 = api_request("POST", "/api/cmdb/interfaces/sync", headers=env.headers(env.operator_b1))
    assert sync_b1.status_code == 202, sync_b1.text
    data_b1 = sync_b1.json()["data"]
    job_b1_id = data_b1["job_id"]
    assert job_b1_id != job_a1_id
    assert data_b1.get("reused") is not True
    assert {t["target_id"] for t in data_b1["job"]["targets"]} == {dev_b1}

    # 4. Tenant admin_a MUST NOT reuse site-only job_a1 or tenant_b job_b1; targets {dev_a1, dev_a2}.
    sync_admin_a = api_request("POST", "/api/cmdb/interfaces/sync", headers=env.headers(env.admin_a))
    assert sync_admin_a.status_code == 202, sync_admin_a.text
    data_admin_a = sync_admin_a.json()["data"]
    job_admin_a_id = data_admin_a["job_id"]
    assert job_admin_a_id not in {job_a1_id, job_b1_id}
    assert {t["target_id"] for t in data_admin_a["job"]["targets"]} == {dev_a1, dev_a2}

    # 5. GET /api/cmdb/interfaces/sync/{job_id} scope checks:
    # 5a. viewer_a1 (site_a1) and admin_a (tenant_a) can view job_a1; operator_b1 gets 403.
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_a1_id}", headers=env.headers(env.viewer_a1)).status_code == 200
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_a1_id}", headers=env.headers(env.admin_a)).status_code == 200
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_a1_id}", headers=env.headers(env.operator_b1)).status_code == 403

    # 5b. Broader tenant_a job (covering site_a1 + site_a2) is DENIED to site_a1-only operator/viewer and tenant_b.
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_admin_a_id}", headers=env.headers(env.operator_a1)).status_code == 403
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_admin_a_id}", headers=env.headers(env.viewer_a1)).status_code == 403
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_admin_a_id}", headers=env.headers(env.operator_b1)).status_code == 403

    # 5c. Cross-tenant job_b1 is DENIED to tenant_a admin_a and operator_a1.
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_b1_id}", headers=env.headers(env.admin_a)).status_code == 403
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{job_b1_id}", headers=env.headers(env.operator_a1)).status_code == 403

    # 6. Legacy interface_collection job without auth_scope containing unauthorized dev_a2 is DENIED to operator_a1.
    legacy_job = job_service.create_job(
        job_type="interface_collection",
        task_name="Legacy unscoped interface sync",
        created_by="legacy-admin",
        targets=[{"target_id": dev_a2, "target_type": "device", "site_id": env.site_a2, "vendor": "Huawei"}],
        steps=["collect_interface_status"],
        scope={"collector": "cmdb_cli_snapshot_v1", "cmdb_cli_only": True},
    )
    assert api_request("GET", f"/api/cmdb/interfaces/sync/{legacy_job['id']}", headers=env.headers(env.operator_a1)).status_code == 403

    # 7. Operator without asset:update scope is denied 403 on POST /api/cmdb/interfaces/sync.
    no_asset_op = make_user(unique_id("noasset-op"), role="Operator", tenant_id=env.tenant_a)
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """INSERT INTO user_resource_scopes (
                   id, user_id, resource_type, scope_type, scope_id, actions_json, created_at
               ) VALUES (?, ?, 'asset', 'site', ?, ?, CURRENT_TIMESTAMP)""",
            (unique_id("scope"), no_asset_op["user_id"], env.site_a1, json.dumps(["view"])),
        )
        conn.commit()
    finally:
        conn.close()
    no_asset_token = f"tok-{no_asset_op['username']}"
    env._tokens[no_asset_token] = {
        "user_id": no_asset_op["user_id"],
        "id": no_asset_op["user_id"],
        "username": no_asset_op["username"],
        "role": "Operator",
        "tenant_id": env.tenant_a,
    }
    denied_sync = api_request(
        "POST",
        "/api/cmdb/interfaces/sync",
        headers={"Authorization": f"Bearer {no_asset_token}"},
    )
    assert denied_sync.status_code == 403, denied_sync.text


def test_pr02_c05_generic_job_list_filters_cmdb_jobs_by_all_current_targets(
    isolated_db, make_user, monkeypatch
):
    """C-05: Generic job listings expose CMDB collection jobs only when every target is in scope."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    _enable_tenant_isolation(monkeypatch)
    monkeypatch.setattr(job_worker, "run_job", lambda _job_id: None)

    for site_id, tenant_id, hostname, ip_address in (
        (env.site_a1, env.tenant_a, "jobs-a1", "192.0.2.191"),
        (env.site_a2, env.tenant_a, "jobs-a2", "192.0.2.192"),
        (env.site_b1, env.tenant_b, "jobs-b1", "192.0.2.193"),
    ):
        _create_online_network_device(
            isolated_db,
            site_id=site_id,
            tenant_id=tenant_id,
            hostname=unique_id(hostname),
            ip_address=ip_address,
        )

    job_ids: dict[str, str] = {}
    for key, persona in (
        ("site_a1", env.operator_a1),
        ("tenant_a", env.admin_a),
        ("tenant_b", env.operator_b1),
    ):
        response = api_request(
            "POST", "/api/cmdb/interfaces/sync", headers=env.headers(persona)
        )
        assert response.status_code == 202, response.text
        job_ids[key] = response.json()["data"]["job_id"]

    site_a1_list = api_request(
        "GET", "/api/jobs?page=1&page_size=100", headers=env.headers(env.operator_a1)
    )
    assert site_a1_list.status_code == 200, site_a1_list.text
    site_a1_data = site_a1_list.json()
    assert {job["id"] for job in site_a1_data["items"]} == {job_ids["site_a1"]}
    assert site_a1_data["total"] == 1

    tenant_a_list = api_request(
        "GET", "/api/jobs?page=1&page_size=100", headers=env.headers(env.admin_a)
    )
    assert tenant_a_list.status_code == 200, tenant_a_list.text
    tenant_a_data = tenant_a_list.json()
    assert {job["id"] for job in tenant_a_data["items"]} == {
        job_ids["site_a1"], job_ids["tenant_a"]
    }
    assert tenant_a_data["total"] == 2
    assert job_ids["tenant_b"] not in {job["id"] for job in tenant_a_data["items"]}


def test_pr02_c05_worker_execution_reauthorizes_revoked_user_deactivated_user_and_migrated_device(
    isolated_db, make_user, monkeypatch
):
    """C-05 (worker): job_worker must re-verify initiator status, role/scope, and device ownership before calling collector."""
    from services import cmdb_cli_collection_service

    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    _enable_tenant_isolation(monkeypatch)

    collector_calls: list[str] = []
    monkeypatch.setattr(
        cmdb_cli_collection_service,
        "collect_cmdb_interface_status_target",
        lambda device_id: collector_calls.append(device_id) or {
            "success": True,
            "device_id": device_id,
            "transport_policy": "cmdb_cli_only",
        },
    )

    asset_a1, dev_a1 = _create_online_network_device(
        isolated_db, site_id=env.site_a1, tenant_id=env.tenant_a,
        hostname=unique_id("worker-a1"), ip_address="192.0.2.181",
    )

    # Helper: enqueue via HTTP with background worker deferred until we mutate DB state.
    def _enqueue_as(user_persona: dict) -> str:
        saved_run_job = job_worker.run_job
        monkeypatch.setattr(job_worker, "run_job", lambda _job_id: None)
        try:
            resp = api_request("POST", "/api/cmdb/interfaces/sync", headers=env.headers(user_persona))
            assert resp.status_code == 202, resp.text
            return resp.json()["data"]["job_id"]
        finally:
            monkeypatch.setattr(job_worker, "run_job", saved_run_job)

    # 1. Permission revoked after queueing -> worker MUST NOT invoke collector.
    job_revoked = _enqueue_as(env.operator_a1)
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """UPDATE user_resource_scopes
                  SET actions_json = ?
                WHERE user_id = ? AND resource_type = 'asset'""",
            (json.dumps(["view"]), env.operator_a1["user_id"]),
        )
        conn.commit()
    finally:
        conn.close()

    res_revoked = job_worker.run_job(job_revoked)
    assert res_revoked["status"] == "failed", res_revoked
    assert collector_calls == [], f"Collector must not run after permission revocation: {collector_calls}"

    # Restore update scope, then test Case 2: Account deactivated after queueing.
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """UPDATE user_resource_scopes
                  SET actions_json = ?
                WHERE user_id = ? AND resource_type = 'asset'""",
            (json.dumps(["view", "create", "update", "delete", "verify"]), env.operator_a1["user_id"]),
        )
        conn.commit()
    finally:
        conn.close()

    job_inactive = _enqueue_as(env.operator_a1)
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE users SET status = 'inactive' WHERE id = ?", (env.operator_a1["user_id"],))
        conn.commit()
    finally:
        conn.close()

    res_inactive = job_worker.run_job(job_inactive)
    assert res_inactive["status"] == "failed", res_inactive
    assert collector_calls == [], f"Collector must not run for deactivated initiator: {collector_calls}"

    # Reactivate operator_a1, then test Case 3: Device moved to unauthorized site_a2 after queueing.
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE users SET status = 'active' WHERE id = ?", (env.operator_a1["user_id"],))
        conn.commit()
    finally:
        conn.close()

    job_moved = _enqueue_as(env.operator_a1)
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE physical_assets SET site_id = ? WHERE id = ?", (env.site_a2, asset_a1["id"]))
        conn.execute("UPDATE devices SET site_id = ?, site = ? WHERE id = ?", (env.site_a2, env.site_a2, dev_a1))
        conn.commit()
    finally:
        conn.close()

    res_moved = job_worker.run_job(job_moved)
    assert res_moved["status"] == "failed", res_moved
    assert collector_calls == [], f"Collector must not run after device migrated out of scope: {collector_calls}"

    # Move device back to site_a1 -> Case 4: Authorized active initiator executes collector cleanly.
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE physical_assets SET site_id = ? WHERE id = ?", (env.site_a1, asset_a1["id"]))
        conn.execute("UPDATE devices SET site_id = ?, site = ? WHERE id = ?", (env.site_a1, env.site_a1, dev_a1))
        conn.commit()
    finally:
        conn.close()

    job_ok = _enqueue_as(env.operator_a1)
    res_ok = job_worker.run_job(job_ok)
    assert res_ok["status"] == "succeeded", res_ok
    assert collector_calls == [dev_a1]


def test_pr02_c01_interface_sync_job_detail_redacts_secret_sentinels_recursively(
    isolated_db, make_user, monkeypatch
):
    """C-01 (job results): Interface collection job detail endpoints must never expose credential keys or sentinels."""
    from services import cmdb_cli_collection_service

    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    _enable_tenant_isolation(monkeypatch)

    _, dev_a1 = _create_online_network_device(
        isolated_db, site_id=env.site_a1, tenant_id=env.tenant_a,
        hostname=unique_id("c01-job-a1"), ip_address="192.0.2.185",
    )

    secret_sentinels = [
        "SENTINEL_JOB_PASS_881",
        "SENTINEL_JOB_SNMP_882",
        "vault://secret/data/nexora/job-leak-883",
        "cred-job-internal-884",
        "SENTINEL_ERR_TOKEN_885",
    ]

    # Simulate a collector returning unexpected credential fields inside target result.
    monkeypatch.setattr(
        cmdb_cli_collection_service,
        "collect_cmdb_interface_status_target",
        lambda device_id: {
            "success": True,
            "device_id": device_id,
            "password": secret_sentinels[0],
            "snmp_community": secret_sentinels[1],
            "vault_path": secret_sentinels[2],
            "credential_id": secret_sentinels[3],
            "nested": {
                "notes": f"auth token={secret_sentinels[4]} uri={secret_sentinels[2]}",
                "admin_password": secret_sentinels[0],
            },
        },
    )

    saved_run_job = job_worker.run_job
    monkeypatch.setattr(job_worker, "run_job", lambda _job_id: None)
    resp = api_request("POST", "/api/cmdb/interfaces/sync", headers=env.headers(env.operator_a1))
    monkeypatch.setattr(job_worker, "run_job", saved_run_job)
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["data"]["job_id"]

    job_worker.run_job(job_id)

    for url, persona in (
        (f"/api/cmdb/interfaces/sync/{job_id}", env.operator_a1),
        (f"/api/jobs/{job_id}", env.admin_a),
    ):
        detail = api_request("GET", url, headers=env.headers(persona))
        assert detail.status_code == 200, detail.text
        payload = detail.json()

        # Inspect both outer JSON and any JSON-encoded target/step/event strings!
        def _expand_embedded_json(node):
            if isinstance(node, dict):
                out = {}
                for k, v in node.items():
                    if k in ("result_json", "details_json", "scope_json") and isinstance(v, str) and v.strip():
                        try:
                            out[k] = _expand_embedded_json(json.loads(v))
                            continue
                        except ValueError:
                            pass
                    out[k] = _expand_embedded_json(v)
                return out
            if isinstance(node, list):
                return [_expand_embedded_json(item) for item in node]
            return node

        expanded = _expand_embedded_json(payload)
        keys, strings = _collect_json_keys_and_strings(expanded)
        leaked_keys = [(p, k) for p, k in keys if k.lower() in _FORBIDDEN_SECRET_KEYS]
        assert not leaked_keys, f"Forbidden secret keys leaked in {url}: {leaked_keys}"
        for sentinel in secret_sentinels:
            leaked_vals = [(p, s) for p, s in strings if sentinel in s]
            assert not leaked_vals, f"Secret sentinel {sentinel!r} leaked in {url} at {leaked_vals}"
