"""IPAM-owned, read-only projections of ARP/MAC source evidence.

This module never performs device I/O and never writes shared collector tables.
The only writes are to the IPAM discovery evidence tables and explicit IPAM
registration/calibration actions.
"""
from __future__ import annotations
import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from core.tenant_policy import DEFAULT_TENANT_ID, TENANT_ISOLATION_ENABLED
from database import get_db_connection
from services.ipam_network_scope import is_business_utilization_network

logger = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("6b50f4d4-51f7-5a11-a49a-2779d3d96030")
_PROJECTION_LOCK_KEY = (806301, 1)
_VIRTUAL_GATEWAY_MAC_PREFIXES = ("00005e0001", "00005e0002", "00000c07ac", "00000c9f", "0007b4")

@contextlib.contextmanager
def _db_conn(*, rollback_on_error: bool = False):
    conn = get_db_connection()
    try:
        yield conn
    except Exception:
        if rollback_on_error:
            conn.rollback()
        raise
    finally:
        conn.close()

def _utc_now() -> datetime: return datetime.now(timezone.utc)
def _iso(value: datetime | None) -> str | None: return value.astimezone(timezone.utc).isoformat() if value else None
def _iso_now() -> str: return _iso(_utc_now()) or _utc_now().isoformat()
def _in_ph(n: int) -> str: return ",".join("?" for _ in range(n))
def _canonical_json(value: Any) -> str: return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
def _digest(value: Any) -> str: return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()
def _stable_id(namespace: str) -> str: return str(uuid.uuid5(_NAMESPACE, namespace))
def _option_list(mapping: dict[str, str]) -> list[dict[str, str]]: return [{"id": k, "name": mapping[k]} for k in sorted(mapping)]

def _paginate(items: list[dict[str, Any]], page: int | None, page_size: int = 20) -> tuple[list[dict[str, Any]], int, int, int, bool]:
    sp, sps = max(1, int(page or 1)), min(max(1, int(page_size or 20)), 100)
    start = (sp - 1) * sps
    return items[start:start + sps], len(items), sp, sps, start + sps < len(items)

def _prefix_inactive(prefix: dict[str, Any], *, require_active_status: bool = True) -> bool:
    st = str(prefix.get("status") or "active")
    return (st != "active" if require_active_status else st == "stale") or prefix.get("is_active") in (False, 0)

def _require_ip_in_prefix(prefix_str: Any, ip_str: Any) -> tuple[ipaddress._BaseNetwork, ipaddress._BaseAddress]:
    try:
        net, addr = ipaddress.ip_network(str(prefix_str or ""), strict=False), ipaddress.ip_address(str(ip_str or ""))
    except ValueError as exc:
        raise ValueError("subnet_prefix_invalid") from exc
    if net.version != addr.version or addr not in net:
        raise ValueError("ip_not_in_subnet")
    return net, addr

def _parse_time(value: Any) -> tuple[datetime | None, str]:
    text = str(value or "").strip()
    if not text: return None, "missing"
    try: parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError): return None, "invalid"
    parsed = (parsed.replace(tzinfo=timezone(timedelta(hours=8))) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
    return parsed, ("future" if parsed > _utc_now() else "valid")

def _normalized_ip(value: Any) -> str:
    try: return str(ipaddress.ip_address(str(value or "").strip()))
    except (TypeError, ValueError): return ""

def _normalized_mac(value: Any) -> str:
    c = str(value or "").strip().lower().replace(":", "").replace("-", "").replace(".", "")
    return ":".join(c[i:i + 2] for i in range(0, 12, 2)) if len(c) == 12 and all(ch in "0123456789abcdef" for ch in c) else ""

def _is_virtual_gateway_mac(value: Any) -> bool:
    return any(_normalized_mac(value).replace(":", "").startswith(p) for p in _VIRTUAL_GATEWAY_MAC_PREFIXES)

def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict): return value
    try:
        parsed = json.loads(str(value or "{}"))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}

def _env_int(name: str, default: int, lo: int, hi: int | None = None) -> int:
    try:
        raw = os.getenv(name)
        val = int(raw) if raw is not None and raw.strip() else default
    except ValueError:
        val = default
    val = max(val, lo)
    return min(val, hi) if hi is not None else val

def _retention_days() -> int: return _env_int("IPAM_DISCOVERY_RETENTION_DAYS", 90, 1, 3650)

