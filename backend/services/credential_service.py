"""
credential_service.py — 凭据中心服务层 (Credential Vault)

Provides CRUD for the `credentials` table that backs the CMDB credential vault.

Security:
  - All secret columns (password, enable_password, private_key, snmp_community,
    SNMPv3 auth/privacy passwords)
    are encrypted with AES-256-GCM via core.crypto before being written.
  - Secret values are NEVER returned in plaintext from list/get endpoints; instead
    boolean "has_*" flags indicate whether a secret is set.
  - Devices reference credentials by `credential_id` foreign key.
"""
import uuid
import logging
import hmac
from datetime import datetime, timezone
from core.crypto import decrypt_credential, encrypt_credential
logger = logging.getLogger(__name__)
# Secret columns that must be encrypted at rest and masked on read.
_SECRET_FIELDS = ('encrypted_password', 'enable_password', 'private_key', 'snmp_community', 'snmp_auth_password', 'snmp_priv_password')
_ACCOUNT_ROLE_LABELS = { 'normal': '普通账号',  'admin': '特权账号',  'snmp': 'SNMP 采集',  'login': '登录账号',  'mixed': '多角色',  'shared': '通用账号',  'unbound': '未关联',}
_EXPLICIT_ACCOUNT_ROLES = {'normal', 'admin', 'shared', 'unbound'}

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    if hasattr(row, 'keys'):
        return {k: row[k] for k in row.keys()}
    return dict(row)

def _to_safe_view(row) -> dict:
    """Strip secret material, exposing only presence flags."""
    d = _row_to_dict(row)
    safe = {
        'id': d.get('id'),
        'credential_name': d.get('credential_name'),
        'credential_type': d.get('credential_type'),
        'username': d.get('username') or '',
        'account_role': d.get('account_role') or 'unbound',
        'created_at': d.get('created_at'),
        'has_password': bool(d.get('encrypted_password')),
        'has_enable_password': bool(d.get('enable_password')),
        'has_private_key': bool(d.get('private_key')),
        'has_snmp_community': bool(d.get('snmp_community')),
        'snmp_security_level': d.get('snmp_security_level') or 'authPriv',
        'snmp_auth_protocol': d.get('snmp_auth_protocol') or 'SHA',
        'snmp_priv_protocol': d.get('snmp_priv_protocol') or 'AES',
        'snmp_context_name': d.get('snmp_context_name') or '',
        'has_snmp_auth_password': bool(d.get('snmp_auth_password')),
        'has_snmp_priv_password': bool(d.get('snmp_priv_password')),
        'snmp_server': d.get('snmp_server') or '',
    }
    return safe

def _normalize_username(value: str | None) -> str:
    return (value or '').strip().lower()

def _infer_device_account_role(credential_id: str, credential_username: str, device: dict) -> str:
    """Infer how the credential username is used by a linked device.

    The credential vault stores the actual login username, not a role. For legacy
    single-account devices or incomplete dual-account data, keep the role generic.
    """
    dev_cred_id = device.get('credential_id')
    dev_admin_cred_id = device.get('admin_credential_id')
    dev_snmp_cred_id = device.get('snmp_credential_id')
    if dev_snmp_cred_id == credential_id:
        return 'snmp'
    if dev_admin_cred_id == credential_id:
        return 'admin'
    if dev_cred_id == credential_id:
        return 'normal'
    username = _normalize_username(credential_username)
    normal_username = _normalize_username(device.get('normal_username'))
    admin_username = _normalize_username(device.get('admin_username'))
    if username and admin_username and username == admin_username:
        return 'admin'
    if username and normal_username and username == normal_username:
        return 'normal'
    return 'login'

def _account_role_from_devices(credential_id: str, credential_username: str, devices: list[dict]) -> str:
    if not devices:
        return 'unbound'
    roles = { _infer_device_account_role(credential_id, credential_username, device)  for device in devices}
    if len(roles) > 1:
        return 'mixed'
    return next(iter(roles))

