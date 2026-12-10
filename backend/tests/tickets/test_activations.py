"""PR08/PR09: activation requests, change-order guard, publish (ACT-01..ACT-07)."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from database import get_db_connection
from services import activation_service as activations
from services import resource_check_service as checks
from services import sales_assignment_service as sales
from services import workflow_service as wf

TENANT = "tenant-default"
PAYLOAD = {
    "business_type": "mpls_l3vpn", "customer_name": "示例客户",
    "endpoint_a": {"name": "北京示例站点"}, "endpoint_z": {"name": "武汉示例站点"},
    "bandwidth_down_bps": 1_000_000_000, "bandwidth_up_bps": 1_000_000_000,
    "expected_activation_date": "2026-12-28",
}


def _user(make_user, name: str, role: str = "Operator", profile: str = "") -> dict:
    created = make_user(name, role=role, tenant_id=TENANT)
    if profile:
        with get_db_connection() as conn:
            conn.execute("UPDATE users SET role_profile = ? WHERE id = ?", (profile, created["user_id"]))
            conn.commit()
    return {"id": created["user_id"], "user_id": created["user_id"], "username": name, "role": role,
            "role_profile": profile, "tenant_id": TENANT}


def _group(conn, name: str, members: list[dict]) -> str:
    group_id = f"grp-{uuid.uuid4().hex[:8]}"
    conn.execute("INSERT INTO ticket_assignment_groups (id, tenant_id, name) VALUES (?, ?, ?)", (group_id, TENANT, name))
    for m in members:
        conn.execute("INSERT INTO ticket_assignment_group_members (id, group_id, user_id, username) VALUES (?, ?, ?, ?)",
                     (f"gm-{uuid.uuid4().hex[:8]}", group_id, m["id"], m["username"]))
    return group_id


@pytest.fixture()
def world(make_user, monkeypatch):
    monkeypatch.setattr(wf, "log_audit_event", lambda **_e: "evt")
    monkeypatch.setattr(activations, "log_audit_event", lambda **_e: "evt")
    p = {"sales": _user(make_user, "act_sales", role="Viewer", profile="Sales")}
    for name in ("net", "eng", "lead", "biz", "build", "ops", "acc"):
        p[name] = _user(make_user, f"act_{name}")
    admin = _user(make_user, "act_admin", role="Administrator")
    with get_db_connection() as conn:
        g = {k: _group(conn, f"act-{k}", [p[k]]) for k in ("net", "eng", "lead", "biz", "build", "ops", "acc")}
        g["acc"] = _group(conn, "act-acc2", [p["acc"], p["ops"]])
        wf.publish_template(conn, admin, template_key="resource_check", name="资源核查", business_kind="resource_check", steps=[
            {"step_key": "network_check", "ordinal": 1, "action_kind": "check", "group_id": g["net"]},
            {"step_key": "engineering_check", "ordinal": 2, "action_kind": "check", "group_id": g["eng"]},
            {"step_key": "leader_approval", "ordinal": 3, "action_kind": "approve", "group_id": g["lead"]},
        ])
        wf.publish_template(conn, admin, template_key="activation", name="开通实施", business_kind="activation", steps=[
            {"step_key": "commercial_review", "ordinal": 1, "action_kind": "approve", "group_id": g["biz"],
             "required_fields": ["contract_confirmed"]},
            {"step_key": "engineering_build", "ordinal": 2, "action_kind": "execute", "group_id": g["build"]},
            {"step_key": "network_config", "ordinal": 3, "action_kind": "execute", "group_id": g["ops"]},
            {"step_key": "acceptance", "ordinal": 4, "action_kind": "accept", "group_id": g["acc"],
             "allowed_return_step": "network_config"},
            {"step_key": "commercial_archive", "ordinal": 5, "action_kind": "archive", "group_id": g["biz"],
             "required_fields": ["archive_no"]},
        ])
        conn.commit()
    return {"p": p, "admin": admin}


def _act(world, who, rid, action, **kw):
    with get_db_connection() as conn:
        version = conn.execute("SELECT row_version FROM service_requests WHERE id = ?", (rid,)).fetchone()["row_version"]
        out = wf.perform_step_action(conn, world["p"][who], rid, action=action, expected_version=version, **kw)
        conn.commit()
    return out


def _approved_check(world) -> str:
    with get_db_connection() as conn:
        rid = checks.create_resource_check(conn, world["p"]["sales"], PAYLOAD)["id"]
        conn.commit()
    checks.request_reservations(world["p"]["net"], rid, [{"resource_type": "odf_port", "resource_id": f"ODF/{rid[:6]}"}])
    _act(world, "net", rid, "pass")
    _act(world, "eng", rid, "pass")
    _act(world, "lead", rid, "pass")
    return rid


def _start(world, rid, who="sales", revision=1, idem=None) -> dict:
    with get_db_connection() as conn:
        out = activations.create_activation(conn, world["p"][who], rid, approved_revision=revision,
                                            commercial={"contract_ref": "HT-001"}, idempotency_key=idem)
        conn.commit()
    return out


def _change_order(status: str) -> str:
    number = f"BG{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(timezone.utc).isoformat()
    with get_db_connection() as conn:
        conn.execute("INSERT INTO change_orders (id, order_number, title, status, created_at, updated_at, tenant_id) "
                     "VALUES (?, ?, 'cfg', ?, ?, ?, ?)", (f"co-{uuid.uuid4().hex[:8]}", number, status, now, now, TENANT))
        conn.commit()
    return number


def _through_build(world, act_id):
    _act(world, "biz", act_id, "pass", result={"contract_confirmed": True})
    _act(world, "build", act_id, "pass", result={"ports": "PE1 Gi0/2"})


def test_rc01_activation_needs_a_usable_check(world):
    with get_db_connection() as conn:
        rid = checks.create_resource_check(conn, world["p"]["sales"], PAYLOAD)["id"]
        conn.commit()
    with pytest.raises(HTTPException) as error:
        _start(world, rid)
    assert error.value.detail["code"] == "RC_NOT_APPROVED"


def test_act01_double_click_and_concurrency_give_one_activation(world):
    rid = _approved_check(world)
    first = _start(world, rid, idem="k1")
    assert _start(world, rid, idem="k1") == first  # retry with the same key returns the original
    with pytest.raises(HTTPException) as error:
        _start(world, rid, idem="k2")
    assert error.value.detail["code"] == "ACTIVATION_EXISTS"
    other = _approved_check(world)

    def go(_):
        try:
            return _start(world, other)["id"]
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(go, range(2)))
    assert sum(isinstance(o, str) for o in outcomes) == 1


def test_only_requester_and_current_revision(world):
    rid = _approved_check(world)
    with pytest.raises(HTTPException) as error:
        _start(world, rid, who="net")
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        _start(world, rid, revision=2)
    assert error.value.detail["code"] == "RC_REVISION_CHANGED"


def test_act02_steps_cannot_be_skipped(world):
    act = _start(world, _approved_check(world))["id"]
    for who in ("build", "ops", "acc"):
        with pytest.raises(HTTPException) as error:
            _act(world, who, act, "pass")
        assert error.value.status_code in (403, 404)


def test_act03_network_config_needs_completed_changes(world):
    act = _start(world, _approved_check(world))["id"]
    _through_build(world, act)
    with pytest.raises(HTTPException) as error:
        _act(world, "ops", act, "pass")
    assert error.value.detail["code"] == "CHANGE_EVIDENCE_REQUIRED"
    running = _change_order("implementing")
    with get_db_connection() as conn:
        activations.link_change_order(conn, world["p"]["ops"], act, running)
        conn.commit()
    with pytest.raises(HTTPException) as error:
        _act(world, "ops", act, "pass")
    assert error.value.detail["code"] == "CHANGE_NOT_COMPLETED"
    with get_db_connection() as conn:
        with pytest.raises(HTTPException):
            activations.link_change_order(conn, world["p"]["acc"], act, running)  # not the config group
        conn.rollback()
        conn.execute("UPDATE change_orders SET status = 'completed' WHERE order_number = ?", (running,))
        conn.commit()
    _act(world, "ops", act, "pass", result={"vlan": 100})


def test_act04_acceptance_needs_report_and_failure_returns(world):
    act = _start(world, _approved_check(world))["id"]
    _through_build(world, act)
    _act(world, "ops", act, "pass", result={"no_device_change": True, "manual_evidence": "运营商侧交付"})
    with pytest.raises(HTTPException) as error:
        _act(world, "acc", act, "pass")
    assert error.value.detail["code"] == "ACCEPTANCE_REPORT_REQUIRED"
    _act(world, "acc", act, "return", reason="丢包超标")
    with get_db_connection() as conn:
        state = conn.execute("SELECT workflow_state FROM service_requests WHERE id = ?", (act,)).fetchone()["workflow_state"]
    assert state == "network_config"


def _publish(world, rid=None, link_ids=None) -> tuple[str, str]:
    rid = rid or _approved_check(world)
    act = _start(world, rid)["id"]
    _through_build(world, act)
    _act(world, "ops", act, "pass", result={"no_device_change": True, "manual_evidence": "x", "link_ids": link_ids or []})
    _act(world, "acc", act, "pass", result={"test_report_ref": "RPT-1"})
    _act(world, "biz", act, "pass", result={"archive_no": "GD-1"})
    return rid, act


def test_act05_publish_creates_one_service_owned_by_the_sales(world):
    rid, act = _publish(world)
    with get_db_connection() as conn:
        delivery = activations.delivered_service_for(conn, act)
        service = conn.execute("SELECT * FROM wan_services WHERE id = ?", (delivery["service_id"],)).fetchone()
        check = conn.execute("SELECT workflow_state FROM service_requests WHERE id = ?", (rid,)).fetchone()
        result = conn.execute("SELECT validity, consumed_by_request_id FROM resource_check_results WHERE request_id = ?",
                              (rid,)).fetchone()
        holds = conn.execute("SELECT state, activation_request_id FROM business_resource_reservations WHERE check_request_id = ?",
                             (rid,)).fetchall()
        act_state = conn.execute("SELECT workflow_state, status FROM service_requests WHERE id = ?", (act,)).fetchone()
    assert service["delivery_status"] == "delivered" and service["contracted_down_bps"] == 1_000_000_000
    assert (act_state["workflow_state"], act_state["status"]) == ("completed", "completed")
    assert check["workflow_state"] == "consumed"
    assert (result["validity"], result["consumed_by_request_id"]) == ("consumed", act)
    assert [(h["state"], h["activation_request_id"]) for h in holds] == [("allocated", act)]
    mine = sales.list_my_services({"id": world["p"]["sales"]["id"]})
    assert [i["id"] for i in mine["items"]] == [delivery["service_id"]]
    assert mine["items"][0]["monitoring_status"] == "not_configured"  # never faked green
    with pytest.raises(HTTPException) as error:
        _start(world, rid)  # a consumed check cannot be reused
    assert error.value.status_code == 409


def test_act07_inactive_sales_blocks_publish(world):
    rid = _approved_check(world)
    act = _start(world, rid)["id"]
    _through_build(world, act)
    _act(world, "ops", act, "pass", result={"no_device_change": True, "manual_evidence": "x"})
    _act(world, "acc", act, "pass", result={"test_report_ref": "RPT-1"})
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (world["p"]["sales"]["id"],))
        conn.commit()
    with pytest.raises(HTTPException) as error:
        _act(world, "biz", act, "pass", result={"archive_no": "GD-1"})
    assert error.value.detail["code"] == "SALES_OWNER_INACTIVE"
    with get_db_connection() as conn:
        assert activations.delivered_service_for(conn, act) is None
        state = conn.execute("SELECT workflow_state FROM service_requests WHERE id = ?", (act,)).fetchone()["workflow_state"]
    assert state == "commercial_archive"  # whole transaction rolled back, nothing half-published


def test_cancel_before_work_frees_the_check(world):
    rid = _approved_check(world)
    act = _start(world, rid)["id"]
    _act(world, "sales", act, "withdraw", reason="客户暂缓")
    with get_db_connection() as conn:
        holds = conn.execute("SELECT state, activation_request_id FROM business_resource_reservations WHERE check_request_id = ?",
                             (rid,)).fetchall()
    assert [(h["state"], h["activation_request_id"]) for h in holds] == [("pending_confirmation", None)]
    assert _start(world, rid)["id"] != act  # the still-valid check can start a new activation


def test_withdraw_after_build_is_refused(world):
    act = _start(world, _approved_check(world))["id"]
    _through_build(world, act)
    with pytest.raises(HTTPException) as error:
        _act(world, "sales", act, "withdraw", reason="x")
    assert error.value.detail["code"] == "WORK_STARTED"
