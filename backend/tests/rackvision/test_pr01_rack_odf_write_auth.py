"""PR-01 negative & positive authorization tests for rack, placement-asset, and ODF writes.

Closes:
  - R-01: Single & batch rack creation site resolution + pre-write authorization
  - R-03: Placement install/rebind/validate target asset scope enforcement
  - R-05: Rack update site migration, empty-site fallback denial, ambiguous site rejection
  - ODF-01: ODF create & update pre-write site + bound rack authorization & site ownership
  - R-07 (batch): Batch rack creation read-cache invalidation
  - R-X03: Proper HTTP 403/409/422/400 mapping (no 500 swallowing of HTTPException)
"""

from __future__ import annotations

from api import assets
import core.rbac as rbac_module
import database
from core.read_cache import read_cache
from services import odf_service, rack_placement_service, rack_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    assert_no_db_mutation,
    seed_two_tenant_topology,
    snapshot_db_state,
    unique_id,
)


def test_pr01_r01_rack_create_and_batch_negative_and_cache_invalidation(isolated_db, make_user, monkeypatch):
    """Cover direct ID, duplicate site name, no-rack role, mixed batch rollback, and batch cache invalidation."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    # Give site_a1 and site_a2 the exact same site_name to test ambiguity handling.
    shared_name = f"Shared-DC-{unique_id('amb')}"
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE sites SET site_name = ? WHERE id IN (?, ?)", (shared_name, env.site_a1, env.site_a2))
        conn.commit()
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    # 1. Ambiguous site_name must return 409 SITE_AMBIGUOUS with zero DB writes.
    amb_resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.admin_a),
        json={"name": unique_id("amb-rack"), "site_id": shared_name, "total_u": 42},
    )
    assert amb_resp.status_code == 409, amb_resp.text
    assert amb_resp.json()["error"]["code"] == "SITE_AMBIGUOUS"

    # 2. Operator without rack scope is denied with 403.
    no_rack_resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.no_rack_operator_a),
        json={"name": unique_id("norack-denied"), "site_id": env.site_a1, "total_u": 42},
    )
    assert no_rack_resp.status_code == 403, no_rack_resp.text

    # 3. Cross-tenant operator_b1 denied on site_a1 with 403.
    cross_tenant_resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_b1),
        json={"name": unique_id("cross-tenant"), "site_id": env.site_a1, "total_u": 42},
    )
    assert cross_tenant_resp.status_code == 403, cross_tenant_resp.text

    # 4. Mixed batch: row 1 valid (site_a1), row 2 unauthorized (site_a2) -> 403 + atomic rollback.
    mixed_batch_resp = api_request(
        "POST",
        "/api/racks/batch",
        headers=env.headers(env.operator_a1),
        json=[
            {"name": unique_id("batch-ok-1"), "site_id": env.site_a1, "total_u": 42},
            {"name": unique_id("batch-denied-2"), "site_id": env.site_a2, "total_u": 42},
        ],
    )
    assert mixed_batch_resp.status_code == 403, mixed_batch_resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after_denials = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after_denials, context="R-01 negative single & mixed batch")

    # 5. Valid batch commits all rows, reuses a single DB connection (R-X02), deduplicates
    # same-site authorization, AND invalidates rack_page cache (R-07).
    read_cache.set("rack_page", "pr01-batch-cache-probe", {"stale": True}, 60)
    assert read_cache.get("rack_page", "pr01-batch-cache-probe")[0] is True

    db_open_count = 0
    auth_calls: list[tuple[str, str, str | None]] = []
    real_get_conn = database.core.get_db_connection
    real_authorize = rbac_module.authorize_resource

    def _counting_get_conn(*args, **kwargs):
        nonlocal db_open_count
        db_open_count += 1
        return real_get_conn(*args, **kwargs)

    def _counting_authorize(user, resource_type, action, **kwargs):
        auth_calls.append((resource_type, action, kwargs.get("site_id")))
        return real_authorize(user, resource_type, action, **kwargs)

    monkeypatch.setattr(database.core, "get_db_connection", _counting_get_conn)
    monkeypatch.setattr(rbac_module, "authorize_resource", _counting_authorize)

    ok_batch_resp = api_request(
        "POST",
        "/api/racks/batch",
        headers=env.headers(env.operator_a1),
        json=[
            {"name": unique_id("batch-ok-a"), "site_id": env.site_a1, "total_u": 42},
            {"name": unique_id("batch-ok-b"), "site_id": env.site_a1, "total_u": 42},
            {"name": unique_id("batch-ok-c"), "site_id": env.site_a1, "total_u": 42},
        ],
    )
    assert ok_batch_resp.status_code == 200, ok_batch_resp.text
    assert len(ok_batch_resp.json()["data"]) == 3
    assert db_open_count == 0, f"Expected authorize_resource to reuse batch conn, opened {db_open_count} extra DB connections"
    assert auth_calls == [("rack", "create", env.site_a1)], f"Expected deduplicated site auth, got {auth_calls}"
    assert read_cache.get("rack_page", "pr01-batch-cache-probe")[0] is False


def test_pr01_r05_rack_update_site_auth_and_empty_fallback_denial(isolated_db, make_user, monkeypatch):
    """R-05: Rack update must deny unauthorized site moves, empty-site fallback, and ambiguous names."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch, deactivate_default_sites=True)
    shared_name = f"Dup-Site-{unique_id('r05')}"
    conn = isolated_db["module"].get_db_connection()
    try:
        rack_a1 = rack_service.create_rack(
            conn, name=unique_id("r05-src"), site_id=env.site_a1, total_u=42, rack_code=unique_id("R05")
        )
        # Deactivate all sites except site_a2 so an unsafe fallback would migrate rack_a1 to site_a2.
        conn.execute("UPDATE sites SET status = 'inactive' WHERE id <> ?", (env.site_a2,))
        conn.execute("UPDATE sites SET site_name = ? WHERE id IN (?, ?)", (shared_name, env.site_a1, env.site_a2))
        conn.commit()
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    # 1. Cross-site move to unauthorized site_a2 -> 403.
    resp_move = api_request(
        "PUT",
        f"/api/racks/{rack_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a2},
    )
    assert resp_move.status_code == 403, resp_move.text

    # 2. Empty site_id on update must NOT fall back to unique active site_a2 -> 400.
    resp_empty = api_request(
        "PUT",
        f"/api/racks/{rack_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"site_id": ""},
    )
    assert resp_empty.status_code in (400, 422), resp_empty.text

    # 3. Ambiguous datacenter label -> 409 SITE_AMBIGUOUS.
    resp_amb = api_request(
        "PUT",
        f"/api/racks/{rack_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"datacenter": shared_name},
    )
    assert resp_amb.status_code == 409, resp_amb.text
    assert resp_amb.json()["error"]["code"] == "SITE_AMBIGUOUS"

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="R-05 PUT /api/racks/{id} denials")

    # 4. Authorized update within site_a1 (including explicit null site_id) preserves site_a1.
    resp_ok = api_request(
        "PUT",
        f"/api/racks/{rack_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"site_id": None, "description": "authorized update"},
    )
    assert resp_ok.status_code == 200, resp_ok.text
    assert resp_ok.json()["data"]["site_id"] == env.site_a1


