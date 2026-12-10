"""
RBAC (Role-Based Access Control) middleware and dependencies.

Roles:
  - Administrator: Full access to all endpoints
  - Operator: Can execute commands, manage devices, run playbooks
  - Viewer: Read-only access to all data

Usage in API routes:
  from core.rbac import require_role
  @router.post("/devices")
  def create_device(user=Depends(require_role("Operator"))):
      ...
"""

import json
import logging
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_scope_for_user
from fastapi import Request, HTTPException, Depends

logger = logging.getLogger(__name__)

# Role hierarchy: higher includes all lower permissions
ROLE_HIERARCHY = {
    'Administrator': 3,
    'Operator': 2,
    'Viewer': 1,
}

# Map HTTP methods to minimum required role
METHOD_ROLE_MAP = {
    'GET': 'Viewer',
    'HEAD': 'Viewer',
    'OPTIONS': 'Viewer',
    'POST': 'Operator',
    'PUT': 'Operator',
    'DELETE': 'Administrator',
}

# Endpoints that require Administrator regardless of method
ADMIN_ONLY_PATHS = {
    '/api/users',
}

RESOURCE_ACTION_CATALOG = {
    'rack': {'read', 'view', 'create', 'update', 'delete'},
    'wan_link': {'read', 'view', 'create', 'update', 'archive', 'test'},
    'asset': {'read', 'view', 'create', 'update', 'delete', 'verify', 'import'},
    'platform': {'view', 'create', 'update', 'delete', 'edit_draft', 'submit', 'approve', 'publish', 'rollback', 'bind_device'},
    'knowledge_source': {'read', 'view', 'create', 'update', 'delete', 'validate', 'enable', 'disable'},
    'knowledge_uat': {'read', 'view', 'sign'},
    # Import jobs are a separate control-plane resource.  Keeping these
    # actions distinct from source CRUD prevents a source editor from silently
    # cancelling or replaying a tenant's ingestion work.
    'knowledge_import': {'read', 'view', 'create', 'manage', 'cancel', 'retry'},
    'knowledge_catalog': {'read', 'view', 'create', 'update', 'delete', 'resolve', 'review', 'import', 'rollback'},
    'knowledge_collection': {'read', 'view', 'create', 'update', 'archive'},
    'command': {'view', 'edit_draft', 'test', 'execute'},
    'script': {'view', 'create', 'edit_draft', 'submit', 'approve', 'publish', 'execute', 'delete'},
    'scheduled_job': {'view', 'create', 'update', 'enable', 'disable', 'delete', 'execute'},
    'change_order': {'view', 'create', 'update', 'submit', 'approve', 'implement', 'cancel', 'delete'},
    'incident_ticket': {
        'view', 'create', 'assign', 'claim', 'start', 'request_confirmation',
        'confirm_close', 'cancel', 'merge', 'link_change_order', 'manage_groups',
    },
    'service_catalog': {'view', 'create', 'publish', 'manage_calendar', 'manage_sla'},
    'service_request': {
        'view', 'create', 'assign', 'claim', 'approve', 'reject', 'acknowledge', 'start',
        'wait_external', 'resume', 'deliver', 'confirm_complete', 'return', 'cancel', 'link_change_order',
    },
    'credential': {'view', 'create', 'update', 'rotate', 'use', 'delete'},
    'user': {'view', 'create', 'update', 'delete', 'manage_scopes'},
    'pam': {'view', 'request_approval', 'approve', 'create_change', 'intervene'},
    'textfsm': {'view', 'create', 'edit_draft', 'delete', 'test', 'submit', 'approve', 'publish', 'rollback', 'deprecate'},
    'sample_output': {'upload', 'view', 'delete'},
    'playbook': {'view', 'create', 'edit_draft', 'test', 'submit', 'approve', 'publish', 'execute', 'schedule', 'rollback'},
    # Sales/service-delivery vocabulary (task book v1.1, PR02).  Object scope
    # (ownership, current workflow step) is still checked by the business
    # services; these names only describe what a profile may attempt.
    'audit': {'view', 'export'},
    'business_service': {'view', 'assign_owner', 'manage'},
    'customer': {'view', 'manage'},
    'business_request': {'create', 'view', 'withdraw', 'submit_step', 'approve_step', 'assign_step', 'publish', 'archive'},
    'probe_target': {'view', 'manage', 'approve_target'},
}

