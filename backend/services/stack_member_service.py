"""Stack member physical asset ledger, idempotent import, SNMP reconciliation, and replacement."""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
from typing import Any
import uuid

from database import get_db_connection
from services import rack_placement_service
from services.asset_chassis_serial_service import _valid_serial_number
from services.audit_service import log_audit_event

VALID_MEMBER_ROLES = frozenset({'master', 'standby', 'member', 'unknown'})
VALID_PRESENCE_STATUSES = frozenset({'online', 'offline', 'unknown'})
VALID_IDENTITY_STATUSES = frozenset({'confirmed', 'pending_verification', 'sn_conflict'})
VALID_MEMBER_SOURCES = frozenset({'snmp', 'manual', 'import', 'migration'})
_MEMBER_QUERY_BATCH_SIZE = 500
_MEMBER_NUMBER_RE = re.compile(r'(?:member|stack|slot|switch|chassis|unit)\s*#?\s*(\d+)', re.IGNORECASE)

_MEMBER_COLS = (
    'id, asset_id, member_number, physical_asset_tag, serial_number, model, rack_id, rack_name, '
    'u_start, u_height, status, entity_index, last_reconciled_at, reconciliation_status, '
    'replaced_by_id, retired_at, notes, tenant_id, created_at, updated_at, role, '
    'presence_status, identity_status, source, observed_serial_number, last_seen_at, evidence_json'
)
_MEMBER_M_COLS = ', '.join(f'm.{c.strip()}' for c in _MEMBER_COLS.split(','))
_MEMBER_SELECT_SQL = (
    f"SELECT {_MEMBER_M_COLS}, rd.id AS placement_id, rd.rack_id AS placed_rack_id, "
    "COALESCE(NULLIF(r.name, ''), NULLIF(r.rack_name, ''), NULLIF(r.rack_code, ''), '') AS placed_rack_name, "
    "rd.start_u AS placed_start_u, rd.height_u AS placed_height_u, rd.position AS placed_position, "
    "rd.mount_kind AS placed_mount_kind, rd.placement_status AS placed_placement_status "
    "FROM asset_stack_members m LEFT JOIN rack_devices rd ON rd.stack_member_id = m.id LEFT JOIN racks r ON r.id = rd.rack_id"
)
_CHASSIS_COLS = 'entity_index, serial_number, entity_name, entity_description, model, collected_at'

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _format_timestamp(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    return str(value or '').strip() or _utc_now()

def _clean(value: Any) -> str:
    return str(value or '').strip()

def _clean_int(value: Any) -> int | None:
    s = str(value).strip() if value is not None else ''
    return int(s) if s else None

def _dict_row(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    return {k: row[k] for k in row.keys()} if hasattr(row, 'keys') else dict(row)

@contextmanager
def _with_conn(conn=None, *, commit: bool = False):
    owns = conn is None
    active = get_db_connection() if owns else conn
    try:
        yield active
        if owns and commit:
            active.commit()
    except Exception:
        if owns and commit:
            active.rollback()
        raise
    finally:
        if owns:
            active.close()

def _resolve_asset_tenant(conn, asset_id: str) -> str:
    row = conn.execute("SELECT COALESCE(NULLIF(d.tenant_id, ''), NULLIF(s.tenant_id, ''), 'tenant-default') AS tenant_id FROM physical_assets pa LEFT JOIN devices d ON d.asset_id = pa.id LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.id = ? LIMIT 1", (asset_id,)).fetchone()
    return _clean(_dict_row(row).get('tenant_id')) or 'tenant-default'

def _check_unique_active(conn, tenant: str, col: str, value: str, label: str, *, exclude_id: str | None = None) -> None:
    if not value:
        return
    sql = f"SELECT id, asset_id, member_number FROM asset_stack_members WHERE status = 'active' AND COALESCE(tenant_id, 'tenant-default') = ? AND lower({col}) = lower(?)" + (" AND id <> ?" if exclude_id else "")
    dup = conn.execute(sql, (tenant, value, exclude_id) if exclude_id else (tenant, value)).fetchone()
    if dup:
        d = _dict_row(dup)
        raise ValueError(f'{label} {value} is already active on stack member ({d["asset_id"]} #{d["member_number"]})')

def _audit(conn, audit_context: dict[str, Any] | None, event_type: str, summary: str, *, target_id: str | None = None, target_type: str = 'asset_stack_member', severity: str = 'info') -> None:
    if audit_context:
        log_audit_event(event_type=event_type, category='cmdb', severity=severity, status='success', summary=summary, actor_username=audit_context.get('actor_username'), actor_role=audit_context.get('actor_role'), target_type=target_type, target_id=target_id, conn=conn)

def _format_member_row(row: Any) -> dict[str, Any]:
    raw = _dict_row(row)
    pid = _clean(raw.pop('placement_id', None)) or None
    placed = pid is not None
    r_id, r_name = _clean(raw.pop('placed_rack_id', None)) or None, _clean(raw.pop('placed_rack_name', None))
    p_start, p_h = raw.pop('placed_start_u', None), raw.pop('placed_height_u', None)
    p_pos, p_mk, p_st = _clean(raw.pop('placed_position', None)) or None, _clean(raw.pop('placed_mount_kind', None)) or None, _clean(raw.pop('placed_placement_status', None)) or None
    m_h = int(raw.get('u_height') or 1)
    raw.update({
        'placement_id': pid, 'is_placed': placed, 'rack_id': r_id if placed else None, 'rack_name': r_name if placed else '',
        'start_u': p_start if placed else None, 'u_start': p_start if placed else None,
        'height_u': int(p_h) if placed and p_h not in (None, '') else m_h, 'u_height': m_h,
        'position': p_pos if placed else None, 'mount_kind': p_mk if placed else None,
        'placement_status': (p_st or 'confirmed') if placed else 'unplaced',
        'role': _clean(raw.get('role')) or 'unknown', 'presence_status': _clean(raw.get('presence_status')) or 'unknown',
        'identity_status': _clean(raw.get('identity_status')) or 'confirmed', 'source': _clean(raw.get('source')) or 'manual',
        'observed_serial_number': _clean(raw.get('observed_serial_number')), 'evidence_json': raw.get('evidence_json') or '{}',
    })
    return raw

def get_stack_member(member_id: str, *, conn=None) -> dict[str, Any] | None:
    nid = _clean(member_id)
    if not nid:
        return None
    with _with_conn(conn) as c:
        row = c.execute(f'{_MEMBER_SELECT_SQL} WHERE m.id = ?', (nid,)).fetchone()
        return _format_member_row(row) if row else None

def list_stack_members(asset_id: str, *, include_history: bool = False, conn=None) -> list[dict[str, Any]]:
    nid = _clean(asset_id)
    if not nid:
        return []
    with _with_conn(conn) as c:
        st_clause = '' if include_history else " AND m.status = 'active'"
        rows = c.execute(f"{_MEMBER_SELECT_SQL} WHERE m.asset_id = ?{st_clause} ORDER BY CASE WHEN m.status = 'active' THEN 0 ELSE 1 END, m.member_number ASC, m.created_at DESC", (nid,)).fetchall()
        return [_format_member_row(r) for r in rows]

def get_stack_member_counts_map(conn, asset_ids: Sequence[Any]) -> dict[str, dict[str, int]]:
    norm_ids = list(dict.fromkeys(_clean(aid) for aid in asset_ids if _clean(aid)))
    result = {aid: {'stack_member_count': 0, 'placed_member_count': 0, 'unplaced_member_count': 0} for aid in norm_ids}
    for start in range(0, len(norm_ids), _MEMBER_QUERY_BATCH_SIZE):
        batch = norm_ids[start:start + _MEMBER_QUERY_BATCH_SIZE]
        rows = conn.execute(f"SELECT m.asset_id, COUNT(*) AS stack_member_count, COUNT(rd.id) AS placed_member_count FROM asset_stack_members m LEFT JOIN rack_devices rd ON rd.stack_member_id = m.id WHERE m.status = 'active' AND m.asset_id IN ({', '.join('?' for _ in batch)}) GROUP BY m.asset_id", tuple(batch)).fetchall()
        for r in rows:
            d = _dict_row(r)
            aid = _clean(d.get('asset_id'))
            if aid in result:
                total, placed = int(d.get('stack_member_count') or 0), int(d.get('placed_member_count') or 0)
                result[aid] = {'stack_member_count': total, 'placed_member_count': placed, 'unplaced_member_count': max(0, total - placed)}
    return result

def _insert_member(conn, *, member_id: str, asset_id: str, member_number: int, phys_tag: str = '', sn: str = '', model: str = '', u_height: int = 1, role: str = 'unknown', presence: str = 'unknown', identity: str = 'confirmed', source: str = 'manual', obs_sn: str = '', evidence: str = '{}', notes: str = '', tenant_id: str = 'tenant-default', now: str, entity_index: int | None = None, recon_status: str = 'unverified', last_seen: str | None = None, last_reconciled: str | None = None) -> None:
    conn.execute(
        "INSERT INTO asset_stack_members (id, asset_id, member_number, physical_asset_tag, serial_number, model, rack_id, rack_name, u_start, u_height, status, entity_index, last_reconciled_at, reconciliation_status, role, presence_status, identity_status, source, observed_serial_number, last_seen_at, evidence_json, notes, tenant_id, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL, '', NULL, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (member_id, asset_id, member_number, phys_tag, sn, model, u_height, entity_index, last_reconciled, recon_status, role, presence, identity, source, obs_sn, last_seen, evidence, notes, tenant_id, now, now),
    )

def create_stack_member(asset_id: str, *, member_number: int | None = None, serial_number: str = '', physical_asset_tag: str = '', model: str = '', u_height: int = 1, role: str = 'unknown', notes: str = '', source: str = 'manual', tenant_id: str | None = None, audit_context: dict[str, Any] | None = None, conn=None) -> dict[str, Any]:
    aid = _clean(asset_id)
    if not aid:
        raise ValueError('asset_id is required')
    n_role = _clean(role).lower() or 'unknown'
    if n_role not in VALID_MEMBER_ROLES:
        raise ValueError(f'role must be one of {sorted(VALID_MEMBER_ROLES)}')
    n_src = _clean(source).lower() or 'manual'
    if n_src not in VALID_MEMBER_SOURCES:
        raise ValueError(f'source must be one of {sorted(VALID_MEMBER_SOURCES)}')
    h_val = _clean_int(u_height)
    if h_val is None or h_val < 1:
        raise ValueError('u_height must be an integer >= 1')
    sn, phys_tag, model_txt, notes_txt = _clean(serial_number), _clean(physical_asset_tag), _clean(model), _clean(notes)
    with _with_conn(conn, commit=True) as c:
        asset_row = c.execute('SELECT id, model FROM physical_assets WHERE id = ? FOR UPDATE', (aid,)).fetchone()
        if not asset_row:
            raise LookupError(f'Logical asset not found: {aid}')
        eff_tenant = _clean(tenant_id) or _resolve_asset_tenant(c, aid)
        if member_number is None:
            m_row = c.execute("SELECT COALESCE(MAX(member_number), 0) AS max_num FROM asset_stack_members WHERE asset_id = ? AND status = 'active'", (aid,)).fetchone()
            target_num = int(_dict_row(m_row).get('max_num') or 0) + 1
        else:
            p_num = _clean_int(member_number)
            if p_num is None or p_num < 1:
                raise ValueError('member_number must be an integer >= 1')
            target_num = p_num
            if c.execute("SELECT id FROM asset_stack_members WHERE asset_id = ? AND member_number = ? AND status = 'active'", (aid, target_num)).fetchone():
                raise ValueError(f'Active stack member #{target_num} already exists for asset {aid}')
        _check_unique_active(c, eff_tenant, 'serial_number', sn, 'Serial number')
        _check_unique_active(c, eff_tenant, 'physical_asset_tag', phys_tag, 'Physical asset tag')
        now, mid = _utc_now(), f'stack-member-{uuid.uuid4().hex[:12]}'
        _insert_member(c, member_id=mid, asset_id=aid, member_number=target_num, phys_tag=phys_tag, sn=sn, model=model_txt or _clean(_dict_row(asset_row).get('model')), u_height=h_val, role=n_role, source=n_src, notes=notes_txt, tenant_id=eff_tenant, now=now)
        _audit(c, audit_context, 'asset.stack_member.create', f'Created stack member {aid} #{target_num}', target_id=mid)
        created = get_stack_member(mid, conn=c)
        assert created is not None
        return created

def update_stack_member(member_id: str, *, member_number: int | None = None, serial_number: str | None = None, physical_asset_tag: str | None = None, model: str | None = None, u_height: int | None = None, role: str | None = None, notes: str | None = None, identity_status: str | None = None, audit_context: dict[str, Any] | None = None, conn=None) -> dict[str, Any]:
    nid = _clean(member_id)
    if not nid:
        raise LookupError('Stack member id is required')
    with _with_conn(conn, commit=True) as c:
        row = c.execute(f'SELECT {_MEMBER_COLS} FROM asset_stack_members WHERE id = ? FOR UPDATE', (nid,)).fetchone()
        if not row:
            raise LookupError(f'Stack member not found: {nid}')
        ex = _dict_row(row)
        if _clean(ex.get('status')) != 'active':
            raise ValueError('Only an active stack member can be updated')
        tenant, aid, updates = _clean(ex.get('tenant_id')) or 'tenant-default', _clean(ex.get('asset_id')), {}
        if member_number is not None:
            p_num = _clean_int(member_number)
            if p_num is None or p_num < 1:
                raise ValueError('member_number must be an integer >= 1')
            if p_num != int(ex['member_number']):
                if c.execute("SELECT id FROM asset_stack_members WHERE asset_id = ? AND member_number = ? AND status = 'active' AND id <> ?", (aid, p_num, nid)).fetchone():
                    raise ValueError(f'Active stack member #{p_num} already exists for asset {aid}')
                updates['member_number'] = p_num
        if serial_number is not None:
            sn = _clean(serial_number)
            if sn and sn.lower() != _clean(ex.get('serial_number')).lower():
                _check_unique_active(c, tenant, 'serial_number', sn, 'Serial number', exclude_id=nid)
            updates['serial_number'] = sn
        if physical_asset_tag is not None:
            pt = _clean(physical_asset_tag)
            if pt and pt.lower() != _clean(ex.get('physical_asset_tag')).lower():
                _check_unique_active(c, tenant, 'physical_asset_tag', pt, 'Physical asset tag', exclude_id=nid)
            updates['physical_asset_tag'] = pt
        if model is not None:
            updates['model'] = _clean(model)
        if u_height is not None:
            ph = _clean_int(u_height)
            if ph is None or ph < 1:
                raise ValueError('u_height must be an integer >= 1')
            updates['u_height'] = ph
        if role is not None:
            nr = _clean(role).lower() or 'unknown'
            if nr not in VALID_MEMBER_ROLES:
                raise ValueError(f'role must be one of {sorted(VALID_MEMBER_ROLES)}')
            updates['role'] = nr
        if notes is not None:
            updates['notes'] = _clean(notes)
        if identity_status is not None:
            ni = _clean(identity_status).lower()
            if ni not in VALID_IDENTITY_STATUSES:
                raise ValueError(f'identity_status must be one of {sorted(VALID_IDENTITY_STATUSES)}')
            updates['identity_status'] = ni
        if updates:
            c.execute(f"UPDATE asset_stack_members SET {', '.join(f'{k} = ?' for k in updates)}, updated_at = ? WHERE id = ?", (*updates.values(), _utc_now(), nid))
            _audit(c, audit_context, 'asset.stack_member.update', f'Updated stack member {aid} #{updates.get("member_number", ex["member_number"])}', target_id=nid)
        updated = get_stack_member(nid, conn=c)
        assert updated is not None
        return updated

def _infer_member_role(entity_name: str, entity_description: str) -> str:
    comb = f'{entity_name} {entity_description}'.casefold()
    for role, toks in (('master', ('master', 'primary', 'active supervisor', 'role:active')), ('standby', ('standby', 'backup', 'secondary')), ('member', ('slave', 'subordinate', 'member'))):
        if any(t in comb for t in toks):
            return role
    return 'unknown'

def _assign_observation_member_numbers(observations: list[dict[str, Any]]) -> list[int]:
    ext = [int(m.group(1)) if (m := _MEMBER_NUMBER_RE.search(f"{_clean(o.get('entity_name'))} {_clean(o.get('entity_description'))}")) else None for o in observations]
    if ext and all(v is not None for v in ext):
        nums = [int(v) for v in ext if v is not None]
        if len(set(nums)) == len(nums):
            if min(nums) == 0:
                return [n + 1 for n in nums]
            if min(nums) >= 1:
                return nums
    return list(range(1, len(observations) + 1))

def sync_stack_members_from_chassis_observations(conn, asset_id: str, *, observed_at: Any = None, source: str = 'snmp', observation_status: str = 'complete', absent_indices: Sequence[int] = (), missing_sn_indices: Sequence[int] = ()) -> dict[str, Any]:
    aid, now_iso = _clean(asset_id), _format_timestamp(observed_at)
    eff_src = _clean(source).lower() or 'snmp'
    eff_src = eff_src if eff_src in VALID_MEMBER_SOURCES else 'snmp'
    obs_status = _clean(observation_status).lower() or 'complete'
    def _resp(c_ids: list[str] = [], u_ids: list[str] = [], o_ids: list[str] = [], x_ids: list[str] = []) -> dict[str, Any]:
        return {'asset_id': aid, 'synced_at': now_iso, 'created': len(c_ids), 'updated': len(u_ids), 'offline': len(o_ids), 'conflicts': len(x_ids), 'created_ids': c_ids, 'updated_ids': u_ids, 'offline_ids': o_ids, 'conflict_ids': x_ids}
    if not aid:
        return _resp()
    tenant_id = _resolve_asset_tenant(conn, aid)
    existing_members = [_dict_row(r) for r in conn.execute(f"SELECT {_MEMBER_COLS} FROM asset_stack_members WHERE asset_id = ? AND status = 'active' ORDER BY member_number ASC FOR UPDATE", (aid,)).fetchall()]
    if obs_status == 'failed':
        u_ids = []
        for m in existing_members:
            conn.execute('UPDATE asset_stack_members SET presence_status = ?, updated_at = ? WHERE id = ?', ('offline' if _clean(m.get('presence_status')) == 'offline' else 'unknown', now_iso, m['id']))
            u_ids.append(str(m['id']))
        return _resp(u_ids=u_ids)
    observations = [_dict_row(r) for r in conn.execute(f'SELECT {_CHASSIS_COLS} FROM asset_chassis_members WHERE asset_id = ? ORDER BY entity_index ASC', (aid,)).fetchall()]
    desired_nums = _assign_observation_member_numbers(observations)
    other_rows = conn.execute("SELECT id, asset_id, member_number, serial_number FROM asset_stack_members WHERE status = 'active' AND COALESCE(tenant_id, 'tenant-default') = ? AND asset_id <> ? AND btrim(serial_number) <> ''", (tenant_id, aid)).fetchall()
    other_sn_map = {_clean(_dict_row(r).get('serial_number')).lower(): _dict_row(r) for r in other_rows if _clean(_dict_row(r).get('serial_number'))}
    ex_by_id = {str(m['id']): m for m in existing_members}
    ex_by_sn = {_clean(m.get('serial_number')).lower(): m for m in existing_members if _clean(m.get('serial_number'))}
    ex_conf_obs = {_clean(m.get('observed_serial_number')).lower(): m for m in existing_members if _clean(m.get('identity_status')) == 'sn_conflict' and _clean(m.get('observed_serial_number'))}
    ex_by_eidx = {int(m['entity_index']): m for m in existing_members if m.get('entity_index') is not None}
    ex_by_slot = {int(m['member_number']): m for m in existing_members}
    matched_ids, claimed_sns, matched_plans, new_plans, conflict_ids = set(), set(), [], [], []

    def _add_matched(member: dict, desired_num: int, role: str, id_st: str, recon_st: str, eidx: int, obs_sn: str, model: str, ev: dict, is_conf: bool = False) -> None:
        mid = str(member['id'])
        matched_ids.add(mid)
        matched_plans.append({'member_id': mid, 'desired_member_number': desired_num, 'role': role if role != 'unknown' else (_clean(member.get('role')) or 'unknown'), 'presence_status': 'online', 'identity_status': id_st, 'reconciliation_status': recon_st, 'entity_index': eidx, 'observed_serial_number': obs_sn, 'model': model or _clean(member.get('model')), 'evidence_json': json.dumps(ev, ensure_ascii=False, sort_keys=True), 'is_conflict': is_conf})

    def _add_new(desired_num: int, sn: str, obs_sn: str, model: str, role: str, id_st: str, recon_st: str, eidx: int, ev: dict, is_conf: bool = False) -> None:
        new_plans.append({'desired_member_number': desired_num, 'serial_number': sn, 'observed_serial_number': obs_sn, 'model': model, 'role': role, 'presence_status': 'online', 'identity_status': id_st, 'reconciliation_status': recon_st, 'entity_index': eidx, 'evidence_json': json.dumps(ev, ensure_ascii=False, sort_keys=True), 'is_conflict': is_conf})

    for obs, d_num in zip(observations, desired_nums):
        eidx, raw_sn, ename, edesc, obs_model = int(obs['entity_index']), _clean(obs.get('serial_number')), _clean(obs.get('entity_name')), _clean(obs.get('entity_description')), _clean(obs.get('model'))
        sn_valid = bool(raw_sn) and _valid_serial_number(raw_sn)
        sn_key, role = (raw_sn.lower() if sn_valid else ''), _infer_member_role(ename, edesc)
        ev = {'entity_index': eidx, 'entity_name': ename, 'entity_description': edesc, 'model': obs_model, 'observed_serial_number': raw_sn, 'collected_at': _format_timestamp(obs.get('collected_at') or now_iso)}
        if sn_valid:
            owner_other = other_sn_map.get(sn_key)
            if owner_other is None and sn_key not in claimed_sns:
                claimed_sns.add(sn_key)
                if (ex := ex_by_sn.get(sn_key)) and str(ex['id']) not in matched_ids:
                    _add_matched(ex, d_num, role, 'confirmed', 'matched', eidx, raw_sn, obs_model, ev)
                else:
                    _add_new(d_num, raw_sn, raw_sn, obs_model, role, 'confirmed', 'matched', eidx, ev)
                continue
            if owner_other is not None:
                ev.update(conflict_owner_asset_id=_clean(owner_other.get('asset_id')), conflict_owner_member_id=_clean(owner_other.get('id')), conflict_reason='cross_asset_duplicate_sn')
            else:
                ev['conflict_reason'] = 'intra_asset_duplicate_sn'
            ex_c = ex_conf_obs.get(sn_key)
            if ex_c is None and (cand := ex_by_eidx.get(eidx)) and str(cand['id']) not in matched_ids and _clean(cand.get('identity_status')) == 'sn_conflict':
                ex_c = cand
            if ex_c and str(ex_c['id']) not in matched_ids:
                _add_matched(ex_c, int(ex_c['member_number']), role, 'sn_conflict', 'sn_mismatch', eidx, raw_sn, obs_model, ev, is_conf=True)
            else:
                _add_new(d_num, '', raw_sn, obs_model, role, 'sn_conflict', 'sn_mismatch', eidx, ev, is_conf=True)
            continue
        ev['verification_reason'] = 'missing_or_invalid_serial_number'
        cand = ex_by_eidx.get(eidx) or ex_by_slot.get(d_num)
        if cand and str(cand['id']) not in matched_ids:
            _add_matched(cand, int(cand['member_number']), role, 'pending_verification', 'unverified', eidx, raw_sn, obs_model, ev)
        else:
            _add_new(d_num, '', raw_sn, obs_model, role, 'pending_verification', 'unverified', eidx, ev)

    for eidx in sorted({int(i) for i in missing_sn_indices if i is not None}):
        if (cand := ex_by_eidx.get(eidx)) and str(cand['id']) not in matched_ids:
            _add_matched(cand, int(cand['member_number']), 'unknown', 'pending_verification', 'unverified', eidx, '', '', {'entity_index': eidx, 'verification_reason': 'missing_or_invalid_serial_number', 'collected_at': now_iso})

    unmatched = [m for m in existing_members if str(m['id']) not in matched_ids]
    reserved = {int(m['member_number']) for m in unmatched}
    assigned: dict[str, int] = {}
    def _alloc(pref: int, fallback: int = 0) -> int:
        for cand_n in (pref, fallback):
            if cand_n >= 1 and cand_n not in reserved:
                reserved.add(cand_n)
                return cand_n
        n = 1
        while n in reserved:
            n += 1
        reserved.add(n)
        return n

    for p in matched_plans:
        assigned[p['member_id']] = _alloc(int(p['desired_member_number']), int(ex_by_id[p['member_id']]['member_number']))
    renumber = [(mid, tgt) for mid, tgt in assigned.items() if int(ex_by_id[mid]['member_number']) != tgt]
    if renumber:
        tbase = max([int(m['member_number']) for m in existing_members] + [t for _, t in renumber] + [0]) + 10000
        for off, (mid, _) in enumerate(renumber, start=1):
            conn.execute('UPDATE asset_stack_members SET member_number = ? WHERE id = ?', (tbase + off, mid))
        for mid, tgt in renumber:
            conn.execute('UPDATE asset_stack_members SET member_number = ?, updated_at = ? WHERE id = ?', (tgt, now_iso, mid))

    updated_ids: list[str] = []
    for p in matched_plans:
        mid = p['member_id']
        conn.execute('UPDATE asset_stack_members SET role = ?, presence_status = ?, identity_status = ?, reconciliation_status = ?, entity_index = ?, observed_serial_number = ?, model = ?, last_seen_at = ?, last_reconciled_at = ?, evidence_json = ?, updated_at = ? WHERE id = ?', (p['role'], p['presence_status'], p['identity_status'], p['reconciliation_status'], p['entity_index'], p['observed_serial_number'], p['model'], now_iso, now_iso, p['evidence_json'], now_iso, mid))
        updated_ids.append(mid)
        if p.get('is_conflict'):
            conflict_ids.append(mid)

    absent_set, offline_ids = {int(i) for i in absent_indices if i is not None}, []
    for m in unmatched:
        mid, eidx = str(m['id']), m.get('entity_index')
        if obs_status == 'complete' or (eidx is not None and int(eidx) in absent_set):
            conn.execute("UPDATE asset_stack_members SET presence_status = 'offline', reconciliation_status = 'missing_in_snmp', last_reconciled_at = ?, updated_at = ? WHERE id = ?", (now_iso, now_iso, mid))
            offline_ids.append(mid)
        else:
            conn.execute('UPDATE asset_stack_members SET presence_status = ?, updated_at = ? WHERE id = ?', ('offline' if _clean(m.get('presence_status')) == 'offline' else 'unknown', now_iso, mid))
            updated_ids.append(mid)

    created_ids: list[str] = []
    for p in new_plans:
        new_id = f'stack-member-{uuid.uuid4().hex[:12]}'
        _insert_member(conn, member_id=new_id, asset_id=aid, member_number=_alloc(int(p['desired_member_number'])), sn=p['serial_number'], model=p['model'], role=p['role'], presence=p['presence_status'], identity=p['identity_status'], source=eff_src, obs_sn=p['observed_serial_number'], evidence=p['evidence_json'], tenant_id=tenant_id, now=now_iso, entity_index=p['entity_index'], recon_status=p['reconciliation_status'], last_seen=now_iso, last_reconciled=now_iso)
        created_ids.append(new_id)
        if p.get('is_conflict'):
            conflict_ids.append(new_id)
    return _resp(created_ids, updated_ids, offline_ids, conflict_ids)

def _evaluate_stack_member_import(conn, rows: list[dict[str, Any]], *, tenant_id: str = 'tenant-default') -> dict[str, Any]:
    eff_tenant = _clean(tenant_id) or 'tenant-default'
    s_rows = conn.execute("SELECT pa.id, pa.asset_tag, pa.hostname, pa.management_ip, COALESCE(NULLIF(d.tenant_id, ''), NULLIF(s.tenant_id, ''), 'tenant-default') AS tenant_id FROM physical_assets pa LEFT JOIN devices d ON d.asset_id = pa.id LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.asset_type = 'network_device' AND COALESCE(NULLIF(d.tenant_id, ''), NULLIF(s.tenant_id, ''), 'tenant-default') = ?", (eff_tenant,)).fetchall()
    stacks_by_tag = {_clean(r['asset_tag']).lower(): _dict_row(r) for r in s_rows if _clean(r['asset_tag'])}
    stacks_by_host = {_clean(r['hostname']).lower(): _dict_row(r) for r in s_rows if _clean(r['hostname'])}
    r_rows = conn.execute('SELECT id, name FROM racks').fetchall()
    racks_by_id, racks_by_name = {_clean(r['id']): _dict_row(r) for r in r_rows if _clean(r['id'])}, {_clean(r['name']).lower(): _dict_row(r) for r in r_rows if _clean(r['name'])}
    dt_rows = conn.execute('SELECT id, model FROM device_types').fetchall()
    dt_by_id, dt_by_model = {_clean(r['id']): _dict_row(r) for r in dt_rows if _clean(r['id'])}, {_clean(r['model']).lower(): _dict_row(r) for r in dt_rows if _clean(r['model'])}
    existing_active = [_format_member_row(r) for r in conn.execute(f"{_MEMBER_SELECT_SQL} WHERE m.status = 'active' AND COALESCE(m.tenant_id, 'tenant-default') = ?", (eff_tenant,)).fetchall()]
    active_by_slot = {(str(m['asset_id']), int(m['member_number'])): m for m in existing_active}
    active_by_sn = {_clean(m['serial_number']).lower(): m for m in existing_active if _clean(m['serial_number'])}
    active_by_tag = {_clean(m['physical_asset_tag']).lower(): m for m in existing_active if _clean(m['physical_asset_tag'])}
    b_slots, b_sns, b_tags, b_units, items, conflicts = {}, {}, {}, [], [], []
    counts = {'create': 0, 'update': 0, 'existing': 0, 'conflict': 0}

    for idx, raw in enumerate(rows, start=1):
        rnum = int(raw.get('row_number') or idx)
        stag, ptag = _clean(raw.get('stack_asset_tag') or raw.get('asset_tag')), _clean(raw.get('physical_asset_tag'))
        sn, model, r_in, rn_in, dt_in = _clean(raw.get('serial_number') or raw.get('sn')), _clean(raw.get('model')), _clean(raw.get('rack_id')), _clean(raw.get('rack_name')), _clean(raw.get('device_type_id'))
        role_in, notes = _clean(raw.get('role')).lower() or 'unknown', _clean(raw.get('notes'))
        r_confs: list[dict[str, Any]] = []
        def _conf(field: str, msg: str) -> None:
            e = {'row_number': rnum, 'field': field, 'message': msg}
            r_confs.append(e)
            conflicts.append(e)
        if role_in not in VALID_MEMBER_ROLES:
            _conf('role', f'Role must be one of {sorted(VALID_MEMBER_ROLES)}')
        def _opt_int(key: str, default: int | None = None) -> int | None:
            try:
                v = _clean_int(raw.get(key))
                return default if v is None else v
            except ValueError:
                return -1
        m_num, u_start, u_height = _opt_int('member_number'), _opt_int('u_start'), _opt_int('u_height', 1)
        if m_num is None or m_num < 1:
            _conf('member_number', 'Member number must be an integer >= 1')
        if u_start is not None and u_start < 1:
            _conf('u_start', 'Rack U start must be an integer >= 1')
        if u_height is not None and u_height < 1:
            _conf('u_height', 'Rack U height must be an integer >= 1')
        stack = stacks_by_tag.get(stag.lower()) or stacks_by_host.get(stag.lower())
        if not stack:
            _conf('stack_asset_tag', f'Logical stack asset not found: {stag or "(empty)"}')
        res_rid, res_rname = None, rn_in
        if r_in:
            if r_in in racks_by_id:
                res_rid, res_rname = r_in, res_rname or racks_by_id[r_in]['name']
            else:
                _conf('rack_id', f'Rack not found: {r_in}')
        elif rn_in and (mr := racks_by_name.get(rn_in.lower())):
            res_rid, res_rname = mr['id'], mr['name']
        res_dt = None
        if dt_in:
            if dt_in in dt_by_id:
                res_dt = dt_in
            else:
                _conf('device_type_id', f'DeviceType not found: {dt_in}')
        elif model and model.lower() in dt_by_model:
            res_dt = dt_by_model[model.lower()]['id']
        ex_slot = None
        if stack and m_num is not None and m_num >= 1:
            sk = (str(stack['id']), m_num)
            if sk in b_slots:
                _conf('member_number', f'Duplicate stack member slot ({stag} #{m_num}) also appears on row {b_slots[sk]}')
            else:
                b_slots[sk] = rnum
            ex_slot = active_by_slot.get(sk)
        for val, field, label, bmap, amap in ((sn, 'serial_number', 'serial number', b_sns, active_by_sn), (ptag, 'physical_asset_tag', 'physical asset tag', b_tags, active_by_tag)):
            if not val:
                continue
            k = val.lower()
            if k in bmap:
                _conf(field, f'Duplicate {label} {val} in import file (row {bmap[k]})')
            else:
                bmap[k] = rnum
            if (owner := amap.get(k)) and (not ex_slot or str(owner['id']) != str(ex_slot['id'])):
                _conf(field, f'{label.capitalize()} {val} is already assigned to another active stack member ({owner["asset_id"]} #{owner["member_number"]})')
        rkey = res_rid or res_rname.lower()
        if rkey and u_start is not None and u_start >= 1 and u_height is not None and u_height >= 1:
            u_end = u_start + u_height - 1
            for pr, ps, pe, prow in b_units:
                if pr == rkey and not (u_end < ps or u_start > pe):
                    _conf('u_start', f'Rack U range U{u_start}-U{u_end} overlaps with row {prow} (U{ps}-U{pe})')
                    break
            b_units.append((rkey, u_start, u_end, rnum))
        will_place = bool(res_rid and u_start is not None and res_dt)
        if r_confs:
            action = 'conflict'
        elif ex_slot:
            meta_same = _clean(ex_slot.get('physical_asset_tag')) == ptag and _clean(ex_slot.get('serial_number')).lower() == sn.lower() and _clean(ex_slot.get('model')) == model and int(ex_slot.get('u_height') or 1) == u_height and _clean(ex_slot.get('notes')) == notes
            place_same = (not will_place) or (_clean(ex_slot.get('rack_id')) == _clean(res_rid) and ex_slot.get('start_u') == u_start)
            action = 'existing' if (meta_same and place_same) else 'update'
        else:
            action = 'create'
        counts[action] += 1
        items.append({'row_number': rnum, 'action': action, 'asset_id': str(stack['id']) if stack else None, 'stack_asset_tag': stag, 'stack_hostname': _clean(stack.get('hostname')) if stack else '', 'member_number': m_num, 'existing_member_id': str(ex_slot['id']) if ex_slot else None, 'existing_placement_id': ex_slot.get('placement_id') if ex_slot else None, 'physical_asset_tag': ptag, 'serial_number': sn, 'model': model, 'role': role_in, 'rack_id': res_rid, 'rack_name': res_rname, 'device_type_id': res_dt, 'will_place': will_place, 'u_start': u_start, 'u_height': u_height, 'notes': notes, 'conflicts': r_confs})
    return {'summary': {'total': len(rows), **counts}, 'items': items, 'conflicts': conflicts, 'can_commit': len(conflicts) == 0}

def preview_stack_member_import(rows: list[dict[str, Any]], *, tenant_id: str = 'tenant-default') -> dict[str, Any]:
    with _with_conn() as conn:
        return _evaluate_stack_member_import(conn, rows, tenant_id=tenant_id)

def commit_stack_member_import(rows: list[dict[str, Any]], *, tenant_id: str = 'tenant-default', audit_context: dict[str, Any] | None = None) -> dict[str, Any]:
    eff_tenant = _clean(tenant_id) or 'tenant-default'
    with _with_conn(commit=True) as conn:
        preview = _evaluate_stack_member_import(conn, rows, tenant_id=eff_tenant)
        if not preview['can_commit']:
            f = preview['conflicts'][0]
            raise ValueError(f"Stack member import has {len(preview['conflicts'])} conflict(s); row {f['row_number']} ({f['field']}): {f['message']}")
        now, c_ids, u_ids, s_ids, p_ids = _utc_now(), [], [], [], []
        for item in preview['items']:
            if item['action'] == 'existing':
                s_ids.append(str(item['existing_member_id']))
                continue
            if item['action'] == 'create':
                mid = f"stack-member-{uuid.uuid4().hex[:12]}"
                _insert_member(conn, member_id=mid, asset_id=item['asset_id'], member_number=item['member_number'], phys_tag=item['physical_asset_tag'], sn=item['serial_number'], model=item['model'], u_height=item['u_height'], role=item['role'], source='import', notes=item['notes'], tenant_id=eff_tenant, now=now)
                c_ids.append(mid)
                ex_pid = None
            elif item['action'] == 'update':
                mid = str(item['existing_member_id'])
                conn.execute('UPDATE asset_stack_members SET physical_asset_tag = ?, serial_number = ?, model = ?, u_height = ?, notes = ?, updated_at = ? WHERE id = ?', (item['physical_asset_tag'], item['serial_number'], item['model'], item['u_height'], item['notes'], now, mid))
                u_ids.append(mid)
                ex_pid = item.get('existing_placement_id')
            else:
                continue
            if item.get('will_place'):
                dname = f"{item.get('stack_hostname') or item.get('stack_asset_tag') or item['asset_id']} / Member {item['member_number']}"
                kw = dict(rack_id=item['rack_id'], device_type_id=item['device_type_id'], start_u=item['u_start'], height_u=item['u_height'], asset_id=item['asset_id'], stack_member_id=mid, serial_number=item['serial_number'], placement_source='asset_import', commit=False)
                if ex_pid:
                    rack_placement_service.move(conn, str(ex_pid), **kw)
                    p_ids.append(str(ex_pid))
                else:
                    p_ids.append(str(rack_placement_service.install(conn, name=dname, **kw)['id']))
        _audit(conn, audit_context, 'asset.stack_members.import', f'Imported stack members: created={len(c_ids)}, updated={len(u_ids)}, unchanged={len(s_ids)}, placed={len(p_ids)}', target_type='asset_stack_members')
        return {'ok': True, 'created': len(c_ids), 'updated': len(u_ids), 'unchanged': len(s_ids), 'placed': len(p_ids), 'created_ids': c_ids, 'updated_ids': u_ids, 'placed_ids': p_ids}

def reconcile_stack_members_with_snmp(asset_id: str) -> dict[str, Any]:
    aid = _clean(asset_id)
    with _with_conn(commit=True) as conn:
        members = [_dict_row(r) for r in conn.execute(f"SELECT {_MEMBER_COLS} FROM asset_stack_members WHERE asset_id = ? AND status = 'active' ORDER BY member_number", (aid,)).fetchall()]
        observed = [_dict_row(r) for r in conn.execute(f'SELECT {_CHASSIS_COLS} FROM asset_chassis_members WHERE asset_id = ? ORDER BY entity_index', (aid,)).fetchall()]
        now = _utc_now()
        obs_by_sn = {_clean(o['serial_number']).lower(): o for o in observed if _clean(o['serial_number']) and _valid_serial_number(_clean(o['serial_number']))}
        obs_by_idx = {int(o['entity_index']): o for o in observed}
        matched_idx, matched, missing, mismatched, unmatched = set(), [], [], [], []
        for m in members:
            msn = _clean(m['serial_number']).lower()
            if msn and (mo := obs_by_sn.get(msn)):
                eidx = int(mo['entity_index'])
                matched_idx.add(eidx)
                conn.execute("UPDATE asset_stack_members SET entity_index = ?, last_reconciled_at = ?, last_seen_at = ?, presence_status = 'online', reconciliation_status = 'matched', observed_serial_number = ?, updated_at = ? WHERE id = ?", (eidx, now, now, _clean(mo['serial_number']), now, m['id']))
                matched.append({'member_id': m['id'], 'member_number': m['member_number'], 'physical_asset_tag': m['physical_asset_tag'], 'serial_number': m['serial_number'], 'entity_index': eidx})
            else:
                unmatched.append(m)
        for m in unmatched:
            msn, so = _clean(m['serial_number']).lower(), obs_by_idx.get(int(m['member_number']))
            if so and int(so['entity_index']) not in matched_idx and _clean(so['serial_number']) and msn:
                eidx = int(so['entity_index'])
                matched_idx.add(eidx)
                conn.execute("UPDATE asset_stack_members SET entity_index = ?, last_reconciled_at = ?, last_seen_at = ?, presence_status = 'online', reconciliation_status = 'sn_mismatch', observed_serial_number = ?, updated_at = ? WHERE id = ?", (eidx, now, now, _clean(so['serial_number']), now, m['id']))
                mismatched.append({'member_id': m['id'], 'member_number': m['member_number'], 'registered_sn': m['serial_number'], 'observed_sn': so['serial_number'], 'entity_index': eidx})
            else:
                conn.execute("UPDATE asset_stack_members SET last_reconciled_at = ?, presence_status = 'offline', reconciliation_status = 'missing_in_snmp', updated_at = ? WHERE id = ?", (now, now, m['id']))
                missing.append({'member_id': m['id'], 'member_number': m['member_number'], 'physical_asset_tag': m['physical_asset_tag'], 'serial_number': m['serial_number']})
        unreg = [{'entity_index': int(o['entity_index']), 'serial_number': _clean(o['serial_number']), 'model': _clean(o['model']), 'entity_name': _clean(o['entity_name']), 'collected_at': str(o['collected_at'])} for o in observed if int(o['entity_index']) not in matched_idx]
        return {'asset_id': aid, 'reconciled_at': now, 'matched_members': matched, 'missing_members': missing, 'mismatched_members': mismatched, 'unregistered_chassis': unreg}

def replace_stack_member(member_id: str, *, new_serial_number: str, new_physical_asset_tag: str = '', new_model: str = '', notes: str = '', transfer_placement: bool = False, audit_context: dict[str, Any] | None = None) -> dict[str, Any]:
    nid, new_sn, new_tag = _clean(member_id), _clean(new_serial_number), _clean(new_physical_asset_tag)
    if not new_sn:
        raise ValueError('Replacement chassis requires a non-empty serial_number')
    with _with_conn(commit=True) as conn:
        old_r = conn.execute(f'SELECT {_MEMBER_COLS} FROM asset_stack_members WHERE id = ? FOR UPDATE', (nid,)).fetchone()
        if not old_r:
            raise LookupError(f'Stack member not found: {nid}')
        old = _dict_row(old_r)
        if str(old['status']) != 'active':
            raise ValueError('Only an active stack member can be replaced')
        if _clean(old['serial_number']).lower() == new_sn.lower():
            raise ValueError('Replacement serial_number must differ from the retiring chassis')
        tenant = _clean(old['tenant_id']) or 'tenant-default'
        if conn.execute("SELECT id FROM asset_stack_members WHERE status = 'active' AND COALESCE(tenant_id, 'tenant-default') = ? AND lower(serial_number) = lower(?) AND id <> ?", (tenant, new_sn, nid)).fetchone():
            raise ValueError(f'Serial number {new_sn} is already active on another stack member')
        old_p = conn.execute('SELECT id FROM rack_devices WHERE stack_member_id = ? LIMIT 1', (nid,)).fetchone()
        old_pid = _clean(_dict_row(old_p).get('id')) if old_p else ''
        now, new_id = _utc_now(), f'stack-member-{uuid.uuid4().hex[:12]}'
        conn.execute("UPDATE asset_stack_members SET status = 'replaced', retired_at = ?, updated_at = ? WHERE id = ?", (now, now, nid))
        _insert_member(conn, member_id=new_id, asset_id=old['asset_id'], member_number=int(old['member_number']), phys_tag=new_tag, sn=new_sn, model=_clean(new_model) or _clean(old['model']), u_height=int(old['u_height'] or 1), role=_clean(old.get('role')) or 'unknown', notes=_clean(notes), tenant_id=tenant, now=now)
        conn.execute('UPDATE asset_stack_members SET replaced_by_id = ? WHERE id = ?', (new_id, nid))
        transferred = False
        if transfer_placement and old_pid:
            rack_placement_service.move(conn, old_pid, commit=False, stack_member_id=new_id, serial_number=new_sn)
            transferred = True
        _audit(conn, audit_context, 'asset.stack_member.replace', f'Replaced stack member {old["asset_id"]} #{old["member_number"]} ({old["serial_number"]} -> {new_sn}, transfer_placement={transferred})', target_id=new_id, severity='warning')
        return {'retired_member': get_stack_member(nid, conn=conn), 'new_member': get_stack_member(new_id, conn=conn), 'placement_transferred': transferred, 'old_placement_id': old_pid or None}

__all__ = [
    'VALID_IDENTITY_STATUSES', 'VALID_MEMBER_ROLES', 'VALID_MEMBER_SOURCES', 'VALID_PRESENCE_STATUSES',
    'commit_stack_member_import', 'create_stack_member', 'get_stack_member', 'get_stack_member_counts_map',
    'list_stack_members', 'preview_stack_member_import', 'reconcile_stack_members_with_snmp',
    'replace_stack_member', 'sync_stack_members_from_chassis_observations', 'update_stack_member',
]