def test_pr01_odf01_frame_create_and_update_rack_binding_and_site_auth(isolated_db, make_user, monkeypatch):
    """ODF-01: ODF create/update must authorize target site + bound rack and enforce site ownership."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    conn = isolated_db["module"].get_db_connection()
    try:
        rack_a1 = rack_service.create_rack(
            conn, name=unique_id("odf-ra1"), site_id=env.site_a1, total_u=42, rack_code=unique_id("ORA1")
        )
        rack_a2 = rack_service.create_rack(
            conn, name=unique_id("odf-ra2"), site_id=env.site_a2, total_u=42, rack_code=unique_id("ORA2")
        )
        frame_a1 = odf_service.create_odf_frame(
            conn,
            name=unique_id("odf-fa1"),
            site_id=env.site_a1,
            rack_id=rack_a1["id"],
            tray_count=2,
            ports_per_tray=12,
        )
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    # 1. Create ODF in site_a1 bound to unauthorized rack_a2 -> 403, zero writes.
    resp_create_unauth_rack = api_request(
        "POST",
        "/api/odf/frames",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("odf-bad-rack"),
            "site_id": env.site_a1,
            "rack_id": rack_a2["id"],
            "tray_count": 2,
            "ports_per_tray": 12,
        },
    )
    assert resp_create_unauth_rack.status_code == 403, resp_create_unauth_rack.text

    # 2. Admin creating ODF in site_a1 bound to site_a2 rack -> 422 ODF_RACK_SITE_MISMATCH, zero writes.
    resp_create_mismatch = api_request(
        "POST",
        "/api/odf/frames",
        headers=env.headers(env.admin_a),
        json={
            "name": unique_id("odf-mismatch"),
            "site_id": env.site_a1,
            "rack_id": rack_a2["id"],
            "tray_count": 2,
            "ports_per_tray": 12,
        },
    )
    assert resp_create_mismatch.status_code == 422, resp_create_mismatch.text

    # 3. Update ODF to bind unauthorized rack_a2 -> 403, zero writes.
    resp_upd_unauth_rack = api_request(
        "PUT",
        f"/api/odf/frames/{frame_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"rack_id": rack_a2["id"]},
    )
    assert resp_upd_unauth_rack.status_code == 403, resp_upd_unauth_rack.text

    # 4. Update ODF with empty site_id -> 400, zero writes.
    resp_upd_empty_site = api_request(
        "PUT",
        f"/api/odf/frames/{frame_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"site_id": ""},
    )
    assert resp_upd_empty_site.status_code in (400, 422), resp_upd_empty_site.text

    # 5. Admin moving frame_a1 (still bound to rack_a1) to site_a2 without updating rack_id
    # (or with explicit rack_id=None which service ignores) -> 422, zero writes.
    resp_upd_site_mismatch = api_request(
        "PUT",
        f"/api/odf/frames/{frame_a1['id']}",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a2},
    )
    assert resp_upd_site_mismatch.status_code == 422, resp_upd_site_mismatch.text

    resp_upd_null_rack_bypass = api_request(
        "PUT",
        f"/api/odf/frames/{frame_a1['id']}",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a2, "rack_id": None},
    )
    assert resp_upd_null_rack_bypass.status_code == 422, resp_upd_null_rack_bypass.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="ODF-01 create/update denials")

    # 5b. Explicit null site_id on ODF update preserves existing site_a1.
    resp_upd_null_site = api_request(
        "PUT",
        f"/api/odf/frames/{frame_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"site_id": None, "remarks": "kept site"},
    )
    assert resp_upd_null_site.status_code == 200, resp_upd_null_site.text
    assert resp_upd_null_site.json()["data"]["site_id"] == env.site_a1

    # 6. Authorized create bound to same-site rack_a1 succeeds.
    resp_ok = api_request(
        "POST",
        "/api/odf/frames",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("odf-valid"),
            "site_id": env.site_a1,
            "rack_id": rack_a1["id"],
            "tray_count": 2,
            "ports_per_tray": 12,
        },
    )
    assert resp_ok.status_code == 201, resp_ok.text
    assert resp_ok.json()["data"]["site_id"] == env.site_a1
    assert resp_ok.json()["data"]["rack_id"] == rack_a1["id"]


def test_pr01_r03_placement_endpoints_enforce_target_asset_scope(isolated_db, make_user, monkeypatch):
    """R-03: Installing, validating, or rebinding an unauthorized asset must fail 403 without leaking conflict info."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    conn = isolated_db["module"].get_db_connection()
    try:
        rack_a1 = rack_service.create_rack(
            conn, name=unique_id("r03-ra1"), site_id=env.site_a1, total_u=42, rack_code=unique_id("R03A1")
        )
        rack_a2 = rack_service.create_rack(
            conn, name=unique_id("r03-ra2"), site_id=env.site_a2, total_u=42, rack_code=unique_id("R03A2")
        )
        dtype = rack_service.create_device_type(
            conn, model=unique_id("r03-sw"), vendor="Nexora", u_height=2, device_role="switch"
        )
    finally:
        conn.close()

    asset_a1 = assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag=unique_id("r03-a1"),
            hostname="r03-host-a1",
            site_id=env.site_a1,
            management_ip="192.0.2.221",
        )
    )
    asset_a2 = assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag=unique_id("r03-a2"),
            hostname="r03-host-a2",
            site_id=env.site_a2,
            management_ip="192.0.2.222",
        )
    )

    # Pre-install asset_a2 in rack_a2 so any unguarded validate-placement would leak conflict info.
    conn = isolated_db["module"].get_db_connection()
    try:
        rack_placement_service.install(
            conn,
            rack_id=rack_a2["id"],
            name="secret-a2-dev",
            device_type_id=dtype["id"],
            start_u=1,
            position="front",
            asset_id=asset_a2["id"],
        )
        existing_a1 = rack_placement_service.install(
            conn,
            rack_id=rack_a1["id"],
            name="valid-a1-dev",
            device_type_id=dtype["id"],
            start_u=10,
            position="front",
            asset_id=asset_a1["id"],
        )
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    # 1. validate-placement with unauthorized asset_a2 must return 403, NOT leak ASSET_ALREADY_INSTALLED / rack_a2.
    val_resp = api_request(
        "POST",
        f"/api/racks/{rack_a1['id']}/validate-placement",
        headers=env.headers(env.operator_a1),
        json={
            "device_type_id": dtype["id"],
            "start_u": 20,
            "position": "front",
            "asset_id": asset_a2["id"],
        },
    )
    assert val_resp.status_code == 403, val_resp.text
    assert rack_a2["id"] not in val_resp.text

    # 2. POST /api/racks/{rack_a1}/placements with unauthorized asset_a2 -> 403.
    create_resp = api_request(
        "POST",
        f"/api/racks/{rack_a1['id']}/placements",
        headers=env.headers(env.operator_a1),
        json={
            "name": "unauth-bind",
            "device_type_id": dtype["id"],
            "start_u": 20,
            "position": "front",
            "asset_id": asset_a2["id"],
        },
    )
    assert create_resp.status_code == 403, create_resp.text

    # 3. PATCH /api/rack-placements/{id} rebinding to unauthorized asset_a2 -> 403.
    rebind_resp = api_request(
        "PATCH",
        f"/api/rack-placements/{existing_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"asset_id": asset_a2["id"]},
    )
    assert rebind_resp.status_code == 403, rebind_resp.text

    # 4. Legacy POST /api/rack-devices with unauthorized asset_a2 -> 403.
    legacy_resp = api_request(
        "POST",
        "/api/rack-devices",
        headers=env.headers(env.operator_a1),
        json={
            "rack_id": rack_a1["id"],
            "name": "legacy-unauth-bind",
            "device_type_id": dtype["id"],
            "start_u": 25,
            "position": "front",
            "asset_id": asset_a2["id"],
        },
    )
    assert legacy_resp.status_code == 403, legacy_resp.text

    # 5. validate-placement on missing rack returns 404 RACK_NOT_FOUND, not 500 (R-X03).
    missing_val_resp = api_request(
        "POST",
        f"/api/racks/{unique_id('missing-rack')}/validate-placement",
        headers=env.headers(env.operator_a1),
        json={
            "device_type_id": dtype["id"],
            "start_u": 20,
            "position": "front",
        },
    )
    assert missing_val_resp.status_code == 404, missing_val_resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="R-03 placement unauthorized asset_id denials")
