"""W3 (PR-07/08) real PostgreSQL integration, migration, backfill, and auth tests."""

from __future__ import annotations

import pytest

from api import assets
from services import location_service, rack_placement_service, rack_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    assert_no_db_mutation,
    seed_two_tenant_topology,
    snapshot_db_state,
    unique_id,
)


def _seed_site(isolated_db, *, tenant_id: str = "tenant-default", suffix: str = "w3") -> str:
    site_id = unique_id(f"site-{suffix}")
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', ?)""",
            (site_id, site_id.upper(), f"Site {site_id}", tenant_id),
        )
        conn.commit()
        return site_id
    finally:
        conn.close()


def _snapshot_locations_and_racks(conn) -> dict[str, list[dict]]:
    base = snapshot_db_state(conn)
    base["locations"] = [
        dict(r) for r in conn.execute("SELECT * FROM locations ORDER BY id").fetchall()
    ]
    base["spatial_change_log"] = [
        dict(r) for r in conn.execute("SELECT * FROM spatial_change_log ORDER BY id").fetchall()
    ]
    base["rack_location_backfill_records"] = [
        dict(r) for r in conn.execute("SELECT * FROM rack_location_backfill_records ORDER BY rack_id").fetchall()
    ]
    return base


def test_w3_m0351_schema_and_constraints(isolated_db):
    """Verify m0351 spatial tables, racks extensions, and (site_id, code) uniqueness."""
    site_id = _seed_site(isolated_db, suffix="m0351")
    conn = isolated_db["module"].get_db_connection()
    try:
        for table in ("locations", "spatial_change_log", "rack_location_backfill_records"):
            assert conn.execute("SELECT to_regclass(?)", (table,)).fetchone()[0] == table

        cols = {
            r["column_name"]
            for r in conn.execute(
                """SELECT column_name
                     FROM information_schema.columns
                    WHERE table_name = 'racks'"""
            ).fetchall()
        }
        assert {"location_id", "mount_form", "ip_rating"}.issubset(cols)

        mig = conn.execute(
            "SELECT name FROM schema_migrations WHERE version = 351"
        ).fetchone()
        assert mig is not None and mig["name"] == "spatial_locations_foundation"

        loc1 = location_service.create_location(
            conn, site_id=site_id, location_type="building", name="Building A", code="BLD-01"
        )
        assert loc1["code"] == "BLD-01"
        with pytest.raises(location_service.LocationError) as exc_info:
            location_service.create_location(
                conn, site_id=site_id, location_type="building", name="Building Duplicate", code="BLD-01"
            )
        assert exc_info.value.status_code == 409
    finally:
        conn.close()


def test_w3_location_tree_crud_revision_cycle_and_restrict_delete(isolated_db):
    """Test location hierarchy CRUD, optimistic revision check, cycle denial, cross-site guard, and delete restrict."""
    site_1 = _seed_site(isolated_db, suffix="tree1")
    site_2 = _seed_site(isolated_db, suffix="tree2")

    conn = isolated_db["module"].get_db_connection()
    try:
        bld = location_service.create_location(
            conn, site_id=site_1, location_type="building", name="DC Building 1", code="BLD-1"
        )
        flr1 = location_service.create_location(
            conn, site_id=site_1, location_type="floor", name="Floor 1", code="FL-1", parent_id=bld["id"]
        )
        flr2 = location_service.create_location(
            conn, site_id=site_1, location_type="floor", name="Floor 2", code="FL-2", parent_id=bld["id"]
        )
        room = location_service.create_location(
            conn, site_id=site_1, location_type="server_room", name="Room A", code="RM-A", parent_id=flr1["id"]
        )

        # Cross-site parent on create must fail cleanly.
        with pytest.raises(location_service.LocationError) as cross_err:
            location_service.create_location(
                conn, site_id=site_2, location_type="floor", name="Foreign Floor", parent_id=bld["id"]
            )
        assert cross_err.value.code == "CROSS_SITE_PARENT"

        # Cycle detection: cannot move bld under its descendant room, or room under itself.
        with pytest.raises(location_service.LocationError) as cycle_err:
            location_service.move_location(conn, bld["id"], new_parent_id=room["id"])
        assert cycle_err.value.code == "LOCATION_CYCLE_DETECTED"
        with pytest.raises(location_service.LocationError) as self_cycle:
            location_service.move_location(conn, room["id"], new_parent_id=room["id"])
        assert self_cycle.value.code == "LOCATION_CYCLE_DETECTED"

        # Optimistic revision bump & conflict.
        updated = location_service.update_location(
            conn, room["id"], expected_revision=1, name="Room A-Prime"
        )
        assert updated["revision"] == 2
        with pytest.raises(location_service.LocationError) as stale_err:
            location_service.update_location(
                conn, room["id"], expected_revision=1, name="Stale Edit"
            )
        assert stale_err.value.status_code == 409
        assert stale_err.value.code == "REVISION_CONFLICT"

        # Valid same-site move + overview aggregation.
        moved = location_service.move_location(
            conn, room["id"], new_parent_id=flr2["id"], expected_revision=2
        )
        assert moved["parent_id"] == flr2["id"]
        assert moved["revision"] == 3

        rack = rack_service.create_rack(
            conn, name=unique_id("r-tree"), site_id=site_1, location_id=room["id"], total_u=42
        )
        overview = location_service.get_location_overview(conn, bld["id"])
        assert overview["rack_count"] == 1
        assert overview["total_u"] == 42

        # Restrict delete when child or rack exists.
        with pytest.raises(location_service.LocationError) as child_use:
            location_service.delete_location(conn, flr2["id"])
        assert child_use.value.code == "LOCATION_IN_USE"
        with pytest.raises(location_service.LocationError) as rack_use:
            location_service.delete_location(conn, room["id"])
        assert rack_use.value.code == "LOCATION_IN_USE"

        # Cleanup rack -> leaf room can then be deleted.
        rack_service.delete_rack(conn, rack["id"])
        location_service.delete_location(conn, room["id"])
    finally:
        conn.close()


