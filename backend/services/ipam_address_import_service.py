"""Bulk IP address Excel backfill & optional create service for IPAM."""
from __future__ import annotations

import ipaddress
import re
from typing import Callable

from schemas.schemas import _normalize_mac
from services.ipam_read_cache import bump_ipam_read_cache
from services.ipam_service import (
    _PH,
    _apply_dynamic_update,
    _create_address_with_conn,
    _db_conn,
    _lock_prefixes_with_scopes,
    _norm_str,
    _norm_tenant,
    _normalize_host_address,
    _table_columns,
    _write_ipam_audit,
)

MAX_BATCH_IMPORT_ROWS = 2000
_UPDATE_TEXT_FIELDS = ('info_point', 'department', 'owner', 'hostname', 'mac_address', 'interface_name', 'description')
_CREATE_STATUS_DEFAULT = 'active'
_MAX_FIELD_LEN = {
    'info_point': 128,
    'department': 128,
    'owner': 128,
    'hostname': 255,
    'interface_name': 128,
    'mac_address': 32,
    'description': 1024,
}
_FIELD_LABELS = {
    'info_point': '座位号/信息点',
    'department': '部门',
    'owner': '使用人',
    'hostname': '主机名',
    'interface_name': '接口',
    'mac_address': 'MAC地址',
    'description': '备注',
}
_ACTIVE_STATUS_SQL = "COALESCE(ip.status, 'active') NOT IN ('released', 'available')"
_ACTIVE_PREFIX_SQL = "COALESCE(is_active, 1) = 1 AND COALESCE(status, 'active') = 'active'"
_ACTIVE_PREFIX_P_SQL = "COALESCE(p.is_active, 1) = 1 AND COALESCE(p.status, 'active') = 'active'"
_MAC_STRIP_RE = re.compile(r'[\s:\-\.]')


def _clean_text(value: object, field: str) -> str:
    text = _norm_str(value)
    limit = _MAX_FIELD_LEN.get(field, 255)
    if len(text) > limit:
        raise ValueError(f'{_FIELD_LABELS.get(field, field)}超过最大长度 {limit}')
    return text


def _normalize_row_payload(raw: dict, idx: int) -> tuple[dict | None, dict | None]:
    row_number = raw.get('row_number')
    if not isinstance(row_number, int) or row_number < 1:
        row_number = idx + 1
    raw_addr = _norm_str(raw.get('address'))
    if not raw_addr:
        return None, {'row_number': row_number, 'address': '', 'status': 'invalid', 'message': '缺少 IP 地址'}
    try:
        address = _normalize_host_address(raw_addr)
    except ValueError:
        return None, {'row_number': row_number, 'address': raw_addr, 'status': 'invalid', 'message': 'IP 地址格式无效（请填写不含掩码的主机 IP）'}

    values: dict[str, str] = {}
    for field in _UPDATE_TEXT_FIELDS:
        if field not in raw:
            continue
        try:
            cleaned = _clean_text(raw.get(field), field)
        except ValueError as exc:
            return None, {'row_number': row_number, 'address': address, 'status': 'invalid', 'message': str(exc)}
        if field == 'mac_address' and cleaned:
            if not _MAC_STRIP_RE.sub('', cleaned):
                cleaned = ''
            else:
                try:
                    cleaned = str(_normalize_mac(cleaned) or '')
                except ValueError:
                    return None, {'row_number': row_number, 'address': address, 'status': 'invalid', 'message': 'MAC 地址格式无效'}
        values[field] = cleaned
    return {'row_number': row_number, 'address': address, 'values': values}, None


def _row_tenant_site(prefix_or_joined: dict) -> tuple[str, str]:
    return (
        _norm_tenant(prefix_or_joined.get('p_tenant_id') or prefix_or_joined.get('tenant_id')),
        _norm_str(prefix_or_joined.get('p_site_id') if 'p_site_id' in prefix_or_joined else prefix_or_joined.get('site_id')),
    )


