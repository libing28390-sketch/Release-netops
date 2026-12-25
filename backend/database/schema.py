"""PostgreSQL 18 consolidated baseline schema bootstrap & idempotent synchronizer."""
from __future__ import annotations
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
import bcrypt
import psycopg2.extras
from .core import ( _JSON_ARRAY_FN,  _SERIAL_PK,  _USE_PG,  PROJECT_ROOT,  _beijing_now_iso,  _utc_now_iso,  get_db_connection,  logger,)
from .postgres_extensions import ensure_required_extensions
from .seed import ( _build_network_inspection_items,  compliance_expected_values,  get_default_items,  std_scripts,)
_db_initialized = False
SUPPORTED_POSTGRES_MAJOR_VERSION = 18
_DB_DIR = Path(__file__).resolve().parent
_BASELINE_SQL_PATH = _DB_DIR / "baseline_schema.sql"
_BASELINE_SEEDS_PATH = _DB_DIR / "baseline_seeds.json"
_PYTHON_SCRIPT_IDS = frozenset({"oneclick_network_inspect"})
_CLI_SCRIPT_IDS = frozenset({
    "insp_cisco_ios_full",
    "insp_cisco_nxos_full",
    "insp_huawei_vrp_full",
    "insp_huawei_vrpv8_full",
    "insp_h3c_comware_full",
    "insp_juniper_junos_full",
    "insp_arista_eos_full",
    "insp_ruijie_rgos_full",
    "insp_h3c_firewall_cli",
    "insp_h3c_wireless_ac_cli",
    "insp_huawei_firewall_cli",
    "insp_huawei_wireless_ac_cli",
})

def _raw_cursor(cursor):
    """Return the underlying psycopg2 cursor when wrapped by _PgCursor."""
    return getattr(cursor, "_cur", cursor)

def _require_supported_postgres_version(cursor) -> None:
    """Fail before schema writes when the connected server is off baseline."""
    cursor.execute("SHOW server_version_num")
    row = cursor.fetchone()
    try:
        version_num = int(row[0])
    except (TypeError, ValueError, IndexError) as exc:
        raise RuntimeError("Unable to determine the PostgreSQL server version.") from exc
    major_version = version_num // 10000
    if major_version != SUPPORTED_POSTGRES_MAJOR_VERSION:
        raise RuntimeError(
            "Nexora requires PostgreSQL 18. "
            f"The connected server is PostgreSQL {major_version}; upgrade the database cluster "
            "with pg_upgrade or pg_dump/pg_restore before starting this application."
        )

def _refresh_standard_script_digests(conn) -> int:
    """Keep digests aligned after the baseline upserts standard script content."""
    refreshed = 0
    for script in std_scripts:
        script_id = str(script[0])
        row = conn.execute(
            "SELECT content, content_sha256 FROM scripts "
            "WHERE id = ? AND LOWER(COALESCE(submitter_name, author, '')) = 'system' "
            "AND LOWER(COALESCE(status, '')) = 'released'",
            (script_id,),
        ).fetchone()
        if not row:
            continue
        content = str(row[0] or "")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if str(row[1] or "") == digest:
            continue
        conn.execute( "UPDATE scripts SET content_sha256 = ? WHERE id = ?",  (digest, script_id),)
        refreshed += 1
    return refreshed

