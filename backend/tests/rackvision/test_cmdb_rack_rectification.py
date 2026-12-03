"""Regression tests covering all backend items (02, 03, 05, 08, 09) from the CMDB Rack Rectification Report."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest
from psycopg2.errors import CheckViolation

from database import get_db_connection
from database.migrations import (
    m0351_spatial_locations_foundation,
    m0352_spatial_plans_and_layouts,
    m0354_spatial_layout_facility_types,
)
from backend.tests.rackvision.w1_p0_fixtures import api_request, seed_two_tenant_topology, unique_id


def test_item02_migration_v354_upgrade_preserves_existing_items_and_allows_new_facilities(isolated_db):
    """PostgreSQL upgrade from m0352 to m0354 preserves rows and expands the facility CHECK."""
    schema = f"spatial_migration_{unique_id('case').replace('-', '_')}"
    with get_db_connection() as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
        conn.execute(f'SET search_path TO "{schema}", public')
        conn.execute("CREATE TABLE sites (id TEXT PRIMARY KEY, tenant_id TEXT DEFAULT 'tenant-default')")
        conn.execute("CREATE TABLE racks (id TEXT PRIMARY KEY, site_id TEXT)")
        conn.execute("INSERT INTO sites (id) VALUES ('s1')")
        m0351_spatial_locations_foundation.upgrade(conn.cursor(), True)
        m0352_spatial_plans_and_layouts.upgrade(conn.cursor(), True)
        conn.execute(
            "INSERT INTO locations (id, tenant_id, site_id, location_type, code, name) VALUES ('l1', 'tenant-default', 's1', 'server_room', 'RM-1', 'Room 1')"
        )
        conn.execute(
            "INSERT INTO spatial_plans (id, tenant_id, site_id, location_id, plan_kind, name, width_m, depth_m) VALUES ('p1', 'tenant-default', 's1', 'l1', 'room', 'Room 1', 12, 10)"
        )
        conn.execute(
            "INSERT INTO spatial_layout_items (id, plan_id, item_type, label, width_m, depth_m, height_m) VALUES ('i-old', 'p1', 'crac', 'CRAC-1', 1.0, 1.0, 2.0)"
        )
        conn.commit()

        for new_type in ("battery", "fire", "console"):
            conn.execute("SAVEPOINT facility_type_probe")
            with pytest.raises(CheckViolation):
                conn.execute(
                    "INSERT INTO spatial_layout_items (id, plan_id, item_type, label, width_m, depth_m, height_m) VALUES (?, 'p1', ?, ?, 1.0, 1.0, 2.0)",
                    (f"fail-{new_type}", new_type, new_type),
                )
            conn.execute("ROLLBACK TO SAVEPOINT facility_type_probe")
            conn.execute("RELEASE SAVEPOINT facility_type_probe")

        m0354_spatial_layout_facility_types.upgrade(conn.cursor(), True)
        for new_type in ("battery", "fire", "console"):
            conn.execute(
                "INSERT INTO spatial_layout_items (id, plan_id, item_type, label, width_m, depth_m, height_m) VALUES (?, 'p1', ?, ?, 1.0, 1.0, 2.0)",
                (f"ok-{new_type}", new_type, new_type.upper()),
            )
        conn.commit()
        rows = conn.execute("SELECT id, item_type FROM spatial_layout_items ORDER BY id").fetchall()
        assert {(row["id"], row["item_type"]) for row in rows} == {
            ("i-old", "crac"),
            ("ok-battery", "battery"),
            ("ok-fire", "fire"),
            ("ok-console", "console"),
        }


def test_item02_api_saves_battery_fire_console_and_reloads(isolated_db, make_user, monkeypatch):
    """API layout save persists battery, fire, console alongside existing facilities."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    created = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "Facility-Room",
            "initial_plan": {"plan_kind": "room", "width_m": 16, "depth_m": 12},
        },
    )
    assert created.status_code == 200, created.text
    plan = created.json()["data"]["plan"]

    save_resp = api_request(
        "PUT",
        f"/api/spatial/plans/{plan['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": plan["revision"],
            "allow_collisions": True,
            "items": [
                {"item_type": "crac", "label": "CRAC-1", "x_m": 1, "y_m": 1, "z_m": 0, "width_m": 1.2, "depth_m": 0.9, "height_m": 2.1},
                {"item_type": "battery", "label": "BAT-1", "x_m": 3, "y_m": 1, "z_m": 0, "width_m": 0.8, "depth_m": 0.8, "height_m": 1.8},
                {"item_type": "fire", "label": "FIRE-1", "x_m": 5, "y_m": 1, "z_m": 0, "width_m": 0.8, "depth_m": 0.6, "height_m": 1.9},
                {"item_type": "console", "label": "CON-1", "x_m": 7, "y_m": 1, "z_m": 0, "width_m": 1.4, "depth_m": 0.8, "height_m": 1.2},
            ],
        },
    )
    assert save_resp.status_code == 200, save_resp.text
    loaded = api_request(
        "GET",
        f"/api/spatial/plans/{plan['id']}/layout",
        headers=env.headers(env.viewer_a1),
    )
    assert loaded.status_code == 200, loaded.text
    types = {item["item_type"] for item in loaded.json()["data"]["items"]}
    assert types == {"crac", "battery", "fire", "console"}


