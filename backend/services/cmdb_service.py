"""cmdb_service.py — CMDB core entity service layer (tenants, sites, vrfs, vlans, interfaces)."""
import ipaddress, logging, math, re, uuid
from datetime import datetime, timezone
from functools import lru_cache
from database import _USE_PG
from core.interface_utils import normalize_interface_name as _normalize_interface_name

logger = logging.getLogger(__name__)
_DEFAULT_TENANT = 'tenant-default'
INTERFACE_ROLES = frozenset({'uplink', 'wan', 'transit', 'server', 'storage', 'management', 'access', 'loopback', 'other', 'unclassified'})
DEFAULT_INTERFACE_ROLE = 'unclassified'
DEFAULT_UTILIZATION_WARN_PCT, DEFAULT_UTILIZATION_HIGH_PCT, DEFAULT_UTILIZATION_CRITICAL_PCT = 60.0, 75.0, 90.0
_INTERFACE_PROFILE_DEFAULTS = (('utilization_warn_pct', DEFAULT_UTILIZATION_WARN_PCT), ('utilization_high_pct', DEFAULT_UTILIZATION_HIGH_PCT), ('utilization_critical_pct', DEFAULT_UTILIZATION_CRITICAL_PCT))
_EMPTY_TOKENS = frozenset({'', 'unknown', '-', '--'})
_EMPTY_OR_UNCLASSIFIED = _EMPTY_TOKENS | {'unclassified'}
_SITE_PA_D = "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))"
_INTF_IP_CNT_SQL = "(SELECT COUNT(*) FROM ip_addresses ip WHERE ip.interface_id = i.id OR (ip.device_id = i.device_id AND ip.interface_name = i.interface_name)) AS ip_count"
_INTF_LINK_CNT_SQL = "(SELECT COUNT(*) FROM topology_links tl WHERE tl.source_interface_id = i.id OR tl.target_interface_id = i.id) AS link_count"
_INTF_SELECT_HEAD = "SELECT i.id, i.device_id, d.hostname AS device_hostname, d.ip_address AS device_ip, d.platform AS device_platform, d.status AS device_status, i.interface_name, i.description"
_INTF_COMMON_COLS = "i.admin_status, i.oper_status, i.mac_address, i.speed, i.bandwidth, i.interface_type, i.switchport_mode, i.access_vlan, i.native_vlan, i.allowed_vlans, i.vrf_id, v.vrf_name, i.ip_enabled, i.last_flapped, i.interface_role, i.utilization_warn_pct, i.utilization_high_pct, i.utilization_critical_pct"
_INTF_FROM = "FROM interfaces i LEFT JOIN devices d ON d.id = i.device_id LEFT JOIN vrfs v ON v.id = i.vrf_id"

