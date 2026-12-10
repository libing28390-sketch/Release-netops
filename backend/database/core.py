import os
import re
import logging
import threading
import time
from datetime import datetime, timezone, timedelta

_BEIJING_TZ = timezone(timedelta(hours=8))

def _beijing_now_iso() -> str:
    """Helper to get current time in ISO format (Beijing time)."""
    return datetime.now(_BEIJING_TZ).isoformat(timespec='seconds')

# Load .env BEFORE reading DATABASE_URL from os.environ
try:
    from dotenv import load_dotenv
    # core.py lives at backend/database/core.py → the project root is three
    # levels up. (Two levels only reaches backend/, where there is no .env.)
    _project_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    _env_path = os.path.join(_project_root, '.env')
    _env_local_path = os.path.join(_project_root, '.env.local')
    # Explicit process/CI environment is authoritative.  A local dotenv may
    # provide defaults, but must never replace an isolated test DATABASE_URL.
    load_dotenv(_env_path, override=False)
    if os.path.exists(_env_local_path):
        load_dotenv(_env_local_path, override=False)
except ImportError:
    pass

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(BACKEND_DIR))

logger = logging.getLogger(__name__)

# Connection mode detection
_DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()

_in_compose = os.path.exists('/.dockerenv') and os.environ.get('POSTGRES_USER') is not None
if not _in_compose and '@db:' in _DATABASE_URL:
    _DATABASE_URL = _DATABASE_URL.replace('@db:', '@localhost:')
    logger.info("Non-compose environment: Auto-replaced 'db' host with 'localhost' in DATABASE_URL")

normalized_db_url = _DATABASE_URL.lower()
if not (normalized_db_url.startswith('postgresql://') or normalized_db_url.startswith('postgres://')):
    raise RuntimeError(
        "PostgreSQL DATABASE_URL is required"
    )
_USE_PG = True

_SERIAL_PK = 'SERIAL PRIMARY KEY'
_JSON_ARRAY_FN = 'json_build_array'


_safe_db_url = re.sub(r'://[^@]+@', '://***@', _DATABASE_URL)
logger.info("Database backend selected: %s, DATABASE_URL=%s",
            "PostgreSQL",
            _safe_db_url or "(unset)")

import psycopg2
import psycopg2.extras
import psycopg2.pool

_POOL_SIZE = int(os.environ.get('DB_POOL_SIZE', '16'))
# psycopg2 retains only minconn idle connections, closing the rest on return.
# Keep the configured steady pool reusable instead of rebuilding it per burst.
_POOL_MIN_SIZE = max(1, min(
    _POOL_SIZE, int(os.environ.get('DB_POOL_MIN_SIZE', str(_POOL_SIZE))),
))
_PG_OVERFLOW_MAX = max(0, int(os.environ.get('DB_POOL_OVERFLOW_MAX', '4')))
_PG_ACQUIRE_TIMEOUT = max(0.1, float(os.environ.get('DB_POOL_ACQUIRE_TIMEOUT_SECONDS', '10')))

# Review #32: background collection loops share this pool with web requests.
# Cap how many pooled connections background work may hold at once so web
# requests always keep a reserve. 0 disables the cap.
import contextvars as _contextvars