def _match_longest_prefix(
    ip_obj: ipaddress._BaseAddress,
    parsed_prefixes: list[tuple[ipaddress._BaseNetwork, dict]],
) -> tuple[dict | None, str]:
    best_len = -1
    matches: list[dict] = []
    for net, pfx in parsed_prefixes:
        if net.version != ip_obj.version:
            continue
        if ip_obj in net:
            if net.prefixlen > best_len:
                best_len = net.prefixlen
                matches = [pfx]
            elif net.prefixlen == best_len:
                matches.append(pfx)
    if not matches:
        return None, 'no_prefix'
    if len(matches) > 1:
        return None, 'ambiguous_prefix'
    return matches[0], 'ok'


def _compute_update_diff(existing: dict, values: dict[str, str]) -> dict[str, object]:
    """Build sparse update dict: non-empty input fields that differ from current row."""
    changes: dict[str, object] = {}
    for field in _UPDATE_TEXT_FIELDS:
        incoming = values.get(field, '')
        if not incoming:
            continue
        current = _norm_str(existing.get(field))
        if incoming != current:
            changes[field] = incoming
            if field == 'interface_name' and incoming.lower() != current.lower() and _norm_str(existing.get('interface_id')):
                changes['interface_id'] = None
    return changes


def _summarize_counts(results: list[dict]) -> dict[str, int]:
    counts = {
        'total': len(results),
        'updated': 0,
        'created': 0,
        'unchanged': 0,
        'not_found': 0,
        'ambiguous': 0,
        'duplicate': 0,
        'forbidden': 0,
        'invalid': 0,
        'failed': 0,
    }
    for item in results:
        st = item['status']
        if st in ('will_update', 'updated'):
            counts['updated'] += 1
        elif st in ('will_create', 'created'):
            counts['created'] += 1
        elif st == 'unchanged':
            counts['unchanged'] += 1
        elif st in ('not_found', 'no_prefix'):
            counts['not_found'] += 1
        elif st in ('ambiguous', 'ambiguous_prefix'):
            counts['ambiguous'] += 1
        elif st == 'duplicate_in_file':
            counts['duplicate'] += 1
        elif st == 'forbidden':
            counts['forbidden'] += 1
        elif st == 'invalid':
            counts['invalid'] += 1
        else:
            counts['failed'] += 1
    return counts


