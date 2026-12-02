"""Stack member physical asset ledger, idempotent import, SNMP reconciliation, and replacement.

``rack_devices`` is the single authoritative write source for rack placement.
This service manages physical stack member metadata and SNMP identity
reconciliation, reads authoritative placements via LEFT JOIN ``rack_devices``,
and routes any placement mutations through ``rack_placement_service``.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from database import get_db_connection
from services import rack_placement_service
from services.asset_chassis_serial_service import _valid_serial_number
from services.audit_service import log_audit_event

VALID_MEMBER_ROLES = frozenset({'master', 'standby', 'member', 'unknown'})
VALID_PRESENCE_STATUSES = frozenset({'online', 'offline', 'unknown'})
VALID_IDENTITY_STATUSES = frozenset({'confirmed', 'pending_verification', 'sn_conflict'})
VALID_MEMBER_SOURCES = frozenset({'snmp', 'manual', 'import', 'migration'})

_MEMBER_QUERY_BATCH_SIZE = 500
_MEMBER_NUMBER_RE = re.compile(
    r'(?:member|stack|slot|switch|chassis|unit)\s*#?\s*(\d+)',
    re.IGNORECASE,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _format_timestamp(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    text = str(value or '').strip()
    return text or _utc_now()


def _clean(value: Any) -> str:
    return str(value or '').strip()


def _clean_int(value: Any) -> int | None:
    if value is None or str(value).strip() == '':
        return None
    return int(str(value).strip())


def _dict_row(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    if hasattr(row, 'keys'):
        return {k: row[k] for k in row.keys()}
    return dict(row)


def _resolve_asset_tenant(conn, asset_id: str) -> str:
    row = conn.execute(
        """SELECT COALESCE(NULLIF(d.tenant_id, ''), NULLIF(s.tenant_id, ''), 'tenant-default') AS tenant_id
             FROM physical_assets pa
             LEFT JOIN devices d ON d.asset_id = pa.id
             LEFT JOIN sites s ON s.id = pa.site_id
            WHERE pa.id = ?
            LIMIT 1""",
        (asset_id,),
    ).fetchone()
    if not row:
        return 'tenant-default'
    data = _dict_row(row)
    return _clean(data.get('tenant_id')) or 'tenant-default'


def _format_member_row(row: Any) -> dict[str, Any]:
    raw = _dict_row(row)
    placement_id = _clean(raw.pop('placement_id', None)) or None
    is_placed = placement_id is not None

    resolved_rack_id = _clean(raw.pop('placed_rack_id', None)) or None
    resolved_rack_name = _clean(raw.pop('placed_rack_name', None))
    placed_start_u = raw.pop('placed_start_u', None)
    placed_height_u = raw.pop('placed_height_u', None)
    placed_position = _clean(raw.pop('placed_position', None)) or None
    placed_mount_kind = _clean(raw.pop('placed_mount_kind', None)) or None
    placed_status = _clean(raw.pop('placed_placement_status', None)) or None

    member_u_height = int(raw.get('u_height') or 1)
    effective_height_u = (
        int(placed_height_u)
        if is_placed and placed_height_u not in (None, '')
        else member_u_height
    )

    # Authoritative placement always comes from rack_devices LEFT JOIN.
    raw['placement_id'] = placement_id
    raw['is_placed'] = is_placed
    raw['rack_id'] = resolved_rack_id if is_placed else None
    raw['rack_name'] = resolved_rack_name if is_placed else ''
    raw['start_u'] = placed_start_u if is_placed else None
    raw['u_start'] = placed_start_u if is_placed else None
    raw['height_u'] = effective_height_u
    raw['u_height'] = member_u_height
    raw['position'] = placed_position if is_placed else None
    raw['mount_kind'] = placed_mount_kind if is_placed else None
    raw['placement_status'] = (placed_status or 'confirmed') if is_placed else 'unplaced'
    raw['role'] = _clean(raw.get('role')) or 'unknown'
    raw['presence_status'] = _clean(raw.get('presence_status')) or 'unknown'
    raw['identity_status'] = _clean(raw.get('identity_status')) or 'confirmed'
    raw['source'] = _clean(raw.get('source')) or 'manual'
    raw['observed_serial_number'] = _clean(raw.get('observed_serial_number'))
    raw['evidence_json'] = raw.get('evidence_json') or '{}'
    return raw


_MEMBER_SELECT_SQL = """
    SELECT m.*,
           rd.id AS placement_id,
           rd.rack_id AS placed_rack_id,
           COALESCE(NULLIF(r.name, ''), NULLIF(r.rack_name, ''), NULLIF(r.rack_code, ''), '') AS placed_rack_name,
           rd.start_u AS placed_start_u,
           rd.height_u AS placed_height_u,
           rd.position AS placed_position,
           rd.mount_kind AS placed_mount_kind,
           rd.placement_status AS placed_placement_status
      FROM asset_stack_members m
      LEFT JOIN rack_devices rd ON rd.stack_member_id = m.id
      LEFT JOIN racks r ON r.id = rd.rack_id
