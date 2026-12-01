"""W4-W5 (PR-09/10/11) real PostgreSQL integration, 2D/3D layout, upload, and RBAC tests."""

from __future__ import annotations

import io
import math
from pathlib import Path

import pytest
from PIL import Image

from api import assets, spatial
from main import app
from services import location_service, rack_service, spatial_layout_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    assert_no_db_mutation,
    seed_two_tenant_topology,
    snapshot_db_state,
    unique_id,
)


def _ensure_spatial_router_mounted() -> None:
    existing_paths = {getattr(route, "path", "") for route in app.routes}
    if "/api/spatial/plans" not in existing_paths:
        app.include_router(spatial.router, prefix="/api")


_ensure_spatial_router_mounted()


def _seed_site(isolated_db, *, tenant_id: str = "tenant-default", suffix: str = "w4") -> str:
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


def _snapshot_spatial_and_cmdb(conn) -> dict:
    base = snapshot_db_state(conn)
    base["locations"] = [
        dict(r) for r in conn.execute("SELECT * FROM locations ORDER BY id").fetchall()
    ]
    base["spatial_plans"] = [
        dict(r) for r in conn.execute("SELECT * FROM spatial_plans ORDER BY id").fetchall()
    ]
    base["spatial_layout_items"] = [
        dict(r) for r in conn.execute("SELECT * FROM spatial_layout_items ORDER BY id").fetchall()
    ]
    base["spatial_change_log"] = [
        dict(r) for r in conn.execute("SELECT * FROM spatial_change_log ORDER BY id").fetchall()
    ]
    return base