def test_item03_atomic_create_and_edit_rollback_on_second_step_failure(isolated_db, make_user, monkeypatch):
    """Failed initial plan rolls back location creation; failed move rolls back rename."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    # 1. Invalid initial_plan width_m <= 0 must roll back location creation completely.
    bad_create = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "Atomic-Rollback-Room",
            "initial_plan": {"plan_kind": "room", "width_m": -5, "depth_m": 10},
        },
    )
    assert bad_create.status_code == 422, bad_create.text
    locs_after_bad = api_request(
        "GET",
        f"/api/locations?site_id={env.site_a1}",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert all(l["name"] != "Atomic-Rollback-Room" for l in locs_after_bad)

    # Retry with valid dimensions succeeds cleanly with one location and one plan.
    good_create = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "Atomic-Rollback-Room",
            "initial_plan": {"plan_kind": "room", "width_m": 14, "depth_m": 10},
        },
    )
    assert good_create.status_code == 200, good_create.text
    loc = good_create.json()["data"]
    assert loc["plan"]["location_id"] == loc["id"]

    # 2. Atomic PUT with valid rename + cyclic parent_id=self must fail and keep original name.
    bad_edit = api_request(
        "PUT",
        f"/api/locations/{loc['id']}",
        headers=env.headers(env.operator_a1),
        json={
            "name": "Should-Not-Persist",
            "location_type": "server_room",
            "parent_id": loc["id"],
            "move_parent": True,
            "expected_revision": loc["revision"],
        },
    )
    assert bad_edit.status_code == 409, bad_edit.text
    fetched = api_request(
        "GET",
        f"/api/locations/{loc['id']}",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert fetched["name"] == "Atomic-Rollback-Room"
    assert fetched["parent_id"] is None
    assert fetched["revision"] == loc["revision"]

    # Create valid parent building and retry atomic rename + move.
    bld = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a1, "location_type": "building", "name": "Bldg-Atomic"},
    ).json()["data"]
    good_edit = api_request(
        "PUT",
        f"/api/locations/{loc['id']}",
        headers=env.headers(env.operator_a1),
        json={
            "name": "Atomic-Room-Moved",
            "location_type": "server_room",
            "parent_id": bld["id"],
            "move_parent": True,
            "expected_revision": loc["revision"],
        },
    )
    assert good_edit.status_code == 200, good_edit.text
    moved = good_edit.json()["data"]
    assert moved["name"] == "Atomic-Room-Moved"
    assert moved["parent_id"] == bld["id"]


def test_item08_and_item09_direct_location_placement_and_move_cleanup(isolated_db, make_user, monkeypatch):
    """3F plan accepts direct 3F rack, rejects 4F/child/unassigned; moving rack removes old placement & bumps revision."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    f3_resp = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "floor",
            "name": "3F",
            "initial_plan": {"plan_kind": "floor", "width_m": 20, "depth_m": 15},
        },
    ).json()["data"]
    f4_resp = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "floor",
            "name": "4F",
            "initial_plan": {"plan_kind": "floor", "width_m": 20, "depth_m": 15},
        },
    ).json()["data"]
    child_room = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "3F-SubRoom",
            "parent_id": f3_resp["id"],
        },
    ).json()["data"]

    def _mk_rack(name: str, loc_id: str | None) -> dict:
        payload = {"name": unique_id(name), "site_id": env.site_a1, "total_u": 42}
        if loc_id:
            payload["location_id"] = loc_id
        resp = api_request("POST", "/api/racks", headers=env.headers(env.operator_a1), json=payload)
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]

    r_f3 = _mk_rack("R-3F", f3_resp["id"])
    r_f4 = _mk_rack("R-4F", f4_resp["id"])
    r_child = _mk_rack("R-3F-Child", child_room["id"])
    r_unassigned = _mk_rack("R-Unassigned", None)

    plan_f3 = f3_resp["plan"]
    plan_f4 = f4_resp["plan"]

    # Item 08: Reject 4F, child room, and unassigned racks on 3F plan.
    for wrong_rack in (r_f4, r_child, r_unassigned):
        bad_save = api_request(
            "PUT",
            f"/api/spatial/plans/{plan_f3['id']}/layout",
            headers=env.headers(env.operator_a1),
            json={
                "expected_revision": plan_f3["revision"],
                "allow_collisions": True,
                "items": [
                    {
                        "item_type": "rack",
                        "label": wrong_rack["name"],
                        "rack_id": wrong_rack["id"],
                        "x_m": 2.0,
                        "y_m": 2.0,
                        "z_m": 0.0,
                        "width_m": 0.6,
                        "depth_m": 1.0,
                        "height_m": 2.1,
                        "is_authoritative": 1,
                    }
                ],
            },
        )
        assert bad_save.status_code == 422, bad_save.text
        assert bad_save.json()["detail"]["code"] == "RACK_LOCATION_MISMATCH"

    # Direct 3F rack saves cleanly on 3F plan.
    ok_save_f3 = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_f3['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": plan_f3["revision"],
            "allow_collisions": True,
            "items": [
                {
                    "item_type": "rack",
                    "label": r_f3["name"],
                    "rack_id": r_f3["id"],
                    "x_m": 2.0,
                    "y_m": 2.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.1,
                    "is_authoritative": 1,
                }
            ],
        },
    )
    assert ok_save_f3.status_code == 200, ok_save_f3.text
    f3_rev_before_move = ok_save_f3.json()["data"]["plan"]["revision"]

    # Item 09: Move r_f3 from 3F -> 4F.
    move_resp = api_request(
        "PUT",
        f"/api/racks/{r_f3['id']}",
        headers=env.headers(env.operator_a1),
        json={"location_id": f4_resp["id"]},
    )
    assert move_resp.status_code == 200, move_resp.text
    assert move_resp.json()["data"]["location_id"] == f4_resp["id"]

    # 3F plan must no longer have r_f3 and its revision must have bumped.
    f3_after = api_request(
        "GET",
        f"/api/spatial/plans/{plan_f3['id']}/layout",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert f3_after["items"] == []
    assert f3_after["plan"]["revision"] > f3_rev_before_move

    # Stale 3F tab trying to save with pre-move revision must be rejected with 409.
    stale_save = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_f3['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": f3_rev_before_move,
            "allow_collisions": True,
            "items": [
                {
                    "item_type": "rack",
                    "label": r_f3["name"],
                    "rack_id": r_f3["id"],
                    "x_m": 2.0,
                    "y_m": 2.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.1,
                    "is_authoritative": 1,
                }
            ],
        },
    )
    assert stale_save.status_code == 409, stale_save.text

    # Target 4F plan can now save r_f3 without unique index conflict.
    save_f4 = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_f4['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": plan_f4["revision"],
            "allow_collisions": True,
            "items": [
                {
                    "item_type": "rack",
                    "label": r_f3["name"],
                    "rack_id": r_f3["id"],
                    "x_m": 3.0,
                    "y_m": 3.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.1,
                    "is_authoritative": 1,
                }
            ],
        },
    )
    assert save_f4.status_code == 200, save_f4.text


