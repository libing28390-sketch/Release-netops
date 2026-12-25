import logging
import os
import re
import threading
import time
import weakref
from datetime import datetime, timedelta, timezone
from functools import lru_cache
_BEIJING_TZ = timezone(timedelta(hours=8))

def _beijing_now_iso() -> str:
    """Helper to get current time in ISO format (Beijing time)."""
    return datetime.now(_BEIJING_TZ).isoformat(timespec='seconds')
# Load .env BEFORE reading DATABASE_URL from os.environ (explicit env always wins).
try:
    from dotenv import load_dotenv
    _project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    load_dotenv(os.path.join(_project_root, '.env'), override=False)
    _env_local_path = os.path.join(_project_root, '.env.local')
    if os.path.exists(_env_local_path):
        load_dotenv(_env_local_path, override=False)
except ImportError:
    pass
BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(BACKEND_DIR))
logger = logging.getLogger(__name__)
_DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
_in_compose = os.path.exists('/.dockerenv') and os.environ.get('POSTGRES_USER') is not None
if not _in_compose and '@db:' in _DATABASE_URL:
    _DATABASE_URL = _DATABASE_URL.replace('@db:', '@localhost:')
    logger.info("Non-compose environment: Auto-replaced 'db' host with 'localhost' in DATABASE_URL")
if not _DATABASE_URL.lower().startswith(('postgresql://', 'postgres://')):
    raise RuntimeError("PostgreSQL DATABASE_URL is required")