def _make_image_bytes(fmt: str, width: int = 120, height: int = 80, color=(32, 96, 160, 255)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGBA", (width, height), color)
    img.save(buf, format=fmt)
    return buf.getvalue()


def _cleanup_storage_key(storage_key: str) -> None:
    if storage_key:
        target = spatial_layout_service.SPATIAL_PLANS_DIR / storage_key
        if target.exists():
            target.unlink(missing_ok=True)


def test_w4_m0352_schema_constraints_and_auth_rack_unique_index(isolated_db):
    """Verify m0352 tables, indexes, and single authoritative rack placement index."""
    site_id = _seed_site(isolated_db, suffix="m0352")
    conn = isolated_db["module"].get_db_connection()
    try:
        for table in ("spatial_plans", "spatial_layout_items"):
            assert conn.execute("SELECT to_regclass(?)", (table,)).fetchone()[0] == table

        mig = conn.execute(
            "SELECT name FROM schema_migrations WHERE version = 352"
        ).fetchone()
        assert mig is not None and mig["name"] == "spatial_plans_and_layouts"

        idx_rows = {
            r["indexname"]
            for r in conn.execute(
                """SELECT indexname
                     FROM pg_indexes
                    WHERE tablename IN ('spatial_plans', 'spatial_layout_items')"""
            ).fetchall()
        }
        assert "idx_spatial_plans_site" in idx_rows
        assert "uq_spatial_layout_items_auth_rack" in idx_rows

        room_1 = location_service.create_location(
            conn, site_id=site_id, location_type="server_room", name="Room-1", code="RM-1"
        )
        room_2 = location_service.create_location(
            conn, site_id=site_id, location_type="server_room", name="Room-2", code="RM-2"
        )
        rack_1 = rack_service.create_rack(
            conn, name=unique_id("r-uq"), site_id=site_id, location_id=room_1["id"], total_u=42
        )

        plan_1 = spatial_layout_service.create_plan(
            conn,
            site_id=site_id,
            location_id=room_1["id"],
            plan_kind="room",
            name="Room-1 Plan",
            width_m=12.0,
            depth_m=8.0,
        )
        assert plan_1["calibrated"] is False
        assert plan_1["revision"] == 1

        with pytest.raises(spatial_layout_service.SpatialLayoutError) as dup_plan:
            spatial_layout_service.create_plan(
                conn,
                site_id=site_id,
                location_id=room_1["id"],
                plan_kind="room",
                name="Duplicate Room-1 Plan",
                width_m=10.0,
                depth_m=8.0,
            )
        assert dup_plan.value.status_code == 409
        assert dup_plan.value.code == "PLAN_ALREADY_EXISTS"

        plan_2 = spatial_layout_service.create_plan(
            conn,
            site_id=site_id,
            location_id=room_2["id"],
            plan_kind="room",
            name="Room-2 Plan",
            width_m=10.0,
            depth_m=8.0,
        )

        spatial_layout_service.save_plan_layout(
            conn,
            plan_1["id"],
            expected_revision=1,
            items=[
                {
                    "item_type": "rack",
                    "label": "R1",
                    "rack_id": rack_1["id"],
                    "x_m": 2.0,
                    "y_m": 2.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                    "is_authoritative": 1,
                }
            ],
        )

        # Authoritative placement of rack_1 (owned by room_1) on room_2's plan_2 must fail with 422.
        with pytest.raises(spatial_layout_service.SpatialLayoutError) as wrong_loc:
            spatial_layout_service.save_plan_layout(
                conn,
                plan_2["id"],
                expected_revision=1,
                items=[
                    {
                        "item_type": "rack",
                        "label": "R1-Copy",
                        "rack_id": rack_1["id"],
                        "x_m": 1.0,
                        "y_m": 1.0,
                        "z_m": 0.0,
                        "width_m": 0.6,
                        "depth_m": 1.0,
                        "height_m": 2.0,
                        "is_authoritative": 1,
                    }
                ],
            )
        assert wrong_loc.value.status_code == 422
        assert wrong_loc.value.code == "RACK_LOCATION_MISMATCH"

        # Authoritative placement of the same rack on a site-level plan (no location_id) must hit the 409 unique index.
        campus_plan = spatial_layout_service.create_plan(
            conn,
            site_id=site_id,
            location_id=None,
            plan_kind="campus",
            name="Campus Plan",
            width_m=30.0,
            depth_m=20.0,
        )
        with pytest.raises(spatial_layout_service.SpatialLayoutError) as dup_rack:
            spatial_layout_service.save_plan_layout(
                conn,
                campus_plan["id"],
                expected_revision=1,
                items=[
                    {
                        "item_type": "rack",
                        "label": "R1-Dup",
                        "rack_id": rack_1["id"],
                        "x_m": 1.0,
                        "y_m": 1.0,
                        "z_m": 0.0,
                        "width_m": 0.6,
                        "depth_m": 1.0,
                        "height_m": 2.0,
                        "is_authoritative": 1,
                    }
                ],
            )
        assert dup_rack.value.status_code == 409
        assert dup_rack.value.code == "RACK_ALREADY_PLACED"

        # Non-authoritative reference (is_authoritative=0) is permitted by partial index.
        saved_non_auth = spatial_layout_service.save_plan_layout(
            conn,
            plan_2["id"],
            expected_revision=1,
            items=[
                {
                    "item_type": "rack",
                    "label": "R1-Ref",
                    "rack_id": rack_1["id"],
                    "x_m": 1.0,
                    "y_m": 1.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                    "is_authoritative": 0,
                }
            ],
        )
        assert len(saved_non_auth["items"]) == 1
        assert saved_non_auth["items"][0]["is_authoritative"] is False
    finally:
        conn.close()


def test_w4_atomic_save_3d_mapping_stacking_collision_and_non_destructive_delete(isolated_db):
    """Test finite float guards, 2D/3D z_m mapping, stacking vs collision, expected_revision 409, and non-destructive delete."""
    site_id = _seed_site(isolated_db, suffix="layout")
    conn = isolated_db["module"].get_db_connection()
    try:
        room = location_service.create_location(
            conn, site_id=site_id, location_type="server_room", name="Hall-1", code="H1"
        )
        rack = rack_service.create_rack(
            conn, name=unique_id("r-lay"), site_id=site_id, location_id=room["id"], total_u=42
        )
        asset = assets.create_asset(
            assets.AssetCreate(
                asset_type="server",
                asset_tag=unique_id("ast-lay"),
                hostname=unique_id("srv-lay"),
                site_id=site_id,
                management_ip="192.0.2.155",
            )
        )
        plan = spatial_layout_service.create_plan(
            conn,
            site_id=site_id,
            location_id=room["id"],
            plan_kind="room",
            name="Hall-1 Plan",
            width_m=20.0,
            depth_m=15.0,
        )

        # Reject non-finite geometry values (NaN / Inf / non-positive dimensions).
        for bad_val in (float("nan"), float("inf"), -1.0, 0.0):
            with pytest.raises(spatial_layout_service.SpatialLayoutError) as geom_err:
                spatial_layout_service.save_plan_layout(
                    conn,
                    plan["id"],
                    expected_revision=1,
                    items=[
                        {
                            "item_type": "rack",
                            "label": "Bad",
                            "x_m": 1.0,
                            "y_m": 1.0,
                            "z_m": 0.0,
                            "width_m": bad_val,
                            "depth_m": 1.0,
                            "height_m": 2.0,
                        }
                    ],
                )
            assert geom_err.value.status_code == 422

        # Legal vertical stacking: rack on floor [0.0, 2.0] + PDU/asset on top [2.0, 2.5].
        saved_stack = spatial_layout_service.save_plan_layout(
            conn,
            plan["id"],
            expected_revision=1,
            allow_collisions=False,
            actor_id="tester",
            items=[
                {
                    "item_type": "rack",
                    "label": "Rack-A1",
                    "rack_id": rack["id"],
                    "x_m": 3.0,
                    "y_m": 4.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                    "rotation_deg": 90.0,
                },
                {
                    "item_type": "asset",
                    "label": "Top-Unit",
                    "asset_id": asset["id"],
                    "x_m": 3.0,
                    "y_m": 4.0,
                    "z_m": 2.0,
                    "width_m": 0.5,
                    "depth_m": 0.5,
                    "height_m": 0.5,
                    "rotation_deg": 0.0,
                    "mount_surface": "rack_mounted",
                },
            ],
        )
        assert saved_stack["revision"] == 2
        assert saved_stack["collisions"] == []

        by_label = {item["label"]: item for item in saved_stack["items"]}
        rack_w3d = by_label["Rack-A1"]["world_3d"]
        assert rack_w3d["x"] == pytest.approx(3.0)
        assert rack_w3d["y"] == pytest.approx(1.0)  # z_m(0.0) + height_m(2.0)/2
        assert rack_w3d["z"] == pytest.approx(4.0)  # 2D y_m -> 3D z
        assert rack_w3d["rotation_y_rad"] == pytest.approx(-math.pi / 2.0)

        top_w3d = by_label["Top-Unit"]["world_3d"]
        assert top_w3d["y"] == pytest.approx(2.25)  # z_m(2.0) + height_m(0.5)/2

        # Stale expected_revision must fail with 409 REVISION_CONFLICT.
        with pytest.raises(spatial_layout_service.SpatialLayoutError) as rev_err:
            spatial_layout_service.save_plan_layout(
                conn, plan["id"], expected_revision=1, items=[]
            )
        assert rev_err.value.status_code == 409
        assert rev_err.value.code == "REVISION_CONFLICT"

        # Overlapping Z intervals with rotated 2D footprint overlap must trigger collision.
        overlapping_items = [
            {
                "item_type": "rack",
                "label": "R-Base",
                "x_m": 5.0,
                "y_m": 5.0,
                "z_m": 0.0,
                "width_m": 1.0,
                "depth_m": 2.0,
                "height_m": 2.0,
                "rotation_deg": 45.0,
            },
            {
                "item_type": "crac",
                "label": "CRAC-Collide",
                "x_m": 5.8,
                "y_m": 5.0,
                "z_m": 1.5,
                "width_m": 0.8,
                "depth_m": 0.8,
                "height_m": 1.0,
                "rotation_deg": 0.0,
            },
        ]
        with pytest.raises(spatial_layout_service.SpatialLayoutError) as col_err:
            spatial_layout_service.save_plan_layout(
                conn,
                plan["id"],
                expected_revision=2,
                allow_collisions=False,
                items=overlapping_items,
            )
        assert col_err.value.status_code == 409
        assert col_err.value.code == "LAYOUT_COLLISION"

        # With allow_collisions=True, save succeeds and reports collisions.
        saved_col = spatial_layout_service.save_plan_layout(
            conn,
            plan["id"],
            expected_revision=2,
            allow_collisions=True,
            items=overlapping_items,
        )
        assert saved_col["revision"] == 3
        assert len(saved_col["collisions"]) == 1

        # Non-destructive replace with empty items removes layout items but preserves CMDB rack/asset.
        cleared = spatial_layout_service.save_plan_layout(
            conn, plan["id"], expected_revision=3, items=[]
        )
        assert cleared["revision"] == 4
        assert cleared["items"] == []
        assert rack_service.get_rack(conn, rack["id"])["id"] == rack["id"]
        asset_row = conn.execute(
            "SELECT id FROM physical_assets WHERE id = ?", (asset["id"],)
        ).fetchone()
        assert asset_row is not None

        logs = conn.execute(
            "SELECT action, revision FROM spatial_change_log WHERE entity_id = ? ORDER BY revision",
            (plan["id"],),
        ).fetchall()
        assert [(r["action"], int(r["revision"])) for r in logs] == [
            ("create", 1),
            ("save_layout", 2),
            ("save_layout", 3),
            ("save_layout", 4),
        ]
    finally:
        conn.close()


def test_w4_cross_site_and_duplicate_rack_rejection_via_api(isolated_db, make_user, monkeypatch):
    """Verify cross-site location/rack/anchor rejection (422) and duplicate rack rejection (409)."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    room_a1 = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a1, "location_type": "server_room", "name": "Room-A1"},
    ).json()["data"]
    room_a1_b = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a1, "location_type": "server_room", "name": "Room-A1-B"},
    ).json()["data"]
    room_b1 = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_b1),
        json={"site_id": env.site_b1, "location_type": "server_room", "name": "Room-B1"},
    ).json()["data"]

    rack_a1 = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_a1),
        json={"name": unique_id("rk-a1"), "site_id": env.site_a1, "location_id": room_a1["id"], "total_u": 42},
    ).json()["data"]
    rack_b1 = api_request(
        "POST",
        "/api/racks",
        headers=env.headers(env.operator_b1),
        json={"name": unique_id("rk-b1"), "site_id": env.site_b1, "total_u": 42},
    ).json()["data"]

    # Cross-site location on plan creation must fail with 422.
    bad_plan = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": room_b1["id"],
            "plan_kind": "room",
            "name": "Cross-Site Plan",
            "width_m": 10.0,
            "depth_m": 10.0,
        },
    )
    assert bad_plan.status_code == 422, bad_plan.text

    plan_a1 = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": room_a1["id"],
            "plan_kind": "room",
            "name": "Plan A1",
            "width_m": 12.0,
            "depth_m": 10.0,
        },
    ).json()["data"]
    plan_a1_b = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": room_a1_b["id"],
            "plan_kind": "room",
            "name": "Plan A1-B",
            "width_m": 12.0,
            "depth_m": 10.0,
        },
    ).json()["data"]

    # Cross-site rack_id in layout -> 422.
    bad_rack_put = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": 1,
            "items": [
                {
                    "item_type": "rack",
                    "label": "ForeignRack",
                    "rack_id": rack_b1["id"],
                    "x_m": 1.0,
                    "y_m": 1.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                }
            ],
        },
    )
    assert bad_rack_put.status_code == 422, bad_rack_put.text

    # Cross-site anchor_location_id in layout -> 422.
    bad_anchor_put = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": 1,
            "items": [
                {
                    "item_type": "hotspot",
                    "label": "ForeignAnchor",
                    "anchor_location_id": room_b1["id"],
                    "x_m": 1.0,
                    "y_m": 1.0,
                    "z_m": 0.0,
                    "width_m": 0.5,
                    "depth_m": 0.5,
                    "height_m": 0.5,
                }
            ],
        },
    )
    assert bad_anchor_put.status_code == 422, bad_anchor_put.text

    # Place rack_a1 authoritatively on plan_a1 -> 200; duplicate on plan_a1_b -> 409.
    ok_put = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": 1,
            "items": [
                {
                    "item_type": "rack",
                    "label": "Rack-A1",
                    "rack_id": rack_a1["id"],
                    "x_m": 2.0,
                    "y_m": 2.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                    "is_authoritative": 1,
                }
            ],
        },
    )
    assert ok_put.status_code == 200, ok_put.text

    # Same-site different room plan rejects authoritative placement (422 RACK_LOCATION_MISMATCH).
    wrong_room_put = api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1_b['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": 1,
            "items": [
                {
                    "item_type": "rack",
                    "label": "Rack-A1-WrongRoom",
                    "rack_id": rack_a1["id"],
                    "x_m": 2.0,
                    "y_m": 2.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                    "is_authoritative": 1,
                }
            ],
        },
    )
    assert wrong_room_put.status_code == 422, wrong_room_put.text

    # Duplicate authoritative placement on a site-level plan (no location_id) hits 409 unique index.
    campus_a1 = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": None,
            "plan_kind": "campus",
            "name": "Campus A1",
            "width_m": 20.0,
            "depth_m": 15.0,
        },
    ).json()["data"]
    dup_put = api_request(
        "PUT",
        f"/api/spatial/plans/{campus_a1['id']}/layout",
        headers=env.headers(env.operator_a1),
        json={
            "expected_revision": 1,
            "items": [
                {
                    "item_type": "rack",
                    "label": "Rack-A1-Dup",
                    "rack_id": rack_a1["id"],
                    "x_m": 2.0,
                    "y_m": 2.0,
                    "z_m": 0.0,
                    "width_m": 0.6,
                    "depth_m": 1.0,
                    "height_m": 2.0,
                    "is_authoritative": 1,
                }
            ],
        },
    )
    assert dup_put.status_code == 409, dup_put.text


def test_w5_controlled_png_webp_upload_and_site_scoped_download(isolated_db, make_user, monkeypatch):
    """Test PNG/WebP validation, re-encoding, opaque storage key, calibration bump, and 403 scoped download."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    created_keys: list[str] = []

    try:
        room_a1 = api_request(
            "POST",
            "/api/locations",
            headers=env.headers(env.operator_a1),
            json={"site_id": env.site_a1, "location_type": "server_room", "name": "BG-Room-A1"},
        ).json()["data"]
        plan = api_request(
            "POST",
            "/api/spatial/plans",
            headers=env.headers(env.operator_a1),
            json={
                "site_id": env.site_a1,
                "location_id": room_a1["id"],
                "plan_kind": "room",
                "name": "BG Plan",
                "width_m": 15.0,
                "depth_m": 10.0,
            },
        ).json()["data"]
        plan_id = plan["id"]

        # Reject spoofed SVG / HTML / arbitrary bytes / mismatched content-type or extension.
        spoof_cases = [
            ("evil.png", b"<svg onload='alert(1)'></svg>", "image/png"),
            ("bad.png", b"not-a-real-image-payload", "image/png"),
            ("empty.png", b"", "image/png"),
            ("spoof.svg", _make_image_bytes("PNG"), "image/png"),
            ("evil.png", _make_image_bytes("PNG"), "text/html"),
        ]
        for fname, payload, ctype in spoof_cases:
            resp = api_request(
                "POST",
                f"/api/spatial/plans/{plan_id}/background",
                headers=env.headers(env.operator_a1),
                files={"file": (fname, payload, ctype)},
            )
            assert resp.status_code == 422, f"Expected 422 for {fname} ({ctype}), got {resp.status_code}: {resp.text}"

        # Upload real PNG with calibration metadata.
        png_bytes = _make_image_bytes("PNG", width=200, height=100)
        up_png = api_request(
            "POST",
            f"/api/spatial/plans/{plan_id}/background",
            headers=env.headers(env.operator_a1),
            files={"file": ("../client-secret-path/floorplan.png", png_bytes, "image/png")},
            data={
                "meters_per_px": "0.05",
                "origin_x_m": "1.25",
                "origin_y_m": "-0.5",
                "rotation_deg": "12.5",
                "expected_revision": "1",
            },
        )
        assert up_png.status_code == 200, up_png.text
        png_plan = up_png.json()["data"]
        png_key = png_plan["background_storage_key"]
        created_keys.append(png_key)
        assert png_key.endswith(".png")
        assert "/" not in png_key and "\\" not in png_key and "client-secret" not in png_key
        assert (spatial_layout_service.SPATIAL_PLANS_DIR / png_key).is_file()
        assert png_plan["background_width_px"] == 200
        assert png_plan["background_height_px"] == 100
        assert png_plan["calibrated"] is True
        assert png_plan["meters_per_px"] == pytest.approx(0.05)
        assert png_plan["calibration_revision"] == 2
        assert png_plan["revision"] == 2

        # Authorized viewer on site_a1 can download background.
        dl_ok = api_request(
            "GET",
            f"/api/spatial/plans/{plan_id}/background",
            headers=env.headers(env.viewer_a1),
        )
        assert dl_ok.status_code == 200
        assert dl_ok.headers["content-type"].startswith("image/png")
        assert dl_ok.headers.get("x-content-type-options") == "nosniff"
        assert dl_ok.content[:8] == b"\x89PNG\r\n\x1a\n"

        # Cross-tenant / out-of-scope user gets 403 on background download.
        dl_cross = api_request(
            "GET",
            f"/api/spatial/plans/{plan_id}/background",
            headers=env.headers(env.operator_b1),
        )
        assert dl_cross.status_code == 403

        dl_norack = api_request(
            "GET",
            f"/api/spatial/plans/{plan_id}/background",
            headers=env.headers(env.no_rack_operator_a),
        )
        assert dl_norack.status_code == 403

        # Replace with real WebP; verify old PNG cleaned up and calibration_revision bumped again.
        webp_bytes = _make_image_bytes("WEBP", width=160, height=90)
        up_webp = api_request(
            "POST",
            f"/api/spatial/plans/{plan_id}/background",
            headers=env.headers(env.operator_a1),
            files={"file": ("plan.webp", webp_bytes, "image/webp")},
            data={"expected_revision": "2"},
        )
        assert up_webp.status_code == 200, up_webp.text
        webp_plan = up_webp.json()["data"]
        webp_key = webp_plan["background_storage_key"]
        created_keys.append(webp_key)
        assert webp_key.endswith(".webp")
        assert not (spatial_layout_service.SPATIAL_PLANS_DIR / png_key).exists()
        assert (spatial_layout_service.SPATIAL_PLANS_DIR / webp_key).is_file()
        assert webp_plan["background_width_px"] == 160
        assert webp_plan["background_height_px"] == 90
        assert webp_plan["calibration_revision"] == 3
        assert webp_plan["revision"] == 3

        dl_webp = api_request(
            "GET",
            f"/api/spatial/plans/{plan_id}/background",
            headers=env.headers(env.viewer_a1),
        )
        assert dl_webp.status_code == 200
        assert dl_webp.headers["content-type"].startswith("image/webp")
        assert dl_webp.content[:4] == b"RIFF" and dl_webp.content[8:12] == b"WEBP"
    finally:
        for key in created_keys:
            _cleanup_storage_key(key)


def test_w4_w5_rbac_zero_mutation(isolated_db, make_user, monkeypatch):
    """Verify RBAC denials across spatial endpoints leave zero persistent DB or file mutations."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    room_a1 = api_request(
        "POST",
        "/api/locations",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a1, "location_type": "server_room", "name": "RBAC-Room"},
    ).json()["data"]
    plan_a1 = api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "location_id": room_a1["id"],
            "plan_kind": "room",
            "name": "RBAC Plan",
            "width_m": 10.0,
            "depth_m": 8.0,
        },
    ).json()["data"]

    conn = isolated_db["module"].get_db_connection()
    try:
        before = _snapshot_spatial_and_cmdb(conn)
    finally:
        conn.close()

    png_bytes = _make_image_bytes("PNG", width=32, height=32)

    # Viewer cannot mutate plans, layouts, or backgrounds.
    assert api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.viewer_a1),
        json={"site_id": env.site_a1, "plan_kind": "floor", "name": "Denied", "width_m": 10, "depth_m": 10},
    ).status_code == 403
    assert api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.viewer_a1),
        json={"expected_revision": 1, "items": []},
    ).status_code == 403
    assert api_request(
        "POST",
        f"/api/spatial/plans/{plan_a1['id']}/background",
        headers=env.headers(env.viewer_a1),
        files={"file": ("bg.png", png_bytes, "image/png")},
    ).status_code == 403

    # Operator scoped only to site_a1 cannot create plan in site_a2.
    assert api_request(
        "POST",
        "/api/spatial/plans",
        headers=env.headers(env.operator_a1),
        json={"site_id": env.site_a2, "plan_kind": "floor", "name": "SiteA2Denied", "width_m": 10, "depth_m": 10},
    ).status_code == 403

    # Operator with NO rack scope is denied on reads & writes.
    assert api_request(
        "GET",
        f"/api/spatial/locations/{room_a1['id']}/plan",
        headers=env.headers(env.no_rack_operator_a),
    ).status_code == 403
    assert api_request(
        "GET",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.no_rack_operator_a),
    ).status_code == 403
    assert api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.no_rack_operator_a),
        json={"expected_revision": 1, "items": []},
    ).status_code == 403

    # Cross-tenant operator_b1 is denied on all site_a1 detail/write routes and list filters out site_a1.
    assert api_request(
        "GET",
        f"/api/spatial/locations/{room_a1['id']}/plan",
        headers=env.headers(env.operator_b1),
    ).status_code == 403
    assert api_request(
        "GET",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.operator_b1),
    ).status_code == 403
    assert api_request(
        "PUT",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.operator_b1),
        json={"expected_revision": 1, "items": []},
    ).status_code == 403
    assert api_request(
        "POST",
        f"/api/spatial/plans/{plan_a1['id']}/background",
        headers=env.headers(env.operator_b1),
        files={"file": ("bg.png", png_bytes, "image/png")},
    ).status_code == 403

    list_b = api_request("GET", "/api/spatial/plans", headers=env.headers(env.operator_b1))
    assert list_b.status_code == 200
    assert all(p["site_id"] != env.site_a1 for p in list_b.json()["data"])

    # Viewer on site_a1 CAN read plan by location and layout.
    assert api_request(
        "GET",
        f"/api/spatial/locations/{room_a1['id']}/plan",
        headers=env.headers(env.viewer_a1),
    ).status_code == 200
    assert api_request(
        "GET",
        f"/api/spatial/plans/{plan_a1['id']}/layout",
        headers=env.headers(env.viewer_a1),
    ).status_code == 200

    conn = isolated_db["module"].get_db_connection()
    try:
        after = _snapshot_spatial_and_cmdb(conn)
    finally:
        conn.close()
    assert_no_db_mutation(before, after, context="W4/W5 spatial RBAC")