def test_w3_locations_negative_auth_and_tenant_isolation(isolated_db, make_user, monkeypatch):
    """Verify RBAC denials leave zero DB mutations and cross-tenant reads are blocked."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    resp_create = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a1, "location_type": "building", "name": "HQ-A", "code": "HQ-A"},
    )
    assert resp_create.status_code == 200, resp_create.text
    loc_a1 = resp_create.json()["data"]

    resp_room = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "Room-A1",
            "code": "RM-A1",
            "parent_id": loc_a1["id"],
        },
    )
    assert resp_room.status_code == 200, resp_room.text
    room_a1 = resp_room.json()["data"]

    conn = isolated_db["module"].get_db_connection()
    try:
        before = _snapshot_locations_and_racks(conn)
    finally:
        conn.close()

    # Negative writes: viewer, no-rack operator, cross-site operator_a1->site_a2, cross-tenant operator_b1.
    assert api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.viewer_a1),
        json={"site_id": env.site_a1, "location_type": "floor", "name": "Denied"},
    ).status_code == 403
    assert api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.no_rack_operator_a),
        json={"site_id": env.site_a1, "location_type": "floor", "name": "Denied"},
    ).status_code == 403
    assert api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_b1),
        json={"site_id": env.site_a1, "location_type": "floor", "name": "CrossTenant"},
    ).status_code == 403
    assert api_request(
        "PATCH",
        f"/api/locations/{room_a1['id']}",
        headers=env.headers(env.operator_b1),
        json={"name": "Hijack"},
    ).status_code == 403
    # PATCH with parent_id/site_id is rejected explicitly.
    assert api_request(
        "PATCH",
        f"/api/locations/{room_a1['id']}",
        headers=env.headers(env.operator_a1),
        json={"parent_id": loc_a1["id"]},
    ).status_code == 422
    assert api_request(
        "POST",
        f"/api/locations/{room_a1['id']}/move",
        headers=env.headers(env.operator_b1),
        json={"new_parent_id": None},
    ).status_code == 403
    assert api_request(
        "DELETE",
        f"/api/locations/{room_a1['id']}",
        headers=env.headers(env.operator_b1),
    ).status_code == 403
    assert api_request(
        "POST",
        "/api/locations/migration/backfill",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a1, "dry_run": False},
    ).status_code == 403

    # Cross-tenant detail/overview denied, list excludes site_a1 for operator_b1.
    assert api_request(
        "GET", f"/api/locations/{room_a1['id']}", headers=env.headers(env.operator_b1)
    ).status_code == 403
    assert api_request(
        "GET", f"/api/locations/{room_a1['id']}/overview", headers=env.headers(env.operator_b1)
    ).status_code == 403
    list_b = api_request("GET", "/api/locations", headers=env.headers(env.operator_b1))
    assert list_b.status_code == 200
    assert all(item["site_id"] != env.site_a1 for item in list_b.json()["data"])

    conn = isolated_db["module"].get_db_connection()
    try:
        after = _snapshot_locations_and_racks(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="W3 locations negative auth")


def test_w3_preaudit_and_idempotent_rack_backfill(isolated_db):
    """Verify read-only pre-audit and idempotent backfill preserving existing racks, U-slots, and assets."""
    site_id = _seed_site(isolated_db, suffix="backfill")
    conn = isolated_db["module"].get_db_connection()
    try:
        dt = rack_service.create_device_type(
            conn, model=unique_id("w3-sw"), vendor="Nexora", u_height=1, device_role="switch"
        )
        asset = assets.create_asset(
            assets.AssetCreate(
                asset_type="network_device",
                asset_tag=unique_id("w3-ast"),
                hostname=unique_id("w3-host"),
                site_id=site_id,
                management_ip="192.0.2.241",
            )
        )
        rack_mapped = rack_service.create_rack(
            conn, name="Rack-Mapped", site_id=site_id, floor="F3", room="Room-301", total_u=42
        )
        rack_empty = rack_service.create_rack(
            conn, name="Rack-Empty", site_id=site_id, floor="", room="", total_u=42
        )
        rack_ambig = rack_service.create_rack(
            conn, name="Rack-Ambig", site_id=site_id, floor="F3", room="Room-A", room_name="Room-B", total_u=42
        )
        installed = rack_placement_service.install(
            conn,
            rack_id=rack_mapped["id"],
            name="core-sw-w3",
            device_type_id=dt["id"],
            start_u=5,
            position="front",
            asset_id=asset["id"],
        )

        # 1. Read-only audit highlights unmapped & ambiguous records without writes.
        audit = location_service.audit_rack_location_readiness(conn, site_id=site_id)
        assert audit["total_racks"] == 3
        assert audit["mapped_racks"] == 0
        assert audit["unmapped_racks"] == 3
        assert audit["ambiguous_room_racks"] == 1
        assert audit["total_rack_devices"] == 1

        # 2. Dry-run leaves DB unchanged.
        dry = location_service.backfill_rack_locations(conn, site_id=site_id, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["mapped_count"] == 1
        assert dry["unassigned_count"] == 1
        assert dry["ambiguous_count"] == 1
        assert rack_service.get_rack(conn, rack_mapped["id"]).get("location_id") is None

        # 3. Live backfill assigns deterministic floor->room, skips empty & ambiguous racks cleanly.
        run1 = location_service.backfill_rack_locations(conn, site_id=site_id, dry_run=False)
        assert run1["mapped_count"] == 1
        assert run1["unassigned_count"] == 1
        assert run1["ambiguous_count"] == 1

        refreshed_mapped = rack_service.get_rack(conn, rack_mapped["id"])
        assert refreshed_mapped["location_id"] is not None
        assert refreshed_mapped["floor"] == "F3"
        assert refreshed_mapped["room"] == "Room-301"
        assert rack_service.get_rack(conn, rack_empty["id"]).get("location_id") is None
        assert rack_service.get_rack(conn, rack_ambig["id"]).get("location_id") is None

        # Check installed device/U-slot/asset ownership stayed untouched.
        dev_after = rack_service.get_rack_device(conn, installed["id"])
        assert dev_after["rack_id"] == rack_mapped["id"]
        assert int(dev_after["start_u"]) == 5
        assert dev_after["asset_id"] == asset["id"]

        # Check backfill status table records.
        bf_rows = {
            r["rack_id"]: r["status"]
            for r in conn.execute(
                "SELECT rack_id, status FROM rack_location_backfill_records WHERE site_id = ?",
                (site_id,),
            ).fetchall()
        }
        assert bf_rows == {
            rack_mapped["id"]: "mapped",
            rack_empty["id"]: "unassigned",
            rack_ambig["id"]: "ambiguous",
        }

        # 4. Second run is strictly idempotent.
        run2 = location_service.backfill_rack_locations(conn, site_id=site_id, dry_run=False)
        assert run2["mapped_count"] == 0
        assert run2["already_mapped_count"] == 1
    finally:
        conn.close()


def test_w3_rack_authoritative_location_and_one_way_projection(isolated_db, make_user, monkeypatch):
    """Creating/updating a rack with location_id projects floor/room and rejects cross-site binding."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    bld = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a1, "location_type": "building", "name": "Bldg-1"},
    ).json()["data"]
    flr = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a1, "location_type": "floor", "name": "2F", "parent_id": bld["id"]},
    ).json()["data"]
    room = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a1, "location_type": "server_room", "name": "Hall-201", "parent_id": flr["id"]},
    ).json()["data"]
    other_room = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_b1),
        json={"site_id": env.site_b1, "location_type": "server_room", "name": "Foreign-Hall"},
    ).json()["data"]

    # Cross-site location_id must be rejected on create (422).
    bad_rack = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("cross-loc"),
            "site_id": env.site_a1,
            "location_id": other_room["id"],
            "total_u": 42,
        },
    )
    assert bad_rack.status_code == 422, bad_rack.text

    # Authoritative location_id projects floor/room even if legacy fields disagree.
    good_rack_resp = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_a1),
        json={
            "name": unique_id("auth-loc"),
            "site_id": env.site_a1,
            "location_id": room["id"],
            "mount_form": "wall_mount",
            "ip_rating": "IP54",
            "floor": "WRONG-FLOOR",
            "room": "WRONG-ROOM",
            "total_u": 12,
        },
    )
    assert good_rack_resp.status_code == 200, good_rack_resp.text
    rack = good_rack_resp.json()["data"]
    assert rack["location_id"] == room["id"]
    assert rack["floor"] == "2F"
    assert rack["room"] == "Hall-201"
    assert rack["mount_form"] == "wall_mount"
    assert rack["ip_rating"] == "IP54"

    # Subtree filter on GET /api/racks?location_id=<bld> returns descendant racks.
    filtered = api_request(
        "GET",
        f"/api/racks?location_id={bld['id']}",
        headers=env.headers(env.viewer_a1),
    )
    assert filtered.status_code == 200
    assert [r["id"] for r in filtered.json()["data"]] == [rack["id"]]

    # Renaming the room updates legacy floor/room projection on bound racks.
    rename_resp = api_request(
        "PATCH",
        f"/api/locations/{room['id']}",
        headers=env.headers(env.operator_a1),
        json={"name": "Hall-201-Renamed", "expected_revision": room["revision"]},
    )
    assert rename_resp.status_code == 200, rename_resp.text
    rack_after = api_request(
        "GET", f"/api/racks/{rack['id']}", headers=env.headers(env.viewer_a1)
    ).json()["data"]
    assert rack_after["room"] == "Hall-201-Renamed"
    assert rack_after["room_name"] == "Hall-201-Renamed"


