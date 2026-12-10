import sys
import os
import asyncio
import copy
from contextvars import ContextVar
import json
import hashlib
import uuid
import logging
from itertools import islice
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from ping3 import ping
from database import get_db_connection
from core.config import settings
from services import notification_service
from services import alert_maintenance_service
from services import alert_rule_service
import re as _re
import time as _time
from services.snmp_service import collect_device_info
from services.snmp_counter_service import (
    calculate_counter_delta,
    load_interface_counter_sample,
    save_interface_counter_sample,
)
from services.network_access_limiter import get_network_access_limiter
from services.collection_status_service import record_collection_result
from services.vault_service import resolve_collector_credentials
from services.collection_plan_service import should_collect
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS, is_snmp_collection_enabled


def _snmp_reachability_timeout_seconds() -> float:
    """Short device timeout for the 15s reachability probe (review #1).

    The 45s collection timeout would let one ACL-blocked device stall every
    reachability round; SNMP is only positive evidence here and ICMP/TCP is
    the fallback, so a short bound is safe.
    """
    try:
        value = float(os.environ.get('SNMP_REACHABILITY_TIMEOUT_SECONDS', '3'))
    except (TypeError, ValueError):
        value = 3.0
    return max(0.5, min(value, float(SNMP_COLLECTION_TIMEOUT_SECONDS)))
from services import tag_service
from services.alert_control_service import (
    AlertState,
    find_active_silence_for_alert,
    load_active_silence_candidates,
    transition_state,
)

logger = logging.getLogger(__name__)

_ALERT_STATE_BATCH_SIZE = 100
_alert_state_batch_connection: ContextVar[Any | None] = ContextVar(
    "alert_state_batch_connection",
    default=None,
)
_alert_state_batch_transition_rows: ContextVar[dict[tuple[str, str], tuple] | None] = ContextVar(
    "alert_state_batch_transition_rows",
    default=None,
)
_alert_state_batch_maintenance_candidates: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "alert_state_batch_maintenance_candidates",
    default=None,
)
_alert_state_batch_silence_candidates: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "alert_state_batch_silence_candidates",
    default=None,
)


def _db_quick(sql, params=(), fetch=False, fetchall=False, connection=None, commit=False):
    """Execute a quick DB operation with its own connection (no long locks).

    ``commit=True`` commits a fetching statement (e.g. ``UPDATE ... RETURNING``)
    when this helper owns the connection.
    """
    owns_connection = connection is None
    conn = connection or get_db_connection()
    try:
        if fetchall:
            rows = conn.execute(sql, params).fetchall()
            if owns_connection and commit:
                conn.commit()
            return rows
        elif fetch:
            row = conn.execute(sql, params).fetchone()
            if owns_connection and commit:
                conn.commit()
            return row
        else:
            conn.execute(sql, params)
            if owns_connection:
                conn.commit()
    finally:
        if owns_connection:
            conn.close()


def _transition_device_status(device_id: Any, expected_status: Any, new_status: str) -> bool:
    """Compare-and-set ``devices.status`` (review #34).

    Only the writer that observed ``expected_status`` wins; a concurrent change
    (another process, an API edit) makes this a no-op so alerts, tags and
    target syncs are not emitted twice. Returns True when this call changed it.
    """
    row = _db_quick(
        'UPDATE devices SET status = ? '
        'WHERE id = ? AND status IS DISTINCT FROM ? AND status IS NOT DISTINCT FROM ? '
        'RETURNING id',
        (new_status, device_id, new_status, expected_status),
        fetch=True,
        commit=True,
    )
    return row is not None


async def _record_reachability_internal_error(device_id: Any, exc: BaseException) -> None:
    """Record an internal reachability error without touching device status (review #13)."""
    try:
        await asyncio.to_thread(
            record_collection_result,
            device_id,
            'reachability',
            status='failed',
            source='nexora_internal',
            error_code='internal_error',
            error_message=type(exc).__name__,
        )
    except Exception as record_exc:
        logger.debug(
            '[Status Monitor] Could not record internal reachability error for %s (%s)',
            device_id,
            type(record_exc).__name__,
        )


def _persist_snmp_device_info(device_id: str, updates: Mapping[str, Any]) -> None:
    """Persist polled system fields without deriving hardware model from sysDescr."""
    values = dict(updates or {})
    values.pop('model', None)
    if values:
        set_clause = ', '.join(f'{key} = ?' for key in values)
        _db_quick(
            f'UPDATE devices SET {set_clause} WHERE id = ?',
            (*values.values(), device_id),
        )

def _db_many(sql, rows):
    if not rows:
        return
    conn = get_db_connection()
    try:
        conn.executemany(sql, rows)
        conn.commit()
    finally:
        conn.close()


class _LazyAlertBatchConnection:
    """Open one connection on first SQL use, preserving no-op test doubles."""

    def __init__(self):
        self._connection = None

    def _get_connection(self):
        if self._connection is None:
            self._connection = get_db_connection()
        return self._connection

    def execute(self, sql, params=()):
        return self._get_connection().execute(sql, params)

    def executemany(self, sql, rows):
        return self._get_connection().executemany(sql, rows)

    def commit(self):
        if self._connection is not None:
            self._connection.commit()

    def rollback(self):
        if self._connection is not None:
            self._connection.rollback()

    def close(self):
        if self._connection is not None:
            self._connection.close()