def _ensure_initial_administrator(cursor, now: str) -> None:
    """Ensure the default administrator exists without overwriting valid passwords."""
    admin = cursor.execute(
        "SELECT id, password, tenant_id, role_id, role, role_profile FROM users WHERE username = %s",
        ("admin",),
    ).fetchone()
    if admin is None:
        hashed = bcrypt.hashpw(b"admin", bcrypt.gensalt()).decode()
        cursor.execute(
            "INSERT INTO users (id, username, password, role, role_profile, status, created_at, "
            "tenant_id, role_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (username) DO NOTHING",
            (str(uuid.uuid4()), "admin", hashed, "Administrator", "System Administrator", "active", now, "tenant-default", "role-admin"),
        )
        logger.info("[Database] Default administrator created")
        return
    try:
        admin_id, stored_password = admin["id"], admin["password"]
        tenant_id, role_id = admin["tenant_id"], admin["role_id"]
        role, role_profile = admin["role"], admin["role_profile"]
    except (TypeError, IndexError):
        admin_id, stored_password, tenant_id, role_id, role, role_profile = (
            admin[0], admin[1], admin[2], admin[3], admin[4], admin[5],
        )
    promote_system_admin = str(role or "").strip() == "Administrator" and not str(role_profile or "").strip()
    if not str(tenant_id or "").strip() or not str(role_id or "").strip() or promote_system_admin:
        cursor.execute(
            """
            UPDATE users
               SET tenant_id = CASE
                       WHEN tenant_id IS NULL OR BTRIM(tenant_id) = '' THEN %s
                       ELSE tenant_id
                   END,
                   role_id = CASE
                       WHEN role_id IS NULL OR BTRIM(role_id) = '' THEN %s
                       ELSE role_id
                   END,
                   role_profile = CASE
                       WHEN role = 'Administrator' AND (role_profile IS NULL OR BTRIM(role_profile) = '') THEN %s
                       ELSE role_profile
                   END
             WHERE id = %s
            """,
            ("tenant-default", "role-admin", "System Administrator", admin_id),
        )
    is_bcrypt_hash = ( isinstance(stored_password, str)  and re.fullmatch(r"\$2[ab]\$\d{2}\$[./A-Za-z0-9]{53}", stored_password) is not None)
    has_bcrypt_prefix = isinstance(stored_password, str) and stored_password.startswith( ("$2a$", "$2b$"))
    if stored_password and (not has_bcrypt_prefix or is_bcrypt_hash):
        return
    hashed = bcrypt.hashpw(b"admin", bcrypt.gensalt()).decode()
    cursor.execute( "UPDATE users SET password = %s WHERE id = %s",  (hashed, admin_id),)
    logger.warning("[Database] Repaired the default administrator password")

def _table_columns(cursor, table_name: str) -> set[str]:
    """Return PostgreSQL column names for *table_name* in the active schema."""
    where = "table_schema = current_schema() AND " if _USE_PG else ""
    cursor.execute( f"SELECT column_name FROM information_schema.columns WHERE {where}table_name = %s",  (table_name,),)
    return {row[0] for row in cursor.fetchall()}

def _table_columns_deprecated(cursor, table_name: str) -> set[str]:
    """DEPRECATED — kept for backward compat, use _table_columns instead."""
    return _table_columns(cursor, table_name)

def _split_top_level_csv(body: str) -> list[str]:
    """Split a CREATE TABLE body on top-level commas, respecting quotes and parens."""
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if in_single:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and body[i + 1] == "'":
                    buf.append(body[i + 1])
                    i += 2
                    continue
                in_single = False
        elif in_double:
            buf.append(ch)
            if ch == '"':
                if i + 1 < n and body[i + 1] == '"':
                    buf.append(body[i + 1])
                    i += 2
                    continue
                in_double = False
        else:
            if ch == "'":
                in_single = True
                buf.append(ch)
            elif ch == '"':
                in_double = True
                buf.append(ch)
            elif ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif ch == "," and depth == 0:
                piece = "".join(buf).strip()
                if piece:
                    items.append(piece)
                buf.clear()
            else:
                buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items

@lru_cache(maxsize=1)
def _load_baseline_sql_sections() -> tuple[str, dict[str, str]]:
    """Load baseline_schema.sql and split into top-level sections once per process."""
    full_sql = _BASELINE_SQL_PATH.read_text(encoding="utf-8")
    sections: dict[str, list[str]] = {}
    current_sec = "header"
    for line in full_sql.splitlines():
        if line.startswith("-- === ") and line.endswith(" ==="):
            current_sec = line[7:-4].strip()
            sections.setdefault(current_sec, [])
        else:
            sections.setdefault(current_sec, []).append(line)
    return full_sql, {k: "\n".join(v).strip() for k, v in sections.items()}