def _ph(seq) -> str: return ','.join('?' for _ in seq)
def _no_intf_snap(alias: str) -> str: return f"NOT EXISTS (SELECT 1 FROM cmdb_collection_snapshots s WHERE s.device_id = {alias}.device_id AND s.domain = 'interface_inventory' AND s.successful_generation > 0)"
def _row_to_dict(row) -> dict: return {} if row is None else ({k: row[k] for k in row.keys()} if hasattr(row, 'keys') else dict(row))
def _fetch_dicts(conn, sql: str, params=()) -> list[dict]: return [_row_to_dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
def _new_id(prefix: str) -> str: return f"{prefix}-{uuid.uuid4().hex[:12]}"
def _utc_now() -> str: return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
def _table_columns(conn, table: str) -> set[str]: return {str(c[0]) for c in (conn.execute(f"SELECT * FROM {table} LIMIT 0").description or [])}
def _row_count(row) -> int: return 0 if row is None else int((row['cnt'] if hasattr(row, 'keys') and 'cnt' in row.keys() else row[0]) or 0)
def _page_envelope(items: list, total: int, page: int, page_size: int, **extra) -> dict: return {'items': items, 'total': total, 'page': page, 'page_size': page_size, 'total_pages': max(1, -(-total // page_size)), **extra}

def _slice_page(items: list, page: int | None, page_size: int = 20) -> list | dict:
    if page is None: return items
    np, nps = max(int(page or 1), 1), min(max(int(page_size or 20), 1), 100)
    return _page_envelope(items[(np - 1) * nps:(np - 1) * nps + nps], len(items), np, nps)

def _chunked_rows(conn, sql_fmt: str, ids: list, batch_size: int = 500) -> list:
    out = []
    for i in range(0, len(ids), batch_size):
        batch = ids[i:i + batch_size]
        out.extend(conn.execute(sql_fmt.format(placeholders=_ph(batch)), tuple(batch)).fetchall())
    return out

def _bump_versions(conn, domains: tuple[str, ...]) -> None:
    from services.cmdb_version_service import bump_read_versions
    bump_read_versions(conn, domains)

def _get_by_id(conn, table: str, pk: str, label: str) -> dict:
    if not (row := conn.execute(f"SELECT * FROM {table} WHERE id = ?", (pk,)).fetchone()):
        raise ValueError(f"{label} not found: {pk}")
    return _row_to_dict(row)

def _dynamic_update(conn, table: str, pk: str, cols: tuple[str, ...], fields: dict, extra: tuple[tuple[str, object], ...] = (), *, nullable_cols: frozenset[str] = frozenset()) -> bool:
    pairs = [(k, fields[k]) for k in cols if (k in nullable_cols and k in fields) or fields.get(k) is not None]
    if not pairs: return False
    pairs.extend(extra)
    conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k, _ in pairs)} WHERE id = ?", [v for _, v in pairs] + [pk])
    return True

def _run_optional_query(conn, sql: str, params=(), *, savepoint: str = "_nexora_cmdb_opt"):
    sp_active = False
    if _USE_PG and not getattr(conn, "autocommit", False):
        conn.execute(f"SAVEPOINT {savepoint}")
        sp_active = True
    try:
        rows = conn.execute(sql, tuple(params)).fetchall()
        if sp_active:
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return rows
    except Exception:
        if sp_active:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            except Exception:
                pass
        return None

@lru_cache(maxsize=8192)
def _normalize_interface_name_cached(value: str | None) -> str:
    return _normalize_interface_name(value)

def _device_site_predicate(alias: str, site_id: str) -> tuple[str, tuple[str, ...]]:
    se = _device_site_expression(alias)
    return (f"{se} = ?", (str(site_id),)) if str(site_id or '').strip() else (f"{se} = ''", ())

def _device_site_expression(alias: str, conn=None) -> str:
    if conn is None:
        return f"COALESCE(NULLIF((SELECT pa.site_id FROM physical_assets pa WHERE pa.id = {alias}.asset_id), ''), NULLIF({alias}.site_id, ''), NULLIF({alias}.site, ''), '')"
    cols, cands = _table_columns(conn, 'devices'), []
    if 'asset_id' in cols and (st := conn.execute("SELECT to_regclass('physical_assets') AS table_name").fetchone()) and _row_to_dict(st).get('table_name'):
        cands.append(f"NULLIF((SELECT pa.site_id FROM physical_assets pa WHERE pa.id = {alias}.asset_id), '')")
    cands.extend(f"NULLIF({alias}.{c}, '')" for c in ('site_id', 'site') if c in cols)
    return f"COALESCE({', '.join([*cands, chr(39) * 2])})"

def _cmdb_snapshot_schema_available(conn) -> bool:
    row = conn.execute("SELECT to_regclass('cmdb_collection_snapshots') AS table_name").fetchone()
    return bool(row and _row_to_dict(row).get('table_name'))

def _successful_collection_devices(conn, domains: tuple[str, ...], *, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None, device_id: str | None = None, schema_available: bool | None = None) -> dict[tuple[str, str], dict]:
    if not domains or not (_cmdb_snapshot_schema_available(conn) if schema_available is None else schema_available):
        return {}
    clauses, params = [f"s.domain IN ({_ph(domains)})", "s.successful_generation > 0"], list(domains)
    if tenant_id is not None:
        clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?"); params.append(tenant_id)
    if site_ids is not None or device_group_ids is not None:
        obj_preds, obj_params = [], []
        if site_ids:
            obj_preds.append(f"{_device_site_expression('d', conn)} IN ({_ph(site_ids)})"); obj_params.extend(site_ids)
        if device_group_ids:
            obj_preds.append(f"d.device_group_id IN ({_ph(device_group_ids)})"); obj_params.extend(device_group_ids)
        clauses.append("(" + " OR ".join(obj_preds) + ")" if obj_preds else "1 = 0")
        params.extend(obj_params)
    if device_id:
        clauses.append("d.id = ?"); params.append(device_id)
    rows = conn.execute(f"SELECT s.device_id, s.domain, s.successful_generation, s.last_success_at, s.observed_at, d.hostname AS device_hostname, d.ip_address AS device_ip, d.platform AS device_platform, d.status AS device_status, {_device_site_expression('d')} AS resolved_site_id FROM cmdb_collection_snapshots s JOIN devices d ON d.id = s.device_id WHERE {' AND '.join(clauses)}", tuple(params)).fetchall()
    return {(str(r['domain'] or ''), str(r['device_id'] or '')): dict(r) for r in rows}

def _current_interface_observations(conn, successful_devices: dict[tuple[str, str], dict]) -> list[dict]:
    dids = sorted({did for (dom, did) in successful_devices if dom == 'interface_inventory'})
    if not dids: return []
    return _fetch_dicts(conn, f"SELECT o.device_id, o.normalized_interface_name, o.interface_name, o.description, o.admin_status, o.oper_status, o.ip_address, o.ip_prefix_length, o.interface_type, o.generation, o.observed_at, d.hostname AS device_hostname, d.ip_address AS device_ip, d.platform AS device_platform, d.status AS device_status FROM cmdb_device_interface_observations o JOIN cmdb_collection_snapshots s ON s.device_id = o.device_id AND s.domain = 'interface_inventory' AND s.successful_generation = o.generation JOIN devices d ON d.id = o.device_id WHERE o.device_id IN ({_ph(dids)}) ORDER BY o.device_id, o.normalized_interface_name", dids)

def _current_vlan_snapshot_projection(conn, *, tenant_id: str | None = None, site_id: str = '', site_ids: tuple[str, ...] | None = None, schema_available: bool | None = None) -> dict:
    resolved_site = ('',) if site_id == 'unassigned' else ((site_id,) if site_id else site_ids)
    successful = _successful_collection_devices(conn, ('interface_inventory', 'vlan_inventory'), tenant_id=tenant_id, site_ids=resolved_site, schema_available=schema_available)
    vlan_dids = sorted({did for (dom, did) in successful if dom == 'vlan_inventory'})
    vlan_obs, vlan_ports = [], []
    if vlan_dids:
        ph, se = _ph(vlan_dids), _device_site_expression('d')
        vlan_obs = _fetch_dicts(conn, f"SELECT o.device_id, o.vlan_id, o.site_id AS observed_site_id, o.vlan_name, o.vlan_status, o.generation, o.observed_at, d.hostname AS device_hostname, d.ip_address AS device_ip, d.tenant_id AS tenant_id, {se} AS resolved_site_id, d.platform AS device_platform, d.vendor AS device_vendor FROM cmdb_device_vlan_observations o JOIN cmdb_collection_snapshots s ON s.device_id = o.device_id AND s.domain = 'vlan_inventory' AND s.successful_generation = o.generation JOIN devices d ON d.id = o.device_id WHERE o.device_id IN ({ph}) ORDER BY o.vlan_id, o.device_id", vlan_dids)
        vlan_ports = _fetch_dicts(conn, f"SELECT p.device_id, p.vlan_id, p.normalized_interface_name, p.interface_name, p.port_mode, p.tagging, p.generation, p.observed_at, p.metadata_json, d.hostname AS device_hostname, d.ip_address AS device_ip, {se} AS resolved_site_id FROM cmdb_device_vlan_port_observations p JOIN cmdb_collection_snapshots s ON s.device_id = p.device_id AND s.domain = 'vlan_inventory' AND s.successful_generation = p.generation JOIN devices d ON d.id = p.device_id WHERE p.device_id IN ({ph}) ORDER BY p.vlan_id, p.device_id, p.normalized_interface_name", vlan_dids)
    intf_obs = _current_interface_observations(conn, successful)
    intf_by_id = {ident: r for r in intf_obs if (ident := _interface_identity(r.get('device_id'), r.get('normalized_interface_name')))[1]}
    succ_by_dom: dict[str, dict[str, dict]] = {'interface_inventory': {}, 'vlan_inventory': {}}
    for (dom, did), row in successful.items():
        succ_by_dom.setdefault(dom, {})[did] = row
    return {'successful': succ_by_dom, 'vlan_observations': vlan_obs, 'vlan_ports': vlan_ports, 'interface_observations': intf_obs, 'interface_by_device_identity': intf_by_id}

def _interface_identity(device_id: object, interface_name: object) -> tuple[str, str]:
    raw = str(interface_name or '')
    return str(device_id or ''), _normalize_interface_name_cached(raw).lower() or raw.strip().lower()

def _interface_shared_candidates(conn, device_ids: set[str]) -> dict[tuple[str, str], list[dict]]:
    if not device_ids: return {}
    sql = f"SELECT i.id, i.device_id, i.interface_name, {_INTF_IP_CNT_SQL}, {_INTF_LINK_CNT_SQL} FROM interfaces i WHERE i.device_id IN ({{placeholders}}) ORDER BY i.device_id, i.interface_name, i.id"
    by_id: dict[tuple[str, str], list[dict]] = {}
    for row in _chunked_rows(conn, sql, sorted(device_ids)):
        cand = _row_to_dict(row)
        if (ident := _interface_identity(cand.get('device_id'), cand.get('interface_name')))[1]:
            by_id.setdefault(ident, []).append(cand)
    return by_id

def _interface_alias_score(item: dict) -> tuple:
    return (
        bool(item.get('interface_ip')), str(item.get('oper_status') or '').lower() not in {'', 'unknown'},
        str(item.get('admin_status') or '').lower() not in {'', 'unknown'},
        bool(item.get('access_vlan') or item.get('native_vlan') or str(item.get('allowed_vlans') or '').strip()),
        int(item.get('link_count') or 0) > 0, str(item.get('interface_role') or '').strip().lower() not in {'', 'unclassified'},
        sum(_as_profile_pct(item.get(f), d) != d for f, d in _INTERFACE_PROFILE_DEFAULTS), -len(str(item.get('interface_name') or '')),
    )

def _interface_skeleton_display_rows(conn, interface_ids: set[str]) -> dict[tuple[str, str], dict]:
    if not interface_ids: return {}
    sql = f"{_INTF_SELECT_HEAD}, COALESCE(NULLIF(i.primary_ip, ''), NULLIF(i.ip_address, ''), '') AS interface_ip, i.ip_prefix_length, {_INTF_COMMON_COLS}, {_INTF_IP_CNT_SQL}, {_INTF_LINK_CNT_SQL} {_INTF_FROM} WHERE i.id IN ({{placeholders}}) ORDER BY COALESCE(d.hostname, ''), i.interface_name, i.id"
    by_id: dict[tuple[str, str], list[dict]] = {}
    for row in _chunked_rows(conn, sql, sorted(interface_ids)):
        item = _row_to_dict(row)
        by_id.setdefault(_interface_identity(item.get('device_id'), item.get('interface_name')), []).append(item)
    fields = ('mac_address', 'speed', 'bandwidth', 'vrf_id', 'vrf_name', 'last_flapped', 'switchport_mode', 'access_vlan', 'native_vlan', 'allowed_vlans', 'interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct')
    merged: dict[tuple[str, str], dict] = {}
    for ident, cands in by_id.items():
        cands.sort(key=lambda x: (_interface_alias_score(x), str(x.get('id') or '')), reverse=True)
        pref = dict(cands[0])
        for sec in cands[1:]:
            for f in fields:
                v = pref.get(f)
                if (v in (None, '') or str(v).strip().lower() in _EMPTY_OR_UNCLASSIFIED) and sec.get(f) not in (None, ''):
                    pref[f] = sec[f]
            for cnt_k in ('ip_count', 'link_count'):
                pref[cnt_k] = max(int(pref.get(cnt_k) or 0), int(sec.get(cnt_k) or 0))
        merged[ident] = pref
    return merged

def _interface_observation_item(observation: dict, shared: dict | None = None) -> dict:
    shared = shared or {}
    did, norm, has_shared = str(observation.get('device_id') or ''), str(observation.get('normalized_interface_name') or ''), bool(shared.get('id'))
    item = {
        **shared, 'id': str(shared.get('id') or f'cmdb-interface-observed:{did}:{norm}'), 'device_id': did,
        'device_hostname': str(observation.get('device_hostname') or shared.get('device_hostname') or did),
        'device_ip': str(observation.get('device_ip') or shared.get('device_ip') or ''),
        'device_platform': str(observation.get('device_platform') or shared.get('device_platform') or ''),
        'device_status': str(observation.get('device_status') or shared.get('device_status') or ''),
        'interface_name': str(observation.get('interface_name') or ''), 'description': str(observation.get('description') or ''),
        'admin_status': str(observation.get('admin_status') or 'unknown'), 'oper_status': str(observation.get('oper_status') or 'unknown'),
        'interface_ip': str(observation.get('ip_address') or ''), 'interface_ip_source': 'cmdb_cli_snapshot',
        'has_ip': bool(str(observation.get('ip_address') or '').strip()), 'ip_prefix_length': observation.get('ip_prefix_length'),
        'interface_type': str(observation.get('interface_type') or 'unknown'), 'interface_observed_at': observation.get('observed_at'),
        'interface_generation': int(observation.get('generation') or 0), 'interface_source': 'cmdb_cli_snapshot',
        'profile_editable': has_shared, 'ip_count': int(shared.get('ip_count') or observation.get('ip_count') or 0),
        'link_count': int(shared.get('link_count') or observation.get('link_count') or 0),
    }
    if not has_shared:
        item.update({'mac_address': '', 'speed': None, 'bandwidth': None, 'switchport_mode': 'unknown', 'access_vlan': None, 'native_vlan': None, 'allowed_vlans': '', 'vrf_id': None, 'vrf_name': '', 'ip_enabled': 1, 'last_flapped': None, 'interface_role': DEFAULT_INTERFACE_ROLE, **{f: d for f, d in _INTERFACE_PROFILE_DEFAULTS}})
    return _normalize_interface_monitoring_profile(item)

def _as_profile_pct(value: object, default: float) -> float:
    try: num = float(value)
    except (TypeError, ValueError): return default
    return num if math.isfinite(num) else default

def _normalize_interface_monitoring_profile(item: dict) -> dict:
    role = str(item.get('interface_role') or DEFAULT_INTERFACE_ROLE).strip().lower()
    item['interface_role'] = role if role in INTERFACE_ROLES else DEFAULT_INTERFACE_ROLE
    for field, default in _INTERFACE_PROFILE_DEFAULTS:
        item[field] = _as_profile_pct(item.get(field), default)
    return item

def _validate_interface_monitoring_profile(*, interface_role: object, utilization_warn_pct: object, utilization_high_pct: object, utilization_critical_pct: object) -> tuple[str, float, float, float]:
    role = str(interface_role or '').strip().lower()
    if role not in INTERFACE_ROLES:
        raise ValueError("interface_role must be one of: " + ', '.join(sorted(INTERFACE_ROLES)))
    pcts = tuple(_as_profile_pct(v, float('nan')) for v in (utilization_warn_pct, utilization_high_pct, utilization_critical_pct))
    if not all(math.isfinite(v) for v in pcts) or not 0 <= pcts[0] < pcts[1] < pcts[2] <= 100:
        raise ValueError("utilization thresholds must satisfy 0 <= utilization_warn_pct < utilization_high_pct < utilization_critical_pct <= 100")
    return role, pcts[0], pcts[1], pcts[2]

def _format_mac_address(value: object) -> str:
    raw = str(value or '').strip()
    compact = re.sub(r'[^0-9a-fA-F]', '', raw)
    return '-'.join(compact.lower()[i:i + 4] for i in range(0, 12, 4)) if len(compact) == 12 else raw

def _bump_cmdb_reference_versions(conn, *, reference_domain: str) -> None:
    dom = str(reference_domain or "").strip().lower()
    if dom not in {"sites", "vrfs"}:
        raise ValueError("reference_domain must be sites or vrfs")
    _bump_versions(conn, ("interfaces", "vlans", "bindings", dom))

def _table_column_exists(conn, table: str, column: str) -> bool:
    return conn.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ? AND column_name = ? LIMIT 1", (table, column)).fetchone() is not None

def _count_reference(conn, table: str, column: str, value: str) -> int:
    return _row_count(conn.execute(f"SELECT COUNT(*) AS cnt FROM {table} WHERE {column} = ?", (value,)).fetchone())

def _safe_count_reference(conn, table: str, column: str, value: str) -> int:
    if not _table_column_exists(conn, table, column): return 0
    try: return _count_reference(conn, table, column, value)
    except Exception:
        try: conn.rollback()
        except Exception: pass
        raise

def _raise_if_referenced(conn, label: str, refs: list[tuple[str, str, str]]) -> None:
    if blockers := [f"{t}.{c}={v} ({cnt})" for t, c, v in refs if (cnt := _safe_count_reference(conn, t, c, v)) > 0]:
        raise ValueError(f"Cannot delete {label}: still referenced by " + "; ".join(blockers))

def _catalog_column_tuples(rows) -> set[tuple[str, str, str]]:
    return {(str((d := _row_to_dict(r))['table_schema']), str(d['table_name']), str(d['column_name'])) for r in rows}

def _postgres_foreign_key_source_columns(conn, *, referenced_table: str, referenced_column: str = 'id') -> set[tuple[str, str, str]]:
    return _catalog_column_tuples(conn.execute(
        "SELECT sn.nspname AS table_schema, sr.relname AS table_name, sa.attname AS column_name FROM pg_constraint fk JOIN pg_class sr ON sr.oid = fk.conrelid JOIN pg_namespace sn ON sn.oid = sr.relnamespace JOIN pg_class tr ON tr.oid = fk.confrelid JOIN pg_namespace tn ON tn.oid = tr.relnamespace JOIN LATERAL unnest(fk.conkey) WITH ORDINALITY sk(attnum, pos) ON TRUE JOIN LATERAL unnest(fk.confkey) WITH ORDINALITY tk(attnum, pos) ON tk.pos = sk.pos JOIN pg_attribute sa ON sa.attrelid = sr.oid AND sa.attnum = sk.attnum JOIN pg_attribute ta ON ta.attrelid = tr.oid AND ta.attnum = tk.attnum WHERE fk.contype = 'f' AND sn.nspname = current_schema() AND tn.nspname = current_schema() AND tr.relname = ? AND ta.attname = ? ORDER BY sn.nspname, sr.relname, sa.attname",
        (referenced_table, referenced_column),
    ).fetchall())

def _postgres_legacy_vrf_reference_columns(conn) -> set[tuple[str, str, str]]:
    return _catalog_column_tuples(conn.execute("SELECT tn.nspname AS table_schema, r.relname AS table_name, a.attname AS column_name FROM pg_attribute a JOIN pg_class r ON r.oid = a.attrelid JOIN pg_namespace tn ON tn.oid = r.relnamespace WHERE tn.nspname = current_schema() AND r.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped AND r.relname IN ('interfaces', 'ip_addresses', 'vlan_business_bindings') AND a.attname = 'vrf_id' ORDER BY tn.nspname, r.relname, a.attname").fetchall())

def _quote_postgres_identifier(value: str) -> str: return '"' + str(value).replace('"', '""') + '"'
def _set_vrf_maintenance_lock_timeout(conn) -> None: conn.execute("SET LOCAL lock_timeout = '2s'")
def _vrf_lock_contention_error(exc: Exception) -> ValueError | None:
    return ValueError('VRF is being changed or referenced by another active transaction; retry shortly') if str(getattr(exc, 'sqlstate', '') or getattr(exc, 'pgcode', '') or '') in {'55P03', '40P01'} else None

def _lock_legacy_scope_reference_tables(conn) -> None:
    legacy = _postgres_legacy_vrf_reference_columns(conn) - _postgres_foreign_key_source_columns(conn, referenced_table='vrfs')
    for schema, table in sorted({(s, t) for s, t, _ in legacy}):
        conn.execute(f"LOCK TABLE {_quote_postgres_identifier(schema)}.{_quote_postgres_identifier(table)} IN SHARE ROW EXCLUSIVE MODE")

def _scope_references(conn, *, target_table: str, target_id: str, ignored_columns: set[tuple[str, str, str]] | None = None) -> list[tuple[str, str, bool]]:
    refs = _postgres_foreign_key_source_columns(conn, referenced_table=target_table)
    if target_table == 'vrfs':
        refs |= _postgres_legacy_vrf_reference_columns(conn)
    refs.difference_update(ignored_columns or set())
    return [(t, c, bool(conn.execute(f"SELECT 1 FROM {_quote_postgres_identifier(s)}.{_quote_postgres_identifier(t)} WHERE {_quote_postgres_identifier(c)} = ? LIMIT 1", (target_id,)).fetchone())) for s, t, c in sorted(refs)]

def _distinct_interface_counts(conn, *, device_ids: list[str] | set[str] | tuple[str, ...] | None = None) -> dict[str, int]:
    scoped = None
    if device_ids is not None:
        scoped = sorted({str(d or '').strip() for d in device_ids if str(d or '').strip()})
        if not scoped: return {}
    sql = f"SELECT DISTINCT device_id, interface_name FROM interfaces WHERE device_id IN ({_ph(scoped)})" if scoped is not None else "SELECT DISTINCT device_id, interface_name FROM interfaces"
    rows = conn.execute(sql, tuple(scoped or ())).fetchall()
    identities: dict[str, set[str]] = {}
    for row in rows:
        did = str((row['device_id'] if hasattr(row, 'keys') else row[0]) or '').strip()
        raw = str((row['interface_name'] if hasattr(row, 'keys') else row[1]) or '').strip()
        if did and raw:
            identities.setdefault(did, set()).add(_normalize_interface_name_cached(raw).lower() or raw.lower())
    return {did: len(names) for did, names in identities.items()}

def _build_device_asset_scope_sql(*, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None, site_expr: str = _SITE_PA_D, device_alias: str = 'd', site_alias: str = 's') -> tuple[list[str], list[object]]:
    clauses, params, obj_preds, obj_params = [], [], [], []
    if site_ids: obj_preds.append(f"{site_expr} IN ({_ph(site_ids)})"); obj_params.extend(site_ids)
    if device_group_ids: obj_preds.append(f"{device_alias}.device_group_id IN ({_ph(device_group_ids)})"); obj_params.extend(device_group_ids)
    if site_ids is not None or device_group_ids is not None:
        if not obj_preds: return ['1 = 0'], []
        clauses.append('(' + ' OR '.join(obj_preds) + ')'); params.extend(obj_params)
    if tenant_id:
        clauses.append(f"COALESCE(NULLIF({site_alias}.tenant_id, ''), NULLIF({device_alias}.tenant_id, '')) = ?"); params.append(tenant_id)
    return clauses, params

ONLINE_STATUS_SQL = "COALESCE(NULLIF(BTRIM(d.status), ''), 'pending')"


def device_link_counts(conn, device_ids: list[str]) -> dict[str, int]:
    if not device_ids:
        return {}
    # Each link contributes once per endpoint, including self-loops.
    rows = conn.execute("""
        SELECT endpoint, COUNT(*) AS cnt FROM (
            SELECT source_device_id AS endpoint FROM topology_links WHERE source_device_id = ANY(?)
            UNION ALL
            SELECT target_device_id FROM topology_links WHERE target_device_id = ANY(?)
                AND target_device_id IS DISTINCT FROM source_device_id
        ) endpoints GROUP BY endpoint
    """, (device_ids, device_ids)).fetchall()
    return {row['endpoint']: int(row['cnt']) for row in rows}


def list_cmdb_devices(conn, *, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None) -> list[dict]:
    pa_cols, d_cols = _table_columns(conn, 'physical_assets'), _table_columns(conn, 'devices')
    first_ne = lambda srcs: "COALESCE(" + ", ".join([*(f"NULLIF(BTRIM({s}), '')" for s in srcs), "''"]) + ")"
    asset_type_expr = "COALESCE(NULLIF(BTRIM(pa.asset_type), ''), 'network_device')" if 'asset_type' in pa_cols else "'network_device'"
    cat_srcs = [s for s, c in (('d.device_category', 'device_category' in d_cols), ('pa.device_category', 'device_category' in pa_cols)) if c]
    plat_srcs = [s for s, c in (('d.platform', 'platform' in d_cols), ('pa.platform', 'platform' in pa_cols)) if c]
    role_srcs = [s for s, c in (('d.role', 'role' in d_cols), ('pa.device_role', 'device_role' in pa_cols)) if c]
    scope_clauses, scope_params = _build_device_asset_scope_sql(tenant_id=tenant_id, site_ids=site_ids, device_group_ids=device_group_ids)
    where_sql = f"WHERE {' AND '.join(scope_clauses)}" if scope_clauses else ""
    rows = conn.execute(
        f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.role, d.site, d.vendor, d.lifecycle_status, d.asset_id, {asset_type_expr} AS _cmdb_asset_type, {first_ne(cat_srcs)} AS _cmdb_device_category, {first_ne(plat_srcs)} AS _cmdb_platform, {first_ne(role_srcs)} AS _cmdb_role, pa.asset_tag, pa.serial_number, COALESCE({_SITE_PA_D}, '') AS site_id, s.site_code, s.site_name, s.country AS site_country, s.state_province AS site_state_province, s.city AS site_city, s.district AS site_district, COALESCE(NULLIF(r.id, ''), NULLIF(r_legacy.id, ''), '') AS cmdb_rack_id, COALESCE(NULLIF(r.rack_code, ''), NULLIF(r_legacy.rack_code, ''), '') AS rack_code, COALESCE(NULLIF(r.rack_name, ''), NULLIF(r_legacy.rack_name, ''), NULLIF(r_legacy.name, ''), '') AS rack_name, COALESCE(NULLIF(r.floor, ''), NULLIF(r_legacy.floor, ''), '') AS rack_floor, COALESCE(NULLIF(r.room, ''), NULLIF(r_legacy.room, ''), '') AS rack_room, COALESCE(NULLIF(r.row, ''), NULLIF(r_legacy.row, ''), '') AS rack_row, pa.rack, pa.rack_unit, pa.management_ip, pa.business_ip, pa.lifecycle_status AS asset_lifecycle_status, 0 AS interface_count, 0 AS ip_count, 0 AS link_count FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = {_SITE_PA_D} LEFT JOIN rack_devices rd ON rd.id = (SELECT MIN(rd_pick.id) FROM rack_devices rd_pick WHERE rd_pick.asset_id = pa.id AND COALESCE(NULLIF(TRIM(rd_pick.stack_member_id), ''), '') = '' HAVING COUNT(*) = 1) LEFT JOIN racks r ON r.id = COALESCE(NULLIF(d.rack_id, ''), NULLIF(rd.rack_id, '')) LEFT JOIN racks r_legacy ON r_legacy.id = (SELECT MIN(legacy_rack.id) FROM racks legacy_rack WHERE NULLIF(pa.rack, '') IS NOT NULL AND legacy_rack.site_id = {_SITE_PA_D} AND (legacy_rack.rack_code = pa.rack OR legacy_rack.rack_name = pa.rack OR legacy_rack.name = pa.rack) HAVING COUNT(*) = 1) {where_sql} ORDER BY COALESCE(d.hostname, ''), COALESCE(d.ip_address, '')",
        tuple(scope_params),
    ).fetchall()
    from services.device_classification_service import is_server_device
    items = []
    for row in rows:
        item = _row_to_dict(row)
        if str(item.pop('_cmdb_asset_type', '') or 'network_device').strip().casefold() != 'network_device':
            continue
        if not is_server_device({'device_category': item.pop('_cmdb_device_category', ''), 'platform': item.pop('_cmdb_platform', ''), 'role': item.pop('_cmdb_role', '')}):
            items.append(item)
    ids = [str(i['id']) for i in items if i.get('id')]
    counts = _distinct_interface_counts(conn, device_ids=ids)
    links = device_link_counts(conn, ids)
    ips = {r['device_id']: int(r['cnt']) for r in conn.execute(
        "SELECT device_id, COUNT(*) AS cnt FROM ip_addresses WHERE device_id = ANY(?) GROUP BY device_id",
        (ids,),
    ).fetchall()} if ids else {}
    for item in items:
        did = str(item['id'])
        item.update(interface_count=counts.get(did, 0), ip_count=ips.get(did, 0), link_count=links.get(did, 0))
    return items

def list_resource_search(conn, *, q: str = '', search_field: str = 'all', search_mode: str = 'fuzzy', site_id: str = '', asset_type: str = 'all', device_category: str = '', device_role: str = '', vendor: str = '', platform: str = '', status: str = 'all', lifecycle_status: str = 'all', tag_ids: list[str] | None = None, tag_match_all: bool = True, page: int = 1, page_size: int = 50, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None) -> dict:
    q, search_mode = (q or '').strip(), 'exact' if search_mode == 'exact' else 'fuzzy'
    exprs = {
        'hostname': "COALESCE(NULLIF(pa.hostname, ''), NULLIF(d.hostname, ''), '')", 'asset_tag': "COALESCE(NULLIF(pa.asset_tag, ''), '')",
        'serial_number': "COALESCE(NULLIF(pa.serial_number, ''), NULLIF(d.sn, ''), '')", 'management_ip': "COALESCE(NULLIF(pa.management_ip, ''), NULLIF(d.ip_address, ''), '')",
        'business_ip': "COALESCE(NULLIF(pa.business_ip, ''), '')", 'vendor': "COALESCE(NULLIF(pa.vendor, ''), NULLIF(d.vendor, ''), '')",
        'model': "COALESCE(NULLIF(pa.model, ''), NULLIF(d.model, ''), '')", 'platform': "COALESCE(NULLIF(pa.platform, ''), NULLIF(d.platform, ''), '')",
        'site': f"COALESCE({_SITE_PA_D}, '')", 'category': "COALESCE(NULLIF(pa.device_category, ''), NULLIF(d.device_category, ''), '')",
        'role': "COALESCE(NULLIF(BTRIM(pa.device_role), ''), NULLIF(BTRIM(d.role), ''), '')",
        'lifecycle': "COALESCE(NULLIF(pa.lifecycle_status, ''), NULLIF(d.lifecycle_status, ''), '')",
        'online': ONLINE_STATUS_SQL,
    }
    field_map = {k: [exprs[k]] for k in ('hostname', 'asset_tag', 'serial_number', 'management_ip', 'business_ip', 'vendor', 'model', 'platform')}
    field_map['ip'] = [exprs['management_ip'], exprs['business_ip']]
    search_field = search_field if search_field in {'all', *field_map} else 'all'
    conditions, params = _build_device_asset_scope_sql(tenant_id=tenant_id, site_ids=site_ids, device_group_ids=device_group_ids, site_expr=exprs['site'])
    if site_id:
        if site_id == 'unassigned':
            conditions.append(f"COALESCE(NULLIF(BTRIM({exprs['site']}), ''), 'unassigned') = 'unassigned'")
        else:
            conditions.append(f"{exprs['site']} = ?"); params.append(site_id)
    if device_role:
        if device_role == 'unassigned':
            conditions.append(f"COALESCE(NULLIF(BTRIM({exprs['role']}), ''), 'unassigned') = 'unassigned'")
        else:
            conditions.append(f"{exprs['role']} = ?"); params.append(device_role)
    for pred, val in (("COALESCE(NULLIF(pa.asset_type, ''), 'other') = ?", asset_type if asset_type != 'all' else ''), (f"{exprs['category']} = ?", device_category), (f"LOWER({exprs['vendor']}) = LOWER(?)", vendor.strip() if vendor else ''), (f"LOWER({exprs['platform']}) = LOWER(?)", platform.strip() if platform else ''), (f"{exprs['online']} = ?", status if status != 'all' else ''), (f"{exprs['lifecycle']} = ?", lifecycle_status if lifecycle_status != 'all' else '')):
        if val: conditions.append(pred); params.append(val)
    if q:
        targets = [v for vals in field_map.values() for v in vals] if search_field == 'all' else field_map.get(search_field, [exprs['hostname']])
        fmt, val = ("LOWER({}) = LOWER(?)", q) if search_mode == 'exact' else ("{} ILIKE ?", f'%{q}%')
        conditions.append('(' + ' OR '.join(fmt.format(e) for e in targets) + ')'); params.extend([val] * len(targets))
    if req_tags := [str(v).strip() for v in (tag_ids or []) if str(v).strip()][:100]:
        tag_sql = "EXISTS (SELECT 1 FROM tag_assignments ta_filter WHERE ta_filter.resource_type='device' AND ta_filter.resource_id = d.id AND ta_filter.tag_id = ?)"
        conditions.append('(' + (' AND ' if tag_match_all else ' OR ').join([tag_sql] * len(req_tags)) + ')'); params.extend(req_tags)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ''
    from_sql = f"FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = {_SITE_PA_D}"
    total = _row_count(conn.execute(f"SELECT COUNT(*) AS cnt {from_sql} {where}", params).fetchone())
    rows = conn.execute(f"SELECT d.id AS device_id, pa.id AS asset_id, {exprs['hostname']} AS hostname, {exprs['asset_tag']} AS asset_tag, {exprs['serial_number']} AS serial_number, COALESCE(NULLIF(pa.asset_type, ''), 'other') AS asset_type, {exprs['category']} AS device_category, COALESCE(NULLIF(pa.device_role, ''), NULLIF(d.role, ''), '') AS device_role, {exprs['vendor']} AS vendor, {exprs['model']} AS model, {exprs['platform']} AS platform, {exprs['management_ip']} AS management_ip, {exprs['business_ip']} AS business_ip, {exprs['online']} AS online_status, {exprs['lifecycle']} AS lifecycle_status, {exprs['site']} AS site_id, COALESCE(s.site_code, '') AS site_code, COALESCE(s.site_name, '') AS site_name, d.status AS device_status, 0 AS interface_count, (SELECT COUNT(*) FROM topology_links tl WHERE tl.source_device_id = d.id OR tl.target_device_id = d.id) AS link_count {from_sql} {where} ORDER BY {exprs['hostname']}, {exprs['management_ip']}, d.id LIMIT ? OFFSET ?", params + [page_size, (page - 1) * page_size]).fetchall()
    counts = _distinct_interface_counts(conn, device_ids=[str(r['device_id']) for r in rows if hasattr(r, 'keys') and r['device_id']])
    return _page_envelope([{**(d := _row_to_dict(r)), 'interface_count': counts.get(str(d.get('device_id') or ''), 0)} for r in rows], total, page, page_size)

def _interface_alias_identity(candidate: dict) -> tuple[str, str]:
    return _interface_identity(candidate.get('device_id'), candidate.get('interface_name'))

def _merge_interface_aliases(raw_items: list[dict], *, normalize_secondary_role: bool = False) -> dict[tuple[str, str], dict]:
    grouped: dict[tuple[str, str], dict] = {}
    merge_fields = ('interface_ip', 'ip_prefix_length', 'description', 'mac_address', 'speed', 'bandwidth', 'vrf_id', 'last_flapped', 'interface_type', 'switchport_mode', 'access_vlan', 'native_vlan', 'allowed_vlans', 'interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct')
    for cand in raw_items:
        ident = _interface_alias_identity(cand)
        if (curr := grouped.get(ident)) is None:
            grouped[ident] = cand; continue
        pref, sec = (cand, curr) if _interface_alias_score(cand) > _interface_alias_score(curr) else (curr, cand)
        for f in merge_fields:
            if str(pref.get(f) or '').strip().lower() in _EMPTY_TOKENS and sec.get(f) not in (None, ''):
                pref[f] = sec[f]
        if str(pref.get('interface_role') or '').strip().lower() in {'', 'unclassified'}:
            if (sec_role := str(sec.get('interface_role') or '').strip().lower()) not in {'', 'unclassified'}:
                pref['interface_role'] = sec_role if normalize_secondary_role else sec['interface_role']
        for f, default in _INTERFACE_PROFILE_DEFAULTS:
            if _as_profile_pct(pref.get(f), default) == default and sec.get(f) not in (None, ''):
                pref[f] = sec[f]
        for f in ('admin_status', 'oper_status'):
            if str(pref.get(f) or '').strip().lower() in _EMPTY_TOKENS and str(sec.get(f) or '').strip().lower() not in _EMPTY_TOKENS:
                pref[f] = sec[f]
        for cnt_k in ('ip_count', 'link_count'):
            pref[cnt_k] = max(int(pref.get(cnt_k) or 0), int(sec.get(cnt_k) or 0))
        grouped[ident] = pref
    return grouped

def _enrich_interface_address(existing: dict, inventory: dict, ip_value: str) -> None:
    if ip_value:
        existing.update({'interface_ip': ip_value, 'interface_ip_source': 'ip_inventory', 'ip_count': max(1, int(existing.get('ip_count') or 0))})
    if inventory.get('last_seen'):
        existing['last_seen'] = inventory.get('last_seen')

def _inventory_interface_item(inventory: dict, interface_fact: dict, did: str, intf_name: str, ip_value: str) -> dict:
    pick = lambda f, d=None: inventory.get(f'skeleton_{f}') if inventory.get(f'skeleton_{f}') is not None else interface_fact.get(f, d)
    return {
        'id': inventory.get('skeleton_interface_id') or f"ipinv-{did}-{intf_name}-{ip_value}", 'device_id': did,
        'device_hostname': inventory.get('device_hostname') or '', 'device_ip': inventory.get('device_ip') or '',
        'device_platform': inventory.get('device_platform') or '', 'device_status': inventory.get('device_status') or '',
        'interface_name': intf_name, 'description': inventory.get('skeleton_description') or '', 'interface_ip': ip_value,
        'interface_ip_source': 'ip_inventory', 'admin_status': inventory.get('skeleton_admin_status') or 'unknown',
        'oper_status': inventory.get('skeleton_oper_status') or 'unknown', 'mac_address': inventory.get('skeleton_mac_address') or '',
        'speed': inventory.get('skeleton_speed'), 'bandwidth': inventory.get('skeleton_bandwidth'),
        'interface_type': inventory.get('skeleton_interface_type') or interface_fact.get('interface_type') or inventory.get('type') or 'unknown',
        'switchport_mode': inventory.get('skeleton_switchport_mode') or interface_fact.get('switchport_mode') or 'routed',
        'access_vlan': pick('access_vlan'), 'native_vlan': pick('native_vlan'),
        'allowed_vlans': inventory.get('skeleton_allowed_vlans') or interface_fact.get('allowed_vlans') or '',
        'vrf_id': inventory.get('skeleton_vrf_id'), 'vrf_name': '',
        'ip_enabled': inventory.get('skeleton_ip_enabled') if inventory.get('skeleton_ip_enabled') is not None else 1,
        'last_flapped': inventory.get('skeleton_last_flapped'),
        'interface_role': inventory.get('skeleton_interface_role') or interface_fact.get('interface_role') or DEFAULT_INTERFACE_ROLE,
        'utilization_warn_pct': pick('utilization_warn_pct', DEFAULT_UTILIZATION_WARN_PCT),
        'utilization_high_pct': pick('utilization_high_pct', DEFAULT_UTILIZATION_HIGH_PCT),
        'utilization_critical_pct': pick('utilization_critical_pct', DEFAULT_UTILIZATION_CRITICAL_PCT),
        'ip_count': 1, 'link_count': 0, 'last_seen': inventory.get('last_seen'),
    }

def _interface_read_scope(conn, tenant_id: str | None, site_ids: tuple[str, ...] | None, device_group_ids: tuple[str, ...] | None = None) -> tuple[list[str], list]:
    clauses, params, obj_preds, obj_params = [], [], [], []
    if site_ids:
        obj_preds.append(f"{_device_site_expression('d', conn)} IN ({_ph(site_ids)})"); obj_params.extend(site_ids)
    if device_group_ids:
        obj_preds.append(f"d.device_group_id IN ({_ph(device_group_ids)})"); obj_params.extend(device_group_ids)
    if site_ids is not None or device_group_ids is not None:
        if not obj_preds:
            return ["1 = 0"], []
        clauses.append("d.id IS NOT NULL AND (" + " OR ".join(obj_preds) + ")"); params.extend(obj_params)
    if tenant_id is not None:
        clauses.append("d.id IS NOT NULL AND COALESCE(d.tenant_id, 'tenant-default') = ?"); params.append(tenant_id)
    return clauses, params

def _build_interface_filter_clauses(scope: list[str], scope_params: list, *, has_ip: bool | None, device_id: str | None, search: str | None, snapshot_schema_available: bool) -> tuple[str, list]:
    clauses, params = list(scope), list(scope_params)
    ip_exists = "EXISTS (SELECT 1 FROM ip_addresses ip WHERE (ip.interface_id = i.id OR (ip.device_id = i.device_id AND ip.interface_name = i.interface_name)) AND COALESCE(i.ip_enabled, 0) = 1 AND COALESCE(NULLIF(ip.ip_address, ''), NULLIF(ip.address, '')) IS NOT NULL)"
    if has_ip is True:
        clauses.append(f"(NULLIF(i.primary_ip, '') IS NOT NULL OR NULLIF(i.ip_address, '') IS NOT NULL OR {ip_exists})")
    elif has_ip is False:
        clauses.append(f"(NULLIF(i.primary_ip, '') IS NULL AND NULLIF(i.ip_address, '') IS NULL AND NOT {ip_exists})")
    if device_id:
        clauses.append("i.device_id = ?"); params.append(device_id)
    if search:
        raw_s = search.strip()
        pat = f"%{raw_s}%"
        sparts = ["i.interface_name ILIKE ?", "d.hostname ILIKE ?", "d.ip_address ILIKE ?", "i.primary_ip ILIKE ?", "i.ip_address ILIKE ?", "i.description ILIKE ?"]
        params.extend([pat] * 6)
        if any(ch in raw_s for ch in ('.', ':')):
            sparts.extend(["EXISTS (SELECT 1 FROM ip_addresses ip WHERE ip.interface_id = i.id AND (ip.ip_address ILIKE ? OR ip.address ILIKE ?))", "EXISTS (SELECT 1 FROM ip_addresses ip WHERE ip.device_id = i.device_id AND ip.interface_name = i.interface_name AND (ip.ip_address ILIKE ? OR ip.address ILIKE ?))"])
            params.extend([pat] * 4)
        clauses.append("(" + " OR ".join(sparts) + ")")
    where_sql = f" AND {_no_intf_snap('i')}" if snapshot_schema_available else ''
    return (f"{where_sql} AND ({' AND '.join(clauses)})" if clauses else where_sql), params

def _build_inventory_scope(scope: list[str], scope_params: list, *, device_id: str | None, snapshot_schema_available: bool) -> tuple[str, list]:
    clauses, params = ["COALESCE(inv.ip, '') <> ''", "d.id IS NOT NULL"], list(scope_params)
    if snapshot_schema_available: clauses.append(_no_intf_snap('inv'))
    clauses.extend(scope)
    if device_id: clauses.append("inv.device_id = ?"); params.append(device_id)
    return " AND ".join(clauses), params

def _inventory_matches(inventory: dict, device_id: str | None, search_value: str) -> bool:
    return (not device_id or str(inventory.get('device_id') or '') == str(device_id)) and (not search_value or search_value in ' '.join(str(inventory.get(k) or '') for k in ('ip', 'device_hostname', 'device_ip', 'interface', 'type')).lower())

def _load_inventory_facts(conn, device_ids: list[str], *, paged: bool) -> dict[tuple[str, str], dict]:
    facts: dict[tuple[str, str], dict] = {}
    fields = ('interface_type', 'switchport_mode', 'access_vlan', 'native_vlan', 'allowed_vlans', 'admin_status', 'oper_status', 'mac_address', 'description', 'speed', 'bandwidth', 'vrf_id', 'ip_enabled', 'last_flapped', 'interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct')
    sql = f"SELECT device_id, interface_name, {', '.join(fields)} FROM interfaces WHERE device_id IN ({{placeholders}}){' ORDER BY device_id, interface_name, id' if paged else ''}"
    if paged:
        rows = _chunked_rows(conn, sql, device_ids)
    else:
        rows = []
        for i in range(0, len(device_ids), 500):
            batch = device_ids[i:i + 500]
            part = _run_optional_query(conn, sql.format(placeholders=_ph(batch)), tuple(batch), savepoint="_nexora_cmdb_invfact")
            if part is None:
                return {}
            rows.extend(part)
    for row in rows:
        fact = _row_to_dict(row)
        ident = _interface_alias_identity(fact) if paged else (str(fact.get('device_id') or ''), _normalize_interface_name_cached(fact.get('interface_name')).lower())
        if not ident[1]: continue
        curr = facts.setdefault(ident, fact)
        for f in fields:
            if str(curr.get(f) or '').strip().lower() in _EMPTY_TOKENS and fact.get(f) not in (None, ''):
                curr[f] = fact[f]
    return facts

_CANDIDATE_IP_SQL = "COALESCE(NULLIF(i.primary_ip, ''), NULLIF(i.ip_address, ''), (SELECT COALESCE(NULLIF(ip.ip_address, ''), NULLIF(ip.address, '')) FROM ip_addresses ip WHERE (ip.interface_id = i.id OR (ip.device_id = i.device_id AND ip.interface_name = i.interface_name)) AND COALESCE(i.ip_enabled, 0) = 1 AND COALESCE(NULLIF(ip.ip_address, ''), NULLIF(ip.address, '')) IS NOT NULL ORDER BY ip.updated_at DESC NULLS LAST LIMIT 1))"
_INTERFACE_DISPLAY_SQL = f"{_INTF_SELECT_HEAD}, {_CANDIDATE_IP_SQL} AS interface_ip, {_INTF_COMMON_COLS}, {_INTF_IP_CNT_SQL}, {_INTF_LINK_CNT_SQL} {_INTF_FROM}"
_INVENTORY_DISPLAY_SQL = "SELECT inv.ip, inv.device_id, inv.interface, inv.type, inv.last_seen, d.hostname AS device_hostname, d.ip_address AS device_ip, d.platform AS device_platform, d.status AS device_status, i.id AS skeleton_interface_id, i.admin_status AS skeleton_admin_status, i.oper_status AS skeleton_oper_status, i.interface_type AS skeleton_interface_type, i.switchport_mode AS skeleton_switchport_mode, i.access_vlan AS skeleton_access_vlan, i.native_vlan AS skeleton_native_vlan, i.allowed_vlans AS skeleton_allowed_vlans, i.mac_address AS skeleton_mac_address, i.description AS skeleton_description, i.speed AS skeleton_speed, i.bandwidth AS skeleton_bandwidth, i.vrf_id AS skeleton_vrf_id, i.ip_enabled AS skeleton_ip_enabled, i.last_flapped AS skeleton_last_flapped, i.interface_role AS skeleton_interface_role, i.utilization_warn_pct AS skeleton_utilization_warn_pct, i.utilization_high_pct AS skeleton_utilization_high_pct, i.utilization_critical_pct AS skeleton_utilization_critical_pct FROM ip_inventory inv LEFT JOIN devices d ON d.id = inv.device_id LEFT JOIN interfaces i ON i.device_id = inv.device_id AND LOWER(TRIM(i.interface_name)) = LOWER(TRIM(inv.interface))"
_INVENTORY_ORDER = " ORDER BY COALESCE(d.hostname, ''), COALESCE(inv.interface, ''), inv.ip"

def _build_snapshot_interface_candidates(conn, successful_devices: dict, *, has_ip: bool | None, search_value: str):
    succ_dids = {did for (dom, did) in successful_devices if dom == 'interface_inventory'}
    observations, shared_cands = _current_interface_observations(conn, successful_devices), _interface_shared_candidates(conn, succ_dids)
    by_id, cands, ids_by_id = {}, [], {}
    for obs in observations:
        if not (ident := _interface_identity(obs.get('device_id'), obs.get('normalized_interface_name')))[1]: continue
        hostname, dip, iip, desc = str(obs.get('device_hostname') or ''), str(obs.get('device_ip') or ''), str(obs.get('ip_address') or '').strip(), str(obs.get('description') or '')
        if (has_ip is True and not iip) or (has_ip is False and iip): continue
        if search_value and search_value not in ' '.join((str(obs.get('interface_name') or ''), hostname, dip, iip, desc)).lower(): continue
        srows = shared_cands.get(ident, [])
        ip_cnt, lk_cnt = max((int(r.get('ip_count') or 0) for r in srows), default=0), max((int(r.get('link_count') or 0) for r in srows), default=0)
        obs['ip_count'], obs['link_count'] = ip_cnt, lk_cnt
        by_id[ident] = obs
        sids = ids_by_id[ident] = [str(r.get('id') or '') for r in srows if r.get('id')]
        cands.append({
            'id': sids[0] if sids else f"cmdb-interface-observed:{ident[0]}:{ident[1]}", 'device_id': ident[0], 'device_hostname': hostname, 'device_ip': dip,
            'device_platform': str(obs.get('device_platform') or ''), 'device_status': str(obs.get('device_status') or ''),
            'interface_name': str(obs.get('interface_name') or ''), 'interface_ip': iip, 'interface_ip_source': 'cmdb_cli_snapshot', 'has_ip': bool(iip),
            'admin_status': str(obs.get('admin_status') or 'unknown'), 'oper_status': str(obs.get('oper_status') or 'unknown'),
            'interface_type': str(obs.get('interface_type') or 'unknown'), 'ip_count': ip_cnt, 'link_count': lk_cnt,
            'interface_source': 'cmdb_cli_snapshot', 'profile_editable': bool(sids),
        })
    return by_id, cands, ids_by_id

def _is_cleared_skeleton(inv: dict) -> bool:
    return bool(inv.get('skeleton_interface_id')) and inv.get('skeleton_ip_enabled') in (0, False, '0')

def list_cmdb_interfaces(conn, has_ip: bool | None = None, device_id: str | None = None, search: str | None = None, page: int | None = None, page_size: int | None = None, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None) -> list[dict] | dict:
    snap_avail = _cmdb_snapshot_schema_available(conn)
    succ_devs = _successful_collection_devices(conn, ('interface_inventory',), tenant_id=tenant_id, site_ids=site_ids, device_group_ids=device_group_ids, device_id=device_id, schema_available=snap_avail)
    search_value = str(search or '').strip().lower()
    snapshot_by_identity, snapshot_candidates, snapshot_ids_by_identity = _build_snapshot_interface_candidates(conn, succ_devs, has_ip=has_ip, search_value=search_value)
    scope, scope_params = _interface_read_scope(conn, tenant_id, site_ids, device_group_ids)
    cand_where, cand_params = _build_interface_filter_clauses(scope, scope_params, has_ip=has_ip, device_id=device_id, search=search, snapshot_schema_available=snap_avail)
    inv_where, inv_params = _build_inventory_scope(scope, scope_params, device_id=device_id, snapshot_schema_available=snap_avail) if has_ip is True else ('', [])
    if page is not None or page_size is not None:
        safe_page, safe_ps = max(1, int(page or 1)), max(1, min(int(page_size or 20), 100))
        page_offset = (safe_page - 1) * safe_ps
        fast_proj, fast_total, fast_summary, fast_dev_opts, fast_selected = False, 0, {}, [], []
        cand_ids_by_id: dict[tuple[str, str], list[str]] = {}
        inv_affects = bool(conn.execute(f"SELECT 1 FROM ip_inventory inv LEFT JOIN devices d ON d.id = inv.device_id LEFT JOIN interfaces i ON i.device_id = inv.device_id AND LOWER(TRIM(i.interface_name)) = LOWER(TRIM(inv.interface)) WHERE {inv_where} AND (i.id IS NULL OR i.ip_enabled IS NULL OR COALESCE(i.ip_enabled, 0) <> 0) LIMIT 1", tuple(inv_params)).fetchone()) if has_ip is True else False
        if not snapshot_candidates and not inv_affects and not conn.execute(f"SELECT 1 FROM interfaces i LEFT JOIN devices d ON d.id = i.device_id WHERE 1=1 {cand_where} GROUP BY i.device_id, LOWER(BTRIM(COALESCE(i.interface_name, ''))) HAVING COUNT(*) > 1 LIMIT 1", tuple(cand_params)).fetchone():
            fast_proj = True
            order_sql = f"ORDER BY COALESCE(d.hostname, '') COLLATE \"C\", COALESCE(i.interface_name, '') COLLATE \"C\", COALESCE({_CANDIDATE_IP_SQL}, '') COLLATE \"C\", i.id::text COLLATE \"C\"" if has_ip is True else "ORDER BY COALESCE(d.hostname, ''), COALESCE(i.interface_name, ''), i.id"
            sterms = {
                'with_ip': "CASE WHEN NULLIF(i.primary_ip, '') IS NOT NULL OR NULLIF(i.ip_address, '') IS NOT NULL OR EXISTS (SELECT 1 FROM ip_addresses ip WHERE ip.interface_id = i.id) OR EXISTS (SELECT 1 FROM ip_addresses ip WHERE ip.device_id = i.device_id AND ip.interface_name = i.interface_name) THEN 1 ELSE 0 END",
                'oper_up': "CASE WHEN LOWER(COALESCE(i.oper_status, '')) = 'up' THEN 1 ELSE 0 END",
                'with_links': "CASE WHEN EXISTS (SELECT 1 FROM topology_links tl WHERE tl.source_interface_id = i.id OR tl.target_interface_id = i.id) THEN 1 ELSE 0 END",
            }
            pfields = f"i.id, i.device_id, i.interface_name, COUNT(*) OVER() AS total, {', '.join(f'SUM({t}) OVER() AS {k}' for k, t in sterms.items())}" + (f", {_CANDIDATE_IP_SQL} AS interface_ip" if has_ip is True else "")
            prows = conn.execute(f"SELECT {pfields} FROM interfaces i LEFT JOIN devices d ON d.id = i.device_id WHERE 1=1 {cand_where} {order_sql} LIMIT ? OFFSET ?", (*cand_params, safe_ps, page_offset)).fetchall()
            proj = _row_to_dict(prows[0]) if prows else _row_to_dict(conn.execute(f"SELECT COUNT(*) AS total, {', '.join(f'COALESCE(SUM({t}), 0) AS {k}' for k, t in sterms.items())} FROM interfaces i LEFT JOIN devices d ON d.id = i.device_id WHERE 1=1 {cand_where}", tuple(cand_params)).fetchone())
            fast_summary = {k: int(proj.get(k) or 0) for k in ('total', *sterms)}
            fast_total = fast_summary['total']
            for pr in prows:
                c = _row_to_dict(pr)
                ident = _interface_alias_identity(c)
                fast_selected.append(ident); cand_ids_by_id.setdefault(ident, []).append(str(c.get('id') or ''))
            dev_opt_rows = conn.execute(f"SELECT DISTINCT d.id AS device_id, d.hostname AS device_hostname FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE 1=1 {cand_where} AND COALESCE(d.hostname, '') <> ''", tuple(cand_params)).fetchall()
            fast_dev_opts = sorted([{'value': str(r['device_id']), 'label': str(r['device_hostname'])} for r in dev_opt_rows], key=lambda v: v['label'].lower())
        cand_sql = f"SELECT i.id, i.device_id, d.hostname AS device_hostname, i.interface_name, {_CANDIDATE_IP_SQL} AS interface_ip, i.admin_status, i.oper_status, i.access_vlan, i.native_vlan, i.allowed_vlans, i.interface_role, i.utilization_warn_pct, i.utilization_high_pct, i.utilization_critical_pct, CASE WHEN EXISTS (SELECT 1 FROM ip_addresses ip WHERE ip.interface_id = i.id) OR EXISTS (SELECT 1 FROM ip_addresses ip WHERE ip.device_id = i.device_id AND ip.interface_name = i.interface_name) THEN 1 ELSE 0 END AS ip_count, CASE WHEN EXISTS (SELECT 1 FROM topology_links tl WHERE tl.source_interface_id = i.id OR tl.target_interface_id = i.id) THEN 1 ELSE 0 END AS link_count FROM interfaces i LEFT JOIN devices d ON d.id = i.device_id WHERE 1=1 {cand_where} ORDER BY COALESCE(d.hostname, ''), COALESCE(i.interface_name, ''), i.id"
        raw_cands = [] if fast_proj else _fetch_dicts(conn, cand_sql, cand_params)
        for c in raw_cands:
            cand_ids_by_id.setdefault(_interface_alias_identity(c), []).append(str(c.get('id') or ''))
        cand_by_id = _merge_interface_aliases(raw_cands)
        for c in cand_by_id.values():
            c.setdefault('interface_source', 'shared_interface'); c.setdefault('profile_editable', bool(c.get('id')))
        cand_ids_by_id.update(snapshot_ids_by_identity)
        cand_items = [*cand_by_id.values(), *_merge_interface_aliases(snapshot_candidates).values()]
        eligible_inv: list[dict] = []
        if has_ip is True and not fast_proj:
            inv_cand_rows = _run_optional_query(conn, f"SELECT inv.ip, inv.device_id, inv.interface, inv.type, inv.last_seen, d.hostname AS device_hostname, d.ip_address AS device_ip, i.id AS skeleton_interface_id, i.ip_enabled AS skeleton_ip_enabled, i.oper_status AS skeleton_oper_status FROM ip_inventory inv LEFT JOIN devices d ON d.id = inv.device_id LEFT JOIN interfaces i ON i.device_id = inv.device_id AND LOWER(TRIM(i.interface_name)) = LOWER(TRIM(inv.interface)) WHERE {inv_where}{_INVENTORY_ORDER}", inv_params, savepoint="_nexora_cmdb_invcand")
            inv_cands = [_row_to_dict(r) for r in inv_cand_rows] if inv_cand_rows is not None else []
            eligible_inv = [d for d in inv_cands if _inventory_matches(d, device_id, search_value)]
            exist_by_id = {_interface_alias_identity(i): i for i in cand_items}
            for inv in eligible_inv:
                if _is_cleared_skeleton(inv): continue
                ip_v, did, iname = str(inv.get('ip') or '').strip(), str(inv.get('device_id') or ''), str(inv.get('interface') or '').strip()
                ident = _interface_identity(did, iname)
                if ident in exist_by_id:
                    _enrich_interface_address(exist_by_id[ident], inv, ip_v)
                else:
                    fb = {'id': inv.get('skeleton_interface_id') or f"ipinv-{did}-{iname}-{ip_v}", 'device_id': did, 'device_hostname': inv.get('device_hostname') or '', 'interface_name': iname, 'interface_ip': ip_v, 'interface_ip_source': 'ip_inventory', 'oper_status': inv.get('skeleton_oper_status') or 'unknown', 'ip_count': 1, 'link_count': 0, 'last_seen': inv.get('last_seen')}
                    cand_items.append(fb); exist_by_id[ident] = fb
            cand_items.sort(key=lambda x: tuple(str(x.get(k) or '') for k in ('device_hostname', 'interface_name', 'interface_ip', 'id')))
        total, sel_idents = (fast_total, fast_selected) if fast_proj else (len(cand_items), [_interface_alias_identity(i) for i in cand_items[page_offset:page_offset + safe_ps]])
        sel_ids = list(dict.fromkeys(rid for ident in sel_idents for rid in cand_ids_by_id.get(ident, []) if rid))
        full_by_id = _merge_interface_aliases([_row_to_dict(r) for r in _chunked_rows(conn, _INTERFACE_DISPLAY_SQL + " WHERE i.id IN ({placeholders}) ORDER BY COALESCE(d.hostname, ''), COALESCE(i.interface_name, ''), i.id", sel_ids)])
        disp_by_id = {ident: (_interface_observation_item(snapshot_by_identity[ident], full_by_id.get(ident)) if ident in snapshot_by_identity else full_by_id[ident]) for ident in sel_idents if ident in full_by_id or ident in snapshot_by_identity}
        if has_ip is True and sel_idents and not fast_proj:
            sel_set = set(sel_idents)
            fb_dids = sorted({ident[0] for inv in eligible_inv if (ident := _interface_identity(inv.get('device_id'), inv.get('interface'))) in sel_set and ident not in full_by_id and not _is_cleared_skeleton(inv)} - {''})
            facts_by_id = _load_inventory_facts(conn, fb_dids, paged=True)
            sel_pairs = list(dict.fromkeys((str(r.get('device_id') or ''), r.get('interface')) for r in eligible_inv if _interface_identity(r.get('device_id'), r.get('interface')) in sel_set))
            inv_details: list[dict] = []
            for off in range(0, len(sel_pairs), 200):
                pclauses, pparams = [], []
                for sdid, iname in sel_pairs[off:off + 200]:
                    if iname is None: pclauses.append("(inv.device_id = ? AND inv.interface IS NULL)"); pparams.append(sdid)
                    else: pclauses.append("(inv.device_id = ? AND LOWER(TRIM(inv.interface)) = LOWER(TRIM(?)))"); pparams.extend((sdid, str(iname)))
                inv_details.extend(_fetch_dicts(conn, f"{_INVENTORY_DISPLAY_SQL} WHERE {inv_where} AND ({' OR '.join(pclauses)}){_INVENTORY_ORDER}", inv_params + pparams))
            inv_sig = lambda x: tuple(x.get(f) for f in ('device_id', 'interface', 'ip', 'type', 'last_seen'))
            by_sig, sig_off = {}, {}
            for inv in inv_details:
                if _inventory_matches(inv, device_id, search_value): by_sig.setdefault(inv_sig(inv), []).append(inv)
            for inv in eligible_inv:
                if _interface_identity(inv.get('device_id'), inv.get('interface')) not in sel_set: continue
                sig = inv_sig(inv)
                matches, idx = by_sig.get(sig, []), sig_off.get(sig, 0)
                if idx >= len(matches): continue
                row, sig_off[sig] = matches[idx], idx + 1
                if _is_cleared_skeleton(row): continue
                ip_v, did, iname = str(row.get('ip') or '').strip(), str(row.get('device_id') or ''), str(row.get('interface') or '').strip()
                rident = _interface_identity(did, iname)
                if rident in disp_by_id: _enrich_interface_address(disp_by_id[rident], row, ip_v)
                else: disp_by_id[rident] = _inventory_interface_item(row, facts_by_id.get(rident, {}), did, iname, ip_v)
        disp_items = [disp_by_id[ident] for ident in sel_idents if ident in disp_by_id]
        for item in disp_items:
            item.setdefault('interface_source', 'shared_interface'); item.setdefault('profile_editable', bool(item.get('id')))
            _normalize_interface_monitoring_profile(item)
        dev_opts, summary = (fast_dev_opts, fast_summary) if fast_proj else (
            [{'value': dk, 'label': lbl} for dk, lbl in sorted({(str(i.get('device_id') or ''), str(i.get('device_hostname') or '')) for i in cand_items if i.get('device_id') and i.get('device_hostname')}, key=lambda v: v[1].lower())],
            {'total': total, 'with_ip': sum(1 for i in cand_items if (bool(i.get('interface_ip')) if i.get('interface_source') == 'cmdb_cli_snapshot' else i.get('interface_ip') or int(i.get('ip_count') or 0) > 0)), 'oper_up': sum(1 for i in cand_items if str(i.get('oper_status') or '').lower() == 'up'), 'with_links': sum(1 for i in cand_items if int(i.get('link_count') or 0) > 0)},
        )
        return _page_envelope(disp_items, total, safe_page, safe_ps, summary=summary, device_options=dev_opts)
    items = list(_merge_interface_aliases(_fetch_dicts(conn, f"{_INTERFACE_DISPLAY_SQL} WHERE 1=1{cand_where} ORDER BY COALESCE(d.hostname, ''), COALESCE(i.interface_name, '')", cand_params), normalize_secondary_role=True).values())
    if has_ip is True:
        inv_raw_rows = _run_optional_query(conn, f"{_INVENTORY_DISPLAY_SQL} WHERE {inv_where}{_INVENTORY_ORDER}", inv_params, savepoint="_nexora_cmdb_invrows")
        inv_rows = [_row_to_dict(r) for r in inv_raw_rows] if inv_raw_rows is not None else []
        exist_by_id = {(str(i.get('device_id') or ''), _normalize_interface_name_cached(i.get('interface_name')).lower()): i for i in items}
        eligible, missing_dids = [], set()
        for inv in inv_rows:
            if _is_cleared_skeleton(inv) or not _inventory_matches(inv, device_id, search_value): continue
            did, iname = str(inv.get('device_id') or ''), str(inv.get('interface') or '').strip()
            ident = (did, _normalize_interface_name_cached(iname).lower())
            eligible.append((ident, iname, inv))
            if ident not in exist_by_id: missing_dids.add(did)
        facts_by_id = _load_inventory_facts(conn, sorted(missing_dids), paged=False)
        for ident, iname, inv in eligible:
            ip_v = str(inv.get('ip') or '').strip()
            if ident in exist_by_id: _enrich_interface_address(exist_by_id[ident], inv, ip_v)
            else:
                fb = _inventory_interface_item(inv, facts_by_id.get(ident, {}), ident[0], iname, ip_v)
                items.append(fb); exist_by_id[ident] = fb
        items.sort(key=lambda x: tuple(str(x.get(k) or '') for k in ('device_hostname', 'interface_name', 'interface_ip')))
    if snapshot_by_identity:
        shared_disp = _interface_skeleton_display_rows(conn, {iid for ident, iids in snapshot_ids_by_identity.items() if ident in snapshot_by_identity for iid in iids})
        exist_by_id = {_interface_identity(i.get('device_id'), i.get('interface_name')): i for i in items}
        for ident, obs in snapshot_by_identity.items():
            exist_by_id[ident] = _interface_observation_item(obs, shared_disp.get(ident))
        items = list(exist_by_id.values())
    for item in items:
        is_inv = str(item.get('id') or '').startswith('ipinv-')
        item.setdefault('interface_source', 'ip_inventory' if is_inv else 'shared_interface')
        item.setdefault('profile_editable', bool(item.get('id') and not is_inv))
        _normalize_interface_monitoring_profile(item)
    return items

def update_interface_monitoring_profile(conn, interface_id: str, *, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None, **updates) -> dict:
    if not (ikey := str(interface_id or '').strip()): raise ValueError('interface_id is required')
    requested = {k: v for k, v in updates.items() if k in {'interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct'} and v is not None}
    if not requested: raise ValueError('At least one monitoring profile field is required')
    where, qparams = ['i.id = ?'], [ikey]
    if tenant_id is not None: where.append("COALESCE(d.tenant_id, 'tenant-default') = ?"); qparams.append(tenant_id)
    if site_ids is not None or device_group_ids is not None:
        obj_preds, obj_params = [], []
        if site_ids:
            obj_preds.append(f"{_device_site_expression('d', conn)} IN ({_ph(site_ids)})"); obj_params.extend(site_ids)
        if device_group_ids:
            obj_preds.append(f"d.device_group_id IN ({_ph(device_group_ids)})"); obj_params.extend(device_group_ids)
        if not obj_preds:
            raise ValueError(f'Interface {ikey} not found')
        where.append('(' + ' OR '.join(obj_preds) + ')'); qparams.extend(obj_params)
    try:
        row = conn.execute(f"SELECT i.id, i.device_id, i.interface_name, i.interface_role, i.utilization_warn_pct, i.utilization_high_pct, i.utilization_critical_pct FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE {' AND '.join(where)}{' FOR UPDATE OF i, d' if _USE_PG else ''}", tuple(qparams)).fetchone()
        if row is None: raise ValueError(f'Interface {ikey} not found')
        curr = _row_to_dict(row)
        role, warn_pct, high_pct, critical_pct = _validate_interface_monitoring_profile(**{'interface_role': curr.get('interface_role') or DEFAULT_INTERFACE_ROLE, **{f: curr.get(f, d) for f, d in _INTERFACE_PROFILE_DEFAULTS}, **requested})
        conn.execute("UPDATE interfaces SET interface_role = ?, utilization_warn_pct = ?, utilization_high_pct = ?, utilization_critical_pct = ? WHERE id = ?", (role, warn_pct, high_pct, critical_pct, ikey))
        _bump_versions(conn, ("interfaces",))
        conn.commit()
        return {'id': curr.get('id') or ikey, 'device_id': curr.get('device_id') or '', 'interface_name': curr.get('interface_name') or '', 'interface_role': role, 'utilization_warn_pct': warn_pct, 'utilization_high_pct': high_pct, 'utilization_critical_pct': critical_pct}
    except Exception:
        conn.rollback(); raise

_QUALITY_ISSUE_QUERIES: tuple[tuple[str, str], ...] = (
    ('site_id_missing', "SELECT COUNT(*) AS cnt FROM devices WHERE site_id IS NULL OR site_id = ''"),
    ('site_id_orphaned', "SELECT COUNT(*) AS cnt FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE COALESCE(d.site_id, '') != '' AND s.id IS NULL"),
    ('site_name_mismatch', "SELECT COUNT(*) AS cnt FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE COALESCE(d.site, '') != '' AND COALESCE(d.site_id, '') != '' AND s.id IS NOT NULL AND d.site NOT IN (s.site_name, s.site_code)"),
    ('asset_id_orphaned', "SELECT COUNT(*) AS cnt FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE COALESCE(d.asset_id, '') != '' AND pa.id IS NULL"),
    ('asset_device_ip_mismatch', "SELECT COUNT(*) AS cnt FROM devices d JOIN physical_assets pa ON pa.id = d.asset_id WHERE COALESCE(d.ip_address, '') != '' AND COALESCE(pa.management_ip, '') != '' AND d.ip_address != pa.management_ip"),
    ('duplicate_asset_links', "SELECT COUNT(*) AS cnt FROM (SELECT asset_id FROM devices WHERE COALESCE(asset_id, '') != '' GROUP BY asset_id HAVING COUNT(*) > 1) t"),
    ('ip_missing_interface_id', "SELECT COUNT(*) AS cnt FROM ip_addresses WHERE COALESCE(interface_name, '') != '' AND (interface_id IS NULL OR interface_id = '')"),
    ('ip_orphaned_interface_id', "SELECT COUNT(*) AS cnt FROM ip_addresses ip LEFT JOIN interfaces i ON i.id = ip.interface_id WHERE COALESCE(ip.interface_id, '') != '' AND i.id IS NULL"),
    ('topology_missing_interface_id', "SELECT COUNT(*) AS cnt FROM topology_links WHERE (COALESCE(source_port, '') != '' AND (source_interface_id IS NULL OR source_interface_id = '')) OR (COALESCE(target_port, '') != '' AND (target_interface_id IS NULL OR target_interface_id = ''))"),
    ('topology_orphaned_interface_id', "SELECT COUNT(*) AS cnt FROM topology_links tl LEFT JOIN interfaces si ON si.id = tl.source_interface_id LEFT JOIN interfaces ti ON ti.id = tl.target_interface_id WHERE (COALESCE(tl.source_interface_id, '') != '' AND si.id IS NULL) OR (COALESCE(tl.target_interface_id, '') != '' AND ti.id IS NULL)"),
    ('duplicate_vrf_names', "SELECT COUNT(*) AS cnt FROM (SELECT COALESCE(tenant_id, ''), vrf_name FROM vrfs GROUP BY COALESCE(tenant_id, ''), vrf_name HAVING COUNT(*) > 1) t"),
    ('duplicate_site_vlans', "SELECT COUNT(*) AS cnt FROM (SELECT COALESCE(site_id, ''), vlan_id FROM vlans GROUP BY COALESCE(site_id, ''), vlan_id HAVING COUNT(*) > 1) t"),
    ('prefix_scope_missing', "SELECT COUNT(*) AS cnt FROM prefixes WHERE COALESCE(tenant_id, '') = '' OR COALESCE(vrf_id, '') = '' OR COALESCE(site_id, '') = ''"),
)

def get_field_authority_quality(conn) -> dict:
    def count(sql: str) -> int:
        return _row_count(conn.execute(sql).fetchone())
    issues = {k: count(sql) for k, sql in _QUALITY_ISSUE_QUERIES}
    return {
        'scope': 'cmdb_ipam_field_authority',
        'summary': {**{t: count(f"SELECT COUNT(*) AS cnt FROM {t}") for t in ('devices', 'interfaces', 'ip_addresses', 'topology_links')}, 'issue_count': sum(issues.values())},
        'issues': issues,
        'recommendations': ['Backfill devices.site_id before freezing devices.site.', 'Backfill ip_addresses.interface_id before treating interface_name as display-only.', 'Backfill topology_links source/target interface ids before using interface-id topology APIs.', 'Resolve duplicate devices.asset_id links before enforcing one-to-one asset/device relation.'],
    }

def backfill_field_authority(conn) -> dict:
    counters = {'devices_site_id': 0, 'ip_addresses_interface_id': 0, 'topology_source_interface_id': 0, 'topology_target_interface_id': 0}
    for dev in conn.execute("SELECT id, site FROM devices WHERE COALESCE(site_id, '') = '' AND COALESCE(site, '') <> ''").fetchall():
        if len(uids := {r['id'] for r in conn.execute("SELECT id FROM sites WHERE site_code = ? OR site_name = ?", (dev['site'], dev['site'])).fetchall()}) == 1:
            conn.execute("UPDATE devices SET site_id = ? WHERE id = ?", (next(iter(uids)), dev['id'])); counters['devices_site_id'] += 1
    for addr in conn.execute("SELECT id, device_id, interface_name FROM ip_addresses WHERE COALESCE(interface_id, '') = '' AND COALESCE(device_id, '') <> '' AND COALESCE(interface_name, '') <> ''").fetchall():
        if len(m := conn.execute("SELECT id FROM interfaces WHERE device_id = ? AND interface_name = ?", (addr['device_id'], addr['interface_name'])).fetchall()) == 1:
            conn.execute("UPDATE ip_addresses SET interface_id = ?, revision = revision + 1 WHERE id = ?", (m[0]['id'], addr['id'])); counters['ip_addresses_interface_id'] += 1
    for link in conn.execute("SELECT id, source_device_id, source_port, source_interface_id, target_device_id, target_port, target_interface_id FROM topology_links").fetchall():
        for side in ('source', 'target'):
            if link[f'{side}_interface_id'] or not link[f'{side}_device_id'] or not link[f'{side}_port']: continue
            if len(m := conn.execute("SELECT id FROM interfaces WHERE device_id = ? AND interface_name = ?", (link[f'{side}_device_id'], link[f'{side}_port'])).fetchall()) == 1:
                conn.execute(f"UPDATE topology_links SET {side}_interface_id = ? WHERE id = ?", (m[0]['id'], link['id'])); counters[f'topology_{side}_interface_id'] += 1
    _bump_versions(conn, ("interfaces", "vlans", "bindings", "sites"))
    conn.commit()
    return {'updated': counters, 'quality': get_field_authority_quality(conn)}
# Tenants, Sites, VRFs
def list_tenants(conn) -> list[dict]:
    return [_row_to_dict(row)] if (row := conn.execute("SELECT * FROM tenants WHERE id = ?", (_DEFAULT_TENANT,)).fetchone()) else []

def list_sites(conn, tenant_id: str = '', q: str = '', page: int | None = None, page_size: int = 20, site_ids: tuple[str, ...] | None = None) -> list[dict] | dict:
    pat = f"%{str(q or '').strip().lower()}%" if str(q or '').strip() else '%%'
    clauses, params = ["(LOWER(COALESCE(site_code, '')) LIKE ? OR LOWER(COALESCE(site_name, '')) LIKE ?)"], [pat, pat]
    if tenant_id:
        clauses.append("tenant_id = ?"); params.append(tenant_id)
    if site_ids is not None:
        if not site_ids:
            return _page_envelope([], 0, max(int(page or 1), 1), min(max(int(page_size or 20), 1), 100)) if page is not None else []
        clauses.append(f"id IN ({_ph(site_ids)})"); params.extend(site_ids)
    where_sql = f"WHERE {' AND '.join(clauses)}"
    if page is not None:
        np, nps = max(int(page or 1), 1), min(max(int(page_size or 20), 1), 100)
        offset = (np - 1) * nps
        key_expr = "COALESCE(NULLIF(LOWER(BTRIM(site_code)), ''), NULLIF(LOWER(BTRIM(site_name)), ''))"
        dedup_sql = (
            f"WITH dedup AS ("
            f"  SELECT DISTINCT ON ({key_expr}) * FROM sites {where_sql} AND {key_expr} IS NOT NULL "
            f"  ORDER BY {key_expr}, updated_at DESC NULLS LAST, id ASC"
            f") "
            f"SELECT *, COUNT(*) OVER() AS _total_count FROM dedup "
            f"ORDER BY LOWER(COALESCE(NULLIF(site_name, ''), NULLIF(site_code, ''), '')), id "
            f"LIMIT ? OFFSET ?"
        )
        rows = _fetch_dicts(conn, dedup_sql, (*params, nps, offset))
        if rows:
            total = int(rows[0].get('_total_count') or 0)
            for r in rows:
                r.pop('_total_count', None)
        elif offset > 0:
            total = _row_count(conn.execute(f"SELECT COUNT(DISTINCT {key_expr}) AS cnt FROM sites {where_sql} AND {key_expr} IS NOT NULL", tuple(params)).fetchone())
        else:
            total = 0
        return _page_envelope(rows, total, np, nps)
    sql = f"SELECT * FROM sites {where_sql} ORDER BY site_name"
    merged: dict[str, dict] = {}
    for item in _fetch_dicts(conn, sql, params):
        sc, sn = str(item.get('site_code') or '').strip().lower(), str(item.get('site_name') or '').strip().lower()
        if not (key := sc or sn): continue
        if (curr := merged.get(key)) is None:
            merged[key] = item; continue
        for f, v in item.items():
            if (curr.get(f) is None or str(curr.get(f) or '').strip() == '') and v not in (None, ''): curr[f] = v
        if sum(1 for v in item.values() if v not in (None, '')) > sum(1 for v in curr.values() if v not in (None, '')):
            merged[key] = {**curr, **item}
    return sorted(merged.values(), key=lambda x: str(x.get('site_name') or x.get('site_code') or '').lower())

def get_site(conn, site_id: str) -> dict: return _get_by_id(conn, 'sites', site_id, 'Site')

def create_site(conn, *, site_code: str | None = None, site_name: str, country: str = '', state_province: str = '', city: str = '', district: str = '', contact_name: str = '', contact_phone: str = '', contact_email: str = '', timezone: str = 'Asia/Shanghai', address: str = '', status: str = 'active', tenant_id: str = _DEFAULT_TENANT, commit: bool = True) -> dict:
    from core.license import enforce_quota
    enforce_quota(conn, "max_sites", increment=1, require_module="")
    site_id = _new_id('site')
    site_code = f"SITE-{site_id.split('-', 1)[1].upper()}"
    if conn.execute("SELECT 1 FROM sites WHERE site_code = ?", (site_code,)).fetchone():
        raise ValueError(f"Site code already exists: {site_code}")
    now = _utc_now()
    conn.execute("INSERT INTO sites (id, site_code, site_name, country, state_province, city, district, contact_name, contact_phone, contact_email, timezone, address, status, tenant_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (site_id, site_code, site_name, country, state_province, city, district, contact_name, contact_phone, contact_email, timezone, address, status, tenant_id or _DEFAULT_TENANT, now, now))
    _bump_cmdb_reference_versions(conn, reference_domain="sites")
    if commit: conn.commit()
    logger.info(f"[CmdbService] Created site '{site_code}'")
    return get_site(conn, site_id)

def update_site(conn, site_id: str, **fields) -> dict:
    from services.site_identity_service import is_reserved_system_site
    current = get_site(conn, site_id)
    if (is_reserved_system_site(site_id) or is_reserved_system_site(current.get('site_code'))) and any(fields.get(k) is not None and fields[k] != current.get(k) for k in ('site_name', 'site_code')):
        raise ValueError("系统默认站点不能改名或修改编码，请新建普通站点。")
    if fields.get('site_code') is not None and conn.execute("SELECT 1 FROM sites WHERE site_code = ? AND id != ?", (fields['site_code'], site_id)).fetchone():
        raise ValueError(f"Site code already exists: {fields['site_code']}")
    cols = ('site_code', 'site_name', 'country', 'state_province', 'city', 'district', 'contact_name', 'contact_phone', 'contact_email', 'timezone', 'address', 'status', 'tenant_id')
    if _dynamic_update(conn, 'sites', site_id, cols, fields, (('updated_at', _utc_now()),), nullable_cols=frozenset({'country', 'state_province', 'city', 'district', 'contact_name', 'contact_phone', 'contact_email', 'address'})):
        _bump_cmdb_reference_versions(conn, reference_domain="sites"); conn.commit()
    return get_site(conn, site_id)

def _cleanup_empty_site_residue(conn, site_id: str) -> dict | None:
    from services.vlan_discovery_service import is_system_default_vlan
    live_refs = (('devices', 'site_id'), ('physical_assets', 'site_id'), ('prefixes', 'site_id'), ('topology_links', 'source_site_id'), ('topology_links', 'target_site_id'), ('topology_observations', 'source_site_id'), ('vlan_business_bindings', 'site_id'))
    if any(_count_reference(conn, t, c, site_id) for t, c in live_refs): return None
    vlan_rows = conn.execute("SELECT id, vlan_id, name, discovery_source FROM vlans WHERE site_id = ?", (site_id,)).fetchall()
    if any(not is_system_default_vlan(r['vlan_id'], r['name'], platform='Cisco' if str(r['discovery_source'] or '').strip().lower() not in ('', 'manual') else '', discovery_source=r['discovery_source']) for r in vlan_rows):
        return None
    vlan_ids = [str(r['id']) for r in vlan_rows if r['id']]
    if vlan_ids and int(conn.execute(f"SELECT COUNT(*) AS cnt FROM prefixes WHERE vlan_id IN ({_ph(vlan_ids)})", vlan_ids).fetchone()['cnt'] or 0):
        return None
    if run_ids := [str(r['id']) for r in conn.execute("SELECT id FROM topology_discovery_runs WHERE site_id = ?", (site_id,)).fetchall() if r['id']]:
        rph = _ph(run_ids)
        for tbl, col in (('topology_discovery_run_devices', 'run_id'), ('topology_observations', 'discovery_run_id'), ('topology_discovery_runs', 'id')):
            conn.execute(f"DELETE FROM {tbl} WHERE {col} IN ({rph})", run_ids)
    if vlan_ids: conn.execute(f"DELETE FROM vlans WHERE id IN ({_ph(vlan_ids)})", vlan_ids)
    return {'vlans': len(vlan_ids), 'topology_discovery_runs': len(run_ids)}

def delete_site(conn, site_id: str, replacement_site_id: str = '') -> dict:
    from fastapi import HTTPException
    from core.license import get_license_status
    site, replacement_site_id = get_site(conn, site_id), (replacement_site_id or '').strip()
    if replacement_site_id == site_id: raise ValueError("Replacement site must be different from the site being deleted")
    replacement = get_site(conn, replacement_site_id) if replacement_site_id else None
    has_dcim = get_license_status().has_module('dcim')
    dcim_refs = (('racks', 'site_id'), ('odf_frames', 'site_id'), ('fiber_cables', 'site_id'), ('spatial_plans', 'site_id'), ('spatial_layouts', 'site_id'))
    base_refs = (('devices', 'site_id'), ('vlans', 'site_id'), ('prefixes', 'site_id'), ('physical_assets', 'site_id'), ('topology_discovery_runs', 'site_id'), ('topology_links', 'source_site_id'), ('topology_links', 'target_site_id'), ('topology_observations', 'source_site_id'), ('vlan_business_bindings', 'site_id'))
    refs = base_refs + dcim_refs
    counts = {f'{t}.{c}': cnt for t, c in refs if (cnt := _safe_count_reference(conn, t, c, site_id))}
    blockers = [f'{k}={site_id} ({cnt})' for k, cnt in counts.items()]
    legacy_labels = [x for x in (site_id, site.get('site_code') or '', site.get('site_name') or '') if x]
    legacy_cnt = conn.execute(f"SELECT COUNT(*) AS cnt FROM racks WHERE COALESCE(site_id, '') <> ? AND COALESCE(datacenter, '') IN ({_ph(legacy_labels)})", [site_id, *legacy_labels]).fetchone()['cnt'] if legacy_labels and _table_column_exists(conn, 'racks', 'datacenter') else 0
    if legacy_cnt:
        counts['racks.datacenter'] = legacy_cnt; blockers.append(f'racks.datacenter={site.get("site_code") or site_id} ({legacy_cnt})')
    dcim_ref_keys = {f'{t}.{c}' for t, c in dcim_refs} | {'racks.datacenter'}
    protected_ref_keys = dcim_ref_keys | {'physical_assets.site_id', 'devices.site_id'}
    dcim_ref_count = sum(counts.get(k, 0) for k in dcim_ref_keys)
    protected_ref_count = sum(counts.get(k, 0) for k in protected_ref_keys)
    if (not has_dcim and dcim_ref_count > 0) or (not replacement_site_id and protected_ref_count > 0):
        raise HTTPException(
            status_code=409,
            detail={
                'code': 'SITE_PROTECTED_REFERENCES',
                'message': 'Site still has protected references and cannot be deleted',
                'reference_count': int(protected_ref_count),
            },
        )
    cleaned_refs: dict[str, int] = {}
    if blockers and not replacement_site_id and set(counts).issubset({'vlans.site_id', 'topology_discovery_runs.site_id'}) and not legacy_cnt and (cleaned := _cleanup_empty_site_residue(conn, site_id)) is not None:
        cleaned_refs, blockers, counts = cleaned, [], {}
    if blockers and not replacement_site_id:
        raise ValueError(f"Cannot delete site {site.get('site_code') or site_id}: still referenced by {'; '.join(blockers)}. Select a replacement site and retry.")
    try:
        if replacement_site_id:
            for t, c in refs:
                if counts.get(f'{t}.{c}', 0): conn.execute(f'UPDATE {t} SET {c} = ? WHERE {c} = ?', (replacement_site_id, site_id))
            if legacy_cnt:
                replacement = replacement or get_site(conn, replacement_site_id)
                rlbl = replacement.get('site_code') or replacement.get('site_name') or replacement_site_id
                conn.execute(f"UPDATE racks SET site_id = ?, datacenter = ? WHERE COALESCE(site_id, '') <> ? AND COALESCE(datacenter, '') IN ({_ph(legacy_labels)})", [replacement_site_id, rlbl, site_id, *legacy_labels])
        conn.execute("DELETE FROM sites WHERE id = ?", (site_id,))
        _bump_cmdb_reference_versions(conn, reference_domain="sites"); conn.commit()
    except Exception:
        conn.rollback(); raise
    logger.info(f"[CmdbService] Deleted site {site_id} ({site.get('site_code')})")
    return {'deleted_site_id': site_id, 'replacement_site_id': replacement_site_id or None, 'migrated_references': counts if replacement_site_id else {}, 'cleaned_references': cleaned_refs, 'replacement_site_code': replacement.get('site_code') if replacement else None}

def list_vrfs(conn, tenant_id: str = '', q: str = '', page: int | None = None, page_size: int = 20) -> list[dict] | dict:
    pat = f"%{str(q or '').strip().lower()}%" if str(q or '').strip() else '%%'
    where, params = "WHERE (LOWER(COALESCE(vrf_name, '')) LIKE ? OR LOWER(COALESCE(rd, '')) LIKE ? OR LOWER(COALESCE(description, '')) LIKE ?)", [pat, pat, pat]
    if tenant_id: where += " AND tenant_id = ?"; params.append(tenant_id)
    if page is None:
        return _fetch_dicts(conn, f"SELECT * FROM vrfs {where} ORDER BY vrf_name", params)
    np, nps = max(int(page or 1), 1), min(max(int(page_size or 20), 1), 100)
    offset = (np - 1) * nps
    rows = _fetch_dicts(conn, f"SELECT *, COUNT(*) OVER() AS _total_count FROM vrfs {where} ORDER BY vrf_name, id LIMIT ? OFFSET ?", (*params, nps, offset))
    if rows:
        total = int(rows[0].get('_total_count') or 0)
        for r in rows:
            r.pop('_total_count', None)
    elif offset > 0:
        total = _row_count(conn.execute(f"SELECT COUNT(*) AS cnt FROM vrfs {where}", tuple(params)).fetchone())
    else:
        total = 0
    return _page_envelope(rows, total, np, nps)

def get_vrf(conn, vrf_id: str) -> dict: return _get_by_id(conn, 'vrfs', vrf_id, 'VRF')

def create_vrf(conn, *, vrf_name: str, rd: str = '', description: str = '', tenant_id: str = _DEFAULT_TENANT) -> dict:
    target_tenant = tenant_id or _DEFAULT_TENANT
    if conn.execute("SELECT 1 FROM vrfs WHERE vrf_name = ? AND COALESCE(tenant_id, ?) = ?", (vrf_name, _DEFAULT_TENANT, target_tenant)).fetchone():
        raise ValueError(f"VRF name already exists: {vrf_name}")
    vrf_id = _new_id('vrf')
    conn.execute("INSERT INTO vrfs (id, vrf_name, rd, description, tenant_id) VALUES (?, ?, ?, ?, ?)", (vrf_id, vrf_name, rd, description, target_tenant))
    from services.ipam_address_space_service import ensure_vrf_address_space
    ensure_vrf_address_space(conn, vrf_id=vrf_id, security_tenant_id=target_tenant, name=vrf_name)
    _bump_cmdb_reference_versions(conn, reference_domain="vrfs"); conn.commit()
    logger.info(f"[CmdbService] Created VRF '{vrf_name}'")
    return get_vrf(conn, vrf_id)

def update_vrf(conn, vrf_id: str, **fields) -> dict:
    req = {k: fields[k] for k in ('vrf_name', 'rd', 'description', 'tenant_id') if (k in {'rd', 'description'} and k in fields) or fields.get(k) is not None}
    if not req:
        return get_vrf(conn, vrf_id)
    try:
        _set_vrf_maintenance_lock_timeout(conn)
        if not (existing_row := conn.execute('SELECT * FROM vrfs WHERE id = ? FOR UPDATE', (vrf_id,)).fetchone()):
            raise ValueError(f"VRF not found: {vrf_id}")
        existing = _row_to_dict(existing_row)
        mapping = conn.execute("SELECT id, security_tenant_id, name FROM ipam_address_spaces WHERE vrf_id = ? FOR UPDATE", (vrf_id,)).fetchone()
        target_name, target_tenant = req.get('vrf_name', existing.get('vrf_name')), req.get('tenant_id', existing.get('tenant_id')) or _DEFAULT_TENANT
        if mapping and str(mapping['security_tenant_id']) != str(target_tenant):
            raise ValueError('VRF tenant cannot change while an IPAM address-space mapping exists')
        if ('vrf_name' in req or 'tenant_id' in req) and conn.execute("SELECT 1 FROM vrfs WHERE vrf_name = ? AND COALESCE(tenant_id, ?) = ? AND id != ?", (target_name, _DEFAULT_TENANT, target_tenant, vrf_id)).fetchone():
            raise ValueError(f"VRF name already exists in tenant: {target_name}")
        if mapping and 'vrf_name' in req and conn.execute("SELECT 1 FROM ipam_address_spaces WHERE security_tenant_id = ? AND lower(btrim(name)) = lower(btrim(?)) AND id != ? LIMIT 1", (mapping['security_tenant_id'], target_name, mapping['id'])).fetchone():
            raise ValueError('IPAM address-space name already exists in this security tenant')
        _dynamic_update(conn, 'vrfs', vrf_id, ('vrf_name', 'rd', 'description', 'tenant_id'), {k: (_DEFAULT_TENANT if k == 'tenant_id' and not v else v) for k, v in req.items()}, nullable_cols=frozenset({'rd', 'description'}))
        if mapping and 'vrf_name' in req:
            conn.execute("UPDATE ipam_address_spaces SET name = ?, updated_at = ?, revision = revision + 1 WHERE id = ?", (target_name, _utc_now(), mapping['id']))
        _bump_cmdb_reference_versions(conn, reference_domain="vrfs"); conn.commit()
        return get_vrf(conn, vrf_id)
    except Exception as exc:
        conn.rollback()
        if (lock_err := _vrf_lock_contention_error(exc)): raise lock_err from exc
        cname = getattr(getattr(exc, 'diag', None), 'constraint_name', '')
        if cname == 'uq_vrfs_tenant_name': raise ValueError(f"VRF name already exists in tenant: {fields.get('vrf_name')}") from exc
        if cname == 'uq_ipam_address_spaces_tenant_name': raise ValueError('IPAM address-space name already exists in this security tenant') from exc
        raise

def delete_vrf(conn, vrf_id: str) -> None:
    try:
        _set_vrf_maintenance_lock_timeout(conn); _lock_legacy_scope_reference_tables(conn)
        if not conn.execute('SELECT * FROM vrfs WHERE id = ? FOR UPDATE', (vrf_id,)).fetchone():
            raise ValueError(f"VRF not found: {vrf_id}")
        mapping = conn.execute('SELECT id FROM ipam_address_spaces WHERE vrf_id = ? FOR UPDATE', (vrf_id,)).fetchone()
        space_id = str(mapping['id']) if mapping else ''
        ignored = {(str(_row_to_dict(conn.execute('SELECT current_schema() AS schema_name').fetchone()).get('schema_name') or 'public'), "ipam_address_spaces", "vrf_id")} if mapping else set()
        vrf_b = [f"{t}.{c}" for t, c, hit in _scope_references(conn, target_table='vrfs', target_id=vrf_id, ignored_columns=ignored) if hit]
        spc_b = [f"{t}.{c}" for t, c, hit in _scope_references(conn, target_table='ipam_address_spaces', target_id=space_id) if hit] if mapping else []
        if vrf_b or spc_b:
            groups = ([f"VRF references: {', '.join(vrf_b)}"] if vrf_b else []) + ([f"IPAM address space {space_id} references: {', '.join(spc_b)}"] if spc_b else [])
            raise ValueError('VRF cannot be deleted while resources or contexts still reference it: ' + '; '.join(groups))
        if mapping: conn.execute('DELETE FROM ipam_address_spaces WHERE id = ?', (space_id,))
        conn.execute("DELETE FROM vrfs WHERE id = ?", (vrf_id,))
        _bump_cmdb_reference_versions(conn, reference_domain="vrfs"); conn.commit()
        logger.info(f"[CmdbService] Deleted VRF {vrf_id}")
    except Exception as exc:
        conn.rollback()
        if (lock_err := _vrf_lock_contention_error(exc)): raise lock_err from exc
        raise
# VLAN helpers
def _build_vlan_scope_tree(conn, rows: list[dict], *, dev_meta: dict[str, dict] | None = None) -> list[dict]:
    root = {"id": "root", "kind": "root", "label": "All assets", "count": 0, "branch": {}, "children": []}
    metadata = dev_meta if dev_meta is not None else {str(r['id']): dict(r) for r in conn.execute("SELECT d.id, d.hostname, d.ip_address, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), 'unassigned') AS site_id, COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), NULLIF(d.site, ''), 'Unassigned site') AS site_name, COALESCE(NULLIF(pa.asset_type, ''), 'network_device') AS asset_type, COALESCE(NULLIF(pa.device_category, ''), NULLIF(d.device_category, ''), 'other') AS device_category, COALESCE(NULLIF(pa.device_role, ''), NULLIF(d.role, ''), 'unassigned') AS device_role FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON (s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, '')) OR (COALESCE(d.site_id, '') = '' AND (s.site_code = d.site OR s.site_name = d.site)))").fetchall()}
    def find_or_create(parent: dict, nid: str, kind: str, label: str, branch: dict) -> dict:
        if (node := next((i for i in parent['children'] if i['id'] == nid), None)) is None:
            node = {'id': nid, 'kind': kind, 'label': label or 'Unassigned', 'count': 0, 'branch': branch, 'children': []}
            parent['children'].append(node)
        node['count'] += 1
        return node
    for row in rows:
        dev = metadata.get(str(row.get('device_id') or ''), {})
        sid = str(row.get('site_id') or dev.get('site_id') or dev.get('resolved_site_id') or 'unassigned')
        sname = str(row.get('site_name') or dev.get('site_name') or 'Unassigned site')
        atype = str(dev.get('asset_type') or row.get('asset_type') or 'network_device')
        cat = str(dev.get('device_category') or row.get('device_category') or 'other')
        role = str(dev.get('device_role') or row.get('device_role') or 'unassigned')
        root['count'] += 1
        sb = {'site_id': sid}
        snode = find_or_create(root, f'site:{sid}', 'site', sname, sb)
        anode = find_or_create(snode, f"{snode['id']}:type:{atype}", 'type', atype, {**sb, 'asset_type': atype})
        cnode = find_or_create(anode, f"{anode['id']}:category:{cat}", 'category', cat, {**sb, 'asset_type': atype, 'device_category': cat})
        find_or_create(cnode, f"{cnode['id']}:role:{role}", 'role', role, {**sb, 'asset_type': atype, 'device_category': cat, 'device_role': '' if role == 'unassigned' else role})
    return [root]

def _vlan_list_filter_sql(site_id: str, tenant_id: str, q: str, status: str, *, site_ids: tuple[str, ...] | None = None, snapshot_search: bool = True) -> tuple[str, tuple]:
    clauses, params = [], []
    if site_id:
        if site_id == 'unassigned': clauses.append("COALESCE(v.site_id, '') = ''")
        else: clauses.append("v.site_id = ?"); params.append(site_id)
    elif site_ids is not None:
        clauses.append(f"v.site_id IN ({_ph(site_ids)})" if site_ids else "1 = 0")
        params.extend(site_ids)
    if tenant_id: clauses.append("v.tenant_id = ?"); params.append(tenant_id)
    if status and status != 'all': clauses.append("v.status = ?"); params.append(status)
    if q and q.strip():
        fuzzy, sexpr = f"%{q.strip().lower()}%", _device_site_expression('d')
        snap = (
            f"OR EXISTS (SELECT 1 FROM cmdb_device_vlan_observations o JOIN cmdb_collection_snapshots s ON s.device_id=o.device_id AND s.domain='vlan_inventory' AND s.successful_generation=o.generation JOIN devices d ON d.id=o.device_id WHERE o.vlan_id=v.vlan_id AND {sexpr}=COALESCE(v.site_id, '') AND (LOWER(COALESCE(o.vlan_name, '')) LIKE ? OR LOWER(COALESCE(d.hostname, '')) LIKE ? OR LOWER(COALESCE(d.ip_address, '')) LIKE ?)) "
            f"OR EXISTS (SELECT 1 FROM cmdb_device_vlan_port_observations p JOIN cmdb_collection_snapshots s ON s.device_id=p.device_id AND s.domain='vlan_inventory' AND s.successful_generation=p.generation JOIN devices d ON d.id=p.device_id WHERE p.vlan_id=v.vlan_id AND {sexpr}=COALESCE(v.site_id, '') AND LOWER(COALESCE(p.interface_name, '')) LIKE ?) "
        ) if snapshot_search else ''
        clauses.append(
            f"(LOWER(CAST(v.vlan_id AS TEXT)) LIKE ? OR LOWER(COALESCE(v.name, '')) LIKE ? "
            f"OR EXISTS (SELECT 1 FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE {sexpr} = COALESCE(v.site_id, '') AND (LOWER(COALESCE(d.hostname, '')) LIKE ? OR LOWER(COALESCE(d.ip_address, '')) LIKE ? OR LOWER(COALESCE(i.interface_name, '')) LIKE ? OR LOWER(COALESCE(i.primary_ip, '')) LIKE ? OR LOWER(COALESCE(i.ip_address, '')) LIKE ? OR LOWER(COALESCE(i.description, '')) LIKE ?)) "
            f"{snap}OR EXISTS (SELECT 1 FROM prefixes p WHERE p.vlan_id = v.id AND (LOWER(COALESCE(p.prefix, '')) LIKE ? OR LOWER(COALESCE(p.gateway, '')) LIKE ?)) "
            f"OR EXISTS (SELECT 1 FROM vlan_business_bindings b WHERE b.vlan_id = v.vlan_id AND b.site_id = COALESCE(v.site_id, '') AND (LOWER(COALESCE(b.business_system, '')) LIKE ? OR LOWER(COALESCE(b.department, '')) LIKE ? OR LOWER(COALESCE(b.owner, '')) LIKE ?)))"
        )
        params.extend([fuzzy] * (17 if snapshot_search else 13))
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", tuple(params)

def _vlan_svi_networks(svi_rows: list, inventory: dict[str, str]) -> tuple[list[str], list[str]]:
    gateways, prefixes = [], []
    for svi in svi_rows:
        if not (raw_ip := str(svi['primary_ip'] or svi['ip_address'] or '').strip()): continue
        orig_has_slash, plen = '/' in raw_ip, str(svi['ip_prefix_length'] or '').strip()
        if not plen:
            raw_ip, plen = raw_ip.split('/', 1) if orig_has_slash else (raw_ip, inventory.get(_normalize_interface_name_cached(svi['interface_name']), ''))
        if not (host := raw_ip.split('/', 1)[0].strip()): continue
        if plen and '.' in plen:
            try: plen = str(ipaddress.IPv4Network(f'0.0.0.0/{plen}').prefixlen)
            except ValueError: plen = ''
        try: addr = ipaddress.ip_interface(f'{host}/{plen or 32}')
        except ValueError: continue
        gateways.append(str(addr.ip))
        prefixes.append(str(addr.network) if (plen and plen != '32') or orig_has_slash else str(addr.ip))
    return gateways, list(dict.fromkeys(prefixes))

def _vlan_svi_gateway_present(svi_facts: list[dict]) -> bool:
    for fact in svi_facts:
        if not (raw := str(fact.get('svi_ip') or '').strip()): continue
        try:
            ipaddress.ip_interface(raw) if '/' in raw else ipaddress.ip_address(raw)
            return True
        except ValueError: continue
    return False

def _project_vlan_endpoints(arp_rows, mac_rows, details: dict | None = None) -> dict:
    by_dev = details is not None
    if details is None: details = {None: []}
    seen = set()
    for src, rows in (('arp', arp_rows), ('mac', mac_rows)):
        for row in rows:
            grp = (str(row['site_scope'] or ''), int(row['vlan_id'] or 0), str(row['device_id'] or '')) if by_dev else None
            if grp not in details: continue
            ip, mac, hn, intf = (str(row['ip_address'] or '') if src == 'arp' else ''), str(row['mac_address'] or ''), str(row['device_hostname'] or ''), str(row['interface_name'] or '')
            ident = (grp, src, ip, mac, hn if src == 'arp' else f'{hn}:{intf}')
            if ident in seen: continue
            seen.add(ident)
            details[grp].append({'source': src, 'ip_address': ip, 'mac_address': mac, 'interface_name': intf, 'device_hostname': hn, 'device_ip': str(row['device_ip'] or ''), 'last_updated': row['last_updated']})
    return details

def _load_vlan_page_endpoint_details(conn, candidates: list[dict]) -> dict[tuple[str, int, str], list[dict]]:
    keys = sorted({(str(r.get('_scope_site') or ''), int(r.get('vlan_id') or 0), str(r.get('device_id') or '')) for r in candidates})
    details: dict[tuple[str, int, str], list[dict]] = {k: [] for k in keys}
    if not keys: return details
    sexpr, preds, params = _device_site_expression('d'), [], []
    for scope_site, vlan_num, did in keys:
        preds.append(f"(x.vlan_id = ? AND {sexpr} = ?" + (" AND x.device_id = ?)" if did else ")"))
        params.extend((vlan_num, scope_site, did) if did else (vlan_num, scope_site))
    where = " OR ".join(preds)
    arp_rows = conn.execute(f"SELECT {sexpr} AS site_scope, x.vlan_id, x.device_id, x.ip_address, x.mac_address, x.interface_name, x.last_updated, d.hostname AS device_hostname, d.ip_address AS device_ip FROM arp_table x JOIN devices d ON d.id = x.device_id WHERE {where} ORDER BY x.ip_address, d.hostname", tuple(params)).fetchall()
    mac_rows = conn.execute(f"SELECT {sexpr} AS site_scope, x.vlan_id, x.device_id, x.mac_address, x.interface_name, x.last_updated, d.hostname AS device_hostname, d.ip_address AS device_ip FROM mac_table x JOIN devices d ON d.id = x.device_id WHERE {where} ORDER BY x.mac_address, d.hostname", tuple(params)).fetchall()
    return _project_vlan_endpoints(arp_rows, mac_rows, details)

_VLAN_DEVICE_METADATA_SELECT = "SELECT d.id, d.hostname, d.ip_address, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), 'unassigned') AS resolved_site_id, COALESCE(NULLIF(pa.asset_type, ''), 'network_device') AS asset_type, COALESCE(NULLIF(pa.device_category, ''), NULLIF(d.device_category, ''), 'other') AS device_category, COALESCE(NULLIF(pa.device_role, ''), NULLIF(d.role, ''), 'unassigned') AS device_role FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "

def _vlan_prefix_details(conn, vlan_pks: list[str]) -> tuple[dict[str, list], dict[str, int]]:
    if not vlan_pks: return {}, {}
    rows = conn.execute(f"SELECT p.id, p.vlan_id, p.prefix, p.gateway, p.vrf_id, v.vrf_name, gd.hostname AS gateway_device_name, gi.interface_name AS gateway_interface_name FROM prefixes p LEFT JOIN vrfs v ON v.id = p.vrf_id LEFT JOIN devices gd ON gd.id = p.gateway_device_id LEFT JOIN interfaces gi ON gi.id = p.gateway_interface_id WHERE p.vlan_id IN ({_ph(vlan_pks)}) ORDER BY p.prefix", tuple(vlan_pks)).fetchall()
    by_pk: dict[str, list] = {}
    for row in rows:
        p = _row_to_dict(row)
        by_pk.setdefault(str(p.get('vlan_id') or ''), []).append(p)
    pids = sorted({str(r['id']) for r in rows if r['id']})
    ip_counts = {str(r['prefix_id']): int(r['count'] or 0) for r in conn.execute(f"SELECT prefix_id, COUNT(*) AS count FROM ip_addresses WHERE prefix_id IN ({_ph(pids)}) GROUP BY prefix_id", tuple(pids)).fetchall()} if pids else {}
    return by_pk, ip_counts

def _fill_vlan_prefix_details(item: dict, prefix_rows: list, ip_count_by_prefix: dict[str, int]) -> None:
    gw = next((r for r in prefix_rows if r.get('gateway')), None)
    item.update({'prefix_count': len(prefix_rows), 'prefixes': ', '.join(str(r.get('prefix') or '') for r in prefix_rows if r.get('prefix')), 'ip_count': sum(ip_count_by_prefix.get(str(r['id']), 0) for r in prefix_rows if r.get('id')), 'gateway': gw.get('gateway') if gw else '', 'gateway_device': gw.get('gateway_device_name') if gw else '', 'gateway_interface': gw.get('gateway_interface_name') if gw else '', 'vrf_name': gw.get('vrf_name') if gw else ''})

def _fill_vlan_bindings(item: dict, bindings: list[dict]) -> None:
    item.update({'business_count': len(bindings), 'business_systems': ', '.join(str(r['business_system'] or '') for r in bindings), 'business_departments': ', '.join(sorted({str(r['department'] or '') for r in bindings if r['department']})), 'business_owners': ', '.join(sorted({str(r['owner'] or '') for r in bindings if r['owner']})), 'highest_business_level': next((lvl for lvl in ('P1', 'P2', 'P3', 'P4') if any(r['business_level'] == lvl for r in bindings)), '')})

def _port_detail_row(row: dict, *, device_id: str | None = None, device_hostname: str | None = None, device_ip: str | None = None, strip_desc: bool = False) -> dict:
    desc = str(row['description'] or '')
    out = {'device_id': device_id if device_id is not None else str(row['device_id'] or ''), 'device_hostname': device_hostname if device_hostname is not None else str(row['device_hostname'] or row['device_id'] or ''), 'device_ip': device_ip if device_ip is not None else str(row['device_ip'] or ''), 'interface_name': str(row['interface_name'] or ''), 'description': desc.strip() if strip_desc else desc}
    if row.get('source') == 'cmdb_cli_snapshot':
        out.update({'port_mode': str(row.get('port_mode') or 'unknown'), 'tagging': str(row.get('tagging') or 'unknown'), 'source': 'cmdb_cli_snapshot'})
    return out

def _list_vlans_page(conn, site_id: str, tenant_id: str, *, site_ids: tuple[str, ...] | None = None, device_scoped: bool, q: str, status: str, asset_type: str, device_category: str, device_role: str, page: int, page_size: int, include_details: bool, all_rows: bool = False, detail_vlan_pk: str | None = None, detail_device_id: str = '', snapshot_projection: dict | None = None) -> dict:
    from services.vlan_discovery_service import is_system_default_vlan, parse_vlan_id_from_interface, parse_vlan_values
    snap_avail = _cmdb_snapshot_schema_available(conn)
    where, filter_params = _vlan_list_filter_sql(site_id, tenant_id, q, status, site_ids=site_ids, snapshot_search=snap_avail)
    raw_vlans = _fetch_dicts(conn, f"SELECT v.id, v.vlan_id, v.name, v.site_id, v.tenant_id, v.status, v.discovery_source FROM vlans v{where} ORDER BY v.vlan_id", filter_params)
    if snapshot_projection is None:
        snapshot_projection = _current_vlan_snapshot_projection(conn, tenant_id=tenant_id or None, site_id=site_id, site_ids=site_ids, schema_available=snap_avail)
    snap_vlans, snap_ports, snap_intfs = snapshot_projection['vlan_observations'], snapshot_projection['vlan_ports'], snapshot_projection['interface_observations']
    synthetic_vlans: dict[str, dict] = {}
    if snap_vlans:
        canonical_keys = {(str(r['site_id'] or ''), int(r['vlan_id'] or 0)) for r in conn.execute("SELECT site_id, vlan_id FROM vlans").fetchall()}
        q_val, sintfs_by_dev, sports_by_dv = str(q or '').strip().lower(), {}, {}
        for obs in snap_intfs: sintfs_by_dev.setdefault(str(obs.get('device_id') or ''), []).append(obs)
        for p in snap_ports: sports_by_dv.setdefault((str(p.get('device_id') or ''), int(p.get('vlan_id') or 0)), []).append(p)
        for obs in snap_vlans:
            sc_site, vnum, ostatus = str(obs.get('resolved_site_id') or ''), int(obs.get('vlan_id') or 0), str(obs.get('vlan_status') or '')
            if (sc_site, vnum) in canonical_keys or (status and status != 'all' and ostatus != status): continue
            did = str(obs.get('device_id') or '')
            parts = [str(vnum), str(obs.get('vlan_name') or ''), str(obs.get('device_hostname') or ''), str(obs.get('device_ip') or ''), *(str(p.get('interface_name') or '') for p in sports_by_dv.get((did, vnum), []))]
            for intf in sintfs_by_dev.get(did, []):
                if parse_vlan_id_from_interface(intf.get('interface_name')) == vnum:
                    parts.extend((str(intf.get('interface_name') or ''), str(intf.get('description') or ''), str(intf.get('ip_address') or '')))
            if q_val and q_val not in ' '.join(parts).lower(): continue
            sid_key = f"cmdb-vlan-observed:{sc_site or 'unassigned'}:{vnum}"
            synthetic_vlans.setdefault(sid_key, {'id': sid_key, 'vlan_id': vnum, 'name': str(obs.get('vlan_name') or ''), 'site_id': sc_site, 'tenant_id': str(obs.get('tenant_id') or tenant_id or _DEFAULT_TENANT), 'status': ostatus or 'active', 'discovery_source': 'vlan_command', 'cmdb_observed_only': True})
        raw_vlans.extend(synthetic_vlans.values())
    site_expr, site_platforms = _device_site_expression('d'), {}
    for dev in conn.execute(f"SELECT {site_expr} AS site_id, d.platform, d.vendor FROM devices d").fetchall():
        site_platforms.setdefault(str(dev['site_id'] or ''), set()).add(str(dev['platform'] or dev['vendor'] or ''))
    filtered_vlans = [v for v in raw_vlans if not is_system_default_vlan(v.get('vlan_id'), v.get('name'), platform=next((val for val in site_platforms.get(str(v.get('site_id') or ''), set()) if any(t in val.lower() for t in ('cisco', 'ios', 'nxos'))), ''), discovery_source=v.get('discovery_source'))]
    if detail_vlan_pk: filtered_vlans = [r for r in filtered_vlans if str(r.get('id') or '') == str(detail_vlan_pk)]
    vlan_pks = [str(r['id']) for r in filtered_vlans if r.get('id')]
    vlan_nums, scope_sites = sorted({int(r.get('vlan_id') or 0) for r in filtered_vlans}), sorted({str(r.get('site_id') or '') for r in filtered_vlans})
    named_sites = [s for s in scope_sites if s]
    sites_by_id = {str(r['id']): _row_to_dict(r) for r in conn.execute(f"SELECT id, site_code, site_name FROM sites WHERE id IN ({_ph(named_sites)})", tuple(named_sites)).fetchall()} if named_sites else {}
    member_by_svd, member_by_sv, snap_members_by_id, shared_intf_by_id = {}, {}, {}, {}
    def add_member(sc_site: str, vnum: int, did: str, role: str, fact: dict) -> None:
        dm = member_by_svd.setdefault((sc_site, int(vnum), did), {'svi_rows': [], 'access_rows': [], 'device_ids': set()})
        mm = member_by_sv.setdefault((sc_site, int(vnum)), {'svi_rows': [], 'access_rows': [], 'device_ids': set()})
        fid = str(fact.get('id') or '')
        if not any(str(e.get('id') or '') == fid for e in dm[role]): dm[role].append(fact)
        if not any(str(e.get('id') or '') == fid and str(e.get('device_id') or '') == did for e in mm[role]): mm[role].append(fact)
        dm['device_ids'].add(did); mm['device_ids'].add(did)
    obs_by_svd, arp_by_svd, mac_by_svd, biz_cnt_by_sv = {}, {}, {}, {}
    if vlan_nums and scope_sites:
        vnum_set, vnum_ph, site_ph = set(vlan_nums), _ph(vlan_nums), _ph(scope_sites)
        for row in conn.execute(f"SELECT {site_expr} AS site_scope, i.id, i.device_id, i.interface_name, i.description, NULLIF(TRIM(COALESCE(i.description, '')), '') IS NULL AS description_is_empty, COALESCE(NULLIF(i.primary_ip, ''), NULLIF(i.ip_address, ''), '') AS svi_ip, i.access_vlan, i.native_vlan, i.allowed_vlans FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE {site_expr} IN ({site_ph}) AND (i.access_vlan IS NOT NULL OR i.native_vlan IS NOT NULL OR COALESCE(i.allowed_vlans, '') <> '' OR i.interface_name ~* '(vlan|bdi|irb)') ORDER BY d.hostname, i.interface_name", tuple(scope_sites)).fetchall():
            sc_site, did = str(row['site_scope'] or ''), str(row['device_id'] or '')
            svi_v = parse_vlan_id_from_interface(row['interface_name'])
            mem_vs = (parse_vlan_values(row['access_vlan']) | parse_vlan_values(row['native_vlan']) | parse_vlan_values(row['allowed_vlans'])) & vnum_set
            fact = {'id': str(row['id'] or ''), 'device_id': did, 'interface_name': str(row['interface_name'] or ''), 'description': str(row['description'] or ''), 'description_is_empty': bool(row['description_is_empty']), 'svi_ip': str(row['svi_ip'] or ''), 'port_mode': 'unknown', 'tagging': 'unknown'}
            shared_intf_by_id.setdefault(_interface_identity(did, row['interface_name']), fact)
            if svi_v in vnum_set and did not in snapshot_projection['successful']['interface_inventory']:
                add_member(sc_site, int(svi_v), did, 'svi_rows', fact)
            if did not in snapshot_projection['successful']['vlan_inventory']:
                for mv in mem_vs:
                    if svi_v != mv: add_member(sc_site, int(mv), did, 'access_rows', fact)
        for obs in snap_intfs:
            if (svi_v := parse_vlan_id_from_interface(obs.get('interface_name'))) not in vnum_set: continue
            did = str(obs.get('device_id') or '')
            sc_site, oid = str(snapshot_projection['successful']['interface_inventory'][did].get('resolved_site_id') or ''), f"cmdb-interface-observed:{did}:{obs.get('normalized_interface_name') or ''}"
            ip_s, desc = str(obs.get('ip_address') or ''), str(obs.get('description') or '')
            fact = {'id': oid, 'device_id': did, 'interface_name': str(obs.get('interface_name') or ''), 'description': desc, 'description_is_empty': not bool(desc.strip()), 'svi_ip': ip_s, 'primary_ip': ip_s, 'ip_address': ip_s, 'ip_prefix_length': obs.get('ip_prefix_length'), 'last_seen': obs.get('observed_at'), 'port_mode': 'unknown', 'tagging': 'unknown', 'source': 'cmdb_cli_snapshot'}
            snap_members_by_id[oid] = fact; add_member(sc_site, int(svi_v), did, 'svi_rows', fact)
        for p in snap_ports:
            sc_site, vnum, did = str(p.get('resolved_site_id') or ''), int(p.get('vlan_id') or 0), str(p.get('device_id') or '')
            if sc_site not in scope_sites or vnum not in vnum_set: continue
            ident = _interface_identity(did, p.get('normalized_interface_name'))
            iobs = snapshot_projection['interface_by_device_identity'].get(ident)
            desc = (str(iobs.get('description') or '') if iobs else '') if did in snapshot_projection['successful']['interface_inventory'] else str(shared_intf_by_id.get(ident, {}).get('description') or '')
            oid = f"cmdb-vlan-port-observed:{did}:{vnum}:{p.get('normalized_interface_name') or ''}"
            fact = {'id': oid, 'device_id': did, 'interface_name': str(p.get('interface_name') or ''), 'description': desc, 'description_is_empty': not bool(desc.strip()), 'svi_ip': '', 'primary_ip': '', 'ip_address': '', 'ip_prefix_length': None, 'last_seen': p.get('observed_at'), 'port_mode': str(p.get('port_mode') or 'unknown'), 'tagging': str(p.get('tagging') or 'unknown'), 'source': 'cmdb_cli_snapshot'}
            snap_members_by_id[oid] = fact; add_member(sc_site, vnum, did, 'access_rows', fact)
        for row in snap_vlans:
            sc_site, vnum = str(row.get('resolved_site_id') or ''), int(row.get('vlan_id') or 0)
            if sc_site in scope_sites and vnum in vnum_set: obs_by_svd.setdefault((sc_site, vnum), {})[str(row['device_id'])] = row
        for tbl, target in (('arp_table', arp_by_svd), ('mac_table', mac_by_svd)):
            for row in conn.execute(f"SELECT {site_expr} AS site_scope, x.vlan_id, x.device_id, COUNT(*) AS count, MAX(x.last_updated) AS last_updated FROM {tbl} x JOIN devices d ON d.id = x.device_id WHERE x.vlan_id IN ({vnum_ph}) AND {site_expr} IN ({site_ph}) GROUP BY {site_expr}, x.vlan_id, x.device_id", (*vlan_nums, *scope_sites)).fetchall():
                target.setdefault((str(row['site_scope'] or ''), int(row['vlan_id'] or 0)), {})[str(row['device_id'])] = {'count': int(row['count'] or 0), 'last_updated': row['last_updated']}
        for row in conn.execute(f"SELECT vlan_id, site_id, COUNT(*) AS count FROM vlan_business_bindings WHERE vlan_id IN ({vnum_ph}) AND site_id IN ({site_ph}) AND status <> 'retired' GROUP BY vlan_id, site_id", (*vlan_nums, *scope_sites)).fetchall():
            biz_cnt_by_sv[(int(row['vlan_id'] or 0), str(row['site_id'] or ''))] = int(row['count'] or 0)
    prefix_gw_by_vlan: dict[str, str] = {}
    if vlan_pks:
        for row in conn.execute(f"SELECT p.vlan_id, p.gateway FROM prefixes p WHERE p.vlan_id IN ({_ph(vlan_pks)}) AND NULLIF(p.gateway, '') IS NOT NULL ORDER BY p.prefix", tuple(vlan_pks)).fetchall():
            prefix_gw_by_vlan.setdefault(str(row['vlan_id'] or ''), str(row['gateway'] or ''))
    all_cand_dids, cand_specs, empty_mem = set(), [], {'svi_rows': [], 'access_rows': []}
    for vlan in filtered_vlans:
        vpk, vnum, sc_site = str(vlan.get('id') or ''), int(vlan.get('vlan_id') or 0), str(vlan.get('site_id') or '')
        vkey = (sc_site, vnum)
        dids = set(member_by_sv.get(vkey, {}).get('device_ids') or set()) | set(obs_by_svd.get(vkey, {})) | set(arp_by_svd.get(vkey, {})) | set(mac_by_svd.get(vkey, {}))
        all_cand_dids.update(dids)
        svi_cnt, biz_cnt = len({str(r['interface_name']) for r in member_by_sv.get(vkey, empty_mem)['svi_rows']}), biz_cnt_by_sv.get((vnum, sc_site), 0)
        targets = [(did, member_by_svd.get((sc_site, vnum, did), empty_mem)) for did in sorted(dids)] if (device_scoped and dids) else [('', member_by_sv.get(vkey, empty_mem))]
        for did, mem in targets:
            spec = {'_vlan_pk': vpk, '_scope_site': sc_site, 'vlan_id': vnum, '_summary_business': biz_cnt, '_summary_svi_count': svi_cnt, '_summary_port_count': len(mem['access_rows']), '_summary_undocumented_ports': sum(1 for r in mem['access_rows'] if r['description_is_empty'])}
            if did:
                spec.update({'device_id': did, '_summary_gateway': _vlan_svi_gateway_present(mem['svi_rows']), '_summary_arp': int(arp_by_svd.get(vkey, {}).get(did, {}).get('count') or 0), '_summary_mac': int(mac_by_svd.get(vkey, {}).get(did, {}).get('count') or 0)})
            else:
                gw = prefix_gw_by_vlan.get(vpk, '') or next((str(r['svi_ip'] or '').split('/', 1)[0].strip() for r in mem['svi_rows'] if str(r['svi_ip'] or '').strip()), '')
                spec.update({'site_id': sc_site, '_summary_gateway': bool(str(gw or '').strip()), '_summary_arp': sum(int(r.get('count') or 0) for r in arp_by_svd.get(vkey, {}).values()), '_summary_mac': sum(int(r.get('count') or 0) for r in mac_by_svd.get(vkey, {}).values())})
            cand_specs.append(spec)
    dev_meta = {str(r['id']): dict(r) for r in _chunked_rows(conn, f"{_VLAN_DEVICE_METADATA_SELECT}WHERE d.id IN ({{placeholders}})", sorted(all_cand_dids))} if all_cand_dids else {}
    for c in cand_specs:
        did, sc_site = str(c.get('device_id') or ''), str(c['_scope_site'])
        site = sites_by_id.get(sc_site, {})
        c.update({'site_code': site.get('site_code') or '', 'site_name': site.get('site_name') or '', 'asset_type': 'network_device', 'device_category': 'other', 'device_role': 'unassigned', 'device_hostname': '', 'device_ip': ''})
        if did:
            dev = dev_meta.get(did, {})
            c.update({'device_hostname': str(dev.get('hostname') or did), 'device_ip': str(dev.get('ip_address') or ''), 'asset_type': dev.get('asset_type') or 'network_device', 'device_category': dev.get('device_category') or 'other', 'device_role': dev.get('device_role') or 'unassigned', 'site_id': dev.get('resolved_site_id') or sc_site or ''})
    full_cands = sorted(cand_specs, key=lambda r: (str(r.get('device_hostname') or '').lower(), int(r.get('vlan_id') or 0), str(r.get('device_ip') or '')))
    filt_cands = [r for r in full_cands if (not asset_type or str(r.get('asset_type') or 'network_device') == asset_type) and (not device_category or str(r.get('device_category') or 'other') == device_category) and (not device_role or str(r.get('device_role') or 'unassigned') == device_role) and (not detail_device_id or str(r.get('device_id') or '') == str(detail_device_id))]
    nps, np = (max(1, len(filt_cands)) if all_rows else min(max(int(page_size or 20), 1), 100)), max(int(page or 1), 1)
    page_cands = filt_cands[(np - 1) * nps:(np - 1) * nps + nps]
    ckey = lambda c: (str(c['_vlan_pk']), str(c['_scope_site']), int(c.get('vlan_id') or 0), str(c.get('device_id') or '') if device_scoped else '')
    page_members, page_intf_roles = {ckey(c): {'svi_rows': [], 'access_rows': []} for c in page_cands}, {}
    for c in page_cands:
        ck, sc_site, vnum, did = ckey(c), str(c['_scope_site']), int(c.get('vlan_id') or 0), str(c.get('device_id') or '')
        nm = member_by_svd.get((sc_site, vnum, did), empty_mem) if (device_scoped and did) else member_by_sv.get((sc_site, vnum), empty_mem)
        for role in ('svi_rows', 'access_rows'):
            for f in nm[role]:
                if (iid := str(f['id'] or '')): page_intf_roles.setdefault(iid, []).append((ck, role))
    page_svi_dids: set[str] = set()
    def _attach_page_row(wrow: dict, roles: list[tuple[tuple, str]], did: str) -> None:
        for ck, role in roles:
            page_members[ck][role].append(wrow)
            if role == 'svi_rows' and did: page_svi_dids.add(did)
    for iid, fact in snap_members_by_id.items():
        if roles := page_intf_roles.get(iid):
            did = str(fact.get('device_id') or '')
            dev = dev_meta.get(did, {})
            _attach_page_row({**fact, 'device_hostname': dev.get('hostname') or did, 'device_ip': dev.get('ip_address') or ''}, roles, did)
    if sel_iids := sorted(iid for iid in page_intf_roles if iid not in snap_members_by_id):
        for row in _chunked_rows(conn, f"SELECT {site_expr} AS site_scope, i.id, i.device_id, i.interface_name, i.description, i.primary_ip, i.ip_address, i.ip_prefix_length, i.access_vlan, i.native_vlan, i.allowed_vlans, i.last_seen FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE i.id IN ({{placeholders}}) ORDER BY d.hostname, i.interface_name", sel_iids):
            wrow = _row_to_dict(row)
            did = str(wrow.get('device_id') or '')
            dev = dev_meta.get(did, {})
            wrow['device_hostname'], wrow['device_ip'] = dev.get('hostname'), dev.get('ip_address')
            _attach_page_row(wrow, page_intf_roles.get(str(wrow.get('id') or ''), []), did)
    ip_inv_by_dev: dict[str, dict[str, str]] = {}
    if page_svi_dids:
        snap_guard = f" AND {_no_intf_snap('ip_inventory')}" if snap_avail else ""
        for row in _chunked_rows(conn, f"SELECT device_id, interface, mask FROM ip_inventory WHERE device_id IN ({{placeholders}}){snap_guard}", sorted(page_svi_dids)):
            if (iname := _normalize_interface_name_cached(row['interface'])):
                ip_inv_by_dev.setdefault(str(row['device_id'] or ''), {})[iname] = str(row['mask'] or '').strip()
    for mems in page_members.values():
        for role in ('svi_rows', 'access_rows'):
            mems[role].sort(key=lambda r: (r['device_hostname'] is None, str(r['device_hostname'] or ''), r['interface_name'] is None, str(r['interface_name'] or '')))
    site_counts: dict[str, dict[str, object]] = {}
    for r in filt_cands:
        sk = str(r.get('site_id') or '').strip() or 'unassigned'
        ent = site_counts.setdefault(sk, {'key': sk, 'label': str(r.get('site_name') or r.get('site_code') or '未分配站点'), 'count': 0})
        ent['count'] = int(ent['count']) + 1
    summary = {'total': len({(str(r.get('site_id') or ''), int(r.get('vlan_id') or 0)) for r in filt_cands}), 'gateways': sum(1 for r in filt_cands if r['_summary_gateway']), 'arp': sum(int(r['_summary_arp'] or 0) for r in filt_cands), 'mac': sum(int(r['_summary_mac'] or 0) for r in filt_cands), 'unbound': sum(1 for r in filt_cands if not int(r['_summary_business'] or 0))}
    sel_vpks, sel_vnums, sel_sites = sorted({str(r['_vlan_pk']) for r in page_cands}), sorted({int(r['vlan_id']) for r in page_cands}), sorted({str(r['_scope_site']) for r in page_cands})
    page_vlan_rows = {str(r['id']): _row_to_dict(r) for r in conn.execute(f"SELECT v.* FROM vlans v WHERE v.id IN ({_ph(sel_vpks)})", tuple(sel_vpks)).fetchall()} if sel_vpks else {}
    page_vlan_rows.update({vpk: synthetic_vlans[vpk] for vpk in sel_vpks if vpk in synthetic_vlans})
    prefixes_by_vpk, ip_cnt_by_pfx = _vlan_prefix_details(conn, sel_vpks)
    bindings_by_vs: dict[tuple[int, str], list] = {}
    if sel_vnums and sel_sites:
        for b in _fetch_dicts(conn, f"SELECT vlan_id, site_id, business_system, department, owner, business_level FROM vlan_business_bindings WHERE vlan_id IN ({_ph(sel_vnums)}) AND site_id IN ({_ph(sel_sites)}) AND status <> 'retired' ORDER BY business_system", (*sel_vnums, *sel_sites)):
            bindings_by_vs.setdefault((int(b.get('vlan_id') or 0), str(b.get('site_id') or '')), []).append(b)
    ep_details = _load_vlan_page_endpoint_details(conn, page_cands) if include_details else {}
    display_rows, base_items = [], {}
    for c in page_cands:
        vpk, sc_site, vnum, did = str(c['_vlan_pk']), str(c['_scope_site']), int(c['vlan_id']), str(c.get('device_id') or '')
        if (vlan := page_vlan_rows.get(vpk)) is None: continue
        if vpk not in base_items:
            bi = dict(vlan)
            site = sites_by_id.get(sc_site)
            bi['site_code'], bi['site_name'] = (site.get('site_code'), site.get('site_name')) if site else ('', '')
            _fill_vlan_prefix_details(bi, prefixes_by_vpk.get(vpk, []), ip_cnt_by_pfx)
            _fill_vlan_bindings(bi, bindings_by_vs.get((int(bi.get('vlan_id') or 0), sc_site), []))
            base_items[vpk] = bi
        item, mems = dict(base_items[vpk]), page_members.get(ckey(c), empty_mem)
        svi_rows, acc_rows = mems['svi_rows'], mems['access_rows']
        undoc = sum(1 for r in acc_rows if not str(r['description'] or '').strip())
        if device_scoped and did:
            dinfo, (gws, pfxs) = dev_meta.get(did, {}), _vlan_svi_networks(svi_rows, ip_inv_by_dev.get(did, {}))
            vobs = obs_by_svd.get((sc_site, vnum), {}).get(did)
            asum, msum = arp_by_svd.get((sc_site, vnum), {}).get(did, {}), mac_by_svd.get((sc_site, vnum), {}).get(did, {})
            dhn, dip = str(c.get('device_hostname') or did), str(c.get('device_ip') or '')
            itimes, atime, mtime = [r['last_seen'] for r in (*svi_rows, *acc_rows) if r['last_seen']], asum.get('last_updated'), msum.get('last_updated')
            item.update({
                'device_id': did, 'device_hostname': dhn, 'device_ip': dip, 'asset_type': dinfo.get('asset_type') or 'network_device',
                'device_category': dinfo.get('device_category') or 'other', 'device_role': dinfo.get('device_role') or 'unassigned',
                'device_vlan_name': str(vobs['vlan_name'] or '') if vobs else '', 'device_vlan_status': str(vobs['vlan_status'] or '') if vobs else '',
                'device_vlan_observed_at': str(vobs['observed_at'] or '') if vobs else '', 'device_vlan_generation': int(vobs['generation'] or 0) if vobs else 0,
                'site_id': dinfo.get('resolved_site_id') or item.get('site_id') or '', 'device_count': 1, 'device_names': dhn, 'port_count': len(acc_rows),
                'svi_count': int(c.get('_summary_svi_count') or 0), 'undocumented_port_count': undoc,
                'svi_interfaces': ', '.join(str(r['interface_name'] or '') for r in svi_rows),
                'description': '; '.join(sorted({str(r['description'] or '') for r in svi_rows if r['description']})),
                'prefixes': ', '.join(pfxs), 'gateway': gws[0] if gws else '', 'gateway_device': dhn if gws else '',
                'gateway_interface': str(svi_rows[0]['interface_name'] or '') if gws and svi_rows else '',
                'arp_count': int(asum.get('count') or 0), 'mac_count': int(msum.get('count') or 0),
                'endpoint_last_seen_at': max([v for v in (atime, mtime) if v] or ['']),
                'interface_collected_at': max(itimes) if itimes else '', 'arp_collected_at': atime or '', 'mac_collected_at': mtime or '',
            })
            if include_details:
                item.update({'port_detail_rows': [_port_detail_row(r, device_id=did, device_hostname=dhn, device_ip=dip) for r in acc_rows], 'port_details': '; '.join(f"{dhn}:{r['interface_name']} - {str(r['description'] or '')}" for r in acc_rows), 'endpoint_details': ep_details.get((sc_site, vnum, did), [])})
        else:
            dnames = {str(r['device_hostname'] or r['device_id']) for r in (*svi_rows, *acc_rows)}
            ports = {f"{r['device_hostname'] or r['device_id']}:{r['interface_name']}" for r in acc_rows}
            svi_names, svi_descs = {str(r['interface_name']) for r in svi_rows}, {str(r['description'] or '').strip() for r in svi_rows if str(r['description'] or '').strip()}
            gw, gw_dev, gw_intf = str(item.get('gateway') or ''), item.get('gateway_device'), item.get('gateway_interface')
            if not gw:
                for r in svi_rows:
                    if (sip := str(r['primary_ip'] or r['ip_address'] or '').strip()):
                        gw, gw_dev, gw_intf = sip.split('/', 1)[0], str(r['device_hostname'] or r['device_id']), str(r['interface_name']); break
            asum, msum = arp_by_svd.get((sc_site, vnum), {}), mac_by_svd.get((sc_site, vnum), {})
            times = [r.get('last_updated') for r in (*asum.values(), *msum.values()) if r.get('last_updated')]
            item.update({'device_count': len(dnames), 'device_names': ', '.join(sorted(dnames)), 'port_count': len(ports), 'svi_count': len(svi_names), 'svi_interfaces': ', '.join(sorted(svi_names)), 'description': '; '.join(sorted(svi_descs)), 'gateway': gw, 'gateway_device': gw_dev, 'gateway_interface': gw_intf, 'undocumented_port_count': undoc, 'arp_count': sum(int(r.get('count') or 0) for r in asum.values()), 'mac_count': sum(int(r.get('count') or 0) for r in msum.values()), 'endpoint_last_seen_at': max(times) if times else ''})
            if include_details:
                item.update({'port_details': '; '.join(sorted(f"{r['device_hostname'] or r['device_id']}:{r['interface_name']} - {str(r['description'] or '').strip()}" for r in acc_rows)), 'port_detail_rows': [_port_detail_row(r, strip_desc=True) for r in acc_rows], 'endpoint_details': ep_details.get((sc_site, vnum, ''), [])})
        display_rows.append(item)
    return {'items': display_rows, 'total': len(filt_cands), 'page': np, 'page_size': nps, 'site_summary': sorted(site_counts.values(), key=lambda x: str(x['label']).lower()), 'tree': _build_vlan_scope_tree(conn, full_cands, dev_meta=dev_meta), 'summary': summary}

def list_vlans(conn, site_id: str = '', tenant_id: str = '', *, site_ids: tuple[str, ...] | None = None, device_scoped: bool = False, q: str = '', status: str = 'all', asset_type: str = '', device_category: str = '', device_role: str = '', page: int | None = None, page_size: int = 20, include_details: bool = True) -> list[dict] | dict:
    res = _list_vlans_page(conn, site_id, tenant_id, site_ids=site_ids, device_scoped=device_scoped, q=q, status=status, asset_type=asset_type, device_category=device_category, device_role=device_role, page=1 if page is None else page, page_size=page_size, include_details=include_details, all_rows=page is None)
    return res['items'] if page is None else res

def get_vlan_details(conn, vlan_pk: str, *, site_id: str = '', device_id: str = '') -> dict:
    from services.vlan_discovery_service import parse_vlan_id_from_interface, parse_vlan_values
    snap, observed_only = _current_vlan_snapshot_projection(conn), str(vlan_pk or '').startswith('cmdb-vlan-observed:')
    if observed_only:
        try:
            stoken, vtoken = str(vlan_pk).removeprefix('cmdb-vlan-observed:').rsplit(':', 1)
            vlan_num = int(vtoken)
        except (TypeError, ValueError) as exc: raise ValueError('VLAN not found') from exc
        vlan_site = '' if stoken == 'unassigned' else stoken
        if not 1 <= vlan_num <= 4094 or not any(int(r.get('vlan_id') or 0) == vlan_num and str(r.get('resolved_site_id') or '') == vlan_site for r in snap['vlan_observations']):
            raise ValueError('VLAN not found')
    else:
        if not (vlan := conn.execute("SELECT id, vlan_id, site_id FROM vlans WHERE id = ?", (str(vlan_pk),)).fetchone()):
            raise ValueError('VLAN not found')
        vlan_num, vlan_site = int(vlan['vlan_id'] or 0), str(vlan['site_id'] or '')
    req_site = str(site_id or '').strip()
    if req_site == 'unassigned':
        if vlan_site: raise ValueError('VLAN or device not found in the requested scope')
        req_site = ''
    dev_clause, dev_params = '', ()
    if device_id:
        dev = conn.execute(f"SELECT d.id, {_device_site_expression('d')} AS device_scope_site, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), 'unassigned') AS resolved_site_id FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE d.id = ?", (str(device_id),)).fetchone()
        if not dev or str(dev['device_scope_site'] or '') != vlan_site or (req_site and req_site not in {vlan_site, str(dev['resolved_site_id'] or '')}):
            raise ValueError('VLAN or device not found in the requested scope')
        dev_clause, dev_params = ' AND d.id = ?', (str(device_id),)
    elif req_site != vlan_site:
        raise ValueError('VLAN not found in the requested site')
    site_pred, site_params = _device_site_predicate('d', vlan_site)
    intf_rows = conn.execute(f"SELECT i.device_id, d.hostname AS device_hostname, d.ip_address AS device_ip, i.interface_name, i.description, i.primary_ip, i.ip_address, i.last_seen, i.access_vlan, i.native_vlan, i.allowed_vlans FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE {site_pred}{dev_clause} ORDER BY d.hostname, i.interface_name", (*site_params, *dev_params)).fetchall()
    port_rows, itimes, shared_by_id = [], [], {}
    isnap_devs, vsnap_devs, sintfs_by_id = snap['successful']['interface_inventory'], snap['successful']['vlan_inventory'], snap['interface_by_device_identity']
    for row in intf_rows:
        rdid = str(row['device_id'] or '')
        shared_by_id.setdefault(_interface_identity(rdid, row['interface_name']), _row_to_dict(row))
        if parse_vlan_id_from_interface(row['interface_name']) == vlan_num:
            if rdid not in isnap_devs and row['last_seen']: itimes.append(row['last_seen'])
            continue
        if rdid in vsnap_devs or vlan_num not in (parse_vlan_values(row['access_vlan']) | parse_vlan_values(row['native_vlan']) | parse_vlan_values(row['allowed_vlans'])): continue
        if row['last_seen']: itimes.append(row['last_seen'])
        port_rows.append({'device_id': rdid, 'device_hostname': str(row['device_hostname'] or row['device_id'] or ''), 'device_ip': str(row['device_ip'] or ''), 'interface_name': str(row['interface_name'] or ''), 'description': str(row['description'] or '').strip(), 'port_mode': 'unknown', 'tagging': 'unknown', 'source': 'shared_interface'})
    for obs in snap['interface_observations']:
        odid = str(obs.get('device_id') or '')
        if str(isnap_devs.get(odid, {}).get('resolved_site_id') or '') != vlan_site or (device_id and odid != str(device_id)): continue
        ident = _interface_identity(odid, obs.get('normalized_interface_name'))
        if (parse_vlan_id_from_interface(obs.get('interface_name')) == vlan_num or any(str(p.get('device_id') or '') == odid and int(p.get('vlan_id') or 0) == vlan_num and str(p.get('normalized_interface_name') or '') == ident[1] for p in snap['vlan_ports'])) and obs.get('observed_at'):
            itimes.append(obs['observed_at'])
    for p in snap['vlan_ports']:
        odid = str(p.get('device_id') or '')
        if int(p.get('vlan_id') or 0) != vlan_num or str(p.get('resolved_site_id') or '') != vlan_site or (device_id and odid != str(device_id)): continue
        ident = _interface_identity(odid, p.get('normalized_interface_name'))
        iobs = sintfs_by_id.get(ident)
        desc = (str(iobs.get('description') or '') if iobs else '') if odid in isnap_devs else str(shared_by_id.get(ident, {}).get('description') or '')
        port_rows.append({'device_id': odid, 'device_hostname': str(p.get('device_hostname') or odid), 'device_ip': str(p.get('device_ip') or ''), 'interface_name': str(p.get('interface_name') or ''), 'description': desc.strip(), 'port_mode': str(p.get('port_mode') or 'unknown'), 'tagging': str(p.get('tagging') or 'unknown'), 'source': 'cmdb_cli_snapshot'})
        if p.get('observed_at'): itimes.append(p['observed_at'])
    arp_rows = conn.execute(f"SELECT a.ip_address, a.mac_address, a.interface_name, a.last_updated, d.hostname AS device_hostname, d.ip_address AS device_ip FROM arp_table a JOIN devices d ON d.id = a.device_id WHERE a.vlan_id = ? AND {site_pred}{dev_clause} ORDER BY a.ip_address, d.hostname", (vlan_num, *site_params, *dev_params)).fetchall()
    mac_rows = conn.execute(f"SELECT m.mac_address, m.interface_name, m.last_updated, d.hostname AS device_hostname, d.ip_address AS device_ip FROM mac_table m JOIN devices d ON d.id = m.device_id WHERE m.vlan_id = ? AND {site_pred}{dev_clause} ORDER BY m.mac_address, d.hostname", (vlan_num, *site_params, *dev_params)).fetchall()
    atimes, mtimes = [r['last_updated'] for r in arp_rows if r['last_updated']], [r['last_updated'] for r in mac_rows if r['last_updated']]
    return {
        'cmdb_observed_only': observed_only, 'port_detail_rows': port_rows, 'endpoint_details': _project_vlan_endpoints(arp_rows, mac_rows)[None],
        'meta': {'port_count': len(port_rows), 'undocumented_port_count': sum(1 for r in port_rows if not r['description']), 'arp_count': len(arp_rows), 'mac_count': len(mac_rows), 'endpoint_last_seen_at': max(atimes + mtimes) if (atimes or mtimes) else '', 'interface_collected_at': max(itimes) if itimes else '', 'arp_collected_at': max(atimes) if atimes else '', 'mac_collected_at': max(mtimes) if mtimes else ''},
    }

def export_vlans(conn, site_id: str = '', tenant_id: str = '', *, site_ids: tuple[str, ...] | None = None) -> list[dict]:
    export_rows: list[dict] = []
    for vlan in list_vlans(conn, site_id=site_id, tenant_id=tenant_id, site_ids=site_ids, device_scoped=True):
        acc_rows, ep_details = list(vlan.get('port_detail_rows') or []), vlan.get('endpoint_details') or []
        common = {'站点': str(vlan.get('site_name') or vlan.get('site_code') or vlan.get('site_id') or '未分配站点'), 'VLAN ID': int(vlan.get('vlan_id') or 0), 'VLAN描述': str(vlan.get('description') or vlan.get('name') or ''), '网关': str(vlan.get('gateway') or ''), '网段': str(vlan.get('prefixes') or ''), '业务系统': str(vlan.get('business_systems') or ''), '业务部门': str(vlan.get('business_departments') or vlan.get('department') or ''), '负责人': str(vlan.get('business_owners') or vlan.get('owner') or ''), '接口采集时间': str(vlan.get('interface_collected_at') or ''), 'ARP采集时间': str(vlan.get('arp_collected_at') or ''), 'MAC采集时间': str(vlan.get('mac_collected_at') or '')}
        def ep_text(dhn: str, iname: str) -> str:
            matching = [i for i in ep_details if str(i.get('device_hostname') or '') == dhn and (not iname or str(i.get('interface_name') or '') == iname)] or [i for i in ep_details if str(i.get('device_hostname') or '') == dhn]
            vals = []
            for i in matching:
                if val := ' / '.join(p for p in (str(i.get('ip_address') or '').strip(), _format_mac_address(i.get('mac_address')), str(i.get('interface_name') or '').strip()) if p):
                    vals.append(f"{src}: {val}" if (src := str(i.get('source') or '').upper()) else val)
            return '; '.join(dict.fromkeys(vals))
        for row in acc_rows:
            dhn, iname = str(row['device_hostname'] or ''), str(row['interface_name'] or '')
            export_rows.append({**common, '设备名称': dhn, '设备IP': str(row['device_ip'] or ''), '接入接口': iname, '接口描述': str(row['description'] or ''), 'ARP/MAC信息': ep_text(dhn, iname)})
        if not acc_rows:
            gw_dev = str(vlan.get('gateway_device') or '')
            gw_ip = str(vlan.get('device_ip') or '') if (not gw_dev or gw_dev == str(vlan.get('device_hostname') or '')) else ''
            export_rows.append({**common, '设备名称': gw_dev, '设备IP': gw_ip, '接入接口': str(vlan.get('gateway_interface') or ''), '接口描述': str(vlan.get('description') or ''), 'ARP/MAC信息': ep_text(gw_dev, '')})
    return export_rows

def get_vlan(conn, vlan_pk: str) -> dict: return _get_by_id(conn, 'vlans', vlan_pk, 'VLAN')

def create_vlan(conn, *, vlan_id: int, name: str, site_id: str | None = None, status: str = 'active', tenant_id: str = _DEFAULT_TENANT) -> dict:
    if not (1 <= int(vlan_id) <= 4094): raise ValueError("vlan_id must be between 1 and 4094")
    if site_id and conn.execute("SELECT 1 FROM vlans WHERE site_id = ? AND vlan_id = ?", (site_id, vlan_id)).fetchone():
        raise ValueError(f"VLAN {vlan_id} already exists in this site")
    pk = _new_id('vlan')
    conn.execute("INSERT INTO vlans (id, vlan_id, name, site_id, status, tenant_id) VALUES (?, ?, ?, ?, ?, ?)", (pk, int(vlan_id), name, site_id, status, tenant_id or _DEFAULT_TENANT))
    _bump_versions(conn, ("vlans", "bindings")); conn.commit()
    logger.info(f"[CmdbService] Created VLAN {vlan_id} ('{name}')")
    return get_vlan(conn, pk)

def update_vlan(conn, vlan_pk: str, **fields) -> dict:
    existing = get_vlan(conn, vlan_pk)
    if any(fields.get(k) is not None for k in ('vlan_id', 'site_id')):
        tvlan, tsite = int(fields.get('vlan_id', existing.get('vlan_id'))), fields.get('site_id', existing.get('site_id'))
        if not (1 <= tvlan <= 4094): raise ValueError("vlan_id must be between 1 and 4094")
        if tsite and conn.execute("SELECT 1 FROM vlans WHERE site_id = ? AND vlan_id = ? AND id != ?", (tsite, tvlan, vlan_pk)).fetchone():
            raise ValueError(f"VLAN {tvlan} already exists in this site")
    if _dynamic_update(conn, 'vlans', vlan_pk, ('vlan_id', 'name', 'site_id', 'status', 'tenant_id'), fields, nullable_cols=frozenset({'site_id'})):
        _bump_versions(conn, ("vlans", "bindings")); conn.commit()
    return get_vlan(conn, vlan_pk)

def delete_vlan(conn, vlan_pk: str) -> None:
    vlan = get_vlan(conn, vlan_pk)
    dsrc, sscope, vnum = str(vlan.get('discovery_source') or 'manual').strip().lower(), str(vlan.get('site_id') or ''), int(vlan.get('vlan_id') or 0)
    if (bcnt := int(conn.execute("SELECT COUNT(*) FROM vlan_business_bindings WHERE COALESCE(site_id, '') = ? AND vlan_id = ?", (sscope, vnum)).fetchone()[0] or 0)):
        raise ValueError(f"Cannot delete VLAN: vlan_business_bindings.site_id={sscope},vlan_id={vlan.get('vlan_id')} ({bcnt})")
    if (acnt := _safe_count_reference(conn, 'interfaces', 'access_vlan', str(vlan.get('vlan_id')))) > 0:
        raise ValueError(f"Cannot delete VLAN: interfaces.access_vlan={vlan.get('vlan_id')} ({acnt})")
    if dsrc == 'manual':
        _raise_if_referenced(conn, "VLAN", [('prefixes', 'vlan_id', vlan_pk)])
    else:
        from services.vlan_discovery_service import has_live_vlan_observations
        if has_live_vlan_observations(conn, site_id=sscope, vlan_id=vnum):
            raise ValueError(f"Cannot delete VLAN: active device observations for site_id={sscope}, vlan_id={vlan.get('vlan_id')}")
        if (mcnt := int(conn.execute("SELECT COUNT(*) FROM prefixes WHERE vlan_id = ? AND COALESCE(manual_override, 0) <> 0", (vlan_pk,)).fetchone()[0] or 0)):
            raise ValueError(f"Cannot delete VLAN: prefixes.vlan_id={vlan_pk} ({mcnt} manual override)")
        conn.execute("UPDATE prefixes SET vlan_id = NULL WHERE vlan_id = ? AND COALESCE(manual_override, 0) = 0", (vlan_pk,))
    conn.execute("DELETE FROM vlans WHERE id = ?", (vlan_pk,))
    _bump_versions(conn, ("vlans", "bindings")); conn.commit()
    logger.info(f"[CmdbService] Deleted VLAN {vlan_pk}")

# VLAN business ownership bindings
def list_vlan_business_bindings(conn, *, site_id: str = '', vrf_id: str = '', vlan_id: int | None = None, q: str = '', status: str = '', tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, page: int | None = None, page_size: int = 20) -> list[dict] | dict:
    clauses, params = [], []
    for col, val in (('b.site_id = ?', site_id), ('b.vrf_id = ?', vrf_id), ('b.status = ?', status)):
        if val: clauses.append(col); params.append(val)
    if tenant_id:
        clauses.append('s.tenant_id = ?'); params.append(tenant_id)
    if site_ids is not None:
        clauses.append(f'b.site_id IN ({_ph(site_ids)})' if site_ids else '1 = 0')
        params.extend(site_ids)
    if vlan_id is not None: clauses.append('b.vlan_id = ?'); params.append(int(vlan_id))
    if q and q.strip():
        pat = f"%{q.strip().lower()}%"
        clauses.append("(LOWER(b.business_system) LIKE ? OR LOWER(COALESCE(b.department, '')) LIKE ? OR LOWER(COALESCE(b.owner, '')) LIKE ? OR LOWER(COALESCE(b.description, '')) LIKE ? OR CAST(b.vlan_id AS TEXT) LIKE ?)")
        params.extend([pat] * 5)
    base = f"FROM vlan_business_bindings b LEFT JOIN sites s ON s.id = NULLIF(b.site_id, '') LEFT JOIN vrfs r ON r.id = NULLIF(b.vrf_id, '') LEFT JOIN vlans v ON v.vlan_id = b.vlan_id AND COALESCE(v.site_id, '') = b.site_id{f' WHERE ' + ' AND '.join(clauses) if clauses else ''}"
    sel, order = "SELECT b.*, s.site_name, s.site_code, r.vrf_name, v.name AS vlan_name, v.status AS vlan_status ", " ORDER BY b.site_id, b.vrf_id, b.vlan_id, b.business_system"
    if page is None: return _fetch_dicts(conn, f"{sel}{base}{order}", params)
    np, nps = max(1, int(page)), min(100, max(1, int(page_size or 20)))
    crow = conn.execute(f"SELECT COUNT(DISTINCT b.id) AS total {base}", tuple(params)).fetchone()
    return _page_envelope(_fetch_dicts(conn, f"{sel}{base}{order} LIMIT ? OFFSET ?", (*params, nps, (np - 1) * nps)), int(crow['total'] or 0) if crow else 0, np, nps)

def get_vlan_business_binding(conn, binding_id: str) -> dict: return _get_by_id(conn, 'vlan_business_bindings', binding_id, 'VLAN business binding')

def _prepare_binding(conn, data: dict, exclude_id: str = '') -> tuple:
    site_id, vrf_id, vlan_id = str(data.get('site_id') or '').strip(), str(data.get('vrf_id') or '').strip(), int(data.get('vlan_id'))
    biz, dept, owner, desc = (str(data.get(k) or '').strip() for k in ('business_system', 'department', 'owner', 'description'))
    level, status = str(data.get('business_level') or 'P3').strip().upper(), str(data.get('status') or 'active').strip().lower()
    if not (1 <= vlan_id <= 4094): raise ValueError('vlan_id must be between 1 and 4094')
    if not biz: raise ValueError('business_system is required')
    if level not in {'P1', 'P2', 'P3', 'P4'}: raise ValueError('business_level must be P1, P2, P3 or P4')
    if status not in {'active', 'planned', 'retired'}: raise ValueError('status must be active, planned or retired')
    if site_id and not conn.execute('SELECT 1 FROM sites WHERE id = ?', (site_id,)).fetchone(): raise ValueError(f'Site not found: {site_id}')
    if vrf_id and not conn.execute('SELECT 1 FROM vrfs WHERE id = ?', (vrf_id,)).fetchone(): raise ValueError(f'VRF not found: {vrf_id}')
    if not conn.execute("SELECT 1 FROM vlans WHERE vlan_id = ? AND COALESCE(site_id, '') = ? LIMIT 1", (int(vlan_id), site_id)).fetchone():
        raise ValueError(f"VLAN {vlan_id} does not exist in{' site ' + site_id if site_id else ' the global scope'}")
    if conn.execute('SELECT id FROM vlan_business_bindings WHERE site_id = ? AND vrf_id = ? AND vlan_id = ? AND LOWER(business_system) = LOWER(?) AND id != ?', (site_id, vrf_id, int(vlan_id), biz, exclude_id)).fetchone():
        raise ValueError('The VLAN business binding already exists in this site/VRF scope')
    return site_id, vrf_id, vlan_id, biz, dept, owner, level, status, desc

def create_vlan_business_binding(conn, **fields) -> dict:
    vals, now, bid = _prepare_binding(conn, fields), _utc_now(), _new_id('vlan-biz')
    conn.execute('INSERT INTO vlan_business_bindings (id, site_id, vrf_id, vlan_id, business_system, department, owner, business_level, status, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (bid, *vals, now, now))
    _bump_versions(conn, ("bindings",)); conn.commit()
    return get_vlan_business_binding(conn, bid)

def update_vlan_business_binding(conn, binding_id: str, **fields) -> dict:
    existing = get_vlan_business_binding(conn, binding_id)
    clearable = {'site_id', 'vrf_id', 'description', 'department', 'owner'}
    vals = _prepare_binding(conn, {**existing, **{k: v for k, v in fields.items() if k in clearable or v is not None}}, exclude_id=binding_id)
    conn.execute('UPDATE vlan_business_bindings SET site_id = ?, vrf_id = ?, vlan_id = ?, business_system = ?, department = ?, owner = ?, business_level = ?, status = ?, description = ?, updated_at = ? WHERE id = ?', (*vals, _utc_now(), binding_id))
    _bump_versions(conn, ("bindings",)); conn.commit()
    return get_vlan_business_binding(conn, binding_id)

def delete_vlan_business_binding(conn, binding_id: str) -> None:
    get_vlan_business_binding(conn, binding_id)
    conn.execute('DELETE FROM vlan_business_bindings WHERE id = ?', (binding_id,))
    _bump_versions(conn, ("bindings",)); conn.commit()
