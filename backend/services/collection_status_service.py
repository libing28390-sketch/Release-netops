"""Durable collector-health state for network monitoring and topology."""
from __future__ import annotations
import json
import logging
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from services.site_identity_service import canonical_site_name
from services.collector_sweep_state_service import get_collector_sweep_state
from services.collector_task_queue_service import queue_summary
from services.rack_scope_service import RackScope, device_scope_predicate
logger = logging.getLogger(__name__)
COLLECTOR_STALE_SECONDS = {
    "reachability": 45,
    "snmp_metrics": 180,
    "snmp_interfaces": 180,
    "snmp_inventory": 900,
    "topology_lldp": 900,
    # Read legacy rows while devices are gradually re-collected under the
    # canonical LLDP collector name.
    "topology_lldp_cdp": 900,
    "arp": 1200,
    "mac_table": 7200,
    "interface_status": 1800,
    "interface_ip": 7200,
    "diagnostics": 900,
}
_UPSERT_COLLECTION_STATUS_SQL = """
INSERT INTO device_collection_status (
    device_id, collector, status, transport, source,
    last_attempt_at, last_success_at, duration_ms,
    consecutive_failures, coverage_total, coverage_supported,
    error_code, error_message, metadata_json, next_retry_at,
    failure_class, circuit_state, last_failure_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(device_id, collector) DO UPDATE SET
    status = excluded.status,
    transport = excluded.transport,
    source = excluded.source,
    last_attempt_at = excluded.last_attempt_at,
    last_success_at = CASE
        WHEN excluded.status IN ('success', 'no_neighbors') THEN excluded.last_success_at
        ELSE device_collection_status.last_success_at
    END,
    duration_ms = excluded.duration_ms,
    consecutive_failures = CASE
        WHEN excluded.status IN ('success', 'no_neighbors') THEN 0
        WHEN excluded.status IN ('failed', 'not_configured')
            THEN device_collection_status.consecutive_failures + 1
        ELSE device_collection_status.consecutive_failures
    END,
    coverage_total = excluded.coverage_total,
    coverage_supported = excluded.coverage_supported,
    error_code = excluded.error_code,
    error_message = excluded.error_message,
    metadata_json = excluded.metadata_json,
    next_retry_at = CASE
        WHEN excluded.status IN ('success', 'no_neighbors') THEN NULL
        ELSE excluded.next_retry_at
    END,
    failure_class = CASE
        WHEN excluded.status IN ('success', 'no_neighbors') THEN ''
        ELSE excluded.failure_class
    END,
    circuit_state = CASE
        WHEN excluded.status IN ('success', 'no_neighbors') THEN 'closed'
        ELSE excluded.circuit_state
    END,
    last_failure_at = CASE
        WHEN excluded.status IN ('success', 'no_neighbors') THEN device_collection_status.last_failure_at
        ELSE excluded.last_failure_at
    END,
    updated_at = excluded.updated_at
"""

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _safe_json(value: Any) -> str:
    try:
        return json.dumps(value or {}, ensure_ascii=False)
    except (TypeError, ValueError):
        return "{}"

def _redact_metadata(value: Any) -> Any:
    """Drop secret-shaped keys before collector metadata is persisted."""
    secret_markers = ('password', 'community', 'secret', 'token', 'private_key')
    if isinstance(value, dict):
        return { str(key): _redact_metadata(item)  for key, item in value.items()  if not any(marker in str(key).lower() for marker in secret_markers)}
    if isinstance(value, list):
        return [_redact_metadata(item) for item in value]
    return value

def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        return {key: row[key] for key in row.keys()}
    return dict(row)

