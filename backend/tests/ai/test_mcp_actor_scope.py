"""MCP handlers inherit the authenticated user's asset scope and actor."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ai.services import copilot_scope
import ai.mcp.registry as mcp_registry
from ai.mcp.registry import MCPToolDefinition, call_mcp_tool


@pytest.mark.asyncio
async def test_mcp_call_binds_actor_scope_for_scoped_read_handler(isolated_db, make_user, monkeypatch):
    from database import get_db_connection

    site_a = "mcp-site-a"
    actor = make_user("mcp-scoped-viewer", role="Viewer", tenant_id="tenant-default")
    with get_db_connection() as connection:
        connection.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_a, site_a, "MCP Site A"),
        )
        connection.execute(
            """INSERT INTO user_resource_scopes
               (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
               VALUES (?, ?, 'asset', 'site', ?, '[\"view\"]', ?)""",
            ("mcp-asset-scope", actor["user_id"], site_a, datetime.now(timezone.utc).isoformat()),
        )
        connection.commit()

    def inspect_scope(_args, _tenant_id, *, actor):
        scope = copilot_scope.current_scope()
        return {
            "actor_id": actor.get("id"),
            "actor_role": actor.get("role"),
            "site_ids": list(scope.site_ids or []) if scope else None,
        }

    definition = MCPToolDefinition(
        name="test_scoped_read",
        slash_command="/test-scope",
        title="test",
        description="test",
        hint="test",
        category="test",
        risk_level="read_only",
        prompt_template="test",
        input_schema={"type": "object"},
        handler=inspect_scope,
    )
    monkeypatch.setattr(mcp_registry, "_BUILTIN_TOOLS", [definition])

    result = await call_mcp_tool(
        "test_scoped_read", {}, tenant_id="tenant-default", actor=actor
    )

    assert result["actor_id"] == actor["user_id"]
    assert result["actor_role"] == "Viewer"
    assert result["site_ids"] == [site_a]
    assert copilot_scope.current_scope() is None


@pytest.mark.asyncio
async def test_mcp_ipam_handler_forwards_actor_to_prefix_authorization(isolated_db, make_user, monkeypatch):
    from ai.services import local_ops_queries

    user = make_user("mcp-ipam-viewer", role="Viewer", tenant_id="tenant-default")
    captured = {}

    def fake_query(_query, *, prefix_hint=None, actor=None):
        captured["prefix"] = prefix_hint
        captured["actor"] = actor
        return {"status": "empty", "matched_count": 0, "summary": "empty", "citations": []}

    monkeypatch.setattr(local_ops_queries, "query_ipam_prefix_usage", fake_query)
    result = await call_mcp_tool(
        "nexora_ipam_prefix",
        {"prefix": "10.10.0.0/24"},
        tenant_id="tenant-default",
        actor=user,
    )

    assert captured["prefix"] == "10.10.0.0/24"
    assert captured["actor"]["id"] == user["user_id"]
    assert captured["actor"]["role"] == "Viewer"
    assert result["status"] == "empty"