# Named role profiles are persisted on users by migration m0093. The legacy
# Administrator/Operator/Viewer role remains as the coarse HTTP role so old
# sessions and installations continue to work while resource actions use the
# narrower profile when one is assigned.
RECOMMENDED_ROLE_PROFILES = {
    # Standard account type for a non-administrator.  It may open and read
    # change requests in its tenant, but it cannot execute commands, approve,
    # intervene in PAM sessions, or operate automation jobs.
    'Change Requester': {
        'pam': {'view', 'create_change'},
        'change_order': {'view', 'create', 'update'},
        'asset': {'view'},
        # Requesters may open and close only tickets they own; claiming stays
        # a responder action and is not granted to the viewer-class profile.
        'incident_ticket': {'view', 'create', 'confirm_close', 'cancel', 'link_change_order'},
        'service_request': {'view', 'create', 'confirm_complete', 'cancel', 'link_change_order'},
        'service_catalog': {'view'},
    },
    # Restricted business accounts.  Both stay on the coarse Viewer role,
    # get no asset/WAN/device scope, and may only reach the business API
    # allow-list in core.api_security.
    'Sales': {
        'business_service': {'view'},
        'customer': {'view'},
        'business_request': {'create', 'view', 'withdraw'},
    },
    'Business Staff': {
        'business_service': {'view'},
        'customer': {'view'},
        'business_request': {'view', 'submit_step', 'approve_step'},
    },
    'Service Desk Manager': {
        'incident_ticket': {'view', 'assign', 'claim', 'start', 'request_confirmation', 'confirm_close', 'cancel', 'link_change_order'},
        'service_request': {
            'view', 'create', 'assign', 'claim', 'approve', 'reject', 'acknowledge', 'start',
            'wait_external', 'resume', 'deliver', 'confirm_complete', 'return', 'cancel', 'link_change_order',
        },
        'service_catalog': {'view'},
    },
    'Platform Viewer': {
        'rack': {'read', 'view'},
        'asset': {'read', 'view'},
        'wan_link': {'read', 'view'},
        'platform': {'view'}, 'knowledge_source': {'read', 'view'}, 'knowledge_import': {'read', 'view'}, 'knowledge_catalog': {'read', 'view', 'resolve'}, 'knowledge_collection': {'read', 'view'}, 'command': {'view'}, 'textfsm': {'view'},
        'sample_output': {'view'}, 'playbook': {'view'}, 'knowledge_uat': {'read', 'view'},
    },
    'Template Developer': {
        'platform': {'view'}, 'command': {'view', 'test'},
        'script': {'view', 'create', 'edit_draft', 'submit'},
        'textfsm': {'view', 'create', 'edit_draft', 'delete', 'test', 'submit'},
        'sample_output': {'upload', 'view', 'delete'}, 'playbook': {'view'},
    },
    'Platform Maintainer': {
        'rack': {'read', 'view', 'create', 'update', 'delete'},
        'asset': {'read', 'view', 'create', 'update', 'delete', 'verify', 'import'},
        'wan_link': {'read', 'view', 'create', 'update', 'archive', 'test'},
        'platform': {'view', 'create', 'update', 'delete', 'edit_draft', 'submit', 'bind_device'},
        'knowledge_source': {'read', 'view', 'create', 'update', 'delete', 'validate', 'enable', 'disable'},
        'knowledge_import': {'read', 'view', 'create', 'manage', 'cancel', 'retry'},
        'knowledge_catalog': {'read', 'view', 'create', 'update', 'delete', 'resolve', 'review', 'import', 'rollback'},
        'knowledge_collection': {'read', 'view', 'create', 'update', 'archive'},
        'command': {'view', 'edit_draft', 'test'}, 'textfsm': {'view'},
        'sample_output': {'view'}, 'playbook': {'view'}, 'knowledge_uat': {'read', 'view'},
    },
    'Playbook Author': {
        'platform': {'view'}, 'command': {'view', 'test'}, 'textfsm': {'view'},
        'sample_output': {'view'},
        'playbook': {'view', 'create', 'edit_draft', 'test', 'submit'},
    },
    'Release Manager': {
        'platform': {'view', 'approve', 'publish', 'rollback'},
        'script': {'view', 'approve', 'publish'},
        'command': {'view'}, 'textfsm': {'view', 'approve', 'publish', 'rollback', 'deprecate'},
        'pam': {'view', 'approve'},
        'sample_output': {'view'},
        'playbook': {'view', 'approve', 'publish', 'rollback'}, 'knowledge_uat': {'read', 'view', 'sign'},
    },
    'Scheduler Administrator': {
        'platform': {'view'}, 'command': {'view'}, 'textfsm': {'view'},
        'sample_output': {'view'}, 'playbook': {'view', 'schedule'},
    },
    'Automation Operator': {
        'platform': {'view'}, 'command': {'view', 'execute'}, 'textfsm': {'view'},
        'asset': {'view'},
        # Implementers need to open assigned change orders. Their device
        # execution remains bounded by explicit command resource scopes.
        'change_order': {'view'},
        'pam': {'view', 'request_approval', 'create_change', 'intervene'},
        'sample_output': {'view'}, 'playbook': {'view', 'execute'},
        'incident_ticket': {
            'view', 'create', 'assign', 'claim', 'start', 'request_confirmation',
            'cancel', 'merge', 'link_change_order',
        },
    },
    'System Administrator': {'*': {'*'}},
}


