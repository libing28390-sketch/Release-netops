"""W6 (PR-12/13/14) real PostgreSQL tests for fiber resources, topology, and optical path tracing."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from api import fiber as fiber_api
from main import app
from services import fiber_service, odf_service
from backend.tests.rackvision.w1_p0_fixtures import (
    api_request,
    seed_two_tenant_topology,
    unique_id,
)


@pytest.fixture(scope="module", autouse=True)
def _mount_fiber_router_for_tests():
    """Mount fiber.router onto main.app under /api if not already mounted."""
    existing_paths = {getattr(route, "path", "") for route in app.routes}
    if "/api/fiber/cables" not in existing_paths:
        app.include_router(fiber_api.router, prefix="/api")


def _seed_site(isolated_db, *, tenant_id: str = "tenant-default", suffix: str = "w6") -> str:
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


def _snapshot_fiber_tables(conn) -> dict[str, list[tuple]]:
    tables = (
        "fiber_enclosures",
        "fiber_cables",
        "fiber_cores",
        "fiber_endpoints",
        "fiber_connections",
        "fiber_route_segments",
        "fiber_circuits",
        "fiber_measurements",
        "fiber_graph_meta",
    )
    return {
        table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()]
        for table in tables
    }


def _build_full_path_fixture(conn, site_id: str) -> dict:
    """Create: dev1_if -> patch -> ODF1(F/R) -> trunk core 12 -> enc(F/R) -> branch core 3 -> ODF2(R/F) -> patch -> dev2_if."""
    trunk = fiber_service.create_cable(
        conn,
        site_id=site_id,
        name="Trunk Cable 24F",
        cable_code=unique_id("TRK"),
        fiber_mode="OS2_SM",
        core_count=24,
        length_m=320.5,
    )
    branch = fiber_service.create_cable(
        conn,
        site_id=site_id,
        name="Branch Cable 12F",
        cable_code=unique_id("BRN"),
        fiber_mode="OS2",
        core_count=12,
        length_m=45.0,
    )
    enclosure = fiber_service.create_enclosure(
        conn,
        site_id=site_id,
        name="Splice Enclosure 01",
        enclosure_code=unique_id("ENC"),
        enclosure_type="splice_box",
    )

    trunk_cores = fiber_service.list_cable_cores(conn, trunk["id"])
    branch_cores = fiber_service.list_cable_cores(conn, branch["id"])
    trunk_core_12 = trunk_cores[11]  # core_no = 12
    branch_core_3 = branch_cores[2]  # core_no = 3
    assert trunk_core_12["core_no"] == 12
    assert branch_core_3["core_no"] == 3

    ep_dev1 = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="interface_channel",
        label="leaf-01:Eth1/1",
        device_id=unique_id("dev1"),
        interface_id=unique_id("if1"),
    )
    ep_odf1_f = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="odf_port",
        label="ODF1-P01-F",
        odf_frame_id=unique_id("odf1"),
        odf_port_no=1,
        port_face="front",
    )
    ep_odf1_r = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="odf_port",
        label="ODF1-P01-R",
        odf_frame_id=ep_odf1_f["odf_frame_id"],
        odf_port_no=1,
        port_face="rear",
    )
    ep_t12_a = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="core_end",
        label="TRK-C12-A",
        core_id=trunk_core_12["id"],
        end_side="A",
    )
    ep_t12_z = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="core_end",
        label="TRK-C12-Z",
        core_id=trunk_core_12["id"],
        end_side="Z",
    )
    ep_enc_f = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="enclosure_port",
        label="ENC01-P01-F",
        enclosure_id=enclosure["id"],
        enclosure_port_no=1,
        port_face="front",
    )
    ep_enc_r = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="enclosure_port",
        label="ENC01-P01-R",
        enclosure_id=enclosure["id"],
        enclosure_port_no=1,
        port_face="rear",
    )
    ep_b03_a = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="core_end",
        label="BRN-C03-A",
        core_id=branch_core_3["id"],
        end_side="A",
    )
    ep_b03_z = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="core_end",
        label="BRN-C03-Z",
        core_id=branch_core_3["id"],
        end_side="Z",
    )
    ep_odf2_r = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="odf_port",
        label="ODF2-P05-R",
        odf_frame_id=unique_id("odf2"),
        odf_port_no=5,
        port_face="rear",
    )
    ep_odf2_f = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="odf_port",
        label="ODF2-P05-F",
        odf_frame_id=ep_odf2_r["odf_frame_id"],
        odf_port_no=5,
        port_face="front",
    )
    ep_dev2 = fiber_service.create_endpoint(
        conn,
        site_id=site_id,
        endpoint_kind="interface_channel",
        label="spine-01:Eth1/49",
        device_id=unique_id("dev2"),
        interface_id=unique_id("if2"),
    )

    conns = [
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_dev1["id"], dst_endpoint_id=ep_odf1_f["id"],
            connection_type="patch", attenuation_db=0.3,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_odf1_f["id"], dst_endpoint_id=ep_odf1_r["id"],
            connection_type="pass_through", attenuation_db=0.2,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_odf1_r["id"], dst_endpoint_id=ep_t12_a["id"],
            connection_type="splice", attenuation_db=0.1,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_t12_z["id"], dst_endpoint_id=ep_enc_f["id"],
            connection_type="splice", attenuation_db=0.1,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_enc_f["id"], dst_endpoint_id=ep_enc_r["id"],
            connection_type="pass_through", attenuation_db=0.15,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_enc_r["id"], dst_endpoint_id=ep_b03_a["id"],
            connection_type="splice", attenuation_db=0.1,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_b03_z["id"], dst_endpoint_id=ep_odf2_r["id"],
            connection_type="splice", attenuation_db=0.1,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_odf2_r["id"], dst_endpoint_id=ep_odf2_f["id"],
            connection_type="pass_through", attenuation_db=0.2,
        ),
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_odf2_f["id"], dst_endpoint_id=ep_dev2["id"],
            connection_type="patch", attenuation_db=0.3,
        ),
    ]
    fiber_service.record_measurement(
        conn,
        target_type="core",
        target_id=trunk_core_12["id"],
        loss_db=1.85,
        site_id=site_id,
    )

    return {
        "trunk": trunk,
        "branch": branch,
        "enclosure": enclosure,
        "trunk_core_12": trunk_core_12,
        "branch_core_3": branch_core_3,
        "ep_dev1": ep_dev1,
        "ep_odf1_f": ep_odf1_f,
        "ep_odf1_r": ep_odf1_r,
        "ep_t12_a": ep_t12_a,
        "ep_t12_z": ep_t12_z,
        "ep_enc_f": ep_enc_f,
        "ep_enc_r": ep_enc_r,
        "ep_b03_a": ep_b03_a,
        "ep_b03_z": ep_b03_z,
        "ep_odf2_r": ep_odf2_r,
        "ep_odf2_f": ep_odf2_f,
        "ep_dev2": ep_dev2,
        "connections": conns,
    }


def test_w6_m0353_schema_mode_normalization_cores_and_graph_revision(isolated_db):
    """Verify m0353 tables, mode normalization, 1..N cores, uniqueness, and graph_revision bumps."""
    site_id = _seed_site(isolated_db, suffix="m0353")
    conn = isolated_db["module"].get_db_connection()
    try:
        expected_tables = (
            "fiber_enclosures",
            "fiber_cables",
            "fiber_cores",
            "fiber_endpoints",
            "fiber_connections",
            "fiber_route_segments",
            "fiber_circuits",
            "fiber_measurements",
            "fiber_graph_meta",
        )
        for table in expected_tables:
            assert conn.execute("SELECT to_regclass(?)", (table,)).fetchone()[0] == table

        mig = conn.execute("SELECT name FROM schema_migrations WHERE version = 353").fetchone()
        assert mig is not None and mig["name"] == "fiber_resources_and_tracing"

        rev0 = fiber_service.get_graph_revision(conn)
        cable_os2 = fiber_service.create_cable(
            conn, site_id=site_id, name="Trunk SM", cable_code="CAB-01", fiber_mode="OS2_SM", core_count=14
        )
        assert cable_os2["fiber_mode"] == "OS2"
        rev1 = fiber_service.get_graph_revision(conn)
        assert rev1 > rev0

        cores = fiber_service.list_cable_cores(conn, cable_os2["id"])
        assert [c["core_no"] for c in cores] == list(range(1, 15))
        assert cores[0]["tube_color"] == "Blue" and cores[0]["core_color"] == "Blue"
        assert cores[12]["tube_color"] == "Orange" and cores[12]["core_color"] == "Blue"

        cable_om3 = fiber_service.create_cable(
            conn, site_id=site_id, name="Patch MM", cable_code="CAB-02", fiber_mode="OM3_MM", core_count=2
        )
        assert cable_om3["fiber_mode"] == "OM3"
        cable_other = fiber_service.create_cable(
            conn, site_id=site_id, name="Legacy MMF", cable_code="CAB-03", fiber_mode="MMF", core_count=2
        )
        assert cable_other["fiber_mode"] == "OTHER"

        with pytest.raises(fiber_service.FiberError) as dup_err:
            fiber_service.create_cable(
                conn, site_id=site_id, name="Duplicate", cable_code="CAB-01", fiber_mode="OS2", core_count=4
            )
        assert dup_err.value.status_code == 409
        assert dup_err.value.code == "CABLE_CODE_CONFLICT"
    finally:
        conn.close()


def test_w6_full_optical_trace_and_exact_inverse_reverse_trace(isolated_db):
    """Trace device1 -> ODF1 -> trunk C12 -> enclosure -> branch C03 -> ODF2 -> device2 and reverse."""
    site_id = _seed_site(isolated_db, suffix="trace")
    conn = isolated_db["module"].get_db_connection()
    try:
        fx = _build_full_path_fixture(conn, site_id)
        fwd = fiber_service.trace_optical_path(
            conn,
            interface_id=fx["ep_dev1"]["interface_id"],
            channel="single",
            direction="forward",
        )
        assert fwd["status"] == "complete"
        assert fwd["break_point"] is None
        assert len(fwd["nodes"]) == 12
        assert len(fwd["edges"]) == 11
        assert fwd["nodes"][0]["id"] == fx["ep_dev1"]["id"]
        assert fwd["nodes"][-1]["id"] == fx["ep_dev2"]["id"]
        assert [e["edge_type"] for e in fwd["edges"]] == [
            "patch",
            "pass_through",
            "splice",
            "core",
            "splice",
            "pass_through",
            "splice",
            "core",
            "splice",
            "pass_through",
            "patch",
        ]
        assert all(e["direction"] == "forward" for e in fwd["edges"])
        assert fwd["edges"][3]["core_no"] == 12
        assert fwd["edges"][3]["core_direction"] == "A_to_Z"
        assert fwd["edges"][7]["core_no"] == 3
        assert fwd["edges"][7]["core_direction"] == "A_to_Z"
        assert fwd["evidence"]["measured_loss_db"] == pytest.approx(1.85)
        assert fwd["evidence"]["total_attenuation_db"] == pytest.approx(1.55)

        rev = fiber_service.trace_optical_path(
            conn,
            start_endpoint_id=fx["ep_dev2"]["id"],
            direction="reverse",
        )
        assert rev["status"] == "complete"
        assert rev["break_point"] is None
        assert [n["id"] for n in rev["nodes"]] == list(reversed([n["id"] for n in fwd["nodes"]]))
        assert [e["edge_id"] for e in rev["edges"]] == list(reversed([e["edge_id"] for e in fwd["edges"]]))
        assert all(e["direction"] == "reverse" for e in rev["edges"])
        for fwd_e, rev_e in zip(reversed(fwd["edges"]), rev["edges"]):
            assert rev_e["from_endpoint_id"] == fwd_e["to_endpoint_id"]
            assert rev_e["to_endpoint_id"] == fwd_e["from_endpoint_id"]
        assert rev["edges"][3]["core_direction"] == "Z_to_A"
        assert rev["edges"][7]["core_direction"] == "Z_to_A"
    finally:
        conn.close()


def test_w6_endpoint_occupancy_conflict_atomic_and_safe_delete_in_use(isolated_db):
    """Verify 409 ENDPOINT_OCCUPIED (including concurrent PG race) and 409 FIBER_RESOURCE_IN_USE."""
    site_id = _seed_site(isolated_db, suffix="conflict")
    conn = isolated_db["module"].get_db_connection()
    try:
        cab = fiber_service.create_cable(conn, site_id=site_id, name="C1", cable_code="C1", core_count=4)
        cores = fiber_service.list_cable_cores(conn, cab["id"])
        ep_if1 = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="interface_channel",
            device_id="d1", interface_id="if-a",
        )
        ep_if2 = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="interface_channel",
            device_id="d2", interface_id="if-b",
        )
        ep_odf = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="odf_port",
            odf_frame_id="odf-1", odf_port_no=1, port_face="front",
        )
        ep_core_a = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="core_end",
            core_id=cores[0]["id"], end_side="A",
        )
        ep_core_z = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="core_end",
            core_id=cores[0]["id"], end_side="Z",
        )
        ep_odf_r = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="odf_port",
            odf_frame_id="odf-1", odf_port_no=1, port_face="rear",
        )

        c_patch = fiber_service.create_connection(
            conn, src_endpoint_id=ep_if1["id"], dst_endpoint_id=ep_odf["id"], connection_type="patch"
        )
        # Sequential occupancy conflict -> 409 ENDPOINT_OCCUPIED
        with pytest.raises(fiber_service.FiberError) as occ_err:
            fiber_service.create_connection(
                conn, src_endpoint_id=ep_if2["id"], dst_endpoint_id=ep_odf["id"], connection_type="patch"
            )
        assert occ_err.value.status_code == 409
        assert occ_err.value.code == "ENDPOINT_OCCUPIED"

        # Pass-through on same ODF front -> rear is allowed while second patch is blocked
        c_pt = fiber_service.create_connection(
            conn, src_endpoint_id=ep_odf["id"], dst_endpoint_id=ep_odf_r["id"], connection_type="pass_through"
        )
        c_splice = fiber_service.create_connection(
            conn, src_endpoint_id=ep_odf_r["id"], dst_endpoint_id=ep_core_a["id"], connection_type="splice"
        )
        assert fiber_service.get_core(conn, cores[0]["id"])["status"] == "in_use"

        # Delete while connected -> 409 FIBER_RESOURCE_IN_USE
        with pytest.raises(fiber_service.FiberError) as del_cab_err:
            fiber_service.delete_cable(conn, cab["id"])
        assert del_cab_err.value.status_code == 409
        assert del_cab_err.value.code == "FIBER_RESOURCE_IN_USE"

        with pytest.raises(fiber_service.FiberError) as del_ep_err:
            fiber_service.delete_endpoint(conn, ep_odf["id"])
        assert del_ep_err.value.status_code == 409
        assert del_ep_err.value.code == "FIBER_RESOURCE_IN_USE"

        # Circuit reference also blocks delete
        circ = fiber_service.create_circuit(
            conn,
            site_id=site_id,
            name="Cir-1",
            circuit_code="CIR-1",
            cable_ids=[cab["id"]],
            core_ids=[cores[0]["id"]],
        )
        fiber_service.delete_connection(conn, c_splice["id"])
        fiber_service.delete_connection(conn, c_pt["id"])
        fiber_service.delete_connection(conn, c_patch["id"])
        assert fiber_service.get_core(conn, cores[0]["id"])["status"] == "free"

        with pytest.raises(fiber_service.FiberError) as del_cab_circ_err:
            fiber_service.delete_cable(conn, cab["id"])
        assert del_cab_circ_err.value.status_code == 409
        assert del_cab_circ_err.value.code == "FIBER_RESOURCE_IN_USE"

        fiber_service.delete_circuit(conn, circ["id"])
        fiber_service.delete_cable(conn, cab["id"])

        # Concurrent PG occupancy race on ep_if2 <-> new endpoints
        ep_target_1 = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="odf_port",
            odf_frame_id="odf-race", odf_port_no=2, port_face="front",
        )
        ep_target_2 = fiber_service.create_endpoint(
            conn, site_id=site_id, endpoint_kind="odf_port",
            odf_frame_id="odf-race", odf_port_no=3, port_face="front",
        )
        conn.commit()
    finally:
        conn.close()

    barrier = threading.Barrier(2)

    def _race(dst_ep_id: str) -> str:
        c = isolated_db["module"].get_db_connection()
        try:
            barrier.wait(timeout=5)
            fiber_service.create_connection(
                c, src_endpoint_id=ep_if2["id"], dst_endpoint_id=dst_ep_id, connection_type="patch"
            )
            return "created"
        except fiber_service.FiberError as exc:
            return exc.code
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_race, [ep_target_1["id"], ep_target_2["id"]]))
    assert sorted(outcomes) == ["ENDPOINT_OCCUPIED", "created"]


def test_w6_incomplete_loop_ambiguous_and_cross_site_truncation_security(
    isolated_db, make_user, monkeypatch
):
    """Verify incomplete missing termination, loop_detected, ambiguous, and non-leaking cross-site truncation."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)
    conn = isolated_db["module"].get_db_connection()
    try:
        # 1. Genuinely incomplete path in site_a1 (terminates at core_end Z)
        cab_local = fiber_service.create_cable(
            conn, site_id=env.site_a1, name="Local Unterminated", cable_code="LOC-1", core_count=2
        )
        c_loc = fiber_service.list_cable_cores(conn, cab_local["id"])[0]
        ep_loc_if = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="interface_channel",
            device_id="dev-loc", interface_id="if-loc",
        )
        ep_loc_a = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="core_end", core_id=c_loc["id"], end_side="A"
        )
        ep_loc_z = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="core_end", core_id=c_loc["id"], end_side="Z"
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_loc_if["id"], dst_endpoint_id=ep_loc_a["id"], connection_type="patch"
        )

        # 2. Cross-site path: site_a1 -> site_a2 (operator_a1 is ONLY allowed site_a1!)
        cab_x = fiber_service.create_cable(
            conn, site_id=env.site_a1, name="Inter-Site Trunk", cable_code="XSITE-1", core_count=4
        )
        c_x = fiber_service.list_cable_cores(conn, cab_x["id"])[0]
        ep_x_if = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="interface_channel",
            device_id="dev-a1", interface_id="if-a1-x",
        )
        ep_x_a = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="core_end", core_id=c_x["id"], end_side="A"
        )
        # Z-end is physically located in unauthorized site_a2 and patched to site_a2 peer
        ep_x_z = fiber_service.create_endpoint(
            conn, site_id=env.site_a2, endpoint_kind="core_end", core_id=c_x["id"], end_side="Z"
        )
        ep_x_peer = fiber_service.create_endpoint(
            conn, site_id=env.site_a2, endpoint_kind="interface_channel",
            device_id="dev-a2-secret", interface_id="if-a2-secret",
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_x_if["id"], dst_endpoint_id=ep_x_a["id"], connection_type="patch"
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_x_z["id"], dst_endpoint_id=ep_x_peer["id"],
            connection_type="patch", site_id=env.site_a2,
        )

        # 3. Loop topology (ODF1-F <-> ODF1-R <-> ODF2-R <-> ODF2-F <-> ODF1-F)
        ep_l1 = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="odf_port", odf_frame_id="odf-loop", odf_port_no=1, port_face="front"
        )
        ep_l2 = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="odf_port", odf_frame_id="odf-loop", odf_port_no=1, port_face="rear"
        )
        ep_l3 = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="odf_port", odf_frame_id="odf-loop", odf_port_no=2, port_face="front"
        )
        ep_l4 = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="odf_port", odf_frame_id="odf-loop", odf_port_no=2, port_face="rear"
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_l1["id"], dst_endpoint_id=ep_l2["id"], connection_type="pass_through"
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_l2["id"], dst_endpoint_id=ep_l4["id"], connection_type="patch"
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_l4["id"], dst_endpoint_id=ep_l3["id"], connection_type="pass_through"
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_l3["id"], dst_endpoint_id=ep_l1["id"], connection_type="patch"
        )

        # 4. Ambiguous breakout topology
        ep_brk_src = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="interface_channel",
            device_id="dev-brk", interface_id="if-brk-mpo",
        )
        ep_brk_1 = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="interface_channel",
            device_id="dev-b1", interface_id="if-brk-1",
        )
        ep_brk_2 = fiber_service.create_endpoint(
            conn, site_id=env.site_a1, endpoint_kind="interface_channel",
            device_id="dev-b2", interface_id="if-brk-2",
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_brk_src["id"], dst_endpoint_id=ep_brk_1["id"],
            connection_type="breakout", is_exclusive=0,
        )
        fiber_service.create_connection(
            conn, src_endpoint_id=ep_brk_src["id"], dst_endpoint_id=ep_brk_2["id"],
            connection_type="breakout", is_exclusive=0,
        )
        conn.commit()
    finally:
        conn.close()

    # Check genuine incomplete trace via HTTP
    resp_inc = api_request(
        "GET",
        f"/api/fiber/trace?start_endpoint_id={ep_loc_if['id']}",
        headers=env.headers(env.operator_a1),
    )
    assert resp_inc.status_code == 200, resp_inc.text
    inc_data = resp_inc.json()["data"]
    assert inc_data["status"] == "incomplete"
    assert inc_data["break_point"]["endpoint_id"] == ep_loc_z["id"]
    assert inc_data["break_point"]["reason"] == "missing_termination"

    # Check cross-site truncation as operator_a1 (ONLY allowed site_a1)
    resp_trunc = api_request(
        "GET",
        f"/api/fiber/trace?start_endpoint_id={ep_x_if['id']}",
        headers=env.headers(env.operator_a1),
    )
    assert resp_trunc.status_code == 200, resp_trunc.text
    trunc_data = resp_trunc.json()["data"]
    assert trunc_data["status"] == "incomplete"
    assert trunc_data["break_point"]["endpoint_id"] == ep_x_a["id"]
    assert trunc_data["break_point"]["reason"] == "missing_termination"
    assert set(trunc_data["break_point"].keys()) == set(inc_data["break_point"].keys())
    assert set(trunc_data.keys()) == set(inc_data.keys())
    serialized = json.dumps(trunc_data)
    assert env.site_a2 not in serialized
    assert ep_x_z["id"] not in serialized
    assert ep_x_peer["id"] not in serialized
    assert "dev-a2-secret" not in serialized
    assert "hidden_branch_count" not in serialized
    assert "scope" not in serialized.lower()

    # Meanwhile admin_a (authorized for both site_a1 and site_a2) sees the full cross-site path
    resp_admin = api_request(
        "GET",
        f"/api/fiber/trace?start_endpoint_id={ep_x_if['id']}",
        headers=env.headers(env.admin_a),
    )
    assert resp_admin.status_code == 200
    assert resp_admin.json()["data"]["status"] == "complete"
    assert resp_admin.json()["data"]["nodes"][-1]["id"] == ep_x_peer["id"]

    # Check loop_detected & ambiguous
    resp_loop = api_request(
        "GET",
        f"/api/fiber/trace?start_endpoint_id={ep_l1['id']}",
        headers=env.headers(env.operator_a1),
    )
    assert resp_loop.status_code == 200
    assert resp_loop.json()["data"]["status"] == "loop_detected"

    resp_amb = api_request(
        "GET",
        f"/api/fiber/trace?start_endpoint_id={ep_brk_src['id']}",
        headers=env.headers(env.operator_a1),
    )
    assert resp_amb.status_code == 200
    assert resp_amb.json()["data"]["status"] == "ambiguous"
    assert len(resp_amb.json()["data"]["paths"]) == 2