def _with_account_role(view: dict, devices: list[dict]) -> dict:
    stored_role = str(view.get('account_role') or '').strip().lower()
    role = stored_role if stored_role in _EXPLICIT_ACCOUNT_ROLES else ''
    credential_type = str(view.get('credential_type') or '').strip().lower()
    if credential_type in {'snmpv2', 'snmpv3'}:
        role = 'snmp'
    elif role == 'unbound' and devices:
        role = _account_role_from_devices(view.get('id') or '', view.get('username') or '', devices)
    elif not role:
        role = _account_role_from_devices(view.get('id') or '', view.get('username') or '', devices)
    # Device-local rows created by asset entry historically stored the generic
    # device username (often ``admin``), even when the row was referenced by
    # the normal-account slot.  The binding slot is authoritative for the
    # public view, so expose the username that is actually used by that slot.
    # This changes display metadata only; it never changes the encrypted secret.
    if stored_role == 'unbound' and devices and role in ('normal', 'admin'):
        credential_id = str(view.get('id') or '')
        candidates = []
        for device in devices:
            binding_role = _infer_device_account_role(credential_id, view.get('username') or '', device)
            username_key = 'normal_username' if binding_role == 'normal' else 'admin_username'
            username = str(device.get(username_key) or '').strip()
            if username:
                candidates.append(username)
        if candidates and len(set(candidates)) == 1:
            view['username'] = candidates[0]
    view['account_role'] = role
    view['account_role_label'] = _ACCOUNT_ROLE_LABELS.get(role, role)
    return view

def _public_device_refs(devices: list[dict], credential_id: str | None = None) -> list[dict]:
    return [
        {
            'id': d.get('id'),
            'hostname': d.get('hostname'),
            'ip_address': d.get('ip_address'),
            'binding_role': (
                'snmp' if credential_id and str(d.get('snmp_credential_id') or '') == str(credential_id)
                else 'admin' if credential_id and str(d.get('admin_credential_id') or '') == str(credential_id)
                else 'normal'
            ),
        }
        for d in devices
    ]

def _list_devices_using_rows_for_credentials(conn, credential_ids: list[str]) -> dict[str, list[dict]]:
    """Fetch the minimal device metadata for a credential list in one query."""
    devices_by_credential = {credential_id: [] for credential_id in credential_ids}
    if not devices_by_credential:
        return devices_by_credential
    try:
        rows = conn.execute(
            """SELECT d.id,
                      COALESCE(NULLIF(pa.hostname, ''), d.hostname, '') AS hostname,
                      COALESCE(NULLIF(d.ip_address, ''), pa.management_ip, '') AS ip_address,
                      COALESCE(NULLIF(pa.platform, ''), d.platform, '') AS platform,
                      COALESCE(NULLIF(pa.username, ''), d.username, '') AS username,
                      COALESCE(NULLIF(pa.normal_username, ''), d.normal_username, '') AS normal_username,
                      COALESCE(NULLIF(pa.admin_username, ''), d.admin_username, '') AS admin_username,
                      COALESCE(NULLIF(pa.auth_model, ''), d.auth_model, '') AS auth_model,
                      COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') AS credential_id,
                      COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') AS admin_credential_id,
                      COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') AS snmp_credential_id
               FROM devices d
               LEFT JOIN physical_assets pa ON pa.id = d.asset_id
               WHERE COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') = ANY(?)
                  OR COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') = ANY(?)
                  OR COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') = ANY(?)
               UNION ALL
               SELECT pa.id, pa.hostname, pa.management_ip, pa.platform, pa.username,
                      pa.normal_username, pa.admin_username, pa.auth_model, pa.credential_id,
                      pa.admin_credential_id, pa.snmp_credential_id
               FROM physical_assets pa
               WHERE (pa.credential_id = ANY(?) OR pa.admin_credential_id = ANY(?) OR pa.snmp_credential_id = ANY(?))
                 AND NOT EXISTS (SELECT 1 FROM devices d WHERE d.asset_id = pa.id)
               ORDER BY hostname""",
            (credential_ids, credential_ids, credential_ids, credential_ids, credential_ids, credential_ids),
        ).fetchall()
    except Exception:
        # Keep the existing list helper's failure contract: missing/unavailable
        # device metadata yields empty associations without exposing DB errors.
        return devices_by_credential
    for row in rows:
        device = _row_to_dict(row)
        normal_credential_id = device.get('credential_id')
        admin_credential_id = device.get('admin_credential_id')
        snmp_credential_id = device.get('snmp_credential_id')
        for credential_id in {normal_credential_id, admin_credential_id, snmp_credential_id}:
            if credential_id in devices_by_credential:
                devices_by_credential[credential_id].append(device)
    return devices_by_credential

