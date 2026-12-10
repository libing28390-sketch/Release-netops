"""PR06: template-driven workflow on service requests (WF-01..WF-06)."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from database import get_db_connection
from services import service_request_service as legacy
from services import workflow_service as wf

TENANT = "tenant-default"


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
    # These are engine tests: business layers (resource checks, activations)
    # register guards/hooks when imported elsewhere in the run; keep them out.
    monkeypatch.setattr(wf, "_STEP_GUARDS", {})
    monkeypatch.setattr(wf, "_COMPLETION_HOOKS", {})
    monkeypatch.setattr(wf, "_CLOSE_HOOKS", {})
    monkeypatch.setattr(wf, "_DETAIL_VALIDATORS", {})
    people = {name: _user(make_user, name) for name in ("sales", "net", "eng", "lead", "impl", "accept")}
    admin = _user(make_user, "wfadmin", role="Administrator")
    with get_db_connection() as conn:
        groups = {
            "net": _group(conn, "网络资源组", [people["net"], people["impl"]]),
            "eng": _group(conn, "工程组", [people["eng"]]),
            "lead": _group(conn, "领导组", [people["lead"], people["sales"]]),
            "ops": _group(conn, "网络实施组", [people["impl"]]),
            "acc": _group(conn, "验收组", [people["accept"], people["impl"]]),
        }
        rc = wf.publish_template(conn, admin, template_key="rc_mpls", name="MPLS 资源核查", business_kind="resource_check", steps=[
            {"step_key": "network_check", "ordinal": 1, "action_kind": "check", "group_id": groups["net"],
             "required_fields": ["conclusion"]},
            {"step_key": "engineering_check", "ordinal": 2, "action_kind": "check", "group_id": groups["eng"],
             "allowed_return_step": "network_check"},
            {"step_key": "leader_approval", "ordinal": 3, "action_kind": "approve", "group_id": groups["lead"]},
        ])
        wf.publish_template(conn, admin, template_key="act_mpls", name="MPLS 开通", business_kind="activation", steps=[
            {"step_key": "network_config", "ordinal": 1, "action_kind": "execute", "group_id": groups["ops"]},
            {"step_key": "acceptance", "ordinal": 2, "action_kind": "accept", "group_id": groups["acc"]},
        ])
        conn.commit()
    return {"people": people, "groups": groups, "admin": admin, "rc_template": rc}


def _create(world, key: str = "rc_mpls", idem: str | None = None, title: str = "北京-武汉 1000M") -> dict:
    with get_db_connection() as conn:
        created = wf.create_business_request(conn, world["people"]["sales"], template_key=key, title=title,
                                             details={"bandwidth_down_bps": 1_000_000_000}, idempotency_key=idem)
        conn.commit()
    return created


def _act(world, who: str, request_id: str, action: str, **kw) -> dict:
    with get_db_connection() as conn:
        version = conn.execute("SELECT row_version FROM service_requests WHERE id = ?", (request_id,)).fetchone()["row_version"]
        kw.setdefault("expected_version", version)
        result = wf.perform_step_action(conn, world["people"][who] if who in world["people"] else world["admin"],
                                        request_id, action=action, **kw)
        conn.commit()
    return result


def _state(request_id: str) -> tuple[str, str]:
    with get_db_connection() as conn:
        row = conn.execute("SELECT workflow_state, status FROM service_requests WHERE id = ?", (request_id,)).fetchone()
    return row["workflow_state"], row["status"]


def test_numbering_and_full_pass(world):
    a, b = _create(world), _create(world)
    assert a["request_number"].startswith("RC-") and len(a["request_number"]) == len("RC-20261210-000001")
    assert int(b["request_number"][-6:]) == int(a["request_number"][-6:]) + 1
    rid = a["id"]
    assert _state(rid) == ("network_check", "in_progress")
    _act(world, "net", rid, "pass", result={"conclusion": "有资源"})
    _act(world, "eng", rid, "pass")
    assert _state(rid) == ("leader_approval", "pending_approval")
    _act(world, "lead", rid, "pass", reason="同意")
    assert _state(rid) == ("completed", "completed")


def test_wf01_published_version_is_frozen(world):
    rid = _create(world)["id"]
    with get_db_connection() as conn:
        with pytest.raises(Exception):
            conn.execute("UPDATE workflow_template_steps SET group_id = group_id")
        conn.rollback()
        wf.publish_template(conn, world["admin"], template_key="rc_mpls", name="v2", business_kind="resource_check",
                            steps=[{"step_key": "network_check", "ordinal": 1, "action_kind": "check",
                                    "group_id": world["groups"]["net"]}])
        conn.commit()
        old = conn.execute("SELECT workflow_version_id FROM service_requests WHERE id = ?", (rid,)).fetchone()
    new = _create(world)
    with get_db_connection() as conn:
        newer = conn.execute("SELECT workflow_version_id FROM service_requests WHERE id = ?", (new["id"],)).fetchone()
    assert old["workflow_version_id"] == world["rc_template"]["version_id"]
    assert newer["workflow_version_id"] != old["workflow_version_id"]
    # the old request still has three steps to go through
    _act(world, "net", rid, "pass", result={"conclusion": "ok"})
    assert _state(rid)[0] == "engineering_check"


def test_wf02_wrong_group_self_approval_missing_evidence_and_legacy_api(world):
    rid = _create(world)["id"]
    # eng is not involved yet, so the request is invisible to it (404); the requester gets 403.
    for who, code in (("eng", 404), ("sales", 403)):
        with pytest.raises(HTTPException) as error:
            _act(world, who, rid, "pass", result={"conclusion": "x"})
        assert error.value.status_code == code
    with pytest.raises(HTTPException) as error:
        _act(world, "net", rid, "pass")
    assert error.value.status_code == 422 and "conclusion" in error.value.detail["field_errors"]
    _act(world, "net", rid, "pass", result={"conclusion": "ok"})
    _act(world, "eng", rid, "pass")
    # the requester is also in the leader group, but may not approve their own request
    with pytest.raises(HTTPException) as error:
        _act(world, "sales", rid, "pass")
    assert error.value.detail["code"] == "SELF_APPROVAL"
    # the generic service-request API cannot skip steps
    with get_db_connection() as conn:
        with pytest.raises(HTTPException) as error:
            legacy.perform_service_request_action(conn, rid, world["admin"], action="approve")
        assert error.value.status_code == 409
        conn.rollback()
        assert legacy._allowed_request_actions(conn, legacy._request_row(conn, rid), world["admin"]) == []


def test_wf03_concurrent_actions_one_wins(world):
    rid = _create(world)["id"]
    with get_db_connection() as conn:
        version = conn.execute("SELECT row_version FROM service_requests WHERE id = ?", (rid,)).fetchone()["row_version"]

    def attempt(who: str):
        try:
            _act(world, who, rid, "pass", expected_version=version, result={"conclusion": who})
            return "ok"
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(map(str, pool.map(attempt, ["net", "impl"])))
    assert outcomes.count("ok") == 1 and ("409" in outcomes or "403" in outcomes)
    with get_db_connection() as conn:
        passed = conn.execute("SELECT COUNT(*) AS n FROM service_request_steps WHERE request_id = ? AND state = 'passed'",
                              (rid,)).fetchone()["n"]
    assert passed == 1


def test_wf04_returns_create_new_attempts_and_invalidate_downstream(world):
    rid = _create(world)["id"]
    _act(world, "net", rid, "pass", result={"conclusion": "ok"})
    _act(world, "eng", rid, "return", reason="站点信息不全")
    assert _state(rid)[0] == "network_check"  # template allows returning to network_check
    with get_db_connection() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT step_key, attempt, state FROM service_request_steps WHERE request_id = ? ORDER BY activated_at, attempt",
            (rid,)).fetchall()]
    assert ("network_check", 1, "invalidated") in [(r["step_key"], r["attempt"], r["state"]) for r in rows]
    assert ("network_check", 2, "ready") in [(r["step_key"], r["attempt"], r["state"]) for r in rows]
    # a return without a reason is refused
    with pytest.raises(HTTPException) as error:
        _act(world, "net", rid, "return")
    assert error.value.status_code == 422
    # returning to the requester, then resubmitting, restarts every check
    _act(world, "net", rid, "return", reason="请补充 Z 端地址")
    assert _state(rid) == ("returned", "waiting_external")
    _act(world, "sales", rid, "resubmit")
    assert _state(rid)[0] == "network_check"


def test_wf05_legacy_service_requests_are_untouched(world):
    with get_db_connection() as conn:
        legacy_count = conn.execute("SELECT COUNT(*) AS n FROM service_requests WHERE business_kind <> 'legacy' "
                                    "AND workflow_version_id IS NULL").fetchone()["n"]
        hidden = conn.execute("SELECT COUNT(*) AS n FROM service_catalog_items WHERE item_key LIKE 'workflow:%' AND active")\
            .fetchone()["n"]
    assert legacy_count == 0
    assert hidden == 0  # workflow catalog items never appear in the ordinary catalog


@pytest.mark.parametrize(("state", "kind", "expected"), [
    ("network_check", "check", "in_progress"), ("leader_approval", "approve", "pending_approval"),
    ("acceptance", "accept", "pending_confirmation"), ("returned", None, "waiting_external"),
    ("blocked", None, "waiting_external"), ("completed", None, "completed"), ("rejected", None, "rejected"),
    ("terminated", None, "rejected"), ("cancelled", None, "cancelled"), ("submitted", None, "submitted"),
])
def test_wf06_state_projection(state, kind, expected):
    assert wf.status_for(state, kind) == expected


def test_separation_of_duties_and_withdraw_rules(world):
    rid = _create(world, key="act_mpls")["id"]
    assert rid
    with get_db_connection() as conn:
        number = conn.execute("SELECT request_number FROM service_requests WHERE id = ?", (rid,)).fetchone()["request_number"]
    assert number.startswith("ACT-")
    _act(world, "impl", rid, "pass")
    with pytest.raises(HTTPException) as error:
        _act(world, "impl", rid, "pass")  # the implementer is in the acceptance group too
    assert error.value.detail["code"] == "SEPARATION_OF_DUTIES"
    with pytest.raises(HTTPException) as error:
        _act(world, "sales", rid, "withdraw", reason="不做了")
    assert error.value.detail["code"] == "WORK_STARTED"
    _act(world, "accept", rid, "pass")
    assert _state(rid)[0] == "completed"


def test_idempotent_create_and_detail_actions(world):
    first = _create(world, idem="same-key")
    again = _create(world, idem="same-key")
    assert first == again
    with pytest.raises(HTTPException) as error:
        _create(world, idem="same-key", title="另一条")
    assert error.value.status_code == 409
    with get_db_connection() as conn:
        mine = wf.request_detail(conn, world["people"]["sales"], first["id"])
        theirs = wf.request_detail(conn, world["people"]["net"], first["id"])
        with pytest.raises(HTTPException) as error:
            wf.request_detail(conn, world["people"]["eng"], first["id"])
    assert mine["allowed_actions"] == ["withdraw"]
    assert theirs["allowed_actions"] == ["claim", "pass", "return", "reject"]
    # engineering is not involved yet: not visible (404, existence not leaked)
    assert error.value.status_code == 404


def test_template_validation(world):
    with get_db_connection() as conn:
        empty_group = _group(conn, "空组", [])
        conn.commit()
        bad_sets = [
            [],
            [{"step_key": "a", "ordinal": 2, "action_kind": "check", "group_id": world["groups"]["net"]}],
            [{"step_key": "a", "ordinal": 1, "action_kind": "check", "group_id": empty_group}],
            [{"step_key": "a", "ordinal": 1, "action_kind": "check", "group_id": world["groups"]["net"],
              "allowed_return_step": "b"},
             {"step_key": "b", "ordinal": 2, "action_kind": "check", "group_id": world["groups"]["net"]}],
        ]
        for steps in bad_sets:
            with pytest.raises(HTTPException) as error:
                wf.publish_template(conn, world["admin"], template_key="bad", name="bad",
                                    business_kind="resource_check", steps=steps)
            assert error.value.status_code == 422
        conn.rollback()