@lru_cache(maxsize=1)
def _load_baseline_sql_bundle() -> tuple[ str,  dict[str, str],  dict[str, list[tuple[str, str]]],  dict[str, str],]:
    """Load and parse baseline_schema.sql column & index contracts lazily."""
    full_sql, section_texts = _load_baseline_sql_sections()
    # Parse table column definitions from the TABLES section
    table_columns: dict[str, list[tuple[str, str]]] = {}
    tables_sql = section_texts.get("2. TABLES", "")
    for match in re.finditer( r'CREATE TABLE IF NOT EXISTS (?:"([^"]+)"|([a-zA-Z_][a-zA-Z0-9_]*))\s*\((.*?)\);',  tables_sql,  flags=re.DOTALL,):
        table_name = match.group(1) or match.group(2)
        body = match.group(3)
        cols: list[tuple[str, str]] = []
        for item in _split_top_level_csv(body):
            upper = item.lstrip().upper()
            if upper.startswith(("CONSTRAINT ", "PRIMARY KEY", "UNIQUE ", "CHECK ", "FOREIGN KEY")):
                continue
            col_match = re.match(r'^(?:"([^"]+)"|([a-zA-Z_][a-zA-Z0-9_]*))\s+(.+)$', item, re.DOTALL)
            if not col_match:
                continue
            col_name = col_match.group(1) or col_match.group(2)
            cols.append((col_name, item))
        table_columns[table_name] = cols
    # Parse standalone & high-impact index definitions
    index_ddls: dict[str, str] = {}
    for sec_key in ("3. INDEXES (BASELINE)", "7. HIGH-IMPACT HOT-QUERY INDEXES"):
        for line in section_texts.get(sec_key, "").splitlines():
            stmt = line.strip()
            if not stmt or stmt.startswith("--"):
                continue
            idx_match = re.match( r'^CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+(?:"([^"]+)"|([a-zA-Z_][a-zA-Z0-9_]*))\s+ON\b',  stmt,  re.IGNORECASE,)
            if idx_match:
                idx_name = idx_match.group(1) or idx_match.group(2)
                index_ddls[idx_name] = stmt
    return full_sql, section_texts, table_columns, index_ddls

@lru_cache(maxsize=1)
def _load_baseline_table_names() -> frozenset[str]:
    """Return the exact set of baseline table names defined in baseline_schema.sql."""
    _, sections = _load_baseline_sql_sections()
    tables_sql = sections.get("2. TABLES", "")
    return frozenset( m.group(1) or m.group(2)  for m in re.finditer(  r'CREATE TABLE IF NOT EXISTS (?:"([^"]+)"|([a-zA-Z_][a-zA-Z0-9_]*))\s*\(',  tables_sql, ))

def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

def ensure_schema_columns(cursor) -> int:
    """Idempotently add any missing baseline columns in a single catalog pass."""
    _, _, expected_tables, _ = _load_baseline_sql_bundle()
    raw = _raw_cursor(cursor)
    raw.execute( "SELECT table_name, column_name "  "FROM information_schema.columns "  "WHERE table_schema = current_schema()")
    existing: dict[str, set[str]] = {}
    for tname, cname in raw.fetchall():
        existing.setdefault(str(tname), set()).add(str(cname))
    added = 0
    for table_name, cols in expected_tables.items():
        present = existing.get(table_name)
        if present is None:
            continue
        for col_name, col_ddl in cols:
            if col_name in present:
                continue
            stmt = f"ALTER TABLE {_quote_ident(table_name)} ADD COLUMN IF NOT EXISTS {col_ddl}"
            # On populated existing tables, adding a NOT NULL column without a
            # DEFAULT fails in PostgreSQL; fall back to nullable expand so
            # existing prod databases upgrade cleanly.
            upper_ddl = col_ddl.upper()
            if " NOT NULL" in upper_ddl and " DEFAULT " not in upper_ddl and "SERIAL" not in upper_ddl:
                raw.execute(f"SELECT 1 FROM {_quote_ident(table_name)} LIMIT 1")
                if raw.fetchone() is not None:
                    relaxed = re.sub(r"\s+NOT\s+NULL\b", "", col_ddl, flags=re.IGNORECASE)
                    stmt = f"ALTER TABLE {_quote_ident(table_name)} ADD COLUMN IF NOT EXISTS {relaxed}"
            raw.execute(stmt)
            added += 1
    return added

