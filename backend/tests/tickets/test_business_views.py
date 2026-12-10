"""Read models behind the business operations pages (lists, detail, templates, summary)."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from database import get_db_connection
from services import activation_service as activations
from services import business_views as views
from services import resource_check_service as checks
from services import sales_assignment_service as sales
from services import workflow_service as wf

TENANT = "tenant-default"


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
    tag = uuid.uuid4().hex[:6]
    p = {"sales": _user(make_user, f"bv_sales_{tag}", role="Viewer", profile="Sales"),
         "other": _user(make_user, f"bv_other_{tag}", role="Viewer", profile="Sales")}
    for name in ("net", "eng", "lead", "biz", "build", "ops", "acc"):
        p[name] = _user(make_user, f"bv_{name}_{tag}")
    admin = _user(make_user, f"bv_admin_{tag}", role="Administrator")
    with get_db_connection() as conn:
        g = {k: _group(conn, f"bv-{k}-{tag}", [p[k]]) for k in ("net", "eng", "lead", "biz", "build", "ops", "acc")}
        wf.publish_template(conn, admin, template_key="resource_check", name="资源核查", business_kind="resource_check", steps=[
            {"step_key": "network_check", "ordinal": 1, "action_kind": "check", "group_id": g["net"],
             "required_fields": ["conclusion"]},
            {"step_key": "engineering_check", "ordinal": 2, "action_kind": "check", "group_id": g["eng"]},
            {"step_key": "leader_approval", "ordinal": 3, "action_kind": "approve", "group_id": g["lead"]},
        ])
        wf.publish_template(conn, admin, template_key="activation", name="开通实施", business_kind="activation", steps=[
            {"step_key": "commercial_review", "ordinal": 1, "action_kind": "approve", "group_id": g["biz"]},
            {"step_key": "engineering_build", "ordinal": 2, "action_kind": "execute", "group_id": g["build"]},
            {"step_key": "network_config", "ordinal": 3, "action_kind": "execute", "group_id": g["ops"]},
            {"step_key": "acceptance", "ordinal": 4, "action_kind": "accept", "group_id": g["acc"]},
            {"step_key": "commercial_archive", "ordinal": 5, "action_kind": "archive", "group_id": g["biz"]},
        ])
        conn.commit()
    return {"p": p, "g": g, "admin": admin, "customer": f"视图客户-{tag}"}


def _payload(world) -> dict:
    return {"business_type": "mpls_l3vpn", "customer_name": world["customer"],
            "endpoint_a": {"name": "北京"}, "endpoint_z": {"name": "武汉"},
            "bandwidth_down_bps": 100_000_000, "bandwidth_up_bps": 100_000_000,
            "expected_activation_date": "2026-12-28"}


def _check(world) -> str:
    with get_db_connection() as conn:
        rid = checks.create_resource_check(conn, world["p"]["sales"], _payload(world))["id"]
        conn.commit()
    return rid


def _act(world, who, rid, action, **kw):
    with get_db_connection() as conn:
        version = conn.execute("SELECT row_version FROM service_requests WHERE id = ?", (rid,)).fetchone()["row_version"]
        out = wf.perform_step_action(conn, world["p"][who], rid, action=action, expected_version=version, **kw)
        conn.commit()
    return out


def _detail(user, rid) -> dict:
    with get_db_connection() as conn:
        detail = wf.request_detail(conn, user, rid)
        detail["viewer_id"] = user["id"]
        return views.enrich_detail(conn, detail)


def _ids(page: dict) -> set[str]:
    return {item["id"] for item in page["items"]}


def test_list_scopes_follow_visibility(world):
    p = world["p"]
    rid = _check(world)
    assert rid in _ids(views.list_requests(p["sales"], kind="resource_check", scope="mine"))
    assert rid in _ids(views.list_requests(p["net"], scope="todo"))
    assert rid not in _ids(views.list_requests(p["eng"], scope="all"))  # same rule as the engine: not reached yet
    assert rid not in _ids(views.list_requests(p["other"], scope="all"))
    row = next(i for i in views.list_requests(p["net"], scope="todo")["items"] if i["id"] == rid)
    assert row["current_step"] == "network_check" and row["current_group_name"].startswith("bv-net-")
    assert row["customer_name"] == world["customer"] and row["bandwidth_down_bps"] == 100_000_000
    found = views.list_requests(world["admin"], search=world["customer"])
    assert _ids(found) == {rid} and found["total"] == 1
    assert rid in _ids(views.list_requests(p["sales"], state="open"))
    assert rid not in _ids(views.list_requests(p["sales"], state="closed"))
    with pytest.raises(HTTPException):
        views.list_requests(p["sales"], kind="legacy")
    _act(world, "net", rid, "pass", result={"conclusion": "有资源"})
    assert rid in _ids(views.list_requests(p["eng"], scope="todo"))
    assert rid not in _ids(views.list_requests(p["net"], scope="todo"))
    assert rid in _ids(views.list_requests(p["net"], scope="all"))  # still visible to a group that worked on it


def test_detail_has_timeline_opinions_and_activation_entry(world):
    p = world["p"]
    rid = _check(world)
    _act(world, "net", rid, "pass", result={"conclusion": "有资源"}, reason="PE1 有空闲端口")
    detail = _detail(p["sales"], rid)
    first = detail["steps"][0]
    assert first["group_name"].startswith("bv-net-") and first["actor_name"] == p["net"]["username"]
    assert first["result"] == {"conclusion": "有资源"} and first["reason"] == "PE1 有空闲端口"
    assert detail["current_group_name"].startswith("bv-eng-")
    assert len(detail["timeline"]) >= 2 and detail["timeline"][0]["created_at"]
    assert detail["check_result"] is None and detail["can_start_activation"] is False
    assert detail["can_reserve"] is False and _detail(p["net"], rid)["can_reserve"] is True
    assert detail["reservations"] == [] and detail["can_confirm_conditions"] is False
    _act(world, "eng", rid, "pass")
    _act(world, "lead", rid, "pass", result={"valid_days": 15})
    detail = _detail(p["sales"], rid)
    assert detail["check_result"]["state"] == "usable" and detail["approved_revision"] == 1
    assert detail["can_start_activation"] is True
    assert _detail(p["lead"], rid)["can_start_activation"] is False  # only the requester starts it

    with get_db_connection() as conn:
        act = activations.create_activation(conn, p["sales"], rid, approved_revision=1, commercial={})
        conn.commit()
    detail = _detail(p["sales"], rid)
    assert detail["activation"]["request_number"] == act["request_number"] and detail["can_start_activation"] is False
    act_detail = _detail(p["sales"], act["id"])
    assert act_detail["source_check"]["id"] == rid and act_detail["change_orders"] == [] and act_detail["delivery"] is None
    row = next(i for i in views.list_requests(p["sales"], kind="activation")["items"] if i["id"] == act["id"])
    assert row["source_check_number"] == detail["request_number"]
    assert row["current_step"] == "commercial_review"


def test_templates_groups_and_summary(world):
    p = world["p"]
    templates = {t["template_key"]: t for t in views.list_templates(world["admin"])}
    rc = templates["resource_check"]
    assert [s["step_key"] for s in rc["steps"]] == ["network_check", "engineering_check", "leader_approval"]
    assert rc["steps"][0]["group_name"].startswith("bv-net-") and rc["steps"][0]["required_fields"] == ["conclusion"]
    assert rc["steps"][0]["member_count"] == 1
    assert len(templates["activation"]["steps"]) == 5
    groups = {g["id"]: g for g in views.list_groups(world["admin"])}
    assert groups[world["g"]["net"]]["member_count"] == 1

    _check(world)
    net = views.workbench_summary(p["net"], include_services=False)
    assert net["pending_for_me"] >= 1 and net["my_services"] is None
    mine = views.workbench_summary(p["sales"], include_services=True)
    assert mine["open_checks"] == 1 and mine["pending_for_me"] == 0 and mine["my_services"] == 0
    assert views.workbench_summary(p["other"], include_services=True)["open_checks"] == 0


def test_update_customer(world, monkeypatch):
    monkeypatch.setattr(sales, "log_audit_event", lambda **_e: "evt")
    import services.audit_service as audit
    monkeypatch.setattr(audit, "log_audit_event", lambda **_e: "evt")
    created = sales.create_customer(world["admin"], customer_code=f"C-{uuid.uuid4().hex[:6]}", name="旧名称")
    updated = views.update_customer(world["admin"], created["id"], name="新名称", contact_name="张三",
                                    contact_phone="010-1", status="inactive")
    assert updated["name"] == "新名称" and updated["status"] == "inactive" and updated["contact_name"] == "张三"
    with pytest.raises(HTTPException) as error:
        views.update_customer(world["admin"], "cust-missing", name="x", contact_name="", contact_phone="", status="active")
    assert error.value.status_code == 404
