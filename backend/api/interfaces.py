from fastapi import APIRouter, HTTPException, Query, Body, Depends
from typing import Optional, List
from database import get_db_connection
from repository.inventory_repository import InventoryRepository
from domain.models import Interface
from core.rbac import require_role
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate, enforce_loaded_resource
import logging
_logger = logging.getLogger(__name__)
router = APIRouter()

def _require_auth_user(user) -> dict:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    return user

def _build_device_scope_filter(conn, user, action: str = 'view') -> tuple[str, tuple]:
    auth_user = _require_auth_user(user)
    scope = allowed_resource_scope(conn, auth_user, 'asset', action)
    clauses, params = [], []
    dev_sql, dev_params = device_scope_predicate(scope, device_alias='d')
    if dev_sql:
        clauses.append(dev_sql)
        params.extend(dev_params)
    if scope.tenant_id:
        clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
        params.append(scope.tenant_id)
    return ' AND '.join(clauses), tuple(params)

def _load_and_enforce_device(conn, user, device_id: str, action: str = 'view', *, allow_missing: bool = False) -> dict | None:
    auth_user = _require_auth_user(user)
    row = conn.execute(
        """SELECT d.id AS device_id, d.asset_id, d.device_group_id, d.tenant_id,
                  COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id,
                  COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id
           FROM devices d
           LEFT JOIN physical_assets pa ON pa.id = d.asset_id
           LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
           WHERE d.id = ?""",
        (device_id,),
    ).fetchone()
    if row is None:
        if allow_missing:
            return None
        raise HTTPException(status_code=404, detail="Device not found")
    record = dict(row)
    enforce_loaded_resource(auth_user, record, 'asset', action, conn=conn)
    return record

def _enforce_interface_scope(conn, user, interface_id: str, action: str = 'view') -> dict:
    auth_user = _require_auth_user(user)
    row = conn.execute(
        """SELECT i.id AS interface_id, d.id AS device_id, d.asset_id, d.device_group_id, d.tenant_id,
                  COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id,
                  COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id
           FROM interfaces i
           JOIN devices d ON d.id = i.device_id
           LEFT JOIN physical_assets pa ON pa.id = d.asset_id
           LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
           WHERE i.id = ?""",
        (interface_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Interface not found")
    record = dict(row)
    enforce_loaded_resource(auth_user, record, 'asset', action, conn=conn)
    return record

@router.get('/interfaces')
def api_list_interfaces(
    device_id: Optional[str] = Query(default=None),
    page: Optional[int] = Query(default=None, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    _user=require_role('Viewer'),
):
    """List interfaces with optional device filter and pagination via Repository."""
    conn = get_db_connection()
    try:
        scope_sql, scope_params = _build_device_scope_filter(conn, _user, 'view')
        if device_id:
            dev_row = _load_and_enforce_device(conn, _user, device_id, 'view', allow_missing=True)
            if dev_row is None:
                if page is None:
                    return []
                return {"items": [], "total": 0, "page": page, "page_size": page_size, "total_pages": 1}
        repo = InventoryRepository(conn)
        if page is None:
            interfaces = repo.list_interfaces(device_id, scope_sql=scope_sql, scope_params=scope_params)
            return [item.__dict__ for item in interfaces]
        total = repo.count_interfaces(device_id, scope_sql=scope_sql, scope_params=scope_params)
        offset = (page - 1) * page_size
        interfaces = repo.list_interfaces(
            device_id, scope_sql=scope_sql, scope_params=scope_params, limit=page_size, offset=offset,
        )
        return {
            "items": [item.__dict__ for item in interfaces],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, -(-total // page_size)),
        }
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to list interfaces: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()

@router.get('/devices/{device_id}/interfaces')
def api_get_device_interfaces(device_id: str, _user=require_role('Viewer')):
    """Get interfaces belonging to a specific device via Repository."""
    conn = get_db_connection()
    try:
        _load_and_enforce_device(conn, _user, device_id, 'view')
        repo = InventoryRepository(conn)
        interfaces = repo.list_interfaces(device_id)
        return [item.__dict__ for item in interfaces]
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to get device {device_id} interfaces: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()

@router.get('/inventory/summary')
def api_get_inventory_summary(_user=require_role('Viewer')):
    """Get scoped inventory summary counters (devices, interfaces, status, CRC errors)."""
    conn = get_db_connection()
    try:
        scope_sql, scope_params = _build_device_scope_filter(conn, _user, 'view')
        repo = InventoryRepository(conn)
        return repo.get_inventory_summary(scope_sql=scope_sql, scope_params=scope_params)
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to get inventory summary: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()

@router.post('/inventory/resync')
def api_trigger_inventory_resync(device_id: str = Body(..., embed=True), _user=require_role('Operator')):
    """Trigger immediate baseline inventory synchronization for a target device (stub)."""
    conn = get_db_connection()
    try:
        _load_and_enforce_device(conn, _user, device_id, 'update')
    finally:
        conn.close()
    _logger.info(f"Inventory resync triggered for device: {device_id} by {_user.get('username')}")
    return {"success": True, "message": f"Inventory baseline resync scheduled/started for device: {device_id}", "device_id": device_id}

@router.get('/interfaces/{interface_id:path}/timelines/status')
def api_interface_status_timeline(interface_id: str, limit: int = Query(default=50, ge=1, le=500), _user=require_role('Viewer')):
    """Get status timeline history for an interface via Repository."""
    conn = get_db_connection()
    try:
        _enforce_interface_scope(conn, _user, interface_id, 'view')
        repo = InventoryRepository(conn)
        return repo.get_status_timeline(interface_id, limit)
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to get status timeline for {interface_id}: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()

@router.get('/interfaces/{interface_id:path}/timelines/statistics')
def api_interface_statistics_timeline(interface_id: str, limit: int = Query(default=50, ge=1, le=500), _user=require_role('Viewer')):
    """Get bandwidth and traffic statistics timeline history for an interface via Repository."""
    conn = get_db_connection()
    try:
        _enforce_interface_scope(conn, _user, interface_id, 'view')
        repo = InventoryRepository(conn)
        return repo.get_statistics_timeline(interface_id, limit)
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to get statistics timeline for {interface_id}: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()

@router.get('/interfaces/{interface_id:path}/timelines/optical')
def api_interface_optical_timeline(interface_id: str, limit: int = Query(default=50, ge=1, le=500), _user=require_role('Viewer')):
    """Get transceiver optical metrics timeline history for an interface via Repository."""
    conn = get_db_connection()
    try:
        _enforce_interface_scope(conn, _user, interface_id, 'view')
        repo = InventoryRepository(conn)
        return repo.get_optical_timeline(interface_id, limit)
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to get optical timeline for {interface_id}: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()

@router.get('/interfaces/{interface_id:path}')
def api_get_interface(interface_id: str, _user=require_role('Viewer')):
    """Get details of a single interface via Repository."""
    conn = get_db_connection()
    try:
        _enforce_interface_scope(conn, _user, interface_id, 'view')
        repo = InventoryRepository(conn)
        interface = repo.get_interface(interface_id)
        if not interface:
            raise HTTPException(status_code=404, detail="Interface not found")
        return interface.__dict__
    except HTTPException:
        raise
    except Exception as exc:
        _logger.error(f"Failed to get interface {interface_id}: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database lookup failed")
    finally:
        conn.close()