_DEFAULT_BACKGROUND_MAX = max(1, _POOL_SIZE - max(4, _POOL_SIZE // 4))
_BACKGROUND_MAX_CONNECTIONS = max(0, int(
    os.environ.get('DB_BACKGROUND_MAX_CONNECTIONS', '').strip() or _DEFAULT_BACKGROUND_MAX
))
# Background work is latency tolerant: queue longer instead of failing fast.
_BACKGROUND_ACQUIRE_TIMEOUT = max(0.1, float(
    os.environ.get('DB_BACKGROUND_ACQUIRE_TIMEOUT_SECONDS', '').strip() or 30
))
_DB_POOL_PURPOSE: _contextvars.ContextVar[str] = _contextvars.ContextVar(
    'nexora_db_pool_purpose', default='web',
)
_background_db_permits = (
    threading.BoundedSemaphore(_BACKGROUND_MAX_CONNECTIONS)
    if _BACKGROUND_MAX_CONNECTIONS > 0 else None
)
_background_db_active = 0
_background_db_active_lock = threading.Lock()


def mark_background_db_context() -> None:
    """Mark the current context (task and threads started from it) as background."""
    _DB_POOL_PURPOSE.set('background')


def get_background_db_budget_snapshot() -> dict:
    with _background_db_active_lock:
        active = _background_db_active
    return {
        'max_connections': _BACKGROUND_MAX_CONNECTIONS,
        'active_connections': active,
        'acquire_timeout_seconds': _BACKGROUND_ACQUIRE_TIMEOUT,
    }


def _acquire_background_db_permit() -> bool:
    """Return True when a background permit was taken (caller must release)."""
    global _background_db_active
    if _background_db_permits is None or _DB_POOL_PURPOSE.get() != 'background':
        return False
    if not _background_db_permits.acquire(timeout=_BACKGROUND_ACQUIRE_TIMEOUT):
        raise psycopg2.pool.PoolError(
            "Background DB connection budget exhausted; waited %.1fs (max=%d)"
            % (_BACKGROUND_ACQUIRE_TIMEOUT, _BACKGROUND_MAX_CONNECTIONS)
        )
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
_PG_TRANSACTION_METRICS = {
    operation: {
        outcome: {"count": 0, "duration_seconds_sum": 0.0}
        for outcome in ("success", "error")
    }
    for operation in ("commit", "rollback")
}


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
        return {
            operation: {
                outcome: dict(values)
                for outcome, values in outcomes.items()
            }
            for operation, outcomes in _PG_TRANSACTION_METRICS.items()
        }

_LIKE_RE = re.compile(r'\bLIKE\b', re.IGNORECASE)


def _adapt_pg_sql(sql: str, *, escape_percent: bool = True) -> str:
    """Translate project ``?`` placeholders to psycopg2 safely."""
    translated = sql.replace('?', '%s')
    if not escape_percent:
        return translated
    result: list[str] = []
    index = 0
    while index < len(translated):
        char = translated[index]
        if char != '%':
            result.append(char)
            index += 1
            continue
        next_char = translated[index + 1] if index + 1 < len(translated) else ''
        if next_char == '%':
            result.append('%%')
            index += 2
        elif next_char == '(':
            result.append('%(')
            index += 2
        elif next_char.lower() == 's':
            after_s = translated[index + 2] if index + 2 < len(translated) else ''
            if after_s.isalnum() or after_s == '_':
                result.append('%%')
                index += 1
            else:
                result.append('%' + next_char)
                index += 2
        else:
            result.append('%%')
            index += 1
    return ''.join(result)

# ── PostgreSQL Connection pooling wrappers ──
if _USE_PG:
    _pg_pool: psycopg2.pool.ThreadedConnectionPool | None = None
    _pg_overflow_active = 0
    _pg_overflow_lock = threading.Lock()
    _pg_pool_init_lock = threading.Lock()
    _pg_pool_condition = threading.Condition()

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
        """Recover a readable message from a psycopg2 error that failed UTF-8 decode.

        On Windows with a non-UTF-8 (e.g. Chinese GBK) PostgreSQL locale, libpq
        returns connection-failure messages encoded in the OS locale. psycopg2
        decodes them as UTF-8 and raises UnicodeDecodeError, masking the real
        cause (bad password, missing database, server down). We recover the raw
        bytes and decode them with locale-aware fallbacks.
        """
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
        """psycopg2.connect forced to UTF-8 client encoding, with readable errors.

        ``client_encoding='UTF8'`` makes the server encode runtime messages as
        UTF-8 for this session. Connection-time failures happen before encoding
        negotiation, so any UnicodeDecodeError is converted into a readable
        OperationalError instead of the original cryptic byte-decode traceback.
        """
        kwargs.setdefault('client_encoding', 'UTF8')
        try:
            return psycopg2.connect(**kwargs)
        except UnicodeDecodeError as e:
            raise psycopg2.OperationalError(
                "无法连接 PostgreSQL（数据库返回非 UTF-8 错误消息，已转码）："
                + _decode_pg_error(e)
            ) from None

    def _ensure_database_exists():
        from urllib.parse import urlparse, urlunparse
        try:
            parsed = urlparse(_DATABASE_URL)
            db_name = parsed.path.lstrip('/')
            if not db_name or db_name.lower() == 'postgres':
                return
            
            # Connect to 'postgres' database to check / create the target database
            postgres_parsed = parsed._replace(path='/postgres')
            postgres_url = urlunparse(postgres_parsed)
            
            conn = _pg_connect(dsn=postgres_url)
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
            try:
                _pg_pool = psycopg2.pool.ThreadedConnectionPool(
                    minconn=_POOL_MIN_SIZE, maxconn=_POOL_SIZE, dsn=_DATABASE_URL,
                    client_encoding='UTF8',
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=5
                )
            except UnicodeDecodeError as e:
                # Surface the real cause (e.g. password/auth failure) instead of
                # the misleading byte-decode error from a GBK-locale server.
                raise psycopg2.OperationalError(
                    "无法初始化 PostgreSQL 连接池（数据库返回非 UTF-8 错误消息，已转码）："
                    + _decode_pg_error(e)
                ) from None

    def _ensure_pg_pool():
        """Initialize the shared pool once, even under concurrent startup requests."""
        global _pg_pool
        if _pg_pool is not None:
            return
        with _pg_pool_init_lock:
            if _pg_pool is None:
                _initialize_pg_pool()

    class _PgCursor:
        __slots__ = ('_cur',)
        def __init__(self, cur):
            self._cur = cur

        def __enter__(self):
            """Preserve psycopg2 cursor context-manager semantics.

            The database adapter wraps psycopg2 cursors to translate the
            application's ``?`` placeholders.  The wrapper must remain
            interchangeable with a native cursor, including the common
            ``with connection.cursor() as cursor`` form used by bootstrap,
            migrations, and tests.
            """
            self._cur.__enter__()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return self._cur.__exit__(exc_type, exc_value, traceback)

        @staticmethod
        def _adapt(sql: str, *, escape_percent: bool = True) -> str:
            sql = _LIKE_RE.sub('ILIKE', sql)
            return _adapt_pg_sql(sql, escape_percent=escape_percent)

        def execute(self, sql, params=None):
            self._cur.execute(
                self._adapt(sql, escape_percent=params is not None),
                params,
            )
            return self

        def executemany(self, sql, params_list):
            self._cur.executemany(self._adapt(sql), params_list)
            return self

        def __getattr__(self, name):
            return getattr(self._cur, name)

        def __iter__(self):
            return iter(self._cur)

    class _PgRawConnection:
        __slots__ = ('_conn',)
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, params=None):
            cur = self.cursor()
            cur.execute(sql, params)
            return cur

        def executemany(self, sql, params_list):
            cur = self.cursor()
            cur.executemany(sql, params_list)
            return cur

        def cursor(self):
            return _PgCursor(self._conn.cursor(cursor_factory=psycopg2.extras.DictCursor))

        def commit(self):
            started = time.perf_counter()
            try:
                self._conn.commit()
            except Exception:
                _record_pg_transaction_finish("commit", "error", time.perf_counter() - started)
                raise
            _record_pg_transaction_finish("commit", "success", time.perf_counter() - started)

        def rollback(self):
            started = time.perf_counter()
            try:
                self._conn.rollback()
            except Exception:
                _record_pg_transaction_finish("rollback", "error", time.perf_counter() - started)
                raise
            _record_pg_transaction_finish("rollback", "success", time.perf_counter() - started)

        def close(self):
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
            raw = self._raw
            if raw is None:
                return
            self._raw = None
            self._conn = None
            if self._background_permit:
                self._background_permit = False
                _release_background_db_permit()
            healthy = True
            try:
                raw.rollback()
            except Exception:
                healthy = False
            try:
                # Pool connections must not retain caller transaction settings.
                # init_db temporarily enables autocommit for bootstrap DDL; if
                # that state leaks back into the pool, later SELECT ... FOR
                # UPDATE statements fail with NoActiveSqlTransaction.
                if raw.autocommit:
                    raw.autocommit = False
            except Exception:
                healthy = False
            if self._overflow:
                # 溢出连接不属于池，直接关闭，避免占用池容量
                try:
                    raw.close()
                except Exception:
                    pass
                finally:
                    _release_pg_overflow()
            else:
                try:
                    _pg_pool.putconn(raw, close=not healthy)
                except Exception:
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
            keepalives=1, keepalives_idle=30,
            keepalives_interval=10, keepalives_count=5,
    )

    def acquire_connection():
        """Get a pooled connection, waiting briefly before failing under saturation."""
        deadline = time.monotonic() + _PG_ACQUIRE_TIMEOUT
        while True:
            try:
                return _pg_pool.getconn(), False
            except psycopg2.pool.PoolError as pool_error:
                if _reserve_pg_overflow():
                    try:
                        raw_connection = _pg_connect(dsn=_DATABASE_URL, **pg_kwargs)
                        logger.warning(
                            "PG pool exhausted (max=%d). Using bounded overflow connection (active/max=%d/%d).",
                            _POOL_SIZE, _pg_overflow_active, _PG_OVERFLOW_MAX,
                        )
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

    raw, overflow = acquire_connection()

    try:
        with raw.cursor() as tmp_cur:
            tmp_cur.execute("SELECT 1")
        raw.rollback()
    except Exception:
        # 连接已失效，丢弃并重建一个
        try:
            if overflow:
                raw.close()
            else:
                _pg_pool.putconn(raw, close=True)
        except Exception:
            pass
        finally:
            if overflow:
                _release_pg_overflow()
        raw, overflow = acquire_connection()
    return _PgPooledConnection(_PgRawConnection(raw), raw, overflow, background_permit)


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db_connection():
    return _make_raw_connection()