RESOURCE_ACTIONS = {
    'Administrator': {'*'},
    # Operator is the author/executor role.  The coarse legacy role cannot
    # approve changes; approval is granted only through an explicit role
    # profile such as Release Manager, preserving separation of duties.
    'Operator': {
        'read', 'view', 'create', 'update', 'edit_draft', 'submit',
        'bind_device', 'test', 'execute', 'upload', 'delete', 'manage', 'cancel', 'retry',
        'request_approval', 'create_change', 'intervene', 'archive',
        'assign', 'claim', 'start', 'request_confirmation', 'confirm_close', 'merge', 'link_change_order',
        'reject', 'acknowledge', 'wait_external', 'resume', 'deliver', 'confirm_complete', 'return',
        'reserve', 'allocate', 'release', 'export',
    },
    'Viewer': {'read', 'view'},
}


def permission_catalog() -> dict[str, list[str]]:
    """Return the stable resource/action vocabulary for UI and API clients."""
    return {resource: sorted(actions) for resource, actions in RESOURCE_ACTION_CATALOG.items()}


def _get_current_user(request: Request) -> dict | None:
    """Extract session user from Authorization header."""
    if getattr(request.state, "nexora_session_auth_checked", False):
        return getattr(request.state, "nexora_session_auth_user", None)

    from api.users import validate_session_token
    auth = request.headers.get('Authorization', '')
    token = auth.replace('Bearer ', '') if auth.startswith('Bearer ') else ''
    logger.debug("RBAC request path=%s auth_present=%s", request.url.path, bool(auth))
    if not token:
        logger.warning("No authentication token for path %s", request.url.path)
        request.state.nexora_session_auth_checked = True
        request.state.nexora_session_auth_user = None
        return None
    user = validate_session_token(token)
    request.state.nexora_session_auth_checked = True
    request.state.nexora_session_auth_user = user
    logger.debug("RBAC user validation path=%s user=%s", request.url.path, user.get('username') if user else 'none')
    return user


def require_role(minimum_role: str):
    """FastAPI dependency that enforces a minimum role level."""
    def dependency(request: Request):
        user = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required")
        user_level = ROLE_HIERARCHY.get(user.get('role', ''), 0)
        required_level = ROLE_HIERARCHY.get(minimum_role, 99)
        if user_level < required_level:
            logger.warning(
                f"RBAC denied: user={user.get('username')} role={user.get('role')} "
                f"needs={minimum_role} path={request.url.path}"
            )
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user
    return Depends(dependency)


