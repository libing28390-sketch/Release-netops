"""PR-03 real PostgreSQL concurrency, lock-protocol, and placement invariant tests.

Closes DATA-01 (R-02, R-06, R-10):
  - Bidirectional move (Rack A <-> Rack B) without deadlocks + revision bumps
  - Concurrent move vs uninstall of the same placement
  - Concurrent asset rebind vs install race + old-asset projection cleanup
  - Concurrent rack shrink vs high-U install (serialized by rack lock)
  - Concurrent rack delete vs install (serialized by rack lock)
  - Full-depth (depth_class='full' / position='full_depth') front/rear conflict
  - Read-only validate() holds zero write locks (non-blocking under FOR UPDATE)
  - Mount policy normalization & client computed-column write protection
"""

from __future__ import annotations

import pytest

from api import assets
from services import rack_placement_service, rack_service
from backend.tests.rackvision.w1_p0_fixtures import (
    assert_placement_invariants,
    run_concurrent_pg_ops,
    unique_id,
)


def _seed_site_and_types(isolated_db):
    site_id = unique_id("pr03-site")
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_id, site_id.upper(), site_id),
        )
        conn.commit()
        half_type = rack_service.create_device_type(
            conn,
            model=unique_id("pr03-half"),
            vendor="Nexora",
            u_height=2,
            device_role="switch",
            depth_class="half",
        )
        full_type = rack_service.create_device_type(
            conn,
            model=unique_id("pr03-full"),
            vendor="Nexora",
            u_height=2,
            device_role="server",
            depth_class="full",
        )
        return site_id, half_type, full_type
    finally:
        conn.close()


def _create_asset(site_id: str, ip: str) -> dict:
    return assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag=unique_id("pr03-asset"),
            hostname=unique_id("pr03-host"),
            site_id=site_id,
            management_ip=ip,
        )
    )


def test_pr03_r02_concurrent_bidirectional_move_and_move_vs_uninstall(isolated_db):
    """Bidirectional Rack A<->B move and concurrent move vs uninstall preserve all PG invariants."""
    site_id, half_type, _ = _seed_site_and_types(isolated_db)
    asset_a = _create_asset(site_id, "192.0.2.231")
    asset_b = _create_asset(site_id, "192.0.2.232")
    asset_c = _create_asset(site_id, "192.0.2.233")

    conn = isolated_db["module"].get_db_connection()
    try:
        rack_a = rack_service.create_rack(
            conn, name=unique_id("pr03-ra"), site_id=site_id, total_u=42, rack_code=unique_id("P3A")
        )
        rack_b = rack_service.create_rack(
            conn, name=unique_id("pr03-rb"), site_id=site_id, total_u=42, rack_code=unique_id("P3B")
        )
        dev_a = rack_placement_service.install(
            conn, rack_id=rack_a["id"], name="dev-a", device_type_id=half_type["id"],
            start_u=1, position="front", asset_id=asset_a["id"],
        )
        dev_b = rack_placement_service.install(
            conn, rack_id=rack_b["id"], name="dev-b", device_type_id=half_type["id"],
            start_u=1, position="front", asset_id=asset_b["id"],
        )
        dev_c = rack_placement_service.install(
            conn, rack_id=rack_a["id"], name="dev-c", device_type_id=half_type["id"],
            start_u=10, position="front", asset_id=asset_c["id"],
        )
        rev_a_before = rack_service.get_rack(conn, rack_a["id"])["layout_revision"]
        rev_b_before = rack_service.get_rack(conn, rack_b["id"])["layout_revision"]
    finally:
        conn.close()

    # 1. Bidirectional exchange: dev_a -> rack_b U5, dev_b -> rack_a U5 simultaneously.
    outcomes = run_concurrent_pg_ops([
        lambda c: rack_placement_service.move(c, dev_a["id"], rack_id=rack_b["id"], start_u=5),
        lambda c: rack_placement_service.move(c, dev_b["id"], rack_id=rack_a["id"], start_u=5),
    ])
    assert all(ok for ok, _ in outcomes), f"Bidirectional move should succeed without deadlock: {outcomes}"

    conn = isolated_db["module"].get_db_connection()
    try:
        assert rack_service.get_rack(conn, rack_a["id"])["layout_revision"] > rev_a_before
        assert rack_service.get_rack(conn, rack_b["id"])["layout_revision"] > rev_b_before
        assert_placement_invariants(conn)
    finally:
        conn.close()

    # 2. Concurrent move vs uninstall of dev_c.
    race_outcomes = run_concurrent_pg_ops([
        lambda c: rack_placement_service.move(c, dev_c["id"], rack_id=rack_b["id"], start_u=20),
        lambda c: rack_placement_service.uninstall(c, dev_c["id"]),
    ])
    # Uninstall must either win (move sees 404) or run after move (both succeed, dev_c ends uninstalled).
    assert any(ok for ok, _ in race_outcomes), f"At least one op must succeed: {race_outcomes}"
    for ok, err in race_outcomes:
        if not ok:
            assert isinstance(err, rack_placement_service.RackPlacementError), f"Unexpected error: {err!r}"
            assert err.code in {"RACK_DEVICE_NOT_FOUND", "CONCURRENT_MODIFICATION"}

    conn = isolated_db["module"].get_db_connection()
    try:
        assert_placement_invariants(conn)
    finally:
        conn.close()