def fetch_interface_data(conn, device_id: str) -> list[dict]:
    try:
        intf_rows = conn.execute('''
            SELECT 
                i.interface_name as name,
                i.interface_type,
                i.parent_interface_id,
                i.channel_group,
                i.aggregation_protocol,
                i.description,
                COALESCE(t.status, i.oper_status) as status,
                COALESCE(t.speed_mbps, i.speed / 1000000.0) as speed_mbps,
                COALESCE(t.in_bps, 0.0) as in_bps,
                COALESCE(t.out_bps, 0.0) as out_bps,
                COALESCE(t.bw_in_pct, 0.0) as bw_in_pct,
                COALESCE(t.bw_out_pct, 0.0) as bw_out_pct,
                COALESCE(t.in_pkts, 0) as in_packets_total,
                COALESCE(t.out_pkts, 0) as out_packets_total,
                COALESCE(t.in_pkts, 0) as in_ucast_pkts,
                COALESCE(t.out_pkts, 0) as out_ucast_pkts,
                COALESCE(t.in_errors, 0) as in_errors,
                COALESCE(t.out_errors, 0) as out_errors,
                COALESCE(t.in_discards, 0) as in_discards,
                COALESCE(t.out_discards, 0) as out_discards,
                COALESCE(t.fcs_errors, 0) as fcs_errors,
                COALESCE(t.frame_too_long_errors, 0) as frame_too_long_errors,
                COALESCE(t.mac_rx_errors, 0) as mac_rx_errors,
                COALESCE(t.symbol_errors, 0) as symbol_errors,
                COALESCE(t.packet_counter_source, '') as packet_counter_source,
                COALESCE(t.fcs_source, '') as fcs_source
            FROM interfaces i
            LEFT JOIN (
                SELECT latest.*
                FROM interface_telemetry_raw latest
                INNER JOIN (
                    SELECT interface_name, MAX(ts) as max_ts
                    FROM interface_telemetry_raw
                    WHERE device_id = ?
                    GROUP BY interface_name
                ) sub ON latest.interface_name = sub.interface_name AND latest.ts = sub.max_ts
                WHERE latest.device_id = ?
            ) t ON i.interface_name = t.interface_name
            WHERE i.device_id = ?
            ORDER BY i.interface_name
        ''', (device_id, device_id, device_id)).fetchall()
        return [dict(r) for r in intf_rows]
    except Exception as exc:
        logger.warning(f"Failed to fetch interface data for device {device_id}: {exc}")
        try:
            # A missing optional telemetry table/column aborts a PostgreSQL
            # transaction. Reset it before the caller performs the next
            # device-level health query.
            conn.rollback()
        except Exception:
            pass
        return []


