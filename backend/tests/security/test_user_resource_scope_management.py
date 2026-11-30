from __future__ import annotations

import asyncio
import uuid

from starlette.requests import Request


def _seed_scope_test_users(conn, make_user):
    suffix = uuid.uuid4().hex[:8]
    admin = make_user(f"scope-admin-{suffix}", role="Administrator")
    target = make_user(f"scope-viewer-{suffix}", role="Viewer", tenant_id="tenant-default")
    conn.execute(
        "UPDATE users SET role_profile = 'Change Requester', scope_mode = 'restricted' WHERE id = ?",
        (target["user_id"],),
    )
    conn.execute(
        "INSERT INTO sites (id, site_code, site_name, tenant_id, status) VALUES (?, ?, ?, ?, ?)",
        (f"site-{suffix}", f"S-{suffix}", f"Scope Site {suffix}", "tenant-default", "active"),
    )
    conn.execute(
        """INSERT INTO user_resource_scopes
           (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
           VALUES (?, ?, 'asset', 'tenant', 'tenant-default', '[\"view\"]', '2026-11-29T00:00:00Z')""",
        (f"asset-scope-{suffix}", target["user_id"]),
    )
    conn.execute(
        """INSERT INTO user_resource_scopes
           (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
           VALUES (?, ?, 'pam', 'tenant', 'tenant-default', '[\"view\",\"create_change\"]', '2026-11-29T00:00:00Z')""",
        (f"pam-scope-{suffix}", target["user_id"]),
    )
    conn.commit()
    return admin, target, f"site-{suffix}"


def test_scope_management_routes_are_mounted_and_preserve_other_resource_scopes(isolated_db, make_user):
    from api.access_scopes import ScopeItem, ScopeReplace, read_user_resource_scopes, update_user_resource_scopes
    from database import get_db_connection
    from main import app

    scope_path = "/api/users/{user_id}/resource-scopes"
    assert set(app.openapi()["paths"][scope_path]) >= {"get", "put"}

    conn = get_db_connection()
    try:
        admin, target, site_id = _seed_scope_test_users(conn, make_user)
    finally:
        conn.close()

    actor = {
        "id": admin["user_id"], "user_id": admin["user_id"],
        "username": admin["username"], "role": "Administrator", "tenant_id": "",
    }
    response = update_user_resource_scopes(
        target["user_id"],
        ScopeReplace(scopes=[
            ScopeItem(resource_type="asset", scope_type="site", scope_id=site_id, actions=["view"]),
            ScopeItem(resource_type="pam", scope_type="tenant", scope_id="tenant-default", actions=["view", "create_change"]),
        ]),
        user=actor,
    )
    readback = read_user_resource_scopes(target["user_id"], user=actor)

    assert response["items"]
    assert readback["target"] == {
        "id": target["user_id"],
        "username": target["username"],
        "tenant_id": "tenant-default",
        "scope_mode": "restricted",
    }
    assert any(
        item["resource_type"] == "asset" and item["scope_type"] == "site" and item["scope_id"] == site_id
        and item["actions"] == ["view"]
        for item in readback["items"]
    )
    assert any(
        item["resource_type"] == "pam" and item["actions"] == ["create_change", "view"]
        for item in readback["items"]
    )


def test_editing_viewer_profile_fields_does_not_reset_custom_resource_scopes(isolated_db, make_user, monkeypatch):
    from api import users
    from database import get_db_connection

    conn = get_db_connection()
    try:
        admin, target, site_id = _seed_scope_test_users(conn, make_user)
        conn.execute(
            "DELETE FROM user_resource_scopes WHERE user_id = ? AND resource_type = 'asset'",
            (target["user_id"],),
        )
        conn.execute(
            """INSERT INTO user_resource_scopes
               (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
               VALUES (?, ?, 'asset', 'site', ?, '[\"view\"]', '2026-11-29T00:00:00Z')""",
            (f"custom-asset-{uuid.uuid4().hex[:8]}", target["user_id"], site_id),
        )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(users, "log_audit_event", lambda **_kwargs: None)
    monkeypatch.setattr(users, "invalidate_session_cache", lambda **_kwargs: None)
    request = Request({
        "type": "http", "method": "PUT", "path": f"/api/users/{target['user_id']}",
        "headers": [], "client": ("127.0.0.1", 12345),
    })
    session = {
        "id": admin["user_id"], "user_id": admin["user_id"],
        "username": admin["username"], "role": "Administrator", "tenant_id": "tenant-default",
    }
    asyncio.run(users._update_user_record(
        target["user_id"], request,
        {"username": target["username"], "role": "Viewer", "group_name": "", "change_groups": []},
        session, "admin-session-token",
    ))

    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT resource_type, scope_type, scope_id, actions_json FROM user_resource_scopes WHERE user_id = ? ORDER BY resource_type",
            (target["user_id"],),
        ).fetchall()
        mode = conn.execute("SELECT scope_mode FROM users WHERE id = ?", (target["user_id"],)).fetchone()["scope_mode"]
    finally:
        conn.close()

    assert mode == "restricted"
    assert any(row["resource_type"] == "asset" and row["scope_type"] == "site" and row["scope_id"] == site_id for row in rows)
    assert any(row["resource_type"] == "pam" and row["scope_type"] == "tenant" for row in rows)

    operator = make_user(f"scope-operator-{uuid.uuid4().hex[:8]}", role="Operator", tenant_id="tenant-default")
    conn = get_db_connection()
    try:
        conn.execute(
            "UPDATE users SET role_profile = 'Automation Operator', scope_mode = 'restricted' WHERE id = ?",
            (operator["user_id"],),
        )
        conn.execute(
            """INSERT INTO user_resource_scopes
               (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
               VALUES (?, ?, 'asset', 'site', ?, '[\"view\"]', '2026-11-29T00:00:00Z')""",
            (f"operator-asset-{uuid.uuid4().hex[:8]}", operator["user_id"], site_id),
        )
        conn.commit()
    finally:
        conn.close()

    asyncio.run(users._update_user_record(
        operator["user_id"], request,
        {"username": operator["username"], "role": "Operator", "role_profile": "", "group_name": "", "change_groups": []},
        session, "admin-session-token",
    ))
    conn = get_db_connection()
    try:
        operator_row = conn.execute(
            "SELECT role, role_profile, scope_mode FROM users WHERE id = ?",
            (operator["user_id"],),
        ).fetchone()
        operator_scope = conn.execute(
            "SELECT scope_id FROM user_resource_scopes WHERE user_id = ? AND resource_type = 'asset' AND scope_type = 'site'",
            (operator["user_id"],),
        ).fetchone()
    finally:
        conn.close()
    assert operator_row["role"] == "Operator"
    assert operator_row["role_profile"] == "Automation Operator"
    assert operator_row["scope_mode"] == "restricted"
    assert operator_scope["scope_id"] == site_id