def list_credentials(conn) -> list[dict]:
    rows = conn.execute( "SELECT * FROM credentials ORDER BY credential_name").fetchall()
    views = [_to_safe_view(row) for row in rows]
    devices_by_credential = _list_devices_using_rows_for_credentials( conn,  [view['id'] for view in views],)
    res = []
    for view in views:
        device_rows = devices_by_credential.get(view['id'], [])
        view["device_count"] = len(device_rows)
        view["devices"] = _public_device_refs(device_rows[:5], view["id"])
        view["devices_truncated"] = len(device_rows) > 5
        view["enable_password_supported"] = bool(device_rows) and all(
            str(device.get('platform') or '').strip().lower().startswith('cisco')
            for device in device_rows
        ) and not str(view.get('credential_type') or '').lower().startswith('snmp')
        _with_account_role(view, device_rows)
        res.append(view)
    return res

def get_credential(conn, cred_id: str) -> dict:
    row = conn.execute("SELECT * FROM credentials WHERE id = ?", (cred_id,)).fetchone()
    if not row:
        raise ValueError(f"Credential not found: {cred_id}")
    view = _to_safe_view(row)
    device_rows = _list_devices_using_rows(conn, cred_id)
    view["device_count"] = len(device_rows)
    view["devices"] = _public_device_refs(device_rows, cred_id)
    view["enable_password_supported"] = bool(device_rows) and all(
        str(device.get('platform') or '').strip().lower().startswith('cisco')
        for device in device_rows
    ) and not str(view.get('credential_type') or '').lower().startswith('snmp')
    return _with_account_role(view, device_rows)