def fetch_interface_data_for_devices(
    conn,
    device_ids,
    *,
    chunk_size: int = 250,
) -> dict[str, list[dict]]:
    """Fetch interface state and latest raw telemetry for several devices.

    The overview endpoint needs interface data for every device so that it can
    produce both traffic summaries and device-health scores.  Keeping the
    latest-sample join in a bounded batch avoids one database round-trip per
    device while preserving the shape returned by ``fetch_interface_data``.
    """
    normalized_ids = list(dict.fromkeys(str(device_id) for device_id in device_ids if device_id is not None))
    result: dict[str, list[dict]] = {device_id: [] for device_id in normalized_ids}
    if not normalized_ids:
        return result
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    for offset in range(0, len(normalized_ids), chunk_size):
        device_chunk = normalized_ids[offset:offset + chunk_size]
        try:
            rows = conn.execute(
                '''
                SELECT
                    i.device_id,
                    i.interface_name AS name,
                    i.interface_type,
                    i.parent_interface_id,
                    i.channel_group,
                    i.aggregation_protocol,
                    i.description,
                    COALESCE(t.status, i.oper_status) AS status,
                    COALESCE(t.speed_mbps, i.speed / 1000000.0) AS speed_mbps,
                    COALESCE(t.in_bps, 0.0) AS in_bps,
                    COALESCE(t.out_bps, 0.0) AS out_bps,
                    COALESCE(t.bw_in_pct, 0.0) AS bw_in_pct,
                    COALESCE(t.bw_out_pct, 0.0) AS bw_out_pct,
                    COALESCE(t.in_pkts, 0) AS in_packets_total,
                    COALESCE(t.out_pkts, 0) AS out_packets_total,
                    COALESCE(t.in_pkts, 0) AS in_ucast_pkts,
                    COALESCE(t.out_pkts, 0) AS out_ucast_pkts,
                    COALESCE(t.in_errors, 0) AS in_errors,
                    COALESCE(t.out_errors, 0) AS out_errors,
                    COALESCE(t.in_discards, 0) AS in_discards,
                    COALESCE(t.out_discards, 0) AS out_discards,
                    COALESCE(t.fcs_errors, 0) AS fcs_errors,
                    COALESCE(t.frame_too_long_errors, 0) AS frame_too_long_errors,
                    COALESCE(t.mac_rx_errors, 0) AS mac_rx_errors,
                    COALESCE(t.symbol_errors, 0) AS symbol_errors,
                    COALESCE(t.packet_counter_source, '') AS packet_counter_source,
                    COALESCE(t.fcs_source, '') AS fcs_source
                FROM interfaces i
                LEFT JOIN (
                    SELECT latest.*
                    FROM interface_telemetry_raw latest
                    INNER JOIN (
                        SELECT device_id, interface_name, MAX(ts) AS max_ts
                        FROM interface_telemetry_raw
                        WHERE device_id = ANY(?)
                        GROUP BY device_id, interface_name
                    ) sub ON latest.device_id = sub.device_id
                         AND latest.interface_name = sub.interface_name
                         AND latest.ts = sub.max_ts
                    WHERE latest.device_id = ANY(?)
                ) t ON t.device_id = i.device_id
                   AND t.interface_name = i.interface_name
                WHERE i.device_id = ANY(?)
                ORDER BY i.device_id, i.interface_name
                ''',
                (device_chunk, device_chunk, device_chunk),
            ).fetchall()
        except Exception as exc:
            logger.warning(
                "Failed to fetch interface telemetry for %d devices: %s",
                len(device_chunk),
                exc,
            )
            try:
                # PostgreSQL aborts the active transaction after a missing
                # optional telemetry relation or column.  Match the legacy
                # reader's best-effort behavior and leave the caller's
                # connection usable for subsequent device-health queries.
                conn.rollback()
            except Exception:
                pass
            return result

        for row in rows:
            item = dict(row)
            device_id = str(item.pop('device_id'))
            result.setdefault(device_id, []).append(item)

    return result
