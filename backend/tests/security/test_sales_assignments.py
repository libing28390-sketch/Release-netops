"""PR03: customers and sales ownership (ACL-02, ACL-04, ACL-05, ACL-07)."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import users
from database import get_db_connection
from services import sales_assignment_service as sales

TENANT = "tenant-default"
ADMIN = {"id": "admin-1", "username": "root", "role": "Administrator", "tenant_id": ""}


def _sales_user(make_user, username: str, profile: str = "Sales") -> dict:
    created = make_user(username, role="Viewer")
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET role_profile = ?, scope_mode = 'restricted' WHERE id = ?",
                     (profile, created["user_id"]))
        conn.commit()
    return {"id": created["user_id"], "username": username, "role": "Viewer", "role_profile": profile}


def _service(name: str, *, customer_id: str | None = None) -> str:
    service_id = f"svc-{uuid.uuid4().hex[:8]}"
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO wan_services (id, tenant_id, service_code, name, service_type, customer_id, contracted_down_bps) "
            "VALUES (?, ?, ?, ?, 'l3vpn', ?, 1000000000)",
            (service_id, TENANT, f"CODE-{service_id[-6:]}", name, customer_id),
        )
        conn.commit()
    return service_id


@pytest.fixture()
def world(make_user, monkeypatch):
    monkeypatch.setattr(sales, "log_audit_event", lambda **_e: "evt")
    wang = _sales_user(make_user, "wang_sales")
    li = _sales_user(make_user, "li_sales")
    customer = sales.create_customer(ADMIN, customer_code="C001", name="示例客户")
    wang_service = _service("北京-武汉 MPLS", customer_id=customer["id"])
    li_service = _service("上海-广州 MPLS")
    unassigned = _service("未分配专线")
    sales.assign_sales_owner(ADMIN, wang_service, sales_user_id=wang["id"], expected_assignment_id=None, reason="新签")
    sales.assign_sales_owner(ADMIN, li_service, sales_user_id=li["id"], expected_assignment_id=None, reason="新签")
    return {"wang": wang, "li": li, "customer": customer, "wang_service": wang_service,
            "li_service": li_service, "unassigned": unassigned}


def _active_id(service_id: str) -> str | None:
    with get_db_connection() as conn:
        row = conn.execute("SELECT id FROM wan_service_sales_assignments WHERE service_id = ? AND revoked_at IS NULL",
                           (service_id,)).fetchone()
    return row["id"] if row else None


def test_acl02_and_acl07_sales_sees_only_owned_services(world):
    mine = sales.list_my_services(world["wang"])
    assert mine["total"] == 1
    item = mine["items"][0]
    assert item["id"] == world["wang_service"]
    assert item["customer_name"] == "示例客户"
    assert item["monitoring_status"] == "not_configured"
    for hidden in ("tenant_id", "description", "created_by", "configuration_version"):
        assert hidden not in item
    # Search cannot widen the predicate; totals are counted after the ACL.
    assert sales.list_my_services(world["wang"], search="MPLS")["total"] == 1
    assert sales.list_my_services(world["wang"], search="未分配")["total"] == 0
    # Replacing the id in the URL gives "not found", never someone else's data.
    for other in (world["li_service"], world["unassigned"], "does-not-exist"):
        with pytest.raises(HTTPException) as error:
            sales.get_my_service(world["wang"], other)
        assert error.value.status_code == 404


def test_customer_list_for_sales_is_limited_to_owned_services(world):
    assert [c["name"] for c in sales.list_customers(world["wang"], manager=False)["items"]] == ["示例客户"]
    assert sales.list_customers(world["li"], manager=False)["total"] == 0
    assert "contact_phone" not in sales.list_customers(world["wang"], manager=False)["items"][0]


def test_admin_list_shows_owner_and_filters(world, make_user):
    everything = sales.list_services_with_owner(ADMIN)
    assert everything["total"] == 3
    owners = {row["id"]: row["sales_user_id"] for row in everything["items"]}
    assert owners[world["wang_service"]] == world["wang"]["id"]
    assert owners[world["unassigned"]] is None
    unassigned = sales.list_services_with_owner(ADMIN, owner="unassigned")
    assert [row["id"] for row in unassigned["items"]] == [world["unassigned"]]
    assert sales.list_services_with_owner(ADMIN, owner="assigned")["total"] == 2
    assert sales.list_services_with_owner(ADMIN, search="wang_sales")["total"] == 1
    # sales options contain only active Sales accounts
    ids = {o["id"] for o in sales.sales_options(ADMIN)}
    assert ids == {world["wang"]["id"], world["li"]["id"]}


def test_acl04_transfer_moves_access_and_keeps_history(world):
    service = world["wang_service"]
    current = _active_id(service)
    with pytest.raises(HTTPException) as stale:
        sales.assign_sales_owner(ADMIN, service, sales_user_id=world["li"]["id"],
                                 expected_assignment_id="stale", reason="转交")
    assert stale.value.status_code == 409
    sales.assign_sales_owner(ADMIN, service, sales_user_id=world["li"]["id"],
                             expected_assignment_id=current, reason="王离岗转交李")
    with pytest.raises(HTTPException):
        sales.get_my_service(world["wang"], service)
    assert sales.get_my_service(world["li"], service)["id"] == service
    history = sales.assignment_history(ADMIN, service)
    assert [h["sales_user_id"] for h in history] == [world["li"]["id"], world["wang"]["id"]]
    assert history[1]["revoked_at"] is not None and history[1]["revoke_reason"] == "王离岗转交李"


def test_clearing_owner_hides_service(world):
    service = world["li_service"]
    sales.assign_sales_owner(ADMIN, service, sales_user_id=None, expected_assignment_id=_active_id(service),
                             reason="合同终止")
    assert sales.list_my_services(world["li"])["total"] == 0
    assert _active_id(service) is None


@pytest.mark.parametrize("profile", ["Change Requester", "Business Staff"])
def test_only_active_sales_accounts_can_own(world, make_user, profile):
    other = _sales_user(make_user, f"not_sales_{profile.split()[0].lower()}", profile)
    with pytest.raises(HTTPException) as error:
        sales.assign_sales_owner(ADMIN, world["unassigned"], sales_user_id=other["id"],
                                 expected_assignment_id=None, reason="x")
    assert error.value.status_code == 422


def test_disabled_owner_loses_access_and_is_listed_for_handover(world):
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (world["wang"]["id"],))
        conn.commit()
    assert sales.list_my_services(world["wang"])["total"] == 0
    pending = sales.services_pending_handover(ADMIN)
    assert [p["id"] for p in pending] == [world["wang_service"]]


def test_assignment_history_is_append_only(world):
    assignment = _active_id(world["wang_service"])
    with get_db_connection() as conn:
        with pytest.raises(Exception):
            conn.execute("DELETE FROM wan_service_sales_assignments WHERE id = ?", (assignment,))
        conn.rollback()
        with pytest.raises(Exception):
            conn.execute("UPDATE wan_service_sales_assignments SET sales_user_id = ? WHERE id = ?",
                         (world["li"]["id"], assignment))
        conn.rollback()
        # A second active owner for the same service is rejected by the partial unique index.
        with pytest.raises(Exception):
            conn.execute(
                "INSERT INTO wan_service_sales_assignments (id, tenant_id, service_id, sales_user_id, assigned_by) "
                "VALUES ('dup', ?, ?, ?, 'x')", (TENANT, world["wang_service"], world["li"]["id"]))
        conn.rollback()


def test_http_sales_flow_and_feature_switch(world):
    from main import app

    token = "tok-wang-pr03"
    users._store_session(token, {"id": world["wang"]["id"], "username": "wang_sales", "role": "Viewer"})
    users.invalidate_session_cache(clear_all=True)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/business/my-services", headers=headers).status_code == 403  # switch off
    sales.set_business_ops_enabled(True, actor=ADMIN)
    response = client.get("/api/business/my-services", headers=headers)
    assert response.status_code == 200, response.text
    assert [i["id"] for i in response.json()["items"]] == [world["wang_service"]]
    assert client.get(f"/api/business/my-services/{world['li_service']}", headers=headers).status_code == 404
    # Management routes stay closed to sales even though the router is allow-listed.
    assert client.get("/api/business/sales-options", headers=headers).status_code == 403
    assert client.put(f"/api/business/services/{world['wang_service']}/sales-assignment", headers=headers,
                      json={"sales_user_id": world["wang"]["id"], "reason": "x"}).status_code == 403
    # Operations views remain closed (ACL-05: no shared-link / device data).
    assert client.get("/api/monitoring/wan-services", headers=headers).status_code == 403