def record_collection_result(
    device_id: str,
    collector: str,
    *,
    status: str,
    transport: str = "",
    source: str = "",
    duration_ms: float | None = None,
    coverage_total: int = 0,
    coverage_supported: int = 0,
    error_code: str = "",
    error_message: str = "",
    metadata: dict[str, Any] | None = None,
    next_retry_at: str | None = None,
    failure_class: str = "",
    circuit_state: str = "closed",
) -> None:
    """Upsert one collector result without ever storing credential material."""
    now = _utc_now_iso()
    successful_statuses = {"success", "no_neighbors"}
    success_at = now if status in successful_statuses else None
    conn = get_db_connection()
    try:
        conn.execute(
            _UPSERT_COLLECTION_STATUS_SQL,
            (
                device_id,
                collector,
                status,
                transport,
                source,
                now,
                success_at,
                duration_ms,
                0 if status in successful_statuses else 1,
                max(0, int(coverage_total or 0)),
                max(0, int(coverage_supported or 0)),
                error_code[:80],
                error_message[:500],
                _safe_json(_redact_metadata(metadata)),
                next_retry_at,
                failure_class[:40],
                circuit_state[:20] or "closed",
                now if status not in successful_statuses else None,
                now,
            ),
        )
        conn.commit()
    except Exception as exc:  # collector status must never break collection itself
        logger.warning("Failed to record %s collection status for %s: %s", collector, device_id, exc)
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        conn.close()

def record_collection_results(items: list[dict[str, Any]]) -> None:
    """Persist many collector results in one transaction.

    Large sweeps can produce thousands of device status updates.  Keeping
    the same upsert semantics as ``record_collection_result`` but committing
    once prevents one connection/transaction per device from becoming the
    database bottleneck.
    """
    if not items:
        return
    now = _utc_now_iso()
    successful_statuses = {"success", "no_neighbors"}
    values = []
    for item in items:
        status = str(item.get("status") or "unknown")
        success_at = now if status in successful_statuses else None
        values.append((
            str(item.get("device_id") or ""),
            str(item.get("collector") or ""),
            status,
            str(item.get("transport") or ""),
            str(item.get("source") or ""),
            now,
            success_at,
            item.get("duration_ms"),
            0 if status in successful_statuses else 1,
            max(0, int(item.get("coverage_total") or 0)),
            max(0, int(item.get("coverage_supported") or 0)),
            str(item.get("error_code") or "")[:80],
            str(item.get("error_message") or "")[:500],
            _safe_json(_redact_metadata(item.get("metadata"))),
            item.get("next_retry_at"),
            str(item.get("failure_class") or "")[:40],
            str(item.get("circuit_state") or "closed")[:20],
            now if status not in successful_statuses else None,
            now,
        ))
    conn = get_db_connection()
    try:
        conn.executemany(_UPSERT_COLLECTION_STATUS_SQL, values)
        conn.commit()
    except Exception as exc:  # collector status must never break collection itself
        logger.warning("Failed to record %s collection statuses: %s", len(items), exc)
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        conn.close()

