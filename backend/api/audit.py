from fastapi import APIRouter, HTTPException, Query

from core.rbac import is_global_administrator, require_role
from core.tenant_policy import tenant_scope_for_user
from services.audit_service import get_audit_event, list_audit_events

router = APIRouter()


def _audit_scope(user: dict) -> dict:
    """Global administrators see everything, including system/unknown rows.

    When tenant isolation is enabled a tenant administrator only sees its own
    tenant; historical rows without a provable tenant stay hidden from them.
    """
    tenant_id = tenant_scope_for_user(user)
    if tenant_id is None or is_global_administrator(user):
        return {"tenant_id": None, "include_system": True}
    return {"tenant_id": tenant_id, "include_system": False}


@router.get('/audit/events')
def read_audit_events(
    category: str = Query(default='all', max_length=32),
    severity: str = Query(default='all', max_length=16),
    status: str = Query(default='all', max_length=16),
    time_range: str = Query(default='all', max_length=8),
    search: str = Query(default='', max_length=200),
    source_ip: str = Query(default='', max_length=64),
    actor: str = Query(default='', max_length=128),
    event_type: str = Query(default='', max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    user=require_role('Administrator'),
):
    return list_audit_events(
        category=category,
        severity=severity,
        status=status,
        time_range=time_range,
        search=search,
        source_ip=source_ip,
        actor=actor,
        event_type=event_type,
        page=page,
        page_size=page_size,
        **_audit_scope(user),
    )


@router.get('/audit/events/{event_id}')
def read_audit_event(event_id: str, user=require_role('Administrator')):
    item = get_audit_event(event_id, **_audit_scope(user))
    if not item:
        raise HTTPException(status_code=404, detail='Audit event not found')
    return item