def ensure_schema_indexes(cursor) -> int:
    """Idempotently create any missing baseline or hot-query indexes in one catalog pass."""
    _, _, _, expected_indexes = _load_baseline_sql_bundle()
    raw = _raw_cursor(cursor)
    raw.execute( "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")
    existing = {str(row[0]) for row in raw.fetchall()}
    missing_stmts = [ stmt for idx_name, stmt in expected_indexes.items() if idx_name not in existing]
    if not missing_stmts:
        return 0
    raw.execute("\n".join(missing_stmts))
    return len(missing_stmts)

def _textfsm_search_roots() -> tuple[Path, ...]:
    from core.textfsm import _get_builtin_templates_dir, _get_packaged_templates_dir
    roots: list[Path] = []
    for root in (_get_packaged_templates_dir(), _get_builtin_templates_dir()):
        if root:
            p = Path(root)
            if p.exists() and p not in roots:
                roots.append(p)
    return tuple(roots)

def _read_disk_textfsm(filename: str, roots: tuple[Path, ...], cache: dict[str, str]) -> str:
    """Read only referenced TextFSM files into a transient per-seed dict (0 steady-state RAM)."""
    cached = cache.get(filename)
    if cached is not None:
        return cached
    for root in roots:
        candidate = root / filename
        if candidate.is_file():
            content = candidate.read_text(encoding="utf-8", errors="replace")
            cache[filename] = content
            return content
    raise FileNotFoundError(f"Referenced baseline TextFSM template not found: {filename}")

def _adapt_seed_value( value: Any,  blobs: dict[str, str],  resolve_refs: bool,  roots: tuple[Path, ...],  disk_cache: dict[str, str],) -> Any:
    if isinstance(value, str):
        if resolve_refs:
            if value.startswith("@blob:"):
                return blobs[value[6:]]
            if value.startswith("@disk:"):
                return _read_disk_textfsm(value[6:], roots, disk_cache)
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value

def _seed_catalog_tables(cursor, *, force: bool = False) -> None:
    """Bulk-insert baseline catalog seeds via execute_values (idempotent, 0 retained RAM)."""
    raw = _raw_cursor(cursor)
    if not force:
        # Fast existence check: if core catalog tables already hold rows, skip
        # loading baseline_seeds.json or sending ~3,200 static seed rows.
        raw.execute(
            "SELECT "
            "(SELECT EXISTS (SELECT 1 FROM platform_profiles LIMIT 1)), "
            "(SELECT EXISTS (SELECT 1 FROM parser_templates LIMIT 1)), "
            "(SELECT EXISTS (SELECT 1 FROM monitoring_metric_definitions LIMIT 1))"
        )
        row = raw.fetchone()
        if row and all(row):
            return
    payload = json.loads(_BASELINE_SEEDS_PATH.read_text(encoding="utf-8"))
    order: list[str] = payload["order"]
    blobs: dict[str, str] = payload["blobs"]
    tables_data: dict[str, dict[str, Any]] = payload["tables"]
    roots = _textfsm_search_roots()
    disk_cache: dict[str, str] = {}
    deferred_profile_releases: list[tuple[str, str]] = []
    for table_name in order:
        spec = tables_data[table_name]
        rows = spec["rows"]
        if not rows:
            continue
        cols: list[str] = spec["columns"]
        needs_blob_resolve = table_name == "parser_template_versions"
        cur_rel_idx = ( cols.index("current_release_id")  if table_name == "platform_profiles" and "current_release_id" in cols  else -1)
        id_idx = cols.index("id") if cur_rel_idx >= 0 else -1
        adapted_rows = []
        for row in rows:
            vals = [ _adapt_seed_value(v, blobs, needs_blob_resolve, roots, disk_cache)  for v in row]
            if cur_rel_idx >= 0 and vals[cur_rel_idx] is not None:
                deferred_profile_releases.append((vals[id_idx], vals[cur_rel_idx]))
                vals[cur_rel_idx] = None
            adapted_rows.append(tuple(vals))
        col_sql = ", ".join(_quote_ident(c) for c in cols)
        sql = f"INSERT INTO {_quote_ident(table_name)} ({col_sql}) VALUES %s ON CONFLICT DO NOTHING"
        psycopg2.extras.execute_values(raw, sql, adapted_rows, page_size=500)
        if table_name == "platform_releases" and deferred_profile_releases:
            psycopg2.extras.execute_values(
                raw,
                "UPDATE platform_profiles AS p SET current_release_id = v.rel_id "
                "FROM (VALUES %s) AS v(id, rel_id) "
                "WHERE p.id = v.id AND p.current_release_id IS NULL",
                deferred_profile_releases,
                page_size=200,
            )

