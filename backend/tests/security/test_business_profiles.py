"""PR02: restricted business profiles (ACL-01, ACL-03, ACL-06, ACL-08)."""
from __future__ import annotations

import asyncio
import re

import pytest
from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api import users
from core import api_security, rbac
from database import get_db_connection


def _set_profile(user_id: str, profile: str) -> None:
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE users SET role = 'Viewer', role_profile = ?, scope_mode = 'restricted' WHERE id = ?",
            (profile, user_id),
        )
        conn.execute("DELETE FROM user_resource_scopes WHERE user_id = ?", (user_id,))
        conn.commit()


def _login_as(make_user, username: str, profile: str) -> str:
    created = make_user(username, role="Viewer")
    _set_profile(created["user_id"], profile)
    token = f"tok-{username}"
    users._store_session(token, {"id": created["user_id"], "username": username, "role": "Viewer"})
    users.invalidate_session_cache(clear_all=True)
    return token


def _admin_request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/api/users", "headers": [],
                    "client": ("203.0.113.1", 1), "query_string": b""})


@pytest.fixture()
def as_admin(monkeypatch):
    admin = {"id": "admin-1", "user_id": "admin-1", "username": "root", "role": "Administrator", "tenant_id": ""}
    monkeypatch.setattr(users, "_require_user_administrator", lambda _request: admin)
    monkeypatch.setattr(users, "log_audit_event", lambda **_e: "evt")
    return admin


def _create(payload: dict) -> dict:
    base = {"password": "Str0ng!Passw0rd#", "display_name": "测试用户", "phone": "13800138000",
            "email": "tester@example.com"}
    return asyncio.run(users.create_user(_admin_request(), {**base, **payload}))


def _row(username: str) -> dict:
    with get_db_connection() as conn:
        return dict(conn.execute(
            "SELECT role, role_profile, scope_mode, change_groups_json, ai_copilot_enabled FROM users WHERE username = ?",
            (username,),
        ).fetchone())


def test_acl01_admin_can_create_sales_and_business_staff(isolated_db, as_admin):
    _create({"username": "wang_sales", "role": "Viewer", "role_profile": "Sales",
             "change_groups": ["final_approver"], "ai_copilot_enabled": True})
    row = _row("wang_sales")
    assert (row["role"], row["role_profile"], row["scope_mode"]) == ("Viewer", "Sales", "restricted")
    assert row["change_groups_json"] in ("[]", None)
    assert not row["ai_copilot_enabled"]

    _create({"username": "biz_staff", "role": "Viewer", "role_profile": "Business Staff"})
    assert _row("biz_staff")["role_profile"] == "Business Staff"

    # Default for a Viewer is still the ordinary requester account.
    _create({"username": "plain_user", "role": "Viewer"})
    assert _row("plain_user")["role_profile"] == "Change Requester"


@pytest.mark.parametrize("payload", [
    {"role": "Viewer", "role_profile": "Release Manager"},
    {"role": "Viewer", "role_profile": "System Administrator"},
    {"role": "Operator", "role_profile": "Sales"},
])
def test_acl01_forged_profiles_are_rejected(isolated_db, as_admin, payload):
    with pytest.raises(HTTPException) as error:
        _create({"username": "forged", **payload})
    assert error.value.status_code == 400


def test_acl06_business_profiles_have_no_asset_or_execution_rights():
    sales = {"id": "s", "role": "Viewer", "role_profile": "Sales", "scope_mode": "restricted"}
    assert rbac.resource_action_allowed(sales, "business_request", "create")
    for resource, action in (("asset", "view"), ("wan_link", "view"), ("command", "execute"),
                             ("change_order", "approve"), ("pam", "view"), ("audit", "view")):
        assert not rbac.resource_action_allowed(sales, resource, action)
    # Unknown Viewer profiles still fail closed.
    assert not rbac.resource_action_allowed(
        {"id": "x", "role": "Viewer", "role_profile": "Release Manager"}, "change_order", "view")


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "probe", path)


def _api_operations(app) -> list[tuple[str, str]]:
    """Every documented ``/api`` operation (newer FastAPI nests included routers)."""
    operations = []
    for path, methods in app.openapi().get("paths", {}).items():
        if not path.startswith("/api/"):
            continue
        for method in methods:
            operations.append((method.upper(), path))
    return operations


def test_acl08_sales_reaches_only_the_business_allow_list(make_user):
    from main import app

    token = _login_as(make_user, "scan_sales", "Sales")
    client = TestClient(app)
    leaked = []
    checked = 0
    for method, path in _api_operations(app):
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            continue
        if (method, path) in api_security.PUBLIC_ROUTES or (method, path) in api_security.BUSINESS_PROFILE_ROUTES:
            continue
        checked += 1
        response = client.request(method, _concrete(path), json={}, headers={"Authorization": f"Bearer {token}"})
        if response.status_code != 403:
            leaked.append((method, path, response.status_code))
    assert checked > 100
    assert leaked == []


@pytest.mark.parametrize("path", ["/api/audit/events", "/api/devices", "/api/grafana/auth",
                                  "/api/monitoring/wan-services", "/api/users"])
def test_acl03_sales_is_denied_sensitive_reads(make_user, path):
    from main import app

    token = _login_as(make_user, f"deny_{abs(hash(path)) % 10000}", "Sales")
    response = TestClient(app).get(path, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403


def test_sales_keeps_self_service_session(make_user):
    from main import app

    token = _login_as(make_user, "self_sales", "Sales")
    response = TestClient(app).get("/api/session", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text


def test_ordinary_viewer_is_not_affected(make_user):
    """Change Requester accounts keep their existing (non-business) access path."""
    from main import app

    created = make_user("plain_viewer", role="Viewer")
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET role_profile = 'Change Requester' WHERE id = ?", (created["user_id"],))
        conn.commit()
    users._store_session("tok-plain", {"id": created["user_id"], "username": "plain_viewer", "role": "Viewer"})
    users.invalidate_session_cache(clear_all=True)
    response = TestClient(app).get("/api/notifications", headers={"Authorization": "Bearer tok-plain"})
    assert response.status_code != 403