def _profile_for_user(user: dict, *, conn=None) -> str:
    profile = str(user.get('role_profile') or '').strip()
    if profile:
        return profile
    user_id = str(user.get('id') or user.get('user_id') or '').strip()
    if not user_id:
        return ''
    try:
        if conn is not None:
            row = conn.execute('SELECT role_profile FROM users WHERE id = ?', (user_id,)).fetchone()
        else:
            from database import get_db_connection
            owned_conn = get_db_connection()
            try:
                row = owned_conn.execute('SELECT role_profile FROM users WHERE id = ?', (user_id,)).fetchone()
            finally:
                owned_conn.close()
        profile = str(row[0] or '').strip() if row else ''
        return profile
    except Exception:
        logger.warning('Role profile lookup unavailable; denying access', exc_info=True)
        return '__unavailable__'


# Profiles a Viewer-class account may hold.  Anything else on a Viewer fails
# closed (older forms allowed ordinary accounts to keep an execution profile).
BUSINESS_PROFILES = frozenset({'Sales', 'Business Staff'})
VIEWER_PROFILES = frozenset({'Change Requester'}) | BUSINESS_PROFILES
# Resources whose object scope is enforced by the business services themselves.
BUSINESS_RESOURCE_TYPES = frozenset({'business_service', 'customer', 'business_request'})


def is_business_profile_user(user: dict | None) -> bool:
    """Restricted business account: default-deny outside the business API."""
    if not isinstance(user, dict):
        return False
    return str(user.get('role_profile') or '').strip() in BUSINESS_PROFILES


def _action_allowed(user: dict, resource_type: str, action: str, *, conn=None) -> bool:
    profile = _profile_for_user(user, conn=conn)
    if user.get('role') == 'Viewer' and profile and profile not in VIEWER_PROFILES:
        return False
    if profile:
        permissions = RECOMMENDED_ROLE_PROFILES.get(profile, {})
        allowed = permissions.get(resource_type, set()) | permissions.get('*', set())
        return '*' in allowed or action in allowed
    allowed = RESOURCE_ACTIONS.get(user.get('role', ''), set())
    return '*' in allowed or action in allowed


def resource_action_allowed(user: dict, resource_type: str, action: str, *, conn=None) -> bool:
    """Expose the role/profile portion of resource authorization to filters.

    Object-level scope checks still belong to :func:`authorize_resource`.  A
    list endpoint, however, must build one SQL filter instead of opening a
    database connection for every returned row, so the RackVision scope
    service needs this small, read-only adapter.
    """

    return _action_allowed(user, resource_type, action, conn=conn)


def _scope_action_matches(actions: set[str], action: str) -> bool:
    """Match the read/view aliases used by older scope rows."""

    normalized = str(action or '').strip().lower()
    normalized_actions = {str(item).strip().lower() for item in actions}
    if '*' in normalized_actions or normalized in normalized_actions:
        return True
    if normalized == 'view':
        return 'read' in normalized_actions
    if normalized == 'read':
        return 'view' in normalized_actions
    return False


