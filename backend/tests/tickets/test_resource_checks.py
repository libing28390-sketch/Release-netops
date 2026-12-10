"""PR07: resource checks, approved snapshots, validity and reservations (RC-01..RC-03)."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from database import get_db_connection
from services import resource_check_service as checks
from services import workflow_service as wf

TENANT = "tenant-default"
PAYLOAD = {
    "business_type": "mpls_l3vpn", "customer_name": "示例客户",
    "endpoint_a": {"name": "北京示例站点"}, "endpoint_z": {"name": "武汉示例站点"},
    "bandwidth_down_bps": 1_000_000_000, "bandwidth_up_bps": 1_000_000_000,
    "expected_activation_date": "2026-12-28",
}


def _user(make_user, name: str, role: str = "Operator") -> dict:
    created = make_user(name, role=role, tenant_id=TENANT)
    return {"id": created["user_id"], "user_id": created["user_id"], "username": name, "role": role, "tenant_id": TENANT}


def _group(conn, name: str, members: list[dict]) -> str:
    group_id = f"grp-{uuid.uuid4().hex[:8]}"
    conn.execute("INSERT INTO ticket_assignment_groups (id, tenant_id, name) VALUES (?, ?, ?)", (group_id, TENANT, name))
    for member in members:
        conn.execute("INSERT INTO ticket_assignment_group_members (id, group_id, user_id, username) VALUES (?, ?, ?, ?)",
                     (f"gm-{uuid.uuid4().hex[:8]}", group_id, member["id"], member["username"]))
    return group_id


@pytest.fixture()
def world(make_user, monkeypatch):
    monkeypatch.setattr(wf, "log_audit_event", lambda **_e: "evt")
    people = {n: _user(make_user, f"rc_{n}") for n in ("sales", "net", "eng", "lead")}
    admin = _user(make_user, "rc_admin", role="Administrator")
    with get_db_connection() as conn:
        groups = {k: _group(conn, f"rc-{k}", [people[k]]) for k in ("net", "eng", "lead")}
        wf.publish_template(conn, admin, template_key="resource_check", name="资源核查", business_kind="resource_check", steps=[
            {"step_key": "network_check", "ordinal": 1, "action_kind": "check", "group_id": groups["net"]},
            {"step_key": "engineering_check", "ordinal": 2, "action_kind": "check", "group_id": groups["eng"]},
            {"step_key": "leader_approval", "ordinal": 3, "action_kind": "approve", "group_id": groups["lead"]},
        ])
        conn.commit()
    return {"people": people, "admin": admin}


def _submit(world, payload=None) -> str:
    with get_db_connection() as conn:
        created = checks.create_resource_check(conn, world["people"]["sales"], payload or PAYLOAD)
        conn.commit()
    return created["id"]


def _act(world, who: str, rid: str, action: str, **kw):
    with get_db_connection() as conn:
        version = conn.execute("SELECT row_version FROM service_requests WHERE id = ?", (rid,)).fetchone()["row_version"]
        out = wf.perform_step_action(conn, world["people"][who], rid, action=action, expected_version=version, **kw)
        conn.commit()
    return out


def _approve(world, rid: str, final: dict | None = None) -> None:
    _act(world, "net", rid, "pass", result={"ports": ["PE1 Gi0/1"]})
    _act(world, "eng", rid, "pass", result={"fiber": "OK"})
    _act(world, "lead", rid, "pass", result=final or {})


def _effective(rid: str):
    with get_db_connection() as conn:
        return checks.effective_result(conn, rid)


def test_field_validation():
    with pytest.raises(HTTPException) as error:
        checks.normalize_details({**PAYLOAD, "bandwidth_down_bps": "1G", "endpoint_z": None})
    assert set(error.value.detail["field_errors"]) == {"bandwidth_down_bps", "endpoint_z"}
    single = checks.normalize_details({**PAYLOAD, "business_type": "internet", "endpoint_z": None})
    assert single["endpoint_z"] is None


def test_rc01_not_usable_until_approved_and_snapshot_is_stable(world):
    rid = _submit(world)
    with pytest.raises(HTTPException) as error:
        _effective(rid)
    assert error.value.detail["code"] == "RC_NOT_APPROVED"
    _approve(world, rid)
    result = _effective(rid)
    snapshot = result["approved_snapshot"]
    assert result["decision"] == "approved"
    assert result["snapshot_hash"] == checks.snapshot_hash(snapshot)
    assert snapshot["bandwidth_down_bps"] == 1_000_000_000
    assert snapshot["step_results"]["network_check"] == {"ports": ["PE1 Gi0/1"]}


def test_rc01_conditional_needs_confirmation_by_approver(world):
    rid = _submit(world)
    _approve(world, rid, {"decision": "conditional", "conditions": ["客户机房需先完成布线"]})
    with pytest.raises(HTTPException) as error:
        _effective(rid)
    assert error.value.detail["code"] == "RC_CONDITIONS_PENDING"
    with get_db_connection() as conn:
        with pytest.raises(HTTPException) as denied:
            checks.confirm_conditions(conn, world["people"]["sales"], rid, note="done")
        assert denied.value.status_code == 403
        conn.rollback()
        checks.confirm_conditions(conn, world["people"]["lead"], rid, note="已现场确认布线完成")
        conn.commit()
    assert _effective(rid)["validity"] == "conditions_met"


def test_rc01_expiry_is_judged_by_the_server_clock(world):
    rid = _submit(world)
    _approve(world, rid, {"valid_days": 30})
    with get_db_connection() as conn:
        conn.execute("UPDATE resource_check_results SET valid_until = now() - interval '1 second' WHERE request_id = ?", (rid,))
        conn.commit()
    with pytest.raises(HTTPException) as error:
        _effective(rid)
    assert error.value.detail["code"] == "RC_EXPIRED"


def test_resubmit_with_new_bandwidth_reruns_all_checks(world):
    rid = _submit(world)
    _act(world, "net", rid, "pass", result={})
    _act(world, "eng", rid, "return", reason="Z 端地址不全")
    _act(world, "sales", rid, "resubmit", result={"details": {**PAYLOAD, "bandwidth_down_bps": 2_000_000_000}})
    with get_db_connection() as conn:
        row = conn.execute("SELECT workflow_state, details_json FROM service_requests WHERE id = ?", (rid,)).fetchone()
    assert row["workflow_state"] == "network_check"
    assert row["details_json"]["bandwidth_down_bps"] == 2_000_000_000
    _approve(world, rid)
    result = _effective(rid)
    assert result["revision"] == 2 and result["approved_snapshot"]["bandwidth_down_bps"] == 2_000_000_000


def test_rc02_same_resource_cannot_be_held_twice(world):
    first, second = _submit(world), _submit(world)

    def hold(rid):
        try:
            checks.request_reservations(world["people"]["net"], rid, [{"resource_type": "odf_port", "resource_id": "ODF-A/1/1"}])
            return "ok"
        except HTTPException as exc:
            return exc.detail["code"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(hold, [first, second]))
    assert outcomes == ["RESOURCE_ALREADY_HELD", "ok"]
    with get_db_connection() as conn:
        rows = conn.execute("SELECT mode, state FROM business_resource_reservations WHERE resource_id = 'ODF-A/1/1'").fetchall()
    # no automatic API for ODF ports: recorded as manual, never shown as locked
    assert [(r["mode"], r["state"]) for r in rows] == [("manual", "pending_confirmation")]


def test_only_check_groups_can_reserve(world):
    rid = _submit(world)
    with pytest.raises(HTTPException) as error:
        checks.request_reservations(world["people"]["sales"], rid, [{"resource_type": "odf_port", "resource_id": "X"}])
    assert error.value.status_code == 403


def test_automatic_ip_reservation_and_failure_are_recorded(world, monkeypatch):
    calls = []
    monkeypatch.setattr(checks, "_ipam_reserve", lambda subnet, address, **kw: calls.append((subnet, address)) or "addr-1")
    rid = _submit(world)
    held = checks.request_reservations(world["people"]["net"], rid, [{"resource_type": "ip_address", "resource_id": "subnet-1/10.0.0.8"}])
    assert held[0]["state"] == "held" and calls == [("subnet-1", "10.0.0.8")]

    def broken(*_a, **_kw):
        raise RuntimeError("IPAM unavailable")

    monkeypatch.setattr(checks, "_ipam_reserve", broken)
    failed = checks.request_reservations(world["people"]["net"], rid, [{"resource_type": "ip_address", "resource_id": "subnet-1/10.0.0.9"}])
    assert failed[0]["state"] == "failed"


def test_rc03_cancel_releases_unused_holds_and_ipam_is_compensated(world, monkeypatch):
    released = []
    monkeypatch.setattr(checks, "_ipam_reserve", lambda *a, **kw: "addr-9")
    monkeypatch.setattr(checks, "_ipam_release", lambda ref, **kw: released.append(ref))
    rid = _submit(world)
    checks.request_reservations(world["people"]["net"], rid, [
        {"resource_type": "ip_address", "resource_id": "subnet-1/10.0.0.20"},
        {"resource_type": "fiber_core", "resource_id": "CABLE-7/3"},
    ])
    with get_db_connection() as conn:
        conn.execute("UPDATE business_resource_reservations SET activation_request_id = ? WHERE resource_id = 'CABLE-7/3'", (rid,))
        conn.commit()
    _act(world, "sales", rid, "withdraw", reason="客户取消")
    with get_db_connection() as conn:
        states = {r["resource_id"]: r["state"] for r in conn.execute(
            "SELECT resource_id, state FROM business_resource_reservations WHERE check_request_id = ?", (rid,)).fetchall()}
    assert states["subnet-1/10.0.0.20"] == "released"
    assert states["CABLE-7/3"] == "pending_confirmation"  # bound to work in progress: not released automatically
    assert checks.flush_ipam_releases() == 1 and released == ["addr-9"]
    assert checks.flush_ipam_releases() == 0  # idempotent


def test_expiry_job_is_idempotent(world):
    rid = _submit(world)
    checks.request_reservations(world["people"]["net"], rid, [{"resource_type": "rack_u", "resource_id": "R1/U10"}])
    with get_db_connection() as conn:
        conn.execute("UPDATE business_resource_reservations SET expires_at = now() - interval '1 minute' WHERE check_request_id = ?", (rid,))
        conn.commit()
    assert checks.expire_reservations() == 1
    assert checks.expire_reservations() == 0
