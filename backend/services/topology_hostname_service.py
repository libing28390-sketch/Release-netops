"""SNMP sysName verification and safe topology hostname synchronization."""
from __future__ import annotations
import asyncio
import ipaddress
from typing import Any
from core.read_cache import invalidate_read_cache
from database import get_db_connection
from services.hostname_sync_service import ( clean_system_hostname,  schedule_monitoring_target_sync_if_hostname_changed,  sync_device_hostname_metadata,)
from services.snmp_collection_policy_service import ( SNMP_COLLECTION_TIMEOUT_SECONDS,  is_snmp_collection_enabled,)
SYS_NAME_OID = "1.3.6.1.2.1.1.5.0"
_VALID_PROTOCOL_STATUSES = {"success", "no_neighbors"}

def _result(status: str, *, hostname: str = "", sys_name: str = "", changed: bool = False, detail: str = "") -> dict[str, Any]:
    res: dict[str, Any] = {"status": status, "hostname": hostname, "sys_name": sys_name, "changed": bool(changed)}
    if detail:
        res["detail"] = detail
    return res

def _is_ip_literal(value: Any) -> bool:
    text = str(value or "").strip().strip('"\'')
    if not text:
        return False
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False

def _same_name(left: Any, right: str) -> bool:
    return bool(str(left or "").strip()) and str(left).strip() == right

def _row_value(row: Any, key: str, index: int) -> Any:
    val = row[key] if hasattr(row, "keys") else row[index]
    return "" if val is None else val

def _is_allowed_existing_name(value: Any, *, clean_name: str, management_ips: set[str]) -> bool:
    cur = str(value or "").strip()
    return not cur or _same_name(cur, clean_name) or cur in management_ips

def _validate_snapshot_generation(device_id: str, snapshot_generation: int) -> bool:
    if not device_id or int(snapshot_generation or 0) <= 0:
        return False
    with get_db_connection() as conn:
        row = conn.execute( "SELECT generation, state FROM topology_device_lldp_snapshots WHERE device_id = ?", (device_id,)).fetchone()
        return ( row is not None  and int(_row_value(row, "generation", 0) or 0) == int(snapshot_generation)  and str(_row_value(row, "state", 1) or "") == "collecting")

def _persist_hostname( device_id: str, run_id: str, snapshot_generation: int,  raw_sys_name: str, clean_name: str, device_management_ip: str,) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        marker = conn.execute( "SELECT generation, state FROM topology_device_lldp_snapshots WHERE device_id = ? FOR UPDATE", (device_id,)).fetchone()
        if ( marker is None  or int(_row_value(marker, "generation", 0) or 0) != int(snapshot_generation)  or str(_row_value(marker, "state", 1) or "") != "collecting"):
            conn.rollback()
            return _result("superseded", hostname=clean_name, sys_name=raw_sys_name)
        device_ref = conn.execute("SELECT id, asset_id, hostname, ip_address FROM devices WHERE id = ?", (device_id,)).fetchone()
        if device_ref is None:
            conn.rollback()
            return _result("unavailable", hostname=clean_name, sys_name=raw_sys_name)
        asset_id = str(_row_value(device_ref, "asset_id", 1) or "")
        asset_ref = None
        if asset_id:
            asset_ref = conn.execute( "SELECT id, hostname, management_ip FROM physical_assets WHERE id = ? FOR UPDATE", (asset_id,)).fetchone()
            if asset_ref is None:
                conn.rollback()
                return _result("unavailable", hostname=clean_name, sys_name=raw_sys_name)
        locked_device = conn.execute( "SELECT id, asset_id, hostname, ip_address FROM devices WHERE id = ? FOR UPDATE", (device_id,)).fetchone()
        if locked_device is None:
            conn.rollback()
            return _result("unavailable", hostname=clean_name, sys_name=raw_sys_name)
        if str(_row_value(locked_device, "asset_id", 1) or "") != asset_id:
            conn.rollback()
            return _result("superseded", hostname=clean_name, sys_name=raw_sys_name)
        cur_dev_name = _row_value(locked_device, "hostname", 2)
        cur_dev_ip = str(_row_value(locked_device, "ip_address", 3) or "").strip()
        if device_management_ip and cur_dev_ip != device_management_ip:
            conn.rollback()
            return _result("superseded", hostname=clean_name, sys_name=raw_sys_name)
        asset_name = _row_value(asset_ref, "hostname", 1) if asset_ref is not None else ""
        asset_ip = str(_row_value(asset_ref, "management_ip", 2) or "").strip() if asset_ref is not None else ""
        mgmt_ips = {v for v in (device_management_ip, asset_ip) if v}
        if not _is_allowed_existing_name(cur_dev_name, clean_name=clean_name, management_ips=mgmt_ips) or not _is_allowed_existing_name(asset_name, clean_name=clean_name, management_ips=mgmt_ips):
            conn.rollback()
            return _result("conflict", hostname=str(cur_dev_name or ""), sys_name=raw_sys_name)
        sync_result = sync_device_hostname_metadata(conn, device_id, raw_sys_name)
        if sync_result is None:
            conn.rollback()
            return _result("unavailable", hostname=clean_name, sys_name=raw_sys_name)
        conn.execute( "UPDATE topology_discovery_run_devices SET hostname = ? WHERE run_id = ? AND device_id = ?",  (clean_name, run_id, device_id),)
        changed = str(cur_dev_name or "").strip() != clean_name or (bool(asset_id) and str(asset_name or "").strip() != clean_name)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if changed:
        for fn, args in ((invalidate_read_cache, ()), (schedule_monitoring_target_sync_if_hostname_changed, (sync_result,))):
            try:
                fn(*args)
            except Exception:
                pass
    return _result("synced" if changed else "verified", hostname=clean_name, sys_name=raw_sys_name, changed=changed)

