"""End-to-end PostgreSQL integration tests for POST /api/locations/quick-room."""

from __future__ import annotations

from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    seed_two_tenant_topology,
    unique_id,
)


def test_quick_room_multi_floor_and_standard_racks(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    resp = api_request(
        "POST",
        "/api/locations/quick-room",
        headers=env.headers(env.admin_a),
        json={
            "site_id": env.site_a1,
            "building_name": "核心测试楼",
            "floor_name": "2F",
            "extra_floor_names": ["1F", "3F", "4F"],
            "room_name": "2F核心机房",
            "location_type": "server_room",
            "width_m": 16,
            "depth_m": 12,
            "rack_count": 6,
            "rack_rows": 2,
            "rack_prefix": "R",
            "rack_total_u": 42,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    data = body["data"]
    assert data["building"]["name"] == "核心测试楼"
    assert data["floor"]["name"] == "2F"
    assert {f["name"] for f in data["extra_floors"]} == {"1F", "3F", "4F"}
    assert len(data["racks"]) == 6

    # Verify GET /api/locations immediately returns all 4 floors + building + room
    locs_resp = api_request(
        "GET",
        f"/api/locations?site_id={env.site_a1}",
        headers=env.headers(env.admin_a),
    )
    assert locs_resp.status_code == 200, locs_resp.text
    locs = locs_resp.json()["data"]
    floor_names = {l["name"] for l in locs if l["location_type"] == "floor"}
    assert {"1F", "2F", "3F", "4F"}.issubset(floor_names)

    # Verify 2D plan layout persisted all 6 racks
    plan_id = data["plan"]["id"]
    layout_resp = api_request(
        "GET",
        f"/api/spatial/plans/{plan_id}/layout",
        headers=env.headers(env.admin_a),
    )
    assert layout_resp.status_code == 200, layout_resp.text
    items = layout_resp.json()["data"]["items"]
    assert len(items) == 6

    # Verify an empty quick-created rack can be deleted cleanly (cascading its 2D layout item)
    first_rack_id = data["racks"][0]["id"]
    del_resp = api_request(
        "DELETE",
        f"/api/racks/{first_rack_id}",
        headers=env.headers(env.admin_a),
    )
    assert del_resp.status_code == 200, del_resp.text
    layout_after = api_request(
        "GET",
        f"/api/spatial/plans/{plan_id}/layout",
        headers=env.headers(env.admin_a),
    )
    assert layout_after.status_code == 200, layout_after.text
    assert len(layout_after.json()["data"]["items"]) == 5

    # Verify default DELETE without cascade_empty still returns 409 for backward compatibility
    room_id = data["room"]["id"]
    building_id = data["building"]["id"]
    strict_del = api_request(
        "DELETE",
        f"/api/locations/{room_id}",
        headers=env.headers(env.admin_a),
    )
    assert strict_del.status_code == 409

    # Verify cascade_empty=true deletes the room + its 5 empty racks + 2D floorplan in one call
    cascade_room_del = api_request(
        "DELETE",
        f"/api/locations/{room_id}?cascade_empty=true",
        headers=env.headers(env.admin_a),
    )
    assert cascade_room_del.status_code == 200, cascade_room_del.text

    # Verify cascade_empty=true also deletes the entire empty building + all 4 empty floors
    cascade_bldg_del = api_request(
        "DELETE",
        f"/api/locations/{building_id}?cascade_empty=true",
        headers=env.headers(env.admin_a),
    )
    assert cascade_bldg_del.status_code == 200, cascade_bldg_del.text


def test_quick_room_custom_racks_and_new_site(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    resp = api_request(
        "POST",
        "/api/locations/quick-room",
        headers=env.headers(env.admin_a),
        json={
            "new_site_name": f"园区-{unique_id('s')}",
            "new_site_city": "上海",
            "building_name": "A栋",
            "floor_name": "1F",
            "extra_floor_names": ["2F"],
            "room_name": "混合规格机房",
            "width_m": 20,
            "depth_m": 14,
            "rack_count": 0,
            "custom_racks": [
                {
                    "prefix": "NET",
                    "row_label": "A",
                    "count": 2,
                    "total_u": 42,
                    "width_mm": 600,
                    "depth_mm": 1000,
                    "power_capacity_watts": 5000,
                },
                {
                    "prefix": "SRV",
                    "row_label": "B",
                    "count": 2,
                    "total_u": 47,
                    "width_mm": 800,
                    "depth_mm": 1200,
                    "power_capacity_watts": 10000,
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["created_site"] is True
    assert len(data["racks"]) == 4
    assert {r["name"] for r in data["racks"]} == {"NET-A01", "NET-A02", "SRV-B01", "SRV-B02"}

    # Verify custom_racks were ALSO saved into the 2D spatial layout!
    plan_id = data["plan"]["id"]
    layout_resp = api_request(
        "GET",
        f"/api/spatial/plans/{plan_id}/layout",
        headers=env.headers(env.admin_a),
    )
    assert layout_resp.status_code == 200, layout_resp.text
    items = layout_resp.json()["data"]["items"]
    assert len(items) == 4


def test_quick_room_attach_to_floor_mode(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    resp = api_request(
        "POST",
        "/api/locations/quick-room",
        headers=env.headers(env.admin_a),
        json={
            "site_id": env.site_a1,
            "building_name": "整层机房楼",
            "floor_name": "3F",
            "attach_to_floor": True,
            "width_m": 16,
            "depth_m": 12,
            "rack_count": 4,
            "rack_rows": 2,
            "rack_prefix": "F3",
            "rack_total_u": 42,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    # Room IS the floor itself — no extra nested server_room created
    assert data["room"]["id"] == data["floor"]["id"]
    assert data["plan"]["location_id"] == data["floor"]["id"]
    assert len(data["racks"]) == 4
    assert all(r["location_id"] == data["floor"]["id"] for r in data["racks"])


def test_quick_room_apply_to_all_new_floors(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    resp = api_request(
        "POST",
        "/api/locations/quick-room",
        headers=env.headers(env.admin_a),
        json={
            "site_id": env.site_a1,
            "building_name": "多层批量楼",
            "floor_name": "2F",
            "extra_floor_names": ["3F", "4F"],
            "apply_to_all_new_floors": True,
            "attach_to_floor": True,
            "width_m": 16,
            "depth_m": 12,
            "rack_count": 4,
            "rack_rows": 2,
            "rack_prefix": "R",
            "rack_total_u": 42,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["rooms"]) == 3
    assert len(data["plans"]) == 3
    assert len(data["racks"]) == 12
    assert {r["floor"] for r in data["racks"]} == {"2F", "3F", "4F"}


def test_quick_room_multi_floor_multi_rooms(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    resp = api_request(
        "POST",
        "/api/locations/quick-room",
        headers=env.headers(env.admin_a),
        json={
            "site_id": env.site_a1,
            "building_name": "多层多机房楼",
            "floor_name": "1F",
            "extra_floor_names": ["2F", "3F"],
            "floor_rooms": [
                {"floor_name": "1F", "room_names": ["1F-核心机房A", "1F-汇聚机房B"]},
                {"floor_name": "2F", "room_names": ["2F-服务器机房"]},
                {"floor_name": "3F", "room_names": []},
            ],
            "attach_to_floor": False,
            "width_m": 16,
            "depth_m": 12,
            "rack_count": 3,
            "rack_rows": 1,
            "rack_prefix": "R",
            "rack_total_u": 42,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["rooms"]) == 3
    assert {r["name"] for r in data["rooms"]} == {"1F-核心机房A", "1F-汇聚机房B", "2F-服务器机房"}
    assert len(data["plans"]) == 3
    assert len(data["racks"]) == 9
    # All 3 floors exist (including empty 3F)
    locs_resp = api_request(
        "GET",
        f"/api/locations?site_id={env.site_a1}",
        headers=env.headers(env.admin_a),
    )
    assert locs_resp.status_code == 200
    bldg_id = data["building"]["id"]
    floor_names = {
        l["name"]
        for l in locs_resp.json()["data"]
        if l["location_type"] == "floor" and l["parent_id"] == bldg_id
    }
    assert floor_names == {"1F", "2F", "3F"}