def test_w3_delete_location_cleans_empty_plan_and_blocks_populated_plan(isolated_db, make_user, monkeypatch):
    """Deleting a room removes an empty linked spatial plan, or rejects 409 if layout items exist."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    empty_room = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a1, "location_type": "server_room", "name": "Temp-Empty-Room"},
    ).json()["data"]
    empty_plan_resp = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": empty_room["id"],
            "plan_kind": "room",
            "name": "Temp-Empty-Room",
            "width_m": 12,
            "depth_m": 10,
        },
    )
    assert empty_plan_resp.status_code == 200, empty_plan_resp.text

    del_empty = api_request(
        "DELETE",
        f"/api/locations/{empty_room['id']}",
        headers=env.headers(env.operator_a1),
    )
    assert del_empty.status_code == 200, del_empty.text

    # Populated plan blocks deletion with 409 rather than a raw FK 500 error.
    busy_room = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.admin_a),
        json={"site_id": env.site_a1, "location_type": "server_room", "name": "Temp-Busy-Room"},
    ).json()["data"]
    busy_plan = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": busy_room["id"],
            "plan_kind": "room",
            "name": "Temp-Busy-Room",
            "width_m": 12,
            "depth_m": 10,
        },
    ).json()["data"]
    save_layout = api_request(
        "PUT",
        f"/api/spatial/plans/{busy_plan['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": busy_plan["revision"],
            "allow_collisions": True,
            "items": [
                {
                    "item_type": "door",
                    "label": "Door-1",
                    "x_m": 1.0,
                    "y_m": 0.5,
                    "z_m": 0.0,
                    "width_m": 1.0,
                    "depth_m": 0.2,
                    "height_m": 2.1,
                    "rotation_deg": 0.0,
                    "mount_surface": "floor",
                }
            ],
        },
    )
    assert save_layout.status_code == 200, save_layout.text

    del_busy = api_request(
        "DELETE",
        f"/api/locations/{busy_room['id']}",
        headers=env.headers(env.operator_a1),
    )
    assert del_busy.status_code == 409, del_busy.text
