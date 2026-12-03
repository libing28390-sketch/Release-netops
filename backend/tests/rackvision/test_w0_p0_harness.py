"""W0 (PR-00) PostgreSQL test harness and pre-fix P0 verification suite.

Validates:
1. Isolated PostgreSQL schema/migration baseline (m0210 partial unique index,
   m0298 CMDB read version tables).
2. Reusable two-tenant negative authorization harness + zero-mutation verifier.
3. Real PostgreSQL multi-connection concurrent placement harness & invariant
   assertions.
4. Strict xfail pre-fix repros for PR-01 (R-01, ODF-01) and PR-03 (R-02) to
   provide deterministic before-fix failure evidence on baseline c283b708.
"""

from __future__ import annotations

import pytest

from api import assets
from services import odf_service, rack_placement_service, rack_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    assert_no_db_mutation,
    assert_placement_invariants,
    run_concurrent_pg_ops,
    seed_two_tenant_topology,
    snapshot_db_state,
    unique_id,
)


def test_w0_postgres_migration_and_constraint_baseline(isolated_db):
    """Confirm the active placement constraints and version tables in isolated PG."""
    conn = isolated_db["module"].get_db_connection()
    try:
        odf_service.ensure_odf_tables(conn, force=True)
        indexes = conn.execute(
            """SELECT c.relname, pg_get_indexdef(pgi.indexrelid, 1, TRUE) AS key_column,
                      pg_get_expr(pgi.indpred, pgi.indrelid) AS predicate,
                      pgi.indisunique, pgi.indisvalid, pgi.indisready
               FROM pg_index pgi JOIN pg_class c ON c.oid = pgi.indexrelid
               WHERE pgi.indrelid = 'rack_devices'::regclass
                 AND c.relname IN ('uq_rack_devices_stack_member', 'uq_rack_devices_standalone_asset')"""
        ).fetchall()
        indexes = {idx["relname"]: idx for idx in indexes}
        for name, key in (
            ("uq_rack_devices_stack_member", "stack_member_id"),
            ("uq_rack_devices_standalone_asset", "asset_id"),
        ):
            idx = indexes[name]
            assert idx["key_column"] == key
            assert key in idx["predicate"]
            assert idx["indisunique"] and idx["indisvalid"] and idx["indisready"]
        assert "stack_member_id IS NULL" in indexes["uq_rack_devices_standalone_asset"]["predicate"]

        mig = conn.execute(
            "SELECT COUNT(*) AS cnt, MAX(version) AS max_ver FROM schema_migrations"
        ).fetchone()
        assert int(mig["cnt"]) >= 347 and int(mig["max_ver"]) >= 347, (
            f"Expected at least 347 tracked migrations from m0347+, got {dict(mig)}"
        )

        for table in (
            "cmdb_read_versions",
            "cmdb_collection_snapshots",
            "cmdb_device_vlan_observations",
            "odf_frames",
            "rack_devices",
            "physical_assets",
        ):
            assert conn.execute("SELECT to_regclass(?)", (table,)).fetchone()[0] == table
    finally:
        conn.close()


def test_w0_negative_auth_and_zero_mutation_harness(isolated_db, make_user, monkeypatch):
    """Verify two-tenant RBAC fixture and zero-mutation DB snapshot assertion."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    conn = isolated_db["module"].get_db_connection()
    try:
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    # Viewer cannot create a rack; rejected request must leave DB untouched.
    resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.viewer_a1),
        json={
            "name": unique_id("viewer-denied"),
            "site_id": env.site_a1,
            "total_u": 42,
        },
    )
    assert resp.status_code == 403, resp.text

    # Operator scoped to site_a1 cannot create an ODF frame in explicit site_b1.
    resp_odf_other = api_request(
        "POST",
        "/api/odf/frames",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("odf-denied"),
            "site_id": env.site_b1,
            "tray_count": 2,
            "ports_per_tray": 12,
        },
    )
    assert resp_odf_other.status_code == 403, resp_odf_other.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="viewer/explicit-site denials")


def test_repro_rx03_create_rack_scope_denied_must_return_403_not_500(isolated_db, make_user, monkeypatch):
    """R-X03 (PR-01 closed): Scope denial on POST /api/racks returns 403 RESOURCE_SCOPE_DENIED, not 500."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    conn = isolated_db["module"].get_db_connection()
    try:
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("other-site-denied"),
            "site_id": env.site_a2,
            "total_u": 42,
        },
    )
    assert resp.status_code == 403, resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="R-X03 POST /api/racks explicit unauthorized site")