def _seed_scripts_and_inspection_items(cursor, now: str) -> None:
    """Upsert built-in standard scripts and inspection items in bulk."""
    raw = _raw_cursor(cursor)
    script_rows = []
    for sid, name, content, desc, platform, category in std_scripts:
        if sid in _PYTHON_SCRIPT_IDS:
            stype = "python"
        elif sid in _CLI_SCRIPT_IDS:
            stype = "cli"
        else:
            stype = "shell"
        digest = hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()
        script_rows.append((  sid,  name,  content,  desc,  platform,  category,  stype,  "released",  "system",  "system",  "system",  now,  now,  digest, ))
    psycopg2.extras.execute_values(
        raw,
        """
        INSERT INTO scripts (
            id, name, content, description, platform, category,
            script_type, status, author, submitter_name, approver_username,
            created_at, updated_at, content_sha256
        ) VALUES %s
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            content = EXCLUDED.content,
            description = EXCLUDED.description,
            platform = EXCLUDED.platform,
            category = EXCLUDED.category,
            script_type = EXCLUDED.script_type,
            status = EXCLUDED.status,
            author = EXCLUDED.author,
            submitter_name = EXCLUDED.submitter_name,
            approver_username = EXCLUDED.approver_username,
            created_at = COALESCE(NULLIF(scripts.created_at, ''), EXCLUDED.created_at),
            updated_at = EXCLUDED.updated_at,
            content_sha256 = EXCLUDED.content_sha256
        """,
        script_rows,
        page_size=200,
    )
    default_items = get_default_items(now)
    psycopg2.extras.execute_values(
        raw,
        """
        INSERT INTO inspection_items (
            id, name, name_zh, category, check_key, description, method, command,
            script_id, warning_threshold, critical_threshold, vendor, oid,
            created_at, updated_at, unit, parse_type, expected_value,
            threshold_direction, enabled
        ) VALUES %s
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            name_zh = EXCLUDED.name_zh,
            category = EXCLUDED.category,
            check_key = EXCLUDED.check_key,
            description = EXCLUDED.description,
            method = EXCLUDED.method,
            command = EXCLUDED.command,
            script_id = EXCLUDED.script_id,
            warning_threshold = EXCLUDED.warning_threshold,
            critical_threshold = EXCLUDED.critical_threshold,
            vendor = EXCLUDED.vendor,
            oid = EXCLUDED.oid,
            updated_at = EXCLUDED.updated_at,
            unit = EXCLUDED.unit,
            parse_type = EXCLUDED.parse_type,
            expected_value = EXCLUDED.expected_value,
            threshold_direction = EXCLUDED.threshold_direction,
            enabled = EXCLUDED.enabled
        """,
        default_items,
        page_size=200,
    )
    network_items_v2 = _build_network_inspection_items(now)
    psycopg2.extras.execute_values(
        raw,
        """
        INSERT INTO inspection_items (
            id, name, name_zh, category, check_key, description, method, command,
            script_id, warning_threshold, critical_threshold, vendor, oid,
            created_at, updated_at, parse_type, textfsm_template, parse_field,
            parse_filter, fallback_regex, enabled, expected_value, unit,
            threshold_direction
        ) VALUES %s
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            name_zh = EXCLUDED.name_zh,
            category = EXCLUDED.category,
            check_key = EXCLUDED.check_key,
            description = EXCLUDED.description,
            method = EXCLUDED.method,
            command = EXCLUDED.command,
            script_id = EXCLUDED.script_id,
            warning_threshold = EXCLUDED.warning_threshold,
            critical_threshold = EXCLUDED.critical_threshold,
            vendor = EXCLUDED.vendor,
            oid = EXCLUDED.oid,
            updated_at = EXCLUDED.updated_at,
            parse_type = EXCLUDED.parse_type,
            textfsm_template = EXCLUDED.textfsm_template,
            parse_field = EXCLUDED.parse_field,
            parse_filter = EXCLUDED.parse_filter,
            fallback_regex = EXCLUDED.fallback_regex,
            enabled = EXCLUDED.enabled,
            expected_value = EXCLUDED.expected_value,
            unit = EXCLUDED.unit,
            threshold_direction = EXCLUDED.threshold_direction
        """,
        network_items_v2,
        page_size=200,
    )
    if compliance_expected_values:
        psycopg2.extras.execute_values(
            raw,
            """
            UPDATE inspection_items AS i
               SET expected_value = v.expected
              FROM (VALUES %s) AS v(id, expected)
             WHERE i.id = v.id
               AND (i.expected_value IS NULL OR i.expected_value = '')
            """,
            list(compliance_expected_values.items()),
            page_size=200,
        )
    # Keep generic BGP placeholder disabled (parity with squashed m0291).
    raw.execute(
        "UPDATE inspection_items SET "
        "name = 'BGP Neighbor Count (disabled)', "
        "name_zh = 'BGP 邻居数（默认停用）', "
        "description = '通用 BGP 邻居计数占位，默认停用；平台专用 BGP 指标负责默认巡检，需确认适用平台与邻居数据源后再启用', "
        "method = 'SNMP', script_id = '', parse_type = 'count', "
        "warning_threshold = 1, critical_threshold = NULL, expected_value = '', "
        "unit = '个邻居', threshold_direction = 'above', enabled = 0 "
        "WHERE id = 'net_bgp'"
    )