async def refresh_topology_hostname(
    device: dict[str, Any], collector_credentials: dict[str, Any],
    *, run_id: str, snapshot_generation: int, protocol_results: dict[str, Any],
) -> dict[str, Any]:
    """Read RFC1213 sysName and safely sync the current topology identity."""
    device_id = str(device.get("id") or "").strip()
    if not device_id or not str(run_id or "").strip() or int(snapshot_generation or 0) <= 0:
        return _result("not_attempted")
    if not is_snmp_collection_enabled(device):
        return _result("not_attempted", detail="SNMP collection is disabled for this device")
    snmp_res = protocol_results.get("snmp") if isinstance(protocol_results, dict) else None
    if str((snmp_res or {}).get("status") or "").strip().lower() not in _VALID_PROTOCOL_STATUSES:
        return _result("not_attempted", detail="SNMP LLDP snapshot is not complete")
    if not await asyncio.to_thread(_validate_snapshot_generation, device_id, int(snapshot_generation)):
        return _result("superseded", detail="SNMP LLDP snapshot generation is not current")
    snmp = collector_credentials.get("snmp") if isinstance(collector_credentials, dict) else None
    snmp = snmp if isinstance(snmp, dict) else {}
    server, community, version = (str(snmp.get(k) or "").strip() for k in ("server", "community", "version"))
    try:
        port = int(snmp.get("port"))
    except (TypeError, ValueError):
        port = 0
    if not server or not community or not version or not 1 <= port <= 65535:
        return _result("unavailable", detail="Resolved SNMP credentials are incomplete")
    try:
        from services.snmp_service import _snmp_get
        raw_value = await _snmp_get(server, community, SYS_NAME_OID, port=port, timeout=SNMP_COLLECTION_TIMEOUT_SECONDS, version=version)
    except Exception:
        return _result("unavailable")
    raw_sys_name = str(raw_value or "")
    if not raw_sys_name.strip() or _is_ip_literal(raw_sys_name.strip()):
        return _result("unavailable", sys_name=raw_sys_name)
    clean_name = clean_system_hostname(raw_sys_name)
    mgmt_ip = str(device.get("ip_address") or "").strip()
    if not clean_name or _is_ip_literal(clean_name) or clean_name == mgmt_ip:
        return _result("unavailable", sys_name=raw_sys_name)
    try:
        return await asyncio.to_thread( _persist_hostname, device_id, str(run_id), int(snapshot_generation), raw_sys_name, clean_name, mgmt_ip,)
    except Exception:
        return _result("unavailable", hostname=clean_name, sys_name=raw_sys_name)
__all__ = ["refresh_topology_hostname"]