def authorize_resource(
    user: dict,
    resource_type: str,
    action: str,
    *,
    tenant_id: str | None = None,
    site_id: str | None = None,
    device_group_id: str | None = None,
    conn=None,
) -> bool:
    """Evaluate resource/action and optional tenant/site/device-group scope.

    Explicit rows in ``user_resource_scopes`` narrow access. Existing legacy
    users without scope rows retain role-compatible behavior. Accounts marked
    ``scope_mode=restricted`` must have an explicit matching scope; an empty
    scope list therefore means no resource access.
    """
    role = user.get('role', '')
    if not _action_allowed(user, resource_type, action, conn=conn):
        return False
    if resource_type in BUSINESS_RESOURCE_TYPES and is_business_profile_user(user):
        # Business accounts carry no site/device scope rows.  Their object
        # scope (ownership, current workflow step) is enforced inside the
        # business services' SQL, so the profile grant is the whole check.
        return True
    user_tenant = str(user.get('tenant_id') or '')
    effective_tenant_id = str(tenant_id) if tenant_id is not None and TENANT_ISOLATION_ENABLED else None
    system_admin = role == 'Administrator' and user.get('role_profile') == 'System Administrator'
    global_admin = role == 'Administrator' and (not user_tenant or system_admin)
    if effective_tenant_id is not None and not global_admin and not user_tenant:
        return False
    if user_tenant and effective_tenant_id is not None and user_tenant != effective_tenant_id and not system_admin:
        return False
    if global_admin:
        return True

    user_id = str(user.get('id') or user.get('user_id') or '')
    if not user_id:
        # Tenant-scoped and restricted decisions require a stable subject ID
        # so the explicit scope rows can be evaluated. Preserve only the
        # legacy, unscoped compatibility path for old internal callers.
        return effective_tenant_id is None and str(user.get('scope_mode') or 'legacy') != 'restricted'
    try:
        if conn is not None:
            rows = conn.execute(
                """SELECT scope_type, scope_id, actions_json
                   FROM user_resource_scopes
                   WHERE user_id = ? AND resource_type IN (?, '*')""",
                (user_id, resource_type),
            ).fetchall()
        else:
            from database import get_db_connection
            owned_conn = get_db_connection()
            try:
                rows = owned_conn.execute(
                    """SELECT scope_type, scope_id, actions_json
                       FROM user_resource_scopes
                       WHERE user_id = ? AND resource_type IN (?, '*')""",
                    (user_id, resource_type),
                ).fetchall()
            finally:
                owned_conn.close()
    except Exception:
        logger.warning("Resource scope lookup unavailable; denying access", exc_info=True)
        return False
    if not rows:
        return str(user.get('scope_mode') or 'legacy') != 'restricted'

    candidates = {
        'global': '',
        'tenant': str(effective_tenant_id or ''),
        'site': str(site_id or ''),
        'device_group': str(device_group_id or ''),
    }
    for row in rows:
        scope_type = row['scope_type']
        if scope_type not in candidates:
            continue
        if scope_type == 'tenant' and not TENANT_ISOLATION_ENABLED:
            # Tenant grants become organization-wide grants in single-org
            # mode; site and device-group grants remain object-specific.
            if not str(row['scope_id'] or '').strip():
                continue
        elif scope_type != 'global' and str(row['scope_id'] or '') != candidates[scope_type]:
            continue
        try:
            actions = set(json.loads(row['actions_json'] or '[]'))
        except Exception:
            actions = set()
        if _scope_action_matches(actions, action):
            return True
    return False


def enforce_resource_scope(user: dict, resource_type: str, action: str, *, conn=None, **scope) -> dict:
    if not authorize_resource(user, resource_type, action, conn=conn, **scope):
        logger.warning(
            "Resource authorization denied user=%s role=%s resource=%s action=%s scope=%s",
            user.get('username'), user.get('role'), resource_type, action, scope,
        )
        raise HTTPException(status_code=403, detail={
            'code': 'RESOURCE_SCOPE_DENIED',
            'message': 'Insufficient permission for this resource scope',
            'resource_type': resource_type,
            'action': action,
        })
    return user


def require_permission(resource_type: str, action: str):
    """FastAPI dependency for resource/action checks without object scope."""
    def dependency(request: Request):
        user = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required")
        return enforce_resource_scope(user, resource_type, action)
    return Depends(dependency)


def require_change_requester(request: Request):
    """Authorize creation/editing of a user's own tenant-scoped change order.

    A normal account is intentionally a Viewer at the HTTP layer. This
    narrowly scoped dependency permits the one create-change action that the
    requester workflow needs, without granting general POST/PUT execution.
    """
    user = _get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    tenant_id = tenant_scope_for_user(user)
    is_global_admin = (
        user.get('role') == 'Administrator'
        and (not tenant_id or user.get('role_profile') == 'System Administrator')
    )
    if TENANT_ISOLATION_ENABLED and not tenant_id and not is_global_admin:
        raise HTTPException(status_code=403, detail='A tenant assignment is required for change requests')
    return enforce_resource_scope(
        user,
        'pam',
        'create_change',
        tenant_id=tenant_id or None,
    )


def is_global_administrator(user: dict) -> bool:
    """Whether this account has the explicitly global admin boundary."""
    tenant_id = str(user.get('tenant_id') or '').strip()
    return user.get('role') == 'Administrator' and (
        not tenant_id or user.get('role_profile') == 'System Administrator'
    )


def require_admin(request: Request):
    """Shorthand dependency for Administrator-only endpoints."""
    return require_role("Administrator").dependency(request)


def require_operator(request: Request):
    """Shorthand dependency for Operator+ endpoints."""
    return require_role("Operator").dependency(request)