def _ensure_wan_sample_partitions(raw) -> None:
    """Create monthly partitions for wan_link_samples_1m_partitioned idempotently."""
    now_utc = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    stmts: list[str] = []
    for offset in range(-1, 4):
        month_index = now_utc.year * 12 + now_utc.month - 1 + offset
        year, month0 = divmod(month_index, 12)
        month = month0 + 1
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        next_month = datetime( year + (month == 12),  1 if month == 12 else month + 1,  1,  tzinfo=timezone.utc,)
        name = f"wan_link_samples_1m_{year}{month:02d}"
        stmts.append(
            f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF wan_link_samples_1m_partitioned "
            f"FOR VALUES FROM ('{start.isoformat()}') TO ('{next_month.isoformat()}');"
        )
    raw.execute("\n".join(stmts))

def _init_db_logic(conn, *, allow_legacy_import: bool = True):  # noqa: ARG001
    """Create or synchronize the consolidated baseline schema and seeds."""
    cursor = conn.cursor()
    raw = _raw_cursor(cursor)
    # Ensure required PostgreSQL extensions (vector, pg_trgm) before DDL.
    ensure_required_extensions(cursor)
    # Detect whether this schema is brand new, missing any baseline table, or up-to-date.
    raw.execute( "SELECT c.relname FROM pg_class c "  "JOIN pg_namespace n ON n.oid = c.relnamespace "  "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')")
    existing_tables = {str(row[0]) for row in raw.fetchall()}
    existing_app_tables = existing_tables - {"schema_migrations"}
    full_sql, sections = _load_baseline_sql_sections()
    is_fresh = not existing_app_tables
    needs_full_ddl = (not is_fresh) and bool(_load_baseline_table_names() - existing_app_tables)
    if is_fresh:
        # Execute each DDL section sequentially inside the active transaction so
        # PostgreSQL frees per-section parse-tree arenas while keeping a single
        # atomic commit (no per-statement WAL fsyncs).
        for sec_key in ( "2. TABLES",  "3. INDEXES (BASELINE)",  "4. FOREIGN KEY CONSTRAINTS",  "5. FUNCTIONS",  "6. TRIGGERS",  "7. HIGH-IMPACT HOT-QUERY INDEXES",):
            sql_chunk = sections.get(sec_key)
            if sql_chunk:
                raw.execute(sql_chunk)
    elif needs_full_ddl:
        # Partially initialized or older database: create missing tables,
        # backfill missing columns, ensure indexes, FKs, functions, and triggers.
        for sec_key in ("2. TABLES",):
            sql_chunk = sections.get(sec_key)
            if sql_chunk:
                raw.execute(sql_chunk)
        ensure_schema_columns(cursor)
        ensure_schema_indexes(cursor)
        for sec_key in ("4. FOREIGN KEY CONSTRAINTS", "5. FUNCTIONS", "6. TRIGGERS"):
            sql_chunk = sections.get(sec_key)
            if sql_chunk:
                raw.execute(sql_chunk)
    else:
        # Up-to-date table set: run fast 2-query column & index calibrators.
        ensure_schema_columns(cursor)
        ensure_schema_indexes(cursor)
    _ensure_wan_sample_partitions(raw)
    now = _beijing_now_iso()
    _seed_catalog_tables(cursor, force=is_fresh)
    _seed_scripts_and_inspection_items(cursor, now)
    _ensure_initial_administrator(cursor, now)

