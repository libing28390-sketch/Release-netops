"""Persist complete, current SNMP LAG snapshots without opening a CLI session."""
from __future__ import annotations
import asyncio
import math
import re
import uuid
from typing import Any
from core.interface_utils import normalize_interface_name
from database import get_db_connection
_VALID_STATES = {'up', 'down', 'testing', 'unknown', 'dormant', 'notpresent', 'lowerlayerdown'}

def _speed_bps(value: Any) -> float | None:
    try:
        speed = float(value)
    except (TypeError, ValueError):
        return None
    return speed * 1_000_000 if math.isfinite(speed) and speed > 0 else None

def persist_snmp_aggregation_inventory( device: dict[str, Any], snapshot: dict[str, Any], *, snapshot_generation: int,) -> dict[str, Any]:
    """Replace membership only after a complete walk and a current generation."""
    summary = {
        'status': str(snapshot.get('status') or 'unavailable'),
        'source': 'snmp', 'parents': 0, 'members': 0,
        'membership_source': str(snapshot.get('membership_source') or ''),
    }
    if snapshot.get('detail'):
        summary['detail'] = snapshot['detail']
    if summary['status'] != 'success':
        return summary
    device_id = str(device.get('id') or '')
    if not device_id or snapshot_generation <= 0:
        return {**summary, 'status': 'superseded'}
    parents = list(snapshot.get('parents') or [])
    records = list(snapshot.get('records') or [])
    parent_keys = {normalize_interface_name(p.get('interface_name')).lower() for p in parents}
    if '' in parent_keys or len(parent_keys) != len(parents) or any(
        not normalize_interface_name(r.get('member_interface'))
        or normalize_interface_name(r.get('aggregation_name')).lower() not in parent_keys
        for r in records
    ):
        return {**summary, 'status': 'partial', 'detail': 'invalid_aggregation_snapshot'}
    conn = get_db_connection()
    try:
        marker = conn.execute( 'SELECT generation, state FROM topology_device_lldp_snapshots WHERE device_id = ? FOR UPDATE',  (device_id,),).fetchone()
        if marker is None or int(marker['generation']) != snapshot_generation or marker['state'] != 'collecting':
            conn.rollback()
            return {**summary, 'status': 'superseded'}
        current_device = conn.execute('SELECT ip_address FROM devices WHERE id = ? FOR UPDATE', (device_id,)).fetchone()
        if current_device is None or str(current_device['ip_address'] or '') != str(device.get('ip_address') or ''):
            conn.rollback()
            return {**summary, 'status': 'superseded'}
        rows = [dict(r) for r in conn.execute(  'SELECT id, interface_name, interface_type, if_index FROM interfaces WHERE device_id = ? FOR UPDATE',  (device_id,), ).fetchall()]
        by_key: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_key.setdefault(normalize_interface_name(row['interface_name']).lower(), []).append(row)
        def choose_row(name: str, if_index: Any) -> dict[str, Any] | None:
            cands = by_key.get(normalize_interface_name(name).lower(), [])
            if len(cands) <= 1:
                return cands[0] if cands else None
            for match in ([r for r in cands if r.get('if_index') == if_index], [r for r in cands if r['interface_name'] == name]):
                if len(match) == 1:
                    return match[0]
            raise ValueError('ambiguous_interface_alias')
        parent_rows = {normalize_interface_name(p['interface_name']).lower(): choose_row(p['interface_name'], p.get('if_index')) for p in parents}
        member_rows = {normalize_interface_name(r['member_interface']).lower(): choose_row(r['member_interface'], r.get('member_if_index')) for r in records}
        from services.topology_service import _is_logical_aggregation_interface
        logical_ids = sorted( {str(r['id']) for r in rows if _is_logical_aggregation_interface(r)}  | {str(r['id']) for r in parent_rows.values() if r is not None})
        if logical_ids:
            conn.execute(
                "UPDATE interfaces SET parent_interface_id = NULL, channel_group = NULL, aggregation_protocol = '' "
                "WHERE device_id = ? AND (channel_group IS NOT NULL OR parent_interface_id = ANY(?))",
                (device_id, logical_ids),
            )
        else:
            conn.execute(
                "UPDATE interfaces SET parent_interface_id = NULL, channel_group = NULL, aggregation_protocol = '' "
                "WHERE device_id = ? AND channel_group IS NOT NULL",
                (device_id,),
            )
        updates: list[tuple[Any, ...]] = []
        inserts: list[tuple[Any, ...]] = []
        member_links: list[tuple[Any, ...]] = []
        def plan_intf(name: str, if_index: Any, kind: str, oper_status: Any, speed_mbps: Any, existing: Any) -> str:
            iid = str(existing['id']) if existing else str(uuid.uuid4())
            state = str(oper_status or '').lower()
            state = state if state in _VALID_STATES else 'unknown'
            speed = _speed_bps(speed_mbps)
            if existing:
                updates.append((kind, if_index, state, speed, iid))
            else:
                inserts.append((iid, device_id, name, kind, if_index, state, speed or 0))
            return iid
        parent_ids: dict[str, str] = {}
        for p in parents:
            key = normalize_interface_name(p['interface_name']).lower()
            parent_ids[key] = plan_intf(p['interface_name'], p.get('if_index'), 'port_channel', p.get('oper_status'), p.get('speed_mbps'), parent_rows[key])
        for r in records:
            key = normalize_interface_name(r['member_interface']).lower()
            iid = plan_intf(r['member_interface'], r.get('member_if_index'), 'physical', r.get('member_oper_status'), r.get('member_speed_mbps'), member_rows[key])
            pname = r['aggregation_name']
            m = re.search(r'(\d+)$', pname)
            member_links.append((parent_ids[normalize_interface_name(pname).lower()], int(m.group(1)) if m else None, iid))
        if inserts:
            fn = getattr(conn, 'execute_values_batch', None)
            ins_sql = "INSERT INTO interfaces (id, device_id, interface_name, interface_type, if_index, admin_status, oper_status, speed) VALUES (?, ?, ?, ?, ?, 'unknown', ?, ?)"
            fn(ins_sql, inserts) if callable(fn) else conn.executemany(ins_sql, inserts)
        if updates:
            conn.executemany(
                "UPDATE interfaces SET interface_type = ?, if_index = ?, oper_status = ?, speed = COALESCE(?, speed), aggregation_protocol = '' WHERE id = ?",
                updates,
            )
        if member_links:
            conn.executemany( "UPDATE interfaces SET parent_interface_id = ?, channel_group = ?, aggregation_protocol = '' WHERE id = ?",  member_links,)
        conn.commit()
    except ValueError:
        conn.rollback()
        return {**summary, 'status': 'partial', 'detail': 'ambiguous_interface_alias'}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {**summary, 'parents': len(parents), 'members': len(records)}

async def sync_snmp_aggregation_inventory( device: dict[str, Any], collector_credentials: dict[str, Any], *, snapshot_generation: int,) -> dict[str, Any]:
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    if not is_snmp_collection_enabled(device):
        return {"parents": 0, "members": 0, "status": "disabled", "source": "snmp"}
    from services.topology_snmp_aggregation_service import collect_snmp_aggregation_inventory
    snapshot = await collect_snmp_aggregation_inventory(device, collector_credentials)
    return await asyncio.to_thread( persist_snmp_aggregation_inventory, device, snapshot, snapshot_generation=snapshot_generation,)