_USE_PG = True
_SERIAL_PK = 'SERIAL PRIMARY KEY'
_JSON_ARRAY_FN = 'json_build_array'
logger.info( "Database backend selected: PostgreSQL, DATABASE_URL=%s",  re.sub(r'://[^@]+@', '://***@', _DATABASE_URL) or "(unset)",)
import psycopg2
import psycopg2.extras
import psycopg2.pool
_POOL_SIZE = int(os.environ.get('DB_POOL_SIZE', '16'))
_POOL_MIN_SIZE = max(1, min(_POOL_SIZE, int(os.environ.get('DB_POOL_MIN_SIZE', str(_POOL_SIZE)))))
_PG_OVERFLOW_MAX = max(0, int(os.environ.get('DB_POOL_OVERFLOW_MAX', '4')))
_PG_ACQUIRE_TIMEOUT = max(0.1, float(os.environ.get('DB_POOL_ACQUIRE_TIMEOUT_SECONDS', '10')))
_PG_PING_IDLE_SECONDS = max(0.0, float(os.environ.get('DB_POOL_PING_IDLE_SECONDS', '30')))
_PG_CONNECT_TIMEOUT = max(1, int(os.environ.get('DB_CONNECT_TIMEOUT_SECONDS', '5')))
_PG_EXECUTE_VALUES_PAGE_SIZE = max(1, int(os.environ.get('DB_EXECUTE_VALUES_PAGE_SIZE', '1000')))
_PG_EXECUTE_BATCH_PAGE_SIZE = max(1, int(os.environ.get('DB_EXECUTE_BATCH_PAGE_SIZE', '500')))
_SQL_ADAPT_CACHE_MAX_LEN = 8192
_TX_STATUS_IDLE = psycopg2.extensions.TRANSACTION_STATUS_IDLE
# Review #32: background collection loops share this pool with web requests.
# Cap how many pooled connections background work may hold at once so web
# requests always keep a reserve. 0 disables the cap.
import contextvars as _contextvars
_DEFAULT_BACKGROUND_MAX = max(1, _POOL_SIZE - max(4, _POOL_SIZE // 4))
_BACKGROUND_MAX_CONNECTIONS = max(0, int(  os.environ.get('DB_BACKGROUND_MAX_CONNECTIONS', '').strip() or _DEFAULT_BACKGROUND_MAX ))
# Background work is latency tolerant: queue longer instead of failing fast.
_BACKGROUND_ACQUIRE_TIMEOUT = max(0.1, float(  os.environ.get('DB_BACKGROUND_ACQUIRE_TIMEOUT_SECONDS', '').strip() or 30 ))
_DB_POOL_PURPOSE: _contextvars.ContextVar[str] = _contextvars.ContextVar( 'nexora_db_pool_purpose', default='web',)
_background_db_permits = ( threading.BoundedSemaphore(_BACKGROUND_MAX_CONNECTIONS)  if _BACKGROUND_MAX_CONNECTIONS > 0 else None)
_background_db_active = 0
_background_db_active_lock = threading.Lock()

def mark_background_db_context() -> None:
    """Mark the current context (task and threads started from it) as background."""
    _DB_POOL_PURPOSE.set('background')

def get_background_db_budget_snapshot() -> dict:
    with _background_db_active_lock:
        active = _background_db_active
    return { 'max_connections': _BACKGROUND_MAX_CONNECTIONS,  'active_connections': active,  'acquire_timeout_seconds': _BACKGROUND_ACQUIRE_TIMEOUT,}

def _acquire_background_db_permit() -> bool:
    """Return True when a background permit was taken (caller must release)."""
    global _background_db_active
    if _background_db_permits is None or _DB_POOL_PURPOSE.get() != 'background':
        return False
    if not _background_db_permits.acquire(timeout=_BACKGROUND_ACQUIRE_TIMEOUT):
        raise psycopg2.pool.PoolError( "Background DB connection budget exhausted; waited %.1fs (max=%d)"  % (_BACKGROUND_ACQUIRE_TIMEOUT, _BACKGROUND_MAX_CONNECTIONS))
    with _background_db_active_lock:
        _background_db_active += 1
    return True

def _release_background_db_permit() -> None:
    global _background_db_active
    with _background_db_active_lock:
        _background_db_active = max(0, _background_db_active - 1)
    try:
        _background_db_permits.release()
    except (ValueError, AttributeError):
        pass
_PG_TRANSACTION_METRICS_LOCK = threading.Lock()
_PG_TRANSACTION_METRICS = { op: {outcome: {"count": 0, "duration_seconds_sum": 0.0} for outcome in ("success", "error")}  for op in ("commit", "rollback")}

def _record_pg_transaction_finish(operation: str, outcome: str, duration_seconds: float) -> None:
    if operation not in _PG_TRANSACTION_METRICS or outcome not in {"success", "error"}:
        return
    duration = max(0.0, float(duration_seconds))
    with _PG_TRANSACTION_METRICS_LOCK:
        metric = _PG_TRANSACTION_METRICS[operation][outcome]
        metric["count"] += 1
        metric["duration_seconds_sum"] += duration

def get_pg_transaction_metrics_snapshot() -> dict:
    """Return bounded counters for explicit PostgreSQL commit/rollback calls."""
    with _PG_TRANSACTION_METRICS_LOCK:
        return { op: {outcome: dict(values) for outcome, values in outcomes.items()}  for op, outcomes in _PG_TRANSACTION_METRICS.items()}
_LIKE_RE = re.compile(r'\bLIKE\b', re.IGNORECASE)
_PERCENT_TOKEN_RE = re.compile(r'%%|%\(|%[sS](?!\w)|%')
_SQL_STRING_OR_LIKE_RE = re.compile(r"'(?:''|[^'])*'|\bLIKE\b", re.IGNORECASE)
_LOWER_CALL_PREFIX_RE = re.compile(r'\bLOWER\s*$', re.IGNORECASE)
_NOT_PREFIX_RE = re.compile(r'\bNOT\s*$', re.IGNORECASE)
_RHS_LOWER_RE = re.compile(r'\s*LOWER\s*\(', re.IGNORECASE)
_RHS_QUOTED_LITERAL_RE = re.compile(r"\s*'((?:''|[^'])*)'(?!\s*\|\|)")
_SINGLE_QUOTED_RE = re.compile(r"'(?:''|[^'])*'")
_INSERT_INTO_RE = re.compile( r'^\s*INSERT\s+INTO\s+([A-Za-z0-9_."]+)\s*(?:\(([^)]*)\))?\s*VALUES\s*',  re.IGNORECASE | re.DOTALL,)
_DISALLOWED_BULK_RE = re.compile(r'\b(?:RETURNING|SELECT)\b', re.IGNORECASE)
_ON_CONFLICT_UPDATE_RE = re.compile(r'\bON\s+CONFLICT\b(.*?)\bDO\s+UPDATE\b', re.IGNORECASE | re.DOTALL)
_CONFLICT_TARGET_COLS_RE = re.compile(r'^\s*\(([^()]+)\)\s*$')
_SIMPLE_IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

def _escape_percent_match(match: re.Match[str]) -> str:
    token = match.group(0)
    return '%%' if token == '%' else token

def _adapt_pg_sql_uncached(sql: str, escape_percent: bool) -> str:
    translated = sql.replace('?', '%s') if '?' in sql else sql
    if not escape_percent or '%' not in translated:
        return translated
    return _PERCENT_TOKEN_RE.sub(_escape_percent_match, translated)

@lru_cache(maxsize=4096)
def _adapt_pg_sql_cached(sql: str, escape_percent: bool) -> str:
    return _adapt_pg_sql_uncached(sql, escape_percent)

def _adapt_pg_sql(sql: str, *, escape_percent: bool = True) -> str:
    """Translate project ``?`` placeholders to psycopg2 safely (LRU-cached)."""
    if len(sql) <= _SQL_ADAPT_CACHE_MAX_LEN:
        return _adapt_pg_sql_cached(sql, escape_percent)
    return _adapt_pg_sql_uncached(sql, escape_percent)

def _lhs_is_lower_call(sql: str, like_start: int) -> bool:
    prefix = _NOT_PREFIX_RE.sub('', sql[:like_start].rstrip()).rstrip()
    if not prefix.endswith(')'):
        return False
    depth, in_quote, idx = 0, False, len(prefix) - 1
    while idx >= 0:
        ch = prefix[idx]
        if in_quote:
            if ch == "'":
                if idx > 0 and prefix[idx - 1] == "'":
                    idx -= 2
                    continue
                in_quote = False
        elif ch == "'":
            in_quote = True
        elif ch == ')':
            depth += 1
        elif ch == '(':
            depth -= 1
            if depth == 0:
                return bool(_LOWER_CALL_PREFIX_RE.search(prefix[:idx]))
        idx -= 1
    return False

def _rewrite_like_for_pg(sql: str) -> str:
    """Rewrite LIKE -> ILIKE while preserving index-safe, semantically identical LIKE cases."""
    if 'like' not in sql.lower():
        return sql
    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token[0] == "'":
            return token
        start, end = match.span()
        if sql[:start].rstrip().endswith('('):
            return token  # PostgreSQL DDL: CREATE TABLE ... (LIKE source ...)
        after = sql[end:]
        lit_match = _RHS_QUOTED_LITERAL_RE.match(after)
        if lit_match is not None:
            literal = lit_match.group(1)
            if not any(ch.lower() != ch.upper() for ch in literal):
                return token  # Case-invariant literal (e.g. '%:%', '1.3.6.%')
            if literal == literal.lower() and _lhs_is_lower_call(sql, start):
                return token  # LOWER(col) [NOT] LIKE '<lowercase>' -> preserves B-Tree index
        elif _RHS_LOWER_RE.match(after) and _lhs_is_lower_call(sql, start):
            return token  # LOWER(col) [NOT] LIKE LOWER(...)
        return 'ILIKE'
    return _SQL_STRING_OR_LIKE_RE.sub(_replace, sql)

def _adapt_cursor_sql_uncached(sql: str, escape_percent: bool) -> str:
    return _adapt_pg_sql_uncached(_rewrite_like_for_pg(sql), escape_percent)

@lru_cache(maxsize=4096)
def _adapt_cursor_sql_cached(sql: str, escape_percent: bool) -> str:
    return _adapt_cursor_sql_uncached(sql, escape_percent)

def _find_matching_paren(sql: str, open_idx: int) -> int:
    depth, in_quote, idx, length = 0, False, open_idx, len(sql)
    while idx < length:
        ch = sql[idx]
        if in_quote:
            if ch == "'":
                if idx + 1 < length and sql[idx + 1] == "'":
                    idx += 2
                    continue
                in_quote = False
        elif ch == "'":
            in_quote = True
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return idx
        idx += 1
    return -1

@lru_cache(maxsize=512)
def _compile_execute_values_plan( adapted_sql: str,  allow_unchecked_upsert: bool = False,) -> tuple[str, str | None, tuple[int, ...] | None] | None:
    """Compile single-tuple INSERT ... VALUES (...) for psycopg2.extras.execute_values."""
    stripped = adapted_sql.strip().rstrip(';').rstrip()
    unquoted = _SINGLE_QUOTED_RE.sub("''", stripped)
    if ';' in unquoted or _DISALLOWED_BULK_RE.search(unquoted):
        return None
    head_match = _INSERT_INTO_RE.match(stripped)
    if not head_match:
        return None
    open_idx = head_match.end()
    if open_idx >= len(stripped) or stripped[open_idx] != '(':
        return None
    close_idx = _find_matching_paren(stripped, open_idx)
    if close_idx < 0:
        return None
    template = stripped[open_idx:close_idx + 1]
    if '%s' not in template and '%(' not in template:
        return None
    prefix = stripped[:open_idx]
    suffix = stripped[close_idx + 1:]
    if suffix.lstrip().startswith(','):
        return None
    if '%s' in prefix or '%(' in prefix or '%s' in suffix or '%(' in suffix:
        return None
    template_items = [item.strip() for item in template[1:-1].split(',')]
    simple_positional = all(item == '%s' for item in template_items)
    conflict_key_indices: tuple[int, ...] | None = None
    upsert_match = _ON_CONFLICT_UPDATE_RE.search(_SINGLE_QUOTED_RE.sub("''", suffix))
    if upsert_match is not None and not allow_unchecked_upsert:
        cols_raw = head_match.group(2)
        if not cols_raw or not simple_positional:
            return None
        insert_cols = [c.strip().strip('"').lower() for c in cols_raw.split(',')]
        if len(template_items) != len(insert_cols):
            return None
        target_match = _CONFLICT_TARGET_COLS_RE.match(upsert_match.group(1))
        if not target_match:
            return None
        conflict_cols = [c.strip().strip('"').lower() for c in target_match.group(1).split(',')]
        if not conflict_cols or any(not _SIMPLE_IDENT_RE.match(c) for c in conflict_cols):
            return None
        col_to_idx = {col: i for i, col in enumerate(insert_cols)}
        try:
            conflict_key_indices = tuple(col_to_idx[c] for c in conflict_cols)
        except KeyError:
            return None
    effective_template = None if simple_positional else template
    return f"{prefix}%s{suffix}", effective_template, conflict_key_indices

def _rows_have_unique_non_null_keys(rows, key_indices: tuple[int, ...]) -> bool:
    seen: set = set()
    single = len(key_indices) == 1
    idx0 = key_indices[0]
    try:
        for row in rows:
            if isinstance(row, dict):
                return False
            key = row[idx0] if single else tuple(row[i] for i in key_indices)
            if (key is None if single else any(p is None for p in key)) or key in seen:
                return False
            seen.add(key)
    except (TypeError, IndexError):
        return False
    return True

def _run_execute_values_chunked(
    raw_cur, values_sql: str, rows, *, template: str | None = None,
    page_size: int = _PG_EXECUTE_VALUES_PAGE_SIZE, fetch: bool = False,
) -> tuple[int, list]:
    total_rows = len(rows)
    if total_rows == 0:
        return 0, []
    if fetch:
        fetched = psycopg2.extras.execute_values( raw_cur, values_sql, rows, template=template, page_size=page_size, fetch=True,)
        return len(fetched), fetched
    if total_rows <= page_size:
        psycopg2.extras.execute_values(raw_cur, values_sql, rows, template=template, page_size=page_size)
        return raw_cur.rowcount, []
    total_affected = 0
    for offset in range(0, total_rows, page_size):
        chunk = rows[offset:offset + page_size]
        psycopg2.extras.execute_values(raw_cur, values_sql, chunk, template=template, page_size=len(chunk))
        if raw_cur.rowcount >= 0:
            total_affected += raw_cur.rowcount
    return total_affected, []

class _PgRow(list):
    """Lightweight dict-key + integer-index row avoiding DictCursor's per-column Python overhead."""
    __slots__ = ('_index',)
    def __init__(self, values, index: dict[str, int]):
        list.__init__(self, values)
        self._index = index
    def __getitem__(self, x):
        return list.__getitem__(self, x if (type(x) is int or type(x) is slice) else self._index[x])
    def __setitem__(self, x, v):
        list.__setitem__(self, x if (type(x) is int or type(x) is slice) else self._index[x], v)
    def keys(self):
        return self._index.keys()
    def items(self):
        get_item = list.__getitem__
        return ((k, get_item(self, i)) for k, i in self._index.items())
    def values(self):
        get_item = list.__getitem__
        return (get_item(self, i) for i in self._index.values())
    def get(self, x, default=None):
        idx = self._index.get(x)
        if idx is not None:
            return list.__getitem__(self, idx)
        if isinstance(x, (int, slice)):
            try:
                return list.__getitem__(self, x)
            except IndexError:
                return default
        return default
    def copy(self) -> dict:
        get_item = list.__getitem__
        return {k: get_item(self, i) for k, i in self._index.items()}
    def __contains__(self, x) -> bool:
        return x in self._index
    def __getstate__(self):
        return list(self), self._index.copy()
    def __setstate__(self, data):
        self[:] = data[0]
        self._index = data[1]
# ── PostgreSQL Connection pooling wrappers ──
_pg_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_pg_overflow_active = 0
_pg_overflow_lock = threading.Lock()
_pg_pool_init_lock = threading.Lock()
_pg_pool_condition = threading.Condition()
_pg_pool_last_used: dict[int, tuple[int, float]] = {}

def _reserve_pg_overflow() -> bool:
    global _pg_overflow_active
    with _pg_overflow_lock:
        if _pg_overflow_active >= _PG_OVERFLOW_MAX:
            return False
        _pg_overflow_active += 1
        return True

def _release_pg_overflow() -> None:
    global _pg_overflow_active
    with _pg_overflow_lock:
        _pg_overflow_active = max(0, _pg_overflow_active - 1)
    with _pg_pool_condition:
        _pg_pool_condition.notify_all()

def _notify_pg_connection_available() -> None:
    with _pg_pool_condition:
        _pg_pool_condition.notify_all()

def _decode_pg_error(exc: BaseException) -> str:
    """Recover a readable message from a psycopg2 error that failed UTF-8 decode."""
    if isinstance(exc, UnicodeDecodeError) and isinstance(exc.object, (bytes, bytearray)):
        raw = bytes(exc.object)
        for enc in ('gbk', 'mbcs', 'latin-1'):
            try:
                return raw.decode(enc).strip()
            except (LookupError, UnicodeDecodeError):
                continue
        return raw.decode('utf-8', 'replace').strip()
    return str(exc)

def _pg_connect(**kwargs):
    """psycopg2.connect forced to UTF-8 client encoding, with readable errors."""
    kwargs.setdefault('client_encoding', 'UTF8')
    try:
        return psycopg2.connect(**kwargs)
    except UnicodeDecodeError as e:
        raise psycopg2.OperationalError( "无法连接 PostgreSQL（数据库返回非 UTF-8 错误消息，已转码）：" + _decode_pg_error(e)) from None

def _ensure_database_exists():
    from urllib.parse import urlparse, urlunparse
    try:
        parsed = urlparse(_DATABASE_URL)
        db_name = parsed.path.lstrip('/')
        if not db_name or db_name.lower() == 'postgres':
            return
        conn = _pg_connect(dsn=urlunparse(parsed._replace(path='/postgres')))
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if not cur.fetchone():
                logger.info("Database '%s' does not exist, creating it now...", db_name)
                cur.execute(f'CREATE DATABASE "{db_name}"')
        conn.close()
    except Exception as e:
        logger.error("Failed to ensure database exists: %s", e, exc_info=True)

def _initialize_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        _ensure_database_exists()
        _pg_pool_last_used.clear()
        try:
            _pg_pool = psycopg2.pool.ThreadedConnectionPool(
                minconn=_POOL_MIN_SIZE, maxconn=_POOL_SIZE, dsn=_DATABASE_URL,
                client_encoding='UTF8',
                connect_timeout=_PG_CONNECT_TIMEOUT,
                keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=5,
            )
        except UnicodeDecodeError as e:
            raise psycopg2.OperationalError( "无法初始化 PostgreSQL 连接池（数据库返回非 UTF-8 错误消息，已转码）：" + _decode_pg_error(e)) from None

def _ensure_pg_pool():
    """Initialize the shared pool once, even under concurrent startup requests."""
    if _pg_pool is not None:
        return
    with _pg_pool_init_lock:
        if _pg_pool is None:
            _initialize_pg_pool()

class _PgCursor:
    __slots__ = ( '_cur', '_auto_close', '_wrap_rows', '_col_index',  '_exhausted', '_rowcount_override', '_owner', '__weakref__',)
    def __init__(self, cur, *, auto_close: bool = False, wrap_rows: bool = False, owner=None):
        self._cur = cur
        self._auto_close = auto_close
        self._wrap_rows = wrap_rows
        self._col_index: dict[str, int] | None = None
        self._exhausted = False
        self._rowcount_override: int | None = None
        self._owner = owner
    def __enter__(self):
        self._cur.__enter__()
        return self
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return self._cur.__exit__(exc_type, exc_value, traceback)
        finally:
            self._untrack()
    @staticmethod
    def _adapt(sql: str, *, escape_percent: bool = True) -> str:
        if len(sql) <= _SQL_ADAPT_CACHE_MAX_LEN:
            return _adapt_cursor_sql_cached(sql, escape_percent)
        return _adapt_cursor_sql_uncached(sql, escape_percent)
    def _reset_state(self) -> None:
        self._col_index = None
        self._exhausted = False
        self._rowcount_override = None
    def _untrack(self) -> None:
        owner = self._owner
        if owner is not None:
            self._owner = None
            owner._untrack_cursor(self)
    def _close_raw(self, *, exhausted: bool = False) -> None:
        if exhausted:
            self._exhausted = True
        self._untrack()
        cur = self._cur
        if cur is not None and not getattr(cur, 'closed', False):
            close_fn = getattr(cur, 'close', None)
            if close_fn is not None:
                try:
                    close_fn()
                except Exception:
                    pass
    def _maybe_close_exhausted(self) -> None:
        rc = getattr(self._cur, 'rowcount', -1)
        rn = getattr(self._cur, 'rownumber', None)
        if isinstance(rc, int) and isinstance(rn, int) and 0 <= rc <= rn:
            self._close_raw(exhausted=True)
    def _get_col_index(self) -> dict[str, int] | None:
        if self._col_index is not None:
            return self._col_index
        desc = getattr(self._cur, 'description', None)
        if not desc:
            return None
        self._col_index = {col[0]: i for i, col in enumerate(desc)}
        return self._col_index
    def _wrap_batch(self, rows: list) -> list:
        if not rows or not self._wrap_rows or type(rows[0]) is not tuple:
            return rows
        col_index = self._get_col_index()
        if col_index is None:
            return rows
        for i, row in enumerate(rows):
            rows[i] = _PgRow(row, col_index)
        return rows
    def execute(self, sql, params=None):
        self._reset_state()
        self._cur.execute(self._adapt(sql, escape_percent=params is not None), params)
        if self._auto_close and getattr(self._cur, 'description', None) is None:
            self._close_raw(exhausted=False)
        return self
    def executemany(self, sql, params_list):
        self._reset_state()
        rows = params_list if isinstance(params_list, (list, tuple)) else list(params_list)
        if not rows:
            self._rowcount_override = 0
            return self
        adapted = self._adapt(sql, escape_percent=True)
        if not isinstance(self._cur, psycopg2.extensions.cursor):
            self._cur.executemany(adapted, rows)
            return self
        if len(rows) == 1:
            self._cur.execute(adapted, rows[0])
            return self
        plan = _compile_execute_values_plan(adapted, allow_unchecked_upsert=False)
        if plan is not None:
            values_sql, template, key_indices = plan
            if key_indices is None or _rows_have_unique_non_null_keys(rows, key_indices):
                affected, _ = _run_execute_values_chunked( self._cur, values_sql, rows, template=template, page_size=_PG_EXECUTE_VALUES_PAGE_SIZE,)
                self._rowcount_override = affected
                return self
        psycopg2.extras.execute_batch(self._cur, adapted, rows, page_size=_PG_EXECUTE_BATCH_PAGE_SIZE)
        return self
    def execute_values_batch( self, sql: str, rows, *, template: str | None = None,  page_size: int = _PG_EXECUTE_VALUES_PAGE_SIZE, fetch: bool = False,):
        """Explicit high-throughput ``psycopg2.extras.execute_values`` batch helper."""
        self._reset_state()
        row_seq = rows if isinstance(rows, (list, tuple)) else list(rows)
        if not row_seq:
            self._rowcount_override = 0
            return [] if fetch else self
        adapted = self._adapt(sql, escape_percent=True)
        values_sql, effective_template = adapted, template
        if effective_template is None:
            plan = _compile_execute_values_plan(adapted, allow_unchecked_upsert=True)
            if plan is not None:
                values_sql, effective_template, _ = plan
        affected, fetched = _run_execute_values_chunked( self._cur, values_sql, row_seq,  template=effective_template, page_size=max(1, int(page_size)), fetch=fetch,)
        self._rowcount_override = affected
        return self._wrap_batch(fetched) if fetch else self
    def fetchone(self):
        if self._exhausted:
            return None
        row = self._cur.fetchone()
        if row is None:
            if self._auto_close:
                self._close_raw(exhausted=True)
            return None
        col_index = self._get_col_index() if self._wrap_rows else None
        if self._auto_close:
            self._maybe_close_exhausted()
        return _PgRow(row, col_index) if (col_index is not None and type(row) is tuple) else row
    def fetchmany(self, size=None):
        if self._exhausted:
            return []
        rows = self._cur.fetchmany() if size is None else self._cur.fetchmany(size)
        if not rows:
            if self._auto_close:
                self._close_raw(exhausted=True)
            return rows
        wrapped = self._wrap_batch(rows)
        if self._auto_close:
            self._maybe_close_exhausted()
        return wrapped
    def fetchall(self):
        if self._exhausted:
            return []
        wrapped = self._wrap_batch(self._cur.fetchall())
        if self._auto_close:
            self._close_raw(exhausted=True)
        return wrapped
    @property
    def rowcount(self):
        return self._cur.rowcount if self._rowcount_override is None else self._rowcount_override
    def close(self):
        self._close_raw(exhausted=False)
    def __getattr__(self, name):
        return getattr(self._cur, name)
    def __iter__(self):
        if self._exhausted:
            return
        col_index = self._get_col_index() if self._wrap_rows else None
        for row in self._cur:
            yield _PgRow(row, col_index) if (col_index is not None and type(row) is tuple) else row
        if self._auto_close:
            self._close_raw(exhausted=True)
    def __del__(self):
        if self._auto_close:
            self._close_raw(exhausted=False)

class _PgRawConnection:
    __slots__ = ('_conn', '_open_cursors')
    def __init__(self, conn):
        self._conn = conn
        self._open_cursors: weakref.WeakSet | None = None
    def _track_cursor(self, cur: _PgCursor) -> None:
        if self._open_cursors is None:
            self._open_cursors = weakref.WeakSet()
        self._open_cursors.add(cur)
    def _untrack_cursor(self, cur: _PgCursor) -> None:
        if self._open_cursors is not None:
            self._open_cursors.discard(cur)
    def _close_open_cursors(self) -> None:
        if not self._open_cursors:
            return
        cursors = list(self._open_cursors)
        self._open_cursors.clear()
        for cur in cursors:
            cur.close()
    def execute(self, sql, params=None):
        raw_cur = self._conn.cursor()
        cur = _PgCursor(raw_cur, auto_close=True, wrap_rows=True, owner=self)
        try:
            cur.execute(sql, params)
        except Exception:
            cur.close()
            raise
        if not getattr(raw_cur, 'closed', False):
            self._track_cursor(cur)
        return cur
    def executemany(self, sql, params_list):
        cur = _PgCursor(self._conn.cursor(), auto_close=True, wrap_rows=True)
        try:
            cur.executemany(sql, params_list)
        finally:
            cur.close()
        return cur
    def execute_values_batch( self, sql: str, rows, *, template: str | None = None,  page_size: int = _PG_EXECUTE_VALUES_PAGE_SIZE, fetch: bool = False,):
        cur = _PgCursor(self._conn.cursor(), auto_close=True, wrap_rows=True)
        try:
            return cur.execute_values_batch(sql, rows, template=template, page_size=page_size, fetch=fetch)
        finally:
            cur.close()
    def cursor(self):
        cur = _PgCursor(self._conn.cursor(), auto_close=False, wrap_rows=True, owner=self)
        self._track_cursor(cur)
        return cur
    def _run_tx(self, op: str) -> None:
        started = time.perf_counter()
        try:
            getattr(self._conn, op)()
        except Exception:
            _record_pg_transaction_finish(op, "error", time.perf_counter() - started)
            raise
        _record_pg_transaction_finish(op, "success", time.perf_counter() - started)
    def commit(self):
        self._run_tx("commit")
    def rollback(self):
        self._run_tx("rollback")
    def close(self):
        self._close_open_cursors()
        self._conn.close()
    @property
    def autocommit(self):
        return self._conn.autocommit
    @autocommit.setter
    def autocommit(self, value):
        self._conn.autocommit = value

class _PgPooledConnection:
    __slots__ = ('_conn', '_raw', '_overflow', '_background_permit')
    def __init__(self, wrapped, raw, overflow=False, background_permit=False):
        self._conn = wrapped
        self._raw = raw
        self._overflow = overflow
        self._background_permit = background_permit
    def close(self):
        raw, wrapped = self._raw, self._conn
        if raw is None:
            return
        self._raw = None
        self._conn = None
        if self._background_permit:
            self._background_permit = False
            _release_background_db_permit()
        if wrapped is not None:
            try:
                wrapped._close_open_cursors()
            except Exception:
                pass
        healthy = not getattr(raw, 'closed', 0)
        if healthy:
            try:
                if raw.info.transaction_status != _TX_STATUS_IDLE:
                    raw.rollback()
                if raw.autocommit:
                    raw.autocommit = False
            except Exception:
                healthy = False
        if self._overflow:
            _pg_pool_last_used.pop(id(raw), None)
            try:
                raw.close()
            except Exception:
                pass
            finally:
                _release_pg_overflow()
            return
        pool = _pg_pool
        if healthy and pool is not None:
            pool_id = id(pool)
            if len(_pg_pool_last_used) > max(64, _POOL_SIZE * 4):
                for k, (pid, _) in list(_pg_pool_last_used.items()):
                    if pid != pool_id:
                        _pg_pool_last_used.pop(k, None)
            _pg_pool_last_used[id(raw)] = (pool_id, time.monotonic())
        else:
            _pg_pool_last_used.pop(id(raw), None)
        try:
            pool.putconn(raw, close=not healthy)
        except Exception:
            _pg_pool_last_used.pop(id(raw), None)
            try:
                raw.close()
            except Exception:
                pass
        finally:
            _notify_pg_connection_available()
    def __getattr__(self, name):
        if self._conn is None:
            raise RuntimeError("Connection already returned to pool")
        return getattr(self._conn, name)
    @property
    def autocommit(self):
        return self._conn.autocommit
    @autocommit.setter
    def autocommit(self, value):
        self._conn.autocommit = value
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()
    def __del__(self):
        self.close()

def execute_values_batch( conn_or_cursor, sql: str, rows, *, template: str | None = None,  page_size: int = _PG_EXECUTE_VALUES_PAGE_SIZE, fetch: bool = False,):
    """Module-level helper for explicit ``execute_values`` batch writes."""
    if hasattr(conn_or_cursor, 'execute_values_batch'):
        return conn_or_cursor.execute_values_batch( sql, rows, template=template, page_size=page_size, fetch=fetch,)
    row_seq = rows if isinstance(rows, (list, tuple)) else list(rows)
    if not row_seq:
        return [] if fetch else conn_or_cursor
    cur = conn_or_cursor.cursor() if hasattr(conn_or_cursor, 'cursor') else conn_or_cursor
    if hasattr(cur, 'executemany'):
        return cur.executemany(sql, row_seq)
    for row in row_seq:
        cur.execute(sql, row)
    return cur

def _discard_raw_connection(raw, overflow: bool) -> None:
    _pg_pool_last_used.pop(id(raw), None)
    try:
        if overflow:
            raw.close()
        elif _pg_pool is not None:
            _pg_pool.putconn(raw, close=True)
    except Exception:
        pass
    finally:
        if overflow:
            _release_pg_overflow()

def _make_raw_connection():
    _ensure_pg_pool()
    background_permit = _acquire_background_db_permit()
    try:
        return _make_pooled_connection(background_permit)
    except BaseException:
        if background_permit:
            _release_background_db_permit()
        raise

def _make_pooled_connection(background_permit: bool):
    pg_kwargs = dict(
        connect_timeout=_PG_CONNECT_TIMEOUT,
        keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=5,
    )
    def acquire_connection():
        deadline = time.monotonic() + _PG_ACQUIRE_TIMEOUT
        while True:
            try:
                return _pg_pool.getconn(), False
            except psycopg2.pool.PoolError as pool_error:
                if _reserve_pg_overflow():
                    try:
                        raw_connection = _pg_connect(dsn=_DATABASE_URL, **pg_kwargs)
                        logger.warning( "PG pool exhausted (max=%d). Using bounded overflow connection (active/max=%d/%d).",  _POOL_SIZE, _pg_overflow_active, _PG_OVERFLOW_MAX,)
                        return raw_connection, True
                    except Exception:
                        _release_pg_overflow()
                        raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise psycopg2.pool.PoolError(
                        "PG connection pool exhausted; waited %.1fs (pool=%d, overflow=%d/%d)"
                        % (_PG_ACQUIRE_TIMEOUT, _POOL_SIZE, _pg_overflow_active, _PG_OVERFLOW_MAX)
                    ) from pool_error
                with _pg_pool_condition:
                    _pg_pool_condition.wait(timeout=min(0.25, remaining))
    max_attempts = max(2, _POOL_SIZE + _PG_OVERFLOW_MAX + 1)
    force_ping = False
    for _ in range(max_attempts):
        raw, overflow = acquire_connection()
        if getattr(raw, 'closed', 0):
            _discard_raw_connection(raw, overflow)
            force_ping = True
            continue
        if not overflow:
            last_entry = _pg_pool_last_used.pop(id(raw), None)
            needs_ping = force_ping or (
                last_entry is not None
                and last_entry[0] == id(_pg_pool)
                and (time.monotonic() - last_entry[1]) >= _PG_PING_IDLE_SECONDS
            )
            try:
                if needs_ping:
                    with raw.cursor() as tmp_cur:
                        tmp_cur.execute("SELECT 1")
                    raw.rollback()
                elif raw.info.transaction_status != _TX_STATUS_IDLE:
                    raw.rollback()
            except Exception:
                _discard_raw_connection(raw, overflow)
                force_ping = True
                continue
        return _PgPooledConnection(_PgRawConnection(raw), raw, overflow, background_permit)
    raise psycopg2.OperationalError(
        "Unable to acquire a healthy PostgreSQL connection after %d attempts" % max_attempts
    )

def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def get_db_connection():
    return _make_raw_connection()
_INTERFACE_TELEMETRY_BATCH_SQL = '''
SELECT
    i.device_id, i.interface_name AS name, i.interface_type, i.parent_interface_id,
    i.channel_group, i.aggregation_protocol, i.description,
    COALESCE(t.status, i.oper_status) AS status,
    COALESCE(t.speed_mbps, i.speed / 1000000.0) AS speed_mbps,
    COALESCE(t.in_bps, 0.0) AS in_bps, COALESCE(t.out_bps, 0.0) AS out_bps,
    COALESCE(t.bw_in_pct, 0.0) AS bw_in_pct, COALESCE(t.bw_out_pct, 0.0) AS bw_out_pct,
    COALESCE(t.in_pkts, 0) AS in_packets_total, COALESCE(t.out_pkts, 0) AS out_packets_total,
    COALESCE(t.in_pkts, 0) AS in_ucast_pkts, COALESCE(t.out_pkts, 0) AS out_ucast_pkts,
    COALESCE(t.in_errors, 0) AS in_errors, COALESCE(t.out_errors, 0) AS out_errors,
    COALESCE(t.in_discards, 0) AS in_discards, COALESCE(t.out_discards, 0) AS out_discards,
    COALESCE(t.fcs_errors, 0) AS fcs_errors,
    COALESCE(t.frame_too_long_errors, 0) AS frame_too_long_errors,
    COALESCE(t.mac_rx_errors, 0) AS mac_rx_errors, COALESCE(t.symbol_errors, 0) AS symbol_errors,
    COALESCE(t.packet_counter_source, '') AS packet_counter_source,
    COALESCE(t.fcs_source, '') AS fcs_source
FROM interfaces i
LEFT JOIN (
    SELECT DISTINCT ON (device_id, interface_name)
        device_id, interface_name, status, speed_mbps, in_bps, out_bps,
        bw_in_pct, bw_out_pct, in_pkts, out_pkts, in_errors, out_errors,
        in_discards, out_discards, fcs_errors, frame_too_long_errors,
        mac_rx_errors, symbol_errors, packet_counter_source, fcs_source
    FROM interface_telemetry_raw
    WHERE device_id = ANY(?)
    ORDER BY device_id, interface_name, ts DESC
) t ON t.device_id = i.device_id AND t.interface_name = i.interface_name
WHERE i.device_id = ANY(?)
ORDER BY i.device_id, i.interface_name
'''

def fetch_interface_data(conn, device_id: str) -> list[dict]:
    if device_id is None:
        return []
    key = str(device_id)
    return fetch_interface_data_for_devices(conn, [key]).get(key, [])

def fetch_interface_data_for_devices(conn, device_ids, *, chunk_size: int = 250) -> dict[str, list[dict]]:
    """Fetch interface state and latest raw telemetry for several devices."""
    normalized_ids = list(dict.fromkeys(str(device_id) for device_id in device_ids if device_id is not None))
    result: dict[str, list[dict]] = {device_id: [] for device_id in normalized_ids}
    if not normalized_ids:
        return result
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    for offset in range(0, len(normalized_ids), chunk_size):
        device_chunk = normalized_ids[offset:offset + chunk_size]
        try:
            rows = conn.execute(_INTERFACE_TELEMETRY_BATCH_SQL, (device_chunk, device_chunk)).fetchall()
        except Exception as exc:
            logger.warning("Failed to fetch interface telemetry for %d devices: %s", len(device_chunk), exc)
            try:
                conn.rollback()
            except Exception:
                pass
            return result
        for row in rows:
            item = row.copy() if isinstance(row, _PgRow) else dict(row)
            result.setdefault(str(item.pop('device_id')), []).append(item)
    return result