def _effective_status(item, now: datetime):
    raw_status = str(item.get("status") or "unknown")
    effective_status = raw_status
    threshold = COLLECTOR_STALE_SECONDS.get(str(item.get("collector") or ""))
    last_success = item.get("last_success_at")
    age_seconds: int | None = None
    if last_success:
        try:
            parsed = datetime.fromisoformat(str(last_success).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            age_seconds = max(0, int((now - parsed).total_seconds()))
        except (TypeError, ValueError):
            age_seconds = None
    if raw_status == "success" and threshold and (age_seconds is None or age_seconds > threshold):
        effective_status = "stale"
    return effective_status, age_seconds, threshold


def _decorate_status(item: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    item["effective_status"], item["age_seconds"], item["stale_after_seconds"] = _effective_status(
        item, now or datetime.now(timezone.utc)
    )
    item['site_name'] = canonical_site_name(item)
    try:
        item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
    except (TypeError, ValueError):
        item["metadata"] = {}
    return item

def _collection_filter(
    *,
    device_id: str | None = None,
    site_id: str | None = None,
    collector: str | None = None,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
) -> tuple[str, tuple[Any, ...]]:
    clauses: list[str] = []
    params: list[Any] = []
    if device_id:
        clauses.append("c.device_id = ?")
        params.append(device_id)
    if site_id:
        clauses.append("d.site_id = ?")
        params.append(site_id)
    if collector:
        clauses.append("c.collector = ?")
        params.append(collector)
    if tenant_id:
        clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
        params.append(str(tenant_id))
    scope_predicate, scope_params = device_scope_predicate(
        RackScope(
            tenant_id=tenant_id,
            site_ids=tuple(site_ids) if site_ids is not None else None,
            device_group_ids=tuple(device_group_ids) if device_group_ids is not None else None,
        ),
        device_alias="d",
    )
    if scope_predicate:
        clauses.append(scope_predicate)
        params.extend(scope_params)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, tuple(params)


def list_collection_status(
    *,
    device_id: str | None = None,
    site_id: str | None = None,
    collector: str | None = None,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
    anomaly_limit: int | None = None,
) -> list[dict[str, Any]]:
    where_sql, params = _collection_filter(
        device_id=device_id, site_id=site_id, collector=collector, tenant_id=tenant_id,
        site_ids=site_ids, device_group_ids=device_group_ids,
    )
    fields = "c.*" if anomaly_limit is None else "c.device_id, c.collector, c.status, c.last_success_at"
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT {fields}, d.hostname, d.ip_address, d.site_id,
                   COALESCE(s.site_name, d.site, '') AS site_name
            FROM device_collection_status c
            JOIN devices d ON d.id = c.device_id
            LEFT JOIN sites s ON s.id = d.site_id
            {where_sql}
            ORDER BY COALESCE(s.site_name, d.site, ''), d.hostname, c.collector
            """,
            tuple(params),
        )
        now = datetime.now(timezone.utc)
        if anomaly_limit is None:
            return [_decorate_status(_row_to_dict(row), now) for row in rows]
        anomalies = []
        for row in rows:
            status, _, _ = _effective_status(row, now)
            if status.lower() not in {"healthy", "success", "ok"}:
                anomalies.append({"device_id": row["device_id"], "hostname": row["hostname"],
                                  "collector": row["collector"], "status": row["status"], "effective_status": status})
                if len(anomalies) >= anomaly_limit:
                    break
        return anomalies
    finally:
        conn.close()

def overview_collection_rows(conn, scope: RackScope):
    """Read both health and collector inputs from one scoped statement."""
    where, params = _collection_filter(tenant_id=scope.tenant_id, site_ids=scope.site_ids,
                                       device_group_ids=scope.device_group_ids)
    return conn.execute(
        f"SELECT c.device_id, c.collector, c.status, c.last_success_at, c.coverage_total, "
        f"c.coverage_supported, c.error_code, c.error_message FROM device_collection_status c "
        f"JOIN devices d ON d.id = c.device_id {where}", params,
    )


def _summary_rows(site_id, tenant_id, site_ids, device_group_ids):
    where, params = _collection_filter(site_id=site_id, tenant_id=tenant_id, site_ids=site_ids,
                                       device_group_ids=device_group_ids)
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"SELECT c.collector, c.status, c.last_success_at, COUNT(*) AS n FROM device_collection_status c "
            f"JOIN devices d ON d.id = c.device_id {where} "
            "GROUP BY c.collector, c.status, c.last_success_at", params,
        )
        now = datetime.now(timezone.utc)
        for row in rows:
            yield row["collector"], _effective_status(row, now)[0], row["n"]
    finally:
        conn.close()


def collection_status_summary(
    site_id: str | None = None,
    tenant_id: str | None = None,
    *,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
    items: list[dict[str, Any]] | None = None,
    status_counts: dict[tuple[str, str], int] | None = None,
) -> dict[str, Any]:
    if status_counts is not None:
        rows = ((collector, status, count) for (collector, status), count in status_counts.items())
    elif items is not None:
        rows = ((item.get("collector"), item.get("effective_status"), 1) for item in items)
    else:
        rows = _summary_rows(site_id, tenant_id, site_ids, device_group_ids)
    by_status: dict[str, int] = {}
    by_collector: dict[str, dict[str, int]] = {}
    for collector, status, count in rows:
        status = str(status or "unknown")
        collector = str(collector or "unknown")
        by_status[status] = by_status.get(status, 0) + count
        collector_counts = by_collector.setdefault(collector, {})
        collector_counts[status] = collector_counts.get(status, 0) + count
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "by_collector": by_collector,
        "sweeps": ({"arp": get_collector_sweep_state("arp")} if tenant_id is None and site_ids is None and device_group_ids is None else {}),
        "queues": ({"arp": queue_summary("arp")} if tenant_id is None and site_ids is None and device_group_ids is None else {}),
    }