"""


def get_stack_member(member_id: str, *, conn=None) -> dict[str, Any] | None:
    """Return a single stack member with authoritative rack_devices placement."""
    normalized_id = _clean(member_id)
    if not normalized_id:
        return None
    owns_conn = conn is None
    active_conn = get_db_connection() if owns_conn else conn
    try:
        row = active_conn.execute(
            f"{_MEMBER_SELECT_SQL} WHERE m.id = ?",
            (normalized_id,),
        ).fetchone()
        return _format_member_row(row) if row else None
    finally:
        if owns_conn:
            active_conn.close()


def list_stack_members(
    asset_id: str,
    *,
    include_history: bool = False,
    conn=None,
) -> list[dict[str, Any]]:
    """Return physical chassis member records with authoritative rack placement."""
    normalized_id = _clean(asset_id)
    if not normalized_id:
        return []
    owns_conn = conn is None
    active_conn = get_db_connection() if owns_conn else conn
    try:
        status_clause = '' if include_history else " AND m.status = 'active'"
        rows = active_conn.execute(
            f"""{_MEMBER_SELECT_SQL}
                 WHERE m.asset_id = ?{status_clause}
                 ORDER BY CASE WHEN m.status = 'active' THEN 0 ELSE 1 END,
                          m.member_number ASC, m.created_at DESC""",
            (normalized_id,),
        ).fetchall()
        return [_format_member_row(row) for row in rows]
    finally:
        if owns_conn:
            active_conn.close()


def get_stack_member_counts_map(
    conn,
    asset_ids: Sequence[Any],
) -> dict[str, dict[str, int]]:
    """Batch-load active stack member counts and placed/unplaced counts per asset."""
    normalized_ids = list(
        dict.fromkeys(_clean(asset_id) for asset_id in asset_ids if _clean(asset_id))
    )
    result: dict[str, dict[str, int]] = {
        aid: {
            'stack_member_count': 0,
            'placed_member_count': 0,
            'unplaced_member_count': 0,
        }
        for aid in normalized_ids
    }
    if not normalized_ids:
        return result

    for start in range(0, len(normalized_ids), _MEMBER_QUERY_BATCH_SIZE):
        batch = normalized_ids[start : start + _MEMBER_QUERY_BATCH_SIZE]
        placeholders = ', '.join('?' for _ in batch)
        rows = conn.execute(
            f"""SELECT m.asset_id,
                       COUNT(*) AS stack_member_count,
                       COUNT(rd.id) AS placed_member_count
                  FROM asset_stack_members m
                  LEFT JOIN rack_devices rd ON rd.stack_member_id = m.id
                 WHERE m.status = 'active'
                   AND m.asset_id IN ({placeholders})
                 GROUP BY m.asset_id""",
            tuple(batch),
        ).fetchall()
        for row in rows:
            data = _dict_row(row)
            aid = _clean(data.get('asset_id'))
            if aid not in result:
                continue
            total = int(data.get('stack_member_count') or 0)
            placed = int(data.get('placed_member_count') or 0)
            result[aid] = {
                'stack_member_count': total,
                'placed_member_count': placed,
                'unplaced_member_count': max(0, total - placed),
            }
    return result


def create_stack_member(
    asset_id: str,
    *,
    member_number: int | None = None,
    serial_number: str = '',
    physical_asset_tag: str = '',
    model: str = '',
    u_height: int = 1,
    role: str = 'unknown',
    notes: str = '',
    source: str = 'manual',
    tenant_id: str | None = None,
    audit_context: dict[str, Any] | None = None,
    conn=None,
) -> dict[str, Any]:
    """Create a physical stack member record (metadata only; never writes rack placement)."""
    normalized_asset_id = _clean(asset_id)
    if not normalized_asset_id:
        raise ValueError('asset_id is required')

    normalized_role = _clean(role).lower() or 'unknown'
    if normalized_role not in VALID_MEMBER_ROLES:
        raise ValueError(f'role must be one of {sorted(VALID_MEMBER_ROLES)}')
    normalized_source = _clean(source).lower() or 'manual'
    if normalized_source not in VALID_MEMBER_SOURCES:
        raise ValueError(f'source must be one of {sorted(VALID_MEMBER_SOURCES)}')

    height_val = _clean_int(u_height)
    if height_val is None or height_val < 1:
        raise ValueError('u_height must be an integer >= 1')

    sn = _clean(serial_number)
    phys_tag = _clean(physical_asset_tag)
    model_text = _clean(model)
    notes_text = _clean(notes)

    owns_conn = conn is None
    active_conn = get_db_connection() if owns_conn else conn
    try:
        asset_row = active_conn.execute(
            'SELECT id, model FROM physical_assets WHERE id = ? FOR UPDATE',
            (normalized_asset_id,),
        ).fetchone()
        if not asset_row:
            raise LookupError(f'Logical asset not found: {normalized_asset_id}')
        asset_data = _dict_row(asset_row)

        effective_tenant = _clean(tenant_id) or _resolve_asset_tenant(active_conn, normalized_asset_id)

        if member_number is None:
            max_row = active_conn.execute(
                """SELECT COALESCE(MAX(member_number), 0) AS max_num
                     FROM asset_stack_members
                    WHERE asset_id = ? AND status = 'active'""",
                (normalized_asset_id,),
            ).fetchone()
            target_member_number = int(_dict_row(max_row).get('max_num') or 0) + 1
        else:
            parsed_num = _clean_int(member_number)
            if parsed_num is None or parsed_num < 1:
                raise ValueError('member_number must be an integer >= 1')
            target_member_number = parsed_num
            dup_slot = active_conn.execute(
                """SELECT id FROM asset_stack_members
                    WHERE asset_id = ? AND member_number = ? AND status = 'active'""",
                (normalized_asset_id, target_member_number),
            ).fetchone()
            if dup_slot:
                raise ValueError(
                    f'Active stack member #{target_member_number} already exists for asset {normalized_asset_id}'
                )

        if sn:
            dup_sn = active_conn.execute(
                """SELECT id, asset_id, member_number FROM asset_stack_members
                    WHERE status = 'active'
                      AND COALESCE(tenant_id, 'tenant-default') = ?
                      AND lower(serial_number) = lower(?)""",
                (effective_tenant, sn),
            ).fetchone()
            if dup_sn:
                dup_data = _dict_row(dup_sn)
                raise ValueError(
                    f'Serial number {sn} is already active on stack member '
                    f'({dup_data["asset_id"]} #{dup_data["member_number"]})'
                )

        if phys_tag:
            dup_tag = active_conn.execute(
                """SELECT id, asset_id, member_number FROM asset_stack_members
                    WHERE status = 'active'
                      AND COALESCE(tenant_id, 'tenant-default') = ?
                      AND lower(physical_asset_tag) = lower(?)""",
                (effective_tenant, phys_tag),
            ).fetchone()
            if dup_tag:
                dup_data = _dict_row(dup_tag)
                raise ValueError(
                    f'Physical asset tag {phys_tag} is already active on stack member '
                    f'({dup_data["asset_id"]} #{dup_data["member_number"]})'
                )

        now = _utc_now()
        member_id = f'stack-member-{uuid.uuid4().hex[:12]}'
        effective_model = model_text or _clean(asset_data.get('model'))
        active_conn.execute(
            """INSERT INTO asset_stack_members (
                   id, asset_id, member_number, physical_asset_tag, serial_number,
                   model, rack_id, rack_name, u_start, u_height, status,
                   role, presence_status, identity_status, source,
                   observed_serial_number, evidence_json,
                   notes, tenant_id, created_at, updated_at
               ) VALUES (
                   ?, ?, ?, ?, ?,
                   ?, NULL, '', NULL, ?, 'active',
                   ?, 'unknown', 'confirmed', ?,
                   '', '{}',
                   ?, ?, ?, ?
               )""",
            (
                member_id, normalized_asset_id, target_member_number, phys_tag, sn,
                effective_model, height_val,
                normalized_role, normalized_source,
                notes_text, effective_tenant, now, now,
            ),
        )

        if audit_context:
            log_audit_event(
                event_type='asset.stack_member.create',
                category='cmdb',
                severity='info',
                status='success',
                summary=f'Created stack member {normalized_asset_id} #{target_member_number}',
                actor_username=audit_context.get('actor_username'),
                actor_role=audit_context.get('actor_role'),
                target_type='asset_stack_member',
                target_id=member_id,
                conn=active_conn,
            )

        if owns_conn:
            active_conn.commit()
        created = get_stack_member(member_id, conn=active_conn)
        assert created is not None
        return created
    except Exception:
        if owns_conn:
            active_conn.rollback()
        raise
    finally:
        if owns_conn:
            active_conn.close()


def update_stack_member(
    member_id: str,
    *,
    member_number: int | None = None,
    serial_number: str | None = None,
    physical_asset_tag: str | None = None,
    model: str | None = None,
    u_height: int | None = None,
    role: str | None = None,
    notes: str | None = None,
    identity_status: str | None = None,
    audit_context: dict[str, Any] | None = None,
    conn=None,
) -> dict[str, Any]:
    """Update stack member metadata only (never writes rack placement fields)."""
    normalized_id = _clean(member_id)
    if not normalized_id:
        raise LookupError('Stack member id is required')

    owns_conn = conn is None
    active_conn = get_db_connection() if owns_conn else conn
    try:
        row = active_conn.execute(
            'SELECT * FROM asset_stack_members WHERE id = ? FOR UPDATE',
            (normalized_id,),
        ).fetchone()
        if not row:
            raise LookupError(f'Stack member not found: {normalized_id}')
        existing = _dict_row(row)
        if _clean(existing.get('status')) != 'active':
            raise ValueError('Only an active stack member can be updated')

        tenant = _clean(existing.get('tenant_id')) or 'tenant-default'
        asset_id = _clean(existing.get('asset_id'))
        updates: dict[str, Any] = {}

        if member_number is not None:
            parsed_num = _clean_int(member_number)
            if parsed_num is None or parsed_num < 1:
                raise ValueError('member_number must be an integer >= 1')
            if parsed_num != int(existing['member_number']):
                dup_slot = active_conn.execute(
                    """SELECT id FROM asset_stack_members
                        WHERE asset_id = ? AND member_number = ?
                          AND status = 'active' AND id <> ?""",
                    (asset_id, parsed_num, normalized_id),
                ).fetchone()
                if dup_slot:
                    raise ValueError(
                        f'Active stack member #{parsed_num} already exists for asset {asset_id}'
                    )
                updates['member_number'] = parsed_num

        if serial_number is not None:
            sn = _clean(serial_number)
            if sn and sn.lower() != _clean(existing.get('serial_number')).lower():
                dup_sn = active_conn.execute(
                    """SELECT id, asset_id, member_number FROM asset_stack_members
                        WHERE status = 'active'
                          AND COALESCE(tenant_id, 'tenant-default') = ?
                          AND lower(serial_number) = lower(?) AND id <> ?""",
                    (tenant, sn, normalized_id),
                ).fetchone()
                if dup_sn:
                    dup_data = _dict_row(dup_sn)
                    raise ValueError(
                        f'Serial number {sn} is already active on stack member '
                        f'({dup_data["asset_id"]} #{dup_data["member_number"]})'
                    )
            updates['serial_number'] = sn

        if physical_asset_tag is not None:
            phys_tag = _clean(physical_asset_tag)
            if phys_tag and phys_tag.lower() != _clean(existing.get('physical_asset_tag')).lower():
                dup_tag = active_conn.execute(
                    """SELECT id, asset_id, member_number FROM asset_stack_members
                        WHERE status = 'active'
                          AND COALESCE(tenant_id, 'tenant-default') = ?
                          AND lower(physical_asset_tag) = lower(?) AND id <> ?""",
                    (tenant, phys_tag, normalized_id),
                ).fetchone()
                if dup_tag:
                    dup_data = _dict_row(dup_tag)
                    raise ValueError(
                        f'Physical asset tag {phys_tag} is already active on stack member '
                        f'({dup_data["asset_id"]} #{dup_data["member_number"]})'
                    )
            updates['physical_asset_tag'] = phys_tag

        if model is not None:
            updates['model'] = _clean(model)

        if u_height is not None:
            parsed_h = _clean_int(u_height)
            if parsed_h is None or parsed_h < 1:
                raise ValueError('u_height must be an integer >= 1')
            updates['u_height'] = parsed_h

        if role is not None:
            normalized_role = _clean(role).lower() or 'unknown'
            if normalized_role not in VALID_MEMBER_ROLES:
                raise ValueError(f'role must be one of {sorted(VALID_MEMBER_ROLES)}')
            updates['role'] = normalized_role

        if notes is not None:
            updates['notes'] = _clean(notes)

        if identity_status is not None:
            normalized_identity = _clean(identity_status).lower()
            if normalized_identity not in VALID_IDENTITY_STATUSES:
                raise ValueError(
                    f'identity_status must be one of {sorted(VALID_IDENTITY_STATUSES)}'
                )
            updates['identity_status'] = normalized_identity

        if updates:
            now = _utc_now()
            assignments = ', '.join(f'{col} = ?' for col in updates)
            active_conn.execute(
                f'UPDATE asset_stack_members SET {assignments}, updated_at = ? WHERE id = ?',
                (*updates.values(), now, normalized_id),
            )
            if audit_context:
                log_audit_event(
                    event_type='asset.stack_member.update',
                    category='cmdb',
                    severity='info',
                    status='success',
                    summary=f'Updated stack member {asset_id} #{updates.get("member_number", existing["member_number"])}',
                    actor_username=audit_context.get('actor_username'),
                    actor_role=audit_context.get('actor_role'),
                    target_type='asset_stack_member',
                    target_id=normalized_id,
                    conn=active_conn,
                )

        if owns_conn:
            active_conn.commit()
        updated = get_stack_member(normalized_id, conn=active_conn)
        assert updated is not None
        return updated
    except Exception:
        if owns_conn:
            active_conn.rollback()
        raise
    finally:
        if owns_conn:
            active_conn.close()


def _infer_member_role(entity_name: str, entity_description: str) -> str:
    combined = f'{entity_name} {entity_description}'.casefold()
    if any(token in combined for token in ('master', 'primary', 'active supervisor', 'role:active')):
        return 'master'
    if any(token in combined for token in ('standby', 'backup', 'secondary')):
        return 'standby'
    if any(token in combined for token in ('slave', 'subordinate', 'member')):
        return 'member'
    return 'unknown'


def _assign_observation_member_numbers(observations: list[dict[str, Any]]) -> list[int]:
    """Derive deterministic positive member numbers from SNMP chassis observations."""
    extracted: list[int | None] = []
    for obs in observations:
        text = f"{_clean(obs.get('entity_name'))} {_clean(obs.get('entity_description'))}"
        match = _MEMBER_NUMBER_RE.search(text)
        extracted.append(int(match.group(1)) if match else None)

    if extracted and all(val is not None for val in extracted):
        nums = [int(val) for val in extracted if val is not None]
        if len(set(nums)) == len(nums):
            if min(nums) == 0:
                return [n + 1 for n in nums]
            if min(nums) >= 1:
                return nums
    return list(range(1, len(observations) + 1))


def sync_stack_members_from_chassis_observations(
    conn,
    asset_id: str,
    *,
    observed_at: Any = None,
    source: str = 'snmp',
    observation_status: str = 'complete',
    absent_indices: Sequence[int] = (),
    missing_sn_indices: Sequence[int] = (),
) -> dict[str, Any]:
    """Idempotently materialize and reconcile ``asset_stack_members`` from ``asset_chassis_members``.

    Runs inside the caller's transaction (never commits or closes ``conn``):
    - Matches existing active members by valid serial number first so member IDs
      and ``rack_devices`` placements survive master/standby role changes and
      member number swaps.
    - Performs member number swaps in two phases with positive temporary offsets
      (satisfying ``CHECK (member_number >= 1)`` and ``uq_asset_stack_members_active_slot``).
    - Handles cross-asset or intra-asset duplicate serial numbers safely without
      violating ``uq_asset_stack_members_active_sn`` by keeping ``serial_number=''``,
      storing the observed value in ``observed_serial_number``, and setting
      ``identity_status='sn_conflict'``.
    - Marks missing members ``presence_status='offline'`` (or ``'unknown'`` on
      failed/timeout polls) and NEVER deletes members or uninstalls placements.
    - Never guesses ``rack_id`` or ``u_start`` for newly discovered members.
    """
    normalized_id = _clean(asset_id)
    now_iso = _format_timestamp(observed_at)
    effective_source = _clean(source).lower() or 'snmp'
    if effective_source not in VALID_MEMBER_SOURCES:
        effective_source = 'snmp'
    obs_status = _clean(observation_status).lower() or 'complete'

    if not normalized_id:
        return {
            'asset_id': '',
            'synced_at': now_iso,
            'created': 0,
            'updated': 0,
            'offline': 0,
            'conflicts': 0,
            'created_ids': [],
            'updated_ids': [],
            'offline_ids': [],
            'conflict_ids': [],
        }

    tenant_id = _resolve_asset_tenant(conn, normalized_id)
    existing_members = [
        _dict_row(r)
        for r in conn.execute(
            """SELECT * FROM asset_stack_members
                WHERE asset_id = ? AND status = 'active'
                ORDER BY member_number ASC
                FOR UPDATE""",
            (normalized_id,),
        ).fetchall()
    ]

    # Failed/timeout poll: keep every member and placement, only soften presence to unknown.
    if obs_status == 'failed':
        updated_ids: list[str] = []
        for member in existing_members:
            next_presence = (
                'offline'
                if _clean(member.get('presence_status')) == 'offline'
                else 'unknown'
            )
            conn.execute(
                """UPDATE asset_stack_members
                      SET presence_status = ?, updated_at = ?
                    WHERE id = ?""",
                (next_presence, now_iso, member['id']),
            )
            updated_ids.append(str(member['id']))
        return {
            'asset_id': normalized_id,
            'synced_at': now_iso,
            'created': 0,
            'updated': len(updated_ids),
            'offline': 0,
            'conflicts': 0,
            'created_ids': [],
            'updated_ids': updated_ids,
            'offline_ids': [],
            'conflict_ids': [],
        }

    observations = [
        _dict_row(r)
        for r in conn.execute(
            """SELECT entity_index, serial_number, entity_name,
                      entity_description, model, collected_at
                 FROM asset_chassis_members
                WHERE asset_id = ?
                ORDER BY entity_index ASC""",
            (normalized_id,),
        ).fetchall()
    ]

    desired_numbers = _assign_observation_member_numbers(observations)

    # Cross-asset active SN ownership map (same tenant) to prevent uq_asset_stack_members_active_sn crash.
    other_sn_rows = conn.execute(
        """SELECT id, asset_id, member_number, serial_number
             FROM asset_stack_members
            WHERE status = 'active'
              AND COALESCE(tenant_id, 'tenant-default') = ?
              AND asset_id <> ?
              AND btrim(serial_number) <> ''""",
        (tenant_id, normalized_id),
    ).fetchall()
    other_tenant_sn_map = {
        _clean(_dict_row(r).get('serial_number')).lower(): _dict_row(r)
        for r in other_sn_rows
        if _clean(_dict_row(r).get('serial_number'))
    }

    existing_by_id = {str(m['id']): m for m in existing_members}
    existing_by_sn = {
        _clean(m.get('serial_number')).lower(): m
        for m in existing_members
        if _clean(m.get('serial_number'))
    }
    existing_conflict_by_obs_sn = {
        _clean(m.get('observed_serial_number')).lower(): m
        for m in existing_members
        if _clean(m.get('identity_status')) == 'sn_conflict'
        and _clean(m.get('observed_serial_number'))
    }
    existing_by_entity_index = {
        int(m['entity_index']): m
        for m in existing_members
        if m.get('entity_index') is not None
    }
    existing_by_slot = {int(m['member_number']): m for m in existing_members}

    matched_member_ids: set[str] = set()
    claimed_batch_sns: set[str] = set()
    # Plan updates for matched existing members and inserts for new members.
    matched_plans: list[dict[str, Any]] = []
    new_plans: list[dict[str, Any]] = []
    conflict_ids: list[str] = []

    for obs, desired_num in zip(observations, desired_numbers):
        entity_idx = int(obs['entity_index'])
        raw_sn = _clean(obs.get('serial_number'))
        sn_is_valid = bool(raw_sn) and _valid_serial_number(raw_sn)
        sn_key = raw_sn.lower() if sn_is_valid else ''
        entity_name = _clean(obs.get('entity_name'))
        entity_desc = _clean(obs.get('entity_description'))
        obs_model = _clean(obs.get('model'))
        inferred_role = _infer_member_role(entity_name, entity_desc)
        evidence_payload: dict[str, Any] = {
            'entity_index': entity_idx,
            'entity_name': entity_name,
            'entity_description': entity_desc,
            'model': obs_model,
            'observed_serial_number': raw_sn,
            'collected_at': _format_timestamp(obs.get('collected_at') or now_iso),
        }

        # Pass 1: match by valid SN first (confirmed member or existing sn_conflict member).
        if sn_is_valid:
            owner_other = other_tenant_sn_map.get(sn_key)
            dup_in_batch = sn_key in claimed_batch_sns
            if owner_other is None and not dup_in_batch:
                existing = existing_by_sn.get(sn_key)
                if existing and str(existing['id']) not in matched_member_ids:
                    claimed_batch_sns.add(sn_key)
                    mid = str(existing['id'])
                    matched_member_ids.add(mid)
                    final_role = (
                        inferred_role
                        if inferred_role != 'unknown'
                        else (_clean(existing.get('role')) or 'unknown')
                    )
                    matched_plans.append({
                        'member': existing,
                        'member_id': mid,
                        'desired_member_number': desired_num,
                        'role': final_role,
                        'presence_status': 'online',
                        'identity_status': 'confirmed',
                        'reconciliation_status': 'matched',
                        'entity_index': entity_idx,
                        'observed_serial_number': raw_sn,
                        'model': obs_model or _clean(existing.get('model')),
                        'evidence_json': json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                    })
                    continue

                # Brand-new valid, unique SN for this logical asset.
                claimed_batch_sns.add(sn_key)
                new_plans.append({
                    'desired_member_number': desired_num,
                    'serial_number': raw_sn,
                    'observed_serial_number': raw_sn,
                    'model': obs_model,
                    'role': inferred_role,
                    'presence_status': 'online',
                    'identity_status': 'confirmed',
                    'reconciliation_status': 'matched',
                    'entity_index': entity_idx,
                    'evidence_json': json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                    'is_conflict': False,
                })
                continue

            # Cross-asset or intra-asset duplicate SN conflict: NEVER overwrite existing owner or crash!
            if owner_other is not None:
                evidence_payload['conflict_owner_asset_id'] = _clean(owner_other.get('asset_id'))
                evidence_payload['conflict_owner_member_id'] = _clean(owner_other.get('id'))
                evidence_payload['conflict_reason'] = 'cross_asset_duplicate_sn'
            else:
                evidence_payload['conflict_reason'] = 'intra_asset_duplicate_sn'

            # Reuse existing sn_conflict member on this asset idempotently if already tracked.
            existing_conflict = existing_conflict_by_obs_sn.get(sn_key)
            if existing_conflict is None:
                cand = existing_by_entity_index.get(entity_idx)
                if (
                    cand
                    and str(cand['id']) not in matched_member_ids
                    and _clean(cand.get('identity_status')) == 'sn_conflict'
                ):
                    existing_conflict = cand

            if existing_conflict and str(existing_conflict['id']) not in matched_member_ids:
                mid = str(existing_conflict['id'])
                matched_member_ids.add(mid)
                final_role = (
                    inferred_role
                    if inferred_role != 'unknown'
                    else (_clean(existing_conflict.get('role')) or 'unknown')
                )
                matched_plans.append({
                    'member': existing_conflict,
                    'member_id': mid,
                    'desired_member_number': int(existing_conflict['member_number']),
                    'role': final_role,
                    'presence_status': 'online',
                    'identity_status': 'sn_conflict',
                    'reconciliation_status': 'sn_mismatch',
                    'entity_index': entity_idx,
                    'observed_serial_number': raw_sn,
                    'model': obs_model or _clean(existing_conflict.get('model')),
                    'evidence_json': json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                    'is_conflict': True,
                })
            else:
                new_plans.append({
                    'desired_member_number': desired_num,
                    'serial_number': '',  # Keep empty to satisfy uq_asset_stack_members_active_sn
                    'observed_serial_number': raw_sn,
                    'model': obs_model,
                    'role': inferred_role,
                    'presence_status': 'online',
                    'identity_status': 'sn_conflict',
                    'reconciliation_status': 'sn_mismatch',
                    'entity_index': entity_idx,
                    'evidence_json': json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                    'is_conflict': True,
                })
            continue

        # Invalid or missing SN observation: never overwrite a confirmed member's SN!
        evidence_payload['verification_reason'] = 'missing_or_invalid_serial_number'
        cand = existing_by_entity_index.get(entity_idx) or existing_by_slot.get(desired_num)
        if cand and str(cand['id']) not in matched_member_ids:
            mid = str(cand['id'])
            matched_member_ids.add(mid)
            final_role = (
                inferred_role
                if inferred_role != 'unknown'
                else (_clean(cand.get('role')) or 'unknown')
            )
            matched_plans.append({
                'member': cand,
                'member_id': mid,
                'desired_member_number': int(cand['member_number']),
                'role': final_role,
                'presence_status': 'online',
                'identity_status': 'pending_verification',
                'reconciliation_status': 'unverified',
                'entity_index': entity_idx,
                'observed_serial_number': raw_sn,
                'model': obs_model or _clean(cand.get('model')),
                'evidence_json': json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
            })
        else:
            new_plans.append({
                'desired_member_number': desired_num,
                'serial_number': '',
                'observed_serial_number': raw_sn,
                'model': obs_model,
                'role': inferred_role,
                'presence_status': 'online',
                'identity_status': 'pending_verification',
                'reconciliation_status': 'unverified',
                'entity_index': entity_idx,
                'evidence_json': json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                'is_conflict': False,
            })

    # Handle entity_indices explicitly reported with missing/invalid SNs (e.g. skipped before DB write).
    missing_sn_set = {int(idx) for idx in missing_sn_indices if idx is not None}
    for entity_idx in sorted(missing_sn_set):
        cand = existing_by_entity_index.get(entity_idx)
        if cand and str(cand['id']) not in matched_member_ids:
            mid = str(cand['id'])
            matched_member_ids.add(mid)
            matched_plans.append({
                'member': cand,
                'member_id': mid,
                'desired_member_number': int(cand['member_number']),
                'role': _clean(cand.get('role')) or 'unknown',
                'presence_status': 'online',
                'identity_status': 'pending_verification',
                'reconciliation_status': 'unverified',
                'entity_index': entity_idx,
                'observed_serial_number': '',
                'model': _clean(cand.get('model')),
                'evidence_json': json.dumps(
                    {
                        'entity_index': entity_idx,
                        'verification_reason': 'missing_or_invalid_serial_number',
                        'collected_at': now_iso,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            })

    # Unmatched existing active members stay at their current member_number and keep their placement.
    unmatched_existing = [
        m for m in existing_members if str(m['id']) not in matched_member_ids
    ]
    reserved_numbers: set[int] = {int(m['member_number']) for m in unmatched_existing}

    # Resolve final member_numbers for matched members without colliding with reserved offline slots.
    assigned_matched_numbers: dict[str, int] = {}
    for plan in matched_plans:
        mid = plan['member_id']
        desired = int(plan['desired_member_number'])
        if desired >= 1 and desired not in reserved_numbers:
            assigned_matched_numbers[mid] = desired
            reserved_numbers.add(desired)
        else:
            current_num = int(existing_by_id[mid]['member_number'])
            if current_num >= 1 and current_num not in reserved_numbers:
                assigned_matched_numbers[mid] = current_num
                reserved_numbers.add(current_num)
            else:
                next_num = 1
                while next_num in reserved_numbers:
                    next_num += 1
                assigned_matched_numbers[mid] = next_num
                reserved_numbers.add(next_num)

    # Two-phase safe renumber inside the transaction (positive temporary offsets satisfy CHECK >= 1).
    renumber_list = [
        (mid, target_num)
        for mid, target_num in assigned_matched_numbers.items()
        if int(existing_by_id[mid]['member_number']) != target_num
    ]
    if renumber_list:
        max_existing = max(
            [int(m['member_number']) for m in existing_members]
            + [target for _, target in renumber_list]
            + [0]
        )
        temp_base = max_existing + 10000
        for offset, (mid, _) in enumerate(renumber_list, start=1):
            conn.execute(
                'UPDATE asset_stack_members SET member_number = ? WHERE id = ?',
                (temp_base + offset, mid),
            )
        for mid, target_num in renumber_list:
            conn.execute(
                'UPDATE asset_stack_members SET member_number = ?, updated_at = ? WHERE id = ?',
                (target_num, now_iso, mid),
            )

    # Apply metadata updates for matched existing members (never touching rack_id/u_start).
    updated_ids: list[str] = []
    for plan in matched_plans:
        mid = plan['member_id']
        conn.execute(
            """UPDATE asset_stack_members
                  SET role = ?,
                      presence_status = ?,
                      identity_status = ?,
                      reconciliation_status = ?,
                      entity_index = ?,
                      observed_serial_number = ?,
                      model = ?,
                      last_seen_at = ?,
                      last_reconciled_at = ?,
                      evidence_json = ?,
                      updated_at = ?
                WHERE id = ?""",
            (
                plan['role'],
                plan['presence_status'],
                plan['identity_status'],
                plan['reconciliation_status'],
                plan['entity_index'],
                plan['observed_serial_number'],
                plan['model'],
                now_iso,
                now_iso,
                plan['evidence_json'],
                now_iso,
                mid,
            ),
        )
        updated_ids.append(mid)
        if plan.get('is_conflict'):
            conflict_ids.append(mid)

    # Mark missing active members offline (or unknown on partial poll unless explicitly absent).
    absent_set = {int(idx) for idx in absent_indices if idx is not None}
    offline_ids: list[str] = []
    for member in unmatched_existing:
        mid = str(member['id'])
        member_eidx = member.get('entity_index')
        is_confirmed_absent = (
            obs_status == 'complete'
            or (member_eidx is not None and int(member_eidx) in absent_set)
        )
        if is_confirmed_absent:
            conn.execute(
                """UPDATE asset_stack_members
                      SET presence_status = 'offline',
                          reconciliation_status = 'missing_in_snmp',
                          last_reconciled_at = ?,
                          updated_at = ?
                    WHERE id = ?""",
                (now_iso, now_iso, mid),
            )
            offline_ids.append(mid)
        else:
            next_presence = (
                'offline'
                if _clean(member.get('presence_status')) == 'offline'
                else 'unknown'
            )
            conn.execute(
                """UPDATE asset_stack_members
                      SET presence_status = ?, updated_at = ?
                    WHERE id = ?""",
                (next_presence, now_iso, mid),
            )
            updated_ids.append(mid)

    # Insert newly discovered stack members (always unplaced: rack_id=NULL, u_start=NULL).
    created_ids: list[str] = []
    for plan in new_plans:
        desired = int(plan['desired_member_number'])
        if desired >= 1 and desired not in reserved_numbers:
            final_num = desired
        else:
            final_num = 1
            while final_num in reserved_numbers:
                final_num += 1
        reserved_numbers.add(final_num)

        new_id = f'stack-member-{uuid.uuid4().hex[:12]}'
        conn.execute(
            """INSERT INTO asset_stack_members (
                   id, asset_id, member_number, physical_asset_tag, serial_number,
                   model, rack_id, rack_name, u_start, u_height, status,
                   entity_index, last_reconciled_at, reconciliation_status,
                   role, presence_status, identity_status, source,
                   observed_serial_number, last_seen_at, evidence_json,
                   notes, tenant_id, created_at, updated_at
               ) VALUES (
                   ?, ?, ?, '', ?,
                   ?, NULL, '', NULL, 1, 'active',
                   ?, ?, ?,
                   ?, ?, ?, ?,
                   ?, ?, ?,
                   '', ?, ?, ?
               )""",
            (
                new_id, normalized_id, final_num, plan['serial_number'],
                plan['model'],
                plan['entity_index'], now_iso, plan['reconciliation_status'],
                plan['role'], plan['presence_status'], plan['identity_status'], effective_source,
                plan['observed_serial_number'], now_iso, plan['evidence_json'],
                tenant_id, now_iso, now_iso,
            ),
        )
        created_ids.append(new_id)
        if plan.get('is_conflict'):
            conflict_ids.append(new_id)

    return {
        'asset_id': normalized_id,
        'synced_at': now_iso,
        'created': len(created_ids),
        'updated': len(updated_ids),
        'offline': len(offline_ids),
        'conflicts': len(conflict_ids),
        'created_ids': created_ids,
        'updated_ids': updated_ids,
        'offline_ids': offline_ids,
        'conflict_ids': conflict_ids,
    }


def _evaluate_stack_member_import(
    conn,
    rows: list[dict[str, Any]],
    *,
    tenant_id: str = 'tenant-default',
) -> dict[str, Any]:
    effective_tenant = _clean(tenant_id) or 'tenant-default'
    stack_rows = conn.execute(
        """SELECT pa.id, pa.asset_tag, pa.hostname, pa.management_ip,
                  COALESCE(NULLIF(d.tenant_id, ''), NULLIF(s.tenant_id, ''), 'tenant-default') AS tenant_id
             FROM physical_assets pa
             LEFT JOIN devices d ON d.asset_id = pa.id
             LEFT JOIN sites s ON s.id = pa.site_id
            WHERE pa.asset_type = 'network_device'
              AND COALESCE(NULLIF(d.tenant_id, ''), NULLIF(s.tenant_id, ''), 'tenant-default') = ?""",
        (effective_tenant,),
    ).fetchall()
    stacks_by_tag = {
        _clean(r['asset_tag']).lower(): _dict_row(r)
        for r in stack_rows
        if _clean(r['asset_tag'])
    }
    stacks_by_hostname = {
        _clean(r['hostname']).lower(): _dict_row(r)
        for r in stack_rows
        if _clean(r['hostname'])
    }

    rack_rows = conn.execute('SELECT id, name FROM racks').fetchall()
    racks_by_id = {_clean(r['id']): _dict_row(r) for r in rack_rows if _clean(r['id'])}
    racks_by_name = {_clean(r['name']).lower(): _dict_row(r) for r in rack_rows if _clean(r['name'])}

    dt_rows = conn.execute('SELECT id, model FROM device_types').fetchall()
    dt_by_id = {_clean(r['id']): _dict_row(r) for r in dt_rows if _clean(r['id'])}
    dt_by_model = {_clean(r['model']).lower(): _dict_row(r) for r in dt_rows if _clean(r['model'])}

    existing_active = [
        _format_member_row(r)
        for r in conn.execute(
            f"""{_MEMBER_SELECT_SQL}
                 WHERE m.status = 'active'
                   AND COALESCE(m.tenant_id, 'tenant-default') = ?""",
            (effective_tenant,),
        ).fetchall()
    ]
    active_by_slot = {
        (str(m['asset_id']), int(m['member_number'])): m
        for m in existing_active
    }
    active_by_sn = {
        _clean(m['serial_number']).lower(): m
        for m in existing_active
        if _clean(m['serial_number'])
    }
    active_by_tag = {
        _clean(m['physical_asset_tag']).lower(): m
        for m in existing_active
        if _clean(m['physical_asset_tag'])
    }

    batch_slots: dict[tuple[str, int], int] = {}
    batch_sns: dict[str, int] = {}
    batch_tags: dict[str, int] = {}
    batch_rack_units: list[tuple[str, int, int, int]] = []

    items: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    counts = {'create': 0, 'update': 0, 'existing': 0, 'conflict': 0}

    for idx, raw in enumerate(rows, start=1):
        row_num = int(raw.get('row_number') or idx)
        stack_tag = _clean(raw.get('stack_asset_tag') or raw.get('asset_tag'))
        phys_tag = _clean(raw.get('physical_asset_tag'))
        sn = _clean(raw.get('serial_number') or raw.get('sn'))
        model = _clean(raw.get('model'))
        rack_id_input = _clean(raw.get('rack_id'))
        rack_name_input = _clean(raw.get('rack_name'))
        device_type_id_input = _clean(raw.get('device_type_id'))
        role_input = _clean(raw.get('role')).lower() or 'unknown'
        notes = _clean(raw.get('notes'))
        row_conflicts: list[dict[str, Any]] = []

        def _add_conflict(field: str, message: str) -> None:
            entry = {'row_number': row_num, 'field': field, 'message': message}
            row_conflicts.append(entry)
            conflicts.append(entry)

        if role_input not in VALID_MEMBER_ROLES:
            _add_conflict('role', f'Role must be one of {sorted(VALID_MEMBER_ROLES)}')

        try:
            member_num = _clean_int(raw.get('member_number'))
        except ValueError:
            member_num = None
        if member_num is None or member_num < 1:
            _add_conflict('member_number', 'Member number must be an integer >= 1')

        try:
            u_start = _clean_int(raw.get('u_start'))
        except ValueError:
            u_start = -1
        if u_start is not None and u_start < 1:
            _add_conflict('u_start', 'Rack U start must be an integer >= 1')

        try:
            u_height = _clean_int(raw.get('u_height'))
        except ValueError:
            u_height = -1
        if u_height is None:
            u_height = 1
        elif u_height < 1:
            _add_conflict('u_height', 'Rack U height must be an integer >= 1')

        stack = stacks_by_tag.get(stack_tag.lower()) or stacks_by_hostname.get(stack_tag.lower())
        if not stack:
            _add_conflict('stack_asset_tag', f'Logical stack asset not found: {stack_tag or "(empty)"}')

        resolved_rack_id: str | None = None
        resolved_rack_name = rack_name_input
        if rack_id_input:
            if rack_id_input in racks_by_id:
                resolved_rack_id = rack_id_input
                resolved_rack_name = resolved_rack_name or racks_by_id[rack_id_input]['name']
            else:
                _add_conflict('rack_id', f'Rack not found: {rack_id_input}')
        elif rack_name_input:
            matched_rack = racks_by_name.get(rack_name_input.lower())
            if matched_rack:
                resolved_rack_id = matched_rack['id']
                resolved_rack_name = matched_rack['name']

        resolved_device_type_id: str | None = None
        if device_type_id_input:
            if device_type_id_input in dt_by_id:
                resolved_device_type_id = device_type_id_input
            else:
                _add_conflict('device_type_id', f'DeviceType not found: {device_type_id_input}')
        elif model and model.lower() in dt_by_model:
            resolved_device_type_id = dt_by_model[model.lower()]['id']

        existing_slot = None
        if stack and member_num is not None and member_num >= 1:
            slot_key = (str(stack['id']), member_num)
            if slot_key in batch_slots:
                _add_conflict(
                    'member_number',
                    f'Duplicate stack member slot ({stack_tag} #{member_num}) also appears on row {batch_slots[slot_key]}',
                )
            else:
                batch_slots[slot_key] = row_num
            existing_slot = active_by_slot.get(slot_key)

        if sn:
            sn_key = sn.lower()
            if sn_key in batch_sns:
                _add_conflict('serial_number', f'Duplicate serial number {sn} in import file (row {batch_sns[sn_key]})')
            else:
                batch_sns[sn_key] = row_num
            owner = active_by_sn.get(sn_key)
            if owner and (not existing_slot or str(owner['id']) != str(existing_slot['id'])):
                _add_conflict(
                    'serial_number',
                    f'Serial number {sn} is already assigned to another active stack member ({owner["asset_id"]} #{owner["member_number"]})',
                )

        if phys_tag:
            tag_key = phys_tag.lower()
            if tag_key in batch_tags:
                _add_conflict('physical_asset_tag', f'Duplicate physical asset tag {phys_tag} in import file (row {batch_tags[tag_key]})')
            else:
                batch_tags[tag_key] = row_num
            owner = active_by_tag.get(tag_key)
            if owner and (not existing_slot or str(owner['id']) != str(existing_slot['id'])):
                _add_conflict(
                    'physical_asset_tag',
                    f'Physical asset tag {phys_tag} is already assigned to another active stack member ({owner["asset_id"]} #{owner["member_number"]})',
                )

        rack_key = resolved_rack_id or resolved_rack_name.lower()
        if rack_key and u_start is not None and u_start >= 1 and u_height >= 1:
            u_end = u_start + u_height - 1
            for prev_rack, prev_start, prev_end, prev_row in batch_rack_units:
                if prev_rack == rack_key and not (u_end < prev_start or u_start > prev_end):
                    _add_conflict(
                        'u_start',
                        f'Rack U range U{u_start}-U{u_end} overlaps with row {prev_row} (U{prev_start}-U{prev_end})',
                    )
                    break
            batch_rack_units.append((rack_key, u_start, u_end, row_num))

        will_place = bool(resolved_rack_id and u_start is not None and resolved_device_type_id)

        if row_conflicts:
            action = 'conflict'
        elif existing_slot:
            meta_same = (
                _clean(existing_slot.get('physical_asset_tag')) == phys_tag
                and _clean(existing_slot.get('serial_number')).lower() == sn.lower()
                and _clean(existing_slot.get('model')) == model
                and int(existing_slot.get('u_height') or 1) == u_height
                and _clean(existing_slot.get('notes')) == notes
            )
            if will_place:
                placement_same = (
                    _clean(existing_slot.get('rack_id')) == _clean(resolved_rack_id)
                    and existing_slot.get('start_u') == u_start
                )
            else:
                placement_same = True
            action = 'existing' if (meta_same and placement_same) else 'update'
        else:
            action = 'create'

        counts[action] += 1
        items.append({
            'row_number': row_num,
            'action': action,
            'asset_id': str(stack['id']) if stack else None,
            'stack_asset_tag': stack_tag,
            'stack_hostname': _clean(stack.get('hostname')) if stack else '',
            'member_number': member_num,
            'existing_member_id': str(existing_slot['id']) if existing_slot else None,
            'existing_placement_id': existing_slot.get('placement_id') if existing_slot else None,
            'physical_asset_tag': phys_tag,
            'serial_number': sn,
            'model': model,
            'role': role_input,
            'rack_id': resolved_rack_id,
            'rack_name': resolved_rack_name,
            'device_type_id': resolved_device_type_id,
            'will_place': will_place,
            'u_start': u_start,
            'u_height': u_height,
            'notes': notes,
            'conflicts': row_conflicts,
        })

    return {
        'summary': {
            'total': len(rows),
            'create': counts['create'],
            'update': counts['update'],
            'existing': counts['existing'],
            'conflict': counts['conflict'],
        },
        'items': items,
        'conflicts': conflicts,
        'can_commit': len(conflicts) == 0,
    }


def preview_stack_member_import(
    rows: list[dict[str, Any]],
    *,
    tenant_id: str = 'tenant-default',
) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        return _evaluate_stack_member_import(conn, rows, tenant_id=tenant_id)
    finally:
        conn.close()


def commit_stack_member_import(
    rows: list[dict[str, Any]],
    *,
    tenant_id: str = 'tenant-default',
    audit_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Idempotently commit stack member metadata and route any rack placement via rack_placement_service."""
    effective_tenant = _clean(tenant_id) or 'tenant-default'
    conn = get_db_connection()
    try:
        preview = _evaluate_stack_member_import(conn, rows, tenant_id=effective_tenant)
        if not preview['can_commit']:
            first = preview['conflicts'][0]
            raise ValueError(
                f"Stack member import has {len(preview['conflicts'])} conflict(s); "
                f"row {first['row_number']} ({first['field']}): {first['message']}"
            )
        now = _utc_now()
        created_ids: list[str] = []
        updated_ids: list[str] = []
        skipped_ids: list[str] = []
        placed_ids: list[str] = []
        for item in preview['items']:
            if item['action'] == 'existing':
                skipped_ids.append(str(item['existing_member_id']))
                continue
            if item['action'] == 'create':
                member_id = f"stack-member-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """INSERT INTO asset_stack_members (
                           id, asset_id, member_number, physical_asset_tag, serial_number,
                           model, rack_id, rack_name, u_start, u_height, status,
                           role, presence_status, identity_status, source,
                           observed_serial_number, evidence_json,
                           notes, tenant_id, created_at, updated_at
                       ) VALUES (
                           ?, ?, ?, ?, ?,
                           ?, NULL, '', NULL, ?, 'active',
                           ?, 'unknown', 'confirmed', 'import',
                           '', '{}',
                           ?, ?, ?, ?
                       )""",
                    (
                        member_id, item['asset_id'], item['member_number'],
                        item['physical_asset_tag'], item['serial_number'],
                        item['model'], item['u_height'],
                        item['role'],
                        item['notes'], effective_tenant, now, now,
                    ),
                )
                created_ids.append(member_id)
                existing_placement_id = None
            elif item['action'] == 'update':
                member_id = str(item['existing_member_id'])
                conn.execute(
                    """UPDATE asset_stack_members
                          SET physical_asset_tag = ?, serial_number = ?, model = ?,
                              u_height = ?, notes = ?, updated_at = ?
                        WHERE id = ?""",
                    (
                        item['physical_asset_tag'], item['serial_number'], item['model'],
                        item['u_height'], item['notes'], now, member_id,
                    ),
                )
                updated_ids.append(member_id)
                existing_placement_id = item.get('existing_placement_id')
            else:
                continue

            # Route any rack placement strictly through rack_placement_service (single write source).
            if item.get('will_place'):
                display_base = item.get('stack_hostname') or item.get('stack_asset_tag') or item['asset_id']
                display_name = f"{display_base} / Member {item['member_number']}"
                if existing_placement_id:
                    rack_placement_service.move(
                        conn,
                        str(existing_placement_id),
                        commit=False,
                        rack_id=item['rack_id'],
                        device_type_id=item['device_type_id'],
                        start_u=item['u_start'],
                        height_u=item['u_height'],
                        asset_id=item['asset_id'],
                        stack_member_id=member_id,
                        serial_number=item['serial_number'],
                        placement_source='asset_import',
                    )
                    placed_ids.append(str(existing_placement_id))
                else:
                    placement = rack_placement_service.install(
                        conn,
                        name=display_name,
                        rack_id=item['rack_id'],
                        device_type_id=item['device_type_id'],
                        start_u=item['u_start'],
                        height_u=item['u_height'],
                        asset_id=item['asset_id'],
                        stack_member_id=member_id,
                        serial_number=item['serial_number'],
                        placement_source='asset_import',
                        commit=False,
                    )
                    placed_ids.append(str(placement['id']))

        if audit_context:
            log_audit_event(
                event_type='asset.stack_members.import',
                category='cmdb',
                severity='info',
                status='success',
                summary=(
                    f'Imported stack members: created={len(created_ids)}, '
                    f'updated={len(updated_ids)}, unchanged={len(skipped_ids)}, '
                    f'placed={len(placed_ids)}'
                ),
                actor_username=audit_context.get('actor_username'),
                actor_role=audit_context.get('actor_role'),
                target_type='asset_stack_members',
                conn=conn,
            )
        conn.commit()
        return {
            'ok': True,
            'created': len(created_ids),
            'updated': len(updated_ids),
            'unchanged': len(skipped_ids),
            'placed': len(placed_ids),
            'created_ids': created_ids,
            'updated_ids': updated_ids,
            'placed_ids': placed_ids,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reconcile_stack_members_with_snmp(asset_id: str) -> dict[str, Any]:
    """Reconcile active stack member records against SNMP ``asset_chassis_members`` observations.

    Matches primarily by confirmed serial number and never overwrites operator-
    maintained physical asset tags, rack placements, or replacement history.
    """
    normalized_id = _clean(asset_id)
    conn = get_db_connection()
    try:
        members = [
            _dict_row(r)
            for r in conn.execute(
                """SELECT * FROM asset_stack_members
                    WHERE asset_id = ? AND status = 'active'
                    ORDER BY member_number""",
                (normalized_id,),
            ).fetchall()
        ]
        observed = [
            _dict_row(r)
            for r in conn.execute(
                """SELECT * FROM asset_chassis_members
                    WHERE asset_id = ?
                    ORDER BY entity_index""",
                (normalized_id,),
            ).fetchall()
        ]
        now = _utc_now()
        obs_by_sn = {
            _clean(o['serial_number']).lower(): o
            for o in observed
            if _clean(o['serial_number']) and _valid_serial_number(_clean(o['serial_number']))
        }
        obs_by_index = {int(o['entity_index']): o for o in observed}
        matched_obs_indices: set[int] = set()
        matched_members: list[dict[str, Any]] = []
        missing_members: list[dict[str, Any]] = []
        mismatched_members: list[dict[str, Any]] = []

        # Pass 1: match primarily by confirmed serial number (independent of SNMP entity_index)
        unmatched_members: list[dict[str, Any]] = []
        for member in members:
            member_sn = _clean(member['serial_number']).lower()
            matched_obs = obs_by_sn.get(member_sn) if member_sn else None
            if matched_obs:
                entity_idx = int(matched_obs['entity_index'])
                matched_obs_indices.add(entity_idx)
                conn.execute(
                    """UPDATE asset_stack_members
                          SET entity_index = ?, last_reconciled_at = ?, last_seen_at = ?,
                              presence_status = 'online', reconciliation_status = 'matched',
                              observed_serial_number = ?, updated_at = ?
                        WHERE id = ?""",
                    (entity_idx, now, now, _clean(matched_obs['serial_number']), now, member['id']),
                )
                matched_members.append({
                    'member_id': member['id'],
                    'member_number': member['member_number'],
                    'physical_asset_tag': member['physical_asset_tag'],
                    'serial_number': member['serial_number'],
                    'entity_index': entity_idx,
                })
            else:
                unmatched_members.append(member)

        # Pass 2: check remaining unmatched members only against still-unmatched entity indices
        for member in unmatched_members:
            member_sn = _clean(member['serial_number']).lower()
            slot_obs = obs_by_index.get(int(member['member_number']))
            if (
                slot_obs
                and int(slot_obs['entity_index']) not in matched_obs_indices
                and _clean(slot_obs['serial_number'])
                and member_sn
            ):
                entity_idx = int(slot_obs['entity_index'])
                matched_obs_indices.add(entity_idx)
                conn.execute(
                    """UPDATE asset_stack_members
                          SET entity_index = ?, last_reconciled_at = ?, last_seen_at = ?,
                              presence_status = 'online', reconciliation_status = 'sn_mismatch',
                              observed_serial_number = ?, updated_at = ?
                        WHERE id = ?""",
                    (entity_idx, now, now, _clean(slot_obs['serial_number']), now, member['id']),
                )
                mismatched_members.append({
                    'member_id': member['id'],
                    'member_number': member['member_number'],
                    'registered_sn': member['serial_number'],
                    'observed_sn': slot_obs['serial_number'],
                    'entity_index': entity_idx,
                })
            else:
                conn.execute(
                    """UPDATE asset_stack_members
                          SET last_reconciled_at = ?, presence_status = 'offline',
                              reconciliation_status = 'missing_in_snmp', updated_at = ?
                        WHERE id = ?""",
                    (now, now, member['id']),
                )
                missing_members.append({
                    'member_id': member['id'],
                    'member_number': member['member_number'],
                    'physical_asset_tag': member['physical_asset_tag'],
                    'serial_number': member['serial_number'],
                })

        unregistered_chassis = [
            {
                'entity_index': int(o['entity_index']),
                'serial_number': _clean(o['serial_number']),
                'model': _clean(o['model']),
                'entity_name': _clean(o['entity_name']),
                'collected_at': str(o['collected_at']),
            }
            for o in observed
            if int(o['entity_index']) not in matched_obs_indices
        ]
        conn.commit()
        return {
            'asset_id': normalized_id,
            'reconciled_at': now,
            'matched_members': matched_members,
            'missing_members': missing_members,
            'mismatched_members': mismatched_members,
            'unregistered_chassis': unregistered_chassis,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def replace_stack_member(
    member_id: str,
    *,
    new_serial_number: str,
    new_physical_asset_tag: str = '',
    new_model: str = '',
    notes: str = '',
    transfer_placement: bool = False,
    audit_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Retire an active chassis member and register its replacement.

    Never silently inherits the retired member's rack placement.  Only transfers
    the ``rack_devices`` placement (via ``rack_placement_service.move``) when
    ``transfer_placement=True`` is explicitly confirmed by the caller.
    """
    normalized_id = _clean(member_id)
    new_sn = _clean(new_serial_number)
    new_tag = _clean(new_physical_asset_tag)
    if not new_sn:
        raise ValueError('Replacement chassis requires a non-empty serial_number')

    conn = get_db_connection()
    try:
        old = conn.execute(
            'SELECT * FROM asset_stack_members WHERE id = ? FOR UPDATE',
            (normalized_id,),
        ).fetchone()
        if not old:
            raise LookupError(f'Stack member not found: {normalized_id}')
        old = _dict_row(old)
        if str(old['status']) != 'active':
            raise ValueError('Only an active stack member can be replaced')
        if _clean(old['serial_number']).lower() == new_sn.lower():
            raise ValueError('Replacement serial_number must differ from the retiring chassis')

        tenant = _clean(old['tenant_id']) or 'tenant-default'
        dup_sn = conn.execute(
            """SELECT id FROM asset_stack_members
                WHERE status = 'active' AND COALESCE(tenant_id, 'tenant-default') = ?
                  AND lower(serial_number) = lower(?) AND id <> ?""",
            (tenant, new_sn, normalized_id),
        ).fetchone()
        if dup_sn:
            raise ValueError(f'Serial number {new_sn} is already active on another stack member')

        old_placement = conn.execute(
            'SELECT id FROM rack_devices WHERE stack_member_id = ? LIMIT 1',
            (normalized_id,),
        ).fetchone()
        old_placement_id = _clean(_dict_row(old_placement).get('id')) if old_placement else ''

        now = _utc_now()
        new_id = f'stack-member-{uuid.uuid4().hex[:12]}'
        # Retire old first so partial unique index on (asset_id, member_number) allows new active row.
        conn.execute(
            """UPDATE asset_stack_members
                  SET status = 'replaced', retired_at = ?, updated_at = ?
                WHERE id = ?""",
            (now, now, normalized_id),
        )
        conn.execute(
            """INSERT INTO asset_stack_members (
                   id, asset_id, member_number, physical_asset_tag, serial_number,
                   model, rack_id, rack_name, u_start, u_height, status,
                   reconciliation_status, role, presence_status, identity_status,
                   source, observed_serial_number, evidence_json,
                   notes, tenant_id, created_at, updated_at
               ) VALUES (
                   ?, ?, ?, ?, ?,
                   ?, NULL, '', NULL, ?, 'active',
                   'unverified', ?, 'unknown', 'confirmed',
                   'manual', '', '{}',
                   ?, ?, ?, ?
               )""",
            (
                new_id, old['asset_id'], int(old['member_number']),
                new_tag, new_sn, _clean(new_model) or _clean(old['model']),
                int(old['u_height'] or 1), _clean(old.get('role')) or 'unknown',
                _clean(notes), tenant, now, now,
            ),
        )
        conn.execute(
            'UPDATE asset_stack_members SET replaced_by_id = ? WHERE id = ?',
            (new_id, normalized_id),
        )

        placement_transferred = False
        if transfer_placement and old_placement_id:
            rack_placement_service.move(
                conn,
                old_placement_id,
                commit=False,
                stack_member_id=new_id,
                serial_number=new_sn,
            )
            placement_transferred = True

        if audit_context:
            log_audit_event(
                event_type='asset.stack_member.replace',
                category='cmdb',
                severity='warning',
                status='success',
                summary=(
                    f'Replaced stack member {old["asset_id"]} #{old["member_number"]} '
                    f'({old["serial_number"]} -> {new_sn}, transfer_placement={placement_transferred})'
                ),
                actor_username=audit_context.get('actor_username'),
                actor_role=audit_context.get('actor_role'),
                target_type='asset_stack_member',
                target_id=new_id,
                conn=conn,
            )
        conn.commit()
        new_row = get_stack_member(new_id, conn=conn)
        old_row = get_stack_member(normalized_id, conn=conn)
        return {
            'retired_member': old_row,
            'new_member': new_row,
            'placement_transferred': placement_transferred,
            'old_placement_id': old_placement_id or None,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


__all__ = [
    'VALID_IDENTITY_STATUSES',
    'VALID_MEMBER_ROLES',
    'VALID_MEMBER_SOURCES',
    'VALID_PRESENCE_STATUSES',
    'commit_stack_member_import',
    'create_stack_member',
    'get_stack_member',
    'get_stack_member_counts_map',
    'list_stack_members',
    'preview_stack_member_import',
    'reconcile_stack_members_with_snmp',
    'replace_stack_member',
    'sync_stack_members_from_chassis_observations',
    'update_stack_member',
]
