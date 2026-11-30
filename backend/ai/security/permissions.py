"""
AI Platform Role-Based Access Control (RBAC) & Permission Helpers
"""

from __future__ import annotations

from typing import Dict, Set
from fastapi import Depends, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool
from core.rbac import _get_current_user

AI_PERMISSION_CODES = {
    "ai.view": "View AI Center & Analysis Dashboards",
    "ai.use": "Use Basic AI Features",
    "ai.command_explain": "Execute AI Command Explanation",
    "ai.config_analyze": "Execute AI Configuration Analysis",
    "ai.diff_analyze": "Execute AI Config Diff Analysis",
    "ai.alarm_analyze": "Execute AI Alarm Analysis",
    "ai.assistant": "Use AI Assistant / Chat",
    "ai.copilot.use": "Use the scoped read-only Copilot experience",
    "ai.provider.manage": "Manage AI Providers & API Keys",
    "ai.model.manage": "Manage AI Models & Model Routes",
    "ai.prompt.manage": "Manage AI Prompt Center & Templates",
    "ai.memory.manage": "Manage shared operations memories",
    "ai.knowledge.manage": "Manage AI Knowledge Base & RAG Documents",
    "ai.audit.view": "View AI security policy and run dry-run checks",
    "ai.usage.view": "View AI request audit logs, token usage and cost (all users)",
    "ai.agent.use": "Run read-only AI agents",
    "ai.security.manage": "Manage AI Security Gateway policy",
    "ai.security.events": "View and export AI Security events",
    "ai.security.incident": "Respond to AI Security incidents",
    "ai.copilot.feedback": "Submit Copilot feedback",
    "ai.diagnostics.run": "Run read-only network diagnostics",
}

# Role permissions mapping
ROLE_AI_PERMISSIONS: Dict[str, Set[str]] = {
    "Administrator": set(AI_PERMISSION_CODES.keys()),
    "Operator": {
        "ai.view", "ai.use", "ai.command_explain", "ai.config_analyze",
        "ai.diff_analyze", "ai.alarm_analyze", "ai.assistant", "ai.copilot.use", "ai.audit.view",
        "ai.agent.use", "ai.copilot.feedback", "ai.diagnostics.run",
    },
    "Viewer": {
        "ai.view", "ai.command_explain", "ai.config_analyze",
        "ai.diff_analyze", "ai.alarm_analyze"
    }
}


def ai_permissions_for_user(user: dict) -> set[str]:
    """Resolve role permissions plus the narrowly scoped Copilot account grant."""
    role = str(user.get("role") or "Viewer")
    if role == "Administrator":
        return {"*"}

    permissions = set(ROLE_AI_PERMISSIONS.get(role, set()))
    user_permissions = user.get("permissions")
    if isinstance(user_permissions, list):
        permissions.update(str(item) for item in user_permissions)

    if role == "Viewer" and user.get("ai_copilot_enabled") is True:
        permissions.update({"ai.copilot.use", "ai.copilot.feedback"})
    return permissions


def get_current_user(request: Request) -> dict:
    """Require an authenticated session, including in development."""
    user = _get_current_user(request)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    return user


def require_ai_permission(permission_code: str):
    """FastAPI Dependency for enforcing specific AI permission codes."""
    async def dependency(request: Request, user: dict = Depends(get_current_user)):
        if request is not None and permission_code in {"ai.copilot.use", "ai.copilot.feedback"}:
            authorization = str(request.headers.get("Authorization") or "")
            token = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
            if not token:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
            from api.users import validate_session_token_fresh

            fresh_user = await run_in_threadpool(validate_session_token_fresh, token)
            if not fresh_user:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
            user = fresh_user
            request.state.nexora_session_auth_checked = True
            request.state.nexora_session_auth_user = fresh_user

        allowed_perms = ai_permissions_for_user(user)
        if "*" in allowed_perms or permission_code in allowed_perms:
            return user

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"AI permission denied. Required permission: '{permission_code}' (role '{user.get('role', 'Viewer')}')"
        )
    return dependency