def test_pr03_r02_concurrent_rebind_and_install_asset_race(isolated_db):
    """Concurrent rebind to asset_2 vs install of asset_2 on another rack never duplicates asset_2 or leaves asset_1 dirty."""
    site_id, half_type, _ = _seed_site_and_types(isolated_db)
    asset_1 = _create_asset(site_id, "192.0.2.234")
    asset_2 = _create_asset(site_id, "192.0.2.235")

    conn = isolated_db["module"].get_db_connection()
    try:
        rack_1 = rack_service.create_rack(
            conn, name=unique_id("pr03-rb1"), site_id=site_id, total_u=42, rack_code=unique_id("P3RB1")
        )
        rack_2 = rack_service.create_rack(
            conn, name=unique_id("pr03-rb2"), site_id=site_id, total_u=42, rack_code=unique_id("P3RB2")
        )
        installed = rack_placement_service.install(
            conn, rack_id=rack_1["id"], name="rebind-race", device_type_id=half_type["id"],
            start_u=3, position="front", asset_id=asset_1["id"],
        )
    finally:
        conn.close()

    outcomes = run_concurrent_pg_ops([
        lambda c: rack_placement_service.move(c, installed["id"], asset_id=asset_2["id"]),
        lambda c: rack_placement_service.install(
            c, rack_id=rack_2["id"], name="competing-install", device_type_id=half_type["id"],
            start_u=3, position="front", asset_id=asset_2["id"],
        ),
    ])
    successes = [ok for ok, _ in outcomes if ok]
    assert len(successes) == 1, f"Exactly one winner must claim asset_2, got: {outcomes}"

    conn = isolated_db["module"].get_db_connection()
    try:
        assert_placement_invariants(conn)
    finally:
        conn.close()


def test_pr03_r06_concurrent_rack_shrink_and_delete_vs_install(isolated_db):
    """Rack shrink and rack delete serialize against concurrent installs via rack row lock."""
    site_id, half_type, _ = _seed_site_and_types(isolated_db)
    conn = isolated_db["module"].get_db_connection()
    try:
        rack_shrink = rack_service.create_rack(
            conn, name=unique_id("pr03-sh"), site_id=site_id, total_u=42, rack_code=unique_id("P3SH")
        )
        rack_del = rack_service.create_rack(
            conn, name=unique_id("pr03-del"), site_id=site_id, total_u=42, rack_code=unique_id("P3DL")
        )
    finally:
        conn.close()

    # 1. Shrink rack to 10U concurrently with install at U30-U31.
    shrink_outcomes = run_concurrent_pg_ops([
        lambda c: rack_service.update_rack(c, rack_shrink["id"], total_u=10),
        lambda c: rack_placement_service.install(
            c, rack_id=rack_shrink["id"], name="high-u-dev", device_type_id=half_type["id"],
            start_u=30, position="front",
        ),
    ])
    assert sum(1 for ok, _ in shrink_outcomes if ok) == 1, f"Shrink vs high-U install must have 1 winner: {shrink_outcomes}"

    conn = isolated_db["module"].get_db_connection()
    try:
        current_rack = rack_service.get_rack(conn, rack_shrink["id"])
        devs = rack_service.list_rack_devices(conn, rack_shrink["id"])
        for d in devs:
            assert int(d["start_u"]) + int(d["height_u"]) - 1 <= int(current_rack["total_u"])
        assert_placement_invariants(conn)
    finally:
        conn.close()

    # 2. Delete rack concurrently with install into that rack.
    del_outcomes = run_concurrent_pg_ops([
        lambda c: rack_service.delete_rack(c, rack_del["id"]),
        lambda c: rack_placement_service.install(
            c, rack_id=rack_del["id"], name="del-race-dev", device_type_id=half_type["id"],
            start_u=5, position="front",
        ),
    ])
    assert sum(1 for ok, _ in del_outcomes if ok) == 1, f"Delete vs install must have 1 winner: {del_outcomes}"

    conn = isolated_db["module"].get_db_connection()
    try:
        orphan_devs = conn.execute(
            """SELECT rd.id FROM rack_devices rd
               LEFT JOIN racks r ON r.id = rd.rack_id
               WHERE r.id IS NULL"""
        ).fetchall()
        assert not orphan_devs, f"Found orphaned rack_devices after delete/install race: {orphan_devs}"
        assert_placement_invariants(conn)
    finally:
        conn.close()