def test_item05_server_side_location_direct_and_unassigned_paging(isolated_db, make_user, monkeypatch):
    """Server-side location_id, direct_only, unassigned_only, and keyword locate racks beyond page 1."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    parent_loc = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a1, "location_type": "floor", "name": "Paged-Floor"},
    ).json()["data"]
    child_loc = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "Paged-Room",
            "parent_id": parent_loc["id"],
        },
    ).json()["data"]

    # Create 220 racks: 215 unassigned, 2 direct on parent_loc, 3 in child_loc (target sits beyond page 1 of size 200).
    batch_payload = [
        {"name": f"ZZ-UNASSIGNED-{i:03d}", "site_id": env.site_a1, "total_u": 42}
        for i in range(215)
    ]
    batch_payload.extend([
        {"name": "ZZZ-TARGET-DIRECT-1", "site_id": env.site_a1, "location_id": parent_loc["id"], "total_u": 42},
        {"name": "ZZZ-TARGET-DIRECT-2", "site_id": env.site_a1, "location_id": parent_loc["id"], "total_u": 42},
        {"name": "ZZZ-TARGET-CHILD-1", "site_id": env.site_a1, "location_id": child_loc["id"], "total_u": 42},
        {"name": "ZZZ-TARGET-CHILD-2", "site_id": env.site_a1, "location_id": child_loc["id"], "total_u": 42},
        {"name": "ZZZ-TARGET-CHILD-3", "site_id": env.site_a1, "location_id": child_loc["id"], "total_u": 42},
    ])
    batch_resp = api_request(
        "POST",
        "/api/racks/batch",
        headers=env.headers(env.operator_a1),
        json=batch_payload,
    )
    assert batch_resp.status_code == 200, batch_resp.text

    # Page 1 (size 200) does not include ZZZ-TARGET-DIRECT-1, but location_id & keyword queries find it directly!
    page1 = api_request(
        "GET",
        f"/api/racks/summary?site_id={env.site_a1}&page=1&page_size=200",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert page1["total"] >= 220
    assert len(page1["items"]) == 200

    subtree = api_request(
        "GET",
        f"/api/racks/summary?location_id={parent_loc['id']}&page=1&page_size=50",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert subtree["total"] == 5

    direct = api_request(
        "GET",
        f"/api/racks/summary?location_id={parent_loc['id']}&direct_only=true&page=1&page_size=50",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert direct["total"] == 2
    assert {r["name"] for r in direct["items"]} == {"ZZZ-TARGET-DIRECT-1", "ZZZ-TARGET-DIRECT-2"}

    unassigned = api_request(
        "GET",
        f"/api/racks/summary?site_id={env.site_a1}&unassigned_only=true&page=2&page_size=200",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert unassigned["total"] >= 215
    assert len(unassigned["items"]) >= 15

    kw = api_request(
        "GET",
        f"/api/racks/summary?keyword=ZZZ-TARGET-CHILD-3&page=1&page_size=50",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert kw["total"] == 1
    assert kw["items"][0]["name"] == "ZZZ-TARGET-CHILD-3"


def test_batch_import_persists_location_mount_form_and_ip_rating(isolated_db, make_user, monkeypatch):
    """Synced batch import template fields (location_id, mount_form, ip_rating) persist cleanly."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    room_resp = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_type": "server_room",
            "name": "IMP-ROOM-01",
            "code": "IMP-RM-01",
            "width_m": 10.0,
            "depth_m": 8.0,
        },
    )
    assert room_resp.status_code == 200, room_resp.text
    room = room_resp.json()["data"]

    batch_resp = api_request(
        "POST",
        "/api/racks/batch",
        headers=env.headers(env.operator_a1),
        json=[
            {
                "name": "IMP-FLOOR-01",
                "site_id": env.site_a1,
                "location_id": room["id"],
                "room": room["name"],
                "floor": "2F",
                "row": "A列",
                "mount_form": "floor_standing",
                "ip_rating": "IP20",
                "total_u": 48,
                "width_mm": 600,
                "depth_mm": 1000,
                "max_weight_kg": 1200,
                "power_capacity_watts": 12000,
                "allow_front_rear_mount": True,
            },
            {
                "name": "IMP-POLE-01",
                "site_id": env.site_a1,
                "location_id": room["id"],
                "room": room["name"],
                "mount_form": "pillar_mount",
                "ip_rating": "IP65",
                "total_u": 12,
                "width_mm": 600,
                "depth_mm": 600,
                "power_capacity_watts": 1500,
                "allow_front_rear_mount": False,
            },
        ],
    )
    assert batch_resp.status_code == 200, batch_resp.text
    created = batch_resp.json()["data"]
    assert len(created) == 2

    by_name = {r["name"]: r for r in created}
    assert by_name["IMP-FLOOR-01"]["location_id"] == room["id"]
    assert by_name["IMP-FLOOR-01"]["mount_form"] == "floor_standing"
    assert by_name["IMP-FLOOR-01"]["ip_rating"] == "IP20"
    assert by_name["IMP-POLE-01"]["location_id"] == room["id"]
    assert by_name["IMP-POLE-01"]["mount_form"] == "pillar_mount"
    assert by_name["IMP-POLE-01"]["ip_rating"] == "IP65"

    # Verify both imported racks appear directly under IMP-ROOM-01 in summary API
    direct = api_request(
        "GET",
        f"/api/racks/summary?location_id={room['id']}&direct_only=true&page=1&page_size=20",
        headers=env.headers(env.viewer_a1),
    ).json()["data"]
    assert direct["total"] == 2
    assert {r["name"] for r in direct["items"]} == {"IMP-FLOOR-01", "IMP-POLE-01"}

    # Now import a network asset referencing IMP-POLE-01 ONLY by site + rack + U (zero redundant room/mount fields)
    asset_import_resp = api_request(
        "POST",
        "/api/assets/import",
        headers=env.headers(env.operator_a1),
        json=[
            {
                "asset_type": "network_device",
                "asset_tag": "NET-IMP-POLE-001",
                "hostname": "sw-pole-01",
                "vendor": "Cisco",
                "model": "C2960",
                "platform": "cisco_ios",
                "management_ip": "10.88.1.10",
                "status": "active",
                "site_id": env.site_a1,
                "rack": "IMP-POLE-01",
                "planned_start_u": 3,
                "u_height": 1,
                "asset_origin": "existing",
                "lifecycle_status": "production",
                "legacy_production_exempt_reason": "存量设备已在线运行",
                "management_entries": [
                    {
                        "protocol": "ssh",
                        "port": 22,
                        "enabled": True,
                        "credential_mode": "inherit_asset",
                    }
                ],
            }
        ],
    )
    assert asset_import_resp.status_code == 200, asset_import_resp.text
    import_body = asset_import_resp.json()
    assert import_body.get("created", 0) == 1, import_body

    # Verify GET /api/assets automatically derives rack_location_name, rack_mount_form, and rack_ip_rating
    assets_list_resp = api_request(
        "GET",
        f"/api/assets?site_id={env.site_a1}&search=NET-IMP-POLE-001",
        headers=env.headers(env.viewer_a1),
    )
    assert assets_list_resp.status_code == 200, assets_list_resp.text
    assets_data = assets_list_resp.json()
    items = assets_data.get("items") or assets_data.get("data") or []
    matched = [a for a in items if a.get("asset_tag") == "NET-IMP-POLE-001"]
    assert len(matched) == 1, assets_data
    placement = matched[0].get("placement") or {}
    assert placement.get("rack_name") == "IMP-POLE-01"
    assert placement.get("rack_location_id") == room["id"]
    assert placement.get("rack_location_name") == "IMP-ROOM-01"
    assert placement.get("rack_mount_form") == "pillar_mount"
    assert placement.get("rack_ip_rating") == "IP65"