def batch_import_addresses(
    rows: list[dict],
    *,
    prefix_id: str = '',
    create_missing: bool = False,
    dry_run: bool = True,
    requested_by: str = '',
    scope_checker: Callable[[str, str, str], bool] | None = None,
    visible_scopes: set[tuple[str, str]] | None = None,
    audit_context: dict | None = None,
) -> dict:
    """Preview or apply bulk IP address backfill (and optional creation)."""
    if len(rows) > MAX_BATCH_IMPORT_ROWS:
        raise ValueError(f'单次最多导入 {MAX_BATCH_IMPORT_ROWS} 行')
    target_prefix_id = _norm_str(prefix_id)

    def _allowed(action: str, tenant_id: str, site_id: str) -> bool:
        if scope_checker is None:
            return True
        return bool(scope_checker(action, tenant_id, site_id))

    normalized: list[dict] = []
    pre_results: dict[int, dict] = {}
    seen_ip_row: dict[str, int] = {}
    for idx, raw in enumerate(rows):
        norm, err = _normalize_row_payload(raw, idx)
        if err is not None:
            pre_results[idx] = err
            continue
        assert norm is not None
        addr = norm['address']
        if addr in seen_ip_row:
            pre_results[idx] = {
                'row_number': norm['row_number'],
                'address': addr,
                'status': 'duplicate_in_file',
                'message': f"文件内 IP 重复（与第 {seen_ip_row[addr]} 行相同）",
            }
            continue
        seen_ip_row[addr] = norm['row_number']
        norm['idx'] = idx
        normalized.append(norm)

    results_by_idx: dict[int, dict] = dict(pre_results)
    if not normalized:
        ordered = [results_by_idx[i] for i in range(len(rows))]
        return {'dry_run': dry_run, 'prefix_id': target_prefix_id, 'create_missing': create_missing, 'summary': _summarize_counts(ordered), 'results': ordered}

    unique_ips = [item['address'] for item in normalized]
    with _db_conn(rollback_on_error=not dry_run) as conn:
        addr_cols = _table_columns(conn, 'ip_addresses')
        explicit_prefix: dict | None = None
        if target_prefix_id:
            pfx_row = conn.execute(
                f'SELECT * FROM prefixes WHERE id = {_PH} AND {_ACTIVE_PREFIX_SQL}',
                (target_prefix_id,),
            ).fetchone()
            if not pfx_row:
                exists_row = conn.execute(f'SELECT id FROM prefixes WHERE id = {_PH}', (target_prefix_id,)).fetchone()
                if exists_row:
                    raise ValueError('目标网段未处于启用状态，无法执行批量导入')
                raise LookupError('Prefix not found')
            explicit_prefix = dict(pfx_row)

        use_inet = 'address_inet' in addr_cols
        where_parts = [
            f"ip.address_inet = ANY({_PH}::inet[])" if use_inet else f"ip.address = ANY({_PH})",
            _ACTIVE_STATUS_SQL,
            _ACTIVE_PREFIX_P_SQL,
        ]
        params: list = [unique_ips]
        if target_prefix_id:
            where_parts.append(f"ip.subnet_id = {_PH}")
            params.append(target_prefix_id)
        elif visible_scopes is not None:
            if not visible_scopes:
                existing_rows = []
            else:
                scope_keys = [f'{t}\x1f{s}' for t, s in visible_scopes]
                where_parts.append(
                    f"(COALESCE(NULLIF(p.tenant_id, ''), NULLIF(ip.tenant_id, ''), 'tenant-default') || E'\\x1f' || COALESCE(NULLIF(p.site_id, ''), NULLIF(ip.site_id, ''), '')) = ANY({_PH})"
                )
                params.append(scope_keys)
                existing_rows = conn.execute(
                    f"""SELECT ip.*, p.prefix AS p_prefix, p.tenant_id AS p_tenant_id, p.site_id AS p_site_id
                          FROM ip_addresses ip
                          JOIN prefixes p ON p.id = ip.subnet_id
                         WHERE {' AND '.join(where_parts)}""",
                    tuple(params),
                ).fetchall()
        if target_prefix_id or visible_scopes is None:
            existing_rows = conn.execute(
                f"""SELECT ip.*, p.prefix AS p_prefix, p.tenant_id AS p_tenant_id, p.site_id AS p_site_id
                      FROM ip_addresses ip
                      JOIN prefixes p ON p.id = ip.subnet_id
                     WHERE {' AND '.join(where_parts)}""",
                tuple(params),
            ).fetchall()

        matches_by_ip: dict[str, list[dict]] = {}
        for row in existing_rows:
            rd = dict(row)
            key = _norm_str(rd.get('address'))
            try:
                key = _normalize_host_address(key)
            except ValueError:
                pass
            matches_by_ip.setdefault(key, []).append(rd)

        parsed_prefixes: list[tuple[ipaddress._BaseNetwork, dict]] = []
        if create_missing:
            if explicit_prefix is not None:
                try:
                    parsed_prefixes.append((ipaddress.ip_network(explicit_prefix['prefix'], strict=False), explicit_prefix))
                except ValueError:
                    raise ValueError('Target prefix CIDR is invalid')
            else:
                if visible_scopes is not None and not visible_scopes:
                    pfx_candidates = []
                elif visible_scopes is not None:
                    scope_keys = [f'{t}\x1f{s}' for t, s in visible_scopes]
                    pfx_candidates = conn.execute(
                        f"""SELECT * FROM prefixes
                             WHERE {_ACTIVE_PREFIX_SQL}
                               AND (COALESCE(NULLIF(tenant_id, ''), 'tenant-default') || E'\\x1f' || COALESCE(NULLIF(site_id, ''), '')) = ANY({_PH})""",
                        (scope_keys,),
                    ).fetchall()
                else:
                    pfx_candidates = conn.execute(f'SELECT * FROM prefixes WHERE {_ACTIVE_PREFIX_SQL}').fetchall()
                for pr in pfx_candidates:
                    prd = dict(pr)
                    try:
                        parsed_prefixes.append((ipaddress.ip_network(prd['prefix'], strict=False), prd))
                    except ValueError:
                        continue

        plan: list[dict] = []
        lock_prefix_ids: set[str] = set()
        for item in normalized:
            idx = item['idx']
            addr = item['address']
            rn = item['row_number']
            values = item['values']
            candidates = matches_by_ip.get(addr, [])

            if len(candidates) > 1:
                results_by_idx[idx] = {
                    'row_number': rn, 'address': addr, 'status': 'ambiguous',
                    'message': f"匹配到 {len(candidates)} 条已登记记录，请先指定归属网段",
                }
                continue

            if len(candidates) == 1:
                existing = candidates[0]
                t_id, s_id = _row_tenant_site(existing)
                if not _allowed('update', t_id, s_id):
                    results_by_idx[idx] = {
                        'row_number': rn, 'address': addr, 'status': 'forbidden',
                        'prefix': _norm_str(existing.get('p_prefix')),
                        'message': '无权限更新该网段下的 IP 记录',
                    }
                    continue
                changes = _compute_update_diff(existing, values)
                if not changes:
                    results_by_idx[idx] = {
                        'row_number': rn, 'address': addr, 'status': 'unchanged',
                        'prefix': _norm_str(existing.get('p_prefix')),
                        'id': str(existing.get('id') or ''),
                        'message': '无需变更（内容一致或导入值为空）',
                    }
                    continue
                changed_labels = [_FIELD_LABELS[k] for k in changes if k in _FIELD_LABELS]
                if dry_run:
                    results_by_idx[idx] = {
                        'row_number': rn, 'address': addr, 'status': 'will_update',
                        'prefix': _norm_str(existing.get('p_prefix')),
                        'id': str(existing.get('id') or ''),
                        'changed_fields': [k for k in changes if k in _FIELD_LABELS],
                        'message': f"将更新：{'、'.join(changed_labels)}",
                    }
                else:
                    lock_prefix_ids.add(_norm_str(existing.get('subnet_id')))
                    plan.append({'kind': 'update', 'item': item, 'existing': existing, 'changes': changes, 'changed_labels': changed_labels})
                continue

            # Not matched in existing active/reserved/deprecated records
            if not create_missing:
                results_by_idx[idx] = {
                    'row_number': rn, 'address': addr, 'status': 'not_found',
                    'message': '未找到已登记记录（如需新建请勾选“未登记 IP 自动新建”）',
                }
                continue

            ip_obj = ipaddress.ip_address(addr)
            pfx, reason = _match_longest_prefix(ip_obj, parsed_prefixes)
            if pfx is None:
                if reason == 'ambiguous_prefix':
                    results_by_idx[idx] = {
                        'row_number': rn, 'address': addr, 'status': 'ambiguous_prefix',
                        'message': '匹配到多个同掩码网段，请先指定归属网段',
                    }
                else:
                    results_by_idx[idx] = {
                        'row_number': rn, 'address': addr, 'status': 'no_prefix',
                        'message': '未匹配到可归属的网段（请先在网段规划中创建网段或指定网段）',
                    }
                continue

            t_id, s_id = _row_tenant_site(pfx)
            if not _allowed('create', t_id, s_id):
                results_by_idx[idx] = {
                    'row_number': rn, 'address': addr, 'status': 'forbidden',
                    'prefix': _norm_str(pfx.get('prefix')),
                    'message': '无权限在该网段新建 IP 记录',
                }
                continue
            if dry_run:
                results_by_idx[idx] = {
                    'row_number': rn, 'address': addr, 'status': 'will_create',
                    'prefix': _norm_str(pfx.get('prefix')),
                    'message': f"将在 {pfx.get('prefix')} 中新建",
                }
            else:
                lock_prefix_ids.add(_norm_str(pfx.get('id')))
                plan.append({'kind': 'create', 'item': item, 'prefix': pfx})

        if not dry_run and plan:
            _lock_prefixes_with_scopes(conn, lock_prefix_ids, missing_ok=True)
            updated_ids: list[str] = []
            created_ids: list[str] = []
            for entry in plan:
                item = entry['item']
                idx = item['idx']
                rn = item['row_number']
                addr = item['address']
                if entry['kind'] == 'update':
                    existing = entry['existing']
                    addr_id = str(existing['id'])
                    changes = entry['changes']
                    try:
                        conn.execute('SAVEPOINT ipam_imp_row')
                        rev_col = ', revision' if 'revision' in addr_cols else ''
                        locked_ip = conn.execute(
                            f"SELECT id, status{rev_col} FROM ip_addresses WHERE id = {_PH} FOR UPDATE",
                            (addr_id,),
                        ).fetchone()
                        if not locked_ip:
                            raise ValueError('IP 记录已被删除，请重新预览后再导入')
                        if str(locked_ip['status'] or 'active').strip().lower() in ('released', 'available'):
                            raise ValueError('IP 记录状态已变更，请重新预览后再导入')
                        if 'revision' in addr_cols and existing.get('revision') is not None and int(locked_ip['revision'] or 0) != int(existing.get('revision') or 0):
                            raise ValueError('IP 记录已被并发修改，请重新预览后再导入')
                        _apply_dynamic_update(
                            conn, 'ip_addresses', addr_id, changes,
                            tuple(changes.keys()),
                            allow_none_fields={'interface_id'},
                            valid_columns=addr_cols,
                        )
                        conn.execute('RELEASE SAVEPOINT ipam_imp_row')
                        updated_ids.append(addr_id)
                        results_by_idx[idx] = {
                            'row_number': rn, 'address': addr, 'status': 'updated',
                            'prefix': _norm_str(existing.get('p_prefix')),
                            'id': addr_id,
                            'changed_fields': [k for k in changes if k in _FIELD_LABELS],
                            'message': f"已更新：{'、'.join(entry['changed_labels'])}",
                        }
                    except Exception as exc:
                        conn.execute('ROLLBACK TO SAVEPOINT ipam_imp_row')
                        conn.execute('RELEASE SAVEPOINT ipam_imp_row')
                        results_by_idx[idx] = {
                            'row_number': rn, 'address': addr, 'status': 'failed',
                            'prefix': _norm_str(existing.get('p_prefix')),
                            'message': str(exc) or '更新失败',
                        }
                else:
                    pfx = entry['prefix']
                    values = item['values']
                    try:
                        conn.execute('SAVEPOINT ipam_imp_row')
                        created = _create_address_with_conn(
                            conn, str(pfx['id']),
                            address=addr,
                            hostname=values.get('hostname', ''),
                            interface_name=values.get('interface_name', ''),
                            mac_address=values.get('mac_address', ''),
                            description=values.get('description', ''),
                            info_point=values.get('info_point', ''),
                            department=values.get('department', ''),
                            owner=values.get('owner', ''),
                            status=_CREATE_STATUS_DEFAULT,
                            lock_prefix=False,
                            requested_by=requested_by,
                            source_type='excel_import',
                        )
                        conn.execute('RELEASE SAVEPOINT ipam_imp_row')
                        new_id = str(created.get('id') or '')
                        created_ids.append(new_id)
                        results_by_idx[idx] = {
                            'row_number': rn, 'address': addr, 'status': 'created',
                            'prefix': _norm_str(pfx.get('prefix')),
                            'id': new_id,
                            'message': f"已在 {pfx.get('prefix')} 中新建",
                        }
                    except Exception as exc:
                        conn.execute('ROLLBACK TO SAVEPOINT ipam_imp_row')
                        conn.execute('RELEASE SAVEPOINT ipam_imp_row')
                        results_by_idx[idx] = {
                            'row_number': rn, 'address': addr, 'status': 'failed',
                            'prefix': _norm_str(pfx.get('prefix')),
                            'message': str(exc) or '新建失败',
                        }

            if updated_ids or created_ids:
                _write_ipam_audit(
                    conn, audit_context,
                    event_type='ipam.address.batch_import',
                    severity='info',
                    summary=f'Batch imported IP addresses: {len(updated_ids)} updated, {len(created_ids)} created',
                    target_type='ip_address',
                    target_id='batch',
                    details={
                        'prefix_id': target_prefix_id or None,
                        'create_missing': create_missing,
                        'total_rows': len(rows),
                        'updated_count': len(updated_ids),
                        'created_count': len(created_ids),
                        'updated_ids_sample': updated_ids[:50],
                        'created_ids_sample': created_ids[:50],
                    },
                )
            conn.commit()
            if updated_ids or created_ids:
                bump_ipam_read_cache()

    ordered = [results_by_idx[i] for i in range(len(rows))]
    return {
        'dry_run': dry_run,
        'prefix_id': target_prefix_id,
        'create_missing': create_missing,
        'summary': _summarize_counts(ordered),
        'results': ordered,
    }
