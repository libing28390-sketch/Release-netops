from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from ai.security.permissions import ai_permissions_for_user, require_ai_permission


def _authorize(user: dict, permission: str) -> dict:
    dependency = require_ai_permission(permission)
    return asyncio.run(dependency(None, user=user))


def test_viewer_copilot_grant_is_limited_to_chat_and_feedback():
    viewer = {"role": "Viewer", "ai_copilot_enabled": True}
    permissions = ai_permissions_for_user(viewer)

    assert {"ai.copilot.use", "ai.copilot.feedback"} <= permissions
    assert _authorize(viewer, "ai.copilot.use") is viewer
    assert _authorize(viewer, "ai.copilot.feedback") is viewer
    for denied_permission in ("ai.assistant", "ai.agent.use", "ai.memory.manage", "ai.diagnostics.run"):
        with pytest.raises(HTTPException) as denied:
            _authorize(viewer, denied_permission)
        assert denied.value.status_code == 403

    with pytest.raises(HTTPException) as disabled:
        _authorize({"role": "Viewer", "ai_copilot_enabled": False}, "ai.copilot.use")
    assert disabled.value.status_code == 403


def test_account_grant_flows_to_session_and_can_be_revoked_without_widening_site_scope(
    isolated_db,
    make_user,
    monkeypatch,
):
    from ai.services import copilot_scope
    from api import users
    from database import get_db_connection

    real_validate_session_token = users.validate_session_token
    administrator = make_user("copilot-grant-admin", role="Administrator")
    actor = {
        **administrator,
        "id": administrator["user_id"],
        "user_id": administrator["user_id"],
        "role": "Administrator",
        "tenant_id": "",
    }
    monkeypatch.setattr(users, "validate_session_token", lambda token: actor if token == "copilot-grant-admin-token" else None)
    monkeypatch.setattr(users, "log_audit_event", lambda **_event: None)

    async def fake_hash(_password: str) -> str:
        return "test-only-hash"

    monkeypatch.setattr(users, "_hash_password", fake_hash)
    create_request = Request({
        "type": "http", "method": "POST", "path": "/api/users", "query_string": b"",
        "headers": [(b"authorization", b"Bearer copilot-grant-admin-token")],
        "client": ("127.0.0.1", 12345),
    })
    created = asyncio.run(users.create_user(create_request, {
        "username": f"copilot-viewer-{uuid.uuid4().hex[:8]}",
        "password": "Strong-Test!257",
        "role": "Viewer",
        "display_name": "Copilot Viewer",
        "phone": "+1 555 010 1234",
        "email": "copilot-viewer@example.test",
        "ai_copilot_enabled": True,
    }))
    assert created["ai_copilot_enabled"] is True
    monkeypatch.setattr(users, "validate_session_token", real_validate_session_token)

    token = f"copilot-viewer-session-{uuid.uuid4().hex}"
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO sessions (token, user_id, username, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (token, created["id"], created["username"], "Viewer", time.time()),
        )
        conn.execute(
            "DELETE FROM user_resource_scopes WHERE user_id = ? AND resource_type = 'asset'",
            (created["id"],),
        )
        conn.execute(
            """INSERT INTO user_resource_scopes
               (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
               VALUES (?, ?, 'asset', 'site', 'copilot-site-a', '[\"view\"]', '2026-11-29T00:00:00Z')""",
            (f"copilot-asset-{uuid.uuid4().hex[:8]}", created["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    viewer_session = users.validate_session_token(token)
    assert viewer_session["ai_copilot_enabled"] is True
    assert "ai.copilot.use" in ai_permissions_for_user(viewer_session)
    assert copilot_scope.resolve_scope(viewer_session).site_ids == ("copilot-site-a",)
    assert _authorize(viewer_session, "ai.copilot.use") is viewer_session
    with pytest.raises(HTTPException):
        _authorize(viewer_session, "ai.assistant")
    monkeypatch.setenv("SESSION_CACHE_TTL_SECONDS", "60")

    from ai.api import assistant as assistant_api
    from ai.api import chat_v1 as chat_v1_api
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from ai.services.conversation_service import append_message, create_conversation

    observed_scopes = []

    async def fake_chat(*_args, **_kwargs):
        observed_scopes.append(copilot_scope.current_scope().site_ids)
        return {"answer": "scoped test response", "intent": "asset_analysis", "citations": []}

    monkeypatch.setattr(assistant_api.ai_assistant_service, "chat", fake_chat)
    app = FastAPI()
    app.include_router(assistant_api.router, prefix="/api/ai")
    app.include_router(chat_v1_api.router)
    client = TestClient(app)
    chat_response = client.post(
        "/api/ai/assistant/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "我有权查看的华三交换机有多少台？", "history": []},
    )
    assert chat_response.status_code == 200, chat_response.text
    assert observed_scopes == [("copilot-site-a",)]

    tools_response = client.get(
        "/api/ai/assistant/tools",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert tools_response.status_code == 200
    assert tools_response.json()["mcp_endpoint"] is None
    mcp_response = client.post(
        "/api/ai/assistant/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp_response.status_code == 403

    active_scope = copilot_scope.resolve_scope(viewer_session)
    active_scope_hash = copilot_scope.scope_fingerprint(active_scope)
    conversation = create_conversation(
        tenant_id=str(viewer_session.get("tenant_id") or "tenant-default"),
        user_id=created["username"],
        title="Scope history test",
    )
    conversation_id = conversation["id"]
    tenant_id = str(viewer_session.get("tenant_id") or "tenant-default")
    append_message(
        conversation_id=conversation_id, tenant_id=tenant_id, user_id=created["username"],
        role="user", content="站点 B 的设备情况是什么？",
    )
    append_message(
        conversation_id=conversation_id, tenant_id=tenant_id, user_id=created["username"],
        role="assistant", content="站点 B 的旧答案包含设备 SW-B。",
        citations=[{"document": "Site B asset detail"}], authorization_scope_hash="b" * 64,
    )
    append_message(
        conversation_id=conversation_id, tenant_id=tenant_id, user_id=created["username"],
        role="user", content="站点 A 的设备情况是什么？",
    )
    append_message(
        conversation_id=conversation_id, tenant_id=tenant_id, user_id=created["username"],
        role="assistant", content="站点 A 当前有 1 台设备。",
        citations=[{"document": "Site A asset summary"}], authorization_scope_hash=active_scope_hash,
    )
    history_response = client.get(
        f"/api/v1/ai/conversations/{conversation_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert history_response.status_code == 200, history_response.text
    history_messages = history_response.json()["messages"]
    assert [message["role"] for message in history_messages] == ["user", "user", "assistant"]
    assert "站点 B 的旧答案" not in str(history_messages)
    assert all("Site B asset detail" not in str(message.get("citations")) for message in history_messages)
    assert "站点 A 当前有 1 台设备" in history_messages[-1]["content"]

    # Simulate another worker retaining its local session cache after this worker revokes the grant.
    assert users.validate_session_token(token)["ai_copilot_enabled"] is True
    monkeypatch.setattr(users, "invalidate_session_cache", lambda **_kwargs: None)

    admin_request = Request({
        "type": "http", "method": "PUT", "path": f"/api/users/{created['id']}", "query_string": b"",
        "headers": [], "client": ("127.0.0.1", 12345),
    })
    asyncio.run(users._update_user_record(
        created["id"], admin_request,
        {
            "username": created["username"], "role": "Viewer",
            "group_name": "", "change_groups": [], "ai_copilot_enabled": False,
        },
        actor, "copilot-grant-admin-token",
    ))

    stale_session = users.validate_session_token(token)
    assert stale_session["ai_copilot_enabled"] is True
    revoked_session = users.validate_session_token_fresh(token)
    assert revoked_session["ai_copilot_enabled"] is False
    assert copilot_scope.resolve_scope(revoked_session).site_ids == ("copilot-site-a",)
    with pytest.raises(HTTPException) as revoked:
        _authorize(revoked_session, "ai.copilot.use")
    assert revoked.value.status_code == 403
    revoked_response = client.post(
        "/api/ai/assistant/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "我有权查看的华三交换机有多少台？", "history": []},
    )
    assert revoked_response.status_code == 403

    self_request = Request({
        "type": "http", "method": "PUT", "path": "/api/users/me/profile", "query_string": b"",
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "client": ("127.0.0.1", 12345),
    })
    asyncio.run(users.update_own_profile(self_request, {"ai_copilot_enabled": True}))
    assert users.validate_session_token_fresh(token)["ai_copilot_enabled"] is False

    conn = get_db_connection()
    try:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()
    assert users.validate_session_token(token) is not None
    deleted_session_response = client.post(
        "/api/ai/assistant/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "我有权查看的华三交换机有多少台？", "history": []},
    )
    assert deleted_session_response.status_code == 401