def test_w6_negative_auth_zero_mutation_circuit_impact_lldp_and_legacy_odf(
    isolated_db, make_user, monkeypatch
):
    """Verify 403 zero-mutation, circuit impact isolation, non-mutating LLDP mismatch, and legacy odf_service."""
    env = seed_two_tenant_topology(isolated_db, make_user, monkeypatch)

    # Seed site_a1 fiber cable + circuit via API as operator_a1
    r_cab = api_request(
        "POST",
        "/api/fiber/cables",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "name": "Duct Cable A1",
            "cable_code": "DC-A1",
            "fiber_mode": "OS2_SM",
            "core_count": 4,
            "route_segments": [{"seq_no": 1, "segment_kind": "duct", "shared_duct_code": "DUCT-MAIN-1"}],
        },
    )
    assert r_cab.status_code == 201, r_cab.text
    cab_a1 = r_cab.json()["data"]

    r_cores = api_request(
        "GET",
        f"/api/fiber/cables/{cab_a1['id']}/cores",
        headers=env.headers(env.viewer_a1),
    )
    assert r_cores.status_code == 200
    assert len(r_cores.json()["data"]) == 4

    r_ep = api_request(
        "POST",
        "/api/fiber/endpoints",
        headers=env.headers(env.operator_a1),
        json={
            "site_id": env.site_a1,
            "endpoint_kind": "interface_channel",
            "device_id": "dev-a1",
            "interface_id": "if-a1-1",
        },
    )
    assert r_ep.status_code == 201, r_ep.text
    ep_a1 = r_ep.json()["data"]

    # Create primary + backup circuit sharing DUCT-MAIN-1 (and a secret site_b1 circuit)
    conn = isolated_db["module"].get_db_connection()
    try:
        cir_primary = fiber_service.create_circuit(
            conn,
            site_id=env.site_a1,
            name="Primary Wan",
            circuit_code="CIR-P1",
            role="primary",
            endpoint_a_id=ep_a1["id"],
            cable_ids=[cab_a1["id"]],
        )
        cab_a1_bkp = fiber_service.create_cable(
            conn,
            site_id=env.site_a1,
            name="Backup Cable A1",
            cable_code="DC-A1-BKP",
            core_count=4,
            route_segments=[{"seq_no": 1, "segment_kind": "duct", "shared_duct_code": "DUCT-MAIN-1"}],
        )
        fiber_service.create_circuit(
            conn,
            site_id=env.site_a1,
            name="Backup Wan",
            circuit_code="CIR-B1",
            role="backup",
            cable_ids=[cab_a1_bkp["id"]],
        )
        cab_b1 = fiber_service.create_cable(
            conn,
            site_id=env.site_b1,
            name="Tenant B Cable",
            cable_code="DC-B1",
            core_count=4,
            route_segments=[{"seq_no": 1, "segment_kind": "duct", "shared_duct_code": "DUCT-MAIN-1"}],
        )
        fiber_service.create_circuit(
            conn,
            site_id=env.site_b1,
            name="Tenant B Secret Circuit",
            circuit_code="CIR-SECRET-B",
            role="standalone",
            cable_ids=[cab_b1["id"]],
        )

        # Snapshot before negative auth attempts
        before = _snapshot_fiber_tables(conn)
    finally:
        conn.close()

    # 403 negative auth checks
    assert api_request(
        "POST", "/api/fiber/cables", headers=env.headers(env.viewer_a1),
        json={"site_id": env.site_a1, "name": "Denied", "core_count": 4},
    ).status_code == 403
    assert api_request(
        "POST", "/api/fiber/cables", headers=env.headers(env.no_rack_operator_a),
        json={"site_id": env.site_a1, "name": "Denied", "core_count": 4},
    ).status_code == 403
    assert api_request(
        "POST", "/api/fiber/cables", headers=env.headers(env.operator_b1),
        json={"site_id": env.site_a1, "name": "CrossTenant", "core_count": 4},
    ).status_code == 403
    assert api_request(
        "POST", "/api/fiber/endpoints", headers=env.headers(env.operator_b1),
        json={"site_id": env.site_a1, "endpoint_kind": "odf_port", "odf_frame_id": "x", "odf_port_no": 1},
    ).status_code == 403
    assert api_request(
        "POST", "/api/fiber/connections", headers=env.headers(env.operator_b1),
        json={"src_endpoint_id": ep_a1["id"], "dst_endpoint_id": ep_a1["id"]},
    ).status_code == 403
    assert api_request(
        "DELETE", f"/api/fiber/cables/{cab_a1['id']}", headers=env.headers(env.operator_b1),
    ).status_code == 403
    assert api_request(
        "GET", f"/api/fiber/cables/{cab_a1['id']}/cores", headers=env.headers(env.operator_b1),
    ).status_code == 403
    assert api_request(
        "GET", f"/api/fiber/trace?start_endpoint_id={ep_a1['id']}", headers=env.headers(env.operator_b1),
    ).status_code == 403
    assert api_request(
        "GET", f"/api/fiber/circuits/{cir_primary['id']}/impact", headers=env.headers(env.operator_b1),
    ).status_code == 403

    # Verify circuit impact for operator_a1 hides Tenant B's circuit even on same shared_duct_code
    r_imp = api_request(
        "GET",
        f"/api/fiber/circuits/{cir_primary['id']}/impact",
        headers=env.headers(env.operator_a1),
    )
    assert r_imp.status_code == 200, r_imp.text
    imp_data = r_imp.json()["data"]
    assert "DUCT-MAIN-1" in imp_data["shared_duct_codes"]
    assert len(imp_data["spof_risks"]) == 1
    assert "CIR-SECRET-B" not in json.dumps(imp_data)

    # Non-mutating LLDP mismatch check
    conn = isolated_db["module"].get_db_connection()
    try:
        dev_a1_id = "dev-a1"
        dev_peer_id = unique_id("dev-peer")
        if_a1_id = "if-a1-1"
        if_peer_id = unique_id("if-peer")
        conn.execute(
            "INSERT INTO devices (id, hostname, ip_address, site_id, tenant_id) VALUES (?, ?, ?, ?, ?)",
            (dev_a1_id, "sw-a1", "10.0.1.1", env.site_a1, env.tenant_a),
        )
        conn.execute(
            "INSERT INTO devices (id, hostname, ip_address, site_id, tenant_id) VALUES (?, ?, ?, ?, ?)",
            (dev_peer_id, "sw-peer", "10.0.1.2", env.site_a1, env.tenant_a),
        )
        conn.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, oper_status) VALUES (?, ?, ?, 'up')",
            (if_a1_id, dev_a1_id, "Eth1/1"),
        )
        conn.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, oper_status) VALUES (?, ?, ?, 'up')",
            (if_peer_id, dev_peer_id, "Eth1/1"),
        )
        conn.execute(
            """INSERT INTO topology_links (
                   id, link_key, source_device_id, source_interface_id, source_site_id,
                   target_device_id, target_interface_id, target_site_id, status
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'up')""",
            (
                unique_id("tl"),
                unique_id("lk"),
                dev_a1_id,
                if_a1_id,
                env.site_a1,
                dev_peer_id,
                if_peer_id,
                env.site_a1,
            ),
        )
        conn.commit()
        mismatch = fiber_service.summarize_lldp_fiber_mismatches(
            conn, start_endpoint_id=ep_a1["id"], allowed_site_ids=(env.site_a1,), tenant_id=env.tenant_a
        )
        assert mismatch["auto_mutated"] is False
        assert mismatch["mismatch_count"] == 1
        assert mismatch["mismatches"][0]["classification"] == "physical_incomplete_with_lldp_up"

        # Zero DB mutations on all fiber tables after 403s + reads + mismatch helper
        after = _snapshot_fiber_tables(conn)
        assert after == before

        # Verify legacy odf_service.trace_odf_links remains completely unchanged
        odf_service.ensure_odf_tables(conn, force=True)
        frame = odf_service.create_odf_frame(
            conn, name="Legacy ODF", site_id=env.site_a1, frame_code=unique_id("LODF"), tray_count=1, ports_per_tray=12
        )
        odf_service.upsert_odf_port(
            conn,
            frame_id=frame["id"],
            tray_no=1,
            port_no=1,
            status="occupied",
            a_device_name="legacy-sw1",
            a_interface_name="Gi1/0/1",
            z_endpoint_type="device",
            z_device_name="legacy-sw2",
            z_interface_name="Gi1/0/2",
            cable_tag="LEGACY-TAG-99",
        )
        legacy_hits = odf_service.trace_odf_links(conn, query="LEGACY-TAG-99", allowed_site_ids=(env.site_a1,))
        assert len(legacy_hits) == 1
        assert legacy_hits[0]["a_device_name"] == "legacy-sw1"
        assert legacy_hits[0]["z_device_name"] == "legacy-sw2"
    finally:
        conn.close()