def test_pr03_r06_readonly_validate_does_not_block_on_locked_asset(isolated_db):
    """R-06: Read-only validate() must not acquire write/advisory locks on physical_assets."""
    site_id, half_type, _ = _seed_site_and_types(isolated_db)
    asset = _create_asset(site_id, "192.0.2.236")
    conn_holder = isolated_db["module"].get_db_connection()
    conn_reader = isolated_db["module"].get_db_connection()
    try:
        rack = rack_service.create_rack(
            conn_holder, name=unique_id("pr03-ro"), site_id=site_id, total_u=42, rack_code=unique_id("P3RO")
        )
        # Hold BOTH advisory lock and row FOR UPDATE lock on asset in conn_holder.
        rack_placement_service._lock_asset_identity(conn_holder, asset["id"])

        # Reader with tight lock_timeout must complete validate() without blocking!
        conn_reader.execute("SET LOCAL lock_timeout = '500ms'")
        result = rack_placement_service.validate(
            conn_reader,
            rack_id=rack["id"],
            device_type_id=half_type["id"],
            start_u=1,
            position="front",
            asset_id=asset["id"],
            require_asset_record=True,
        )
        assert result["valid"] is True, result
    finally:
        conn_holder.rollback()
        conn_holder.close()
        conn_reader.rollback()
        conn_reader.close()


def test_pr03_r10_full_depth_conflict_mount_policy_and_computed_columns(isolated_db):
    """R-10 & DATA-01: Full-depth blocks front/rear, mount_policy normalizes, computed columns are read-only."""
    site_id, half_type, full_type = _seed_site_and_types(isolated_db)
    conn = isolated_db["module"].get_db_connection()
    try:
        rack = rack_service.create_rack(
            conn, name=unique_id("pr03-fd"), site_id=site_id, total_u=42, rack_code=unique_id("P3FD")
        )
        # Install a full-depth device_type on front U10-U11.
        rack_placement_service.install(
            conn, rack_id=rack["id"], name="full-srv", device_type_id=full_type["id"],
            start_u=10, position="front",
        )
        # Rear half-depth install at U10-U11 must conflict because existing device_type has depth_class='full'!
        rear_check = rack_placement_service.validate(
            conn, rack_id=rack["id"], device_type_id=half_type["id"],
            start_u=10, position="rear",
        )
        assert rear_check["valid"] is False, "Full-depth device must block rear U slots"

        # Mount policy normalization: allow_front_rear_mount=False -> mount_policy='front_only'.
        updated_1 = rack_service.update_rack(conn, rack["id"], allow_front_rear_mount=False, used_u=99, available_u=0)
        assert updated_1["mount_policy"] == "front_only"
        assert int(updated_1["allow_front_rear_mount"]) == 0
        # Client-supplied computed columns must not overwrite DB values.
        assert int(updated_1["used_u"]) != 99

        # mount_policy='front_rear' -> allow_front_rear_mount=1.
        updated_2 = rack_service.update_rack(conn, rack["id"], mount_policy="front_rear")
        assert updated_2["mount_policy"] == "front_rear"
        assert int(updated_2["allow_front_rear_mount"]) == 1
    finally:
        conn.close()


def test_pr03_r07_update_device_type_bumps_affected_rack_layout_revision(isolated_db):
    """R-07: Updating layout-impacting device type fields bumps layout_revision only on affected racks."""
    site_id, half_type, full_type = _seed_site_and_types(isolated_db)
    conn = isolated_db["module"].get_db_connection()
    try:
        rack_a = rack_service.create_rack(
            conn, name=unique_id("pr03-r07-a"), site_id=site_id, total_u=42, rack_code=unique_id("R07A")
        )
        rack_b = rack_service.create_rack(
            conn, name=unique_id("pr03-r07-b"), site_id=site_id, total_u=42, rack_code=unique_id("R07B")
        )
        rack_placement_service.install(
            conn,
            rack_id=rack_a["id"],
            name="r07-target",
            device_type_id=half_type["id"],
            start_u=4,
            position="front",
        )
        rack_placement_service.install(
            conn,
            rack_id=rack_b["id"],
            name="r07-untouched",
            device_type_id=full_type["id"],
            start_u=4,
            position="front",
        )
        rev_a_before = int(rack_service.get_rack(conn, rack_a["id"])["layout_revision"])
        rev_b_before = int(rack_service.get_rack(conn, rack_b["id"])["layout_revision"])

        rack_service.update_device_type(conn, half_type["id"], power_watts=350)

        rev_a_after = int(rack_service.get_rack(conn, rack_a["id"])["layout_revision"])
        rev_b_after = int(rack_service.get_rack(conn, rack_b["id"])["layout_revision"])
        assert rev_a_after == rev_a_before + 1
        assert rev_b_after == rev_b_before
    finally:
        conn.close()
