"""PostgreSQL integration coverage for atomic rack/spatial workbook imports."""

from __future__ import annotations

from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    seed_two_tenant_topology,
    unique_id,
)
from services import location_service


def _snapshot_import_state(conn, site_id: str) -> tuple[list[tuple], list[tuple], list[tuple]]:
    locations = [
        tuple(row)
        for row in conn.execute(
            "SELECT id, parent_id, location_type, code, name FROM locations WHERE site_id = ? ORDER BY id",
            (site_id,),
        ).fetchall()
    ]
    racks = [
        tuple(row)
        for row in conn.execute(
            "SELECT id, site_id, rack_code, name, location_id FROM racks WHERE site_id = ? ORDER BY id",
            (site_id,),
        ).fetchall()
    ]
    changes = [
        tuple(row)
        for row in conn.execute(
            "SELECT id, entity_type, entity_id, action FROM spatial_change_log WHERE site_id = ? ORDER BY id",
            (site_id,),
        ).fetchall()
    ]
    return locations, racks, changes


def _snapshot(isolated_db, site_id: str):
    conn = isolated_db["module"].get_db_connection()
    try:
        return _snapshot_import_state(conn, site_id)
    finally:
        conn.close()


def _error_row(response) -> int:
    return response.json()["error"]["details"]["row"]


def _create_location(conn, site_id: str, location_type: str, name: str, parent_id: str | None = None):
    return location_service.create_location(
        conn,
        site_id=site_id,
        location_type=location_type,
        name=name,
        parent_id=parent_id,
        commit=False,
    )


def test_spatial_import_dry_run_and_shared_ancestor_reuse(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    rows = [
        {
            "excel_row": 8,
            "name": unique_id("rack-import-a"),
            "site_id": env.site_a1,
            "building": "Import Building",
            "floor": "1F",
            "room": "Room 101",
        },
        {
            "excel_row": 9,
            "name": unique_id("rack-import-b"),
            "site_id": env.site_a1,
            "building": "Import Building",
            "floor": "1F",
            "room": "Room 101",
        },
    ]
    before = _snapshot(isolated_db, env.site_a1)

    dry_run = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={"racks": rows},
    )
    assert dry_run.status_code == 200, dry_run.text
    dry_data = dry_run.json()["data"]
    assert [item["row"] for item in dry_data] == [8, 9]
    assert dry_data[0]["site_name"].startswith("Site A1")
    assert dry_data[0]["location_path"] == "Import Building / 1F / Room 101"
    assert dry_data[0]["created_spaces"] == [
        "Import Building",
        "Import Building / 1F",
        "Import Building / 1F / Room 101",
    ]
    assert dry_data[1]["created_spaces"] == []
    assert _snapshot(isolated_db, env.site_a1) == before

    committed = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={"dry_run": False, "racks": rows},
    )
    assert committed.status_code == 200, committed.text
    data = committed.json()["data"]
    assert data[0]["created_spaces"] == dry_data[0]["created_spaces"]
    assert data[1]["created_spaces"] == []
    after = _snapshot(isolated_db, env.site_a1)
    assert len(after[0]) == len(before[0]) + 3
    assert len(after[1]) == len(before[1]) + 2
    assert len(after[2]) == len(before[2]) + 3


def test_spatial_import_failure_rolls_back_prior_rows_and_spaces(isolated_db, make_user, monkeypatch):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    duplicate_name = unique_id("rack-duplicate")
    before = _snapshot(isolated_db, env.site_a1)
    response = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 31,
                    "name": duplicate_name,
                    "site_id": env.site_a1,
                    "building": "Rollback Building",
                    "floor": "1F",
                    "room": "Room 1",
                },
                {
                    "excel_row": 47,
                    "name": duplicate_name,
                    "site_id": env.site_a1,
                    "building": "Rollback Building",
                    "floor": "2F",
                    "room": "Room 2",
                },
            ],
        },
    )
    assert response.status_code == 409, response.text
    assert _error_row(response) == 47
    assert _snapshot(isolated_db, env.site_a1) == before


