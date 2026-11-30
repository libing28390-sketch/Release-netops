"""W2 P1 closure tests for shared catalog write authorization (R-04) and quality SQL pushdown (R-09)."""

from __future__ import annotations

from services import rack_data_quality_service, rack_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    assert_no_db_mutation,
    seed_two_tenant_topology,
    snapshot_db_state,
    unique_id,
)


def _snapshot_catalogs(conn) -> dict[str, list[dict]]:
    base = snapshot_db_state(conn)
    base["rack_types"] = [
        dict(r) for r in conn.execute("SELECT * FROM rack_types ORDER BY id").fetchall()
    ]
    base["device_types"] = [
        dict(r) for r in conn.execute("SELECT * FROM device_types ORDER BY id").fetchall()
    ]
    return base


def test_r04_catalog_writes_block_scoped_and_no_rack_operators(isolated_db, make_user, monkeypatch):
    """R-04: Scoped tenant/site operators cannot create or update shared rack/device type catalogs."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    # Seed one rack_type and one device_type as global administrator first.
    rt_resp = api_request(
        "POST",
        "/api/rack-types",
        headers=env.headers(env.admin_a),
        json={"name": unique_id("rt-global"), "total_u": 42, "width_mm": 600, "depth_mm": 1000},
    )
    assert rt_resp.status_code == 200, rt_resp.text
    rt_id = rt_resp.json()["data"]["id"]

    dt_resp = api_request(
        "POST",
        "/api/device-types",
        headers=env.headers(env.admin_a),
        json={"model": unique_id("dt-global"), "vendor": "Nexora", "u_height": 2, "device_role": "switch"},
    )
    assert dt_resp.status_code == 200, dt_resp.text
    dt_id = dt_resp.json()["data"]["id"]

    conn = isolated_db["module"].get_db_connection()
    try:
        before = _snapshot_catalogs(conn)
    finally:
        conn.close()

    # Site-scoped operators (tenant A and tenant B) and no-rack operators must receive 403.
    for denied_user in (env.operator_a1, env.no_rack_operator_a, env.operator_b1):
        hdrs = env.headers(denied_user)
        assert api_request(
            "POST",
            "/api/rack-types",
            headers=hdrs,
            json={"name": unique_id("rt-denied"), "total_u": 42},
        ).status_code == 403
        assert api_request(
            "PUT",
            f"/api/rack-types/{rt_id}",
            headers=hdrs,
            json={"description": "Tampered"},
        ).status_code == 403
        assert api_request(
            "POST",
            "/api/device-types",
            headers=hdrs,
            json={"model": unique_id("dt-denied"), "vendor": "Nexora", "u_height": 1, "device_role": "switch"},
        ).status_code == 403
        assert api_request(
            "PUT",
            f"/api/device-types/{dt_id}",
            headers=hdrs,
            json={"power_watts": 999},
        ).status_code == 403

    conn = isolated_db["module"].get_db_connection()
    try:
        after = _snapshot_catalogs(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="R-04 catalog write denials")


def test_r09_quality_issues_sql_scope_pushdown_without_list_racks(isolated_db, make_user, monkeypatch):
    """R-09: Quality issues list & summary filter strictly in SQL without calling rack_service.list_racks."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    conn = isolated_db["module"].get_db_connection()
    try:
        rack_a1 = rack_service.create_rack(
            conn, name=unique_id("r09-a1"), site_id=env.site_a1, total_u=42
        )
        rack_a2 = rack_service.create_rack(
            conn, name=unique_id("r09-a2"), site_id=env.site_a2, total_u=42
        )
        rack_b1 = rack_service.create_rack(
            conn, name=unique_id("r09-b1"), site_id=env.site_b1, total_u=42
        )
        rack_data_quality_service.upsert_issue(
            conn,
            entity_type="rack",
            entity_id=rack_a1["id"],
            issue_code="POWER_FIELD_CONFLICT",
            severity="warning",
            commit=False,
        )
        rack_data_quality_service.upsert_issue(
            conn,
            entity_type="rack",
            entity_id=rack_a2["id"],
            issue_code="U_CONFLICT",
            severity="error",
            commit=False,
        )
        rack_data_quality_service.upsert_issue(
            conn,
            entity_type="rack",
            entity_id=rack_b1["id"],
            issue_code="U_OVERFLOW",
            severity="critical",
            commit=True,
        )
    finally:
        conn.close()

    def _forbidden_list_racks(*args, **kwargs):
        raise AssertionError("rack_service.list_racks must not be called when pushing scope to SQL")

    monkeypatch.setattr(rack_service, "list_racks", _forbidden_list_racks)

    resp_a1 = api_request("GET", "/api/rack-data-quality/issues", headers=env.headers(env.operator_a1))
    assert resp_a1.status_code == 200, resp_a1.text
    data_a1 = resp_a1.json()["data"]
    assert [item["entity_id"] for item in data_a1["items"]] == [rack_a1["id"]]
    assert data_a1["total"] == 1
    assert data_a1["summary"]["total"] == 1
    assert data_a1["summary"]["by_code"] == {"POWER_FIELD_CONFLICT": 1}

    resp_b1 = api_request("GET", "/api/rack-data-quality/issues", headers=env.headers(env.operator_b1))
    assert resp_b1.status_code == 200, resp_b1.text
    data_b1 = resp_b1.json()["data"]
    assert [item["entity_id"] for item in data_b1["items"]] == [rack_b1["id"]]
    assert data_b1["total"] == 1
    assert data_b1["summary"]["total"] == 1
    assert data_b1["summary"]["by_code"] == {"U_OVERFLOW": 1}