def test_w0_concurrent_pg_same_asset_double_install_and_slot_contention(isolated_db):
    """Verify real PostgreSQL multi-connection barrier runner & placement invariants."""
    site_id = unique_id("conc-site")
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_id, site_id.upper(), site_id),
        )
        conn.commit()
        rack_1 = rack_service.create_rack(
            conn, name=unique_id("conc-r1"), site_id=site_id, total_u=42, rack_code=unique_id("CR1")
        )
        rack_2 = rack_service.create_rack(
            conn, name=unique_id("conc-r2"), site_id=site_id, total_u=42, rack_code=unique_id("CR2")
        )
        dtype = rack_service.create_device_type(
            conn, model=unique_id("conc-sw"), vendor="Nexora", u_height=2, device_role="switch"
        )
    finally:
        conn.close()

    asset = assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag=unique_id("conc-asset"),
            hostname="conc-host-1",
            site_id=site_id,
            management_ip="192.0.2.210",
        )
    )

    # Case A: Two independent PG connections race to install the SAME asset into two different racks.
    def _install_asset(rack_id: str):
        def _op(c):
            return rack_placement_service.install(
                c,
                rack_id=rack_id,
                name=f"race-{rack_id}",
                device_type_id=dtype["id"],
                start_u=10,
                position="front",
                asset_id=asset["id"],
            )

        return _op

    outcomes_asset = run_concurrent_pg_ops([_install_asset(rack_1["id"]), _install_asset(rack_2["id"])])
    successes_asset = [ok for ok, _ in outcomes_asset if ok]
    assert len(successes_asset) == 1, f"Expected exactly 1 winner for same-asset race, got: {outcomes_asset}"

    # Case B: Two independent PG connections race for the SAME U-slot on rack_1.
    def _install_slot(label: str):
        def _op(c):
            return rack_placement_service.install(
                c,
                rack_id=rack_1["id"],
                name=label,
                device_type_id=dtype["id"],
                start_u=20,
                position="front",
            )

        return _op

    outcomes_slot = run_concurrent_pg_ops([_install_slot("slot-a"), _install_slot("slot-b")])
    successes_slot = [ok for ok, _ in outcomes_slot if ok]
    assert len(successes_slot) == 1, f"Expected exactly 1 winner for same-slot race, got: {outcomes_slot}"

    conn = isolated_db["module"].get_db_connection()
    try:
        assert_placement_invariants(conn)
    finally:
        conn.close()


# ─── PR-01 Closed Regression Gates & PR-03 Strict XFAIL Pre-Fix Repro ───


def test_repro_r01_create_rack_empty_site_fallback_must_not_commit(isolated_db, make_user, monkeypatch):
    """R-01 (PR-01 closed): Restricted operator with empty site_id is rejected with zero DB writes."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch, deactivate_default_sites=True)
    # Leave ONLY site_a2 active so rack_service._resolve_site falls back to unauthorized site_a2.
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE sites SET status = 'inactive' WHERE id <> ?", (env.site_a2,))
        conn.commit()
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("r01-fallback-rack"),
            "site_id": "",
            "total_u": 42,
        },
    )
    assert resp.status_code == 403, resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="R-01 POST /api/racks empty site_id fallback")


def test_repro_r01_batch_create_rack_empty_site_fallback_must_not_commit(isolated_db, make_user, monkeypatch):
    """R-01 batch (PR-01 closed): Batch create with empty site_id rejects unauthorized fallback with zero DB writes."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch, deactivate_default_sites=True)
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE sites SET status = 'inactive' WHERE id <> ?", (env.site_a2,))
        conn.commit()
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    resp = api_request(
        "POST",
        "/api/racks/batch",
        headers=env.headers(env.operator_a1),
        json=[{"name": unique_id("r01-batch-rack"), "site_id": "", "total_u": 42}],
    )
    assert resp.status_code == 403, resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="R-01 POST /api/racks/batch empty site_id fallback")


def test_repro_odf01_create_frame_empty_site_must_not_commit(isolated_db, make_user, monkeypatch):
    """ODF-01 create (PR-01 closed): Rejected ODF creation leaves zero rows in odf_frames / odf_trays."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch, deactivate_default_sites=True)
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute("UPDATE sites SET status = 'inactive' WHERE id <> ?", (env.site_a2,))
        conn.commit()
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    resp = api_request(
        "POST",
        "/api/odf/frames",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("odf01-fallback"),
            "site_id": "",
            "tray_count": 2,
            "ports_per_tray": 12,
        },
    )
    assert resp.status_code == 403, resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="ODF-01 POST /api/odf/frames empty site_id fallback")


def test_repro_odf01_update_frame_cross_site_migration_must_be_denied(isolated_db, make_user, monkeypatch):
    """ODF-01 update (PR-01 closed): Operator scoped to site_a1 cannot move an ODF frame into unauthorized site_a2."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    conn = isolated_db["module"].get_db_connection()
    try:
        frame = odf_service.create_odf_frame(
            conn,
            name=unique_id("odf-src"),
            site_id=env.site_a1,
            tray_count=2,
            ports_per_tray=12,
        )
        before = snapshot_db_state(conn)
    finally:
        conn.close()

    resp = api_request(
        "PUT",
        f"/api/odf/frames/{frame['id']}",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a2},
    )
    assert resp.status_code == 403, resp.text

    conn = isolated_db["module"].get_db_connection()
    try:
        after = snapshot_db_state(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="ODF-01 PUT /api/odf/frames cross-site move")


def test_repro_r02_rebind_asset_clears_old_asset_projection(isolated_db):
    """R-02 (PR-03 closed): Rebinding a placement to a new asset clears the previous asset's rack projection."""
    site_id = unique_id("r02-site")
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_id, site_id.upper(), site_id),
        )
        conn.commit()
        rack = rack_service.create_rack(
            conn, name=unique_id("r02-rack"), site_id=site_id, total_u=42, rack_code=unique_id("R02")
        )
        dtype = rack_service.create_device_type(
            conn, model=unique_id("r02-sw"), vendor="Nexora", u_height=2, device_role="switch"
        )
    finally:
        conn.close()

    asset_1 = assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag=unique_id("r02-a1"),
            hostname="r02-host-1",
            site_id=site_id,
            management_ip="192.0.2.211",
        )
    )
    asset_2 = assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag=unique_id("r02-a2"),
            hostname="r02-host-2",
            site_id=site_id,
            management_ip="192.0.2.212",
        )
    )

    conn = isolated_db["module"].get_db_connection()
    try:
        installed = rack_placement_service.install(
            conn,
            rack_id=rack["id"],
            name="rebind-target",
            device_type_id=dtype["id"],
            start_u=5,
            position="front",
            asset_id=asset_1["id"],
        )
        rack_placement_service.move(conn, installed["id"], asset_id=asset_2["id"])
        assert_placement_invariants(conn)
    finally:
        conn.close()