def test_spatial_import_partial_paths_ambiguity_authorization_and_legacy_rows(
    isolated_db, make_user, monkeypatch
):
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    conn = isolated_db["module"].get_db_connection()
    try:
        building_a = _create_location(conn, env.site_a1, "building", "Building A")
        floor_a = _create_location(conn, env.site_a1, "floor", "1F", building_a["id"])
        room_a = _create_location(conn, env.site_a1, "server_room", "Room Shared", floor_a["id"])
        building_b = _create_location(conn, env.site_a1, "building", "Building B")
        floor_b = _create_location(conn, env.site_a1, "floor", "2F", building_b["id"])
        _create_location(conn, env.site_a1, "server_room", "Room Shared", floor_b["id"])
        conn.commit()
    finally:
        conn.close()

    ambiguous = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {"excel_row": 53, "name": unique_id("ambiguous"), "site_id": env.site_a1, "room": "Room Shared"}
            ],
        },
    )
    assert ambiguous.status_code == 409, ambiguous.text
    assert _error_row(ambiguous) == 53

    partial = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 54,
                    "name": unique_id("path-match"),
                    "site_id": env.site_a1,
                    "room": "Building A/1F/Room Shared",
                }
            ],
        },
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["data"][0]["location_path"] == "Building A / 1F / Room Shared"
    assert partial.json()["data"][0]["created_spaces"] == []

    explicit_location = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 541,
                    "name": unique_id("explicit-location"),
                    "site_id": env.site_a1,
                    "location_id": room_a["id"],
                    "floor": "1F",
                }
            ],
        },
    )
    assert explicit_location.status_code == 200, explicit_location.text
    assert explicit_location.json()["data"][0]["location_path"] == "Building A / 1F / Room Shared"

    ancestor_only = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 542,
                    "name": unique_id("ancestor-only"),
                    "site_id": env.site_a1,
                    "floor": "1F",
                }
            ],
        },
    )
    assert ancestor_only.status_code == 200, ancestor_only.text
    assert ancestor_only.json()["data"][0]["location_path"] == "Building A / 1F / Room Shared"

    missing = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 55,
                    "name": unique_id("missing-partial"),
                    "site_id": env.site_a1,
                    "building": "Building A",
                    "floor": "missing floor",
                }
            ],
        },
    )
    assert missing.status_code == 422, missing.text
    assert _error_row(missing) == 55

    mismatch = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 56,
                    "name": unique_id("path-mismatch"),
                    "site_id": env.site_a1,
                    "building": "Building B",
                    "room": "Building A/1F/Room Shared",
                }
            ],
        },
    )
    assert mismatch.status_code == 422, mismatch.text
    assert _error_row(mismatch) == 56

    unauthorized = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 57,
                    "name": unique_id("unauthorized-site"),
                    "site_id": env.site_a2,
                    "building": "No Access Building",
                    "floor": "1F",
                    "room": "Room 1",
                }
            ],
        },
    )
    assert unauthorized.status_code == 403, unauthorized.text
    unauthorized_detail = unauthorized.json()["error"]
    assert unauthorized_detail["details"]["row"] == 57
    assert env.site_a2 not in str(unauthorized_detail)

    site_mismatch = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {
                    "excel_row": 571,
                    "name": unique_id("site-label-mismatch"),
                    "site_id": env.site_a1,
                    "datacenter": env.site_a2,
                    "building": "Mismatch Building",
                    "floor": "1F",
                    "room": "Room 1",
                }
            ],
        },
    )
    assert site_mismatch.status_code == 422, site_mismatch.text
    assert _error_row(site_mismatch) == 571
    assert env.site_a1 not in str(site_mismatch.json()["error"])
    assert env.site_a2 not in str(site_mismatch.json()["error"])

    legacy = api_request(
        "POST",
        "/api/racks/import",
        headers=env.headers(env.operator_a1),
        json={
            "dry_run": False,
            "racks": [
                {"excel_row": 58, "name": unique_id("legacy-unlocated"), "site_id": env.site_a1}
            ],
        },
    )
    assert legacy.status_code == 200, legacy.text
    assert legacy.json()["data"][0]["location_path"] == ""
    assert legacy.json()["data"][0]["created_spaces"] == []

    conn = isolated_db["module"].get_db_connection()
    try:
        imported = conn.execute(
            "SELECT location_id FROM racks WHERE name = ?",
            (legacy.json()["data"][0]["name"],),
        ).fetchone()
        assert imported["location_id"] is None
    finally:
        conn.close()