def list_credential_devices_page(conn, cred_id: str, *, q: str = "", page: int = 1, page_size: int = 20) -> dict:
    """Return a server-paginated, searchable page of devices bound to a credential."""
    if not conn.execute("SELECT 1 FROM credentials WHERE id = ?", (cred_id,)).fetchone():
        raise ValueError(f"Credential not found: {cred_id}")
    safe_page = max(1, int(page or 1))
    safe_page_size = min(100, max(1, int(page_size or 20)))
    offset = (safe_page - 1) * safe_page_size
    keyword = str(q or "").strip().lower()
    cte_sql = """WITH bound AS (
        SELECT d.id,
               COALESCE(NULLIF(pa.hostname, ''), d.hostname, '') AS hostname,
               COALESCE(NULLIF(d.ip_address, ''), pa.management_ip, '') AS ip_address,
               COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') AS credential_id,
               COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') AS admin_credential_id,
               COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') AS snmp_credential_id
        FROM devices d
        LEFT JOIN physical_assets pa ON pa.id = d.asset_id
        WHERE COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') = ?
           OR COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') = ?
           OR COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') = ?
        UNION ALL
        SELECT pa.id, pa.hostname, pa.management_ip AS ip_address,
               pa.credential_id, pa.admin_credential_id, pa.snmp_credential_id
        FROM physical_assets pa
        WHERE (pa.credential_id = ? OR pa.admin_credential_id = ? OR pa.snmp_credential_id = ?)
          AND NOT EXISTS (SELECT 1 FROM devices d WHERE d.asset_id = pa.id)
    )"""
    base_params: list = [cred_id] * 6
    where_sql = ""
    filter_params: list = []
    if keyword:
        pattern = f"%{keyword}%"
        where_sql = " WHERE LOWER(COALESCE(hostname, '')) LIKE ? OR LOWER(COALESCE(ip_address, '')) LIKE ?"
        filter_params = [pattern, pattern]
    rows = conn.execute(
        f"{cte_sql} SELECT id, hostname, ip_address, credential_id, admin_credential_id, snmp_credential_id, "
        f"COUNT(*) OVER() AS _total_count FROM bound{where_sql} "
        "ORDER BY LOWER(COALESCE(hostname, '')), LOWER(COALESCE(ip_address, '')), id LIMIT ? OFFSET ?",
        tuple(base_params + filter_params + [safe_page_size, offset]),
    ).fetchall()
    if rows:
        total = int((_row_to_dict(rows[0]).get("_total_count")) or 0)
    elif offset > 0:
        count_row = conn.execute(f"{cte_sql} SELECT COUNT(*) AS total FROM bound{where_sql}", tuple(base_params + filter_params)).fetchone()
        total = int((_row_to_dict(count_row).get("total") if count_row else 0) or 0)
    else:
        total = 0
    items = _public_device_refs([_row_to_dict(r) for r in rows], cred_id)
    return {
        "items": items,
        "total": total,
        "page": safe_page,
        "page_size": safe_page_size,
        "total_pages": max(1, -(-total // safe_page_size)),
    }

def _name_exists(conn, name: str, exclude_id: str | None = None) -> bool:
    if exclude_id:
        row = conn.execute( "SELECT 1 FROM credentials WHERE credential_name = ? AND id != ?",  (name, exclude_id),).fetchone()
    else:
        row = conn.execute( "SELECT 1 FROM credentials WHERE credential_name = ?", (name,)).fetchone()
    return row is not None

def create_credential(conn, *, credential_name: str, credential_type: str = 'ssh_password',
                      username: str = '', account_role: str = 'normal', password: str = '', enable_password: str = '',
                      private_key: str = '', snmp_community: str = '', snmp_server: str = '',
                      snmp_security_level: str = 'authPriv', snmp_auth_protocol: str = 'SHA',
                      snmp_auth_password: str = '', snmp_priv_protocol: str = 'AES',
                      snmp_priv_password: str = '', snmp_context_name: str = '') -> dict:
    if _name_exists(conn, credential_name):
        raise ValueError(f"Credential name already exists: {credential_name}")
    if credential_type == 'snmpv2' and not str(snmp_community or '').strip():
        raise ValueError('SNMPv2 credentials require an SNMP Community')
    if credential_type == 'snmpv3':
        level = str(snmp_security_level or '').strip().lower()
        if level not in {'noauthnopriv', 'authnopriv', 'authpriv'}:
            raise ValueError('SNMPv3 credentials require a valid security level')
        if level != 'noauthnopriv' and not str(snmp_auth_password or '').strip():
            raise ValueError('SNMPv3 auth password is required')
        if level == 'authpriv' and not str(snmp_priv_password or '').strip():
            raise ValueError('SNMPv3 privacy password is required')
    cred_id = f"cred-{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    conn.execute(
        """INSERT INTO credentials
           (id, credential_name, credential_type, username, account_role, encrypted_password,
            enable_password, private_key, snmp_community, snmp_server,
            snmp_security_level, snmp_auth_protocol, snmp_auth_password,
            snmp_priv_protocol, snmp_priv_password, snmp_context_name, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            cred_id, credential_name, credential_type, username, account_role,
            encrypt_credential(password) or '',
            encrypt_credential(enable_password) or '',
            encrypt_credential(private_key) or '',
            encrypt_credential(snmp_community) or '',
            str(snmp_server or '').strip(),
            str(snmp_security_level or 'authPriv').strip(),
            str(snmp_auth_protocol or 'SHA').strip(),
            encrypt_credential(snmp_auth_password) or '',
            str(snmp_priv_protocol or 'AES').strip(),
            encrypt_credential(snmp_priv_password) or '',
            str(snmp_context_name or '').strip(),
            now,
        ),
    )
    conn.commit()
    logger.info(f"[CredentialService] Created credential '{credential_name}'")
    return get_credential(conn, cred_id)

def update_credential(conn, cred_id: str, **fields) -> dict:
    existing = conn.execute("SELECT * FROM credentials WHERE id = ?", (cred_id,)).fetchone()
    if not existing:
        raise ValueError(f"Credential not found: {cred_id}")
    if 'credential_name' in fields and fields['credential_name'] is not None:
        if _name_exists(conn, fields['credential_name'], exclude_id=cred_id):
            raise ValueError(f"Credential name already exists: {fields['credential_name']}")
    if fields.get('credential_type') == 'snmpv2':
        community = fields.get('snmp_community')
        if community is None:
            community = decrypt_credential(_row_to_dict(existing).get('snmp_community')) or ''
        if not str(community or '').strip():
            raise ValueError('SNMPv2 credentials require an SNMP Community')
    if fields.get('credential_type') == 'snmpv3':
        existing_dict = _row_to_dict(existing)
        level = str(fields.get('snmp_security_level') or existing_dict.get('snmp_security_level') or 'authPriv').strip().lower()
        auth_password = fields.get('snmp_auth_password')
        if auth_password is None:
            auth_password = decrypt_credential(existing_dict.get('snmp_auth_password') or '') or ''
        priv_password = fields.get('snmp_priv_password')
        if priv_password is None:
            priv_password = decrypt_credential(existing_dict.get('snmp_priv_password') or '') or ''
        if level not in {'noauthnopriv', 'authnopriv', 'authpriv'}:
            raise ValueError('SNMPv3 credentials require a valid security level')
        if level != 'noauthnopriv' and not str(auth_password or '').strip():
            raise ValueError('SNMPv3 auth password is required')
        if level == 'authpriv' and not str(priv_password or '').strip():
            raise ValueError('SNMPv3 privacy password is required')
    updates: list[str] = []
    params: list = []
    # Plain (non-secret) columns
    for key in ('credential_name', 'credential_type', 'username', 'account_role', 'snmp_server', 'snmp_security_level', 'snmp_auth_protocol', 'snmp_priv_protocol', 'snmp_context_name'):
        if key in fields and fields[key] is not None:
            updates.append(f"{key} = ?")
            params.append(fields[key])
    # Secret columns: only overwrite when a non-None value is supplied; encrypt it.
    # An empty string explicitly clears the secret; None leaves it untouched.
    secret_map = {
        'password': 'encrypted_password',
        'enable_password': 'enable_password',
        'private_key': 'private_key',
        'snmp_community': 'snmp_community',
        'snmp_auth_password': 'snmp_auth_password',
        'snmp_priv_password': 'snmp_priv_password',
    }
    for in_key, col in secret_map.items():
        if in_key in fields and fields[in_key] is not None:
            updates.append(f"{col} = ?")
            params.append(encrypt_credential(fields[in_key]) or '')
    if not updates:
        return get_credential(conn, cred_id)
    params.append(cred_id)
    conn.execute(f"UPDATE credentials SET {', '.join(updates)} WHERE id = ?", params)
    conn.commit()
    logger.info(f"[CredentialService] Updated credential {cred_id}")
    return get_credential(conn, cred_id)

def validate_secret_change_confirmation(
    conn,
    cred_id: str,
    *,
    old_password: str | None = None,
    old_enable_password: str | None = None,
    new_password: str | None = None,
    new_enable_password: str | None = None,
) -> dict:
    """Validate the old secret before a password change is accepted.

    The comparison happens server-side against the encrypted vault value.  The
    returned record is only the raw database row for internal callers; secret
    values must never be returned from an API response or written to logs.
    """
    row = conn.execute("SELECT * FROM credentials WHERE id = ?", (cred_id,)).fetchone()
    if not row:
        raise ValueError(f"Credential not found: {cred_id}")
    checks = ( (new_password, old_password, 'encrypted_password', 'old_password'),  (new_enable_password, old_enable_password, 'enable_password', 'old_enable_password'),)
    for new_value, old_value, column, field_name in checks:
        if new_value is None:
            continue
        if old_value is None:
            raise ValueError(f"{field_name} is required when changing the credential secret")
        stored_value = decrypt_credential(row[column] or '')
        if not stored_value or not hmac.compare_digest(stored_value, old_value):
            raise ValueError(f"{field_name} is incorrect")
    return dict(row)

def count_devices_using(conn, cred_id: str) -> int:
    try:
        row = conn.execute(
            """SELECT COUNT(*) AS cnt
               FROM (
                   SELECT d.id
                   FROM devices d
                   LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                   WHERE COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') = ?
                      OR COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') = ?
                      OR COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') = ?
                   UNION ALL
                   SELECT pa.id
                   FROM physical_assets pa
                   WHERE (pa.credential_id = ? OR pa.admin_credential_id = ? OR pa.snmp_credential_id = ?)
                     AND NOT EXISTS (SELECT 1 FROM devices d WHERE d.asset_id = pa.id)
               ) AS credential_refs""",
            (cred_id, cred_id, cred_id, cred_id, cred_id, cred_id),
        ).fetchone()
    except Exception:
        return 0
    if row is None:
        return 0
    if hasattr(row, 'keys') and 'cnt' in row.keys():
        return int(row['cnt'] or 0)
    return int(row[0] or 0)

def delete_credential(conn, cred_id: str) -> None:
    existing = conn.execute("SELECT id FROM credentials WHERE id = ?", (cred_id,)).fetchone()
    if not existing:
        raise ValueError(f"Credential not found: {cred_id}")
    in_use = count_devices_using(conn, cred_id)
    if in_use > 0:
        raise ValueError( f"Cannot delete credential: it is still referenced by {in_use} device(s). "  "Reassign or clear those devices first.")
    conn.execute("DELETE FROM credentials WHERE id = ?", (cred_id,))
    conn.commit()
    logger.info(f"[CredentialService] Deleted credential {cred_id}")

def _list_devices_using_rows(conn, cred_id: str) -> list[dict]:
    """Return device info needed for safe credential metadata inference."""
    try:
        rows = conn.execute(
            """SELECT d.id,
                      COALESCE(NULLIF(pa.hostname, ''), d.hostname, '') AS hostname,
                      COALESCE(NULLIF(d.ip_address, ''), pa.management_ip, '') AS ip_address,
                      COALESCE(NULLIF(pa.platform, ''), d.platform, '') AS platform,
                      COALESCE(NULLIF(pa.username, ''), d.username, '') AS username,
                      COALESCE(NULLIF(pa.normal_username, ''), d.normal_username, '') AS normal_username,
                      COALESCE(NULLIF(pa.admin_username, ''), d.admin_username, '') AS admin_username,
                      COALESCE(NULLIF(pa.auth_model, ''), d.auth_model, '') AS auth_model,
                      COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') AS credential_id,
                      COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') AS admin_credential_id,
                      COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') AS snmp_credential_id
               FROM devices d
               LEFT JOIN physical_assets pa ON pa.id = d.asset_id
               WHERE COALESCE(NULLIF(pa.credential_id, ''), NULLIF(d.credential_id, ''), '') = ?
                  OR COALESCE(NULLIF(pa.admin_credential_id, ''), NULLIF(d.admin_credential_id, ''), '') = ?
                  OR COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') = ?
               UNION ALL
               SELECT pa.id, pa.hostname, pa.management_ip, pa.platform, pa.username,
                      pa.normal_username, pa.admin_username, pa.auth_model, pa.credential_id,
                      pa.admin_credential_id, pa.snmp_credential_id
               FROM physical_assets pa
               WHERE (pa.credential_id = ? OR pa.admin_credential_id = ? OR pa.snmp_credential_id = ?)
                 AND NOT EXISTS (SELECT 1 FROM devices d WHERE d.asset_id = pa.id)
               ORDER BY hostname""",
            (cred_id, cred_id, cred_id, cred_id, cred_id, cred_id),
        ).fetchall()
    except Exception:
        return []
    return [_row_to_dict(r) for r in rows]

def list_devices_using(conn, cred_id: str) -> list[dict]:
    """Return minimal device info for devices bound to this credential."""
    return _public_device_refs(_list_devices_using_rows(conn, cred_id), cred_id)