def _clamped_env_minutes(env_var: str, fallback_sec: int, hi: int) -> int:
    raw = os.getenv(env_var)
    if raw is not None and raw.strip():
        try: return min(max(int(raw), 1), hi)
        except ValueError: pass
    return min(max((fallback_sec * 2 + 120 + 59) // 60, 1), hi)

def _recent_minutes() -> int:
    return _clamped_env_minutes("IPAM_DISCOVERY_RECENT_MINUTES", _env_int("ARP_SWEEP_INTERVAL_SECONDS", 600, 300), 1440)

def _mac_recent_minutes() -> int:
    arp_sec = _env_int("ARP_SWEEP_INTERVAL_SECONDS", 600, 300)
    return _clamped_env_minutes("IPAM_DISCOVERY_MAC_RECENT_MINUTES", min(_env_int("ENDPOINT_FACT_INTERVAL_SECONDS", arp_sec, 300), arp_sec), 10080)

def _catalog_scope(conn) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    sites = {str(r["id"]): dict(r) for r in conn.execute("SELECT id, site_code, site_name, tenant_id FROM sites").fetchall()}
    vrfs = {str(r["id"]): dict(r) for r in conn.execute("SELECT id, vrf_name, tenant_id FROM vrfs").fetchall()}
    return sites, vrfs

def _resolve_device_scope(device: dict[str, Any], sites: dict[str, dict[str, Any]], vrfs: dict[str, dict[str, Any]], metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    raw_site_id, raw_asset_site_id, raw_site = str(device.get("site_id") or "").strip(), str(device.get("asset_site_id") or "").strip(), str(device.get("site") or "").strip()
    asset_site_id, device_site_id = (raw_asset_site_id if raw_asset_site_id in sites else ""), (raw_site_id if raw_site_id in sites else "")
    site_id, site_ambiguous, alias_site_id = asset_site_id or device_site_id, False, ""
    if raw_site:
        if not site_id:
            matches = [k for k, s in sites.items() if raw_site in (str(s.get("site_code") or ""), str(s.get("site_name") or ""))]
            if len(matches) == 1: site_id = matches[0]
            elif len(matches) > 1: site_ambiguous = True
        alias_matches = [k for k, s in sites.items() if raw_site == k or raw_site in (str(s.get("site_code") or ""), str(s.get("site_name") or ""))]
        if len(alias_matches) == 1: alias_site_id = alias_matches[0]
        elif len(alias_matches) > 1: site_ambiguous = True
    device_tenant = str(device.get("tenant_id") or "").strip()
    site_tenant = str(sites.get(site_id, {}).get("tenant_id") or "").strip() if site_id else ""
    tenant_conflict = bool(device_tenant and site_tenant and device_tenant != site_tenant)
    canonical_device_site = device_site_id or alias_site_id
    asset_device_site_conflict = bool(asset_site_id and canonical_device_site and asset_site_id != canonical_device_site)
    tenant_id = (device_tenant or site_tenant) if TENANT_ISOLATION_ENABLED else (device_tenant or site_tenant or DEFAULT_TENANT_ID)
    meta = metadata or {}
    context_value: Any = meta.get("vrf_context") if meta.get("vrf_context") is not None else meta.get("source_context")
    context_record: dict[str, Any] = context_value if isinstance(context_value, dict) else {}
    if isinstance(context_value, dict):
        context_value = context_value.get("vrf_context") or context_value.get("address_space")
    context = str(context_value or "").strip().lower().replace("-", "_")
    raw_vrf_id = str(meta.get("vrf_id") or context_record.get("vrf_id") or "").strip()
    vrf_id = raw_vrf_id if raw_vrf_id in vrfs else ""
    vrf_context_status = "invalid_vrf" if raw_vrf_id and not vrf_id else ("explicit_vrf" if vrf_id else ("explicit_global" if context in {"global", "global_table", "default"} else "unknown"))
    vrf_tenant = str((vrfs.get(vrf_id) or {}).get("tenant_id") or "").strip()
    has_conflict = tenant_conflict or bool(vrf_id and vrf_tenant and tenant_id and vrf_tenant != tenant_id) or site_ambiguous or asset_device_site_conflict
    resolved = bool(tenant_id and site_id and vrf_context_status in {"explicit_vrf", "explicit_global"} and not has_conflict)
    return {
        "tenant_id": tenant_id or None, "site_id": site_id or None,
        "vrf_id": vrf_id if vrf_context_status == "explicit_global" else vrf_id or None,
        "vrf_context_status": vrf_context_status, "scope_status": "conflict" if has_conflict else ("resolved" if resolved else "scope_pending"),
        "site_ambiguous": site_ambiguous,
    }

def _device_catalog(conn) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    sites, vrfs = _catalog_scope(conn)
    rows = conn.execute(
        "SELECT d.id, d.hostname, d.tenant_id, d.site_id, d.site, d.asset_id, pa.site_id AS asset_site_id "
        "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id ORDER BY d.id"
    ).fetchall()
    resolved = { str(r["id"]): {**dict(r), **_resolve_device_scope(dict(r), sites, vrfs), "device_name": str(r["hostname"] or r["id"])}  for r in rows}
    return resolved, sites, vrfs

def _timestamp_window(rows: list[dict[str, Any]]) -> tuple[list[str], list[datetime], bool]:
    statuses, valid_times = [], []
    for row in rows:
        parsed, status = _parse_time(row.get("last_updated"))
        statuses.append(status)
        if parsed and status == "valid":
            valid_times.append(parsed)
    return statuses, valid_times, bool(rows) and len(valid_times) == len(rows)

def _arp_coverage_proof(*, status: dict[str, Any] | None, sweep: dict[str, Any] | None, rows: list[dict[str, Any]], now: datetime) -> tuple[bool, str, str]:
    del now
    status, sweep = status or {}, sweep or {}
    metadata = _json_object(status.get("metadata_json"))
    run_id = str(metadata.get("collection_run_id") or "").strip()
    if str(status.get("status") or "") != "success" or str(status.get("source") or "") != "arp_sweep": return False, "unavailable", "collector_not_successful"
    if int(status.get("coverage_supported") or 0) < 1: return False, "unavailable", "collector_did_not_confirm_coverage"
    if not run_id or run_id != str(sweep.get("last_run_id") or ""): return False, "unavailable", "collection_run_not_correlated"
    (attempted, a_st), (succeeded, s_st), (completed, c_st) = _parse_time(status.get("last_attempt_at")), _parse_time(status.get("last_success_at")), _parse_time(sweep.get("last_completed_at"))
    if any(s != "valid" for s in (a_st, s_st, c_st)): return False, "unavailable", "collection_timestamps_untrusted"
    if not attempted or not succeeded or not completed or succeeded != attempted or completed < attempted: return False, "unavailable", "collection_run_not_completed"
    try: expected_count, coverage_total = int(metadata.get("entry_count")), int(status.get("coverage_total") or 0)
    except (TypeError, ValueError): return False, "unavailable", "collector_count_missing"
    if expected_count < 0 or expected_count != coverage_total or expected_count != len(rows): return False, "unavailable", "entry_count_mismatch"
    _, valid_times, trusted = _timestamp_window(rows)
    if rows and not trusted: return False, "unavailable", "source_timestamp_untrusted"
    if valid_times and (min(valid_times) < attempted or max(valid_times) > completed): return False, "unavailable", "source_time_outside_completed_run"
    if not rows and expected_count != 0: return False, "unavailable", "empty_source_count_mismatch"
    return True, "complete", ""

def _observation_identity(*, source_type: str, device_id: str, scope: dict[str, Any], ip: str, mac: str, interface_name: str, vlan: str) -> str:
    return _digest([source_type, device_id, scope.get("tenant_id"), scope.get("site_id"), scope.get("vrf_id"), scope.get("vrf_context_status"), scope.get("scope_status"), ip, mac, interface_name, vlan])

def _insert_snapshot(
    conn, *, collector: str, device_id: str, source_device_name: str, scope: dict[str, Any], source_run_id: str,
    source_version: str, source_status: str, coverage_status: str, coverage_complete: bool,
    coverage_reason: str, entry_count: int, observed_at: str | None, projected_at: str,
) -> str:
    snapshot_id = _stable_id(f"ipam-discovery-snapshot:{collector}:{device_id}:{source_version}")
    conn.execute(
        f"INSERT INTO ipam_discovery_snapshots (id, collector, device_id, source_device_name, tenant_id, site_id, vrf_id, vrf_context_status, scope_status, source_run_id, source_version, source_status, coverage_status, coverage_complete, coverage_reason, entry_count, observed_at, projected_at) VALUES ({_in_ph(18)}) ON CONFLICT (collector, device_id, source_version) DO NOTHING",
        (snapshot_id, collector, device_id, source_device_name, scope.get("tenant_id"), scope.get("site_id"), scope.get("vrf_id"), scope.get("vrf_context_status") or "unknown", scope.get("scope_status") or "scope_pending", source_run_id, source_version, source_status, coverage_status, 1 if coverage_complete else 0, coverage_reason, max(0, int(entry_count)), observed_at, projected_at),
    )
    existing = conn.execute("SELECT id FROM ipam_discovery_snapshots WHERE collector = ? AND device_id = ? AND source_version = ?", (collector, device_id, source_version)).fetchone()
    return str(existing["id"] if existing else snapshot_id)

def _insert_observation(
    conn, *, snapshot_id: str, source_type: str, device_id: str, source_device_name: str, scope: dict[str, Any],
    ip: str | None, mac: str | None, interface_name: str, vlan: str, raw_timestamp: Any, projected_at: str,
) -> int:
    parsed, ts_status = _parse_time(raw_timestamp)
    observed_at = _iso(parsed) if parsed and ts_status == "valid" else None
    identity = _observation_identity(source_type=source_type, device_id=device_id, scope=scope, ip=ip or "", mac=mac or "", interface_name=interface_name, vlan=vlan)
    cursor = conn.execute(
        f"INSERT INTO ipam_discovery_observations (id, snapshot_id, source_type, source_device_id, source_device_name, tenant_id, site_id, vrf_id, vrf_context_status, scope_status, ip, mac, interface_name, vlan, source_identity_key, source_observed_at, timestamp_status, projected_at) VALUES ({_in_ph(18)}) ON CONFLICT (snapshot_id, source_identity_key) DO NOTHING",
        (_stable_id(f"ipam-discovery-observation:{snapshot_id}:{identity}"), snapshot_id, source_type, device_id, source_device_name, scope.get("tenant_id"), scope.get("site_id"), scope.get("vrf_id"), scope.get("vrf_context_status") or "unknown", scope.get("scope_status") or "scope_pending", ip, mac, interface_name, vlan, identity, observed_at, ts_status, projected_at),
    )
    return max(0, int(getattr(cursor, "rowcount", 0) or 0))

def _insert_observations_batch(
    conn, items: list[dict[str, Any]], *, snapshot_id: str, source_type: str, device_id: str,
    source_device_name: str, scope: dict[str, Any], projected_at: str,
) -> int:
    if not items:
        return 0
    from database.core import execute_values_batch
    values: list[tuple[Any, ...]] = []
    seen_identities: set[str] = set()
    for item in items:
        ip, mac = item["ip"], item["mac"]
        interface_name, vlan = item["interface_name"], item["vlan"]
        parsed, ts_status = _parse_time(item["raw_timestamp"])
        observed_at = _iso(parsed) if parsed and ts_status == "valid" else None
        identity = _observation_identity(source_type=source_type, device_id=device_id, scope=scope, ip=ip or "", mac=mac or "", interface_name=interface_name, vlan=vlan)
        if identity in seen_identities:
            continue
        seen_identities.add(identity)
        values.append((
            _stable_id(f"ipam-discovery-observation:{snapshot_id}:{identity}"),
            snapshot_id, source_type, device_id, source_device_name,
            scope.get("tenant_id"), scope.get("site_id"), scope.get("vrf_id"),
            scope.get("vrf_context_status") or "unknown", scope.get("scope_status") or "scope_pending",
            ip, mac, interface_name, vlan, identity, observed_at, ts_status, projected_at,
        ))
    if not values:
        return 0
    execute_values_batch(
        conn,
        """INSERT INTO ipam_discovery_observations
           (id, snapshot_id, source_type, source_device_id, source_device_name, tenant_id, site_id, vrf_id,
            vrf_context_status, scope_status, ip, mac, interface_name, vlan, source_identity_key,
            source_observed_at, timestamp_status, projected_at)
           VALUES %s ON CONFLICT (snapshot_id, source_identity_key) DO NOTHING""",
        values,
    )
    return len(values)

def _device_scope_sig(scope: dict[str, Any], device: dict[str, Any]) -> str:
    return _digest([scope, device.get("device_name"), device.get("asset_id"), device.get("site_id"), device.get("site"), device.get("asset_site_id")])

def run_ipam_discovery_projection() -> dict[str, Any]:
    """Project current ARP/MAC source versions without performing device I/O."""
    now, retention_days = _utc_now(), _retention_days()
    projected_at, retention_cutoff = _iso(now) or now.isoformat(), _iso(now - timedelta(days=retention_days))
    result = {"snapshots_created": 0, "observations_created": 0, "complete_arp_snapshots": 0, "unavailable_arp_snapshots": 0, "mac_positive_snapshots": 0, "retention_days": retention_days}
    lock_acquired = False
    committed = False
    conn = get_db_connection()
    try:
        conn.execute("SELECT pg_advisory_lock(?, ?)", _PROJECTION_LOCK_KEY)
        lock_acquired = True
        conn.commit()
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        devices, sites, vrfs = _device_catalog(conn)
        sweep = dict(sr) if (sr := conn.execute("SELECT * FROM collector_sweep_state WHERE collector = ?", ("arp",)).fetchone()) else {}
        statuses = {str(r["device_id"]): dict(r) for r in conn.execute("SELECT * FROM device_collection_status WHERE collector = ? ORDER BY device_id", ("arp",)).fetchall()}
        arps_by_device: dict[str, list[dict[str, Any]]] = {}
        for r in conn.execute("SELECT id, device_id, ip_address, mac_address, interface_name, vlan_id, last_updated FROM arp_table ORDER BY device_id, ip_address, id").fetchall():
            arps_by_device.setdefault(str(r["device_id"] or ""), []).append(dict(r))
        macs_by_device: dict[str, list[dict[str, Any]]] = {}
        for r in conn.execute("SELECT id, device_id, mac_address, interface_name, vlan_id, entry_type, last_updated FROM mac_table ORDER BY device_id, mac_address, interface_name, id").fetchall():
            macs_by_device.setdefault(str(r["device_id"] or ""), []).append(dict(r))
        def _record_snap(collector: str, dev_id: str, dev_name: str, scope: dict[str, Any], source_version: str, counter_key: str, **snap_kw) -> tuple[str, bool]:
            created = conn.execute("SELECT 1 FROM ipam_discovery_snapshots WHERE collector = ? AND device_id = ? AND source_version = ?", (collector, dev_id, source_version)).fetchone() is None
            sid = _insert_snapshot(conn, collector=collector, device_id=dev_id, source_device_name=dev_name, scope=scope, source_version=source_version, projected_at=projected_at, **snap_kw)
            if created:
                result["snapshots_created"] += 1
                result[counter_key] += 1
            return sid, created
        for device_id in sorted(set(arps_by_device) | set(statuses)):
            status, rows = statuses.get(device_id), arps_by_device.get(device_id, [])
            metadata = _json_object(status.get("metadata_json")) if status else {}
            complete, cov_status, cov_reason = _arp_coverage_proof(status=status, sweep=sweep, rows=rows, now=now)
            if not rows and not complete: continue
            valid_times = [p for p, st in (_parse_time(r.get("last_updated")) for r in rows) if p and st == "valid"]
            observed_at = _iso(max(valid_times)) if valid_times and len(valid_times) == len(rows) else (_iso(_parse_time(status.get("last_success_at"))[0]) if not rows and complete and status else None)
            run_id, device = str(metadata.get("collection_run_id") or "").strip(), devices.get(device_id, {"id": device_id})
            scope = _resolve_device_scope(device, sites, vrfs, metadata if complete else {})
            scope_sig = _device_scope_sig(scope, device)
            rows_sig = _digest([[r.get("ip_address"), _normalized_mac(r.get("mac_address")), r.get("interface_name"), str(r.get("vlan_id") or ""), r.get("last_updated")] for r in rows])
            dev_name = str(device.get("device_name") or device_id)
            snapshot_id, created = _record_snap(
                "arp", device_id, dev_name, scope, f"run:{run_id}:scope:{scope_sig}" if complete and run_id else f"raw:{_digest([rows_sig, scope_sig])}",
                "complete_arp_snapshots" if complete else "unavailable_arp_snapshots",
                source_run_id=run_id, source_status=str(status.get("status") if status else "unknown"),
                coverage_status=cov_status, coverage_complete=complete, coverage_reason=cov_reason, entry_count=len(rows), observed_at=observed_at,
            )
            if not created:
                continue
            arp_items = []
            for row in rows:
                ip = _normalized_ip(row.get("ip_address"))
                mac = _normalized_mac(row.get("mac_address"))
                if not ip and not mac:
                    continue
                arp_items.append({
                    "ip": ip or None,
                    "mac": mac or None,
                    "interface_name": str(row.get("interface_name") or "").strip(),
                    "vlan": str(row.get("vlan_id") or "").strip(),
                    "raw_timestamp": row.get("last_updated"),
                })
            result["observations_created"] += _insert_observations_batch(conn, arp_items, snapshot_id=snapshot_id, source_type="arp", device_id=device_id, source_device_name=dev_name, scope=scope, projected_at=projected_at)
        for device_id, rows in sorted(macs_by_device.items()):
            norm_rows = [{"mac": mac, "interface_name": str(r.get("interface_name") or "").strip(), "vlan": str(r.get("vlan_id") or "").strip(), "entry_type": str(r.get("entry_type") or "").strip(), "last_updated": str(r.get("last_updated") or "")} for r in rows if (mac := _normalized_mac(r.get("mac_address")))]
            if not norm_rows: continue
            device = devices.get(device_id, {"id": device_id})
            scope, dev_name = _resolve_device_scope(device, sites, vrfs, {}), str(device.get("device_name") or device_id)
            valid_times = [p for p, st in (_parse_time(r.get("last_updated")) for r in norm_rows) if p and st == "valid"]
            snapshot_id, created = _record_snap(
                "mac", device_id, dev_name, scope, f"raw:{_digest([norm_rows, _device_scope_sig(scope, device)])}", "mac_positive_snapshots",
                source_run_id="", source_status="observed", coverage_status="unavailable", coverage_complete=False,
                coverage_reason="mac_collector_generation_not_recorded", entry_count=len(norm_rows),
                observed_at=_iso(max(valid_times)) if valid_times and len(valid_times) == len(norm_rows) else None,
            )
            if not created:
                continue
            mac_items = [
                {"ip": None, "mac": row["mac"], "interface_name": row["interface_name"], "vlan": row["vlan"], "raw_timestamp": row["last_updated"]}
                for row in norm_rows
            ]
            result["observations_created"] += _insert_observations_batch(conn, mac_items, snapshot_id=snapshot_id, source_type="mac", device_id=device_id, source_device_name=dev_name, scope=scope, projected_at=projected_at)
        conn.execute("DELETE FROM ipam_discovery_snapshots old WHERE old.projected_at < ? AND EXISTS (SELECT 1 FROM ipam_discovery_snapshots newer WHERE newer.collector = old.collector AND newer.device_id = old.device_id AND (newer.projected_at, newer.id) > (old.projected_at, old.id))", (retention_cutoff,))
        conn.commit()
        committed = True
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return result
    except Exception:
        if not committed:
            conn.rollback()
        logger.exception("IPAM discovery projection failed")
        raise
    finally:
        if lock_acquired:
            try:
                if not committed:
                    conn.rollback()
                conn.execute("SELECT pg_advisory_unlock(?, ?)", _PROJECTION_LOCK_KEY)
                conn.commit()
            except Exception:
                logger.warning("Failed to release IPAM discovery projection lock", exc_info=True)
        conn.close()

def _verify_observed_time(observed_raw: Any, expected_raw: Any) -> datetime:
    (observed_at, obs_state), (expected_at, exp_state) = _parse_time(observed_raw), _parse_time(expected_raw)
    if obs_state != "valid" or exp_state != "valid" or observed_at != expected_at or observed_at is None:
        raise ValueError("observation_version_changed")
    if _utc_now() - observed_at > timedelta(minutes=_recent_minutes()):
        raise ValueError("observation_not_current")
    return observed_at

def _load_projected_observations(conn, *, observation_id: str | None = None, ip: str | None = None, mac: str | None = None, history: bool = False) -> list[dict[str, Any]]:
    identity_filter, params = "", []
    if observation_id:
        row = conn.execute("SELECT source_identity_key FROM ipam_discovery_observations WHERE id = ?", (observation_id,)).fetchone()
        if not row: return []
        identity_filter += " AND o.source_identity_key = ?"
        params.append(str(row["source_identity_key"]))
    if ip is not None:
        identity_filter += " AND o.ip = ?"
        params.append(_normalized_ip(ip))
    if mac is not None:
        identity_filter += " AND o.mac = ?"
        params.append(_normalized_mac(mac))
    rank_filter = "" if history or observation_id else "WHERE ranked.row_num = 1"
    rows = conn.execute(
        f"""WITH ranked AS (
                SELECT o.*, s.collector, s.source_run_id, s.source_version, s.source_status, s.coverage_status, s.coverage_complete, s.coverage_reason,
                       s.observed_at AS snapshot_observed_at, s.projected_at AS snapshot_projected_at,
                       ROW_NUMBER() OVER (PARTITION BY o.source_identity_key ORDER BY o.projected_at DESC, s.projected_at DESC, o.id DESC) AS row_num
                  FROM ipam_discovery_observations o JOIN ipam_discovery_snapshots s ON s.id = o.snapshot_id WHERE 1=1 {identity_filter}
            )
            SELECT ranked.*, a.id AS assertion_id, a.subnet_id AS asserted_subnet_id, a.tenant_id AS asserted_tenant_id, a.site_id AS asserted_site_id,
                   a.vrf_id AS asserted_vrf_id, a.subnet_prefix AS asserted_subnet_prefix, a.current_subnet_id, a.current_subnet_tenant_id,
                   a.current_subnet_site_id, a.current_subnet_vrf_id, a.current_subnet_prefix, a.current_subnet_status, a.current_subnet_is_active, a.asserted_by, a.asserted_at
              FROM ranked LEFT JOIN LATERAL (
                    SELECT c.*, p.id AS current_subnet_id, p.tenant_id AS current_subnet_tenant_id, p.site_id AS current_subnet_site_id,
                           p.vrf_id AS current_subnet_vrf_id, p.prefix AS current_subnet_prefix, p.status AS current_subnet_status, p.is_active AS current_subnet_is_active
                      FROM ipam_discovery_scope_assertions c LEFT JOIN prefixes p ON p.id = c.subnet_id
                     WHERE c.source_identity_key = ranked.source_identity_key ORDER BY c.asserted_at DESC, c.id DESC LIMIT 1
              ) a ON TRUE {rank_filter} ORDER BY COALESCE(ranked.source_observed_at, ranked.projected_at) DESC, ranked.id DESC""",
        tuple(params),
    ).fetchall()
    return [dict(r) for r in rows]

def _ipam_address_index(conn) -> tuple[dict[tuple[str, str, str, str], list[dict[str, Any]]], list[dict[str, Any]]]:
    rows = conn.execute(
        """SELECT ip.id, ip.address, ip.hostname, ip.mac_address, ip.subnet_id, ip.status, ip.device_id, ip.interface_name,
                  ip.tenant_id AS ip_tenant_id, ip.vrf_id AS ip_vrf_id, ip.site_id AS ip_site_id, ip.address_space_id AS ip_address_space_id,
                  ip.source_ref, ip.created_at, ip.purpose, ip.device_type, ip.interface_id, p.prefix, p.name AS prefix_name,
                  p.tenant_id AS prefix_tenant_id, p.vrf_id AS prefix_vrf_id, p.site_id AS prefix_site_id, p.address_space_id AS prefix_address_space_id,
                  p.status AS prefix_status, p.is_active AS prefix_is_active, p.gateway_device_id AS prefix_gateway_device_id,
                  p.network_type, i.interface_type AS interface_type, i.interface_role AS linked_interface_role
             FROM ip_addresses ip LEFT JOIN prefixes p ON p.id = ip.subnet_id LEFT JOIN interfaces i ON i.id = ip.interface_id ORDER BY ip.id"""
    ).fetchall()
    by_scope: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    records: list[dict[str, Any]] = []
    for raw in rows:
        item = dict(raw)
        address = _normalized_ip(item.get("address"))
        if not address: continue
        ip_t, p_t = str(item.get("ip_tenant_id") or ""), str(item.get("prefix_tenant_id") or "")
        ip_s, p_s = str(item.get("ip_site_id") or ""), str(item.get("prefix_site_id") or "")
        ip_v, p_v = str(item.get("ip_vrf_id") or ""), str(item.get("prefix_vrf_id") or "")
        ip_as, p_as = str(item.get("ip_address_space_id") or ""), str(item.get("prefix_address_space_id") or "")
        conflicts = []
        if item.get("prefix"):
            if ip_t and p_t and ip_t != p_t: conflicts.append("tenant_mismatch")
            if ip_s and ip_s != p_s: conflicts.append("site_mismatch")
            if ip_v and ip_v != p_v: conflicts.append("vrf_mismatch")
            if ip_as and p_as and ip_as != p_as: conflicts.append("address_space_mismatch")
            tenant_id, site_id, vrf_id, address_space_id = p_t or DEFAULT_TENANT_ID, p_s, p_v, p_as or ip_as
        else:
            conflicts.append("parent_prefix_missing")
            tenant_id, site_id, vrf_id, address_space_id = ip_t or DEFAULT_TENANT_ID, ip_s, ip_v, ip_as
        item.update({
            "_address": address, "_tenant_id": tenant_id, "_site_id": site_id, "_vrf_id": vrf_id,
            "_scope_conflict": bool(conflicts), "_scope_conflict_reason": ",".join(conflicts),
            "_address_space_id": address_space_id, "_expected_source_device_id": str(item.get("prefix_gateway_device_id") or ""),
        })
        by_scope.setdefault((tenant_id, site_id, vrf_id, address), []).append(item)
        records.append(item)
    return by_scope, records

def _effective_scope(row: dict[str, Any]) -> dict[str, Any]:
    assertion_present, assertion_valid, assertion_reason = bool(row.get("assertion_id")), False, ""
    if assertion_present:
        try:
            cur_net, ass_net = ipaddress.ip_network(str(row.get("current_subnet_prefix") or ""), strict=False), ipaddress.ip_network(str(row.get("asserted_subnet_prefix") or ""), strict=False)
            obs_ip = ipaddress.ip_address(str(row.get("ip") or ""))
            assertion_valid = bool(
                row.get("current_subnet_id")
                and all(str(row.get(f"asserted_{k}") or "") == str(row.get(f"current_subnet_{k}") or "") for k in ("tenant_id", "site_id", "vrf_id"))
                and cur_net == ass_net and obs_ip.version == cur_net.version and obs_ip in cur_net
                and str(row.get("current_subnet_status") or "active") not in {"stale", "disabled"} and row.get("current_subnet_is_active") not in (False, 0)
            )
        except (TypeError, ValueError):
            assertion_valid = False
        if not assertion_valid: assertion_reason = "asserted_subnet_scope_or_prefix_changed"
    asserted = assertion_present and assertion_valid
    tenant_id, site_id, vrf_id = (row.get(f"asserted_{k}") if asserted else row.get(k) for k in ("tenant_id", "site_id", "vrf_id"))
    return {
        "tenant_id": str(tenant_id or "") or None, "site_id": str(site_id or "") or None, "vrf_id": str(vrf_id or ""),
        "scope_status": "resolved" if asserted else ("scope_pending" if assertion_present else str(row.get("scope_status") or "scope_pending")),
        "scope_resolution": "manual_assertion" if asserted else "source",
        "vrf_context_status": ("explicit_vrf" if vrf_id else "explicit_global") if asserted else str(row.get("vrf_context_status") or "unknown"),
        "scope_assertion_status": "valid" if asserted else ("invalid" if assertion_present else "none"),
        "scope_assertion_reason": assertion_reason,
        "subnet_id": row.get("asserted_subnet_id") if asserted else None, "subnet_prefix": row.get("asserted_subnet_prefix") if asserted else None,
    }

def _evidence_status(row: dict[str, Any], now: datetime) -> tuple[str, str, datetime | None]:
    ts_status = str(row.get("timestamp_status") or "unknown")
    observed_at, parsed_status = _parse_time(row.get("source_observed_at"))
    if ts_status != "valid" or parsed_status != "valid" or observed_at is None:
        return "unknown", (ts_status if ts_status != "valid" else parsed_status), None
    if str(row.get("scope_status") or "") == "conflict": return "conflict", "valid", observed_at
    recent_mins = _mac_recent_minutes() if str(row.get("source_type") or "") == "mac" else _recent_minutes()
    return ("recent" if now - observed_at <= timedelta(minutes=recent_mins) else "historical"), "valid", observed_at

def _decorate_observations(rows: list[dict[str, Any]], conn, now: datetime, ipam_by_scope_override: dict[tuple[str, str, str, str], list[dict[str, Any]]] | None = None) -> list[dict[str, Any]]:
    from services.ip_locator_service import endpoint_access_port_evidence, normalize_interface_name
    sites, vrfs = _catalog_scope(conn)
    ipam_by_scope = _ipam_address_index(conn)[0] if ipam_by_scope_override is None else ipam_by_scope_override
    access_port_cache, vlan_vrf_cache, local_mac_ports, access_vlan_cache, port_generation_cache = {}, {}, {}, {}, {}
    row_device_ids = sorted({str(r.get("source_device_id") or "").strip() for r in rows if r.get("source_device_id")})
    preloaded_ifaces_by_dev: dict[str, dict[str, list[dict[str, Any]]]] = {did: {} for did in row_device_ids}
    preloaded_topo_by_dev: dict[str, set[str]] = {did: set() for did in row_device_ids}
    if row_device_ids:
        marks = _in_ph(len(row_device_ids))
        for gen in conn.execute(
            f"SELECT device_id, status, transport, last_success_at, metadata_json FROM device_collection_status WHERE collector = 'endpoint_port_attributes' AND device_id IN ({marks})",
            tuple(row_device_ids),
        ).fetchall():
            gd = dict(gen)
            port_generation_cache[str(gd.get("device_id") or "")] = gd
        for did in row_device_ids:
            port_generation_cache.setdefault(did, {})
        for item in conn.execute(
            f"SELECT device_id, interface_name, access_vlan, last_seen FROM interfaces WHERE device_id IN ({marks})",
            tuple(row_device_ids),
        ).fetchall():
            it = dict(item)
            did = str(it.get("device_id") or "")
            norm_if = normalize_interface_name(str(it.get("interface_name") or "")).lower()
            if did in preloaded_ifaces_by_dev and norm_if:
                preloaded_ifaces_by_dev[did].setdefault(norm_if, []).append(it)
        for tl in conn.execute(
            f"SELECT source_device_id, source_port, target_device_id, target_port FROM topology_links WHERE source_device_id IN ({marks}) OR target_device_id IN ({marks})",
            tuple(row_device_ids + row_device_ids),
        ).fetchall():
            for side in ("source", "target"):
                edev = str(tl[f"{side}_device_id"] or "")
                ename = normalize_interface_name(str(tl[f"{side}_port"] or "")).strip().lower()
                if edev in preloaded_topo_by_dev and ename:
                    preloaded_topo_by_dev[edev].add(ename)
    def matches_access_vlan(row: dict[str, Any], vlan: str) -> bool:
        device_id, name = str(row.get('source_device_id') or ''), normalize_interface_name(str(row.get('interface_name') or '')).lower()
        key = (device_id, name, str(row.get('source_observed_at') or ''))
        if key not in access_vlan_cache:
            gen = port_generation_cache.get(device_id, {})
            gen_ports = _json_object(gen.get('metadata_json')).get('interfaces') or []
            access_vlan_cache[key] = set()
            if gen.get('status') != 'success' or gen.get('transport') != 'snmp' or name not in {normalize_interface_name(str(i)).lower() for i in gen_ports}: return False
            (mac_time, mac_state), (gen_time, gen_state) = _parse_time(row.get('source_observed_at')), _parse_time(gen.get('last_success_at'))
            if not mac_time or mac_state != 'valid' or not gen_time or gen_state != 'valid' or abs(gen_time - mac_time) > timedelta(minutes=5): return False
            for item in preloaded_ifaces_by_dev.get(device_id, {}).get(name, ()):
                attr_time, attr_state = _parse_time(item['last_seen'])
                if attr_state == 'valid' and attr_time and abs(attr_time - mac_time) <= timedelta(minutes=5):
                    access_vlan_cache[key].add(_normalize_vlan_number(item['access_vlan']))
        return access_vlan_cache[key] == {vlan}
    def access_port_status(row: dict[str, Any]) -> str:
        device_id, iface_name = str(row.get('source_device_id') or ''), str(row.get('interface_name') or '')
        key = (device_id, iface_name)
        if key not in access_port_cache:
            norm_name = normalize_interface_name(iface_name).strip().lower()
            if not device_id or not norm_name:
                access_port_cache[key] = 'unknown'
            elif not preloaded_ifaces_by_dev.get(device_id, {}).get(norm_name):
                access_port_cache[key] = 'uplink' if norm_name in preloaded_topo_by_dev.get(device_id, ()) else 'unknown'
            else:
                access_port_cache[key] = endpoint_access_port_evidence(conn, *key)
        return access_port_cache[key]
    conflict_groups, recent_arp_counts, current_mac_ports, recent_window = {}, {}, {}, timedelta(minutes=_recent_minutes())
    for row in rows:
        scope = _effective_scope(row)
        ev_status, _ts, observed_at = _evidence_status(row, now)
        if row.get("source_type") == "arp" and row.get("ip"):
            if scope["scope_status"] == "resolved" and ev_status == "recent" and observed_at is not None:
                key = (str(scope["tenant_id"] or ""), str(scope["site_id"] or ""), str(scope["vrf_id"] or ""), str(row.get("ip") or ""))
                recent_arp_counts[key] = recent_arp_counts.get(key, 0) + 1
                if row.get("mac"): conflict_groups.setdefault(key, set()).add(_normalized_mac(row.get("mac")))
        elif row.get("source_type") == "mac":
            if ev_status != "recent" or not observed_at or scope.get("scope_status") not in {"resolved", "scope_pending"} or now - observed_at > recent_window or not scope.get("tenant_id") or not scope.get("site_id"): continue
            mac, vlan = _normalized_mac(row.get("mac")), _normalize_vlan_number(row.get('vlan'))
            if not mac or not vlan or access_port_status(row) != 'access': continue
            if scope.get('vrf_context_status') == 'unknown' and scope.get('scope_status') == 'scope_pending' and matches_access_vlan(row, vlan):
                local_mac_ports.setdefault((str(scope['tenant_id']), str(scope['site_id']), str(row.get('source_device_id') or ''), vlan, mac), []).append(row)
            if scope.get('vrf_context_status') in {'explicit_vrf', 'explicit_global'} and scope.get('scope_status') == 'resolved':
                assoc_vrf = str(scope.get('vrf_id') or '')
            elif scope.get('vrf_context_status') == 'unknown':
                from services.ip_locator_service import endpoint_vlan_vrf_key
                vlan_scope = (str(scope['tenant_id']), str(scope['site_id']), vlan)
                if vlan_scope not in vlan_vrf_cache: vlan_vrf_cache[vlan_scope] = endpoint_vlan_vrf_key(conn, *vlan_scope)
                if vlan_vrf_cache[vlan_scope] is None: continue
                assoc_vrf = vlan_vrf_cache[vlan_scope][1]
            else:
                continue
            current_mac_ports.setdefault((str(scope["tenant_id"]), str(scope["site_id"]), assoc_vrf, vlan, mac), []).append(row)
    conflict_keys = {k for k, macs in conflict_groups.items() if len(macs - {""}) > 1}
    decorated: list[dict[str, Any]] = []
    for row in rows:
        scope = _effective_scope(row)
        ev_status, ts_status, observed_at = _evidence_status(row, now)
        if scope["scope_status"] == "conflict": ev_status = "conflict"
        ip, mac = _normalized_ip(row.get("ip")), _normalized_mac(row.get("mac"))
        tenant_id, site_id, vrf_id = str(scope.get("tenant_id") or ""), str(scope.get("site_id") or ""), str(scope.get("vrf_id") or "")
        conflict_key = (tenant_id, site_id, vrf_id, ip)
        if row.get("source_type") == "arp" and conflict_key in conflict_keys: ev_status = scope["scope_status"] = "conflict"
        site, vrf = sites.get(site_id, {}), (vrfs.get(vrf_id, {}) if vrf_id else {})
        all_matches = ipam_by_scope.get(conflict_key, []) if ip else []
        ipam_conflict = any(i.get("_scope_conflict") for i in all_matches)
        matches = [i for i in all_matches if not i.get("_scope_conflict")]
        selected_ipam = matches[0] if (len(matches) == 1 and not ipam_conflict and scope['scope_status'] == 'resolved') else None
        reg_status = "registered" if selected_ipam else ("scope_pending" if (not ip or scope["scope_status"] != "resolved" or ipam_conflict) else "unregistered")
        is_access_obs = row.get('source_type') == 'mac' and access_port_status(row) == 'access'
        switch_id, switch_name, switch_port = (row.get("source_device_id"), row.get("source_device_name"), row.get("interface_name")) if is_access_obs else ("", "", "")
        mac_observed_at, location_basis = (row.get("source_observed_at") if row.get("source_type") == "mac" else ""), ''
        if row.get("source_type") == "arp" and mac and row.get("vlan") and site_id and tenant_id:
            if scope.get("scope_status") == "resolved" and scope.get("vrf_context_status") in {"explicit_vrf", "explicit_global"}:
                uniq = {(str(c.get("source_device_id") or ""), str(c.get("interface_name") or "")): c for c in current_mac_ports.get((tenant_id, site_id, vrf_id, _normalize_vlan_number(row.get('vlan')), mac), [])}
                if len(uniq) == 1:
                    c = next(iter(uniq.values()))
                    switch_id, switch_name, switch_port, mac_observed_at, location_basis = c.get("source_device_id"), c.get("source_device_name"), c.get("interface_name"), c.get("source_observed_at"), 'scoped_vlan_mac_access'
            if not switch_port and scope.get('scope_status') == 'scope_pending' and scope.get('vrf_context_status') == 'unknown' and ev_status == 'recent' and observed_at:
                local_key = (tenant_id, site_id, str(row.get('source_device_id') or ''), _normalize_vlan_number(row.get('vlan')), mac)
                uniq = {str(c.get('interface_name') or ''): c for c in local_mac_ports.get(local_key, []) if (ct := _parse_time(c.get('source_observed_at')))[1] == 'valid' and ct[0] and abs(ct[0] - observed_at) <= timedelta(minutes=5)}
                if len(uniq) == 1:
                    c = next(iter(uniq.values()))
                    switch_id, switch_name, switch_port, mac_observed_at, location_basis = c.get('source_device_id'), c.get('source_device_name'), c.get('interface_name'), c.get('source_observed_at'), 'same_device_vlan_mac_access'
        site_label, ipam_mac_norm = str(site.get("site_name") or site.get("site_code") or ""), _normalized_mac((selected_ipam or {}).get("mac_address"))
        decorated.append({
            "id": str(row.get("id") or ""), "observation_id": str(row.get("id") or ""), "ip": ip or None, "mac": mac or None,
            "tenant_id": tenant_id or None, "site_id": site_id or None, "site_name": site_label, "site": site_label, "vrf_id": vrf_id,
            "vrf_name": str(vrf.get("vrf_name") or ("全局/默认" if scope.get("vrf_context_status") == "explicit_global" else "")),
            "vrf_context_status": scope["vrf_context_status"], "source_vrf_context_status": str(row.get("vrf_context_status") or "unknown"),
            "scope_assertion_status": scope["scope_assertion_status"], "scope_status": scope["scope_status"], "scope_resolution": scope["scope_resolution"],
            "registration_status": reg_status, "ipam_scope_status": "conflict" if ipam_conflict else ("resolved" if selected_ipam else "unmatched"),
            "ip_mac_conflict": row.get("source_type") == "arp" and conflict_key in conflict_keys,
            "subnet_id": (selected_ipam or {}).get("subnet_id") or scope.get("subnet_id"),
            "subnet_prefix": (selected_ipam or {}).get("prefix") or scope.get("subnet_prefix") or "",
            "source_type": str(row.get("source_type") or ""), "source_device_id": str(row.get("source_device_id") or ""),
            "source_device_name": str(row.get("source_device_name") or row.get("source_device_id") or ""),
            "source_interface_name": str(row.get('interface_name') or ''), "switch_id": str(switch_id or ""), "switch_name": str(switch_name or ""),
            "switch_port": str(switch_port or ""), "switch_location_status": "matched" if switch_id and switch_port else "pending",
            "switch_location_basis": location_basis, "vlan": str(row.get("vlan") or ""), "observed_at": str(row.get("source_observed_at") or ""),
            "mac_observed_at": str(mac_observed_at or ""), "projected_at": str(row.get("projected_at") or ""), "evidence_status": ev_status,
            "timestamp_status": ts_status, "hostname": str((selected_ipam or {}).get("hostname") or ""),
            "hostname_source": "ipam" if (selected_ipam or {}).get("hostname") else "", "coverage_status": str(row.get("coverage_status") or "unavailable"),
            "coverage_complete": bool(row.get("coverage_complete")), "coverage_reason": str(row.get("coverage_reason") or ""),
            "source_run_id": str(row.get("source_run_id") or ""), "source_version": str(row.get("source_version") or ""),
            "source_identity_key": str(row.get("source_identity_key") or ""), "ipam_address_id": (selected_ipam or {}).get("id") or "",
            "ipam_mac": (selected_ipam or {}).get("mac_address") or "", "observed_mac": mac or "",
            "mac_mismatch": bool(selected_ipam and ipam_mac_norm and mac and ipam_mac_norm != mac),
            "calibration_safe": bool(row.get("source_type") == "arp" and scope["scope_status"] == "resolved" and ev_status == "recent" and ts_status == "valid" and recent_arp_counts.get(conflict_key) == 1 and conflict_key not in conflict_keys and selected_ipam and not selected_ipam.get("_scope_conflict") and selected_ipam.get("status") not in {"available", "released"} and selected_ipam.get("mac_address") and mac and ipam_mac_norm != mac),
        })
    return decorated

def _list_filter(item: dict[str, Any], *, site_id: str, vrf_id: str, device_id: str, query: str, kind: str, evidence_status: str, registration_status: str) -> bool:
    if site_id and str(item.get("site_id") or "") != site_id: return False
    if vrf_id == "__unknown__":
        if item.get("vrf_context_status") != "unknown": return False
    elif vrf_id and str(item.get("vrf_id") or "") != vrf_id: return False
    if device_id and device_id not in {str(item.get("source_device_id") or ""), str(item.get("switch_id") or ""), *(str(v) for v in item.get("source_device_ids", []))}: return False
    if (kind == "ip" and not item.get("ip")) or (kind == "mac" and (item.get("source_type") != "mac" or not item.get("mac"))): return False
    if evidence_status == "scope_pending":
        if item.get("scope_status") == "resolved": return False
    elif evidence_status == "conflict":
        if not item.get("ip_mac_conflict"): return False
    elif evidence_status and item.get("evidence_status") != evidence_status: return False
    if registration_status and item.get("registration_status") != registration_status: return False
    return not query or query in " ".join(str(v or "") for v in item.values()).lower()

def _supersede_older_endpoint_context_observations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For one tenant/site/IP/MAC/VLAN identity, keep the latest sample."""
    groups: dict[tuple[str, ...], list[tuple[int, datetime, tuple[str, ...], str, str]]] = {}
    for index, item in enumerate(items):
        if str(item.get("source_type") or "") not in {"arp", "ndp"} or not item.get("ip") or not item.get("mac") or not item.get("source_device_id"): continue
        observed_at, ts_status = _parse_time(item.get("observed_at"))
        if ts_status != "valid" or observed_at is None: continue
        space_id, dev_id = str(item.get("address_space_id") or "").strip(), str(item.get("source_device_id") or "").strip()
        identity = (str(item.get("source_type") or ""), str(item.get("tenant_id") or ""), str(item.get("site_id") or ""), str(item.get("ip") or ""), _normalized_mac(item.get("mac")), str(item.get("vlan") or ""))
        context = (str(item.get("scope_status") or ""), space_id, str(item.get("vrf_id") or ""), dev_id, str(item.get("context_source") or ""), str(item.get("context_type") or ""), str(item.get("local_context_key") or ""))
        groups.setdefault(identity, []).append((index, observed_at, context, space_id, dev_id))
    superseded: set[int] = set()
    for group in groups.values():
        if len(group) < 2: continue
        for idx, obs_at, ctx, old_space, old_dev in group:
            newer = [(o_at, o_ctx) for _oi, o_at, o_ctx, new_space, new_dev in group if o_at > obs_at and o_ctx != ctx and ((old_space == new_space) if (old_space and new_space) else (old_dev == new_dev))]
            if newer and len({c for t, c in newer if t == max(t for t, _ in newer)}) == 1:
                superseded.add(idx)
    return [item for i, item in enumerate(items) if i not in superseded]

def _terminal_identity_key(item: dict[str, Any]) -> tuple[Any, ...]:
    if (item.get("scope_status") == "resolved" or item.get('vrf_context_inferred')) and item.get("ip"):
        return ("ip", item.get("tenant_id"), item.get("site_id"), item.get("vrf_id"), item.get("ip"), _normalized_mac(item.get("mac")))
    if item.get("scope_status") == "resolved" and not item.get("ip") and item.get("mac") and item.get('switch_location_status') == 'matched':
        return ("mac", item.get("tenant_id"), item.get("site_id"), item.get("vrf_id"), _normalized_mac(item.get("mac")), item.get("vlan"), item.get("switch_id"), item.get("switch_port"))
    return ("source", item.get("source_type"), item.get("tenant_id"), item.get("site_id"), item.get("vrf_id"), item.get("source_device_id"), item.get("ip"), _normalized_mac(item.get("mac")), item.get("vlan"), item.get("switch_port"), item.get('source_interface_name'))

def _collapse_terminal_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for item in items:
        grouped.setdefault(_terminal_identity_key(item), []).append(item)
    collapsed = []
    for group in grouped.values():
        group.sort(key=lambda i: (i.get("observed_at") or i.get("projected_at") or "", i.get("id") or ""), reverse=True)
        devs = {str(e.get("source_device_id") or ""): str(e.get("source_device_name") or e.get("source_device_id") or "") for e in group if e.get("source_device_id")}
        collapsed.append({**group[0], "source_device_ids": sorted(devs), "source_device_names": [devs[k] for k in sorted(devs)], "source_evidence_count": len(group), "calibration_safe": bool(group[0].get("calibration_safe") and len(group) == 1)})
    return collapsed

def _normalize_vlan_number(value: Any) -> str:
    text = str(value or '').strip()
    return str(int(text)) if text.isdigit() and 1 <= int(text) <= 4094 else ''

def _infrastructure_addresses(conn) -> set[tuple[str, str, str, str]]:
    owned: set[tuple[str, str, str, str]] = set()
    rows = conn.execute("SELECT tenant_id, site_id, vrf_id, gateway AS address FROM prefixes WHERE COALESCE(is_active, 1) = 1 AND COALESCE(gateway, '') <> '' UNION ALL SELECT p.tenant_id, p.site_id, p.vrf_id, a.address FROM ip_addresses a JOIN prefixes p ON p.id = a.subnet_id WHERE a.source_type = 'interface_collection'").fetchall()
    for r in rows:
        if (addr := _normalized_ip(r.get('address'))) and r.get('site_id'):
            owned.add((str(r.get('tenant_id') or DEFAULT_TENANT_ID), str(r['site_id']), str(r.get('vrf_id') or ''), addr))
    from services.ipam_service import _current_cmdb_interface_ip_observations
    devices, sites, vrfs = _device_catalog(conn)
    for sc, raw_ip in (
        *((devices.get(str(r['id']), {}), r.get('ip_address')) for r in conn.execute("SELECT id, ip_address FROM devices WHERE COALESCE(ip_address, '') <> ''").fetchall()),
        *((_resolve_device_scope(devices.get(str(r.get('device_id') or ''), {}), sites, vrfs), r.get('ip_address')) for r in _current_cmdb_interface_ip_observations(conn)),
    ):
        if (addr := _normalized_ip(raw_ip)) and sc.get('site_id') and sc.get('scope_status') != 'conflict':
            owned.add((str(sc.get('tenant_id') or DEFAULT_TENANT_ID), str(sc['site_id']), '', addr))
    return owned

def _load_active_prefix_scopes(conn) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    rows = conn.execute("SELECT p.id, p.prefix, p.tenant_id, p.site_id, p.vrf_id, p.network_type, p.status, p.is_active, p.vlan_id, vl.vlan_id AS vlan_number, vl.status AS vlan_status, vl.site_id AS vlan_site_id, vl.tenant_id AS vlan_tenant_id FROM prefixes p LEFT JOIN vlans vl ON vl.id = p.vlan_id WHERE COALESCE(p.is_active, 1) = 1").fetchall()
    prefixes_by_scope: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for raw in rows:
        r = dict(raw)
        try: network = ipaddress.ip_network(str(r.get('prefix') or ''), strict=False)
        except ValueError: continue
        tid, sid, vlan_id, vlan_num = str(r.get('tenant_id') or DEFAULT_TENANT_ID), str(r.get('site_id') or ''), str(r.get('vlan_id') or ''), _normalize_vlan_number(r.get('vlan_number'))
        vlan_valid = bool(vlan_id and vlan_num and str(r.get('vlan_status') or '').strip().lower() == 'active' and (not r.get('vlan_site_id') or str(r.get('vlan_site_id')) == sid) and (not r.get('vlan_tenant_id') or str(r.get('vlan_tenant_id')) == tid))
        scope = (tid, sid, str(r.get('vrf_id') or ''))
        prefixes_by_scope.setdefault(scope, []).append({'id': str(r.get('id') or ''), 'network': network, 'vrf_id': scope[2], 'network_type': str(r.get('network_type') or ''), 'active': str(r.get('status') or 'active').strip().lower() == 'active', 'vlan_id': vlan_id, 'vlan_number': vlan_num, 'vlan_scope_valid': vlan_valid})
    return prefixes_by_scope

def _match_business_vlan_scope(item: dict[str, Any], prefixes_by_scope: dict[tuple[str, str, str], list[dict[str, Any]]]) -> dict[str, Any] | None:
    src_vrf = str(item.get('vrf_context_status') or 'unknown')
    inferred_global = src_vrf == 'unknown' and item.get('scope_status') == 'scope_pending'
    explicitly_scoped = src_vrf in {'explicit_vrf', 'explicit_global'} and item.get('scope_status') in {'resolved', 'conflict'}
    tid, sid = str(item.get('tenant_id') or ''), str(item.get('site_id') or '')
    if not (inferred_global or explicitly_scoped) or not tid or not sid: return None
    scoped_prefixes = [p for (pt, ps, _), rows in prefixes_by_scope.items() if pt == tid and ps == sid for p in rows] if inferred_global else prefixes_by_scope.get((tid, sid, str(item.get('vrf_id') or '')), [])
    obs_vlan = _normalize_vlan_number(item.get('vlan'))
    if item.get('ip'):
        try: addr = ipaddress.ip_address(str(item.get('ip')))
        except ValueError: return None
        cands = [p for p in scoped_prefixes if addr.version == p['network'].version and addr in p['network']]
        if not cands: return None
        max_len = max(p['network'].prefixlen for p in cands)
        most_spec = [p for p in cands if p['network'].prefixlen == max_len]
        if len(most_spec) != 1: return None
        p = most_spec[0]
        net = p['network']
        if (inferred_global and p['vrf_id']) or not p['active'] or not is_business_utilization_network(p['network_type']) or net.num_addresses <= 2: return None
        if (addr.version == 4 and addr in {net.network_address, net.broadcast_address}) or not obs_vlan: return None
        if p['vlan_id'] and (not p['vlan_scope_valid'] or obs_vlan != p['vlan_number']): return None
        return {'inferred_global': inferred_global}
    if inferred_global or item.get('source_type') != 'mac' or not obs_vlan: return None
    vlan_prefixes = [p for p in scoped_prefixes if p['vlan_scope_valid'] and p['vlan_number'] == obs_vlan]
    return {'inferred_global': False} if vlan_prefixes and all(p['active'] and is_business_utilization_network(p['network_type']) for p in vlan_prefixes) else None

def _evidence_observation_dict(item: dict[str, Any], *, interface_name: str, observation_source: str | None = None, projected_at: str | None = None) -> dict[str, Any]:
    obs = {
        "observation_id": item["id"], "source_type": item["source_type"], "source_device_id": item["source_device_id"],
        "source_device_name": item["source_device_name"], "interface_name": interface_name, "interface_id": None,
        "vlan": item["vlan"], "ip": item["ip"], "mac": item["mac"], "observed_at": item["observed_at"],
        "projected_at": item["projected_at"] if projected_at is None else projected_at,
        "timestamp_status": item["timestamp_status"], "scope_status": item["scope_status"],
        "vrf_context_status": item["vrf_context_status"], "coverage_status": item["coverage_status"],
        "coverage_complete": item["coverage_complete"], "coverage_reason": item["coverage_reason"],
        "source_run_id": item["source_run_id"], "source_version": item["source_version"], "source_identity_key": item["source_identity_key"],
    }
    if observation_source is not None:
        obs["observation_source"] = observation_source
    return obs

def _apply_mac_calibration(conn, address: dict[str, Any], *, ipam_address_id: str, expected_mac_address: str, observed_mac: Any) -> tuple[str, str]:
    cur_mac, exp_mac, obs_mac = _normalized_mac(address.get("mac_address")), _normalized_mac(expected_mac_address), _normalized_mac(observed_mac)
    if cur_mac != exp_mac: raise ValueError("ipam_mac_version_changed")
    if not obs_mac or obs_mac == cur_mac: raise ValueError("mac_calibration_not_required")
    conn.execute("UPDATE ip_addresses SET mac_address = ?, updated_at = ?, revision = revision + 1 WHERE id = ?", (obs_mac, _iso_now(), ipam_address_id))
    return cur_mac, obs_mac

def list_discovered_endpoints(
    *, site_id: str = "", vrf_id: str = "", device_id: str = "", q: str = "",
    kind: str = "all", evidence_status: str = "", registration_status: str = "",
    network_scope: str = "all", page: int = 1, page_size: int = 20, visible_scopes: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    if network_scope not in {"all", "business_vlan"}:
        raise ValueError("Unsupported discovered endpoint network_scope")
    with _db_conn() as conn:
        now = _utc_now()
        raw_rows = _load_projected_observations(conn)
        items = _decorate_observations(raw_rows, conn, now)
        if network_scope == "business_vlan":
            prefixes_by_scope, infra_addrs, scoped_items = _load_active_prefix_scopes(conn), _infrastructure_addresses(conn), []
            for item in items:
                match = _match_business_vlan_scope(item, prefixes_by_scope)
                if match is None or _is_virtual_gateway_mac(item.get('mac')): continue
                if item.get('ip') and (str(item.get('tenant_id') or ''), str(item.get('site_id') or ''), str(item.get('vrf_id') or ''), str(item.get('ip') or '')) in infra_addrs: continue
                scoped_item = dict(item)
                if match['inferred_global']:
                    scoped_item.update({'vrf_id': '', 'vrf_name': '全局/默认', 'vrf_context_status': 'inferred_global', 'scope_resolution': 'business_prefix_unique_default_vrf', 'vrf_context_inferred': True})
                scoped_items.append(scoped_item)
            items = scoped_items
        visible_items = [i for i in items if visible_scopes is None or (str(i.get("tenant_id") or ""), str(i.get("site_id") or "")) in visible_scopes]
        filtered_src = [i for i in visible_items if _list_filter(i, site_id=site_id.strip(), vrf_id=vrf_id.strip(), device_id=device_id.strip(), query=q.strip().lower(), kind=kind, evidence_status=evidence_status, registration_status=registration_status)]
        filtered = _collapse_terminal_items(filtered_src)
        filtered.sort(key=lambda i: (i.get("observed_at") or i.get("projected_at") or "", i.get("id") or ""), reverse=True)
        page_items, total, safe_page, safe_page_size, has_more = _paginate(filtered, page, page_size)
        site_cat, vrf_cat = _catalog_scope(conn)
        site_options = _option_list({v: str(site_cat.get(v, {}).get("site_name") or site_cat.get(v, {}).get("site_code") or v) for v in {str(i.get("site_id") or "") for i in visible_items if i.get("site_id")}})
        vrf_options = _option_list({v: ("全局/默认" if not v else str(vrf_cat.get(v, {}).get("vrf_name") or v)) for v in {str(i.get("vrf_id") or "") for i in visible_items if i.get("vrf_context_status") != "unknown"}})
        if any(i.get("vrf_context_status") == "unknown" for i in visible_items):
            vrf_options.append({"id": "__unknown__", "name": "范围待确认"})
        devs_by_id = {str(kid): str(kname or kid) for item in filtered_src for kid, kname in ((item.get("source_device_id"), item.get("source_device_name")), (item.get("switch_id"), item.get("switch_name"))) if kid}
        ev_dev_ids = sorted({str(i.get("source_device_id") or "") for i in filtered_src if i.get("source_type") == "arp" and i.get("source_device_id")})
        latest_success_at = ""
        if ev_dev_ids:
            st_rows = conn.execute(f"SELECT device_id, last_success_at FROM device_collection_status WHERE collector = 'arp' AND status = 'success' AND device_id IN ({_in_ph(len(ev_dev_ids))})", tuple(ev_dev_ids)).fetchall()
            dev_cat, site_cat, vrf_cat = _device_catalog(conn)
            times = [
                p for st in st_rows
                if (visible_scopes is None or (str((sc := _resolve_device_scope(dev_cat.get(str(st.get("device_id") or ""), {}), site_cat, vrf_cat)).get("tenant_id") or ""), str(sc.get("site_id") or "")) in visible_scopes)
                and (pt := _parse_time(st.get("last_success_at")))[1] == "valid" and (p := pt[0]) is not None
            ]
            latest_success_at = _iso(max(times)) if times else ""
        arp_items = [i for i in filtered if i.get("ip")]
        full_cov = bool(arp_items) and all(i.get("scope_status") == "resolved" and i.get("coverage_complete") and i.get("source_vrf_context_status") in {"explicit_vrf", "explicit_global"} and i.get("evidence_status") == "recent" for i in arp_items)
        return {
            "items": page_items, "total": total, "page": safe_page, "page_size": safe_page_size, "has_more": has_more,
            "summary": {
                "discovered_ip_count": len(arp_items), "recent_ip_count": sum(1 for i in arp_items if i.get("evidence_status") == "recent"),
                "mac_only_count": sum(1 for i in filtered if i.get("mac") and not i.get("ip")),
                "registered_count": sum(1 for i in filtered if i.get("registration_status") == "registered"),
                "unregistered_count": sum(1 for i in filtered if i.get("registration_status") == "unregistered"),
                "scope_pending_count": sum(1 for i in filtered if i.get("scope_status") != "resolved"),
                "conflict_count": sum(1 for i in filtered if i.get("evidence_status") == "conflict"),
                "coverage_status": "complete" if full_cov else ("partial" if filtered else "unavailable"),
                "coverage_reason": "仅显示已投影的源记录；范围不明或无法证明完整代次的采集不会用于判断缺席。",
                "source_last_success_at": latest_success_at,
            },
            "sites": site_options, "vrfs": vrf_options, "devices": _option_list(devs_by_id), "network_scope": network_scope,
        }

def get_discovered_endpoint(observation_id: str, *, visible_scopes: set[tuple[str, str]] | None = None) -> dict[str, Any] | None:
    with _db_conn() as conn:
        now = _utc_now()
        latest = next((i for i in _decorate_observations(_load_projected_observations(conn), conn, now) if i.get("id") == observation_id), None)
        if not latest: return None
        if visible_scopes is not None and (str(latest.get("tenant_id") or ""), str(latest.get("site_id") or "")) not in visible_scopes:
            return None
        raw_rows = _load_projected_observations(conn, ip=latest["ip"], mac=latest.get("mac"), history=True) if (latest.get("scope_status") == "resolved" and latest.get("ip")) else _load_projected_observations(conn, observation_id=observation_id, history=True)
        latest_key, evidence = _terminal_identity_key(latest), []
        for item, row in zip(_decorate_observations(raw_rows, conn, now), raw_rows):
            if visible_scopes is not None and (str(item.get("tenant_id") or ""), str(item.get("site_id") or "")) not in visible_scopes:
                continue
            scoped_mac = bool(
                latest.get("scope_status") == "resolved" and latest.get("vrf_context_status") in {"explicit_vrf", "explicit_global"}
                and item.get("source_type") == "mac" and item.get("scope_status") == "resolved"
                and item.get("vrf_context_status") in {"explicit_vrf", "explicit_global"}
                and all(item.get(f) == latest.get(f) for f in ("mac", "tenant_id", "site_id", "vrf_id", "vlan"))
            )
            if _terminal_identity_key(item) == latest_key or scoped_mac:
                evidence.append(_evidence_observation_dict(item, interface_name=str(row.get("interface_name") or "")))
        return {**latest, "source_evidence_count": len(evidence), "observations": evidence}

def _acquire_projection_lock(conn) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(?, ?)", _PROJECTION_LOCK_KEY)

def _assert_latest_raw_arp_observation(conn, row: dict[str, Any]) -> None:
    if str(row.get("source_type") or "") != "arp" or not row.get("ip"): raise ValueError("registration_requires_ip_observation")
    latest = conn.execute("SELECT o.id FROM ipam_discovery_observations o JOIN ipam_discovery_snapshots s ON s.id = o.snapshot_id WHERE o.source_identity_key = ? ORDER BY o.projected_at DESC, s.projected_at DESC, o.id DESC LIMIT 1", (str(row.get("source_identity_key") or ""),)).fetchone()
    if not latest or str(latest["id"]) != str(row.get("id") or ""): raise ValueError("observation_version_changed")
    if conn.execute("SELECT id FROM ipam_discovery_observations WHERE source_type = 'arp' AND source_device_id = ? AND ip = ? AND projected_at > ? AND COALESCE(tenant_id, '') = COALESCE(?, '') AND COALESCE(site_id, '') = COALESCE(?, '') AND COALESCE(vrf_id, '') = COALESCE(?, '') AND vrf_context_status = ? LIMIT 1", (row.get("source_device_id"), row.get("ip"), row.get("projected_at"), row.get("tenant_id"), row.get("site_id"), row.get("vrf_id"), row.get("vrf_context_status") or "unknown")).fetchone():
        raise ValueError("observation_version_changed")
    raw_rows = conn.execute("SELECT ip_address, mac_address, interface_name, vlan_id, last_updated FROM arp_table WHERE device_id = ? AND ip_address = ? ORDER BY id FOR SHARE", (row.get("source_device_id"), row.get("ip"))).fetchall()
    if len(raw_rows) != 1: raise ValueError("observation_no_longer_in_source_snapshot")
    raw = dict(raw_rows[0])
    (src_t, src_st), (exp_t, exp_st) = _parse_time(raw.get("last_updated")), _parse_time(row.get("source_observed_at"))
    if src_st != "valid" or exp_st != "valid" or src_t != exp_t or _normalized_mac(raw.get("mac_address")) != _normalized_mac(row.get("mac")) or str(raw.get("interface_name") or "").strip() != str(row.get("interface_name") or "").strip() or str(raw.get("vlan_id") or "").strip() != str(row.get("vlan") or "").strip():
        raise ValueError("observation_version_changed")

def register_discovered_observation(*, observation_id: str, subnet_id: str, expected_observed_at: str, confirmed_scope: bool, requested_by: str) -> dict[str, Any]:
    if not confirmed_scope: raise ValueError("scope_confirmation_required")
    with _db_conn(rollback_on_error=True) as conn:
        _acquire_projection_lock(conn)
        raw = conn.execute("SELECT o.*, s.source_run_id, s.coverage_status, s.coverage_complete, s.coverage_reason, s.source_status FROM ipam_discovery_observations o JOIN ipam_discovery_snapshots s ON s.id = o.snapshot_id WHERE o.id = ? FOR UPDATE OF o", (observation_id,)).fetchone()
        if not raw: raise LookupError("observation_not_found")
        row = dict(raw)
        _assert_latest_raw_arp_observation(conn, row)
        _verify_observed_time(row.get("source_observed_at"), expected_observed_at)
        if row.get("scope_status") == "conflict": raise ValueError("observation_scope_conflict")
        if not row.get("tenant_id") or not row.get("site_id"): raise ValueError("source_site_tenant_not_verified")
        prefix_row = conn.execute("SELECT * FROM prefixes WHERE id = ? FOR UPDATE", (subnet_id,)).fetchone()
        if not prefix_row: raise LookupError("subnet_not_found")
        prefix = dict(prefix_row)
        p_tenant, p_site, p_vrf = str(prefix.get("tenant_id") or DEFAULT_TENANT_ID), str(prefix.get("site_id") or ""), str(prefix.get("vrf_id") or "")
        if _prefix_inactive(prefix, require_active_status=False): raise ValueError("subnet_not_active")
        if p_tenant != str(row.get("tenant_id") or "") or not p_site or p_site != str(row.get("site_id") or ""): raise ValueError("subnet_scope_does_not_match_source")
        raw_ctx = str(row.get("vrf_context_status") or "unknown")
        if raw_ctx == "invalid_vrf": raise ValueError("source_vrf_context_invalid")
        if raw_ctx == "explicit_vrf" and p_vrf != str(row.get("vrf_id") or ""): raise ValueError("subnet_vrf_does_not_match_source")
        if raw_ctx == "explicit_global" and p_vrf: raise ValueError("subnet_vrf_does_not_match_global_source")
        ip = _normalized_ip(row.get("ip"))
        try: network = ipaddress.ip_network(str(prefix.get("prefix") or ""), strict=False)
        except ValueError as exc: raise ValueError("subnet_prefix_invalid") from exc
        if not ip or ipaddress.ip_address(ip) not in network: raise ValueError("ip_not_in_subnet")
        from services.ipam_service import _create_address_with_conn
        src_dev, src_if = str(row.get("source_device_name") or row.get("source_device_id") or ""), str(row.get("interface_name") or "")
        source_note = "从发现证据人工登记" + (f"；来源设备/接口：{src_dev} {src_if}".strip() if (src_dev or src_if) else "")
        address = _create_address_with_conn(conn, subnet_id, address=ip, hostname="", device_id="", interface_name="", mac_address=_normalized_mac(row.get("mac")) or "", device_type="", description=source_note, status="active", lock_prefix=False, requested_by=requested_by, source_type="ipam_discovery", source_ref=observation_id)
        assertion_id = str(uuid.uuid4())
        conn.execute(
            f"INSERT INTO ipam_discovery_scope_assertions (id, observation_id, source_identity_key, subnet_id, tenant_id, site_id, vrf_id, subnet_prefix, prior_scope_status, prior_tenant_id, prior_site_id, prior_vrf_id, asserted_by, asserted_at, confirmation) VALUES ({_in_ph(15)})",
            (assertion_id, observation_id, row.get("source_identity_key") or "", subnet_id, p_tenant, p_site, p_vrf, prefix.get("prefix") or "", row.get("scope_status") or "scope_pending", row.get("tenant_id"), row.get("site_id"), row.get("vrf_id"), requested_by, _iso_now(), "confirmed_scope"),
        )
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return {
            "ok": True, "ipam_address_id": str(address.get("id") or ""), "observation_id": observation_id,
            "created": not bool(address.get("reused")), "assertion_id": assertion_id,
            "scope": {"tenant_id": p_tenant, "site_id": p_site, "vrf_id": p_vrf, "subnet_id": subnet_id},
            "source_scope": {"tenant_id": row.get("tenant_id"), "site_id": row.get("site_id"), "vrf_id": row.get("vrf_id")},
        }

def calibrate_ipam_mac(*, observation_id: str, ipam_address_id: str, expected_observed_at: str, expected_mac_address: str, confirmed: bool) -> dict[str, Any]:
    if not confirmed: raise ValueError("mac_calibration_confirmation_required")
    with _db_conn(rollback_on_error=True) as conn:
        evidence = next((i for i in _decorate_observations(_load_projected_observations(conn), conn, _utc_now()) if i.get("id") == observation_id), None)
        if not evidence: raise LookupError("observation_not_current")
        if evidence.get("source_type") != "arp" or not evidence.get("calibration_safe"): raise ValueError("observation_not_calibration_safe")
        if evidence.get("ipam_address_id") != ipam_address_id: raise ValueError("observation_ipam_binding_changed")
        _verify_observed_time(evidence.get("observed_at"), expected_observed_at)
        addr_row = conn.execute("SELECT ip.*, p.tenant_id AS prefix_tenant_id, p.site_id AS prefix_site_id, p.vrf_id AS prefix_vrf_id, p.prefix AS subnet_prefix FROM ip_addresses ip JOIN prefixes p ON p.id = ip.subnet_id WHERE ip.id = ? FOR UPDATE OF ip", (ipam_address_id,)).fetchone()
        if not addr_row: raise LookupError("ipam_address_not_found")
        address = dict(addr_row)
        tenant_id, site_id, vrf_id = str(address.get("prefix_tenant_id") or DEFAULT_TENANT_ID), str(address.get("prefix_site_id") or ""), str(address.get("prefix_vrf_id") or "")
        if _normalized_ip(address.get("address")) != evidence.get("ip") or tenant_id != str(evidence.get("tenant_id") or "") or site_id != str(evidence.get("site_id") or "") or vrf_id != str(evidence.get("vrf_id") or ""):
            raise ValueError("observation_scope_does_not_match_ipam")
        cur_mac, obs_mac = _apply_mac_calibration(conn, address, ipam_address_id=ipam_address_id, expected_mac_address=expected_mac_address, observed_mac=evidence.get("observed_mac"))
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return {"ok": True, "ipam_address_id": ipam_address_id, "observation_id": observation_id, "previous_mac": cur_mac, "mac": obs_mac, "observed_at": evidence.get("observed_at"), "scope": {"tenant_id": tenant_id, "site_id": site_id, "vrf_id": vrf_id}}

def _current_endpoint_observation_id(row: dict[str, Any]) -> str:
    return _stable_id("ipam-current-endpoint:" + _canonical_json({
        "source": str(row.get("observation_source") or "arp"), "device_id": str(row.get("source_device_id") or ""),
        "context_source": str(row.get("context_source") or ""), "context_type": str(row.get("context_type") or ""),
        "local_context_key": str(row.get("local_context_key") or ""), "ip": _normalized_ip(row.get("ip_address")),
        "mac": _normalized_mac(row.get("mac_address")), "interface": str(row.get("normalized_interface_name") or ""),
        "vlan": int(row.get("vlan_id") or 0), "generation": int(row.get("generation") or 0),
    }))

def _current_evidence_status(observed_at: str) -> tuple[str, str]:
    obs_time, ts_status = _parse_time(observed_at)
    age = (_utc_now() - obs_time) if obs_time and ts_status == "valid" else None
    return ("recent" if (age is not None and age <= timedelta(minutes=_recent_minutes())) else ("stale" if age is not None else "unknown")), ts_status

def _filter_unique_ids(staged: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids: dict[str, int] = {}
    for item in staged:
        k = str(item.get("id") or "")
        ids[k] = ids.get(k, 0) + 1
    return [item for item in staged if ids.get(str(item.get("id") or "")) == 1]

def _current_arp_ndp_projection(conn, *, target_ip: str | None = None) -> list[dict[str, Any]]:
    return [
        *_current_endpoint_projection(conn, observation_source="arp", target_ip=target_ip),
        *_current_endpoint_projection(conn, observation_source="ndp", target_ip=target_ip),
    ]

def _current_obs_base(
    row: dict[str, Any], *, obs_id: str, tenant_id: str, site_id: str, site_name: str, resolved: bool,
    space_id: str, space_name: str, space_kind: str, vrf_id: str, vrf_name: str, vrf_ctx_status: str,
    source_type: str, obs_source: str, dev_id: str, dev_name: str, iface_name: str, norm_iface: str,
    mac: str, observed_at: str, generation: int, latest_status: str, latest_attempt_gen: int, last_success_gen: int,
    identity_payload: dict[str, Any],
) -> dict[str, Any]:
    ev_status, ts_status = _current_evidence_status(observed_at)
    cov_complete = generation == latest_attempt_gen and latest_status in {"complete", "scope_unknown"}
    return {
        "id": obs_id, "observation_id": obs_id, "tenant_id": tenant_id, "site_id": site_id, "site_name": site_name,
        "vrf_id": vrf_id, "vrf_name": vrf_name, "vrf_context_status": vrf_ctx_status,
        "source_vrf_context_status": str(row.get("context_type") or "unknown"),
        "scope_status": "resolved" if resolved else "scope_pending",
        "scope_resolution": "current_explicit_context_mapping" if resolved else "unresolved_current_context",
        "source_type": source_type, "observation_source": obs_source, "source_device_id": dev_id, "source_device_name": dev_name,
        "source_interface_name": iface_name, "normalized_interface_name": norm_iface, "vlan": str(row.get("vlan_id") or ""),
        "observed_at": observed_at, "projected_at": "", "evidence_status": ev_status, "timestamp_status": ts_status,
        "coverage_status": "complete" if cov_complete else (latest_status or "unavailable"), "coverage_complete": cov_complete,
        "coverage_reason": "latest_attempt_complete" if cov_complete else "latest_attempt_not_successful; showing last successful current generation",
        "source_run_id": str(row.get("run_id") or ""), "source_version": str(generation),
        "source_identity_key": _digest(identity_payload), "observed_mac": mac,
        "address_space_id": space_id or None, "address_space_name": space_name, "address_space_kind": space_kind,
        "context_source": str(row.get("context_source") or ""), "context_type": str(row.get("context_type") or "unknown"),
        "local_context_key": str(row.get("local_context_key") or ""), "local_context_name": str(row.get("local_context_name") or ""),
        "collection_status": latest_status, "generation": generation, "latest_attempt_generation": latest_attempt_gen,
        "last_success_generation": last_success_gen, "last_attempt_at": str(row.get("last_attempt_at") or ""),
        "last_success_at": str(row.get("last_success_at") or ""),
    }

def _current_endpoint_projection(conn, *, device_id: str = "", observation_source: str = "arp", target_ip: str | None = None) -> list[dict[str, Any]]:
    from services.ipam_current_endpoint_observation_service import list_current_endpoint_observations
    norm_src = str(observation_source or "arp").strip().lower()
    if norm_src not in {"arp", "ndp"}: raise ValueError("unsupported_current_address_observation_source")
    source_rows = list_current_endpoint_observations(conn, device_id=device_id or None, observation_source=norm_src, **({"target_ip": target_ip} if target_ip is not None else {}))
    if not source_rows: return []
    unmapped_global_tenants = {str(r.get("tenant_id") or DEFAULT_TENANT_ID) for r in source_rows if str(r.get("context_type") or "").strip().lower() == "global" and not str(r.get("address_space_id") or "").strip()}
    if unmapped_global_tenants:
        global_by_tenant: dict[str, list[dict[str, Any]]] = {}
        for raw in conn.execute(f"SELECT id, security_tenant_id, name, kind, vrf_id, status FROM ipam_address_spaces WHERE kind = 'global' AND status = 'active' AND COALESCE(NULLIF(btrim(security_tenant_id), ''), ?) IN ({_in_ph(len(unmapped_global_tenants))})", (DEFAULT_TENANT_ID, *sorted(unmapped_global_tenants))).fetchall():
            sp = dict(raw)
            global_by_tenant.setdefault(str(sp.get("security_tenant_id") or DEFAULT_TENANT_ID).strip() or DEFAULT_TENANT_ID, []).append(sp)
        for row in source_rows:
            if str(row.get("context_type") or "").strip().lower() == "global" and not str(row.get("address_space_id") or "").strip():
                cands = global_by_tenant.get(str(row.get("tenant_id") or DEFAULT_TENANT_ID), [])
                if len(cands) == 1:
                    row.update({"address_space_id": str(cands[0].get("id") or ""), "resolved_context_type": "global", "address_space_name": str(cands[0].get("name") or ""), "mapped_vrf_id": ""})
    from services.ipam_inventory_scope import load_inventory_catalog, match_inventory_prefix
    prefix_catalog, _, _ = load_inventory_catalog(conn)
    active_prefix_ids = {str(r["id"]) for r in conn.execute("SELECT id FROM prefixes WHERE COALESCE(is_active, 1) = 1 AND COALESCE(status, 'active') = 'active' AND COALESCE(address_space_id, '') <> ''").fetchall()}
    prefix_catalog = [i for i in prefix_catalog if str(i.get("id") or "") in active_prefix_ids]
    device_ids = sorted({str(r.get("source_device_id") or "") for r in source_rows if r.get("source_device_id")})
    devices = {str(r["id"]): dict(r) for r in conn.execute(f"SELECT d.id, d.hostname, COALESCE(NULLIF(btrim(d.tenant_id), ''), ?) AS tenant_id, COALESCE(d.site_id, '') AS site_id, COALESCE(s.site_name, s.site_code, '') AS site_name, COALESCE(s.site_code, '') AS site_code FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE d.id IN ({_in_ph(len(device_ids))})", (DEFAULT_TENANT_ID, *device_ids)).fetchall()}
    space_ids = sorted({str(r.get("address_space_id") or "") for r in source_rows if r.get("address_space_id")})
    spaces = {str(r["id"]): dict(r) for r in conn.execute(f"SELECT sp.id, sp.security_tenant_id, sp.name, sp.kind, sp.vrf_id, sp.status, COALESCE(v.vrf_name, '') AS vrf_name FROM ipam_address_spaces sp LEFT JOIN vrfs v ON v.id = sp.vrf_id WHERE sp.id IN ({_in_ph(len(space_ids))})", tuple(space_ids)).fetchall()} if space_ids else {}
    ips = sorted({_normalized_ip(r.get("ip_address")) for r in source_rows if r.get("address_space_id") and _normalized_ip(r.get("ip_address"))})
    formal_by_scope: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    if space_ids and ips:
        for raw in conn.execute(
            f"SELECT ip.id, COALESCE(host(ip.address_inet), ip.address) AS address, ip.mac_address, ip.hostname, ip.status, ip.revision, COALESCE(NULLIF(ip.address_space_id, ''), p.address_space_id, '') AS address_space_id, COALESCE(NULLIF(p.tenant_id, ''), ?) AS tenant_id, p.site_id, p.id AS subnet_id, p.prefix AS subnet_prefix, p.status AS prefix_status, p.is_active AS prefix_is_active FROM ip_addresses ip JOIN prefixes p ON p.id = ip.subnet_id WHERE COALESCE(NULLIF(ip.address_space_id, ''), p.address_space_id, '') IN ({_in_ph(len(space_ids))}) AND COALESCE(host(ip.address_inet), ip.address) IN ({_in_ph(len(ips))})",
            (DEFAULT_TENANT_ID, *space_ids, *ips),
        ).fetchall():
            it = dict(raw)
            formal_by_scope.setdefault((str(it.get("tenant_id") or DEFAULT_TENANT_ID), str(it.get("address_space_id") or ""), _normalized_ip(it.get("address"))), []).append(it)
    current_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    staged: list[dict[str, Any]] = []
    for source in source_rows:
        row = dict(source)
        device, address = devices.get(str(row.get("source_device_id") or "")), _normalized_ip(row.get("ip_address"))
        generation, last_success_gen = int(row.get("generation") or 0), int(row.get("last_success_generation") or 0)
        if not device or not address or generation < 1 or generation != last_success_gen: continue
        tenant_id, site_id = str(device.get("tenant_id") or DEFAULT_TENANT_ID), str(device.get("site_id") or "")
        space_id, resolved_type = str(row.get("address_space_id") or ""), str(row.get("resolved_context_type") or "")
        space = spaces.get(space_id)
        resolved = bool(space and space_id and str(space.get("status") or "") == "active" and str(space.get("security_tenant_id") or "") == tenant_id and ((resolved_type == "vrf" and str(space.get("kind") or "") == "vrf") or (resolved_type == "global" and str(space.get("kind") or "") == "global")))
        if not resolved: space_id, space, resolved_type = "", None, ""
        ctx_status = "explicit_vrf" if resolved_type == "vrf" else ("explicit_global" if (resolved_type == "global" or str(row.get("context_type") or "").strip().lower() == "global") else "unknown")
        active_cands = [it for it in (formal_by_scope.get((tenant_id, space_id, address), []) if resolved else []) if str(it.get("status") or "active") not in {"released", "available"} and str(it.get("prefix_status") or "active") != "stale" and it.get("prefix_is_active") not in (False, 0)]
        ipam_conflict, sel_ipam = len(active_cands) > 1, (active_cands[0] if len(active_cands) == 1 else None)
        sug_prefix = match_inventory_prefix(address, (tenant_id, f"space:{space_id}"), site_id, prefix_catalog) if (resolved and not sel_ipam) else None
        mac, ipam_mac_norm = _normalized_mac(row.get("mac_address")), _normalized_mac((sel_ipam or {}).get("mac_address"))
        scope_key = (tenant_id, space_id, address) if resolved else (tenant_id, f"device:{device['id']}:{row.get('context_source')}:{row.get('context_type')}:{row.get('local_context_key')}", address)
        site_label = str(device.get("site_name") or device.get("site_code") or "")
        dev_id = str(row.get("source_device_id") or "")
        base = _current_obs_base(
            row, obs_id=_current_endpoint_observation_id(row), tenant_id=tenant_id, site_id=site_id, site_name=site_label,
            resolved=resolved, space_id=space_id, space_name=str(space.get("name") or "") if space else "", space_kind=str(space.get("kind") or "") if space else "",
            vrf_id=str(space.get("vrf_id") or "") if space and resolved_type == "vrf" else "",
            vrf_name=str(space.get("vrf_name") or ("全局/默认" if resolved_type == "global" else "")) if space else "",
            vrf_ctx_status=ctx_status, source_type=norm_src, obs_source=norm_src, dev_id=dev_id, dev_name=str(device.get("hostname") or dev_id),
            iface_name=str(row.get("interface_name") or ""), norm_iface=str(row.get("normalized_interface_name") or ""),
            mac=mac, observed_at=str(row.get("observed_at") or ""), generation=generation, latest_status=str(row.get("latest_status") or ""),
            latest_attempt_gen=int(row.get("latest_attempt_generation") or 0), last_success_gen=last_success_gen,
            identity_payload={"device_id": dev_id, "context_source": str(row.get("context_source") or ""), "context_type": str(row.get("context_type") or ""), "local_context_key": str(row.get("local_context_key") or ""), "ip": address, "mac": mac, "interface": str(row.get("normalized_interface_name") or ""), "vlan": int(row.get("vlan_id") or 0), "generation": generation},
        )
        item = {
            **base, "ip": address, "mac": mac or None, "site": site_label, "scope_assertion_status": "not_applicable",
            "registration_status": "registered" if sel_ipam else ("unregistered" if resolved and not ipam_conflict else "scope_pending"),
            "ipam_scope_status": "conflict" if ipam_conflict else ("resolved" if sel_ipam else "unmatched"), "ip_mac_conflict": False,
            "subnet_id": str((sel_ipam or {}).get("subnet_id") or ""), "subnet_prefix": str((sel_ipam or {}).get("subnet_prefix") or ""),
            "suggested_subnet_id": str((sug_prefix or {}).get("id") or ""), "suggested_subnet_prefix": str((sug_prefix or {}).get("prefix") or ""),
            "switch_id": "", "switch_name": "", "switch_port": "", "switch_location_status": "pending", "switch_location_basis": "",
            "mac_observed_at": "", "hostname": str((sel_ipam or {}).get("hostname") or ""), "hostname_source": "ipam" if (sel_ipam or {}).get("hostname") else "",
            "ipam_address_id": str((sel_ipam or {}).get("id") or ""), "ipam_mac": str((sel_ipam or {}).get("mac_address") or ""),
            "mac_mismatch": bool(sel_ipam and ipam_mac_norm and mac and ipam_mac_norm != mac),
            "calibration_safe": bool(resolved and base["evidence_status"] == "recent" and base["timestamp_status"] == "valid" and base["coverage_complete"] and not ipam_conflict and sel_ipam and str(sel_ipam.get("status") or "active") not in {"available", "released"} and ipam_mac_norm and mac and ipam_mac_norm != mac),
        }
        staged.append(item)
        current_groups.setdefault(scope_key, []).append(item)
    for siblings in current_groups.values():
        if len({_normalized_mac(i.get("mac")) for i in siblings if _normalized_mac(i.get("mac"))}) > 1:
            for i in siblings:
                i.update({"ip_mac_conflict": True, "evidence_status": "conflict", "calibration_safe": False})
    return _filter_unique_ids(staged)

def _current_fdb_observation_id(row: dict[str, Any]) -> str:
    return "fdb:" + _digest({
        "device_id": str(row.get("source_device_id") or ""), "context_source": str(row.get("context_source") or ""),
        "context_type": str(row.get("context_type") or ""), "local_context_key": str(row.get("local_context_key") or ""),
        "mac": _normalized_mac(row.get("mac_address")), "interface": str(row.get("normalized_interface_name") or ""),
        "vlan": int(row.get("vlan_id") or 0), "generation": int(row.get("generation") or 0),
    })

def _classify_current_fdb_path(interface_metadata: dict[str, Any] | None, aggregation: dict[str, Any] | None, topology_link_kind: str = '') -> tuple[str, str]:
    if not interface_metadata: return 'unknown', 'interface_inventory_missing'
    if aggregation: return ('logical_aggregation' if aggregation.get('is_logical') else 'aggregation_member'), 'current_interface_aggregation_membership'
    mode = str(interface_metadata.get('switchport_mode') or '').strip().lower()
    if mode in {'trunk', 'tagged', 'hybrid'}: return 'trunk_tagged_interface', 'current_interface_switchport_mode'
    if topology_link_kind: return str(topology_link_kind), 'current_topology_link'
    if mode in {'access', 'untagged'}: return 'access_edge', 'explicit_interface_access_mode'
    return 'unknown', 'insufficient_edge_or_uplink_evidence'

def _current_fdb_path_metadata(conn, source_rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    from core.interface_utils import normalize_interface_name
    from services.topology_service import _load_interface_aggregation_indexes
    device_ids = sorted({str(r.get('source_device_id') or '').strip() for r in source_rows if r.get('source_device_id')})
    if not device_ids: return {}
    marks = _in_ph(len(device_ids))
    scoped_iface_rows = [
        dict(raw)
        for raw in conn.execute(
            f"SELECT id, device_id, interface_name, interface_type, switchport_mode, parent_interface_id, channel_group, aggregation_protocol, speed, bandwidth, admin_status, oper_status FROM interfaces WHERE device_id IN ({marks})",
            tuple(device_ids),
        ).fetchall()
    ]
    iface_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in scoped_iface_rows:
        if (norm := normalize_interface_name(str(r.get('interface_name') or '')).strip().lower()):
            iface_by_key.setdefault((str(r.get('device_id') or ''), norm), []).append(r)
    agg_map = _load_interface_aggregation_indexes(conn, set(), interface_rows=scoped_iface_rows)[0]
    topo_kinds, device_id_set = {}, set(device_ids)
    for raw in conn.execute(f"SELECT source_device_id, source_port, source_port_normalized, target_device_id, target_port, target_port_normalized, link_kind, status FROM topology_links WHERE source_device_id IN ({marks}) OR target_device_id IN ({marks})", tuple(device_ids + device_ids)).fetchall():
        link = dict(raw)
        if str(link.get('status') or '').strip().lower() not in {'up', 'degraded'}: continue
        pkind = 'topology_aggregation_link' if str(link.get('link_kind') or 'physical').strip().lower() == 'aggregation' else 'topology_neighbor_link'
        for side in ('source', 'target'):
            edev = str(link.get(f'{side}_device_id') or '').strip()
            ename = str(link.get(f'{side}_port_normalized') or '').strip().lower() or normalize_interface_name(str(link.get(f'{side}_port') or '')).strip().lower()
            if edev in device_id_set and ename: topo_kinds.setdefault((edev, ename), set()).add(pkind)
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for key, matches in iface_by_key.items():
        if len(matches) != 1:
            result[key] = {'path_classification': 'unknown', 'path_evidence': 'interface_identity_ambiguous', 'aggregation_name': '', 'aggregation_protocol': ''}
            continue
        agg, t_opts = agg_map.get(key), sorted(topo_kinds.get(key, set()))
        tkind = t_opts[0] if len(t_opts) == 1 else ('topology_uplink' if t_opts else '')
        if agg and not tkind:
            agg_t = topo_kinds.get((key[0], normalize_interface_name(str(agg.get('aggregation_name') or '')).strip().lower()), set())
            tkind = sorted(agg_t)[0] if agg_t else ''
        pclass, pev = _classify_current_fdb_path(matches[0], agg, tkind)
        result[key] = {'path_classification': pclass, 'path_evidence': pev, 'aggregation_name': str((agg or {}).get('aggregation_name') or ''), 'aggregation_protocol': str((agg or {}).get('aggregation_protocol') or ''), 'topology_link_kind': str(tkind or '')}
    return result

def _current_fdb_endpoint_projection(conn, *, device_id: str = "", target_mac: str | None = None) -> list[dict[str, Any]]:
    from services.ipam_current_fdb_observation_service import list_current_fdb_observations
    source_rows = list_current_fdb_observations(conn, device_id=device_id or None, **({"target_mac": target_mac} if target_mac is not None else {}))
    path_metadata = _current_fdb_path_metadata(conn, [dict(r) for r in source_rows])
    default_path = {'path_classification': 'unknown', 'path_evidence': 'interface_inventory_missing', 'aggregation_name': '', 'aggregation_protocol': '', 'topology_link_kind': ''}
    staged, path_groups = [], {}
    for source in source_rows:
        row, mac, generation, last_success_gen = dict(source), _normalized_mac(source.get("mac_address")), int(source.get("generation") or 0), int(source.get("last_success_generation") or 0)
        if not mac or generation < 1 or generation != last_success_gen: continue
        tenant_id, site_id = str(row.get("tenant_id") or DEFAULT_TENANT_ID), str(row.get("site_id") or "")
        space_id, res_ctx_type = str(row.get("address_space_id") or ""), str(row.get("resolved_context_type") or "")
        resolved = bool(space_id and res_ctx_type in {"vrf", "global"})
        ctx_type, ctx_src, local_key = str(row.get("context_type") or "unknown"), str(row.get("context_source") or ""), str(row.get("local_context_key") or "")
        iface_name, norm_iface, observed_at = str(row.get("interface_name") or ""), str(row.get("normalized_interface_name") or ""), str(row.get("observed_at") or "")
        latest_status, dev_id = str(row.get("latest_status") or ""), str(row.get("source_device_id") or "")
        dev_name, ipath, obs_id, is_vgw = str(row.get("source_device_name") or dev_id), path_metadata.get((dev_id, norm_iface.strip().lower()), default_path), _current_fdb_observation_id(row), _is_virtual_gateway_mac(mac)
        base = _current_obs_base(
            row, obs_id=obs_id, tenant_id=tenant_id, site_id=site_id, site_name=str(row.get("site_name") or ""),
            resolved=resolved, space_id=space_id, space_name=str(row.get("address_space_name") or "") if resolved else "",
            space_kind="vrf" if res_ctx_type == "vrf" else ("global" if resolved else ""),
            vrf_id=str(row.get("mapped_vrf_id") or "") if res_ctx_type == "vrf" else "",
            vrf_name=str(row.get("address_space_name") or "") if res_ctx_type == "vrf" else "",
            vrf_ctx_status=res_ctx_type if resolved else "unknown", source_type="mac", obs_source="fdb",
            dev_id=dev_id, dev_name=dev_name, iface_name=iface_name, norm_iface=norm_iface, mac=mac, observed_at=observed_at,
            generation=generation, latest_status=latest_status, latest_attempt_gen=int(row.get("latest_attempt_generation") or 0),
            last_success_gen=last_success_gen,
            identity_payload={"device_id": dev_id, "context_source": ctx_src, "context_type": ctx_type, "local_context_key": local_key, "mac": mac, "interface": norm_iface, "vlan": int(row.get("vlan_id") or 0), "generation": generation},
        )
        item = {
            **base, "ip": None, "mac": mac, "registration_status": "not_applicable", "subnet_id": None, "subnet_prefix": None,
            "switch_id": dev_id, "switch_name": dev_name, "switch_port": iface_name, "switch_location_status": "observed_interface", "switch_location_basis": "current_fdb_observation",
            "path_ambiguity": False, "path_ambiguity_reason": "", "path_classification": str(ipath.get('path_classification') or 'unknown'),
            "path_evidence": str(ipath.get('path_evidence') or ''), "aggregation_name": str(ipath.get('aggregation_name') or ''),
            "aggregation_protocol": str(ipath.get('aggregation_protocol') or ''), "topology_link_kind": str(ipath.get('topology_link_kind') or ''),
            "virtual_gateway_mac": is_vgw, "entry_type": str(row.get("entry_type") or ""), "mac_observed_at": observed_at,
            "hostname": "", "hostname_source": "", "ipam_address_id": None, "ipam_mac": None, "mac_mismatch": False, "calibration_safe": False,
            "source_evidence_count": 1,
            "observations": [{"observation_id": obs_id, "source_type": "fdb", "source_device_id": dev_id, "source_device_name": dev_name, "interface_name": iface_name, "vlan": str(row.get("vlan_id") or ""), "ip": None, "mac": mac, "observed_at": observed_at, "source_version": str(generation), "coverage_status": latest_status, "timestamp_status": base["timestamp_status"], "context_source": ctx_src, "context_type": ctx_type, "local_context_key": local_key, "path_classification": str(ipath.get('path_classification') or 'unknown'), "aggregation_name": str(ipath.get('aggregation_name') or ''), "topology_link_kind": str(ipath.get('topology_link_kind') or ''), "virtual_gateway_mac": is_vgw}],
        }
        staged.append(item)
        pkey = (tenant_id, space_id, mac, str(row.get("vlan_id") or "")) if resolved else (tenant_id, site_id, f"device:{dev_id}:{ctx_src}:{ctx_type}:{local_key}", mac, str(row.get("vlan_id") or ""))
        path_groups.setdefault(pkey, []).append(item)
    for siblings in path_groups.values():
        if len({(str(i.get("source_device_id") or ""), str(i.get("normalized_interface_name") or "")) for i in siblings}) > 1:
            for i in siblings:
                i.update({"path_ambiguity": True, "path_ambiguity_reason": "multiple_current_fdb_paths_for_mac_vlan_scope", "switch_location_status": "ambiguous"})
    return _filter_unique_ids(staged)

def _find_unique_current_obs(
    conn, observation_id: str, *, supersede: bool = False,
    device_id: str = "", observation_source: str = "", target_ip: str | None = None,
) -> dict[str, Any]:
    if observation_source in {"arp", "ndp"}:
        rows = _current_endpoint_projection(conn, device_id=device_id, observation_source=observation_source, target_ip=target_ip)
    else:
        rows = _current_arp_ndp_projection(conn, target_ip=target_ip)
    if supersede: rows = _supersede_older_endpoint_context_observations(rows)
    matches = [i for i in rows if i.get("id") == observation_id]
    if not matches: raise LookupError("observation_not_current")
    if len(matches) != 1: raise ValueError("observation_version_ambiguous")
    return matches[0]

def _current_endpoint_is_current(
    conn, observation_id: str, *,
    device_id: str = "", observation_source: str = "", target_ip: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    displayed = _find_unique_current_obs(conn, observation_id, device_id=device_id, observation_source=observation_source, target_ip=target_ip)
    obs_src = str(displayed.get("observation_source") or displayed.get("source_type") or "arp")
    if obs_src not in {"arp", "ndp"}: raise ValueError("observation_source_not_supported_for_ip_action")
    ctx_src, ctx_type, local_key = str(displayed.get("context_source") or ""), str(displayed.get("context_type") or ""), str(displayed.get("local_context_key") or "")
    state = conn.execute("SELECT * FROM ipam_endpoint_collection_states WHERE device_id = ? AND observation_source = ? AND context_source = ? AND context_type = ? AND local_context_key = ? FOR UPDATE", (displayed["source_device_id"], obs_src, ctx_src, ctx_type, local_key)).fetchone()
    if not state: raise LookupError("observation_not_current")
    current = conn.execute("SELECT * FROM ipam_current_endpoint_observations WHERE source_device_id = ? AND observation_source = ? AND context_source = ? AND context_type = ? AND local_context_key = ? AND generation = ? AND ip_address = ?::inet AND mac_address = ? AND normalized_interface_name = ? AND vlan_key = ? FOR UPDATE", (displayed["source_device_id"], obs_src, ctx_src, ctx_type, local_key, int(displayed["generation"]), displayed["ip"], _normalized_mac(displayed.get("mac")).replace(":", ""), str(displayed.get("normalized_interface_name") or ""), int(displayed.get("vlan") or 0))).fetchone()
    if not current: raise ValueError("observation_version_changed")
    locked = {**dict(current), "vlan_id": current.get("vlan_key")}
    if _current_endpoint_observation_id(locked) != observation_id or int(state["last_success_generation"] or 0) != int(locked["generation"] or 0):
        raise ValueError("observation_version_changed")
    return displayed, {**locked, "_state": dict(state)}

def _current_infrastructure_ip_keys(conn, visible_scopes: set[tuple[str, str]] | None = None) -> tuple[set[tuple[str, str, str]], set[tuple[str, str, str]], set[tuple[str, str]]]:
    from services.ipam_service import _current_cmdb_interface_ip_observations
    interface_keys: set[tuple[str, str, str]] = set()
    for row in _current_cmdb_interface_ip_observations(conn):
        sites_found = {str(row.get(k) or '') for k in ('asset_site_id', 'device_site_id') if row.get(k)}
        addr = _normalized_ip(row.get('ip_address'))
        if len(sites_found) == 1 and addr:
            tid, sid = str(row.get('tenant_id') or DEFAULT_TENANT_ID), next(iter(sites_found))
            if visible_scopes is None or (tid, sid) in visible_scopes: interface_keys.add((tid, sid, addr))
    managed_keys, managed_addresses = set(), set()
    for row in conn.execute("SELECT tenant_id, site_id, ip_address FROM devices WHERE COALESCE(ip_address, '') <> ''").fetchall():
        addr = _normalized_ip(row['ip_address'])
        if not addr: continue
        tid = str(row['tenant_id'] or DEFAULT_TENANT_ID)
        if visible_scopes is not None and (tid, str(row['site_id'] or '')) not in visible_scopes: continue
        managed_addresses.add((tid, addr))
        if row['site_id']: managed_keys.add((tid, str(row['site_id']), addr))
    return interface_keys, managed_keys, managed_addresses
_FDB_MATCH_FIELDS = ('tenant_id', 'site_id', 'source_device_id', 'context_source', 'context_type', 'local_context_key', 'mac', 'vlan')

def _classify_current_endpoint_rows(items: list[dict[str, Any]], fdb_items: list[dict[str, Any]], interface_keys: set[tuple[str, str, str]], managed_keys: set[tuple[str, str, str]], managed_addresses: set[tuple[str, str]]) -> None:
    fdb_by_id: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for fdb in fdb_items:
        fdb_by_id.setdefault(tuple(str(fdb.get(f) or '') for f in _FDB_MATCH_FIELDS), []).append(fdb)
    for item in items:
        ip = _normalized_ip(item.get('ip'))
        if not ip:
            item.update({'endpoint_class': 'mac_only', 'endpoint_class_reason': 'fdb_without_ip'})
            continue
        identity = (str(item.get('tenant_id') or DEFAULT_TENANT_ID), str(item.get('site_id') or ''), ip)
        if identity in interface_keys: ep_cls, reason = 'infrastructure', 'current_l3_interface_ip'
        elif identity in managed_keys: ep_cls, reason = 'infrastructure', 'managed_device_ip'
        elif _is_virtual_gateway_mac(item.get('mac')):
            ep_cls, reason = 'infrastructure', 'virtual_gateway_mac'
            item['virtual_gateway_mac'] = True
        elif (identity[0], ip) in managed_addresses: ep_cls, reason = 'infrastructure', 'managed_device_site_mismatch'
        else:
            paths = fdb_by_id.get(tuple(str(item.get(f) or '') for f in _FDB_MATCH_FIELDS), []) if (item.get('mac') and item.get('vlan')) else []
            access_paths = [f for f in paths if f.get('path_classification') == 'access_edge' and not f.get('path_ambiguity') and f.get('evidence_status') == 'recent' and f.get('coverage_complete') and f.get('switch_port')]
            if item.get('evidence_status') == 'recent' and item.get('coverage_complete') and len(paths) == len(access_paths) == 1:
                p = access_paths[0]
                ep_cls, reason = 'access_host', 'same_device_vlan_fdb_access'
                item.update({'switch_id': p.get('switch_id') or '', 'switch_name': p.get('switch_name') or '', 'switch_port': p.get('switch_port') or '', 'path_classification': 'access_edge', 'path_evidence': reason})
            else:
                ep_cls, reason = 'candidate', 'access_path_not_confirmed'
        item.update({'endpoint_class': ep_cls, 'endpoint_class_reason': reason})

def _endpoint_inventory_observations(items: list[dict[str, Any]], terminal_device_ids: set[str]) -> list[dict[str, Any]]:
    return [
        i for i in items
        if (str(i.get('source_type') or '').strip().lower() in {'arp', 'ndp'} and i.get('ip'))
        or (str(i.get('source_type') or '').strip().lower() == 'mac' and str(i.get('source_device_id') or '') in terminal_device_ids and i.get('path_classification') == 'access_edge' and not i.get('path_ambiguity') and i.get('evidence_status') == 'recent' and i.get('coverage_complete') and i.get('switch_port'))
    ]

def _current_endpoint_identity(item: dict[str, Any]) -> tuple[str, ...]:
    context = str(item.get('address_space_id') or '') or ':'.join(str(item.get(k) or '') for k in ('context_source', 'context_type', 'local_context_key'))
    return (str(item.get('tenant_id') or DEFAULT_TENANT_ID), str(item.get('site_id') or ''), context, str(item.get('ip') or ''))

def _collapse_pending_current_endpoint_duplicates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    collapsed: list[dict[str, Any]] = []
    for item in items:
        addr, mac, vlan = _normalized_ip(item.get("ip")), _normalized_mac(item.get("mac")), _normalize_vlan_number(item.get("vlan"))
        tid, sid, sc_status, sp_id = str(item.get("tenant_id") or DEFAULT_TENANT_ID), str(item.get("site_id") or ""), str(item.get("scope_status") or ""), str(item.get("address_space_id") or "")
        res_scope, pend_scope = (sc_status == "resolved" and bool(sp_id)), (sc_status == "scope_pending" and not sp_id)
        if item.get("source_type") != "arp" or not (res_scope or pend_scope) or not sid or not addr or not mac or not vlan or not item.get("source_device_id"):
            collapsed.append(item)
            continue
        identity = ("resolved", *_current_endpoint_identity(item), mac, vlan) if res_scope else ("pending", tid, sid, str(item.get("vrf_id") or ""), str(item.get("context_type") or ""), addr, mac, vlan)
        grouped.setdefault(identity, []).append(item)
    class_rank = {"candidate": 0, "access_host": 1, "infrastructure": 2}
    for group in grouped.values():
        if len(group) < 2 or len({str(i.get("source_device_id") or "") for i in group}) != len(group):
            collapsed.extend(group)
            continue
        group.sort(key=lambda i: (str(i.get("observed_at") or i.get("projected_at") or ""), str(i.get("id") or "")), reverse=True)
        src_devs = {str(i.get("source_device_id") or ""): str(i.get("source_device_name") or i.get("source_device_id") or "") for i in group}
        ordered_ids, strongest = sorted(src_devs), max(group, key=lambda i: class_rank.get(str(i.get("endpoint_class") or ""), -1))
        rep = {**group[0], "source_device_ids": ordered_ids, "source_device_names": [src_devs[k] for k in ordered_ids], "coverage_complete": all(i.get("coverage_complete") for i in group), "endpoint_class": strongest.get("endpoint_class"), "endpoint_class_reason": strongest.get("endpoint_class_reason")}
        paths = {(str(i.get("switch_id") or i.get("switch_name") or ""), str(i.get("switch_port") or "")) for i in group if i.get("switch_port")}
        if len(paths) > 1:
            rep.update({"switch_id": "", "switch_name": "", "switch_port": "", "path_ambiguity": True, "path_ambiguity_reason": "current_endpoint_sources_report_different_access_paths", "path_classification": "", "path_evidence": "", "endpoint_class": "candidate", "endpoint_class_reason": "current_endpoint_sources_report_different_access_paths"})
        elif paths:
            p_dev, sw_port = next(iter(paths))
            p = next(i for i in group if str(i.get("switch_id") or i.get("switch_name") or "") == p_dev and str(i.get("switch_port") or "") == sw_port)
            rep.update({"switch_id": p.get("switch_id") or "", "switch_name": p.get("switch_name") or "", "switch_port": sw_port})
        collapsed.append(rep)
    return collapsed

def list_current_discovered_endpoints(
    *, site_id: str = "", vrf_id: str = "", device_id: str = "", q: str = "", kind: str = "all",
    evidence_status: str = "", registration_status: str = "", network_scope: str = "all", endpoint_class: str = 'all',
    page: int = 1, page_size: int = 20, visible_scopes: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    if network_scope not in {"all", "business_vlan"}: raise ValueError("Unsupported discovered endpoint network_scope")
    if endpoint_class not in {'all', 'terminal', 'infrastructure', 'access_host', 'candidate'}: raise ValueError('Unsupported endpoint_class')
    from services.ipam_read_cache import get_or_load, normalize_visible_scopes_key, read_source_stamp
    def _load_projected(conn) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        fdb_proj = _current_fdb_endpoint_projection(conn)
        all_items = [*_current_arp_ndp_projection(conn), *fdb_proj]
        src_dev_ids = sorted({str(i.get("source_device_id") or "") for i in all_items if i.get("source_device_id")})
        if src_dev_ids:
            role_rows = conn.execute(f"SELECT d.id, COALESCE(NULLIF(pa.device_role, ''), d.role, '') AS role FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE d.id IN ({_in_ph(len(src_dev_ids))})", tuple(src_dev_ids)).fetchall()
            from services.collection_plan_service import normalize_device_role
            terminal_roles = {"access", "access-layer-switch", "接入交换机", "ap", "wireless-ap", "无线ap", "无线接入点"}
            all_items = _endpoint_inventory_observations(all_items, {str(r["id"]) for r in role_rows if normalize_device_role(r["role"]) in terminal_roles})
        if visible_scopes is not None:
            all_items = [i for i in all_items if (str(i.get("tenant_id") or ""), str(i.get("site_id") or "")) in visible_scopes]
        device_opt_items = list(all_items)
        all_items = _supersede_older_endpoint_context_observations(all_items)
        _classify_current_endpoint_rows(all_items, fdb_proj, *_current_infrastructure_ip_keys(conn, visible_scopes))
        if network_scope == "business_vlan":
            sp_ids = sorted({str(i.get("address_space_id") or "") for i in all_items if i.get("address_space_id")})
            biz_prefixes: list[dict[str, Any]] = []
            if sp_ids:
                for raw in conn.execute(f"SELECT id, prefix, tenant_id, site_id, address_space_id, network_type FROM prefixes WHERE address_space_id IN ({_in_ph(len(sp_ids))}) AND COALESCE(status, 'active') <> 'stale' AND COALESCE(is_active, 1) = 1", tuple(sp_ids)).fetchall():
                    p = dict(raw)
                    if not is_business_utilization_network(p.get("network_type")): continue
                    try:
                        p["_network"] = ipaddress.ip_network(str(p.get("prefix") or ""), strict=False)
                        biz_prefixes.append(p)
                    except ValueError: continue
            all_items = [
                item for item in all_items
                if (addr := _normalized_ip(item.get("ip"))) and not _is_virtual_gateway_mac(item.get("mac"))
                and any(str(p.get("tenant_id") or DEFAULT_TENANT_ID) == str(item.get("tenant_id") or "") and str(p.get("address_space_id") or "") == str(item.get("address_space_id") or "") and (not p.get("site_id") or str(p.get("site_id")) == str(item.get("site_id") or "")) and (ip_obj := ipaddress.ip_address(addr)).version == p["_network"].version and ip_obj in p["_network"] for p in biz_prefixes)
            ]
        visible_items = list(all_items)
        return all_items, device_opt_items, visible_items
    norm_site, norm_vrf, norm_dev, norm_q = site_id.strip(), vrf_id.strip(), device_id.strip(), q.strip().lower()
    scope_key = normalize_visible_scopes_key(visible_scopes)
    def _build_filtered(all_items: list[dict[str, Any]], device_opt_items: list[dict[str, Any]], visible_items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        scope_filtered = [i for i in all_items if _list_filter(i, site_id=norm_site, vrf_id=norm_vrf, device_id=norm_dev, query=norm_q, kind=kind, evidence_status=evidence_status, registration_status=registration_status)]
        summary_items = _collapse_pending_current_endpoint_duplicates(scope_filtered)
        filtered_src = [i for i in summary_items if endpoint_class == 'all' or (endpoint_class == 'terminal' and i.get('endpoint_class') in {'access_host', 'candidate', 'mac_only'}) or i.get('endpoint_class') == endpoint_class]
        filtered_src.sort(key=lambda i: (i.get("observed_at") or "", i.get("id") or ""), reverse=True)
        sites_by_id = {str(i.get("site_id") or ""): str(i.get("site_name") or i.get("site_id") or "") for i in visible_items if i.get("site_id")}
        vrf_opts_map = {"__unknown__": "范围待确认"} if any(i.get("vrf_context_status") == "unknown" for i in visible_items) else {}
        for i in visible_items:
            if i.get("vrf_context_status") != "unknown":
                vid = str(i.get("vrf_id") or "")
                vrf_opts_map[vid] = str(i.get("vrf_name") or ("全局/默认" if not vid else vid))
        devs_by_id = {str(i.get("source_device_id") or ""): str(i.get("source_device_name") or i.get("source_device_id") or "") for i in device_opt_items if i.get("source_device_id") and (not norm_site or str(i.get("site_id") or "") == norm_site)}
        arp_items, distinct_ips, class_rank = [i for i in summary_items if i.get("ip")], {}, {'candidate': 0, 'access_host': 1, 'infrastructure': 2}
        for i in arp_items:
            k, prop = _current_endpoint_identity(i), str(i.get('endpoint_class') or 'candidate')
            if class_rank.get(prop, 0) >= class_rank.get(distinct_ips.get(k, 'candidate'), 0): distinct_ips[k] = prop
        complete = bool(summary_items) and all(i.get("coverage_complete") and i.get("scope_status") == "resolved" and i.get("evidence_status") == "recent" for i in summary_items)
        summary = {
            "discovered_ip_count": len(arp_items), "distinct_ip_count": len(distinct_ips),
            "infrastructure_ip_count": sum(v == 'infrastructure' for v in distinct_ips.values()),
            "access_host_ip_count": sum(v == 'access_host' for v in distinct_ips.values()),
            "candidate_ip_count": sum(v == 'candidate' for v in distinct_ips.values()),
            "recent_ip_count": sum(i.get("evidence_status") == "recent" for i in arp_items),
            "mac_only_count": sum(not i.get("ip") and bool(i.get("mac")) for i in summary_items),
            "registered_count": sum(i.get("registration_status") == "registered" for i in arp_items),
            "unregistered_count": sum(i.get("registration_status") == "unregistered" for i in arp_items),
            "scope_pending_count": sum(i.get("scope_status") != "resolved" for i in summary_items),
            "conflict_count": sum(bool(i.get("ip_mac_conflict")) for i in summary_items),
            "path_ambiguity_count": sum(bool(i.get("path_ambiguity")) for i in summary_items),
            "coverage_status": "complete" if complete else ("partial" if summary_items else "unavailable"),
            "coverage_reason": "仅使用最新成功的当前 ARP/FDB 上下文行；未成功的最新尝试可能保留上一成功代次。",
            "source_last_success_at": max((str(i.get("last_success_at") or "") for i in visible_items), default=""),
        }
        return filtered_src, summary, _option_list(sites_by_id), _option_list(vrf_opts_map), _option_list(devs_by_id)
    with _db_conn() as conn:
        source_stamp = read_source_stamp(conn, include_reconciliation=False)
        if source_stamp is None:
            all_items, device_opt_items, visible_items = _load_projected(conn)
            filtered_src, summary, sites_opts, vrfs_opts, devs_opts = _build_filtered(all_items, device_opt_items, visible_items)
        else:
            def _load_filtered() -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
                all_items, device_opt_items, visible_items = get_or_load(
                    'current_discovered_endpoints_base',
                    scope_key=scope_key,
                    params_key=(network_scope, source_stamp),
                    loader=lambda: _load_projected(conn),
                    copy_result=False,
                )
                return _build_filtered(all_items, device_opt_items, visible_items)
            filtered_src, summary, sites_opts, vrfs_opts, devs_opts = get_or_load(
                'current_discovered_endpoints_filtered',
                scope_key=scope_key,
                params_key=(network_scope, source_stamp, norm_site, norm_vrf, norm_dev, norm_q, kind, evidence_status, registration_status, endpoint_class),
                loader=_load_filtered,
                copy_result=False,
            )
    page_items, total, safe_page, safe_page_size, has_more = _paginate(filtered_src, page, page_size)
    return {
        "items": [dict(i) for i in page_items], "total": total, "page": safe_page, "page_size": safe_page_size, "has_more": has_more,
        "summary": dict(summary),
        "sites": [dict(x) for x in sites_opts], "vrfs": [dict(x) for x in vrfs_opts], "devices": [dict(x) for x in devs_opts], "network_scope": network_scope,
    }

def get_current_discovered_endpoint(observation_id: str, *, visible_scopes: set[tuple[str, str]] | None = None) -> dict[str, Any] | None:
    with _db_conn() as conn:
        fdb_items = _current_fdb_endpoint_projection(conn)
        items = [*_current_arp_ndp_projection(conn), *fdb_items]
        if visible_scopes is not None:
            items = [i for i in items if (str(i.get('tenant_id') or ''), str(i.get('site_id') or '')) in visible_scopes]
        items = _supersede_older_endpoint_context_observations(items)
        _classify_current_endpoint_rows(items, fdb_items, *_current_infrastructure_ip_keys(conn, visible_scopes))
        matches = [i for i in items if i.get("id") == observation_id]
        if len(matches) != 1: return None
        latest = matches[0]
        if latest.get("source_type") == "mac": return latest
        return {**latest, "source_evidence_count": 1, "observations": [_evidence_observation_dict(latest, interface_name=latest["source_interface_name"], observation_source=latest["observation_source"], projected_at="")]}

def _verify_active_space_share(conn, address_space_id: str, tenant_id: str, err: str) -> None:
    sp = conn.execute("SELECT security_tenant_id, status FROM ipam_address_spaces WHERE id = ? FOR SHARE", (address_space_id,)).fetchone()
    if not sp or str(sp["security_tenant_id"] or "") != tenant_id or str(sp["status"] or "") != "active":
        raise ValueError(err)

def register_current_endpoint_observation(*, observation_id: str, subnet_id: str, expected_observed_at: str, confirmed_scope: bool, requested_by: str, audit_context: dict[str, Any] | None = None) -> dict[str, Any]:
    if not confirmed_scope: raise ValueError("scope_confirmation_required")
    with _db_conn(rollback_on_error=True) as conn:
        pre = _find_unique_current_obs(conn, observation_id, supersede=True)
        if pre.get("source_type") not in {"arp", "ndp"} or not pre.get("ip"): raise ValueError("registration_requires_ip_observation")
        iface_keys, mgd_keys, mgd_ips = _current_infrastructure_ip_keys(conn)
        obs_scope_ip = (str(pre.get("tenant_id") or DEFAULT_TENANT_ID), str(pre.get("site_id") or ""), str(pre.get("ip") or ""))
        if obs_scope_ip in iface_keys or obs_scope_ip in mgd_keys or (obs_scope_ip[0], obs_scope_ip[2]) in mgd_ips or _is_virtual_gateway_mac(pre.get("mac")):
            raise ValueError("infrastructure_address_not_terminal")
        pre_prefix_row = conn.execute("SELECT id, prefix, tenant_id, site_id, vrf_id, address_space_id, status, is_active FROM prefixes WHERE id = ?", (subnet_id,)).fetchone()
        if not pre_prefix_row: raise LookupError("subnet_not_found")
        pre_prefix = dict(pre_prefix_row)
        p_tenant, space_id = str(pre_prefix.get("tenant_id") or DEFAULT_TENANT_ID), str(pre_prefix.get("address_space_id") or "")
        if p_tenant != str(pre.get("tenant_id") or DEFAULT_TENANT_ID): raise ValueError("subnet_tenant_does_not_match_source")
        if not space_id: raise ValueError("subnet_address_space_required")
        pre_space = conn.execute("SELECT security_tenant_id, status, kind, vrf_id FROM ipam_address_spaces WHERE id = ?", (space_id,)).fetchone()
        if not pre_space: raise ValueError("subnet_address_space_invalid")
        if str(pre_space["security_tenant_id"] or "") != p_tenant or str(pre_space["status"] or "") != "active": raise ValueError("subnet_address_space_not_active")
        src_ctx = str(pre.get("vrf_context_status") or "unknown")
        if (src_ctx == "explicit_global" and str(pre_space["kind"] or "") != "global") or (src_ctx == "explicit_vrf" and (str(pre_space["kind"] or "") != "vrf" or str(pre_prefix.get("vrf_id") or "") != str(pre.get("vrf_id") or ""))) or (pre.get("scope_status") == "resolved" and str(pre.get("address_space_id") or "") != space_id):
            raise ValueError("observation_address_space_mismatch")
        _require_ip_in_prefix(pre_prefix.get("prefix"), pre.get("ip"))
        from services.ipam_address_space_service import lock_ipam_scope
        lock_ipam_scope(conn, security_tenant_id=p_tenant, address_space_id=space_id, vrf_id=str(pre_prefix.get("vrf_id") or ""))
        prefix_row = conn.execute("SELECT * FROM prefixes WHERE id = ? FOR UPDATE", (subnet_id,)).fetchone()
        if not prefix_row: raise LookupError("subnet_not_found")
        prefix = dict(prefix_row)
        if (str(prefix.get("tenant_id") or DEFAULT_TENANT_ID), str(prefix.get("site_id") or ""), str(prefix.get("vrf_id") or ""), str(prefix.get("address_space_id") or "")) != (p_tenant, str(pre_prefix.get("site_id") or ""), str(pre_prefix.get("vrf_id") or ""), space_id):
            raise ValueError("subnet_scope_changed")
        if _prefix_inactive(prefix): raise ValueError("subnet_not_active")
        _verify_active_space_share(conn, space_id, p_tenant, "subnet_address_space_not_active")
        target_dev_id = str(pre.get("source_device_id") or "")
        target_ip = str(pre.get("ip") or "") or None
        obs_src = str(pre.get("observation_source") or pre.get("source_type") or "arp")
        displayed, current = _current_endpoint_is_current(conn, observation_id, device_id=target_dev_id, observation_source=obs_src, target_ip=target_ip)
        if not any(i.get("id") == observation_id for i in _supersede_older_endpoint_context_observations(_current_endpoint_projection(conn, observation_source=obs_src, target_ip=target_ip))): raise ValueError("observation_not_current")
        if displayed.get("scope_status") == "resolved" and str(displayed.get("address_space_id") or "") != space_id: raise ValueError("observation_address_space_mismatch")
        if str(displayed.get("tenant_id") or DEFAULT_TENANT_ID) != p_tenant: raise ValueError("subnet_tenant_does_not_match_source")
        _verify_observed_time(displayed.get("observed_at"), expected_observed_at)
        device = conn.execute("SELECT id, COALESCE(NULLIF(btrim(tenant_id), ''), ?) AS tenant_id, COALESCE(site_id, '') AS site_id, hostname FROM devices WHERE id = ? FOR SHARE", (DEFAULT_TENANT_ID, displayed["source_device_id"])).fetchone()
        if not device: raise LookupError("source_device_not_found")
        dev_tenant = str(device["tenant_id"] or DEFAULT_TENANT_ID)
        if dev_tenant != p_tenant: raise ValueError("subnet_tenant_does_not_match_source")
        _, address = _require_ip_in_prefix(prefix.get("prefix"), displayed.get("ip"))
        from services.ipam_service import _create_address_with_conn
        from services.audit_service import log_audit_event
        src_dev, src_if = str(device["hostname"] or device["id"] or ""), str(displayed.get("source_interface_name") or "")
        source_note = "当前 ARP 观察经操作者确认登记；主机归属待核实。" + (f" 来源设备/接口：{src_dev} {src_if}".strip() if (src_dev or src_if) else "")
        addr_res = _create_address_with_conn(conn, subnet_id, address=str(address), hostname="", device_id="", interface_name="", mac_address=_normalized_mac(displayed.get("mac")) or "", device_type="", description=source_note, status="active", lock_prefix=False, requested_by=requested_by, source_type="ipam_current_endpoint", source_ref=observation_id)
        log_audit_event(
            event_type="ipam.discovery.register", category="ipam", severity="info", status="success",
            summary=f"Registered current endpoint {address} in explicit Prefix {subnet_id}", target_type="ip_address", target_id=addr_res.get("id"), target_name=subnet_id,
            before={"registration_status": "unregistered"}, after={"registration_status": "registered", "address": str(address), "subnet_id": subnet_id},
            details={"current_observation_id": observation_id, "generation": int(current["generation"]), "explicit_prefix_selection": True, "source_context_resolution": displayed.get("scope_status")},
            conn=conn, **dict(audit_context or {}),
        )
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return {
            "ok": True, "ipam_address_id": str(addr_res.get("id") or ""), "observation_id": observation_id, "created": not bool(addr_res.get("reused")), "assertion_id": "",
            "scope": {"tenant_id": p_tenant, "site_id": str(prefix.get("site_id") or ""), "vrf_id": str(prefix.get("vrf_id") or ""), "subnet_id": subnet_id},
            "source_scope": {"tenant_id": dev_tenant, "site_id": str(device["site_id"] or ""), "vrf_id": str(displayed.get("vrf_id") or ""), "address_space_id": displayed.get("address_space_id"), "context_status": displayed.get("scope_status")},
        }

def calibrate_current_endpoint_mac(*, observation_id: str, ipam_address_id: str, expected_observed_at: str, expected_mac_address: str, confirmed: bool, audit_context: dict[str, Any] | None = None) -> dict[str, Any]:
    if not confirmed: raise ValueError("mac_calibration_confirmation_required")
    with _db_conn(rollback_on_error=True) as conn:
        pre = _find_unique_current_obs(conn, observation_id)
        if not pre.get("address_space_id") or pre.get("scope_status") != "resolved": raise ValueError("observation_not_calibration_safe")
        pre_addr_row = conn.execute("SELECT ip.id, ip.address, ip.address_inet, ip.address_space_id, ip.status, p.id AS prefix_id, p.tenant_id AS prefix_tenant_id, p.site_id AS prefix_site_id, p.vrf_id AS prefix_vrf_id, p.address_space_id AS prefix_address_space_id, p.status AS prefix_status, p.is_active AS prefix_is_active FROM ip_addresses ip JOIN prefixes p ON p.id = ip.subnet_id WHERE ip.id = ?", (ipam_address_id,)).fetchone()
        if not pre_addr_row: raise LookupError("ipam_address_not_found")
        pre_addr = dict(pre_addr_row)
        space_id, addr_field_sp = str(pre_addr.get("prefix_address_space_id") or ""), str(pre_addr.get("address_space_id") or "")
        tenant_id, p_vrf_id = str(pre_addr.get("prefix_tenant_id") or DEFAULT_TENANT_ID), str(pre_addr.get("prefix_vrf_id") or "")
        if not space_id or (addr_field_sp and addr_field_sp != space_id) or space_id != str(pre.get("address_space_id") or "") or tenant_id != str(pre.get("tenant_id") or "") or _normalized_ip(pre_addr.get("address_inet") or pre_addr.get("address")) != str(pre.get("ip") or ""):
            raise ValueError("observation_scope_does_not_match_ipam")
        pre_sp = conn.execute("SELECT security_tenant_id, status FROM ipam_address_spaces WHERE id = ?", (space_id,)).fetchone()
        if not pre_sp or str(pre_sp["security_tenant_id"] or "") != tenant_id or str(pre_sp["status"] or "") != "active": raise ValueError("observation_scope_does_not_match_ipam")
        if str(pre_addr.get("prefix_status") or "active") != "active" or pre_addr.get("prefix_is_active") in (False, 0): raise ValueError("ipam_address_not_active")
        from services.ipam_address_space_service import lock_ipam_scope
        lock_ipam_scope(conn, security_tenant_id=tenant_id, address_space_id=space_id, vrf_id=p_vrf_id)
        prefix_row = conn.execute("SELECT * FROM prefixes WHERE id = ? FOR UPDATE", (str(pre_addr["prefix_id"]),)).fetchone()
        if not prefix_row: raise LookupError("ipam_prefix_not_found")
        prefix = dict(prefix_row)
        if (str(prefix.get("tenant_id") or DEFAULT_TENANT_ID), str(prefix.get("site_id") or ""), str(prefix.get("vrf_id") or ""), str(prefix.get("address_space_id") or "")) != (tenant_id, str(pre_addr.get("prefix_site_id") or ""), p_vrf_id, space_id) or _prefix_inactive(prefix):
            raise ValueError("ipam_scope_changed")
        _verify_active_space_share(conn, space_id, tenant_id, "observation_scope_does_not_match_ipam")
        addr_row = conn.execute("SELECT * FROM ip_addresses WHERE id = ? FOR UPDATE", (ipam_address_id,)).fetchone()
        if not addr_row: raise LookupError("ipam_address_not_found")
        address = dict(addr_row)
        if str(address.get("address_space_id") or prefix.get("address_space_id") or "") != space_id or (address.get("address_space_id") and str(address.get("address_space_id")) != str(prefix.get("address_space_id") or "")) or (address.get("tenant_id") and str(address.get("tenant_id")) != tenant_id):
            raise ValueError("ipam_scope_changed")
        if str(address.get("status") or "active") in {"released", "available"}: raise ValueError("ipam_address_not_active")
        target_dev_id = str(pre.get("source_device_id") or "")
        target_ip = str(pre.get("ip") or "") or None
        obs_src = str(pre.get("observation_source") or pre.get("source_type") or "arp")
        displayed, current = _current_endpoint_is_current(conn, observation_id, device_id=target_dev_id, observation_source=obs_src, target_ip=target_ip)
        if displayed.get("scope_status") != "resolved" or str(displayed.get("address_space_id") or "") != space_id or str(displayed.get("tenant_id") or "") != tenant_id:
            raise ValueError("observation_scope_does_not_match_ipam")
        _verify_observed_time(displayed.get("observed_at"), expected_observed_at)
        same_scope_ip = [i for i in _current_arp_ndp_projection(conn, target_ip=str(displayed.get("ip") or "") or None) if str(i.get("tenant_id") or "") == tenant_id and str(i.get("address_space_id") or "") == space_id and str(i.get("ip") or "") == str(displayed.get("ip") or "") and i.get("scope_status") == "resolved"]
        if len(same_scope_ip) != 1 or same_scope_ip[0].get("id") != observation_id: raise ValueError("observation_not_unique_in_address_space")
        if _normalized_ip(address.get("address_inet") or address.get("address")) != str(displayed.get("ip") or ""): raise ValueError("observation_scope_does_not_match_ipam")
        cur_mac, obs_mac = _apply_mac_calibration(conn, address, ipam_address_id=ipam_address_id, expected_mac_address=expected_mac_address, observed_mac=displayed.get("observed_mac"))
        from services.audit_service import log_audit_event
        log_audit_event(
            event_type="ipam.discovery.mac_calibrate", category="ipam", severity="warning", status="success",
            summary=f"Calibrated IPAM MAC for address {ipam_address_id}", target_type="ip_address", target_id=ipam_address_id,
            before={"mac_address": cur_mac}, after={"mac_address": obs_mac, "current_observation_id": observation_id},
            details={"confirmed": True, "observed_at": displayed.get("observed_at"), "address_space_id": space_id, "generation": int(current["generation"])},
            conn=conn, **dict(audit_context or {}),
        )
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return {"ok": True, "ipam_address_id": ipam_address_id, "observation_id": observation_id, "previous_mac": cur_mac, "mac": obs_mac, "observed_at": displayed.get("observed_at"), "scope": {"tenant_id": tenant_id, "site_id": str(prefix.get("site_id") or ""), "vrf_id": str(prefix.get("vrf_id") or ""), "address_space_id": space_id}}

def _current_routing_context_mappings(conn) -> dict[tuple[str, str], list[dict[str, Any]]]:
    rows = conn.execute("SELECT c.device_id, c.context_source, c.context_type, c.local_context_key, c.address_space_id, COALESCE(NULLIF(btrim(d.tenant_id), ''), 'tenant-default') AS device_tenant_id, s.security_tenant_id, s.kind AS address_space_kind, s.vrf_id, s.status AS address_space_status FROM ipam_device_routing_contexts c JOIN devices d ON d.id = c.device_id JOIN ipam_address_spaces s ON s.id = c.address_space_id WHERE c.status = 'active' AND s.status = 'active' ORDER BY c.device_id, c.local_context_key, c.context_source").fetchall()
    mappings: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        item = dict(row)
        ctx_type = str(item.get('context_type') or '')
        expected_kind = ctx_type if ctx_type in {'vrf', 'global'} else ''
        if str(item.get('security_tenant_id') or '') == str(item.get('device_tenant_id') or '') and expected_kind and str(item.get('address_space_kind') or '') == expected_kind:
            mappings.setdefault((str(item.get('device_id') or ''), str(item.get('local_context_key') or '')), []).append(item)
    return mappings

def _current_arp_collection_state(conn, *, devices: dict[str, dict[str, Any]], scope_visible) -> dict[str, Any]:
    status_by_device = {str(r['device_id']): dict(r) for r in conn.execute("SELECT device_id, status, source, last_attempt_at, last_success_at, coverage_total, coverage_supported, metadata_json FROM device_collection_status WHERE collector = 'arp' ORDER BY device_id").fetchall()}
    sweep = dict(sr) if (sr := conn.execute("SELECT * FROM collector_sweep_state WHERE collector = 'arp'").fetchone()) else {}
    run_id = str(sweep.get('last_run_id') or '').strip()
    current_by_device = {did: {**st, '_metadata': meta} for did, st in status_by_device.items() if run_id and str((meta := _json_object(st.get('metadata_json'))).get('collection_run_id') or '').strip() == run_id}
    try: eligible, selected, successful, failed, collected = (int(sweep.get(k) or 0) for k in ('last_eligible', 'last_selected', 'last_successful', 'last_failed', 'last_collected'))
    except (TypeError, ValueError): eligible = selected = successful = failed = collected = 0
    (started_at, started_state), (completed_at, completed_state) = _parse_time(sweep.get('last_started_at')), _parse_time(sweep.get('last_completed_at'))
    def result_is_complete(status: dict[str, Any]) -> bool:
        try: cov_total, entry_cnt, cov_supp = int(status.get('coverage_total') or 0), int((status.get('_metadata') or {}).get('entry_count')), int(status.get('coverage_supported') or 0)
        except (TypeError, ValueError): return False
        (att_at, att_st), (suc_at, suc_st) = _parse_time(status.get('last_attempt_at')), _parse_time(status.get('last_success_at'))
        return bool(status.get('status') == 'success' and str(status.get('source') or '') == 'arp_sweep' and cov_supp > 0 and entry_cnt == cov_total and att_st == suc_st == 'valid' and att_at and suc_at and att_at == suc_at and started_state == completed_state == 'valid' and started_at and completed_at and started_at <= att_at <= suc_at <= completed_at)
    valid_current = {did: st for did, st in current_by_device.items() if result_is_complete(st)}
    visible_status_set = all(scope_visible(devices.get(did, {}).get('tenant_id'), devices.get(did, {}).get('site_id')) for did in current_by_device)
    complete = bool(run_id and eligible > 0 and selected == eligible and successful == selected and failed == 0 and selected == len(current_by_device) and len(valid_current) == len(current_by_device) and bool(current_by_device) and visible_status_set and started_state == completed_state == 'valid' and started_at and completed_at and completed_at >= started_at and sum(int(st.get('coverage_total') or 0) for st in current_by_device.values()) == collected)
    return {'sweep': sweep, 'run_id': run_id, 'status_by_device': status_by_device, 'current_by_device': current_by_device, 'valid_current_by_device': valid_current, 'complete': complete, 'started_at': started_at, 'completed_at': completed_at, 'eligible': eligible, 'selected': selected, 'successful': successful, 'failed': failed, 'collected': collected}

def _reconciliation_ipam_status(item: dict[str, Any]) -> str: return str(item.get("status") or "active").strip().lower()

def _reconciliation_address_is_stale_eligible(item: dict[str, Any]) -> bool:
    if any(str(item.get(k) or "").strip().lower() in {"loopback", "vip", "virtual", "virtual_ip", "virtual-ip", "virtual ip"} for k in ("purpose", "device_type", "network_type", "interface_type", "linked_interface_role")):
        return False
    iname = str(item.get("interface_name") or "").strip().lower()
    return not iname.startswith("loopback") and not (iname.startswith("lo") and not iname.startswith("local"))

def _current_endpoint_observation_metadata(observation: dict[str, Any]) -> dict[str, Any]:
    return _json_object(observation.get("metadata_json", observation.get("metadata")))

def _current_neighbor_projection_activity(observation: dict[str, Any], *, recent: bool) -> dict[str, Any]:
    source, latest_status = str(observation.get("observation_source") or "arp").strip().lower(), str(observation.get("latest_status") or "").strip().lower()
    latest_attempt, last_success = int(observation.get("latest_attempt_generation") or 0), int(observation.get("last_success_generation") or 0)
    latest_is_current = latest_attempt > 0 and latest_attempt == last_success and latest_status in {"complete", "scope_unknown"}
    meta = _current_endpoint_observation_metadata(observation)
    nstate = str(meta.get("neighbor_state") or "").strip().lower()
    return {"latest_success_is_current_attempt": latest_is_current, "evidence_status": ("recent" if recent else "outside_recent_window") if latest_is_current else "latest_attempt_incomplete", "is_active": bool(latest_is_current and recent and (source != "ndp" or nstate in {"active", "reachable"})), "neighbor_state": nstate, "if_index": meta.get("if_index"), "zone_index": meta.get("zone_index")}

def _endpoint_source_identity(source: dict[str, Any]) -> tuple[str, ...]:
    from core.interface_utils import normalize_interface_name
    z = source.get("zone_index")
    return (str(source.get("tenant_id") or ""), str(source.get("site_id") or ""), str(source.get("address_space_id") or ""), str(source.get("ip") or ""), _normalized_mac(source.get("mac")), str(source.get("vlan") or ""), str(source.get("source_device_id") or ""), normalize_interface_name(str(source.get("interface_name") or "")).strip().lower(), str(source.get("local_context_key") or ""), str(source.get("if_index") or ""), "" if z is None else str(z))

def _evidence_device_dict(source: dict[str, Any]) -> dict[str, Any]:
    return {"id": source.get("source_device_id") or "", "name": source.get("source_device_name") or source.get("device_name") or "", "interface_name": source.get("interface_name") or "", "source_kind": source.get("source_kind") or "", "ip": source.get("ip") or "", "mac": source.get("mac") or "", "vlan": source.get("vlan") or "", "address_space_id": source.get("address_space_id") or "", "local_context_key": source.get("local_context_key") or "", "observation_id": source.get("id") or ""}

def build_ipam_reconciliation(conn, *, active_tab: str = "", q: str = "", page: int | None = None, page_size: int = 20, visible_scopes: set[tuple[str, str]] | None = None) -> dict[str, Any]:
    now = _utc_now()
    from core.interface_utils import normalize_interface_name
    from services.ipam_current_endpoint_observation_service import get_current_endpoint_collection_states, list_current_endpoint_observations
    from services.ipam_inventory_scope import load_inventory_catalog, match_inventory_prefix
    from services.ipam_service import _current_cmdb_interface_ip_observations
    prefix_catalog, _, _ = load_inventory_catalog(conn)
    _, all_ipam_records = _ipam_address_index(conn)
    devices, sites, vrfs = _device_catalog(conn)
    address_spaces = {str(r["id"]): dict(r) for r in conn.execute("SELECT id, security_tenant_id, kind, vrf_id, status FROM ipam_address_spaces").fetchall()}
    scope_visible = lambda tenant_id, site_id: visible_scopes is None or (str(tenant_id or ""), str(site_id or "")) in visible_scopes
    ipam_records = [i for i in all_ipam_records if scope_visible(i.get("_tenant_id"), i.get("_site_id"))]
    allocated_records = [i for i in ipam_records if _reconciliation_ipam_status(i) not in {"available", "released"}]
    ipam_by_space_ip, all_ipam_by_space_ip = {}, {}
    for item in ipam_records:
        if (sp_id := str(item.get("_address_space_id") or "")):
            key = (str(item.get("_tenant_id") or ""), sp_id, str(item.get("_address") or ""))
            all_ipam_by_space_ip.setdefault(key, []).append(item)
            if not item.get("_scope_conflict"): ipam_by_space_ip.setdefault(key, []).append(item)
    context_mappings = _current_routing_context_mappings(conn)
    collection_state = _current_arp_collection_state(conn, devices=devices, scope_visible=scope_visible)
    source_set_known, current_run_id, valid_current_by_device = bool(collection_state["complete"]), str(collection_state["run_id"] or ""), collection_state["valid_current_by_device"]
    last_checked_at = _iso(collection_state["completed_at"]) if collection_state["completed_at"] else ""
    def scope_for_device(device_id: str, address_space_id: str = "") -> dict[str, Any]:
        device = devices.get(str(device_id or ""))
        if not device: return {"tenant_id": "", "site_id": "", "vrf_id": "", "scope_status": "scope_pending", "reason": "source_device_not_found"}
        res = _resolve_device_scope(device, sites, vrfs)
        tid, sid = str(res.get("tenant_id") or ""), str(res.get("site_id") or "")
        if res.get("scope_status") == "conflict": return {**res, "reason": "source_device_scope_conflict"}
        if not tid or not sid: return {**res, "scope_status": "scope_pending", "reason": "source_device_scope_missing"}
        sp = address_spaces.get(str(address_space_id or ""))
        if not sp or str(sp.get("status") or "") != "active" or str(sp.get("security_tenant_id") or "") != tid: return {**res, "scope_status": "scope_pending", "reason": "address_space_mapping_missing"}
        return {**res, "tenant_id": tid, "site_id": sid, "vrf_id": str(sp.get("vrf_id") or ""), "address_space_id": str(address_space_id), "scope_status": "resolved", "reason": ""}
    def endpoint_scope(endpoint: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
        dev_id = str(endpoint.get("switch_id") or "")
        device = devices.get(dev_id)
        if not device: return scope_for_device(dev_id), "", "source_device_not_found"
        base = _resolve_device_scope(device, sites, vrfs)
        if base.get("scope_status") == "conflict": return base, "", "source_device_scope_conflict"
        local_key = str(endpoint.get("vrf") or "").strip()
        if not local_key: return {**base, "scope_status": "scope_pending"}, "", "routing_context_mapping_missing"
        identities = {(str(r.get("address_space_id") or ""), str(r.get("context_type") or "")) for r in context_mappings.get((dev_id, local_key), [])}
        if len(identities) != 1: return {**base, "scope_status": "scope_pending"}, "", ("routing_context_mapping_ambiguous" if identities else "routing_context_mapping_missing")
        sp_id, ctx_type = next(iter(identities))
        res = scope_for_device(dev_id, sp_id)
        return (res, ctx_type, "") if res.get("scope_status") == "resolved" else (res, "", str(res.get("reason") or "routing_context_mapping_invalid"))
    unscoped, unresolved_by_tenant_ip, unresolved_by_tenant_site_ip = {}, set(), set()
    def add_unscoped(item: dict[str, Any], *, reason: str, source_kind: str) -> None:
        rec = {**item, "kind": source_kind, "reason": reason, "scope_status": str(item.get("scope_status") or "scope_pending"), "address_space_id": str(item.get("address_space_id") or "")}
        unscoped[(source_kind, rec.get("id"), rec.get("ip"), reason)] = rec
        tid, sid, ip_val = str(rec.get("tenant_id") or ""), str(rec.get("site_id") or ""), str(rec.get("ip") or "")
        if tid and ip_val:
            unresolved_by_tenant_ip.add((tid, ip_val))
            if sid: unresolved_by_tenant_site_ip.add((tid, sid, ip_val))
    active_endpoint_rows = conn.execute("SELECT id, ip, mac, hostname, switch_id, switch_port, vlan, vrf, site, source_type, first_seen, last_seen, is_active FROM network_endpoints WHERE is_active = 1 ORDER BY ip, id").fetchall()
    active_endpoint_count, endpoint_times, recent_endpoint_times, endpoint_count_identities, current_endpoint_sources, recent_delta = 0, [], [], set(), [], timedelta(minutes=_recent_minutes())
    for raw in active_endpoint_rows:
        ep = dict(raw)
        if str(ep.get("source_type") or "arp").strip().lower() != "arp" or not (ip := _normalized_ip(ep.get("ip"))): continue
        obs_at, t_state = _parse_time(ep.get("last_seen"))
        recent = bool(obs_at and t_state == "valid" and obs_at <= now and now - obs_at <= recent_delta)
        res, ctx_type, reason = endpoint_scope(ep)
        dev_id, mac = str(ep.get("switch_id") or ""), _normalized_mac(ep.get("mac"))
        dev, sid, tid = devices.get(dev_id) or {}, str(res.get("site_id") or ""), str(res.get("tenant_id") or "")
        source = {
            "id": str(ep.get("id") or ""), "ip": ip, "address": ip, "mac": mac, "mac_address": mac, "hostname": str(ep.get("hostname") or ""),
            "device_id": dev_id, "source_device_id": dev_id, "source_device_name": str(dev.get("hostname") or dev_id), "device_name": str(dev.get("hostname") or ep.get("hostname") or dev_id),
            "interface_name": str(ep.get("switch_port") or ""), "vlan": str(ep.get("vlan") or ""), "vrf": str(ep.get("vrf") or ""),
            "site_id": sid, "site_name": str(sites.get(sid, {}).get("site_name") or ""), "tenant_id": tid, "vrf_id": str(res.get("vrf_id") or ""),
            "address_space_id": str(res.get("address_space_id") or ""), "scope_status": str(res.get("scope_status") or "scope_pending"),
            "observed_at": str(ep.get("last_seen") or ""), "timestamp_status": t_state, "evidence_status": "recent" if recent else "outside_current_window",
            "context_source": "arp", "context_type": ctx_type or "unknown", "local_context_key": str(ep.get("vrf") or ""), "source_kind": "network_endpoint",
        }
        if not scope_visible(tid, sid): continue
        if obs_at and t_state == "valid": endpoint_times.append(obs_at)
        if recent and (src_id := _endpoint_source_identity(source)) not in endpoint_count_identities:
            endpoint_count_identities.add(src_id)
            active_endpoint_count += 1
            recent_endpoint_times.append(obs_at)
        if source["scope_status"] != "resolved": add_unscoped(source, reason=reason or "source_scope_unresolved", source_kind="network_endpoint")
        elif recent: current_endpoint_sources.append(source)
    current_neighbor_rows = [*list_current_endpoint_observations(conn, observation_source="arp"), *list_current_endpoint_observations(conn, observation_source="ndp")]
    current_neighbor_sources, current_neighbor_coverage_incomplete, current_neighbor_visible_count, current_neighbor_last_success_times = [], False, 0, []
    for raw in current_neighbor_rows:
        obs = dict(raw)
        if not (ip := _normalized_ip(obs.get("ip_address"))): continue
        obs_src, dev_id = str(obs.get("observation_source") or "arp"), str(obs.get("source_device_id") or "")
        source_kind, dev = f"current_{obs_src}", devices.get(dev_id) or {}
        base_scope = _resolve_device_scope(dev, sites, vrfs) if dev else {"tenant_id": "", "site_id": "", "scope_status": "scope_pending"}
        tid, sid = str(base_scope.get("tenant_id") or obs.get("tenant_id") or ""), str(obs.get("asset_site_id") or obs.get("device_site_id") or base_scope.get("site_id") or "")
        if not scope_visible(tid, sid): continue
        current_neighbor_visible_count += 1
        ls_t, ls_st = _parse_time(obs.get("last_success_at"))
        if ls_t and ls_st == "valid": current_neighbor_last_success_times.append(ls_t)
        obs_at = obs.get("observed_at")
        obs_t, t_st = _parse_time(obs_at)
        if obs_t and t_st == "valid": endpoint_times.append(obs_t)
        activity = _current_neighbor_projection_activity(obs, recent=bool(obs_t and t_st == "valid" and obs_t <= now and now - obs_t <= recent_delta))
        if not activity["latest_success_is_current_attempt"]: current_neighbor_coverage_incomplete = True
        sp_id = str(obs.get("address_space_id") or "")
        res = scope_for_device(dev_id, sp_id) if sp_id else {**base_scope, "scope_status": "scope_pending", "reason": "routing_context_mapping_missing"}
        mac, dev_name = _normalized_mac(obs.get("mac_address")), str(obs.get("source_device_name") or dev.get("hostname") or dev_id)
        common = {
            "id": _current_endpoint_observation_id(obs), "ip": ip, "address": ip, "mac": mac, "mac_address": mac,
            "hostname": str(obs.get("source_device_name") or dev.get("hostname") or ""), "device_id": dev_id, "source_device_id": dev_id,
            "source_device_name": dev_name, "device_name": dev_name, "interface_name": str(obs.get("interface_name") or ""),
            "vlan": str(obs.get("vlan_id") or ""), "vrf": str(obs.get("local_context_key") or ""), "site_id": sid,
            "site_name": str(sites.get(sid, {}).get("site_name") or ""), "tenant_id": tid, "observed_at": str(obs_at or ""), "timestamp_status": t_st,
            "evidence_status": activity["evidence_status"], "context_source": str(obs.get("context_source") or ""),
            "local_context_key": str(obs.get("local_context_key") or ""), "generation": int(obs.get("generation") or 0),
            "neighbor_state": activity["neighbor_state"], "if_index": activity["if_index"], "zone_index": activity["zone_index"], "source_kind": source_kind,
        }
        if res.get("scope_status") != "resolved":
            unresolved = {**common, "vrf_id": "", "address_space_id": "", "scope_status": "scope_pending", "context_type": str(obs.get("context_type") or "unknown")}
            reason = str(res.get("reason") or "routing_context_mapping_missing")
            if not sp_id and dev_id and unresolved["local_context_key"]:
                idents = {(str(i.get("address_space_id") or ""), str(i.get("context_type") or "")) for i in context_mappings.get((dev_id, unresolved["local_context_key"]), []) if str(i.get("context_source") or "") == unresolved["context_source"]}
                if len(idents) > 1: reason = "routing_context_mapping_ambiguous"
                elif idents: reason = "routing_context_mapping_invalid"
            add_unscoped(unresolved, reason=reason, source_kind=source_kind)
            continue
        source = {**common, "vrf_id": str(res.get("vrf_id") or ""), "address_space_id": str(res.get("address_space_id") or ""), "scope_status": "resolved", "context_type": str(obs.get("resolved_context_type") or "") or "unknown", "last_success_at": str(obs.get("last_success_at") or ""), "collection_status": str(obs.get("latest_status") or ""), "coverage_complete": activity["latest_success_is_current_attempt"]}
        if activity["is_active"] and (ident := _endpoint_source_identity(source)) not in endpoint_count_identities:
            endpoint_count_identities.add(ident)
            active_endpoint_count += 1
            recent_endpoint_times.append(obs_t)
        current_neighbor_sources.append(source)
    current_neighbor_states = [*get_current_endpoint_collection_states(conn, observation_source="arp"), *get_current_endpoint_collection_states(conn, observation_source="ndp")]
    for st in current_neighbor_states:
        if str(st.get("latest_status") or "") != "complete" or int(st.get("latest_attempt_generation") or 0) != int(st.get("last_success_generation") or 0):
            current_neighbor_coverage_incomplete = True
        ls_t, ls_st = _parse_time(st.get("last_success_at"))
        if ls_t and ls_st == "valid": current_neighbor_last_success_times.append(ls_t)
    current_neighbor_identities = {_endpoint_source_identity(i) for i in current_neighbor_sources}
    current_endpoint_sources = [i for i in current_endpoint_sources if _endpoint_source_identity(i) not in current_neighbor_identities] + current_neighbor_sources
    interface_snapshot_ip_count, current_interface_sources = 0, []
    for raw in _current_cmdb_interface_ip_observations(conn):
        iface = dict(raw)
        if not (ip := _normalized_ip(iface.get("ip_address"))): continue
        dev_id = str(iface.get("device_id") or "")
        dev = devices.get(dev_id) or {}
        base_scope = _resolve_device_scope(dev, sites, vrfs) if dev else {"tenant_id": "", "site_id": "", "scope_status": "scope_pending"}
        tid, sid = str(base_scope.get("tenant_id") or iface.get("tenant_id") or ""), str(iface.get("asset_site_id") or iface.get("device_site_id") or base_scope.get("site_id") or "")
        if not scope_visible(tid, sid): continue
        interface_snapshot_ip_count += 1
        sp_id, dname = str(iface.get("address_space_id") or ""), str(iface.get("device_hostname") or dev_id)
        sp = address_spaces.get(sp_id) if sp_id else None
        common_if = {"id": f"interface:{dev_id}:{iface.get('normalized_interface_name') or ''}:{ip}", "ip": ip, "address": ip, "device_id": dev_id, "source_device_id": dev_id, "source_device_name": dname, "device_name": dname, "interface_name": str(iface.get("interface_name") or ""), "tenant_id": tid, "site_id": sid, "site_name": str(sites.get(sid, {}).get("site_name") or ""), "observed_at": str(iface.get("observed_at") or ""), "timestamp_status": _parse_time(iface.get("observed_at"))[1], "context_source": str(iface.get("context_source") or ""), "context_type": str(iface.get("context_type") or "unknown"), "local_context_key": str(iface.get("local_context_key") or "")}
        if base_scope.get("scope_status") == "conflict" or not tid or not sid or not sp or str(sp.get("status") or "") != "active" or str(sp.get("security_tenant_id") or "") != tid:
            add_unscoped({**common_if, "address_space_id": "", "scope_status": "scope_pending"}, reason="interface_routing_context_unmapped", source_kind="interface_snapshot")
        else:
            current_interface_sources.append({**common_if, "mac": "", "mac_address": "", "hostname": str(iface.get("device_hostname") or ""), "vrf_id": str(iface.get("mapped_vrf_id") or sp.get("vrf_id") or ""), "address_space_id": sp_id, "scope_status": "resolved", "source_kind": "interface_snapshot", "evidence_status": "current_successful_interface_snapshot"})
    all_current_sources = [*current_endpoint_sources, *current_interface_sources]
    current_observed_by_space_ip = {(str(i.get("tenant_id") or ""), str(i.get("address_space_id") or ""), str(i.get("ip") or "")) for i in all_current_sources}
    undocumented, mismatched = {}, {}
    for source in all_current_sources:
        tid, sid, sp_id, ip = str(source.get("tenant_id") or ""), str(source.get("site_id") or ""), str(source.get("address_space_id") or ""), str(source.get("ip") or "")
        key = (tid, sp_id, ip)
        conflicts = [c for c in all_ipam_by_space_ip.get(key, []) if c.get("_scope_conflict")]
        candidates = [c for c in ipam_by_space_ip.get(key, []) if not c.get("_site_id") or str(c.get("_site_id") or "") == sid]
        if conflicts and not candidates:
            add_unscoped({**source, "ipam_address_id": "", "scope_status": "conflict"}, reason="ipam_scope_conflict", source_kind=str(source.get("source_kind") or "endpoint"))
            continue
        if len(candidates) > 1:
            add_unscoped({**source, "ipam_address_id": "", "scope_status": "conflict"}, reason="duplicate_ipam_scope_records", source_kind=str(source.get("source_kind") or "endpoint"))
            continue
        ev_dev = _evidence_device_dict(source)
        if not candidates:
            identity = (tid, sp_id, sid, ip)
            if identity in undocumented:
                rec = undocumented[identity]
                rec["source_evidence_count"] = int(rec.get("source_evidence_count") or 0) + 1
                rec.setdefault("source_devices", []).append(ev_dev)
            else:
                suggested = match_inventory_prefix(ip, (tid, f"space:{sp_id}", ip), sid, prefix_catalog)
                src_obs_id = str(source.get("id") or "")
                src_ts_status = str(source.get("timestamp_status") or _parse_time(source.get("observed_at"))[1])
                undocumented[identity] = {**source, "observation_id": src_obs_id, "timestamp_status": src_ts_status, "calibration_safe": False, "ipam_address_id": "", "subnet_id": (suggested or {}).get("id") or "", "subnet_prefix": (suggested or {}).get("prefix") or "", "subnet_name": (suggested or {}).get("name") or "", "reason": "not_registered_in_current_ipam", "source_evidence_count": 1, "source_devices": [ev_dev]}
            continue
        ipam = candidates[0]
        ipam_status, ipam_mac, obs_mac = _reconciliation_ipam_status(ipam), _normalized_mac(ipam.get("mac_address")), _normalized_mac(source.get("mac"))
        mac_mis, status_mis = bool(ipam_mac and obs_mac and ipam_mac != obs_mac), ipam_status in {"available", "released"}
        if not mac_mis and not status_mis: continue
        ipam_id = str(ipam.get("id") or "")
        if ipam_id in mismatched:
            mm = mismatched[ipam_id]
            mm.update({"mac_mismatch": bool(mm.get("mac_mismatch") or mac_mis), "status_mismatch": bool(mm.get("status_mismatch") or status_mis), "source_evidence_count": int(mm.get("source_evidence_count") or 0) + 1})
            mm.setdefault("source_devices", []).append(ev_dev)
        else:
            src_obs_id = str(source.get("id") or "")
            src_ts_status = str(source.get("timestamp_status") or _parse_time(source.get("observed_at"))[1])
            mismatched[ipam_id] = {**source, "id": ipam_id, "observation_id": src_obs_id, "timestamp_status": src_ts_status, "calibration_safe": False, "ipam_address_id": ipam_id, "ipam_mac": str(ipam.get("mac_address") or ""), "observed_mac": str(source.get("mac") or ""), "mac_mismatch": mac_mis, "status_mismatch": status_mis, "ipam_status": ipam_status, "subnet_id": str(ipam.get("subnet_id") or ""), "subnet_prefix": str(ipam.get("prefix") or ""), "reason": "mac_mismatch" if mac_mis else "status_mismatch", "source_evidence_count": 1, "source_devices": [ev_dev]}
    for rec in (*undocumented.values(), *mismatched.values()):
        srcs = list(rec.get("source_devices") or [])
        rec["source_ambiguity"] = len(srcs) >= 2 and (len({(str(i.get("id") or ""), normalize_interface_name(str(i.get("interface_name") or "")).strip().lower(), str(i.get("local_context_key") or "")) for i in srcs}) > 1 or len({str(i.get("mac") or "") for i in srcs if i.get("mac")}) > 1 or len({str(i.get("vlan") or "") for i in srcs if i.get("vlan")}) > 1)
    for rec in mismatched.values():
        rec["calibration_safe"] = bool(
            rec.get("mac_mismatch")
            and not rec.get("source_ambiguity")
            and str(rec.get("ipam_status") or "") not in {"available", "released"}
            and str(rec.get("scope_status") or "") == "resolved"
            and str(rec.get("evidence_status") or "") == "recent"
            and str(rec.get("timestamp_status") or "") == "valid"
            and bool(rec.get("coverage_complete"))
            and bool(rec.get("ipam_mac"))
            and bool(rec.get("observed_mac"))
            and str(rec.get("source_kind") or "") in {"current_arp", "current_ndp"}
        )
    stale, unavailable, unavailable_address_count, addresses_without_expected_source, expected_source_ids, proven_source_ids = [], [], 0, 0, set(), set()
    def add_unavail_addr(base: dict[str, Any], reason: str, stale_reason: str) -> None:
        nonlocal unavailable_address_count
        unavailable.append({**base, "kind": "ipam_address", "reason": reason, "miss_count": 0, "required_misses": 1, "coverage_status": "unavailable", "last_observed_at": "", "stale_reason": stale_reason})
        unavailable_address_count += 1
    for ipam in allocated_records:
        ip, tid, sid, sp_id = str(ipam.get("_address") or ""), str(ipam.get("_tenant_id") or ""), str(ipam.get("_site_id") or ""), str(ipam.get("_address_space_id") or "")
        if (tid, sp_id, ip) in current_observed_by_space_ip: continue
        vid = str(ipam.get("_vrf_id") or "")
        base = {"id": str(ipam.get("id") or ""), "ipam_address_id": str(ipam.get("id") or ""), "ip": ip, "address": ip, "hostname": str(ipam.get("hostname") or ""), "mac_address": str(ipam.get("mac_address") or ""), "subnet_id": str(ipam.get("subnet_id") or ""), "subnet_prefix": str(ipam.get("prefix") or ""), "subnet_name": str(ipam.get("prefix_name") or ""), "site_id": sid, "site_name": str(sites.get(sid, {}).get("site_name") or ""), "vrf_id": vid, "vrf_name": str(vrfs.get(vid, {}).get("vrf_name") or ""), "tenant_id": tid or DEFAULT_TENANT_ID, "address_space_id": sp_id, "status": str(ipam.get("status") or "active")}
        if ipam.get("_scope_conflict") or not tid or not sid or not sp_id:
            add_unavail_addr(base, ipam.get("_scope_conflict_reason") or "ipam_scope_or_address_space_unresolved", "scope_not_comparable")
            continue
        if (tid, ip) in unresolved_by_tenant_ip or (tid, sid, ip) in unresolved_by_tenant_site_ip:
            add_unavail_addr(base, "same_ip_current_evidence_scope_unresolved", "current_evidence_scope_unresolved")
            continue
        if not _reconciliation_address_is_stale_eligible(ipam): continue
        if not (exp_dev_id := str(ipam.get("_expected_source_device_id") or "")):
            add_unavail_addr(base, "expected_source_not_established", "expected_source_not_established")
            addresses_without_expected_source += 1
            continue
        expected_source_ids.add(exp_dev_id)
        cur_src = valid_current_by_device.get(exp_dev_id)
        if cur_src: proven_source_ids.add(exp_dev_id)
        if not source_set_known: add_unavail_addr(base, "no_complete_current_sweep", "current_sweep_incomplete")
        elif not cur_src: add_unavail_addr(base, "expected_source_not_complete_in_current_sweep", "expected_source_not_complete")
        else: stale.append({**base, "last_observed_at": "", "last_checked_at": last_checked_at, "miss_count": 1, "required_misses": 1, "coverage_status": "complete", "current_sweep_run_id": current_run_id, "evidence_status": "current_sweep_miss", "scope_status": "resolved", "stale_reason": "not_observed_in_latest_complete_sweep"})
    for dev_id, st in collection_state["current_by_device"].items():
        if dev_id in valid_current_by_device: continue
        dev = devices.get(dev_id, {})
        tid, sid = str(dev.get("tenant_id") or ""), str(dev.get("site_id") or "")
        if scope_visible(tid, sid):
            unavailable.append({"id": f"source:{dev_id}", "kind": "source_coverage", "source_device_id": dev_id, "source_device_name": str(dev.get("hostname") or dev_id), "tenant_id": tid, "site_id": sid, "scope_status": "resolved" if tid and sid else "scope_pending", "status": str(st.get("status") or "unknown"), "coverage_status": "unavailable", "coverage_reason": "current_device_result_incomplete", "reason": "current_device_result_incomplete", "source_run_id": str((st.get("_metadata") or {}).get("collection_run_id") or ""), "last_attempt_at": str(st.get("last_attempt_at") or ""), "last_success_at": str(st.get("last_success_at") or "")})
    if current_run_id and not source_set_known:
        unavailable.append({"id": f"source:sweep:{current_run_id}", "kind": "source_coverage", "source_device_id": "", "source_device_name": "ARP sweep", "status": "incomplete", "coverage_status": "unavailable", "coverage_reason": "current_sweep_incomplete", "reason": "current_sweep_incomplete", "source_run_id": current_run_id, "last_attempt_at": str(collection_state["sweep"].get("last_started_at") or ""), "last_success_at": str(collection_state["sweep"].get("last_completed_at") or ""), "expected_device_count": int(collection_state["eligible"] or 0), "selected_device_count": int(collection_state["selected"] or 0), "successful_device_count": int(collection_state["successful"] or 0), "failed_device_count": int(collection_state["failed"] or 0)})
    expected_source_count = len(expected_source_ids) + addresses_without_expected_source
    missing_source_count = max(0, expected_source_count - len(proven_source_ids))
    latest_success_times = [p for st in valid_current_by_device.values() if (p := _parse_time(st.get("last_success_at"))[0]) is not None] + current_neighbor_last_success_times
    has_other_inputs = bool(active_endpoint_rows or interface_snapshot_ip_count or current_neighbor_visible_count or current_neighbor_states)
    if not (ipam_records or has_other_inputs):
        cov_status, cov_reason = "no_inputs", "当前没有已登记 IP、活动终端、最新成功接口地址、ARP 当前观察行或采集结果。"
    elif not source_set_known:
        cov_status, cov_reason = ("partial" if has_other_inputs else "unavailable"), "当前全量 ARP sweep 尚未证明设备与覆盖完整；无法判断本次是否未观察到。"
    elif unavailable or unscoped or missing_source_count or current_neighbor_coverage_incomplete:
        cov_status, cov_reason = "partial", "结果仅比较当前数据；存在未映射范围、未完整证明的来源或未成功的最新上下文尝试。"
    else:
        cov_status, cov_reason = "complete", "结果仅依据当前 IPAM、ARP/ND 当前观察行、活动终端、最新成功接口地址和最近一次完整 ARP sweep；不回溯历史观察。"
    result: dict[str, Any] = {
        "undocumented_endpoints": list(undocumented.values()), "stale_ip_addresses": stale, "mismatched_endpoints": list(mismatched.values()),
        "never_observed": [], "unscoped": list(unscoped.values()), "unavailable": unavailable,
        "summary": {
            "ipam_address_record_count": len(ipam_records), "allocated_ipam_address_count": len(allocated_records),
            "active_endpoint_count": active_endpoint_count, "current_endpoint_count": active_endpoint_count,
            "interface_snapshot_ip_count": interface_snapshot_ip_count, "total_undocumented": len(undocumented),
            "total_stale": len(stale), "total_mismatched": len(mismatched), "total_never_observed": 0,
            "total_unscoped": len(unscoped), "total_unavailable": len(unavailable),
            "unavailable_address_count": unavailable_address_count, "unavailable_source_count": sum(1 for i in unavailable if i.get("kind") == "source_coverage"),
            "endpoint_cache_fresh": source_set_known, "latest_endpoint_seen": _iso(max(endpoint_times)) if endpoint_times else "",
            "latest_active_endpoint_seen": _iso(max(recent_endpoint_times)) if recent_endpoint_times else "",
            "latest_source_success_at": _iso(max(latest_success_times)) if latest_success_times else "",
            "current_window_minutes": _recent_minutes(), "stale_after_days": 0, "required_misses": 1,
            "stale_basis": "latest_complete_current_sweep", "complete_source_run_count": 1 if source_set_known else 0,
            "coverage_source_set_known": source_set_known, "expected_source_count": expected_source_count,
            "proven_source_count": len(proven_source_ids), "missing_source_count": missing_source_count,
            "coverage_status": cov_status, "coverage_reason": cov_reason,
        },
    }
    if page is None: return result
    tab_map = {"undocumented": "undocumented_endpoints", "stale": "stale_ip_addresses", "mismatched": "mismatched_endpoints", "never_observed": "never_observed", "unscoped": "unscoped", "unavailable": "unavailable"}
    norm_tab, norm_q = tab_map.get(active_tab, "undocumented_endpoints"), q.strip().lower()
    all_items = [i for i in result[norm_tab] if not norm_q or norm_q in " ".join(str(v or "") for v in i.values()).lower()]
    page_items, total, safe_page, safe_page_size, has_more = _paginate(all_items, page, page_size)
    for k in tab_map.values():
        result[k] = page_items if k == norm_tab else []
    result.update({"result_total": total, "page": safe_page, "page_size": safe_page_size, "has_more": has_more})
    return result