def _store_interface_sample(
    *, device_id: str, profile_id: str, config_hash: str,
    values: dict[str, Any], sampled_at: str,
    device_uptime_cs: int | None, raw_rows: list,
) -> None:
    # Raw data and durable baseline must commit together before memory advances.
    if not raw_rows:
        return
    conn = get_db_connection()
    try:
        conn.executemany('''
        INSERT INTO interface_telemetry_raw (
            ts, device_id, interface_name, status, speed_mbps,
            in_bps, out_bps, bw_in_pct, bw_out_pct,
            in_pkts, out_pkts,
            in_errors, out_errors, in_discards, out_discards,
            fcs_errors, frame_too_long_errors, mac_rx_errors, symbol_errors,
            packet_counter_source, fcs_source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', raw_rows)
        save_interface_counter_sample(
            device_id=device_id, profile_id=profile_id, config_hash=config_hash,
            values=values, sampled_at=sampled_at, device_uptime_cs=device_uptime_cs,
            connection=conn,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    prev_intf_octets[device_id] = values
    prev_intf_config_hash[device_id] = config_hash


def _sync_device_status_tag(device_id: str, status: str) -> None:
    """Synchronize the fixed availability tag without duplicating steady-state writes."""
    conn = get_db_connection()
    try:
        tag_service.sync_device_status_tag(conn, device_id, status)
        conn.commit()
    except Exception:
        conn.rollback()
        logger.warning("Failed to synchronize availability tag for device %s", device_id, exc_info=True)
    finally:
        conn.close()


# Review #39: online and offline devices are both compiled into scrape targets.
_TARGET_SET_STATUSES = frozenset({'online', 'offline'})


def _status_change_needs_target_sync(previous_status: Any, new_status: Any) -> bool:
    """Only a move into or out of the compiled status set changes the targets."""
    def compiled(value: Any) -> bool:
        return value is None or str(value).strip().lower() in _TARGET_SET_STATUSES
    return compiled(previous_status) != compiled(new_status)


def _schedule_monitoring_target_sync(device: dict | None = None) -> None:
    """Refresh targets after a relevant reachability change, coalescing probe bursts."""
    if device is not None:
        role = str(device.get('role') or '').strip().lower()
        category = str(device.get('device_category') or '').strip().lower()
        platform = str(device.get('platform') or '').strip().lower()
        is_server_target = (
            role == 'server'
            or 'server' in category
            or platform in {'linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows', 'windows_server'}
        )
        has_snmp_candidate = any(
            str(device.get(key) or '').strip()
            for key in (
                'snmp_credential_id', 'snmp_community', 'snmp_username',
                'snmp_credential_type', 'auth_alias',
            )
        )
        if not is_server_target and not has_snmp_candidate:
            return
    try:
        from services.collector_sync_service import trigger_async_monitoring_sync

        # Reachability loops can discover many transitions over several seconds.
        # Wait for the burst to settle so one transition wave causes one full compile.
        trigger_async_monitoring_sync(delay_seconds=15.0)
    except Exception:
        logger.warning(
            "Failed to schedule monitoring target sync after device status change",
            exc_info=True,
        )


def _as_dict(row):
    if isinstance(row, dict):
        return row
    return dict(row)

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _iso_epoch(value: Any) -> float | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None

_CST = timezone(timedelta(hours=8))

def _local_now_str() -> str:
    """返回 CST 本地时间字符串，用于通知显示。"""
    return datetime.now(_CST).strftime('%Y-%m-%d %H:%M:%S')

def _create_alert_event(
    dedupe_key: str,
    severity: str,
    title: str,
    message: str,
    device_id: str,
    interface_name: str | None = None,
    workflow_status: str = 'open',
    note: str = '',
    connection=None,
    source: str = 'network_monitor',
):
    """Open one lifecycle per dedupe key (review #33).

    Returns ``(alert_id, created_at_local)``. When another writer already holds
    the open lifecycle (partial unique index from migration m0371), returns
    ``(None, existing_created_at)`` and inserts nothing.
    """
    if connection is None:
        raise ValueError('_create_alert_event requires the caller transaction connection')
    alert_id = str(uuid.uuid4())
    now_utc = _utc_now_iso()
    now_local = _local_now_str()
    inserted = _db_quick('''
        INSERT INTO alert_events (
            id, dedupe_key, source, severity, title, message, device_id, interface_name,
            created_at, resolved_at, workflow_status, note, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
        ON CONFLICT (dedupe_key) WHERE resolved_at IS NULL DO NOTHING
        RETURNING id
    ''', (alert_id, dedupe_key, source, severity, title, message, device_id, interface_name, now_utc, workflow_status, note, now_utc), fetch=True, connection=connection)
    if inserted is None:
        existing = _db_quick(
            "SELECT created_at FROM alert_events WHERE dedupe_key = ? AND resolved_at IS NULL ORDER BY created_at ASC LIMIT 1",
            (dedupe_key,), fetch=True, connection=connection,
        )
        return None, (str(existing['created_at'] or '') if existing else None)
    return alert_id, now_local

def _resolve_alert_event(dedupe_key: str, connection=None):
    now = _utc_now_iso()
    row = _db_quick(
        "SELECT id FROM alert_events WHERE dedupe_key = ? AND resolved_at IS NULL ORDER BY created_at DESC LIMIT 1",
        (dedupe_key,), fetch=True, connection=connection,
    )
    _db_quick('''
        UPDATE alert_events
        SET resolved_at = ?, workflow_status = 'resolved', updated_at = ?
        WHERE dedupe_key = ? AND resolved_at IS NULL
    ''', (now, now, dedupe_key), connection=connection)
    return str(row['id']) if row else None


_ALERT_RULE_STATE_UPSERT_SQL = """
    INSERT INTO alert_rule_states
        (id, rule_id, target_key, state, pending_since, recovery_since,
         breach_count, recovery_count, flap_count, last_status, last_transition_at, updated_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(rule_id, target_key) DO UPDATE SET
        state=excluded.state, pending_since=excluded.pending_since,
        recovery_since=excluded.recovery_since, breach_count=excluded.breach_count,
        recovery_count=excluded.recovery_count, flap_count=excluded.flap_count,
        last_status=excluded.last_status, last_transition_at=excluded.last_transition_at,
        updated_at=excluded.updated_at
    """


_ALERT_RULE_STATE_UPSERT_BATCH_SQL = _ALERT_RULE_STATE_UPSERT_SQL.replace(
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    "VALUES {values_sql}",
)


def _upsert_alert_rule_state_batch(connection, rows: list[tuple]) -> None:
    """Persist bounded transition state rows in one PostgreSQL statement."""
    if not rows:
        return
    values_sql = ", ".join(["(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"] * len(rows))
    parameters = tuple(value for row in rows for value in row)
    connection.execute(
        _ALERT_RULE_STATE_UPSERT_BATCH_SQL.format(values_sql=values_sql),
        parameters,
    )


def _persist_alert_transition(
    dedupe_key: str,
    transition: AlertState,
    rule: dict,
    device_id: str,
    interface_name: str | None,
    connection=None,
):
    """Persist hysteresis state so a worker restart cannot erase FOR/recovery state."""
    try:
        params = (
            f"ars_{uuid.uuid4().hex[:16]}",
            str(rule.get('id') or dedupe_key),
            f"{device_id}:{interface_name or ''}",
            transition.state,
            transition.pending_since.isoformat() if transition.pending_since else None,
            transition.recovery_since.isoformat() if transition.recovery_since else None,
            transition.breach_count,
            transition.recovery_count,
            transition.flap_count,
            'active' if transition.state in {'PENDING', 'ACTIVE', 'RECOVERING'} else 'resolved',
            _utc_now_iso() if transition.transitions else None,
            _utc_now_iso(),
        )
        pending_rows = _alert_state_batch_transition_rows.get()
        if pending_rows is not None:
            pending_rows[(params[1], params[2])] = params
        else:
            _db_quick(
                _ALERT_RULE_STATE_UPSERT_SQL,
                params,
                connection=connection,
            )
    except Exception:
        if connection is not None:
            raise
        # m0105 may not have been applied on an older development database;
        # the in-memory state remains authoritative until the next migration.
        logger.debug("Alert transition state table unavailable", exc_info=True)


def _load_alert_transition_state(
    dedupe_key: str,
    rule: dict,
    device_id: str,
    interface_name: str | None,
    connection=None,
) -> AlertState:
    """Restore persisted FOR/recovery counters after a monitor restart."""
    rule_id = str(rule.get('id') or dedupe_key)
    target_key = f"{device_id}:{interface_name or ''}"
    try:
        row = _db_quick(
            """
            SELECT state, pending_since, recovery_since, breach_count,
                   recovery_count, flap_count
            FROM alert_rule_states
            WHERE rule_id = ? AND target_key = ?
            LIMIT 1
            """,
            (rule_id, target_key),
            fetch=True,
            connection=connection,
        )
        if not row:
            return AlertState()

        def parse_timestamp(value):
            if not value:
                return None
            try:
                parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                return None

        return AlertState(
            state=str(row['state'] or 'OK'),
            pending_since=parse_timestamp(row['pending_since']),
            recovery_since=parse_timestamp(row['recovery_since']),
            breach_count=int(row['breach_count'] or 0),
            recovery_count=int(row['recovery_count'] or 0),
            flap_count=int(row['flap_count'] or 0),
        )
    except Exception:
        logger.debug("Alert transition state could not be restored", exc_info=True)
        return AlertState()


def _record_alert_activity(
    alert_id: str | None,
    event_type: str,
    *,
    from_state: str | None = None,
    to_state: str | None = None,
    metadata: dict | None = None,
    connection=None,
):
    if not alert_id:
        return
    try:
        _db_quick(
            """
            INSERT INTO alert_activity
                (id, alert_id, event_type, from_state, to_state, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (f"aact_{uuid.uuid4().hex[:16]}", alert_id, event_type, from_state, to_state, json.dumps(metadata or {}, ensure_ascii=False), _utc_now_iso()),
            connection=connection,
        )
    except Exception:
        if connection is not None:
            raise
        logger.debug("Alert activity table unavailable", exc_info=True)

def _reconcile_open_alerts_cache() -> int:
    """Review #33: realign the in-process open-alert cache with the database."""
    rows = _db_quick(
        "SELECT dedupe_key, created_at FROM alert_events WHERE resolved_at IS NULL", fetchall=True,
    ) or []
    db_open: dict[str, Any] = {}
    for row in rows:
        db_open[str(row["dedupe_key"])] = row["created_at"]
    changed = 0
    for dedupe_key in list(open_alerts):
        if dedupe_key not in db_open:
            open_alerts.pop(dedupe_key, None)
            changed += 1
    for dedupe_key, created_at in db_open.items():
        if dedupe_key in open_alerts:
            continue
        try:
            local = datetime.fromisoformat(str(created_at)).astimezone(_CST).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            local = str(created_at or '')
        open_alerts[dedupe_key] = local
        changed += 1
    if changed:
        logger.info("[Alert Cache] Reconciled %d open-alert cache entr(ies) with the database", changed)
    return changed


def _run_telemetry_maintenance():
    # Roll up raw 5s telemetry to 1-minute table and enforce retention windows.
    try:
        _reconcile_open_alerts_cache()
    except Exception as exc:
        logger.warning("[Alert Cache] Reconcile failed (%s)", type(exc).__name__)
    now = datetime.now(timezone.utc)
    raw_cutoff = (now - timedelta(hours=max(1, settings.TELEMETRY_RAW_RETENTION_HOURS))).replace(microsecond=0).isoformat()
    rollup_cutoff = (now - timedelta(days=max(1, settings.TELEMETRY_ROLLUP_RETENTION_DAYS))).replace(microsecond=0).isoformat()
    recent_window = (now - timedelta(hours=2)).replace(microsecond=0).isoformat()

    _db_quick('''
        INSERT INTO interface_telemetry_1m (
            ts_minute, device_id, interface_name, samples,
            avg_in_bps, max_in_bps, avg_out_bps, max_out_bps,
            avg_bw_in_pct, max_bw_in_pct, avg_bw_out_pct, max_bw_out_pct,
            in_pkts_sum, out_pkts_sum,
            err_delta_sum, discard_delta_sum, fcs_sum
        )
        SELECT
            substr(ts, 1, 16) || ':00+00:00' AS ts_minute,
            device_id,
            interface_name,
            COUNT(*) AS samples,
            AVG(in_bps),
            MAX(in_bps),
            AVG(out_bps),
            MAX(out_bps),
            AVG(bw_in_pct),
            MAX(bw_in_pct),
            AVG(bw_out_pct),
            MAX(bw_out_pct),
            SUM(COALESCE(in_pkts, 0)),
            SUM(COALESCE(out_pkts, 0)),
            SUM(COALESCE(in_errors, 0) + COALESCE(out_errors, 0)),
            SUM(COALESCE(in_discards, 0) + COALESCE(out_discards, 0)),
            SUM(COALESCE(fcs_errors, 0))
        FROM interface_telemetry_raw
        WHERE ts >= ? AND LOWER(COALESCE(status, '')) = 'up'
        GROUP BY ts_minute, device_id, interface_name
        ON CONFLICT (ts_minute, device_id, interface_name) DO UPDATE SET
          samples=excluded.samples,
          avg_in_bps=excluded.avg_in_bps, max_in_bps=excluded.max_in_bps,
          avg_out_bps=excluded.avg_out_bps, max_out_bps=excluded.max_out_bps,
          avg_bw_in_pct=excluded.avg_bw_in_pct, max_bw_in_pct=excluded.max_bw_in_pct,
          avg_bw_out_pct=excluded.avg_bw_out_pct, max_bw_out_pct=excluded.max_bw_out_pct,
          in_pkts_sum=excluded.in_pkts_sum, out_pkts_sum=excluded.out_pkts_sum,
          err_delta_sum=excluded.err_delta_sum, discard_delta_sum=excluded.discard_delta_sum,
          fcs_sum=excluded.fcs_sum
    ''', (recent_window,))

    _db_quick('DELETE FROM interface_telemetry_raw WHERE ts < ?', (raw_cutoff,))
    _db_quick('DELETE FROM interface_telemetry_1m WHERE ts_minute < ?', (rollup_cutoff,))
    # Keep resolved alerts for one year while preserving open alerts.
    alert_cutoff = (now - timedelta(days=365)).replace(microsecond=0).isoformat()
    _db_quick('DELETE FROM alert_events WHERE resolved_at IS NOT NULL AND resolved_at < ?', (alert_cutoff,))
    # Delivery attempts and terminal outbox rows follow the same one-year
    # retention window. Open/retryable deliveries remain available for audit
    # and recovery even when their original alert is old.
    try:
        _db_quick(
            "DELETE FROM alert_delivery_attempts WHERE created_at < ?",
            (alert_cutoff,),
        )
        _db_quick(
            "DELETE FROM alert_delivery_outbox "
            "WHERE status IN ('succeeded', 'failed') AND created_at < ?",
            (alert_cutoff,),
        )
    except Exception:
        logger.debug("Notification delivery retention cleanup skipped", exc_info=True)

    # Age out topology links with the topology service's own windows so the
    # ``topology_links`` projection, the evidence graph and the Topology page
    # agree. A hard-coded 24h cut here used to empty the table one day after
    # the last (manual-only) discovery while the 48h evidence graph still
    # showed the links. Links past the TTL are marked stale first; only links
    # past the stale-retention window are deleted.
    try:
        from services.topology_service import (
            TOPOLOGY_LINK_STALE_RETENTION_SECONDS,
            TOPOLOGY_LINK_TTL_SECONDS,
        )
    except Exception:
        TOPOLOGY_LINK_TTL_SECONDS = 172800
        TOPOLOGY_LINK_STALE_RETENTION_SECONDS = 172800
    now_iso = now.replace(microsecond=0).isoformat()
    link_ttl_cutoff = (now - timedelta(seconds=TOPOLOGY_LINK_TTL_SECONDS)).replace(microsecond=0).isoformat()
    link_delete_cutoff = (
        now - timedelta(seconds=max(TOPOLOGY_LINK_TTL_SECONDS, TOPOLOGY_LINK_STALE_RETENTION_SECONDS))
    ).replace(microsecond=0).isoformat()
    try:
        expired = _db_quick(
            'SELECT COUNT(*) AS cnt FROM topology_links WHERE last_seen IS NOT NULL AND last_seen < ?',
            (link_delete_cutoff,), fetch=True,
        )
        expired_count = expired['cnt'] if expired else 0
        if expired_count > 0:
            _db_quick(
                'DELETE FROM topology_links WHERE last_seen IS NOT NULL AND last_seen < ?',
                (link_delete_cutoff,),
            )
            logger.info(
                "[Maintenance] Pruned %d topology link(s) not seen for more than %d hours",
                expired_count, max(TOPOLOGY_LINK_TTL_SECONDS, TOPOLOGY_LINK_STALE_RETENTION_SECONDS) // 3600,
            )
        stale = _db_quick(
            """SELECT COUNT(*) AS cnt FROM topology_links
                WHERE last_seen IS NOT NULL AND last_seen < ?
                  AND COALESCE(status, 'unknown') <> 'stale'""",
            (link_ttl_cutoff,), fetch=True,
        )
        stale_count = stale['cnt'] if stale else 0
        if stale_count > 0:
            _db_quick(
                """UPDATE topology_links SET status = 'stale', updated_at = ?
                    WHERE last_seen IS NOT NULL AND last_seen < ?
                      AND COALESCE(status, 'unknown') <> 'stale'""",
                (now_iso, link_ttl_cutoff),
            )
            logger.info(
                "[Maintenance] Marked %d topology link(s) stale (not seen for more than %d hours)",
                stale_count, TOPOLOGY_LINK_TTL_SECONDS // 3600,
            )
    except Exception as exc:
        logger.warning(f"[Maintenance] Failed to age out topology links: {exc}")

# --- GLOBAL TELEMETRY STATE ---
open_alerts = {}
alert_transition_states: dict[str, AlertState] = {}
protocol_peer_cache = {}
protocol_transition_history = {}
protocol_notify_suppressed_until = {}
protocol_flap_window_secs = 600
protocol_flap_threshold = 5
protocol_flap_silence_secs = 1800
snmp_failure_streak = {}
intf_flap_history = {}
prev_intf_octets = {}
prev_intf_config_hash: dict[str, str] = {}
webhook_last_sent = {}
current_alert_rules = []
current_alert_rules_loaded_at = 0.0
current_alert_rules_by_tenant: dict[str, tuple[float, list[dict[str, Any]]]] = {}
ALERT_RULE_CACHE_TTL_SECONDS = 15.0
alert_device_tag_ids_cache: dict[str, tuple[float, set[str]]] = {}
ALERT_DEVICE_TAG_CACHE_TTL_SECONDS = 15.0
alert_site_name_cache: dict[str, tuple[float, str]] = {}
ALERT_SITE_NAME_CACHE_TTL_SECONDS = 60.0
role_poll_profiles = {
    'core': {
        'interface': 1,
        'info': 10,
        'protocol': 2,
    },
    'distribution': {
        'interface': 1,
        'info': 10,
        'protocol': 5,
    },
    'access': {
        'interface': 1,
        'info': 10,
        'protocol': 10,
    },
    'default': {
        'interface': 1,
        'info': 10,
        'protocol': 5,
    }
}
FLAP_WINDOW_SECS = 600
FLAP_THRESHOLD = 4
protocol_aggregate_threshold = 3
protocol_aggregate_sample_size = 3
monitor_concurrency = 20 if sys.platform != "win32" else 2
_sem = None
def _get_semaphore():
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(monitor_concurrency)
    return _sem
def _init_telemetry_state():
    global current_alert_rules
    from services import alert_rule_service
    try:
        _open_rows = _db_quick("SELECT dedupe_key, created_at FROM alert_events WHERE resolved_at IS NULL", fetchall=True)
        if _open_rows:
            for _row in _open_rows:
                _ts_raw = _row["created_at"]
                try:
                    from datetime import datetime
                    _dt = datetime.fromisoformat(_ts_raw).astimezone(_CST)
                    _ts_local = _dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    _ts_local = _ts_raw
                open_alerts[_row["dedupe_key"]] = _ts_local
    except Exception as e:
        pass
    try:
        _protocol_rows = _db_quick("SELECT metric_type, device_id, peer, object_name FROM protocol_peer_state", fetchall=True)
        for _row in _protocol_rows or []:
            _cache_key = (str(_row["metric_type"] or ""), str(_row["device_id"] or ""))
            protocol_peer_cache.setdefault(_cache_key, {})[str(_row["peer"] or "")] = str(_row["object_name"] or _row["peer"] or "")
    except Exception:
        pass
    _refresh_runtime_alert_rules(force=True)
    _resolve_open_unconfigured_snmp_alerts()


def _resolve_open_unconfigured_snmp_alerts() -> None:
    """Close legacy SNMP alarms that were opened only because credentials were absent."""
    try:
        rows = _db_quick(
            """
            SELECT dedupe_key, device_id, severity, title
            FROM alert_events
            WHERE resolved_at IS NULL
              AND dedupe_key LIKE 'snmp_unreachable:%'
              AND message LIKE '%凭据未配置%'
            """,
            fetchall=True,
        ) or []
    except Exception:
        logger.warning("Failed to load legacy unconfigured SNMP alerts", exc_info=True)
        return

    seen_keys: set[str] = set()
    resolved_count = 0
    for row in rows:
        dedupe_key = str(row['dedupe_key'] or '').strip()
        if not dedupe_key or dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        device_id = str(row['device_id'] or dedupe_key.partition(':')[2]).strip()
        if not device_id:
            continue
        rule = resolve_alert_rule('snmp_unreachable')
        try:
            set_alert_state(
                dedupe_key,
                False,
                resolved_alert_severity(rule, str(row['severity'] or 'major')),
                str(row['title'] or 'SNMP Unreachable'),
                'SNMP 凭据未配置，此设备不纳入 SNMP 可达性告警。',
                device_id,
                status='resolved',
                rule=rule,
                notify=False,
            )
            resolved_count += 1
        except Exception:
            logger.warning("Failed to resolve legacy SNMP alert %s", dedupe_key, exc_info=True)
    if resolved_count:
        logger.info(
            "[Alert] Resolved %d legacy SNMP alert(s) caused by missing credentials",
            resolved_count,
        )


def _refresh_runtime_alert_rules(
    tenant_id: str = 'tenant-default',
    *,
    force: bool = False,
) -> list[dict[str, Any]]:
    """Refresh enabled rules without making every SNMP metric query the DB.

    Alert rules are edited from the UI while the monitor worker stays alive.
    A short cache keeps the hot polling path cheap while ensuring a rule
    change reaches the next few collection cycles instead of requiring a
    process restart.  If the database is temporarily unavailable, retain the
    last known-good rule set so an incidental connection failure does not
    disable all alert evaluation.
    """
    global current_alert_rules, current_alert_rules_loaded_at
    tenant_id = str(tenant_id or 'tenant-default').strip() or 'tenant-default'
    now = _time.monotonic()
    cached_at, cached_rules = current_alert_rules_by_tenant.get(tenant_id, (0.0, []))
    if tenant_id == 'tenant-default' and not cached_at and current_alert_rules_loaded_at:
        cached_at, cached_rules = current_alert_rules_loaded_at, current_alert_rules
    if not force and cached_at and (now - cached_at) < ALERT_RULE_CACHE_TTL_SECONDS:
        return cached_rules
    try:
        refreshed = alert_rule_service.get_runtime_rules(tenant_id=tenant_id)
    except Exception:
        logger.warning(
            "[Alert] Runtime rule refresh failed for tenant %s; retaining its last known-good rules",
            tenant_id,
            exc_info=True,
        )
        current_alert_rules_by_tenant.setdefault(tenant_id, (now, cached_rules))
        if tenant_id == 'tenant-default':
            current_alert_rules_loaded_at = now
        return cached_rules
    current_alert_rules_by_tenant[tenant_id] = (now, refreshed)
    if tenant_id == 'tenant-default':
        current_alert_rules = refreshed
        current_alert_rules_loaded_at = now
    return refreshed


def _component_failure_state(value: Any) -> bool | None:
    """Normalize template/legacy fan and PSU values to failure/healthy/unknown.

    The typed SNMP collector returns ``True`` for healthy and ``False`` for
    failed status codes.  Older vendor collectors may still return labels.
    Unknown values are deliberately ignored by the alert evaluator so a
    missing or unsupported sensor cannot create a false failure or recovery.
    """
    if isinstance(value, bool):
        return not value
    normalized = str(value or '').strip().casefold()
    if normalized in {'fail', 'failed', 'failure', 'warning', 'down', 'offline', 'alarm', 'false', '0'}:
        return True
    if normalized in {'ok', 'normal', 'redundant', 'single', 'up', 'running', 'ready', 'true', '1'}:
        return False
    return None
def _get_alert_device_tag_ids(device_id: str) -> set[str] | None:
    normalized_device_id = str(device_id or '').strip()
    if not normalized_device_id:
        return None
    now = _time.monotonic()
    cached = alert_device_tag_ids_cache.get(normalized_device_id)
    if cached and cached[0] > now:
        return set(cached[1])
    conn = None
    try:
        conn = get_db_connection()
        tags = tag_service.get_device_tags(conn, normalized_device_id)
        tag_ids = {str(tag.get('id') or '').strip() for tag in tags if str(tag.get('id') or '').strip()}
        if len(alert_device_tag_ids_cache) > 5000:
            expired_ids = [key for key, (expires_at, _) in alert_device_tag_ids_cache.items() if expires_at <= now]
            for key in expired_ids:
                alert_device_tag_ids_cache.pop(key, None)
        alert_device_tag_ids_cache[normalized_device_id] = (
            now + ALERT_DEVICE_TAG_CACHE_TTL_SECONDS,
            tag_ids,
        )
        return set(tag_ids)
    except Exception:
        logger.warning('[Alert] Failed to load device tags for alert scope matching', exc_info=True)
        return None
    finally:
        if conn is not None:
            conn.close()


def _canonical_alert_site(device: dict[str, Any]) -> str:
    for field in ('site_name', 'site_code'):
        value = str(device.get(field) or '').strip()
        if value:
            return value
    raw_site = str(device.get('site') or '').strip()
    if raw_site and not _re.fullmatch(r'site-[a-z0-9]+', raw_site, flags=_re.IGNORECASE):
        return raw_site
    site_id = str(device.get('site_id') or raw_site).strip()
    if not site_id:
        return ''
    now = _time.monotonic()
    cached = alert_site_name_cache.get(site_id)
    if cached and cached[0] > now:
        return cached[1]
    try:
        site_row = _db_quick(
            "SELECT site_name, site_code FROM sites WHERE id = ?",
            (site_id,),
            fetch=True,
        )
        site_data = _as_dict(site_row) if site_row is not None else {}
        site_name = str(site_data.get('site_name') or site_data.get('site_code') or '').strip()
        if len(alert_site_name_cache) > 5000:
            expired_ids = [key for key, (expires_at, _) in alert_site_name_cache.items() if expires_at <= now]
            for key in expired_ids:
                alert_site_name_cache.pop(key, None)
        alert_site_name_cache[site_id] = (now + ALERT_SITE_NAME_CACHE_TTL_SECONDS, site_name)
        return site_name
    except Exception:
        logger.warning('[Alert] Failed to resolve the canonical site for alert scope matching', exc_info=True)
        return ''


def resolve_alert_rule(metric_type: str, *, device_row=None, ip_address: str = '', interface_name: str | None = None):
    device = _as_dict(device_row) if device_row is not None else {}
    role = str(device.get('role') or '')
    category = str(device.get('category') or device.get('device_category') or '')
    if not category:
        category = 'Server' if 'server' in role.casefold() else 'Network'
    context = {
        'tenant_id': str(device.get('tenant_id') or 'tenant-default'),
        'device_id': device.get('id') or '',
        'hostname': device.get('hostname') or '',
        'ip_address': ip_address or device.get('ip_address') or '',
        'site': _canonical_alert_site(device),
        'role': role,
        'category': category,
        'device_category': device.get('device_category') or '',
        'platform': device.get('platform') or '',
        'interface_name': interface_name or '',
    }
    rules = _refresh_runtime_alert_rules(context['tenant_id'])
    if any(str(rule.get('scope_type') or '') == 'tag' for rule in rules):
        context['tag_ids'] = _get_alert_device_tag_ids(str(context['device_id'] or ''))
    return alert_rule_service.select_rule(rules, metric_type, context)

_INTERFACE_UNSUPPORTED_LAST_RECORDED: dict[str, float] = {}


def _interface_unsupported_record_due(device_id: str) -> bool:
    """Review #18: ``INTERFACE_UNSUPPORTED_RECORD_INTERVAL_SECONDS`` (default 3600)."""
    import time as _t

    try:
        interval = max(60.0, float(os.environ.get("INTERFACE_UNSUPPORTED_RECORD_INTERVAL_SECONDS", "3600")))
    except (TypeError, ValueError):
        interval = 3600.0
    now = _t.monotonic()
    key = str(device_id or "")
    last = _INTERFACE_UNSUPPORTED_LAST_RECORDED.get(key)
    if last is not None and now - last < interval:
        return False
    _INTERFACE_UNSUPPORTED_LAST_RECORDED[key] = now
    return True


def metric_type_from_dedupe_key(dedupe_key: str) -> str | None:
    if dedupe_key.startswith('cpu_high:'):
        return 'cpu'
    if dedupe_key.startswith('mem_high:'):
        return 'memory'
    if dedupe_key.startswith('if_util:'):
        return 'interface_util'
    if dedupe_key.startswith('temp_high:'):
        return 'temperature_high'
    if dedupe_key.startswith('snmp_unreachable:'):
        return 'snmp_unreachable'
    if dedupe_key.startswith('dev_offline:'):
        return 'ping_unreachable'
    if dedupe_key.startswith('lldp_neighbor_lost:'):
        return 'lldp_neighbor_lost'
    if dedupe_key.startswith('fan_failure:'):
        return 'fan_failure'
    if dedupe_key.startswith('psu_failure:'):
        return 'power_supply_failure'
    if dedupe_key.startswith('if_error_rate:'):
        return 'interface_error_rate_high'
    if dedupe_key.startswith('if_flap:'):
        return 'interface_flap'
    if dedupe_key.startswith('bgp_neighbor_down:'):
        return 'bgp_neighbor_down'
    if dedupe_key.startswith('ospf_neighbor_down:'):
        return 'ospf_neighbor_down'
    if dedupe_key.startswith('bfd_session_down:'):
        return 'bfd_session_down'
    if dedupe_key.startswith('interconnect_down:'):
        return 'interconnect_down'
    if dedupe_key.startswith('if_down:'):
        return 'interface_down'
    return None

def _device_role_bucket(device_row: dict) -> str:
    role_haystack = ' '.join(
        str(device_row.get(field) or '').strip().lower()
        for field in ('role', 'hostname', 'platform', 'site')
    )
    if any(token in role_haystack for token in ('core', 'border', 'edge', 'spine')):
        return 'core'
    if any(token in role_haystack for token in ('distribution', 'dist', 'aggregation', 'agg', 'leaf')):
        return 'distribution'
    if any(token in role_haystack for token in ('access', 'l2')):
        return 'access'
    return 'default'

def _device_poll_profile(device_row: dict) -> dict[str, int]:
    return role_poll_profiles.get(_device_role_bucket(device_row), role_poll_profiles['default'])

def _should_collect(cycle_tick: int, every_cycles: int) -> bool:
    return every_cycles <= 1 or cycle_tick % every_cycles == 0

def _is_protocol_peer_alert_key(dedupe_key: str) -> bool:
    return any(dedupe_key.startswith(f'{metric}:') for metric in ('bgp_neighbor_down', 'ospf_neighbor_down', 'bfd_session_down')) and ':summary:' not in dedupe_key and ':flap:' not in dedupe_key

def _protocol_metric_label(metric_type: str) -> str:
    return {
        'bgp_neighbor_down': 'BGP 邻居',
        'ospf_neighbor_down': 'OSPF 邻居',
        'bfd_session_down': 'BFD 会话',
    }.get(metric_type, metric_type)

def _protocol_transition_notify_allowed(dedupe_key: str) -> bool:
    if not _is_protocol_peer_alert_key(dedupe_key):
        return True
    now_ts = datetime.now(timezone.utc).timestamp()
    suppressed_until = protocol_notify_suppressed_until.get(dedupe_key, 0)
    history = [ts for ts in protocol_transition_history.get(dedupe_key, []) if now_ts - ts <= protocol_flap_window_secs]
    history.append(now_ts)
    protocol_transition_history[dedupe_key] = history
    if len(history) >= protocol_flap_threshold:
        next_until = now_ts + protocol_flap_silence_secs
        protocol_notify_suppressed_until[dedupe_key] = max(suppressed_until, next_until)
        logger.warning(
            f"[Protocol Monitor] Suppressing notifications for {dedupe_key} until {datetime.fromtimestamp(protocol_notify_suppressed_until[dedupe_key], timezone.utc).isoformat()} due to frequent state changes"
        )
        return False
    return suppressed_until <= now_ts

def _is_protocol_notification_suppressed(dedupe_key: str) -> bool:
    return protocol_notify_suppressed_until.get(dedupe_key, 0) > datetime.now(timezone.utc).timestamp()

def load_topology_ports(device_id: str) -> set[str]:
    rows = _db_quick(
        '''
                    SELECT source_device_id, target_device_id, source_port_normalized, target_port_normalized
        FROM topology_links
        WHERE (source_device_id = ? OR target_device_id = ?)
          AND COALESCE(is_inferred, 0) = 0
        ''',
        (device_id, device_id),
        fetchall=True,
    ) or []
    ports: set[str] = set()
    for row in rows:
        source_port = str(row['source_port_normalized'] or '').strip().lower()
        target_port = str(row['target_port_normalized'] or '').strip().lower()
        if str(row['source_device_id'] or '') == device_id and source_port:
            ports.add(source_port)
        if str(row['target_device_id'] or '') == device_id and target_port:
            ports.add(target_port)
    return ports

def load_persisted_interface_statuses(device_id: str) -> dict[str, str]:
    rows = _db_quick(
        '''
        SELECT latest.interface_name, latest.status
        FROM interface_telemetry_raw AS latest
        JOIN (
            SELECT interface_name, MAX(ts) AS max_ts
            FROM interface_telemetry_raw
            WHERE device_id = ?
            GROUP BY interface_name
        ) AS snapshot
          ON latest.interface_name = snapshot.interface_name
         AND latest.ts = snapshot.max_ts
        WHERE latest.device_id = ?
        ''',
        (device_id, device_id),
        fetchall=True,
    ) or []
    return {
        str(row['interface_name'] or ''): str(row['status'] or '').lower()
        for row in rows
        if str(row['interface_name'] or '').strip()
    }

def persist_protocol_peer_state(metric_type: str, device_id: str, peers: dict[str, str]):
    connection = get_db_connection()
    try:
        connection.execute(
            "DELETE FROM protocol_peer_state WHERE metric_type = ? AND device_id = ?",
            (metric_type, device_id),
        )
        if peers:
            now_iso = _utc_now_iso()
            connection.executemany(
                '''
                INSERT INTO protocol_peer_state (metric_type, device_id, peer, object_name, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ''',
                [
                    (metric_type, device_id, peer, object_name, now_iso)
                    for peer, object_name in peers.items()
                ],
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def sync_lldp_neighbor_alerts():
    links = _db_quick(
        '''
        SELECT l.*, s.status AS source_status, t.status AS target_status,
               s.tenant_id AS source_tenant_id
        FROM topology_links l
        JOIN devices s ON l.source_device_id = s.id
        JOIN devices t ON l.target_device_id = t.id
        ''',
        fetchall=True,
    ) or []
    active_keys: set[str] = set()

    def link_alert_updates():
        for row in links:
            link = dict(row)
            dedupe_key = f"lldp_neighbor_lost:{link.get('link_key') or link.get('id')}"
            active_keys.add(dedupe_key)
            source_online = str(link.get('source_status') or '').lower() == 'online'
            target_online = str(link.get('target_status') or '').lower() == 'online'
            is_lost = str(link.get('status') or '').lower() == 'stale' and source_online and target_online
            interface_name = f"{link.get('source_port_normalized') or link.get('source_port') or ''}->{link.get('target_port_normalized') or link.get('target_port') or ''}"
            rule = resolve_alert_rule(
                'lldp_neighbor_lost',
                device_row={
                    'id': link.get('source_device_id'),
                    'hostname': link.get('source_hostname') or '',
                    'site': '',
                    'ip_address': '',
                    'tenant_id': link.get('source_tenant_id'),
                },
                ip_address='',
                interface_name=interface_name,
            )
            yield {
                "args": (
                    dedupe_key,
                    is_lost,
                    (rule or {}).get('severity', 'major'),
                    'LLDP Neighbor Lost',
                    (
                        f"链路 {link.get('source_hostname') or link.get('source_device_id')}:{link.get('source_port')} -> {link.get('target_hostname') or link.get('target_device_id')}:{link.get('target_port')} 未在最新邻居发现中出现"
                        if is_lost else
                        f"链路 {link.get('source_hostname') or link.get('source_device_id')}:{link.get('source_port')} -> {link.get('target_hostname') or link.get('target_device_id')}:{link.get('target_port')} 已重新被邻居发现"
                    ),
                    str(link.get('source_device_id') or ''),
                    interface_name,
                ),
                "kwargs": {
                    "ip_address": '',
                    "status": 'active' if is_lost else 'resolved',
                    "rule": rule,
                },
            }

    _set_alert_states_batched(link_alert_updates())

    def missing_link_alert_updates():
        for dedupe_key in list(open_alerts.keys()):
            if dedupe_key.startswith('lldp_neighbor_lost:') and dedupe_key not in active_keys:
                yield {
                    "args": (
                        dedupe_key, False, 'major', 'LLDP Neighbor Lost',
                        'LLDP 邻居关系已恢复', '', None,
                    ),
                    "kwargs": {"status": 'resolved'},
                }

    _set_alert_states_batched(missing_link_alert_updates())

def _normalize_protocol_text(value) -> str:
    return str(value or '').strip().lower()

def _record_value(record: dict, exact_keys: tuple[str, ...], fuzzy_tokens: tuple[str, ...] = ()) -> str:
    lowered = {str(key).lower(): value for key, value in (record or {}).items()}
    for key in exact_keys:
        if key in lowered and str(lowered[key]).strip():
            return str(lowered[key]).strip()
    if fuzzy_tokens:
        for key, value in lowered.items():
            if any(token in key for token in fuzzy_tokens) and str(value).strip():
                return str(value).strip()
    return ''

def _protocol_state_display(metric_type: str, record: dict) -> str:
    if metric_type == 'bgp_neighbor_down':
        raw_state = _record_value(record, ('state_pfxrcd', 'state', 'status', 'session_state'), ('state', 'status'))
        normalized = _normalize_protocol_text(raw_state)
        if normalized.isdigit():
            return f"Established/Prefix={raw_state}"
        return raw_state or 'unknown'
    if metric_type == 'ospf_neighbor_down':
        return _record_value(record, ('state', 'adj_state', 'adjacency_state', 'status'), ('state', 'status')) or 'unknown'
    return _record_value(record, ('state', 'status', 'session_state'), ('state', 'status')) or 'unknown'

def _bgp_peer_state(record: dict) -> tuple[str, bool | None]:
    peer = _record_value(record, ('neighbor', 'peer', 'peer_ip', 'neighbor_ip', 'remote_addr', 'remote_ip'), ('neighbor', 'peer', 'remote'))
    state = _record_value(record, ('state_pfxrcd', 'state', 'status', 'session_state'), ('state', 'status'))
    normalized_state = _normalize_protocol_text(state)
    if not peer or not normalized_state:
        return peer, None
    if normalized_state.isdigit() or 'established' in normalized_state or normalized_state == 'up':
        return peer, False
    down_tokens = ('idle', 'active', 'connect', 'down', 'opensent', 'openconfirm', 'admin')
    if any(token in normalized_state for token in down_tokens):
        return peer, True
    return peer, None

def _ospf_peer_state(record: dict) -> tuple[str, bool | None]:
    peer = _record_value(record, ('neighbor_id', 'neighbor', 'router_id', 'address', 'ip_address'), ('neighbor', 'router', 'address'))
    state = _record_value(record, ('state', 'adj_state', 'adjacency_state', 'status'), ('state', 'status'))
    normalized_state = _normalize_protocol_text(state).replace('-', '_').replace(' ', '_')
    if not peer or not normalized_state:
        return peer, None
    if 'full' in normalized_state or normalized_state in {'two_way', 'twoway', '2way'}:
        return peer, False
    down_tokens = ('down', 'init', 'exstart', 'exchange_start', 'exchange', 'attempt', 'loading')
    if any(token in normalized_state for token in down_tokens):
        return peer, True
    return peer, None

def _bfd_peer_state(record: dict) -> tuple[str, str, bool | None]:
    peer = _record_value(
        record,
        ('neighbor_addr', 'neighbor_address', 'peer', 'neighbor', 'peer_ip', 'neighbor_ip', 'address', 'dest_addr', 'remote_addr'),
        ('neighbor', 'peer', 'address', 'remote'),
    )
    interface_name = _record_value(record, ('interface', 'intf', 'local_interface'), ('interface', 'intf'))
    state = _record_value(record, ('state', 'status', 'session_state'), ('state', 'status'))
    normalized_state = _normalize_protocol_text(state)
    if not peer or not normalized_state:
        return peer, interface_name, None
    if normalized_state == 'up':
        return peer, interface_name, False
    down_tokens = ('down', 'admindown', 'admin-down', 'init', 'fail', 'failed')
    if any(token in normalized_state for token in down_tokens):
        return peer, interface_name, True
    return peer, interface_name, None

async def _collect_protocol_neighbor_alerts(
    device_row: dict,
    ip_address: str,
    *,
    collected_snapshots: dict[str, list[dict[str, Any]]] | None = None,
):
    from services.routing_neighbor_service import collect_device_routing_neighbors_snmp
    from services.snmp_bfd_service import collect_device_bfd_sessions_snmp

    categories = {
        protocol: {'success': True, 'records': records}
        for protocol, records in (collected_snapshots or {}).items()
        if protocol in {'bgp', 'ospf', 'bfd'} and isinstance(records, list)
        and (records or protocol == 'ospf')
    }
    if collected_snapshots is None and is_snmp_collection_enabled(device_row):
        for protocol in ('bgp', 'bfd'):
            if not should_collect(device_row, protocol):
                continue
            try:
                if protocol == 'bfd':
                    snapshot = await asyncio.to_thread(collect_device_bfd_sessions_snmp, device_row)
                else:
                    snapshot = await asyncio.to_thread(collect_device_routing_neighbors_snmp, device_row, protocol)
            except Exception as exc:
                logger.info(
                    "SNMP %s alert collection failed for device %s (%s)",
                    protocol, device_row['id'], type(exc).__name__,
                )
                await asyncio.to_thread(
                    record_collection_result, device_row['id'], f'snmp_{protocol}',
                    status='failed', transport='snmp', source='snmp',
                    error_code='protocol_snapshot_unavailable',
                    error_message='SNMP session table could not be collected',
                )
                continue
            records = snapshot['records']
            await asyncio.to_thread(
                record_collection_result, device_row['id'], f'snmp_{protocol}',
                status=snapshot['status'], transport='snmp', source='snmp',
                coverage_total=len(records), coverage_supported=len(records),
            )
            if records:
                categories[protocol] = {'success': True, 'records': records}

    if not categories:
        return
    def _sync_protocol_category(metric_type: str, category_key: str, title: str):
        category = categories.get(category_key, {})
        if not category or not bool(category.get('success')):
            return

        previous_peers = protocol_peer_cache.get((metric_type, device_row['id']), {})
        current_peers: dict[str, str] = {}
        peer_events: list[dict] = []
        records = category.get('records') or []

        for record in records:
            if not isinstance(record, dict):
                continue

            if metric_type == 'bgp_neighbor_down':
                peer, is_down = _bgp_peer_state(record)
                object_name = peer
            elif metric_type == 'ospf_neighbor_down':
                peer, is_down = _ospf_peer_state(record)
                object_name = peer
            else:
                peer, interface_name, is_down = _bfd_peer_state(record)
                object_name = interface_name or peer

            if not peer:
                continue

            peer_key = str(record.get('peer_key') or peer)
            current_peers[peer_key] = object_name or peer
            if is_down is None:
                continue

            state_display = _protocol_state_display(metric_type, record)
            if metric_type == 'bgp_neighbor_down':
                active_message = f"BGP 邻居 {peer} 状态由 UP 变为 DOWN（当前状态: {state_display}）"
                resolved_message = f"BGP 邻居 {peer} 状态由 DOWN 恢复为 UP（当前状态: {state_display}）"
            elif metric_type == 'ospf_neighbor_down':
                active_message = f"OSPF 邻居 {peer} 状态由 UP 变为 DOWN（当前状态: {state_display}）"
                resolved_message = f"OSPF 邻居 {peer} 状态由 DOWN 恢复为 UP（当前状态: {state_display}）"
            else:
                suffix = f" ({interface_name})" if interface_name else ''
                active_message = f"BFD 会话 {peer}{suffix} 状态由 UP 变为 DOWN（当前状态: {state_display}）"
                resolved_message = f"BFD 会话 {peer}{suffix} 状态由 DOWN 恢复为 UP（当前状态: {state_display}）"

            peer_events.append({
                'dedupe_key': f"{metric_type}:{device_row['id']}:{peer_key}",
                'peer': peer_key,
                'object_name': current_peers[peer_key],
                'is_down': bool(is_down),
                'message': active_message if is_down else resolved_message,
            })

        # A missing SNMP row does not establish a BGP/BFD state transition.
        if metric_type == 'ospf_neighbor_down':
            for peer, object_name in previous_peers.items():
                if peer in current_peers:
                    continue
                peer_events.append({
                    'dedupe_key': f"{metric_type}:{device_row['id']}:{peer}",
                    'peer': peer,
                    'object_name': object_name,
                    'is_down': True,
                    'message': f"OSPF 邻居 {peer} 上一轮为 UP，本轮未采集到，按 DOWN 处理",
                })

        down_peers = [str(event['peer']) for event in peer_events if event['is_down']]
        if metric_type != 'ospf_neighbor_down':
            # Keep already active sessions in the summary until SNMP supplies
            # a state for them again. A missing row creates no peer event.
            for peer, object_name in previous_peers.items():
                if peer not in current_peers and f"{metric_type}:{device_row['id']}:{peer}" in open_alerts:
                    current_peers[peer] = object_name
                    down_peers.append(peer)
        aggregate_active = len(down_peers) >= protocol_aggregate_threshold

        def peer_alert_updates():
            for event in peer_events:
                rule = resolve_alert_rule(
                    metric_type,
                    device_row=device_row,
                    ip_address=ip_address,
                    interface_name=event['object_name'],
                )
                if not rule:
                    continue
                yield {
                    "args": (
                        event['dedupe_key'],
                        event['is_down'],
                        rule.get('severity', 'critical'),
                        title,
                        event['message'],
                        device_row['id'],
                        event['object_name'],
                    ),
                    "kwargs": {
                        "ip_address": ip_address,
                        "status": 'active' if event['is_down'] else 'resolved',
                        "rule": rule,
                        "notify": not aggregate_active,
                    },
                }

        _set_alert_states_batched(peer_alert_updates())
        persist_protocol_peer_state(metric_type, device_row['id'], current_peers)
        protocol_peer_cache[(metric_type, device_row['id'])] = current_peers
        _sync_protocol_aggregate_alert(metric_type, title, device_row, ip_address, down_peers)
        flapping_peers = [peer for peer in down_peers if _is_protocol_notification_suppressed(f"{metric_type}:{device_row['id']}:{peer}")]
        _sync_protocol_flap_alert(metric_type, title, device_row, ip_address, flapping_peers)

    await _run_monitoring_sync_work(_sync_protocol_category, 'bgp_neighbor_down', 'bgp', 'BGP Neighbor Down')
    await _run_monitoring_sync_work(_sync_protocol_category, 'ospf_neighbor_down', 'ospf', 'OSPF Neighbor Down')
    await _run_monitoring_sync_work(_sync_protocol_category, 'bfd_session_down', 'bfd', 'BFD Session Down')

def _set_protocol_alerts_for_device_offline(device_row: dict, ip_address: str):
    metric_titles = {
        'ospf_neighbor_down': 'OSPF Neighbor Down',
    }
    for metric_type, title in metric_titles.items():
        peer_map = protocol_peer_cache.get((metric_type, device_row['id']), {})
        down_peers: list[str] = []
        if peer_map:
            logger.info(
                f"[Protocol Monitor] Device {ip_address} offline, marking {len(peer_map)} {metric_type} peer(s) as down"
            )
        aggregate_active = len(peer_map) >= protocol_aggregate_threshold

        def peer_alert_updates():
            for peer, object_name in peer_map.items():
                rule = resolve_alert_rule(
                    metric_type,
                    device_row=device_row,
                    ip_address=ip_address,
                    interface_name=object_name,
                )
                if not rule:
                    continue
                down_peers.append(peer)
                message = f"设备离线，OSPF 邻居 {peer} 上一轮为 UP，现按 DOWN 处理"
                yield {
                    "args": (
                        f"{metric_type}:{device_row['id']}:{peer}",
                        True,
                        rule.get('severity', 'critical'),
                        title,
                        message,
                        device_row['id'],
                        object_name,
                    ),
                    "kwargs": {
                        "ip_address": ip_address,
                        "status": 'active',
                        "rule": rule,
                        "notify": not aggregate_active,
                    },
                }

        _set_alert_states_batched(peer_alert_updates())
        _sync_protocol_aggregate_alert(metric_type, title, device_row, ip_address, down_peers)
        _sync_protocol_flap_alert(metric_type, title, device_row, ip_address, [])

def maybe_notify_webhook(dedupe_key: str, severity: str, title: str, message: str,
                           created_at: str, ip_address: str = '', object_name: str = '',
                           status: str = 'active', last_occurrence: str = '',
                           duration_seconds=None, impact_window=None, alert_count=None,
                           reopened_after_maintenance: bool = False,
                           rule: dict | None = None,
                           alert_id: str | None = None,
                           device_id: str = '',
                           connection=None):
    # A development/test launcher must not replay existing alert state into a
    # real webhook while bootstrapping the background monitor. Keep this guard
    # before throttling state changes so opting back in does not inherit a
    # stale suppression window from a disabled run.
    if not notification_service.automatic_notifications_enabled():
        logger.debug("[Alert] Automatic notification dispatch disabled by runtime policy")
        return False

    now_ts = datetime.now(timezone.utc)
    repeat_window_seconds = max(0, int((rule or {}).get('notification_repeat_window_seconds', 120) or 0))
    if status == 'active' and not bool((rule or {}).get('notify_on_active', True)):
        return False
    if status == 'resolved' and not bool((rule or {}).get('notify_on_recovery', True)):
        if connection is None:
            webhook_last_sent.pop(dedupe_key, None)
        return False
    if reopened_after_maintenance and not bool((rule or {}).get('notify_on_reopen_after_maintenance', True)):
        return False
    # 恢复通知不受节流限制，且清除节流记录（为下次触发做准备）
    if status == 'resolved':
        webhook_last_sent.pop(dedupe_key, None)
    else:
        last_ts = webhook_last_sent.get(dedupe_key)
        if last_ts and repeat_window_seconds > 0 and (now_ts - last_ts).total_seconds() < repeat_window_seconds:
            return False

    alert_info = {
        'title':            title,
        'object_name':      object_name or dedupe_key,
        'ip_address':       ip_address,
        'status':           status,
        'severity':         severity,
        'message':          message,
        'first_occurrence': created_at,
        'last_occurrence':  last_occurrence or created_at,
        'alert_id':         alert_id or '',
        'event_kind':       'reopened' if reopened_after_maintenance else 'resolved' if status == 'resolved' else 'active',
        'rule_id':          str((rule or {}).get('id') or ''),
        'destination_key':  dedupe_key,
    }
    if duration_seconds is not None:
        alert_info['duration_seconds'] = duration_seconds
    if impact_window is not None:
        alert_info['impact_window'] = impact_window
    if alert_count is not None:
        alert_info['alert_count'] = alert_count

    tenant_id = 'tenant-default'
    try:
        tenant_row = _db_quick(
            "SELECT COALESCE(tenant_id, 'tenant-default') AS tenant_id FROM devices WHERE id = ?",
            (device_id,), fetch=True, connection=connection,
        )
        tenant_id = str(tenant_row['tenant_id'] or 'tenant-default') if tenant_row else tenant_id
    except Exception:
        logger.warning('[Alert] Unable to resolve tenant for notification %s', dedupe_key)
    alert_info['tenant_id'] = tenant_id

    from services.monitoring_notification_outbox_service import enqueue_alert_delivery
    transaction_arg = {'connection': connection} if connection is not None else {}

    configured_channels = (rule or {}).get('notification_channels')
    if isinstance(configured_channels, str):
        try:
            configured_channels = json.loads(configured_channels)
        except (TypeError, ValueError):
            configured_channels = [part.strip() for part in configured_channels.split(',') if part.strip()]
    if not isinstance(configured_channels, (list, tuple, set)) or not configured_channels:
        configured_channels = ['workspace']
    channels = []
    for channel in configured_channels:
        normalized_channel = str(channel or '').strip().lower()
        if normalized_channel and normalized_channel not in channels:
            channels.append(normalized_channel)

    event_kind = str(alert_info['event_kind'])
    common_payload = {**alert_info, 'lang': 'zh'}
    rule_group_names = (rule or {}).get('notification_group_names')
    if rule_group_names is not None:
        common_payload['notification_group_names'] = rule_group_names

    # Keep the legacy .env webhook attached to workspace rules. An explicit
    # channel policy can opt into global_webhook independently.
    enqueued = False
    if 'workspace' in channels and (settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip():
        plain = (
            f"[{severity.upper()}] {title}\n"
            f"对象: {object_name}  IP: {ip_address}\n"
            f"{message}\n"
            f"时间: {created_at}"
        )
        payload = {
            "msgtype": "text",
            "text": {"content": plain},
            **{
                key: value for key, value in common_payload.items()
                if key != 'notification_group_names'
            },
        }
        enqueue_alert_delivery(
            delivery_key=f"{dedupe_key}:global_webhook:{event_kind}:{created_at}",
            channel='global_webhook',
            payload=payload,
            **transaction_arg,
        )
        enqueued = True

    for channel in channels:
        if channel == 'global_webhook' and not (settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip():
            continue
        if channel not in {'workspace', 'feishu', 'dingtalk', 'wechat', 'email', 'global_webhook'}:
            continue
        channel_payload = common_payload
        if channel == 'global_webhook':
            channel_payload = {
                key: value for key, value in common_payload.items()
                if key != 'notification_group_names'
            }
        enqueue_alert_delivery(
            delivery_key=f"{dedupe_key}:{channel}:{event_kind}:{created_at}",
            channel=channel,
            payload=channel_payload,
            **transaction_arg,
        )
        enqueued = True

    if enqueued and connection is None:
        if status == 'resolved':
            webhook_last_sent.pop(dedupe_key, None)
        else:
            webhook_last_sent[dedupe_key] = now_ts
    return enqueued

def set_alert_state(dedupe_key: str, is_active: bool, severity: str, title: str, message: str,
                     device_id: str, interface_name: str | None = None,
                     ip_address: str = '', status: str = '', rule: dict | None = None,
                     notify: bool = True, source: str = 'network_monitor'):
    alert_rule = rule or {}
    connection = _alert_state_batch_connection.get()
    owns_connection = connection is None
    if owns_connection:
        connection = get_db_connection()
    previous_protocol_history = copy.deepcopy(protocol_transition_history.get(dedupe_key))
    previous_suppressed_until = protocol_notify_suppressed_until.get(dedupe_key)
    opened_at = None
    alert_id = None
    resolved = False
    notification_queued = False
    try:
        currently_open = open_alerts.get(dedupe_key)
        if source == 'config_backup' and device_id:
            # Overlapping backup batches can finish together. Lock their device
            # row on PostgreSQL and refresh the durable alert projection while
            # holding that lock, so this lifecycle cannot create two active
            # events for the same device when the process cache is stale.
            from database.core import _USE_PG

            if _USE_PG:
                _db_quick(
                    'SELECT id FROM devices WHERE id = ? FOR UPDATE',
                    (device_id,), fetch=True, connection=connection,
                )
            existing = _db_quick(
                'SELECT created_at FROM alert_events WHERE dedupe_key = ? AND resolved_at IS NULL '
                'ORDER BY created_at ASC LIMIT 1',
                (dedupe_key,), fetch=True, connection=connection,
            )
            currently_open = str(existing['created_at'] or '') if existing else None
            if currently_open:
                open_alerts[dedupe_key] = currently_open
            else:
                open_alerts.pop(dedupe_key, None)
        else:
            # Review #33: the process cache can drift (other processes, lost
            # updates between threads). Always decide from the lifecycle row
            # read in the same transaction; the cache only mirrors it.
            cached_open = currently_open
            existing = _db_quick(
                "SELECT created_at FROM alert_events WHERE dedupe_key = ? AND resolved_at IS NULL ORDER BY created_at ASC LIMIT 1",
                (dedupe_key,), fetch=True, connection=connection,
            )
            if existing:
                currently_open = cached_open or str(existing['created_at'] or '')
            else:
                currently_open = None
                if cached_open is not None:
                    open_alerts.pop(dedupe_key, None)

        cached_state = alert_transition_states.get(dedupe_key)
        transition_state_row = copy.deepcopy(cached_state) if cached_state is not None else _load_alert_transition_state(
            dedupe_key, alert_rule, device_id, interface_name, connection=connection
        )
        transition = transition_state(
            transition_state_row,
            breached=bool(is_active),
            for_seconds=int(alert_rule.get('for_duration_seconds') or 0),
            recovery_threshold=int(alert_rule.get('recovery_threshold') or alert_rule.get('recover_after_count') or 1),
            recovery_seconds=int(alert_rule.get('recovery_duration_seconds') or 0),
        )
        _persist_alert_transition(
            dedupe_key, transition_state_row, alert_rule, device_id, interface_name,
            connection=connection,
        )

        # Raw observations remain available to the monitor; only the operator
        # alert projection waits for FOR/recovery hysteresis.
        if (is_active and not transition.emit and transition.state != 'ACTIVE') or (not is_active and not transition.emit):
            if owns_connection:
                connection.commit()
            alert_transition_states[dedupe_key] = transition_state_row
            if currently_open:
                open_alerts[dedupe_key] = currently_open
            return

        if is_active and not currently_open:
            tenant_row = _db_quick(
                "SELECT COALESCE(tenant_id, 'tenant-default') AS tenant_id FROM devices WHERE id = ?",
                (device_id,), fetch=True, connection=connection,
            ) if device_id else None
            alert_context = {
                'dedupe_key': dedupe_key,
                'severity': severity,
                'title': title,
                'message': message,
                'device_id': device_id,
                'interface_name': interface_name,
                'ip_address': ip_address,
                'tenant_id': str(tenant_row['tenant_id'] or 'tenant-default') if tenant_row else 'tenant-default',
            }
            if not owns_connection:
                maintenance_candidates = _alert_state_batch_maintenance_candidates.get()
                if maintenance_candidates is None:
                    maintenance_candidates = alert_maintenance_service.load_maintenance_window_candidates(connection)
                    _alert_state_batch_maintenance_candidates.set(maintenance_candidates)
                silence_candidates = _alert_state_batch_silence_candidates.get()
                if silence_candidates is None:
                    silence_candidates = load_active_silence_candidates(connection)
                    _alert_state_batch_silence_candidates.set(silence_candidates)
                maintenance_window = alert_maintenance_service.find_active_window_for_alert(
                    alert_context,
                    conn=connection,
                    candidate_windows=maintenance_candidates,
                )
                silence = find_active_silence_for_alert(
                    alert_context,
                    connection=connection,
                    candidates=silence_candidates,
                )
            else:
                maintenance_window = alert_maintenance_service.find_active_window_for_alert(
                    alert_context,
                    conn=connection,
                )
                silence = find_active_silence_for_alert(alert_context, connection=connection)
            workflow_status = 'suppressed' if maintenance_window else 'open'
            note = (
                f"Suppressed by maintenance window: {maintenance_window['name']}"
                if maintenance_window else
                f"Notification silenced: {silence['reason']}" if silence else ''
            )
            alert_id, created_at = _create_alert_event(
                dedupe_key, severity, title, message, device_id, interface_name,
                workflow_status=workflow_status,
                note=note,
                connection=connection,
                source=source,
            )
        if is_active and not currently_open and alert_id is None:
            # A concurrent writer opened this lifecycle first: keep its event and
            # do not record a second OPENED activity or notification.
            currently_open = created_at or currently_open
        elif is_active and not currently_open:
            _record_alert_activity(
                alert_id,
                'SUPPRESSED' if maintenance_window else 'SILENCED' if silence else 'OPENED',
                to_state=workflow_status,
                metadata={
                    "dedupe_key": dedupe_key,
                    "source": source,
                    "silence_id": silence.get('id') if silence else None,
                },
                connection=connection,
            )
            opened_at = created_at
            if not maintenance_window and not silence:
                object_name = interface_name if interface_name else dedupe_key
                if notify and _protocol_transition_notify_allowed(dedupe_key):
                    notification_queued = maybe_notify_webhook(
                        dedupe_key, severity, title, message,
                        created_at=created_at,
                        ip_address=ip_address,
                        object_name=object_name,
                        status=status or 'active',
                        last_occurrence=created_at,
                        rule=rule,
                        alert_id=alert_id,
                        device_id=device_id,
                        connection=connection,
                    )
        elif (not is_active) and currently_open:
            alert_row = _db_quick(
                "SELECT workflow_status FROM alert_events WHERE dedupe_key = ? AND resolved_at IS NULL ORDER BY created_at DESC LIMIT 1",
                (dedupe_key,), fetch=True, connection=connection,
            )
            resolved_alert_id = _resolve_alert_event(dedupe_key, connection=connection)
            _record_alert_activity(
                resolved_alert_id,
                'RESOLVED',
                from_state='open',
                to_state='resolved',
                metadata={"dedupe_key": dedupe_key, "resolve_type": "automatic_recovery"},
                connection=connection,
            )
            resolved = True
            if not (alert_row and str(alert_row['workflow_status'] or '').lower() == 'suppressed'):
                now_ts = _local_now_str()
                object_name = interface_name if interface_name else dedupe_key
                try:
                    duration_start = datetime.fromisoformat(currently_open)
                    duration_end = datetime.now()
                    duration_seconds = max(0, int((duration_end - duration_start).total_seconds()))
                except Exception:
                    duration_seconds = None
                impact_window = (
                    f"{currently_open.split(' ')[-1]} → {now_ts.split(' ')[-1]}"
                    if ' ' in currently_open and ' ' in now_ts else None
                )
                count_row = _db_quick(
                    "SELECT COUNT(*) AS cnt FROM alert_events WHERE dedupe_key = ?",
                    (dedupe_key,), fetch=True, connection=connection,
                )
                alert_count = count_row['cnt'] if count_row else None
                if notify and _protocol_transition_notify_allowed(dedupe_key):
                    notification_queued = maybe_notify_webhook(
                        dedupe_key, severity, title, message,
                        created_at=currently_open,
                        ip_address=ip_address,
                        object_name=object_name,
                        status='resolved',
                        last_occurrence=now_ts,
                        duration_seconds=duration_seconds,
                        impact_window=impact_window,
                        alert_count=alert_count,
                        rule=rule,
                        alert_id=resolved_alert_id,
                        device_id=device_id,
                        connection=connection,
                    )

        if owns_connection:
            connection.commit()
        alert_transition_states[dedupe_key] = transition_state_row
        if opened_at:
            open_alerts[dedupe_key] = opened_at
        elif resolved:
            open_alerts.pop(dedupe_key, None)
            webhook_last_sent.pop(dedupe_key, None)
        elif currently_open:
            open_alerts[dedupe_key] = currently_open
        if notification_queued and not resolved:
            webhook_last_sent[dedupe_key] = datetime.now(timezone.utc)
    except Exception:
        connection.rollback()
        if previous_protocol_history is None:
            protocol_transition_history.pop(dedupe_key, None)
        else:
            protocol_transition_history[dedupe_key] = previous_protocol_history
        if previous_suppressed_until is None:
            protocol_notify_suppressed_until.pop(dedupe_key, None)
        else:
            protocol_notify_suppressed_until[dedupe_key] = previous_suppressed_until
        raise
    finally:
        if owns_connection:
            connection.close()


async def _run_monitoring_sync_work(function, *args: Any, **kwargs: Any) -> Any:
    """Run blocking monitor persistence outside the loop and finish on cancellation."""
    write_task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(write_task)
    except asyncio.CancelledError:
        # A worker thread cannot be cancelled. Wait for its transaction to
        # finish before allowing this polling operation to be retried.
        try:
            await write_task
        except Exception as exc:
            logger.warning(
                "Alert state transaction failed while cancellation was pending (%s)",
                type(exc).__name__,
            )
        raise


async def _set_alert_state_off_loop(*args: Any, **kwargs: Any) -> None:
    """Run the synchronous PostgreSQL alert transaction outside an asyncio loop."""
    await _run_monitoring_sync_work(set_alert_state, *args, **kwargs)


def _snapshot_alert_process_state(dedupe_keys: list[str]) -> dict[str, dict[str, tuple[bool, Any]]]:
    state_maps = (
        ("open_alerts", open_alerts),
        ("alert_transition_states", alert_transition_states),
        ("protocol_transition_history", protocol_transition_history),
        ("protocol_notify_suppressed_until", protocol_notify_suppressed_until),
        ("webhook_last_sent", webhook_last_sent),
    )
    snapshots: dict[str, dict[str, tuple[bool, Any]]] = {}
    for dedupe_key in dedupe_keys:
        snapshots[dedupe_key] = {
            name: (dedupe_key in state_map, copy.deepcopy(state_map.get(dedupe_key)))
            for name, state_map in state_maps
        }
    return snapshots


def _restore_alert_process_state(snapshots: dict[str, dict[str, tuple[bool, Any]]]) -> None:
    state_maps = (
        ("open_alerts", open_alerts),
        ("alert_transition_states", alert_transition_states),
        ("protocol_transition_history", protocol_transition_history),
        ("protocol_notify_suppressed_until", protocol_notify_suppressed_until),
        ("webhook_last_sent", webhook_last_sent),
    )
    for dedupe_key, values in snapshots.items():
        for name, state_map in state_maps:
            existed, value = values[name]
            if existed:
                state_map[dedupe_key] = value
            else:
                state_map.pop(dedupe_key, None)


def _set_alert_states_batched(alert_updates) -> None:
    """Persist a bounded series of alert evaluations in shared transactions.

    Lifecycle rows, activity and delivery outbox writes are performed inline
    against the chunk connection. Hysteresis rows are upserted in one batch at
    the end of that same transaction, so they commit or roll back together.
    """
    updates = iter(alert_updates)
    while True:
        chunk = list(islice(updates, _ALERT_STATE_BATCH_SIZE))
        if not chunk:
            return

        dedupe_keys = list(dict.fromkeys(str(update["args"][0]) for update in chunk))
        snapshots = _snapshot_alert_process_state(dedupe_keys)
        connection = _LazyAlertBatchConnection()
        connection_token = _alert_state_batch_connection.set(connection)
        transition_rows: dict[tuple[str, str], tuple] = {}
        rows_token = _alert_state_batch_transition_rows.set(transition_rows)
        maintenance_token = _alert_state_batch_maintenance_candidates.set(None)
        silence_token = _alert_state_batch_silence_candidates.set(None)
        try:
            for update in chunk:
                set_alert_state(*update["args"], **update.get("kwargs", {}))
            if transition_rows:
                _upsert_alert_rule_state_batch(connection, list(transition_rows.values()))
            connection.commit()
        except Exception:
            connection.rollback()
            _restore_alert_process_state(snapshots)
            raise
        finally:
            _alert_state_batch_silence_candidates.reset(silence_token)
            _alert_state_batch_maintenance_candidates.reset(maintenance_token)
            _alert_state_batch_transition_rows.reset(rows_token)
            _alert_state_batch_connection.reset(connection_token)
            connection.close()


def _set_device_reachability_alert(device_row: dict, ip_address: str, *, reachable: bool) -> None:
    """Project device reachability through the configured ping alert rule.

    Keep the alert event even when no rule is configured, but only dispatch
    notifications when an enabled tenant rule matched this device.
    """
    device = _as_dict(device_row)
    device_id = str(device.get('id') or '')
    device_label = str(device.get('hostname') or ip_address or device_id)
    rule = resolve_alert_rule('ping_unreachable', device_row=device, ip_address=ip_address)
    active = not reachable
    set_alert_state(
        f"dev_offline:{device_id}",
        active,
        (rule or {}).get('severity', 'critical') if active else 'info',
        'Device Offline',
        f"{device_label} ({ip_address}) {'已恢复连接' if reachable else '网络可达性探测未响应'}",
        device_id,
        ip_address=ip_address,
        status='resolved' if reachable else 'active',
        rule=rule,
        notify=bool(rule),
    )

def _sync_protocol_aggregate_alert(metric_type: str, title: str, device_row: dict, ip_address: str, down_peers: list[str]):
    dedupe_key = f"{metric_type}:summary:{device_row['id']}"
    dev_label = device_row.get('hostname') or ip_address or device_row['id']
    sample = ', '.join(down_peers[:protocol_aggregate_sample_size])
    if len(down_peers) > protocol_aggregate_sample_size:
        sample = f"{sample} 等 {len(down_peers)} 个对象"
    message = (
        f"{dev_label} 当前 {_protocol_metric_label(metric_type)}异常 {len(down_peers)} 个：{sample}"
        if down_peers else
        f"{dev_label} {_protocol_metric_label(metric_type)}聚合告警已恢复"
    )
    rule = resolve_alert_rule(metric_type, device_row=device_row, ip_address=ip_address, interface_name=dev_label)
    set_alert_state(
        dedupe_key,
        len(down_peers) >= protocol_aggregate_threshold,
        (rule or {}).get('severity', 'critical'),
        f"{title} Summary",
        message,
        device_row['id'],
        dev_label,
        ip_address=ip_address,
        status='active' if len(down_peers) >= protocol_aggregate_threshold else 'resolved',
        rule=rule,
    )

def _sync_protocol_flap_alert(metric_type: str, title: str, device_row: dict, ip_address: str, flapping_peers: list[str]):
    dedupe_key = f"{metric_type}:flap:{device_row['id']}"
    dev_label = device_row.get('hostname') or ip_address or device_row['id']
    sample = ', '.join(flapping_peers[:protocol_aggregate_sample_size])
    if len(flapping_peers) > protocol_aggregate_sample_size:
        sample = f"{sample} 等 {len(flapping_peers)} 个对象"
    message = (
        f"{dev_label} 存在 {_protocol_metric_label(metric_type)}抖动对象 {len(flapping_peers)} 个，通知已进入抑制窗口：{sample}"
        if flapping_peers else
        f"{dev_label} {_protocol_metric_label(metric_type)}抖动抑制已解除"
    )
    rule = resolve_alert_rule(metric_type, device_row=device_row, ip_address=ip_address, interface_name=dev_label)
    set_alert_state(
        dedupe_key,
        bool(flapping_peers),
        (rule or {}).get('severity', 'major'),
        f"{title} Flapping",
        message,
        device_row['id'],
        dev_label,
        ip_address=ip_address,
        status='active' if flapping_peers else 'resolved',
        rule=rule,
    )

def resolved_alert_severity(rule: dict | None, fallback: str) -> str:
    configured = str((rule or {}).get('severity') or '').strip().lower()
    if configured:
        return configured
    normalized_fallback = str(fallback or '').strip().lower()
    return normalized_fallback or 'major'


async def _probe_device_reachability(ip_address: str, management_port: int = 22) -> tuple[bool, str]:
    """Treat a device as reachable when either ICMP or its management TCP port responds."""
    try:
        delay = await asyncio.to_thread(ping, ip_address, timeout=2)
        if delay is not None:
            return True, 'icmp'
    except Exception:
        pass

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip_address, int(management_port or 22)),
            timeout=2,
        )
        writer.close()
        await writer.wait_closed()
        return True, 'tcp'
    except Exception:
        return False, 'unreachable'


async def _probe_device_reachability_snmp_first(
    device: dict,
) -> tuple[bool, str, dict[str, Any] | None, bool]:
    """Use configured SNMP as positive reachability evidence, then fall back to ICMP/TCP.

    SNMP failures never mark a device offline by themselves. A failed or timed-out
    SNMP probe continues through the same bounded ICMP/management-port probes used
    for devices without SNMP credentials.
    """
    device = _as_dict(device)
    ip_address = str(device.get('ip_address') or '').strip()
    collector_credentials = None
    snmp_probe_attempted = False
    has_snmp_configuration = any(
        str(device.get(key) or '').strip()
        for key in ('snmp_credential_id', 'snmp_community', 'snmp_username', 'snmp_credential_type')
    )

    if has_snmp_configuration and is_snmp_collection_enabled(device):
        try:
            collector_credentials = await asyncio.to_thread(resolve_collector_credentials, device)
            snmp_credentials = collector_credentials.get('snmp') or {}
            if snmp_credentials.get('configured'):
                from services.snmp_service import SYS_UPTIME, _snmp_get, _snmp_get_v3

                snmp_probe_attempted = True
                snmp_ip = str(snmp_credentials.get('server') or ip_address).strip()
                snmp_port = int(snmp_credentials.get('port') or 161)
                snmp_version = str(snmp_credentials.get('version') or '2c').strip().casefold()
                if snmp_version in {'3', 'v3', 'snmpv3'}:
                    probe_value = await _snmp_get_v3(
                        snmp_ip,
                        str(snmp_credentials.get('username') or ''),
                        SYS_UPTIME,
                        snmp_port,
                        timeout=_snmp_reachability_timeout_seconds(),
                        queue_timeout=_snmp_reachability_timeout_seconds(),
                        auth_password=str(snmp_credentials.get('auth_password') or ''),
                        auth_protocol=str(snmp_credentials.get('auth_protocol') or ''),
                        priv_password=str(snmp_credentials.get('priv_password') or ''),
                        priv_protocol=str(snmp_credentials.get('priv_protocol') or ''),
                        context_name=str(snmp_credentials.get('context_name') or ''),
                        security_level=str(snmp_credentials.get('security_level') or ''),
                    )
                else:
                    probe_value = await _snmp_get(
                        snmp_ip,
                        str(snmp_credentials.get('community') or ''),
                        SYS_UPTIME,
                        snmp_port,
                        timeout=_snmp_reachability_timeout_seconds(),
                        queue_timeout=_snmp_reachability_timeout_seconds(),
                        version=snmp_version,
                    )
                if probe_value is not None:
                    return True, 'snmp', collector_credentials, True
        except Exception as exc:
            # A credential/profile error is not evidence that the device is offline.
            logger.debug(
                '[Status Monitor] SNMP reachability probe failed for %s (%s)',
                ip_address,
                type(exc).__name__,
            )

    async with get_network_access_limiter().async_probe(
        device=ip_address, port=_device_management_port(device),
    ):
        reachable, probe_method = await _probe_device_reachability(
            ip_address,
            _device_management_port(device),
        )
    return reachable, probe_method, collector_credentials, snmp_probe_attempted


def _device_management_port(device: dict) -> int:
    """Resolve the status-probe port using the device connection method."""
    raw_port = device.get('management_port') or device.get('port')
    if raw_port in (None, ''):
        return 23 if str(device.get('connection_method') or '').lower() == 'telnet' else 22
    try:
        port = int(raw_port)
    except (TypeError, ValueError):
        return 22
    return port if 1 <= port <= 65535 else 22

async def process_device(device, cycle_tick: int):
    start_time = _time.perf_counter()
    success = False
    try:
        res = await _process_device_raw(device, cycle_tick)
        success = True
        return res
    finally:
        duration = _time.perf_counter() - start_time
        try:
            from core.metrics import metrics_registry
            metrics_registry.record_polling(duration, success)
        except Exception:
            pass

async def _process_device_raw(device, cycle_tick: int):
    async with _get_semaphore():
        device = _as_dict(device)
        ip = device['ip_address']
        dev_id = device['id']
        dev_label = str(device.get('hostname') or ip or dev_id)
        poll_profile = _device_poll_profile(device)
        collect_intf = _should_collect(cycle_tick, poll_profile['interface'])
        collect_info = _should_collect(cycle_tick, poll_profile['info'])
        collect_protocol = _should_collect(cycle_tick, poll_profile['protocol'])

        def clear_offline_cache():
            prev_intf_octets.pop(dev_id, None)
            prev_intf_config_hash.pop(dev_id, None)
            prev_intf_config_hash.pop(str(dev_id), None)

        # Review #6: the 15s reachability loop (process_device_fast) is the only
        # writer of devices.status. This 60s loop still checks reachability so
        # SNMP availability is known for the snmp_unreachable alert, but it
        # never flips status or raises reachability alerts itself.
        if not ip or ip == '0.0.0.0':
            clear_offline_cache()
            return

        # 1. SNMP reachability first; ICMP/management TCP are the fallback.
        try:
            reachable, probe_method, collector_credentials, _snmp_probe_attempted = (
                await _probe_device_reachability_snmp_first(device)
            )
        except Exception as exc:
            # Review #13: an internal error (limiter queue timeout, credential
            # lookup) is not evidence that the device is down.
            logger.warning(
                "[B-Loop] Reachability check for %s failed internally (%s); skipping this cycle",
                dev_label,
                type(exc).__name__,
            )
            return

        # 2. SNMP Metrics Collection (only if reachable)
        if not reachable:
            clear_offline_cache()
            logger.debug(
                "[B-Loop] %s is unreachable; leaving the status transition to the reachability loop",
                dev_label,
            )
            return

        cpu_history = json.loads(device['cpu_history'] or '[]')
        mem_history = json.loads(device['memory_history'] or '[]')

        collection_started = _time.perf_counter()
        snmp_enabled = is_snmp_collection_enabled(device)
        if collector_credentials is None and snmp_enabled:
            collector_credentials = await asyncio.to_thread(resolve_collector_credentials, device)
        collector_credentials = collector_credentials or {}
        snmp_credentials = (collector_credentials.get('snmp') or {}) if snmp_enabled else {}
        snmp_ip = snmp_credentials.get('server') or ip
        snmp_community = snmp_credentials.get('community') or ''
        snmp_port = snmp_credentials.get('port') or 161
        platform = device['platform'] or 'cisco_ios'
        snmp_available = probe_method == 'snmp'
        snmp_error_code = ''
        snmp_error_message = ''
        # Hardware OID discovery and sampling run in Nexora's dedicated SNMP
        # hardware scheduler. This reachability worker owns only interfaces
        # and general device status collection.
        cpu_usage = None
        memory_usage = None
        temp = None
        fan = None
        psu = None
        hardware_metrics: dict[str, Any] = {}

        # The dedicated Nexora hardware poller owns SNMP walks. Read its latest
        # trusted, fresh fan/PSU samples from inventory instead of polling the
        # device again from this reachability worker.
        try:
            from services.snmp_hardware_status_service import load_current_hardware_component_statuses

            component_statuses = await asyncio.to_thread(
                load_current_hardware_component_statuses,
                dev_id,
            )
            fan = component_statuses.get('fan_status')
            psu = component_statuses.get('psu_status')
            cpu_usage = component_statuses.get('cpu_usage_max')
            memory_usage = component_statuses.get('memory_usage_max')
            temp = component_statuses.get('temperature_max')
        except Exception as component_err:
            logger.debug(
                "SNMP hardware component status lookup failed for %s (%s)",
                dev_id,
                type(component_err).__name__,
            )

        # Device hardware fields and history are populated by the native-result
        # projection. Leaving them untouched here prevents the reachability
        # worker from overwriting native samples with empty Python probe values.

        # CPU / 内存阈值告警
        if cpu_usage is not None:
            cpu_key = f"cpu_high:{dev_id}"
            cpu_rule = resolve_alert_rule('cpu', device_row=device, ip_address=ip)
            cpu_threshold = float(cpu_rule['threshold']) if cpu_rule and cpu_rule.get('threshold') is not None else None
            if cpu_rule and cpu_threshold is not None and float(cpu_usage) >= cpu_threshold:
                await _set_alert_state_off_loop(
                    cpu_key, True, cpu_rule.get('severity', 'major'), 'CPU Usage High',
                    f"{dev_label} CPU 利用率达到 {cpu_usage:.1f}%，超过阈值 {cpu_threshold}%",
                    dev_id, ip_address=ip, status='active', rule=cpu_rule,
                )
            else:
                await _set_alert_state_off_loop(
                    cpu_key, False, resolved_alert_severity(cpu_rule, 'major'), 'CPU Usage High',
                    f"{dev_label} CPU 利用率已恢复（当前 {cpu_usage:.1f}%）",
                    dev_id, ip_address=ip, status='resolved', rule=cpu_rule,
                )
        if memory_usage is not None:
            mem_key = f"mem_high:{dev_id}"
            memory_rule = resolve_alert_rule('memory', device_row=device, ip_address=ip)
            memory_threshold = float(memory_rule['threshold']) if memory_rule and memory_rule.get('threshold') is not None else None
            if memory_rule and memory_threshold is not None and float(memory_usage) >= memory_threshold:
                await _set_alert_state_off_loop(
                    mem_key, True, memory_rule.get('severity', 'major'), 'Memory Usage High',
                    f"{dev_label} 内存利用率达到 {memory_usage:.1f}%，超过阈值 {memory_threshold}%",
                    dev_id, ip_address=ip, status='active', rule=memory_rule,
                )
            else:
                await _set_alert_state_off_loop(
                    mem_key, False, resolved_alert_severity(memory_rule, 'major'), 'Memory Usage High',
                    f"{dev_label} 内存利用率已恢复（当前 {memory_usage:.1f}%）",
                    dev_id, ip_address=ip, status='resolved', rule=memory_rule,
                )

        if temp is not None:
            temp_key = f"temp_high:{dev_id}"
            temp_rule = resolve_alert_rule('temperature_high', device_row=device, ip_address=ip)
            temp_threshold = float(temp_rule['threshold']) if temp_rule and temp_rule.get('threshold') is not None else None
            temp_active = bool(temp_rule and temp_threshold is not None and float(temp) >= temp_threshold)
            await _set_alert_state_off_loop(
                temp_key,
                temp_active,
                (temp_rule or {}).get('severity', 'major'),
                'Temperature High',
                (f"{dev_label} 设备温度达到 {temp}°C，超过阈值 {temp_threshold}°C" if temp_active else f"{dev_label} 设备温度已恢复（当前 {temp}°C）"),
                dev_id,
                ip_address=ip,
                status='active' if temp_active else 'resolved',
                rule=temp_rule,
            )

        if fan is not None:
            fan_key = f"fan_failure:{dev_id}"
            fan_rule = resolve_alert_rule('fan_failure', device_row=device, ip_address=ip)
            fan_failed = _component_failure_state(fan)
            if fan_failed is not None:
                await _set_alert_state_off_loop(
                    fan_key,
                    fan_failed,
                    (fan_rule or {}).get('severity', 'critical'),
                    'Fan Failure',
                    (f"{dev_label} 风扇状态异常，请尽快检查散热组件" if fan_failed else f"{dev_label} 风扇状态已恢复正常"),
                    dev_id,
                    ip_address=ip,
                    status='active' if fan_failed else 'resolved',
                    rule=fan_rule,
                )

        if psu is not None:
            psu_key = f"psu_failure:{dev_id}"
            psu_rule = resolve_alert_rule('power_supply_failure', device_row=device, ip_address=ip)
            psu_failed = _component_failure_state(psu)
            if psu_failed is not None:
                await _set_alert_state_off_loop(
                    psu_key,
                    psu_failed,
                    (psu_rule or {}).get('severity', 'critical'),
                    'Power Supply Failure',
                    (f"{dev_label} 电源状态异常，请检查供电与冗余模块" if psu_failed else f"{dev_label} 电源状态已恢复正常"),
                    dev_id,
                    ip_address=ip,
                    status='active' if psu_failed else 'resolved',
                    rule=psu_rule,
                )

        # 3. Device info collection (every ~10 minutes)
        snmp_version = str(snmp_credentials.get('version') or '2c').strip().lower()
        is_snmp_v3 = snmp_version in {'3', 'v3', 'snmpv3'}
        snmp_auth: str | Mapping[str, Any] = snmp_credentials if is_snmp_v3 else snmp_community
        if snmp_enabled and collect_info and snmp_credentials.get('configured'):
            try:
                dev_info = await collect_device_info(
                    snmp_ip,
                    snmp_auth,
                    snmp_port,
                    version='3' if is_snmp_v3 else (snmp_version or '2c'),
                )
                if any(value is not None for value in dev_info.values()):
                    snmp_available = True
                updates = {}
                if dev_info.get('sys_name'):
                    updates['sys_name'] = dev_info['sys_name']
                if dev_info.get('sys_descr'):
                    descr = dev_info['sys_descr']
                    if not device['version']:
                        ver_match = _re.search(r'[Vv]ersion\s+([\w\.\(\)\-/]+)', descr)
                        if ver_match:
                            updates['version'] = ver_match.group(1)
                if dev_info.get('uptime'):
                    updates['uptime'] = dev_info['uptime']
                if dev_info.get('sys_location'):
                    updates['sys_location'] = dev_info['sys_location']
                if dev_info.get('sys_contact'):
                    updates['sys_contact'] = dev_info['sys_contact']
                if updates:
                    # Review #12: keep synchronous DB writes off the event loop.
                    await asyncio.to_thread(_persist_snmp_device_info, dev_id, updates)
            except Exception as info_err:
                logger.debug(f"[SNMP] {ip} device info collection failed: {info_err}")

        if collect_protocol:
            await _collect_protocol_neighbor_alerts(device, ip)

        # Interface telemetry has no executable pinned LibreNMS YAML rule yet.
        # Do not translate custom metric profiles into device OID requests.
        # Interface time series come only from the snmp_exporter path.
        # Review #18: the "unsupported" status does not change between rounds,
        # so record it at most once per interval instead of every 60s round.
        if snmp_enabled and collect_intf and _interface_unsupported_record_due(dev_id):
            await asyncio.to_thread(record_collection_result,
                dev_id,
                'snmp_interfaces',
                status='unsupported',
                source='librenms_rule',
                error_code='librenms_interface_rule_unsupported',
                error_message='No supported interface rule exists in the pinned LibreNMS YAML bundle; profile-derived OIDs are not polled.',
                metadata={'collection_mode': 'librenms_rule', 'reason': 'unsupported_interface_rule'},
            )

        is_server_asset = (str(device.get('asset_type') or '').strip().lower() == 'server') or \
                          (str(device.get('platform') or '').strip().lower() in ('linux', 'ubuntu', 'debian', 'centos', 'rhel', 'server')) or \
                          ('server' in str(device.get('device_category') or '').lower())
        if not snmp_enabled:
            await asyncio.to_thread(record_collection_result,
                dev_id,
                'snmp_metrics',
                status='skipped',
                source='device_policy',
                duration_ms=(_time.perf_counter() - collection_started) * 1000,
                error_code='snmp_collection_disabled',
                error_message='SNMP collection is disabled for this device',
                metadata={'reason': 'snmp_collection_disabled'},
            )
        elif is_server_asset:
            snmp_available = True  # Linux 服务器采用 SSH 巡检，免除传统 SNMP 可达性告警监控
            await asyncio.to_thread(record_collection_result,
                dev_id,
                'snmp_metrics',
                status='skipped',
                transport='ssh',
                source='server_inspection',
                duration_ms=(_time.perf_counter() - collection_started) * 1000,
                metadata={'reason': 'server_asset'},
            )
        else:
            # Hardware collection runs in the dedicated local SNMP scheduler;
            # this general metrics worker does not duplicate its OID walks.
            await asyncio.to_thread(record_collection_result,
                dev_id,
                'snmp_metrics',
                status='skipped',
                transport='snmp',
                source='nexora_snmp',
                duration_ms=(_time.perf_counter() - collection_started) * 1000,
                error_code='hardware_sampling_scheduled',
                error_message='Hardware sampling runs in Nexora native SNMP scheduler',
                metadata={'collection_mode': 'nexora_snmp'},
            )

        snmp_rule = resolve_alert_rule('snmp_unreachable', device_row=device, ip_address=ip)
        snmp_key = f"snmp_unreachable:{dev_id}"
        if not snmp_enabled or not snmp_credentials.get('configured'):
            # Missing credentials mean SNMP is not configured for this device,
            # not that an SNMP probe failed. Avoid creating an unreachable
            # alert on every poll and silently close any legacy false positive.
            snmp_failure_streak.pop(dev_id, None)
            if snmp_key in open_alerts:
                await _set_alert_state_off_loop(
                    snmp_key,
                    False,
                    resolved_alert_severity(snmp_rule, 'major'),
                    'SNMP Unreachable',
                    (
                        f"{dev_label} 已关闭 SNMP 采集，不再执行 SNMP 可达性检查"
                        if not snmp_enabled
                        else f"{dev_label} 未配置 SNMP 凭据，已从 SNMP 可达性告警中排除"
                    ),
                    dev_id,
                    ip_address=ip,
                    status='resolved',
                    rule=snmp_rule,
                    notify=False,
                )
        elif snmp_available:
            snmp_failure_streak.pop(dev_id, None)
            await _set_alert_state_off_loop(
                snmp_key,
                False,
                resolved_alert_severity(snmp_rule, 'major'),
                'SNMP Unreachable',
                f"{dev_label} 为 Linux 服务器资产，默认采用 SSH 巡检通道，已自动免除 SNMP 监控告警" if is_server_asset else f"{dev_label} SNMP 采集已恢复正常",
                dev_id,
                ip_address=ip,
                status='resolved',
                rule=snmp_rule,
            )
        else:
            snmp_failure_streak[dev_id] = snmp_failure_streak.get(dev_id, 0) + 1
            snmp_active = snmp_failure_streak[dev_id] >= 2
            await _set_alert_state_off_loop(
                snmp_key,
                snmp_active,
                (snmp_rule or {}).get('severity', 'major'),
                'SNMP Unreachable',
                f"{dev_label} 设备在线，但连续 {snmp_failure_streak[dev_id]} 次 SNMP 采集失败",
                dev_id,
                ip_address=ip,
                status='active' if snmp_active else 'resolved',
                rule=snmp_rule,
            )


async def process_device_fast(device):
    """Fast reachability probe (SNMP first, ICMP/management-port fallback).

    This 15s loop is the single writer of ``devices.status`` (review #6). Status
    writes are compare-and-set (#34) and run off the event loop (#12). Internal
    errors leave the status unchanged and return ``None`` (#13).
    """
    device = _as_dict(device)
    ip = device['ip_address']
    dev_id = device['id']
    previous_status = device.get('status')

    async def mark_offline_and_clear_cache() -> bool:
        changed = await asyncio.to_thread(_transition_device_status, dev_id, previous_status, 'offline')
        if changed:
            await asyncio.to_thread(_sync_device_status_tag, dev_id, 'offline')
        prev_intf_octets.pop(dev_id, None)
        prev_intf_config_hash.pop(str(dev_id), None)
        return changed

    if not ip or ip == '0.0.0.0':
        try:
            if await mark_offline_and_clear_cache() and _status_change_needs_target_sync(previous_status, 'offline'):
                _schedule_monitoring_target_sync(device)
            await asyncio.to_thread(record_collection_result,
                dev_id,
                'reachability',
                status='not_configured',
                source='icmp_tcp',
                error_code='management_ip_missing',
                error_message='Management IP address is not configured',
            )
        except Exception as exc:
            logger.warning('[Status Monitor] Could not record missing management IP for %s (%s)', dev_id, type(exc).__name__)
            return None
        return False

    try:
        reachable, probe_method, _collector_credentials, snmp_probe_attempted = (
            await _probe_device_reachability_snmp_first(device)
        )
    except Exception as exc:
        # Review #13: limiter queue timeouts and similar internal errors are not
        # evidence that the device is down; keep its current status.
        logger.warning(
            '[Status Monitor] Reachability probe for %s hit an internal error (%s); status left unchanged',
            ip,
            type(exc).__name__,
        )
        await _record_reachability_internal_error(dev_id, exc)
        return None

    new_status = 'online' if reachable else 'offline'
    probe_source = 'snmp' if probe_method == 'snmp' else 'icmp_tcp'
    probe_error_message = ''
    if not reachable:
        probe_error_message = (
            'SNMP, ICMP, and management-port probes failed'
            if snmp_probe_attempted else
            'ICMP and management-port probes failed'
        )
    try:
        await asyncio.to_thread(record_collection_result,
            dev_id,
            'reachability',
            status='success' if reachable else 'failed',
            transport=probe_method,
            source=probe_source,
            error_code='' if reachable else 'device_unreachable',
            error_message=probe_error_message,
            metadata={
                'snmp_primary_probe_attempted': snmp_probe_attempted,
                'fallback_used': snmp_probe_attempted and probe_method != 'snmp',
            },
        )
    except Exception as exc:
        logger.warning('[Status Monitor] Could not record reachability result for %s (%s)', ip, type(exc).__name__)

    try:
        if previous_status != new_status:
            if new_status == 'offline':
                changed = await mark_offline_and_clear_cache()
                if changed:
                    await _run_monitoring_sync_work(_set_protocol_alerts_for_device_offline, device, ip)
                    await _run_monitoring_sync_work(_set_device_reachability_alert, device, ip, reachable=False)
            else:
                changed = await asyncio.to_thread(_transition_device_status, dev_id, previous_status, new_status)
                if changed:
                    await asyncio.to_thread(_sync_device_status_tag, dev_id, new_status)
                    await _run_monitoring_sync_work(_set_device_reachability_alert, device, ip, reachable=True)
            if changed:
                logger.info(
                    f"[Status Monitor] Device {ip} status changed to {new_status} via {probe_method}"
                )
                if _status_change_needs_target_sync(previous_status, new_status):
                    _schedule_monitoring_target_sync(device)
            else:
                logger.debug(
                    '[Status Monitor] Device %s status was already changed by another writer; skipping transition side effects',
                    ip,
                )
    except Exception as exc:
        # Review #13: a failed status or alert write must not flip the device.
        logger.warning(
            '[Status Monitor] Status transition for %s failed internally (%s); will retry next cycle',
            ip,
            type(exc).__name__,
        )
    return bool(reachable)

async def process_device_slow(device, cycle_tick: int = 0):
    """Run a low-frequency pass using the device role poll profile.

    The initial cycle (0) collects metadata and protocol state immediately.
    Subsequent cycles keep SNMP/interface telemetry frequent while applying
    the configured role-based intervals for metadata and CLI protocols.
    """
    device = _as_dict(device)
    if str(device.get('status')).lower() != 'online':
        return

    await process_device(device, cycle_tick)
