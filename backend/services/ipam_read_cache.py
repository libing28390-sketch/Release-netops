"""Bounded in-process IPAM read cache invalidated by write epoch and short TTL."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import os
import threading
import time
from typing import Any, Callable, Iterable, TypeVar

T = TypeVar("T")

_DEFAULT_TTL_SECONDS = 15.0
_DEFAULT_MAX_ENTRIES = 256

_LOCK = threading.Lock()
_EPOCH = 0
_CACHE: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()
_INFLIGHT: dict[tuple[Any, ...], threading.Event] = {}


def _ttl_seconds() -> float:
    raw = os.getenv("IPAM_READ_CACHE_TTL_SECONDS")
    if raw is None or not str(raw).strip():
        return _DEFAULT_TTL_SECONDS
    try:
        return max(0.0, float(str(raw).strip()))
    except ValueError:
        return _DEFAULT_TTL_SECONDS


def _max_entries() -> int:
    raw = os.getenv("IPAM_READ_CACHE_MAX_ENTRIES")
    if raw is None or not str(raw).strip():
        return _DEFAULT_MAX_ENTRIES
    try:
        return max(1, int(str(raw).strip()))
    except ValueError:
        return _DEFAULT_MAX_ENTRIES


def _current_db_url() -> str:
    try:
        from database import core as database_core
        return str(getattr(database_core, "_DATABASE_URL", "") or "")
    except Exception:
        return ""


def normalize_prefix_scope_key(
    allowed_prefix_ids: Iterable[str] | None,
) -> tuple[str, ...] | None:
    """Canonical cache key for allowed_prefix_ids (None = unrestricted)."""
    if allowed_prefix_ids is None:
        return None
    return tuple(sorted({str(pid) for pid in allowed_prefix_ids}))


def normalize_visible_scopes_key(
    visible_scopes: Iterable[tuple[str, str]] | None,
) -> tuple[tuple[str, str], ...] | None:
    """Canonical cache key for visible_scopes (None = unrestricted)."""
    if visible_scopes is None:
        return None
    return tuple(sorted({(str(t), str(s)) for t, s in visible_scopes}))


def current_ipam_read_cache_epoch() -> int:
    with _LOCK:
        return _EPOCH


def bump_ipam_read_cache() -> int:
    """Advance the write epoch and clear cached IPAM reads immediately."""
    global _EPOCH
    with _LOCK:
        _EPOCH += 1
        _CACHE.clear()
        return _EPOCH


_DISCOVERY_STAMP_SQL = """SELECT
    ecs.ecs_cnt, ecs.ecs_gen, ecs.ecs_ts,
    rc.rc_cnt, rc.rc_rev,
    sp.sp_cnt, sp.sp_rev,
    p.p_cnt, p.p_rev,
    ip.ip_cnt, ip.ip_rev,
    iface.if_cnt, iface.if_ts
  FROM (SELECT COUNT(*) AS ecs_cnt,
               COALESCE(SUM(latest_attempt_generation), 0) + COALESCE(SUM(last_success_generation), 0) + COALESCE(SUM(current_row_count), 0) AS ecs_gen,
               COALESCE(MAX(last_success_at)::text, '') AS ecs_ts
          FROM ipam_endpoint_collection_states) ecs
  CROSS JOIN (SELECT COUNT(*) AS rc_cnt, COALESCE(SUM(revision), 0) AS rc_rev FROM ipam_device_routing_contexts) rc
  CROSS JOIN (SELECT COUNT(*) AS sp_cnt, COALESCE(SUM(revision), 0) AS sp_rev FROM ipam_address_spaces) sp
  CROSS JOIN (SELECT COUNT(*) AS p_cnt, COALESCE(SUM(revision), 0) AS p_rev FROM prefixes) p
  CROSS JOIN (SELECT COUNT(*) AS ip_cnt, COALESCE(SUM(revision), 0) AS ip_rev FROM ip_addresses) ip
  CROSS JOIN (SELECT COUNT(*) AS if_cnt, COALESCE(MAX(status_observed_at)::text, '') AS if_ts FROM interfaces) iface"""

_RECON_STAMP_SELECT_SQL = """,
    ne.ne_cnt, ne.ne_ts,
    snap.snap_cnt, snap.snap_gen,
    swp.sweep_run_id, swp.sweep_completed_at,
    dcs.dcs_cnt, dcs.dcs_ts"""

_RECON_STAMP_FROM_SQL = """
  CROSS JOIN (SELECT COUNT(*) AS ne_cnt, COALESCE(MAX(last_seen)::text, '') AS ne_ts FROM network_endpoints WHERE is_active = 1) ne
  CROSS JOIN (SELECT COUNT(*) AS snap_cnt, COALESCE(SUM(successful_generation), 0) AS snap_gen FROM cmdb_collection_snapshots) snap
  CROSS JOIN (SELECT COALESCE(MAX(last_run_id), '') AS sweep_run_id, COALESCE(MAX(last_completed_at)::text, '') AS sweep_completed_at FROM collector_sweep_state WHERE collector = 'arp') swp
  CROSS JOIN (SELECT COUNT(*) AS dcs_cnt, COALESCE(MAX(last_attempt_at)::text, '') AS dcs_ts FROM device_collection_status WHERE collector = 'arp') dcs"""

_INVENTORY_STAMP_SELECT_SQL = """,
    st.st_cnt, st.st_sig,
    vrf.vrf_cnt, vrf.vrf_sig,
    vl.vl_cnt, vl.vl_sig,
    dev.dev_cnt, dev.dev_sig,
    pa.pa_cnt, pa.pa_sig"""

_INVENTORY_STAMP_FROM_SQL = """
  CROSS JOIN (SELECT COUNT(*) AS st_cnt, COALESCE(SUM(hashtext(CONCAT_WS('|', id, site_name, site_code, tenant_id))::bigint), 0) AS st_sig FROM sites) st
  CROSS JOIN (SELECT COUNT(*) AS vrf_cnt, COALESCE(SUM(hashtext(CONCAT_WS('|', id, vrf_name, tenant_id))::bigint), 0) AS vrf_sig FROM vrfs) vrf
  CROSS JOIN (SELECT COUNT(*) AS vl_cnt, COALESCE(SUM(hashtext(CONCAT_WS('|', id, vlan_id::text, name, site_id, tenant_id))::bigint), 0) AS vl_sig FROM vlans) vl
  CROSS JOIN (SELECT COUNT(*) AS dev_cnt, COALESCE(SUM(hashtext(CONCAT_WS('|', id, hostname, ip_address, site_id, site, tenant_id, asset_id))::bigint), 0) AS dev_sig FROM devices) dev
  CROSS JOIN (SELECT COUNT(*) AS pa_cnt, COALESCE(SUM(hashtext(CONCAT_WS('|', id, site_id, asset_tag, serial_number, hostname, vendor, model, management_ip, business_ip))::bigint), 0) AS pa_sig FROM physical_assets) pa"""


def read_source_stamp(
    conn,
    *,
    include_reconciliation: bool = False,
    include_inventory: bool = False,
) -> tuple[Any, ...] | None:
    """Compute a lightweight DB-side version tuple so raw SQL / multi-worker writes invalidate cache immediately."""
    select_part, from_part = _DISCOVERY_STAMP_SQL.split("\n  FROM ", 1)
    if include_reconciliation:
        select_part += _RECON_STAMP_SELECT_SQL
        from_part += _RECON_STAMP_FROM_SQL
    if include_inventory:
        select_part += _INVENTORY_STAMP_SELECT_SQL
        from_part += _INVENTORY_STAMP_FROM_SQL
    sql = f"{select_part}\n  FROM {from_part}"
    try:
        row = conn.execute(sql).fetchone()
        if row is None:
            return None
        return tuple(row)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None


def get_or_load(
    namespace: str,
    *,
    scope_key: Any,
    params_key: Any,
    loader: Callable[[], T],
    copy_result: bool = True,
) -> T:
    """Return a cached read (deep-copied by default) or compute outside the lock.

    Callers passing copy_result=False MUST treat the returned value as immutable
    and copy any slice/dict they expose or mutate.
    """
    ttl = _ttl_seconds()
    if ttl <= 0.0:
        return loader()

    db_url = _current_db_url()
    waited = False
    while True:
        now = time.monotonic()
        with _LOCK:
            captured_epoch = _EPOCH
            key = (db_url, captured_epoch, namespace, scope_key, params_key)
            entry = _CACHE.get(key)
            if entry is not None:
                expires_at, cached_value = entry
                if now < expires_at:
                    _CACHE.move_to_end(key)
                    return deepcopy(cached_value) if copy_result else cached_value
                _CACHE.pop(key, None)
            inflight_event = _INFLIGHT.get(key)
            if inflight_event is not None and not waited:
                wait_event = inflight_event
                leader_event = None
            else:
                wait_event = None
                leader_event = threading.Event() if inflight_event is None else None
                if leader_event is not None:
                    _INFLIGHT[key] = leader_event
        if wait_event is not None:
            wait_event.wait()
            waited = True
            continue
        break

    try:
        result = loader()
    finally:
        if leader_event is not None:
            with _LOCK:
                if _INFLIGHT.get(key) is leader_event:
                    _INFLIGHT.pop(key, None)
            leader_event.set()

    # Waiters that fell through after an uncached/failed leader run must still
    # wait to store safely under the captured epoch.
    snapshot = deepcopy(result) if copy_result else result
    expires_at = time.monotonic() + ttl
    max_entries = _max_entries()
    with _LOCK:
        if _EPOCH == captured_epoch:
            key = (db_url, captured_epoch, namespace, scope_key, params_key)
            _CACHE[key] = (expires_at, snapshot)
            _CACHE.move_to_end(key)
            now_prune = time.monotonic()
            expired_keys = [k for k, (exp, _) in _CACHE.items() if now_prune >= exp]
            for k in expired_keys:
                _CACHE.pop(k, None)
            while len(_CACHE) > max_entries:
                _CACHE.popitem(last=False)
    return result