def init_db():
    global _db_initialized
    if _db_initialized:
        return
    conn = get_db_connection()
    try:
        # Run DDL + seeding inside a single transaction (instead of autocommit
        # per statement) so PostgreSQL avoids ~1,400 individual WAL fsyncs and
        # rolls back cleanly on any failure.
        if _USE_PG and hasattr(conn, "autocommit"):
            try:
                conn.autocommit = False
            except Exception as autocommit_error:
                if "transaction" not in str(autocommit_error).lower():
                    raise
                logger.debug("Keeping the existing PostgreSQL transaction for database bootstrap")
        if _USE_PG:
            with conn.cursor() as cursor:
                _require_supported_postgres_version(cursor)
        os.makedirs(os.path.join(PROJECT_ROOT, "data", "pam_recordings"), exist_ok=True)
        os.makedirs(os.path.join(PROJECT_ROOT, "data", "change_order_attachments"), exist_ok=True)
        _init_db_logic(conn, allow_legacy_import=False)
        conn.commit()
        # Apply versioned, tracked schema migrations on top of the baseline.
        try:
            from .migrations import build_migration_plan, run_migrations
            applied = run_migrations(conn, _USE_PG, strict_history=True)
            if applied:
                logger.info("Applied %d pending schema migration(s).", applied)
            migration_plan = build_migration_plan(conn, _USE_PG)
            if not migration_plan.safe_for(strict_history=True):
                raise RuntimeError( "Database migration history is unsafe: "  f"unknown={migration_plan.unknown_applied_versions}, "  f"name_drift={migration_plan.name_drift}")
            if migration_plan.pending_versions:
                raise RuntimeError( "Database migrations are incomplete; pending versions: "  f"{migration_plan.pending_versions}")
            refreshed_script_digests = _refresh_standard_script_digests(conn)
            if refreshed_script_digests:
                conn.commit()
                logger.info( "Refreshed %d standard script content digest(s).",  refreshed_script_digests,)
        except Exception as mig_exc:
            logger.error("Schema migration runner error: %s", mig_exc, exc_info=True)
            raise
        _db_initialized = True
        # Release bootstrap SQL caches so steady-state process RSS keeps 0 bytes
        # of DDL/seed buffers after startup completes.
        _load_baseline_sql_bundle.cache_clear()
        _load_baseline_table_names.cache_clear()
        _load_baseline_sql_sections.cache_clear()
        logger.info("Database initialization completed successfully.")
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception as rollback_exc:
                logger.debug("Database bootstrap rollback failed: %s", rollback_exc)
        logger.error(f"CRITICAL: Database initialization failed: {e}", exc_info=True)
        raise e
    finally:
        try:
            conn.close()
        except Exception as close_exc:
            logger.debug("Database bootstrap connection close failed: %s", close_exc)
