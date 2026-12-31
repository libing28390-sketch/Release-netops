"""Monitoring V1 control-plane APIs.

These endpoints expose only metadata and secret-free target labels. SNMP
credentials are resolved into an opaque alias during compilation and are never
returned by this module.
"""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib, json, logging, os, re, shutil, threading, time, uuid
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse
from urllib.request import ProxyHandler, Request as UrlRequest, build_opener
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, ValidationError
from core.crypto import decrypt_credential
from core.metrics import metrics_registry
from core.rbac import require_role
from database import get_db_connection
from services.audit_service import log_audit_event
from services.collector_artifact_service import (
    ArtifactStoreError, CollectorArtifactStore, DEFAULT_ARTIFACT_RETENTION_COUNT,
    PRIMARY_LOCAL_COLLECTOR_ID, collector_artifact_is_current, collector_artifact_root, store_root_for_artifact,
)
from services.metric_provider import ShadowMetricProvider, provider_from_environment
from services.monitoring_compiler import (
    CompileError, build_assignments, build_assignments_isolated, compile_artifact, duration_seconds,
    exporter_request_policy, opaque_auth_alias, plan_entry_match_reason, plan_entry_matches_device,
    plan_target_matches_device, render_exporter_modules, validate_artifact, validate_assignments,
    validate_exporter_request_timeout, validate_exporter_retries, validate_oid_config,
    variant_match_reason, variant_matches_device,
)
from services.monitoring_export_service import (
    fetch_devices_report_data, fetch_interfaces_report_data, fetch_outbound_report_data,
    generate_devices_report, generate_interfaces_report, generate_outbound_report,
)
from services.monitoring_health_service import classify_collection_health, summarize_collection_health
from services.rack_scope_service import RackScope, allowed_resource_scope, device_scope_predicate
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_MS, SNMP_COLLECTION_TIMEOUT_SECONDS
from services.vault_service import resolve_collector_credentials
router = APIRouter(prefix="/monitoring", tags=["monitoring-v1"])
logger = logging.getLogger(__name__)
CANONICAL_PLAN_ID = "plan-generic-ifmib"
CANONICAL_PLAN_NAME = "SNMP 基线采集计划"
CANONICAL_PLAN_NAME_ALIASES = {CANONICAL_PLAN_NAME, "Generic IF-MIB baseline"}
DEFAULT_SCRAPE_INTERVAL_SECONDS = 60
SCRAPE_STALE_INTERVAL_MULTIPLIER = 3
DEFAULT_VMAGENT_URL = "http://vmagent:8429"
DEFAULT_SNMP_EXPORTER_URL = "http://snmp-exporter:9116"
ALLOWED_COLLECTOR_TYPES = frozenset({"LOCAL", "REMOTE", "EDGE"})
_RETIRED_COLLECTION_ERROR_CODES = frozenset({  "librenms_interface_rule_unsupported",  "hardware_sampling_scheduled",  "snmp_collection_disabled", })
_SCRAPE_INTERVAL_PART_RE = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")
_SCRAPE_UNIT_FACTORS = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1, "m": 60, "h": 3600}
_SITE_NAME_SQL = (
    "COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), "
    "CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '')"
)
_SITE_JOIN_SQL = "LEFT JOIN sites s ON (s.id = d.site_id OR s.id = d.site OR s.site_code = d.site OR s.site_name = d.site)"
_REPORT_FETCHERS = { "interfaces": fetch_interfaces_report_data,  "devices": fetch_devices_report_data,  "outbound": fetch_outbound_report_data,}

@dataclass
class CompileInputs:
    """Named inputs loaded for collector assignment & artifact compilation."""
    snmp_devices: list[dict[str, Any]]
    plans: list[dict[str, Any]]
    modules: list[dict[str, Any]]
    variants: list[dict[str, Any]]
    collectors: list[dict[str, Any]]
    credentials: list[dict[str, Any]]
    credential_aliases: dict[str, str]
    servers: list[dict[str, Any]]
    interface_profiles: list[dict[str, Any]]
    def as_tuple(self) -> tuple[Any, ...]:
        return (self.snmp_devices, self.plans, self.modules, self.variants, self.collectors, self.credentials, self.credential_aliases, self.servers, self.interface_profiles)
    def __getitem__(self, index: int | slice) -> Any: return self.as_tuple()[index]
    def __iter__(self): return iter(self.as_tuple())
    def __len__(self) -> int: return 9
def _coerce_compile_inputs(value: CompileInputs | tuple[Any, ...]) -> CompileInputs:
    return value if isinstance(value, CompileInputs) else CompileInputs(*value)

@contextmanager
def _db():
    conn = get_db_connection()
    try: yield conn
    finally: conn.close()
def _safe_rollback(conn) -> None:
    try: conn.rollback()
    except Exception: pass
def _vmagent_base_url() -> str: return str(os.environ.get("MONITORING_VMAGENT_URL") or "").strip().rstrip("/") or DEFAULT_VMAGENT_URL
def _snmp_exporter_base_url() -> str: return str(os.environ.get("MONITORING_SNMP_EXPORTER_URL") or "").strip().rstrip("/") or DEFAULT_SNMP_EXPORTER_URL
def _artifact_base_root() -> str: return os.environ.get("MONITORING_ARTIFACT_ROOT") or os.path.join(os.getcwd(), "artifacts", "monitoring")
def _artifact_retention_count() -> int:
    raw = str(os.environ.get("MONITORING_ARTIFACT_RETENTION_COUNT") or "").strip()
    try: return max(1, int(raw)) if raw else DEFAULT_ARTIFACT_RETENTION_COUNT
    except ValueError: return DEFAULT_ARTIFACT_RETENTION_COUNT
def _is_global_collector(collector: Mapping[str, Any]) -> bool:
    return str(collector.get("id") or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID or not str(collector.get("site_id") or "").strip()
def _is_primary_local_collector(collector: Mapping[str, Any]) -> bool:
    return str(collector.get("id") or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID and str(collector.get("collector_type") or "LOCAL").strip().upper() == "LOCAL"
def _scope_is_unrestricted(scope: RackScope) -> bool:
    return scope.site_ids is None and scope.device_group_ids is None and not scope.tenant_id

_COLLECTOR_LOCKS_GUARD = threading.Lock()
_COLLECTOR_LOCKS: dict[str, threading.Lock] = {}
def _collector_mutation_lock(collector_id: str) -> threading.Lock:
    key = str(collector_id or "").strip()
    with _COLLECTOR_LOCKS_GUARD:
        lock = _COLLECTOR_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _COLLECTOR_LOCKS[key] = lock
        return lock
def _collector_in_scope(collector: Mapping[str, Any], scope: RackScope) -> bool:
    if _scope_is_unrestricted(scope):
        return True
    if _is_global_collector(collector):
        return False
    collector_site_id = str(collector.get("site_id") or "").strip()
    return bool(collector_site_id and collector_site_id in set(scope.site_ids or ()))
def _assert_collector_view_scope(conn, collector: Mapping[str, Any], user: Any, *, action: str = "view") -> RackScope:
    """Block site/group-restricted callers from reading global or out-of-scope collectors."""
    scope = _asset_scope(conn, user, action)
    if _collector_in_scope(collector, scope):
        return scope
    if _is_global_collector(collector):
        raise HTTPException(status_code=403, detail="GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE")
    raise HTTPException(status_code=403, detail="COLLECTOR_SCOPE_FORBIDDEN")
def _assert_collector_mutation_scope(conn, collector: Mapping[str, Any], user: Any) -> RackScope:
    """Block site/group-restricted callers from mutating global or out-of-scope collectors."""
    return _assert_collector_view_scope(conn, collector, user, action="update")
def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
def _audit(user: Any, event_type: str, summary: str, *, target_type: str, target_id: str, details: dict[str, Any] | None = None) -> None:
    """Persist a redacted control-plane audit event without leaking secrets."""
    try:
        is_dict = isinstance(user, dict)
        log_audit_event(
            event_type=event_type, category="monitoring", severity="info", status="success", summary=summary,
            actor_id=(user or {}).get("id") if is_dict else None,
            actor_username=(user or {}).get("username", "system") if is_dict else "system",
            actor_role=(user or {}).get("role", "system") if is_dict else "system",
            target_type=target_type, target_id=target_id, details=details or {},
        )
    except Exception:
        logger.warning("Monitoring audit event could not be persisted", exc_info=True)
def _dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    return {key: row[key] for key in row.keys()} if hasattr(row, "keys") else dict(row)
def _parse_json(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
def _scope_list(value: Any, *, field: str, max_items: int = 128) -> list[str]:
    """Normalize a user supplied compatibility scope to a bounded string list."""
    if value in (None, ""): return []
    raw = value
    if isinstance(value, str):
        parsed = _parse_json(value, None)
        raw = parsed if isinstance(parsed, list) else value.replace("，", ",").replace(";", ",").split(",")
    if not isinstance(raw, (list, tuple, set)):
        raise HTTPException(status_code=422, detail=f"{field} must be a list or comma-separated string")
    result: list[str] = []
    for item in raw:
        if (text := " ".join(str(item or "").strip().split())) and text not in result:
            result.append(text[:160])
    if len(result) > max_items: raise HTTPException(status_code=422, detail=f"{field} has too many entries")
    return result
def _asset_scope(conn, user: Any, action: str = "view") -> RackScope:
    return allowed_resource_scope(conn, user, "asset", action) if isinstance(user, dict) else RackScope()
def _device_scope_filter(scope: RackScope, alias: str = "d") -> tuple[str, tuple[Any, ...]]:
    predicate, params = device_scope_predicate(scope, device_alias=alias)
    clauses, values = ([predicate] if predicate else []), list(params)
    if scope.tenant_id: clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?"); values.append(scope.tenant_id)
    return " AND ".join(clauses), tuple(values)
def _report_scope_filters(user: Any) -> dict[str, Any]:
    with _db() as conn: scope = _asset_scope(conn, user, "view")
    return {"tenant_id": scope.tenant_id, "site_ids": scope.site_ids, "device_group_ids": scope.device_group_ids}
def _validated_report_scope_filters(user: Any) -> dict[str, Any]:
    scope, required = _report_scope_filters(user), ("tenant_id", "site_ids", "device_group_ids")
    if not isinstance(scope, dict) or not set(required).issubset(scope):
        raise HTTPException(status_code=403, detail="Report authorization scope is unavailable")
    return {k: scope[k] for k in required}
def _report_scope_is_restricted(scope: Mapping[str, Any]) -> bool:
    return any(scope.get(k) is not None for k in ("tenant_id", "site_ids", "device_group_ids"))
def _report_scope_is_empty(scope: Mapping[str, Any]) -> bool:
    bounded = [scope.get(k) for k in ("site_ids", "device_group_ids") if scope.get(k) is not None]
    return bool(bounded) and not any(tuple(v or ()) for v in bounded)
def _assert_asset_visible(asset_id: str, user: Any) -> dict[str, Any]:
    with _db() as conn:
        scope_sql, scope_params = _device_scope_filter(_asset_scope(conn, user, "view"), "d")
        return _require_one(conn, f"SELECT d.id, COALESCE(NULLIF(d.asset_id, ''), d.id) AS resolved_asset_id FROM devices d WHERE (d.id = ? OR NULLIF(d.asset_id, '') = ?){f' AND {scope_sql}' if scope_sql else ''}", (asset_id, asset_id, *scope_params), "Device not found")
def _validate_remote_write_endpoint(value: str) -> str:
    endpoint = str(value or "").strip()
    if not endpoint:
        return ""
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise HTTPException(status_code=422, detail="remote_write_endpoint must be an http(s) URL without embedded credentials")
    return endpoint
def _collector_is_enabled(value: Any) -> bool:
    return value is True or str(value or "").strip().lower() in {"1", "true", "yes", "on"}
def _normalize_collector_enabled(value: Any) -> int:
    """Store collector enablement as the integer used by the PostgreSQL schema."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in {0, 1}:
        return value
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in {"1", "true", "yes", "on"}:
            return 1
        if norm in {"0", "false", "no", "off"}:
            return 0
    raise HTTPException(status_code=422, detail="enabled must be a boolean value")
def _safe_collector_view(row: Any, local_runtime: dict[str, Any] | None = None, collection_probe: dict[str, Any] | None = None) -> dict[str, Any]:
    item, endpoint = _dict(row), str(_dict(row).get("remote_write_endpoint") or "")
    try:
        parsed = urlparse(endpoint)
        if parsed.username or parsed.password: item["remote_write_endpoint"] = "[REDACTED]"
        elif parsed.query: item["remote_write_endpoint"] = urlunparse(parsed._replace(query=urlencode([(k, "[REDACTED]") for k, _ in parse_qsl(parsed.query, keep_blank_values=True)])))
    except ValueError: item["remote_write_endpoint"] = "[REDACTED]"
    if not _collector_is_enabled(item.get("enabled")):
        item.update({"status": "DISABLED", "runtime_status": "DISABLED", "runtime_probe": "NOT_RUN"})
    elif _is_primary_local_collector(item):
        runtime = local_runtime or _probe_local_collector_runtime()
        item.update(runtime); item["status"] = runtime["runtime_status"]
    else:
        probe_name = "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED" if str(item.get("collector_type") or "LOCAL").strip().upper() == "LOCAL" else "HEARTBEAT_NOT_CONFIGURED"
        item.update({"status": "UNKNOWN", "runtime_status": "UNKNOWN", "runtime_probe": probe_name, "runtime_checked_at": None})
    if collection_probe is not None: item["collection_probe"] = collection_probe
    return item
def _scrape_interval_seconds(value: Any) -> int:
    """Parse simple or Go-style compound durations returned by vmagent."""
    try:
        return duration_seconds(value, field="scrapeInterval")
    except (CompileError, TypeError, ValueError):
        pass
    text = str(value or "").strip().lower()
    parts = list(_SCRAPE_INTERVAL_PART_RE.finditer(text))
    if not parts or "".join(p.group(0) for p in parts) != text:
        return DEFAULT_SCRAPE_INTERVAL_SECONDS
    total = sum(float(p.group(1)) * _SCRAPE_UNIT_FACTORS[p.group(2)] for p in parts)
    return max(1, int(total)) if total > 0 else DEFAULT_SCRAPE_INTERVAL_SECONDS
def _target_scrape_interval_seconds(target: Mapping[str, Any]) -> int:
    """Resolve the effective interval from vmagent target metadata or file-SD labels."""
    discovered = target.get("discoveredLabels")
    interval = (
        discovered.get("nexora_scrape_interval") or target.get("scrapeInterval") or discovered.get("__scrape_interval__")
        if isinstance(discovered, Mapping) else target.get("scrapeInterval")
    )
    return _scrape_interval_seconds(interval)
def _probe_http_component(opener, url: str, name: str) -> str:
    try:
        with opener.open(UrlRequest(url, method="GET"), timeout=2.0) as response:
            return "ONLINE" if 200 <= int(response.status) < 300 else "OFFLINE"
    except Exception as exc:
        logger.warning("Local collector health probe failed for %s (%s)", name, type(exc).__name__)
        return "OFFLINE"
def _probe_local_collector_runtime(*, include_collection_probe_data: bool = False) -> dict[str, Any]:
    """Check local service health; optionally fetch vmagent targets once for the list view."""
    vmagent_url, snmp_exporter_url = _vmagent_base_url(), _snmp_exporter_base_url()
    opener = build_opener(ProxyHandler({}))
    vm_status = _probe_http_component(opener, f"{vmagent_url}/health", "vmagent")
    target_probe: dict[str, Any] = {"api_ok": False, "api_error_code": "VMAGENT_API_UNAVAILABLE", "target_count": 0, "healthy_count": 0, "failed_count": 0, "waiting_count": 0, "stale_count": 0, "last_scrape_at": None, "vmagent_online": vm_status == "ONLINE", "snmp_exporter_online": False}
    if include_collection_probe_data:
        try:
            with opener.open(UrlRequest(f"{vmagent_url}/api/v1/targets", method="GET"), timeout=2.0) as response:
                if not 200 <= int(response.status) < 300:
                    raise RuntimeError("vmagent targets API unavailable")
                payload = json.loads(response.read().decode("utf-8"))
            data = payload.get("data") if isinstance(payload, dict) and payload.get("status") == "success" else None
            active_targets = data.get("activeTargets") if isinstance(data, dict) else None
            if not isinstance(active_targets, list):
                raise ValueError("invalid vmagent targets response")
            asset_targets = [t for t in active_targets if isinstance(t, dict) and isinstance(t.get("labels"), dict) and str(t["labels"].get("asset_id") or "").strip()]
            parsed_scrapes, checked_at = [], datetime.now(timezone.utc)
            for target in asset_targets:
                scrape_time = None
                if isinstance(last_scrape := target.get("lastScrape"), str) and last_scrape.strip():
                    try:
                        parsed = datetime.fromisoformat(last_scrape.strip().replace("Z", "+00:00"))
                        scrape_time = (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
                        parsed_scrapes.append(scrape_time)
                    except ValueError:
                        pass
                health = str(target.get("health") or "").strip().lower()
                if health == "down":
                    target_probe["failed_count"] += 1
                elif health == "up" and scrape_time is not None:
                    if (checked_at - scrape_time).total_seconds() > _target_scrape_interval_seconds(target) * SCRAPE_STALE_INTERVAL_MULTIPLIER:
                        target_probe["failed_count"] += 1; target_probe["stale_count"] += 1
                    else:
                        target_probe["healthy_count"] += 1
                else:
                    target_probe["waiting_count"] += 1
            target_probe.update({"api_ok": True, "api_error_code": None, "target_count": len(asset_targets), "last_scrape_at": max(parsed_scrapes).isoformat().replace("+00:00", "Z") if parsed_scrapes else None})
        except Exception as exc:
            logger.warning("Local vmagent targets probe failed (%s)", type(exc).__name__)
            if isinstance(exc, (ValueError, json.JSONDecodeError, UnicodeDecodeError)):
                target_probe["api_error_code"] = "VMAGENT_API_INVALID_RESPONSE"
    snmp_status = _probe_http_component(opener, f"{snmp_exporter_url}/metrics", "snmp_exporter")
    component_status = {"vmagent": vm_status, "snmp_exporter": snmp_status}
    target_probe["snmp_exporter_online"] = snmp_status == "ONLINE"
    result: dict[str, Any] = {"runtime_status": "ONLINE" if vm_status == "ONLINE" and snmp_status == "ONLINE" else "OFFLINE", "runtime_probe": "LOCAL_COMPONENT_HEALTH", "runtime_checked_at": _now(), "runtime_components": component_status}
    if include_collection_probe_data:
        result["_collection_probe_data"] = target_probe
    return result
def _latest_applied_collector_configs(conn) -> dict[str, dict[str, Any]]:
    """Read expected target counts only from the latest applied config manifests."""
    rows = conn.execute("SELECT c.collector_id, c.config_version, c.manifest_json FROM monitoring_config_versions c JOIN (SELECT collector_id, MAX(config_version) AS config_version FROM monitoring_config_versions WHERE status = 'APPLIED' GROUP BY collector_id) latest ON latest.collector_id = c.collector_id AND latest.config_version = c.config_version WHERE c.status = 'APPLIED'").fetchall()
    applied: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = _dict(row)
        manifest, expected = _parse_json(item.get("manifest_json"), {}), None
        if isinstance(manifest, Mapping):
            try:
                ac, sc = int(manifest.get("assignment_count")), int(manifest.get("server_target_count"))
                if ac >= 0 and sc >= 0: expected = ac + sc
            except (TypeError, ValueError):
                pass
        applied[str(item.get("collector_id") or "")] = {"expected_target_count": expected}
    return applied
def _load_hardware_poller_summary(conn) -> dict[str, Any]:
    """Summarize Python SNMP hardware poller sweeps and task queue health."""
    summary: dict[str, Any] = {"state": "IDLE", "sweeps": [], "queue": {"pending": 0, "running": 0, "failed": 0, "completed": 0}, "last_completed_at": None, "last_successful": 0, "last_failed": 0}
    try:
        completed_ts: list[str] = []
        for row in conn.execute("SELECT collector, last_started_at, last_completed_at, last_eligible, last_selected, last_successful, last_failed, last_collected FROM collector_sweep_state WHERE LOWER(collector) LIKE 'snmp%' OR LOWER(collector) LIKE '%hardware%' ORDER BY collector").fetchall():
            it = _dict(row)
            ok_cnt, fail_cnt = int(it.get("last_successful") or 0), int(it.get("last_failed") or 0)
            summary["last_successful"] += ok_cnt; summary["last_failed"] += fail_cnt
            if completed := _valid_scrape_timestamp(it.get("last_completed_at")): completed_ts.append(completed)
            summary["sweeps"].append({"collector": str(it.get("collector") or ""), "last_started_at": _valid_scrape_timestamp(it.get("last_started_at")), "last_completed_at": completed, "last_eligible": int(it.get("last_eligible") or 0), "last_successful": ok_cnt, "last_failed": fail_cnt, "last_collected": int(it.get("last_collected") or 0)})
        if completed_ts: summary["last_completed_at"] = max(completed_ts)
    except Exception:
        _safe_rollback(conn)
    try:
        for row in conn.execute("SELECT LOWER(COALESCE(status, '')) AS status, COUNT(*) AS count FROM collector_task_queue WHERE LOWER(collector) LIKE 'snmp%' OR LOWER(collector) LIKE '%hardware%' GROUP BY LOWER(COALESCE(status, ''))").fetchall():
            it = _dict(row)
            if (key := str(it.get("status") or "")) in summary["queue"]: summary["queue"][key] = int(it.get("count") or 0)
    except Exception:
        _safe_rollback(conn)
    if summary["last_failed"] > 0 or summary["queue"]["failed"] > 0: summary["state"] = "DEGRADED"
    elif summary["last_successful"] > 0 or summary["last_completed_at"] or summary["queue"]["running"] > 0: summary["state"] = "HEALTHY"
    return summary
def _collection_probe_for_collector(collector: Mapping[str, Any], target_probe: Mapping[str, Any] | None, applied_config: Mapping[str, Any] | None, *, hardware_poller: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build a secret-free collection state from persisted config and active targets."""
    probe: dict[str, Any] = {"state": "UNKNOWN", "checked_at": _now(), "target_count": 0, "healthy_count": 0, "failed_count": 0, "waiting_count": 0, "last_scrape_at": None, "error_code": None}
    if hardware_poller is not None and _is_primary_local_collector(collector):
        probe["hardware_poller"] = dict(hardware_poller)
    if not _collector_is_enabled(collector.get("enabled")):
        probe["state"] = "DISABLED"; return probe
    if not _is_primary_local_collector(collector):
        probe["error_code"] = "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED" if str(collector.get("collector_type") or "LOCAL").strip().upper() == "LOCAL" else ("HEARTBEAT_NOT_RECEIVED" if not str(collector.get("last_heartbeat_at") or "").strip() else "REMOTE_STATUS_UNAVAILABLE")
        return probe
    has_history = collector.get("last_config_version") not in (None, "", 0, "0") or bool(str(collector.get("last_config_status") or "").strip()) or bool(collector.get("last_config_applied_at"))
    if not isinstance(applied_config, Mapping):
        probe["state"] = "CONFIG_PENDING" if has_history else "NOT_INITIALIZED"; return probe
    if not isinstance(target_probe, Mapping):
        probe["error_code"] = "VMAGENT_API_UNAVAILABLE"; return probe
    if not target_probe.get("vmagent_online") or not target_probe.get("snmp_exporter_online"):
        probe.update({"state": "SERVICE_OFFLINE", "error_code": "VMAGENT_UNAVAILABLE" if not target_probe.get("vmagent_online") else "SNMP_EXPORTER_UNAVAILABLE"}); return probe
    if not target_probe.get("api_ok"):
        probe["error_code"] = str(target_probe.get("api_error_code") or "VMAGENT_API_UNAVAILABLE"); return probe
    for field in ("target_count", "healthy_count", "failed_count", "waiting_count"):
        try: probe[field] = max(0, int(target_probe.get(field) or 0))
        except (TypeError, ValueError): probe[field] = 0
    probe["last_scrape_at"] = target_probe.get("last_scrape_at")
    if probe["target_count"] == 0:
        expected = applied_config.get("expected_target_count")
        if expected is None: probe["error_code"] = "APPLIED_CONFIG_TARGET_COUNT_UNAVAILABLE"
        elif expected > 0: probe.update({"state": "WAITING_FOR_TARGETS", "error_code": "TARGETS_NOT_LOADED"})
        else: probe["state"] = "NO_TARGETS"
        return probe
    healthy, failed, waiting, stale = probe["healthy_count"], probe["failed_count"], probe["waiting_count"], max(0, int(target_probe.get("stale_count") or 0))
    if healthy == probe["target_count"]:
        probe["state"] = "HEALTHY"
    elif failed == probe["target_count"]:
        probe.update({"state": "FAILED", "error_code": "SCRAPE_STALE" if stale else "TARGET_SCRAPE_FAILED"})
    elif healthy == 0 and failed == 0:
        probe.update({"state": "WAITING_FIRST_SCRAPE", "error_code": "FIRST_SCRAPE_PENDING"})
    else:
        probe.update({"state": "DEGRADED", "error_code": "SCRAPE_STALE" if stale else ("TARGET_SCRAPE_FAILED" if failed else ("TARGET_STATUS_PENDING" if waiting else None))})
    return probe
def _safe_variant_view(row: Any) -> dict[str, Any]:
    """Return variant metadata with parsed, secret-free OID configuration."""
    item = _dict(row)
    item["oid_config"] = _parse_json(item.pop("oid_config_json", "{}"), {})
    for key in ("supported_platforms", "supported_models", "supported_version_scope", "verified_models", "verified_versions"):
        parsed = _parse_json(item.get(key), [])
        item[key] = parsed if isinstance(parsed, list) else []
    return item
def _oid_config_hashes(config: Mapping[str, Any]) -> tuple[str, str]:
    canonical = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    mib_sources = json.dumps(config.get("mib_sources") or [], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), hashlib.sha256(mib_sources.encode("utf-8")).hexdigest()
def _is_canonical_plan(value: Mapping[str, Any]) -> bool:
    return str(value.get("id") or "") == CANONICAL_PLAN_ID or str(value.get("name") or "") in CANONICAL_PLAN_NAME_ALIASES
def _post_reload(url: str, service_label: str) -> bool:
    try:
        with build_opener(ProxyHandler({})).open(UrlRequest(url, method="POST"), timeout=3) as response:
            return 200 <= int(response.status) < 300
    except Exception:
        logger.warning("%s configuration reload is pending", service_label, exc_info=True)
        return False
def _reload_snmp_exporter_config() -> bool:
    """Ask the local Compose exporter to reload its published config."""
    return _post_reload(f"{_snmp_exporter_base_url()}/-/reload", "SNMP exporter")
def _reload_vmagent_config() -> bool:
    """Ask the local Compose vmagent to hot-reload its scrape/target config."""
    return _post_reload(f"{_vmagent_base_url()}/-/reload", "vmagent")
def _fetch_vmagent_active_targets() -> tuple[bool, list[dict[str, Any]]]:
    """Fetch active scrape targets from local vmagent without throwing on outage."""
    try:
        with build_opener(ProxyHandler({})).open(UrlRequest(f"{_vmagent_base_url()}/api/v1/targets", method="GET"), timeout=2.0) as response:
            if not 200 <= int(response.status) < 300:
                return False, []
            payload = json.loads(response.read().decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) and payload.get("status") == "success" else None
        active_targets = data.get("activeTargets") if isinstance(data, dict) else None
        if not isinstance(active_targets, list):
            return False, []
        return True, [item for item in active_targets if isinstance(item, dict)]
    except Exception as exc:
        logger.warning("vmagent activeTargets lookup failed (%s)", type(exc).__name__)
        return False, []
def _find_plan_references(conn, key_fields: tuple[str, str], target_key: str) -> list[str]:
    refs: list[str] = []
    for plan_row in conn.execute("SELECT id, name, config_json FROM monitoring_collection_plans").fetchall():
        plan = _dict(plan_row)
        config = _parse_json(plan.get("config_json"), {})
        entries = config.get("modules") if isinstance(config, dict) else []
        if any(str(_dict(e).get(key_fields[0]) or _dict(e).get(key_fields[1]) or "") == target_key for e in entries if isinstance(e, dict)):
            refs.append(str(plan.get("name") or plan.get("id") or ""))
    return refs
def _validate_collector_type(value: Any) -> str:
    normalized = str(value or "").strip().upper()
    if normalized not in ALLOWED_COLLECTOR_TYPES:
        raise HTTPException(status_code=422, detail=f"collector_type must be one of {sorted(ALLOWED_COLLECTOR_TYPES)}")
    return normalized

class ModuleRequest(BaseModel):
    module_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=200)
    vendor: str = ""
    cli_platform: str = ""
    feature_domain: str = ""
    description: str = ""
    metric_group: str = ""
    walk_fingerprint: str = ""
    enabled: bool = True

class VariantRequest(BaseModel):
    module_id: str = Field(min_length=1, max_length=100)
    variant_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=200)
    max_repetitions: int = Field(default=25, ge=1, le=1000)
    retries: int = Field(default=2, ge=0, le=10)
    request_timeout_ms: int = Field(default=SNMP_COLLECTION_TIMEOUT_MS, ge=100, le=120000)
    scrape_timeout_ms: int = Field(default=SNMP_COLLECTION_TIMEOUT_MS, ge=1000, le=300000)
    supported_platforms: list[str] = Field(default_factory=list, max_length=128)
    supported_models: list[str] = Field(default_factory=list, max_length=128)
    supported_version_scope: list[str] = Field(default_factory=list, max_length=128)
    oid_config: dict[str, Any] = Field(default_factory=dict)
    status: str = "DRAFT"
    enabled: bool = True

class CollectorRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    code: str = Field(min_length=1, max_length=160)
    site_id: str = ""
    collector_type: str = "LOCAL"
    management_address: str = ""
    remote_write_endpoint: str = ""
    max_concurrency: int = Field(default=8, ge=1, le=1024)
    queue_disk_limit_mb: int = Field(default=2048, ge=128, le=1048576)
    enabled: bool = True

class CollectorUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    site_id: str | None = Field(default=None, max_length=160)
    collector_type: str | None = None
    management_address: str | None = Field(default=None, max_length=255)
    remote_write_endpoint: str | None = Field(default=None, max_length=500)
    max_concurrency: int | None = Field(default=None, ge=1, le=1024)
    queue_disk_limit_mb: int | None = Field(default=None, ge=128, le=1048576)
    enabled: Any = None

class PlanRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    cli_platform: str = ""
    description: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True

class CompileRequest(BaseModel):
    config_version: int | None = Field(default=None, ge=1)

class FabricPlanRequest(BaseModel):
    mode: str
    owner: str = "native"
    interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    routing_domain: str = Field(default="", max_length=128)
    expected_epoch: int = Field(ge=0)
def _require_one(conn, sql: str, params: tuple[Any, ...], detail: str) -> dict[str, Any]:
    row = conn.execute(sql, params).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=detail)
    return _dict(row)
def _require_collector(conn, collector_id: str, user: Any, *, cols: str = "*", mutate: bool = False) -> tuple[dict[str, Any], RackScope]:
    item = _require_one(conn, f"SELECT {cols} FROM monitoring_collectors WHERE id = ?", (collector_id,), "Collector not found")
    scope = _assert_collector_mutation_scope(conn, item, user) if mutate else _assert_collector_view_scope(conn, item, user)
    return item, scope
def _scoped_clauses(conn, user: Any, alias: str = "d", action: str = "view") -> tuple[list[str], list[Any]]:
    sql, params = _device_scope_filter(_asset_scope(conn, user, action), alias)
    return (["1=1", sql], list(params)) if sql else (["1=1"], [])
def _republish_collectors(collectors: list[str], user: Any, *, stop_on_error: bool, label: str = "", results: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], str | None]:
    out, err = (results if results is not None else []), None
    for cid in collectors:
        try:
            compiled, published = compile_collector(cid, _user=user), publish_collector(cid, _user=user)
            out.append({"collector_id": cid, "config_version": published.get("config_version"), "status": published.get("status"), "assignment_count": compiled.get("assignment_count", 0)})
        except Exception as exc:
            if stop_on_error: raise
            err = str(getattr(exc, "detail", exc))
            logger.warning("[PlanDelete] Republish collector %s failed after deleting %s: %s", cid, label, err)
    return out, err
def _reload_primary_runtime(version: int) -> dict[str, bool | None]:
    exporter_ok, vmagent_ok = _reload_snmp_exporter_config(), _reload_vmagent_config()
    reload_status: dict[str, bool | None] = {"snmp_exporter": bool(exporter_ok), "vmagent": bool(vmagent_ok)}
    if not exporter_ok or not vmagent_ok:
        raise HTTPException(
            status_code=503,
            detail={"code": "SNMP_EXPORTER_RELOAD_PENDING" if not exporter_ok else "VMAGENT_RELOAD_PENDING", "artifact_written": True, "config_version": version, "reload_status": reload_status},
        )
    return reload_status
def _upsert_assignment(conn, collector_id: str, row: Mapping[str, Any], *, aid: str, enabled: int, version: int, now: str, full_update: bool = False) -> None:
    upd = (
        "asset_id = excluded.asset_id, module_variant_id = excluded.module_variant_id, credential_id = excluded.credential_id, "
        "auth_alias = excluded.auth_alias, interval_seconds = excluded.interval_seconds, scrape_timeout_seconds = excluded.scrape_timeout_seconds, "
        "enabled = excluded.enabled, source_type = excluded.source_type, source_plan_id = excluded.source_plan_id, "
        "assignment_hash = excluded.assignment_hash, last_config_version = excluded.last_config_version, updated_at = excluded.updated_at"
        if full_update else
        "enabled = 1, last_compiled_at = excluded.last_compiled_at, last_config_version = excluded.last_config_version, updated_at = excluded.updated_at"
    )
    conn.execute(
        f"INSERT INTO monitoring_collection_assignments (id, asset_id, collector_id, module_variant_id, credential_id, auth_alias, interval_seconds, scrape_timeout_seconds, enabled, source_type, source_plan_id, assignment_hash, last_compiled_at, last_config_version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET {upd}",
        (aid, row["asset_id"], collector_id, row["module_variant_id"], row.get("credential_id", ""), row.get("auth_alias", ""),
         row["interval_seconds"], row["scrape_timeout_seconds"], enabled, row["source_type"], row["source_plan_id"], row["assignment_hash"], now, version, now, now),
    )
def _update_row_by_id(table: str, row_id: str, updates: dict[str, Any], *, not_found: str, getter, user: Any, event_type: str, target_type: str, summary: str) -> dict[str, Any]:
    updates["updated_at"] = _now()
    with _db() as conn:
        conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?", (*updates.values(), row_id))
        if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail=not_found)
        conn.commit()
        result = getter(row_id, _user=user)
        _audit(user, event_type, summary, target_type=target_type, target_id=row_id, details={"fields": sorted(updates)})
        return result
def _delete_ref_checked(table: str, key_col: str, ref_fields: tuple[str, str], row_id: str, user: Any, *, label: str, event_type: str, target_type: str, block_builtin: bool = False) -> dict[str, Any]:
    cols = f"id, {key_col}" + (", built_in" if block_builtin else "")
    with _db() as conn:
        try:
            item = _require_one(conn, f"SELECT {cols} FROM {table} WHERE id = ?", (row_id,), f"{label} not found")
            if block_builtin and bool(item.get("built_in")):
                raise HTTPException(status_code=409, detail="Built-in modules cannot be deleted")
            if refs := _find_plan_references(conn, ref_fields, str(item.get(key_col))):
                raise HTTPException(status_code=409, detail=f"{label} is used by collection plans: {', '.join(refs[:5])}")
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
            conn.commit()
        except HTTPException:
            conn.rollback(); raise
        except Exception as exc:
            conn.rollback(); raise HTTPException(status_code=409, detail=f"{label} deletion failed: {exc}") from exc
    _audit(user, event_type, f"Deleted monitoring {label.lower()} {row_id}", target_type=target_type, target_id=row_id, details={key_col: item.get(key_col, "")})
    return {"id": row_id, "deleted": True}
def _db_insert_or_409(sql: str, params: tuple[Any, ...], err_prefix: str) -> None:
    with _db() as conn:
        try:
            conn.execute(sql, params); conn.commit()
        except Exception as exc:
            conn.rollback()
            raise HTTPException(status_code=409, detail=f"{err_prefix}: {exc}") from exc
def _load_enabled_catalog(conn) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    mods = {str(i["module_key"]): _dict(i) for i in conn.execute("SELECT * FROM snmp_modules WHERE enabled = 1").fetchall() if i["module_key"]}
    vars_ = {str(i["variant_key"]): _dict(i) for i in conn.execute("SELECT * FROM snmp_module_variants WHERE enabled = 1").fetchall() if i["variant_key"]}
    return mods, vars_

@router.get("/provider")
def monitoring_provider(provider: str | None = Query(default=None), _user=require_role("Viewer")):
    selected = str(provider or os.environ.get("MONITORING_METRIC_BACKEND", "native")).lower()
    if selected not in {"native", "shadow", "victoriametrics"}:
        raise HTTPException(status_code=422, detail="Unsupported monitoring metric provider")
    return {"provider": selected, "supported": ["native", "shadow", "victoriametrics"]}

@router.get("/modules")
def list_modules(_user=require_role("Viewer")):
    with _db() as conn:
        return {"items": [_dict(r) for r in conn.execute("SELECT * FROM snmp_modules ORDER BY module_key").fetchall()]}

@router.post("/modules")
def create_module(body: ModuleRequest, _user=require_role("Operator")):
    module_id, now = f"module-{uuid.uuid4().hex[:16]}", _now()
    _db_insert_or_409(
        "INSERT INTO snmp_modules (id, module_key, display_name, vendor, cli_platform, feature_domain, description, metric_group, walk_fingerprint, enabled, built_in, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
        (module_id, body.module_key, body.display_name, body.vendor, body.cli_platform, body.feature_domain, body.description, body.metric_group, body.walk_fingerprint, int(body.enabled), now, now),
        "Module already exists or is invalid",
    )
    _audit(_user, "MONITORING_MODULE_CREATED", f"Created monitoring module {module_id}", target_type="snmp_module", target_id=module_id, details={"module_key": body.module_key})
    return {"id": module_id, **body.model_dump(), "built_in": False, "created_at": now, "updated_at": now}

@router.get("/modules/{module_id}")
def get_module(module_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        return _require_one(conn, "SELECT * FROM snmp_modules WHERE id = ?", (module_id,), "Module not found")

@router.patch("/modules/{module_id}")
def update_module(module_id: str, body: dict[str, Any], _user=require_role("Operator")):
    allowed = {"display_name", "vendor", "cli_platform", "feature_domain", "description", "metric_group", "walk_fingerprint", "enabled"}
    updates = {k: v for k, v in body.items() if k in allowed}
    if not updates:
        raise HTTPException(status_code=422, detail="No module fields to update")
    return _update_row_by_id("snmp_modules", module_id, updates, not_found="Module not found", getter=get_module, user=_user, event_type="MONITORING_MODULE_UPDATED", target_type="snmp_module", summary=f"Updated monitoring module {module_id}")

@router.delete("/modules/{module_id}")
def delete_module(module_id: str, _user=require_role("Operator")):
    return _delete_ref_checked("snmp_modules", "module_key", ("module", "module_key"), module_id, _user, label="Module", event_type="MONITORING_MODULE_DELETED", target_type="snmp_module", block_builtin=True)

@router.get("/module-variants")
def list_module_variants(module_id: str | None = Query(default=None), _user=require_role("Viewer")):
    with _db() as conn:
        rows = conn.execute("SELECT * FROM snmp_module_variants WHERE module_id = ? ORDER BY variant_key", (module_id,)).fetchall() if module_id else conn.execute("SELECT * FROM snmp_module_variants ORDER BY variant_key").fetchall()
        return {"items": [_safe_variant_view(r) for r in rows]}

@router.get("/module-variants/{variant_id}")
def get_module_variant(variant_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        row = conn.execute("SELECT * FROM snmp_module_variants WHERE id = ?", (variant_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module variant not found")
        return _safe_variant_view(row)

@router.patch("/module-variants/{variant_id}")
def update_module_variant(variant_id: str, body: dict[str, Any], _user=require_role("Operator")):
    allowed = {"display_name", "max_repetitions", "retries", "request_timeout_ms", "scrape_timeout_ms", "status", "enabled"}
    updates = {k: v for k, v in body.items() if k in allowed}
    try:
        if "retries" in updates: updates["retries"] = validate_exporter_retries(updates["retries"])
        if "request_timeout_ms" in updates: updates["request_timeout_ms"] = validate_exporter_request_timeout(updates["request_timeout_ms"])
    except CompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for key in ("supported_platforms", "supported_models", "supported_version_scope"):
        if key in body: updates[key] = json.dumps(_scope_list(body.get(key), field=key), ensure_ascii=False)
    if "oid_config" in body:
        if not isinstance(body["oid_config"], dict):
            raise HTTPException(status_code=422, detail="oid_config must be an object")
        try:
            validated_oid = validate_oid_config(body["oid_config"])
        except CompileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        gen_hash, mib_hash = _oid_config_hashes(validated_oid)
        updates.update({"oid_config_json": json.dumps(validated_oid, ensure_ascii=False, sort_keys=True), "generator_config_hash": gen_hash, "mib_hash": mib_hash})
    if not updates:
        raise HTTPException(status_code=422, detail="No module variant fields to update")
    if "status" in updates: updates["status"] = str(updates["status"]).upper()
    return _update_row_by_id("snmp_module_variants", variant_id, updates, not_found="Module variant not found", getter=get_module_variant, user=_user, event_type="MONITORING_VARIANT_UPDATED", target_type="snmp_module_variant", summary=f"Updated monitoring module variant {variant_id}")

@router.delete("/module-variants/{variant_id}")
def delete_module_variant(variant_id: str, _user=require_role("Operator")):
    return _delete_ref_checked("snmp_module_variants", "variant_key", ("variant", "variant_key"), variant_id, _user, label="Module variant", event_type="MONITORING_VARIANT_DELETED", target_type="snmp_module_variant")

@router.post("/module-variants")
def create_module_variant(body: VariantRequest, _user=require_role("Operator")):
    try:
        validated_oid = validate_oid_config(body.oid_config)
    except CompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    variant_id, now = f"variant-{uuid.uuid4().hex[:16]}", _now()
    gen_hash, mib_hash = _oid_config_hashes(validated_oid)
    _db_insert_or_409(
        "INSERT INTO snmp_module_variants (id, module_id, variant_key, display_name, max_repetitions, retries, request_timeout_ms, scrape_timeout_ms, supported_platforms, supported_models, supported_version_scope, status, enabled, oid_config_json, generator_config_hash, mib_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (variant_id, body.module_id, body.variant_key, body.display_name, body.max_repetitions, body.retries, body.request_timeout_ms, body.scrape_timeout_ms,
         *(json.dumps(_scope_list(getattr(body, k), field=k), ensure_ascii=False) for k in ("supported_platforms", "supported_models", "supported_version_scope")),
         body.status.upper(), int(body.enabled), json.dumps(validated_oid, ensure_ascii=False, sort_keys=True), gen_hash, mib_hash, now, now),
        "Module variant is invalid",
    )
    _audit(_user, "MONITORING_VARIANT_CREATED", f"Created monitoring module variant {variant_id}", target_type="snmp_module_variant", target_id=variant_id, details={"variant_key": body.variant_key, "module_id": body.module_id})
    return {"id": variant_id, **body.model_dump(), "status": body.status.upper(), "created_at": now, "updated_at": now}

@router.post("/module-variants/{variant_id}/test")
def test_module_variant(variant_id: str, _user=require_role("Operator")):
    with _db() as conn:
        item = _require_one(conn, "SELECT id, status, enabled, max_repetitions, retries, request_timeout_ms, oid_config_json FROM snmp_module_variants WHERE id = ?", (variant_id,), "Module variant not found")
        oid_error, oid_metric_count = None, 0
        try: oid_metric_count = len(validate_oid_config(item.get("oid_config_json") or "{}").get("metrics") or [])
        except CompileError as exc: oid_error = str(exc)
        valid = bool(item.get("enabled")) and str(item.get("status") or "").upper() not in {"FAILED", "DEPRECATED"} and oid_error is None
        return {"variant_id": variant_id, "status": "SUCCESS" if valid else "FAILED", "samples": 0, "duration_seconds": 0, "snmp_retries": int(item.get("retries") or 0), "oid_metric_count": oid_metric_count, "error_code": oid_error or (None if valid else "MODULE_ERROR")}

@router.post("/module-variants/{variant_id}/publish")
def publish_module_variant(variant_id: str, _user=require_role("Operator")):
    with _db() as conn:
        row = _require_one(conn, "SELECT id, oid_config_json FROM snmp_module_variants WHERE id = ?", (variant_id,), "Module variant not found")
        try: validate_oid_config(row.get("oid_config_json"))
        except CompileError as exc: raise HTTPException(status_code=422, detail=str(exc)) from exc
        conn.execute("UPDATE snmp_module_variants SET status = 'PUBLISHED', enabled = 1, updated_at = ? WHERE id = ?", (_now(), variant_id))
        conn.commit()
    _audit(_user, "MONITORING_VARIANT_PUBLISHED", f"Published monitoring module variant {variant_id}", target_type="snmp_module_variant", target_id=variant_id)
    return {"status": "PUBLISHED", "variant_id": variant_id}

@router.post("/modules/{module_id}/validate")
def validate_module(module_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        module = _require_one(conn, "SELECT * FROM snmp_modules WHERE id = ?", (module_id,), "Module not found")
        variants = conn.execute("SELECT * FROM snmp_module_variants WHERE module_id = ? AND enabled = 1", (module_id,)).fetchall()
        return {"valid": bool(variants), "module": module, "variant_count": len(variants), "errors": [] if variants else ["MODULE_HAS_NO_ENABLED_VARIANT"]}

@router.post("/modules/{module_id}/test")
def test_module(module_id: str, _user=require_role("Operator")):
    v = validate_module(module_id, _user=_user)
    return {"module_id": module_id, "status": "SUCCESS" if v["valid"] else "FAILED", "variant_count": v["variant_count"], "samples": 0, "duration_seconds": 0, "error_code": None if v["valid"] else "MODULE_ERROR"}

@router.post("/modules/{module_id}/publish")
def publish_module(module_id: str, _user=require_role("Operator")):
    with _db() as conn:
        _require_one(conn, "SELECT id FROM snmp_modules WHERE id = ?", (module_id,), "Module not found")
        conn.execute("UPDATE snmp_modules SET enabled = 1, updated_at = ? WHERE id = ?", (_now(), module_id))
        conn.commit()
    _audit(_user, "MONITORING_MODULE_PUBLISHED", f"Published monitoring module {module_id}", target_type="snmp_module", target_id=module_id)
    return {"status": "PUBLISHED", "module_id": module_id}

@router.get("/collectors")
def list_collectors(_user=require_role("Viewer")):
    with _db() as conn:
        scope = _asset_scope(conn, _user, "view")
        records = [i for i in (_dict(r) for r in conn.execute("SELECT * FROM monitoring_collectors ORDER BY code").fetchall()) if _collector_in_scope(i, scope)]
        applied = _latest_applied_collector_configs(conn)
        has_primary = any(_collector_is_enabled(i.get("enabled")) and _is_primary_local_collector(i) for i in records)
        hw_poller = _load_hardware_poller_summary(conn) if has_primary else None
    local_rt = _probe_local_collector_runtime(include_collection_probe_data=True) if has_primary else None
    if local_rt is not None and hw_poller is not None: local_rt["hardware_poller"] = hw_poller
    coll_data = (local_rt or {}).pop("_collection_probe_data", None)
    return {"items": [_safe_collector_view(i, local_runtime=local_rt if _is_primary_local_collector(i) else None, collection_probe=_collection_probe_for_collector(i, coll_data if _is_primary_local_collector(i) else None, applied.get(str(i.get("id") or "")), hardware_poller=hw_poller if _is_primary_local_collector(i) else None)) for i in records]}

@router.put("/collectors/{collector_id}/fabric/{device_id}/{domain}")
def set_fabric_plan(collector_id: str, device_id: str, domain: str, body: FabricPlanRequest, _user=require_role("Administrator")):
    from services.snmp_fabric import AdmissionError
    from services.snmp_fabric_scheduler import configure
    with _db() as conn:
        try:
            collector = conn.execute("SELECT * FROM monitoring_collectors WHERE id=?", (collector_id,)).fetchone()
            if not collector or not _is_primary_local_collector(_dict(collector)): raise HTTPException(404, "LOCAL_COLLECTOR_REQUIRED")
            scope = _assert_collector_mutation_scope(conn, _dict(collector), _user)
            pred, params = _device_scope_filter(scope)
            device = conn.execute(f"SELECT d.* FROM devices d WHERE d.id=?{' AND (' + pred + ')' if pred else ''} FOR SHARE", (device_id, *params)).fetchone()
            if not device: raise HTTPException(404, "DEVICE_NOT_FOUND")
            if body.mode == "active" and not _collector_is_enabled(collector["enabled"]): raise HTTPException(409, "COLLECTOR_DISABLED")
            result = configure(conn, _dict(device), domain, collector_id, body.mode, body.owner, body.interval_seconds, body.routing_domain.strip(), body.expected_epoch)
            conn.commit()
        except AdmissionError as exc:
            conn.rollback(); raise HTTPException(409, exc.code) from exc
        except ValueError as exc:
            conn.rollback(); raise HTTPException(422, str(exc)) from exc
        except Exception:
            conn.rollback(); raise
    _audit(_user, "MONITORING_FABRIC_PLAN_UPDATED", f"Updated {domain} schedule", target_type="device", target_id=device_id, details={"collector_id": collector_id, "epoch": result["epoch"], "mode": body.mode, "owner": body.owner})
    return result

@router.get("/collectors/{collector_id}/fabric")
def get_fabric_plans(collector_id: str, _user=require_role("Viewer")):
    from core.config import settings
    from services.snmp_fabric_scheduler import LANES, lane_capacity
    with _db() as conn:
        pred, params = _device_scope_filter(_asset_scope(conn, _user))
        plans = conn.execute(
            f"SELECT p.device_id,p.asset_id,p.domain,p.mode,p.owner,p.epoch,p.plan_version,p.interval_seconds,p.next_due_at,p.last_status,p.last_finished_at,p.missed,p.failures,p.attempt_id IS NOT NULL AND p.lease_until > clock_timestamp() AS running,GREATEST(0,EXTRACT(EPOCH FROM clock_timestamp()-p.next_due_at))::float AS lag_seconds FROM snmp_fabric_plans p JOIN devices d ON d.id=p.device_id WHERE p.collector_id=? AND p.tenant_id=COALESCE(d.tenant_id,'tenant-default'){' AND (' + pred + ')' if pred else ''} ORDER BY p.domain,p.device_id",
            (collector_id, *params),
        ).fetchall()
        lanes = {k: {"capacity": lane_capacity(k), "running": 0, "waiting": 0, "oldest_seconds": 0} for k in LANES}
        for row in plans:
            if row["mode"] != "active" or row["owner"] != "native": continue
            lane = lanes[row["domain"]]
            if row["running"]: lane["running"] += 1
            elif row["lag_seconds"] > 0: lane["waiting"] += 1; lane["oldest_seconds"] = max(lane["oldest_seconds"], row["lag_seconds"])
        return {"enabled": settings.NETWORK_SNMP_FABRIC, "lanes": lanes, "items": [_dict(r) for r in plans]}

@router.get("/collectors/{collector_id}")
def get_collector(collector_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        item, _ = _require_collector(conn, collector_id, _user)
    return _safe_collector_view(item)

_COLLECTOR_UPDATE_ALLOWED = {"name", "site_id", "collector_type", "management_address", "remote_write_endpoint", "max_concurrency", "queue_disk_limit_mb", "enabled"}
def _extract_collector_updates(body: CollectorUpdateRequest | dict[str, Any]) -> dict[str, Any]:
    if isinstance(body, CollectorUpdateRequest):
        raw = {k: getattr(body, k) for k in set(body.model_fields_set) & _COLLECTOR_UPDATE_ALLOWED}
    elif isinstance(body, Mapping):
        filtered = {k: v for k, v in body.items() if k in _COLLECTOR_UPDATE_ALLOWED}
        if not filtered: raise HTTPException(status_code=422, detail="No collector fields to update")
        try: validated = CollectorUpdateRequest.model_validate(filtered)
        except ValidationError as exc: raise HTTPException(status_code=422, detail=exc.errors()) from exc
        raw = {k: getattr(validated, k) for k in filtered}
    else:
        raise HTTPException(status_code=422, detail="Invalid collector update payload")
    updates: dict[str, Any] = {}
    for key, value in raw.items():
        if value is None: continue
        if key == "name":
            if not (cleaned := str(value).strip()): raise HTTPException(status_code=422, detail="name must not be empty")
            updates[key] = cleaned
        elif key == "enabled": updates[key] = _normalize_collector_enabled(value)
        elif key == "collector_type": updates[key] = _validate_collector_type(value)
        elif key == "remote_write_endpoint":
            if str(value) != "[REDACTED]": updates[key] = _validate_remote_write_endpoint(str(value))
        else: updates[key] = value
    if not updates: raise HTTPException(status_code=422, detail="No collector fields to update")
    return updates

@router.patch("/collectors/{collector_id}")
def update_collector(collector_id: str, body: CollectorUpdateRequest | dict[str, Any], _user=require_role("Operator")):
    updates = _extract_collector_updates(body)
    updates["updated_at"] = _now()
    with _db() as conn:
        current_item, _ = _require_collector(conn, collector_id, _user, cols="id, site_id, enabled, collector_type", mutate=True)
        if "site_id" in updates or "collector_type" in updates:
            _assert_collector_mutation_scope(conn, {**current_item, **updates}, _user)
        enabled_changed = "enabled" in updates and _collector_is_enabled(current_item.get("enabled")) != bool(updates["enabled"])
        conn.execute(f"UPDATE monitoring_collectors SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?", (*updates.values(), collector_id))
        conn.commit()
        updated_item = _require_one(conn, "SELECT * FROM monitoring_collectors WHERE id = ?", (collector_id,), "Collector not found")
    result = _safe_collector_view(updated_item)
    _audit(_user, "MONITORING_COLLECTOR_UPDATED", f"Updated monitoring collector {collector_id}", target_type="monitoring_collector", target_id=collector_id, details={"fields": sorted(updates)})
    if enabled_changed:
        try:
            from services.collector_sync_service import trigger_async_monitoring_sync
            trigger_async_monitoring_sync(); result["configuration_sync"] = "SCHEDULED"
        except Exception:
            logger.exception("Failed to schedule collector configuration sync after enablement change"); result["configuration_sync"] = "SCHEDULE_FAILED"
    return result

@router.delete("/collectors/{collector_id}")
def delete_collector(collector_id: str, _user=require_role("Operator")):
    if str(collector_id or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID:
        raise HTTPException(status_code=409, detail="Primary local collector cannot be deleted")
    removed_configs = 0
    with _db() as conn:
        try:
            collector, _ = _require_collector(conn, collector_id, _user, cols="id, code, site_id, enabled, collector_type", mutate=True)
            active = int(_dict(conn.execute("SELECT COUNT(*) AS count FROM monitoring_collection_assignments WHERE collector_id = ? AND enabled = 1", (collector_id,)).fetchone()).get("count") or 0)
            config_count = int(_dict(conn.execute("SELECT COUNT(*) AS count FROM monitoring_config_versions WHERE collector_id = ?", (collector_id,)).fetchone()).get("count") or 0)
            if active > 0: raise HTTPException(status_code=409, detail="Collector has active assignments and cannot be deleted")
            if config_count > 0 and _collector_is_enabled(collector.get("enabled")):
                raise HTTPException(status_code=409, detail="Disable the collector before deleting a collector with configuration history")
            removed_configs = config_count
            if config_count > 0:
                for sql in ("DELETE FROM monitoring_collection_assignments WHERE collector_id = ? AND enabled = 0", "DELETE FROM monitoring_target_snapshots WHERE collector_id = ?", "DELETE FROM monitoring_config_versions WHERE collector_id = ?"):
                    conn.execute(sql, (collector_id,))
            conn.execute("DELETE FROM monitoring_collectors WHERE id = ?", (collector_id,))
            conn.commit()
        except HTTPException: conn.rollback(); raise
        except Exception as exc: conn.rollback(); raise HTTPException(status_code=409, detail=f"Collector deletion failed: {exc}") from exc
    artifact_dir_cleaned = False
    try:
        isolated_dir = collector_artifact_root(_artifact_base_root(), collector_id)
        if isolated_dir.is_dir() and isolated_dir != Path(_artifact_base_root()).resolve():
            shutil.rmtree(isolated_dir, ignore_errors=True); artifact_dir_cleaned = True
    except Exception:
        logger.warning("Failed to clean artifact directory for deleted collector %s", collector_id, exc_info=True)
    _audit(_user, "MONITORING_COLLECTOR_DELETED", f"Deleted monitoring collector {collector_id}", target_type="monitoring_collector", target_id=collector_id, details={"code": collector.get("code", ""), "removed_config_versions": removed_configs, "artifact_dir_cleaned": artifact_dir_cleaned})
    return {"id": collector_id, "deleted": True}

@router.post("/collectors")
def create_collector(body: CollectorRequest, _user=require_role("Operator")):
    if not (cleaned_name := str(body.name or "").strip()):
        raise HTTPException(status_code=422, detail="name must not be empty")
    collector_type, remote_write_endpoint = _validate_collector_type(body.collector_type), _validate_remote_write_endpoint(body.remote_write_endpoint)
    collector_id, now = f"collector-{uuid.uuid4().hex[:16]}", _now()
    with _db() as conn:
        try:
            _assert_collector_mutation_scope(conn, {"id": collector_id, "site_id": body.site_id, "collector_type": collector_type}, _user)
            conn.execute("INSERT INTO monitoring_collectors (id, name, code, site_id, collector_type, enabled, management_address, remote_write_endpoint, max_concurrency, queue_disk_limit_mb, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (collector_id, cleaned_name, body.code, body.site_id, collector_type, int(body.enabled), body.management_address, remote_write_endpoint, body.max_concurrency, body.queue_disk_limit_mb, now, now))
            conn.commit()
        except HTTPException: conn.rollback(); raise
        except Exception as exc: conn.rollback(); raise HTTPException(status_code=409, detail=f"Collector already exists or is invalid: {exc}") from exc
    _audit(_user, "MONITORING_COLLECTOR_CREATED", f"Created monitoring collector {collector_id}", target_type="monitoring_collector", target_id=collector_id, details={"code": body.code})
    return _safe_collector_view({"id": collector_id, **body.model_dump(), "name": cleaned_name, "collector_type": collector_type, "remote_write_endpoint": remote_write_endpoint, "status": "UNKNOWN", "created_at": now, "updated_at": now})

@router.post("/collectors/{collector_id}/test")
def test_collector(collector_id: str, _user=require_role("Operator")):
    with _db() as conn:
        item, _ = _require_collector(conn, collector_id, _user, cols="id, code, site_id, enabled, collector_type, last_heartbeat_at", mutate=True)
    hb = item.get("last_heartbeat_at")
    if _collector_is_enabled(item.get("enabled")) and _is_primary_local_collector(item):
        runtime = _probe_local_collector_runtime()
        return {"collector_id": collector_id, "status": "PASS" if runtime["runtime_status"] == "ONLINE" else "FAILED", **runtime, "last_heartbeat_at": hb}
    if not _collector_is_enabled(item.get("enabled")):
        status, probe = "DISABLED", "NOT_RUN"
    else:
        status, probe = "UNKNOWN", "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED" if str(item.get("collector_type") or "LOCAL").strip().upper() == "LOCAL" else "HEARTBEAT_NOT_CONFIGURED"
    return {"collector_id": collector_id, "status": status, "runtime_status": status, "runtime_probe": probe, "runtime_checked_at": None, "runtime_components": {}, "last_heartbeat_at": hb}

@router.post("/collectors/{collector_id}/validate")
def validate_collector_config(collector_id: str, _user=require_role("Operator")):
    with _db() as conn:
        _require_collector(conn, collector_id, _user, cols="id, site_id, collector_type", mutate=True)
        item = _require_one(conn, "SELECT config_version, status, artifact_path, manifest_json, checksum FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC LIMIT 1", (collector_id,), "Collector configuration not found")
        manifest, errors = _parse_json(item.get("manifest_json"), {}), []
        if not manifest.get("schema_version"): errors.append("MANIFEST_SCHEMA_MISSING")
        if int(manifest.get("config_version") or 0) != int(item.get("config_version") or 0): errors.append("MANIFEST_VERSION_MISMATCH")
        if item.get("artifact_path"):
            try:
                validate_artifact(str(item["artifact_path"]))
            except CompileError as exc:
                errors.append(str(exc))
        return {"collector_id": collector_id, "config_version": item.get("config_version"), "valid": not errors, "errors": errors, "status": item.get("status")}

@router.get("/collection-plans")
def list_monitoring_plans(_user=require_role("Viewer")):
    with _db() as conn:
        result = []
        for row in conn.execute("SELECT * FROM monitoring_collection_plans ORDER BY name").fetchall():
            item = _dict(row)
            item["config"] = _parse_json(item.pop("config_json", "{}"), {})
            item["is_canonical"] = _is_canonical_plan(item)
            result.append(item)
        return {"items": result}
def _match_plan_entries_for_device(entries: Any, device: dict[str, Any], modules: dict[str, dict[str, Any]], variants: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    if not isinstance(entries, list):
        return selected
    for raw in entries:
        if not isinstance(raw, dict) or raw.get("enabled", True) is False:
            continue
        entry = _dict(raw)
        if not plan_entry_matches_device(entry, device):
            continue
        v_key = str(entry.get("variant") or entry.get("variant_key") or "")
        m_key = str(entry.get("module") or entry.get("module_key") or "")
        variant = variants.get(v_key) or {}
        if variant and not variant_matches_device(variant, device, modules.get(m_key) or {}):
            continue
        selected.append(entry)
    return selected

@router.get("/collection-plans/{plan_id}/preview")
def preview_monitoring_plan(plan_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        row = _require_one(conn, "SELECT * FROM monitoring_collection_plans WHERE id = ?", (plan_id,), "Collection plan not found")
        config = _parse_json(row.pop("config_json", "{}"), {})
        row["is_canonical"] = _is_canonical_plan(row)
        try:
            scope_sql, dev_params = _device_scope_filter(_asset_scope(conn, _user), "d")
            devices = [_dict(r) for r in conn.execute(f"SELECT d.*, {_SITE_NAME_SQL} AS site_name FROM devices d {_SITE_JOIN_SQL} WHERE (d.status IS NULL OR LOWER(d.status) IN ('online', 'offline')){' AND (' + scope_sql + ')' if scope_sql else ''}", dev_params).fetchall()]
            _attach_device_tag_ids(conn, devices)
        except Exception:
            conn.rollback(); devices = []
        entries = config.get("modules") if isinstance(config, dict) else []
        module_rows, variant_rows = _load_enabled_catalog(conn)
        matched_devices, matched_variants, p_plat = [], {}, str(row.get("cli_platform") or "").strip().lower()
        for device in devices:
            if p_plat and p_plat != "*" and p_plat not in {str(device.get(k) or "").strip().lower() for k in ("platform", "cli_platform", "platform_key") if str(device.get(k) or "").strip()}:
                continue
            if not plan_target_matches_device(device, config) or not (selected := _match_plan_entries_for_device(entries, device, module_rows, variant_rows)):
                continue
            reasons: set[str] = set()
            for entry in selected:
                v_key, m_key = str(entry.get("variant") or entry.get("variant_key") or ""), str(entry.get("module") or entry.get("module_key") or "")
                if v_key: matched_variants[v_key] = matched_variants.get(v_key, 0) + 1
                reason, v_reason = plan_entry_match_reason(entry, device), variant_match_reason(variant_rows.get(v_key) or {}, device, module_rows.get(m_key) or {})
                reasons.add(reason if v_reason == "variant scope unrestricted" else f"{reason}; {v_reason}")
            matched_devices.append({"id": device.get("id"), "hostname": device.get("hostname") or device.get("id"), "vendor": device.get("vendor") or "", "platform": device.get("platform") or device.get("cli_platform") or "", "variants": sorted({str(e.get("variant") or e.get("variant_key") or "") for e in selected if e.get("variant") or e.get("variant_key")}), "match_reasons": sorted(reasons)})
        return {"plan": {**row, "config": config, "coverage": {"target_count": len(matched_devices), "variant_hits": matched_variants, "unmatched_online_devices": max(len(devices) - len(matched_devices), 0)}}, "preview": "read-only"}
def _attach_device_tag_ids(conn, devices: list[dict[str, Any]]) -> None:
    """Load the same active assignments for preview and artifact compilation."""
    tags = {str(d["id"]): [] for d in devices if d.get("id")}
    if tags:
        try:
            for row in conn.execute("SELECT ta.resource_id, ta.tag_id FROM tag_assignments ta JOIN tag_definitions td ON td.id = ta.tag_id WHERE ta.resource_type = 'device' AND td.is_active = 1 AND ta.resource_id = ANY(?) ORDER BY ta.resource_id, td.category, td.sort_order, td.code", (list(tags),)).fetchall():
                tags[str(row["resource_id"])].append(str(row["tag_id"]))
        except Exception:
            conn.rollback()
    for device in devices:
        device["tag_ids"] = tags.get(str(device.get("id")), [])

@router.post("/collection-plans/{plan_id}/compile-test")
def compile_test_monitoring_plan(plan_id: str, _user=require_role("Operator")):
    with _db() as conn:
        config = _parse_json(_require_one(conn, "SELECT * FROM monitoring_collection_plans WHERE id = ?", (plan_id,), "Collection plan not found").get("config_json"), {})
        all_modules = [_dict(i) for i in conn.execute("SELECT * FROM snmp_modules").fetchall()]
        all_variants = [_dict(i) for i in conn.execute("SELECT * FROM snmp_module_variants").fetchall()]
        modules, variants = [i for i in all_modules if bool(i.get("enabled"))], [i for i in all_variants if bool(i.get("enabled"))]
        disabled_m = {str(i.get("module_key") or "") for i in all_modules if not bool(i.get("enabled"))}
        disabled_v = {str(i.get("variant_key") or "") for i in all_variants if not bool(i.get("enabled"))}
        entries = config.get("modules") if isinstance(config, dict) else []
        errors: list[str] = [] if isinstance(entries, list) and entries else ["PLAN_HAS_NO_MODULES"]
        warnings: list[str] = []
        module_lookup = {str(i.get("module_key") or ""): i for i in modules}
        variant_lookup = {str(i.get("variant_key") or ""): i for i in variants}
        variant_statuses = {k: str(v.get("status") or "DRAFT").upper() for k, v in variant_lookup.items()}
        enabled_entries = [i for i in entries if isinstance(i, dict) and i.get("enabled", True) is not False] if isinstance(entries, list) else []
        rendered, budgets = {}, []
        try:
            rendered = render_exporter_modules([{"variant_key": i.get("variant") or i.get("variant_key"), "enabled": True} for i in enabled_entries if str(i.get("variant") or i.get("variant_key") or "") not in disabled_v], modules=modules, variants=variant_lookup.values())
        except CompileError as exc:
            errors.append(str(exc))
        for raw_entry in entries if isinstance(entries, list) else []:
            item = _dict(raw_entry)
            if item.get("enabled", True) is False: continue
            m_key, v_key = str(item.get("module") or item.get("module_key") or ""), str(item.get("variant") or item.get("variant_key") or "")
            if m_key not in module_lookup:
                if m_key in disabled_m: warnings.append(f"MODULE_DEPRECATED:{m_key}"); continue
                errors.append(f"MODULE_NOT_FOUND:{item.get('module') or item.get('module_key')}")
            if v_key not in variant_lookup:
                if v_key in disabled_v: warnings.append(f"MODULE_VARIANT_DEPRECATED:{v_key}"); continue
                errors.append(f"MODULE_VARIANT_NOT_FOUND:{item.get('variant') or item.get('variant_key')}")
            elif variant_statuses.get(v_key) not in {"TESTED", "PUBLISHED"}:
                errors.append(f"MODULE_VARIANT_NOT_PUBLISHED:{item.get('variant') or item.get('variant_key')}")
            try:
                interval = duration_seconds(item.get("interval", item.get("interval_seconds", 60)), field="interval")
                timeout = duration_seconds(item.get("scrape_timeout", item.get("scrape_timeout_seconds", SNMP_COLLECTION_TIMEOUT_SECONDS)), field="scrape_timeout")
                if timeout >= interval: errors.append("TIMEOUT_INVALID")
                if v_key in rendered:
                    req_ms, retries = exporter_request_policy(v_key, variant_lookup.get(v_key, {}))
                    budgets.append({"variant_key": v_key, "request_timeout_ms": req_ms, "retries": retries, "scrape_timeout_ms": timeout * 1000, "single_pdu_attempts_exhaust_scrape": req_ms * (retries + 1) >= timeout * 1000})
            except CompileError as exc:
                errors.append(str(exc))
        target_scope = config.get("target_scope") if isinstance(config, dict) and isinstance(config.get("target_scope"), dict) else {}
        target_ips = {str(v).strip() for v in (config.get("target_ips") or []) if str(v).strip()} if isinstance(config, dict) else set()
        target_device_ids = {str(v).strip() for v in (config.get("device_ids") or []) if str(v).strip()} if isinstance(config, dict) else set()
        matched_targets: list[dict[str, Any]] = []
        has_targets = bool(target_scope or target_ips or target_device_ids)
        if has_targets:
            devices = [_dict(r) for r in conn.execute("SELECT id, hostname, ip_address, management_address, vendor, platform, cli_platform, model, version, os_version, firmware_version, role, device_role, device_category, site, site_id, status FROM devices WHERE status IS NULL OR LOWER(status) = 'online'").fetchall()]
            _attach_device_tag_ids(conn, devices)
            target_cfg = {"target_scope": target_scope, "target_ips": target_ips, "device_ids": target_device_ids}
            for item in devices:
                if not plan_target_matches_device(item, target_cfg): continue
                if entries and not [e for e in _match_plan_entries_for_device(entries, item, module_lookup, variant_lookup) if variant_lookup.get(str(e.get("variant") or e.get("variant_key") or ""))]:
                    errors.append(f"MODULE_VARIANT_SCOPE_NO_MATCH:{item.get('id')}")
                matched_targets.append({"id": item.get("id"), "hostname": item.get("hostname") or item.get("id"), "ip_address": item.get("ip_address") or item.get("management_address"), "platform": item.get("platform") or ""})
            errors.extend(f"TARGET_IP_NOT_FOUND:{v}" for v in sorted(target_ips - {str(i.get("ip_address") or "").strip() for i in matched_targets}))
            if target_device_ids and not matched_targets: errors.append("TARGET_DEVICE_NOT_FOUND")
        return {"plan_id": plan_id, "valid": not errors, "errors": sorted(set(errors)), "warnings": sorted(set(warnings)), "module_count": len(enabled_entries), "exporter_budgets": budgets, "target_count": len(matched_targets) if has_targets else None, "targets": matched_targets}

@router.post("/collection-plans")
def create_monitoring_plan(body: PlanRequest, _user=require_role("Operator")):
    plan_id, now = f"plan-{uuid.uuid4().hex[:16]}", _now()
    _db_insert_or_409(
        "INSERT INTO monitoring_collection_plans (id, name, cli_platform, description, config_json, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (plan_id, body.name, body.cli_platform, body.description, json.dumps(body.config, ensure_ascii=False), int(body.enabled), now, now),
        "Collection plan already exists or is invalid",
    )
    _audit(_user, "MONITORING_PLAN_CREATED", f"Created monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"name": body.name, "cli_platform": body.cli_platform, "module_count": len(body.config.get("modules") or [])})
    return {"id": plan_id, "name": body.name, "cli_platform": body.cli_platform, "description": body.description, "config": body.config, "enabled": body.enabled, "created_at": now, "updated_at": now}

@router.put("/collection-plans/{plan_id}")
def update_monitoring_plan(plan_id: str, body: PlanRequest, _user=require_role("Operator")):
    now = _now()
    with _db() as conn:
        try:
            if not conn.execute("SELECT id FROM monitoring_collection_plans WHERE id = ?", (plan_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Collection plan not found")
            conn.execute("UPDATE monitoring_collection_plans SET name = ?, cli_platform = ?, description = ?, config_json = ?, enabled = ?, updated_at = ? WHERE id = ?", (body.name, body.cli_platform, body.description, json.dumps(body.config, ensure_ascii=False), int(body.enabled), now, plan_id))
            conn.commit()
        except HTTPException:
            conn.rollback(); raise
        except Exception as exc:
            conn.rollback(); raise HTTPException(status_code=409, detail=f"Collection plan update failed: {exc}") from exc
    _audit(_user, "MONITORING_PLAN_UPDATED", f"Updated monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"name": body.name, "cli_platform": body.cli_platform, "module_count": len(body.config.get("modules") or [])})
    return {"id": plan_id, "name": body.name, "cli_platform": body.cli_platform, "description": body.description, "config": body.config, "enabled": body.enabled, "updated_at": now}
def _visible_enabled_collector_ids(conn, _user) -> list[str]:
    scope_sql, scope_params = _device_scope_filter(_asset_scope(conn, _user, "update"), "d")
    dev_vis = f" AND ({scope_sql})" if scope_sql else ""
    collector_records = [_dict(i) for i in conn.execute(
        f"SELECT c.id, c.site_id, c.collector_type FROM monitoring_collectors c WHERE c.enabled = 1 AND EXISTS (SELECT 1 FROM devices d WHERE 1 = 1{dev_vis} AND (c.id = 'collector-local' OR c.site_id IS NULL OR c.site_id = '' OR c.site_id IN (d.site_id, d.site))) ORDER BY c.id",
        scope_params,
    ).fetchall()]
    for rec in collector_records:
        _assert_collector_mutation_scope(conn, rec, _user)
    return [str(i.get("id") or "") for i in collector_records if i.get("id")]

@router.post("/collection-plans/{plan_id}/apply")
def apply_monitoring_plan(plan_id: str, _user=require_role("Operator")):
    """Save-and-apply entry point for the normal plan workflow (including disabling an exception plan)."""
    with _db() as conn:
        _require_one(conn, "SELECT id, name, enabled FROM monitoring_collection_plans WHERE id = ?", (plan_id,), "Collection plan not found")
        collectors = _visible_enabled_collector_ids(conn, _user)
    if not collectors:
        raise HTTPException(status_code=409, detail="No enabled collector is available")
    results: list[dict[str, Any]] = []
    try:
        _republish_collectors(collectors, _user, stop_on_error=True, results=results)
    except HTTPException as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": "PLAN_APPLY_FAILED", "plan_id": plan_id, "collector_results": results, "cause": exc.detail}) from exc
    _audit(_user, "MONITORING_PLAN_APPLIED", f"Applied monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"plan_id": plan_id, "collector_count": len(results), "status": "APPLIED"})
    return {"plan_id": plan_id, "status": "APPLIED", "collectors": results}

@router.delete("/collection-plans/{plan_id}")
def delete_monitoring_plan(plan_id: str, _user=require_role("Operator")):
    """Delete a plan and recompile collectors so affected devices fall back to baseline immediately."""
    with _db() as conn:
        try:
            plan = _require_one(conn, "SELECT id, name FROM monitoring_collection_plans WHERE id = ?", (plan_id,), "Collection plan not found")
            if _is_canonical_plan(plan):
                raise HTTPException(status_code=409, detail="The canonical SNMP baseline plan cannot be deleted")
            removed = conn.execute("DELETE FROM monitoring_collection_assignments WHERE source_type = ? AND source_plan_id = ?", ("PLAN", plan_id)).rowcount
            conn.execute("DELETE FROM monitoring_collection_plans WHERE id = ?", (plan_id,))
            conn.commit()
            collectors = _visible_enabled_collector_ids(conn, _user)
        except HTTPException:
            conn.rollback(); raise
        except Exception as exc:
            conn.rollback(); raise HTTPException(status_code=409, detail=f"Collection plan deletion failed: {exc}") from exc
    republish_results, republish_error = _republish_collectors(collectors, _user, stop_on_error=False, label=plan_id)
    _audit(_user, "MONITORING_PLAN_DELETED", f"Deleted monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"name": plan.get("name", ""), "removed_assignment_count": removed or 0, "republished_collectors": len(republish_results)})
    return {"id": plan_id, "deleted": True, "removed_assignment_count": removed or 0, "collectors": republish_results, **({"republish_error": republish_error} if republish_error else {})}

@router.get("/assignments")
def list_assignments(collector_id: str | None = Query(default=None), asset_id: str | None = Query(default=None), _user=require_role("Viewer")):
    with _db() as conn:
        clauses, params = _scoped_clauses(conn, _user, "d")
        if collector_id: clauses.append("a.collector_id = ?"); params.append(collector_id)
        if asset_id: clauses.append("(a.asset_id = ? OR d.id = ?)"); params.extend([asset_id, asset_id])
        rows = conn.execute(f"SELECT a.* FROM monitoring_collection_assignments a JOIN devices d ON COALESCE(NULLIF(d.asset_id, ''), d.id) = a.asset_id WHERE {' AND '.join(clauses)} ORDER BY a.asset_id, a.module_variant_id", tuple(params)).fetchall()
        return {"items": [_dict(r) for r in rows]}

@router.get("/devices/{device_id}/assignments")
def device_assignments(device_id: str, _user=require_role("Viewer")):
    resolved = _assert_asset_visible(device_id, _user)
    return list_assignments(collector_id=None, asset_id=str((resolved or {}).get("resolved_asset_id") or device_id), _user=_user)

@router.get("/devices/{device_id}/snmp-discovery")
def device_snmp_discovery(device_id: str, _user=require_role("Viewer")):
    """Return device identity and native Python SNMP hardware discovery status."""
    _assert_asset_visible(device_id, _user)
    with _db() as conn:
        device = _require_one(conn, "SELECT id, asset_id, vendor, platform, model, version FROM devices WHERE id = ? OR NULLIF(asset_id, '') = ?", (device_id, device_id), "Device not found")
        resolved_id = str(device.get("id") or device_id)
        runs, active_sensors, comp_classes = [], 0, []
        try:
            for r in conn.execute("SELECT component_class, source_type, status, coverage_complete, discovered_count, reason_code, started_at, finished_at FROM snmp_hardware_discovery_runs WHERE device_id = ? ORDER BY finished_at DESC NULLS LAST, started_at DESC LIMIT 20", (resolved_id,)).fetchall():
                it = _dict(r)
                runs.append({"component_class": str(it.get("component_class") or ""), "source_type": str(it.get("source_type") or ""), "status": str(it.get("status") or ""), "coverage_complete": bool(it.get("coverage_complete")), "discovered_count": int(it.get("discovered_count") or 0), "reason_code": str(it.get("reason_code") or ""), "started_at": _valid_scrape_timestamp(it.get("started_at")), "finished_at": _valid_scrape_timestamp(it.get("finished_at"))})
        except Exception: _safe_rollback(conn)
        try:
            for r in conn.execute("SELECT component_class, COUNT(*) AS count FROM snmp_hardware_sensors WHERE device_id = ? AND COALESCE(lifecycle_status, 'active') = 'active' GROUP BY component_class ORDER BY component_class", (resolved_id,)).fetchall():
                it = _dict(r); active_sensors += int(it.get("count") or 0)
                if it.get("component_class"): comp_classes.append(str(it["component_class"]))
        except Exception: _safe_rollback(conn)
        if runs:
            statuses = {i["status"].lower() for i in runs}
            status, reason = next(
                ((s, m) for k, s, m in (
                    ("success", "discovered", "Hardware discovery is managed by the local Python SNMP poller"),
                    ("partial", "partial", "Hardware discovery partially succeeded on the local Python SNMP poller"),
                    ("failed", "failed", "Latest local Python SNMP hardware discovery run failed"),
                ) if k in statuses),
                ("not_supported", "No matching hardware sensors were discovered for this device"),
            )
        elif active_sensors > 0:
            status, reason = "discovered", "Active hardware sensors are polled by the local Python SNMP poller"
        else:
            status, reason = "not_run", "Hardware discovery has not run yet on the local Python SNMP poller"
        return {"device_id": resolved_id, "status": status, "engine": "nexora_python_snmp_poller", "reason": reason, "identity": {k: device.get(k) or "" for k in ("vendor", "platform", "model", "version")}, "hardware_discovery": {"last_run_at": runs[0]["finished_at"] if runs else None, "active_sensor_count": active_sensors, "component_classes": comp_classes, "runs": runs}, "metrics": {}, "interface": {}, "exporter_module": {}}

@router.post("/devices/{device_id}/preview-assignments")
def preview_device_assignments(device_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        try:
            dev_item = _require_one(conn, "SELECT * FROM devices WHERE id = ? OR NULLIF(asset_id, '') = ?", (device_id, device_id), "Device not found")
            _assert_asset_visible(device_id, _user)
            resolved_id = str(dev_item.get("id") or "")
            resolved_asset = str(dev_item.get("asset_id") or resolved_id)
            target_cid = str(dev_item.get("collector_id") or PRIMARY_LOCAL_COLLECTOR_ID)
            inputs = _coerce_compile_inputs(_load_compile_inputs(conn, target_cid, _user))
            dev_rows = [dict(i) for i in inputs.snmp_devices if str(i.get("id") or "") == resolved_id or str(i.get("asset_id") or "") == resolved_asset] or [dev_item]
            dev_rows[0].setdefault("collector_id", target_cid)
            return {"device_id": device_id, "items": build_assignments(dev_rows, inputs.plans, inputs.modules, inputs.variants, inputs.collectors, credential_aliases=inputs.credential_aliases)}
        except CompileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
def _apply_resolved_snmpv3(item: dict[str, Any], snmp: Mapping[str, Any]) -> None:
    """Overlay a resolved (Vault-aware) SNMPv3 profile onto a compiler credential."""
    for field in ("username", "security_level", "auth_protocol", "auth_password", "priv_protocol", "priv_password", "context_name"):
        if snmp.get(field) not in (None, ""):
            item[field] = str(snmp[field])
    if item.get("auth_password"):
        item["password"] = item["auth_password"]
def _sync_compile_skip_alerts(collector_id: str, skipped_devices: list[dict[str, str]]) -> None:
    """Review #38: raise one alert per skipped device and close resolved ones."""
    try: from services.background_monitor_service import _db_quick, set_alert_state
    except Exception: return
    prefix = f"collector_target_skipped:{collector_id}:"
    current = {prefix + key: it for it in (skipped_devices or []) if (key := str(it.get("device_id") or it.get("asset_id") or it.get("hostname") or "").strip())}
    for dedupe_key, it in current.items():
        try:
            label = it.get("hostname") or it.get("asset_id") or it.get("device_id")
            set_alert_state(dedupe_key, True, "major", "Collector Target Skipped", f"{label} 的采集配置无效，已从采集器 {collector_id} 的下发目标中跳过：{str(it.get('error') or '')[:300]}", str(it.get("device_id") or ""), status="active", source="monitoring_compiler")
        except Exception as exc:
            logger.warning("[CollectorCompile] Could not raise skipped-target alert %s (%s)", dedupe_key, type(exc).__name__)
    try: open_rows = _db_quick("SELECT dedupe_key, device_id FROM alert_events WHERE resolved_at IS NULL AND dedupe_key LIKE ?", (prefix + "%",), fetchall=True) or []
    except Exception: open_rows = []
    for row in open_rows:
        dedupe_key = str(row["dedupe_key"] or "")
        if not dedupe_key.startswith(prefix) or dedupe_key in current: continue
        try: set_alert_state(dedupe_key, False, "major", "Collector Target Skipped", f"采集器 {collector_id} 已重新为该设备生成采集目标", str(row["device_id"] or ""), status="resolved", notify=False, source="monitoring_compiler")
        except Exception as exc: logger.warning("[CollectorCompile] Could not resolve skipped-target alert %s (%s)", dedupe_key, type(exc).__name__)
def _load_snmp_credentials(conn) -> list[dict[str, Any]]:
    def _unpack(row: Any, with_v3: bool) -> dict[str, Any]:
        it = _dict(row)
        it["community"] = decrypt_credential(it.pop("snmp_community", "") or "") or ""
        it["password"] = decrypt_credential(it.pop("encrypted_password", "") or "") or ""
        for dst, src, dflt in (("auth_protocol", "snmp_auth_protocol", "SHA"), ("security_level", "snmp_security_level", "authPriv"), ("priv_protocol", "snmp_priv_protocol", "AES"), ("context_name", "snmp_context_name", "")):
            it[dst] = (it.pop(src, dflt) or dflt) if with_v3 else dflt
        it["priv_password"] = (decrypt_credential(it.pop("snmp_priv_password", "") or "") or "") if with_v3 else ""
        it["auth_password"] = (decrypt_credential(it.pop("snmp_auth_password", "") or "") or "") if with_v3 else ""
        if it["auth_password"]: it["password"] = it["auth_password"]
        return it
    for sql, with_v3 in (
        ("SELECT id, credential_type, username, snmp_community, encrypted_password, snmp_security_level, snmp_auth_protocol, snmp_auth_password, snmp_priv_protocol, snmp_priv_password, snmp_context_name FROM credentials WHERE LOWER(COALESCE(credential_type, '')) LIKE 'snmp%'", True),
        ("SELECT id, credential_type, username, snmp_community, encrypted_password FROM credentials WHERE LOWER(COALESCE(credential_type, '')) LIKE 'snmp%'", False),
    ):
        try:
            return [_unpack(r, with_v3) for r in conn.execute(sql).fetchall()]
        except Exception:
            conn.rollback()
    return []
def _load_compile_inputs(conn, collector_id: str, user: Any = None) -> CompileInputs:
    del user
    collector_record = _dict(conn.execute("SELECT id, site_id, collector_type, enabled FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()) or {"id": collector_id, "site_id": ""}
    is_primary, collector_site_id = str(collector_id or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID, str(collector_record.get("site_id") or "").strip()
    devices = [_dict(r) for r in conn.execute(f"SELECT d.*, COALESCE(profile.verification_status, '') AS snmp_profile_verification_status, {_SITE_NAME_SQL} AS site_name FROM devices d LEFT JOIN snmp_metric_profiles profile ON profile.id = d.snmp_metric_profile_id {_SITE_JOIN_SQL} WHERE d.status IS NULL OR LOWER(d.status) IN ('online', 'offline')").fetchall()]
    linked_asset_ids = {str(d.get("asset_id") or "").strip() for d in devices if str(d.get("asset_id") or "").strip()}
    dumb_sql = (
        "SELECT pa.id, pa.id AS asset_id, pa.hostname, pa.management_ip AS ip_address, "
        "COALESCE(pa.vendor, '') AS vendor, COALESCE(pa.model, '') AS model, "
        "COALESCE(pa.device_category, '') AS device_category, "
        "CASE WHEN LOWER(COALESCE(pa.device_category, '')) IN ('nvr', 'dvr', 'ups', 'esxi', 'synology', 'nas', 'storage') "
        "THEN LOWER(pa.device_category) ELSE 'snmp_hardware' END AS platform, "
        "'dumb_device' AS role, 'online' AS status, "
        "COALESCE(pa.snmp_credential_id, '') AS snmp_credential_id, "
        "COALESCE(pa.snmp_community, '') AS snmp_community, "
        "COALESCE(pa.snmp_port, 161) AS snmp_port, "
        "COALESCE(pa.site_id, '') AS site_id, "
        "COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), '') AS site_name, "
        "'tenant-default' AS tenant_id, '' AS snmp_profile_verification_status "
        "FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id "
        "WHERE pa.asset_type = 'dumb_device' "
        "AND LOWER(COALESCE(pa.connection_method, '')) = 'snmp_only' "
        "AND COALESCE(pa.management_ip, '') <> '' "
        "AND (pa.status IS NULL OR LOWER(pa.status) IN ('active', 'in_production', 'online', 'offline'))"
    )
    try:
        for row in conn.execute(dumb_sql).fetchall():
            it = _dict(row)
            if str(it.get("asset_id") or "").strip() not in linked_asset_ids:
                devices.append(it)
    except Exception as exc:
        conn.rollback()
        logger.warning("[CollectorCompile] Failed to query snmp_only dumb_device targets: %s", exc, exc_info=True)
    _attach_device_tag_ids(conn, devices)
    servers: list[dict[str, Any]] = []
    if is_primary or collector_site_id:
        pa_clause, dev_clause = ("", "") if is_primary else (" AND pa.site_id = ?", " AND (NULLIF(d.site_id, '') = ? OR NULLIF(d.site, '') = ?)")
        server_sql = f"SELECT pa.id, 'server' AS asset_type, pa.management_ip, pa.hostname, pa.platform, pa.status, COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), '') AS site_name, pa.site_id, 'tenant-default' AS tenant_id FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.asset_type = 'server' AND (pa.status IS NULL OR pa.status IN ('active', 'in_production', 'online')){pa_clause} UNION SELECT COALESCE(NULLIF(d.asset_id, ''), d.id) AS id, 'server' AS asset_type, d.ip_address AS management_ip, d.hostname, d.platform, d.status, {_SITE_NAME_SQL} AS site_name, d.site_id, COALESCE(d.tenant_id, 'tenant-default') AS tenant_id FROM devices d {_SITE_JOIN_SQL} WHERE (d.role = 'server' OR LOWER(COALESCE(d.device_category, '')) LIKE ? OR LOWER(COALESCE(d.platform, '')) IN ('linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows', 'windows_server')) AND (d.status IS NULL OR LOWER(d.status) IN ('online', 'offline', 'active')){dev_clause}"
        server_params = ("%server%",) if is_primary else (collector_site_id, "%server%", collector_site_id, collector_site_id)
        try: servers = [_dict(r) for r in conn.execute(server_sql, server_params).fetchall()]
        except Exception as exc:
            conn.rollback(); logger.warning("[CollectorCompile] Failed to query server targets: %s", exc, exc_info=True)
            raise CompileError(f"SERVER_INPUT_QUERY_FAILED: {type(exc).__name__}") from exc
    iface_sql = "SELECT COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') AS tenant_id, COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id, i.if_index, i.interface_name, i.interface_role, i.utilization_warn_pct, i.utilization_high_pct, i.utilization_critical_pct FROM interfaces i JOIN devices d ON d.id = i.device_id WHERE (d.status IS NULL OR LOWER(d.status) IN ('online', 'offline'))" + ("" if is_primary or not collector_site_id else " AND (NULLIF(d.site_id, '') = ? OR NULLIF(d.site, '') = ?)")
    try: interface_profiles = [_dict(r) for r in conn.execute(iface_sql, () if is_primary or not collector_site_id else (collector_site_id, collector_site_id)).fetchall()]
    except Exception as exc:
        conn.rollback(); logger.warning("[CollectorCompile] Failed to query interface profiles: %s", exc)
        raise CompileError(f"INTERFACE_PROFILE_QUERY_FAILED: {type(exc).__name__}") from exc
    modules, variants = [_dict(r) for r in conn.execute("SELECT * FROM snmp_modules WHERE enabled = 1").fetchall()], [_dict(r) for r in conn.execute("SELECT * FROM snmp_module_variants WHERE enabled = 1").fetchall()]
    collectors, plans = [_dict(r) for r in conn.execute("SELECT * FROM monitoring_collectors WHERE enabled = 1").fetchall()], [_dict(r) for r in conn.execute("SELECT * FROM monitoring_collection_plans WHERE enabled = 1").fetchall()]
    credentials = _load_snmp_credentials(conn)
    aliases, cred_by_id = {str(i["id"]): opaque_auth_alias(str(i["id"])) for i in credentials if i.get("id")}, {str(i.get("id") or ""): i for i in credentials}
    snmp_devices, missing_creds = [], []
    for device in devices:
        is_server_dev = str(device.get("role") or "").lower() == "server" or "server" in str(device.get("device_category") or "").lower()
        if is_server_dev:
            # Allow agentless SNMP-capable servers/appliances (ESXi, Synology NAS, NVR, storage)
            # into SNMP collection whenever explicit SNMP credentials are configured.
            has_explicit_snmp = bool(str(device.get("snmp_credential_id") or "").strip() or str(device.get("snmp_community") or "").strip())
            if not has_explicit_snmp or device.get("snmp_collection_enabled") is False:
                continue
        if not (explicit_cid := str(device.get("collector_id") or "").strip()):
            if is_primary: device["collector_id"] = PRIMARY_LOCAL_COLLECTOR_ID
            elif collector_site_id and collector_site_id in ({str(device.get("site_id") or "").strip(), str(device.get("site") or "").strip()} - {""}): device["collector_id"] = collector_id
            else: continue
        elif explicit_cid != collector_id: continue
        try:
            resolved_snmp = (resolve_collector_credentials(device) or {}).get("snmp") or {}
            if resolved_server := str(resolved_snmp.get("server") or "").strip(): device["snmp_target_address"] = resolved_server
            resolved_is_v3, credential_id, resolved_comm = str(resolved_snmp.get("version") or "").strip() == "3" and bool(resolved_snmp.get("configured")), str(device.get("snmp_credential_id") or ""), str(resolved_snmp.get("community") or "")
            if not credential_id and (resolved_is_v3 or resolved_comm):
                credential_id = f"{'inline-snmpv3-' if resolved_is_v3 else 'inline-snmp-'}{opaque_auth_alias(str(device.get('asset_id') or device.get('id') or ''))}"
                device["snmp_credential_id"] = credential_id
                inline = {"id": credential_id, "credential_type": "snmpv3" if resolved_is_v3 else "snmpv2", "community": "" if resolved_is_v3 else resolved_comm}
                if resolved_is_v3: _apply_resolved_snmpv3(inline, resolved_snmp)
                credentials.append(inline); cred_by_id[credential_id] = inline; aliases[credential_id] = opaque_auth_alias(credential_id)
            if credential_id and (cred := cred_by_id.get(credential_id)):
                cred["community"] = resolved_comm or str(cred.get("community") or "")
                if resolved_is_v3: _apply_resolved_snmpv3(cred, resolved_snmp)
            if str(device.get("auth_alias") or aliases.get(credential_id) or "") or (credential_id and credential_id in aliases): snmp_devices.append(device)
            else: missing_creds.append(str(device.get("hostname") or device.get("ip_address") or device.get("id") or "unknown"))
        except Exception:
            pass
    if missing_creds:
        logger.warning("[CollectorCompile] Excluded %d online device(s) from SNMP collection because no SNMP credential/community is configured (examples: %s)", len(missing_creds), ", ".join(missing_creds[:5]))
    _attach_device_tag_ids(conn, snmp_devices)
    return CompileInputs(snmp_devices=snmp_devices, plans=plans, modules=modules, variants=variants, collectors=collectors, credentials=credentials, credential_aliases=aliases, servers=servers, interface_profiles=interface_profiles)
def _prune_collector_retention(conn, collector_id: str, store_root: Path, *, is_primary_local: bool, latest_version: int | None = None) -> dict[str, int]:
    """Prune old artifact version dirs, temp leftovers, and stale DB target snapshots."""
    keep_count = _artifact_retention_count()
    protected: set[int] = {int(latest_version)} if latest_version is not None and int(latest_version) > 0 else set()
    try:
        for sql in ("SELECT MAX(config_version) AS v FROM monitoring_config_versions WHERE collector_id = ? AND status = 'APPLIED'", "SELECT MAX(config_version) AS v FROM monitoring_config_versions WHERE collector_id = ?"):
            if (row := conn.execute(sql, (collector_id,)).fetchone()) and _dict(row).get("v"): protected.add(int(_dict(row)["v"]))
        for row in conn.execute("SELECT DISTINCT config_version FROM monitoring_target_snapshots WHERE collector_id = ? AND is_last_known_good = 1", (collector_id,)).fetchall():
            if ver := _dict(row).get("config_version"): protected.add(int(ver))
        store = CollectorArtifactStore(store_root, create_runtime_dir=is_primary_local)
        for reader in (store.current_version, store.previous_version):
            try:
                if (ver := reader()) is not None and ver > 0: protected.add(ver)
            except ArtifactStoreError: pass
        fs_stats = store.prune(keep_count=keep_count, protected_versions=protected)
        tables = (("monitoring_target_snapshots", " AND is_last_known_good = 0"), ("monitoring_collection_assignment_versions", ""))
        ver_lists = [[int(_dict(r)["config_version"]) for r in conn.execute(f"SELECT DISTINCT config_version FROM {t} WHERE collector_id = ? ORDER BY config_version DESC", (collector_id,)).fetchall() if _dict(r).get("config_version") is not None] for t, _ in tables]
        keep_db = sorted(set(sorted({v for vl in ver_lists for v in vl}, reverse=True)[:keep_count]) | protected)
        pruned = [0, 0]
        for idx, ((tbl, extra), vl) in enumerate(zip(tables, ver_lists)):
            if vl:
                sql = f"DELETE FROM {tbl} WHERE collector_id = ?{extra}" + (f" AND config_version NOT IN ({','.join('?' for _ in keep_db)})" if keep_db else "")
                cur = conn.execute(sql, (collector_id, *keep_db) if keep_db else (collector_id,))
                pruned[idx] = max(0, int(getattr(cur, "rowcount", 0) or 0))
        if any(ver_lists): conn.commit()
        return {**fs_stats, "pruned_snapshots": pruned[0], "pruned_assignment_versions": pruned[1]}
    except Exception:
        _safe_rollback(conn); logger.warning("[CollectorGC] Retention pruning failed for collector %s", collector_id, exc_info=True)
        return {"pruned_versions": 0, "pruned_temps": 0, "pruned_legacy": 0, "pruned_snapshots": 0, "pruned_assignment_versions": 0}

@router.post("/collectors/{collector_id}/compile")
def compile_collector(collector_id: str, body: CompileRequest | None = None, _user=require_role("Operator")):
    compile_started, compile_succeeded, assignment_count = time.perf_counter(), False, 0
    conn = get_db_connection()
    try:
        collector_item, _ = _require_collector(conn, collector_id, _user, mutate=True)
        collector_enabled, is_primary = _collector_is_enabled(collector_item.get("enabled")), _is_primary_local_collector(collector_item)
        inputs = _coerce_compile_inputs(_load_compile_inputs(conn, collector_id, _user))
        skipped_devices: list[dict[str, str]] = []
        if collector_enabled:
            assignments, skipped_devices = build_assignments_isolated(inputs.snmp_devices, inputs.plans, inputs.modules, inputs.variants, inputs.collectors, credential_aliases=inputs.credential_aliases)
            if skipped_devices:
                logger.warning("[CollectorCompile] Skipped %d device(s) with invalid collection settings for collector %s (examples: %s)", len(skipped_devices), collector_id, ", ".join(f"{i['asset_id'] or i['hostname']}={i['error']}" for i in skipped_devices[:5]))
            _sync_compile_skip_alerts(collector_id, skipped_devices)
        elif is_primary:
            assignments = []
        else:
            raise HTTPException(status_code=409, detail="Disabled non-primary collectors cannot be compiled")
        assignment_count = len(assignments)
        if validation_errors := validate_assignments(assignments):
            raise HTTPException(status_code=422, detail={"code": "COMPILE_FAILED", "errors": validation_errors})
        version_row = conn.execute("SELECT COALESCE(MAX(config_version), 0) AS version FROM monitoring_config_versions WHERE collector_id = ?", (collector_id,)).fetchone()
        requested = body.config_version if body else None
        version = int(requested or ((version_row["version"] if version_row else 0) or 0) + 1)
        used_creds = {str(i.get("credential_id") or "") for i in assignments}
        collector_root = collector_artifact_root(_artifact_base_root(), collector_id)
        compile_kwargs = dict(collector_id=collector_id, config_version=version, credentials=[i for i in inputs.credentials if str(i.get("id") or "") in used_creds], modules=inputs.modules, variants=inputs.variants, servers=inputs.servers if collector_enabled else [], interface_profiles=inputs.interface_profiles)
        artifact = compile_artifact(assignments, output_root=None, **compile_kwargs)
        validate_artifact(artifact)
        manifest = artifact["manifest"]
        latest_same = conn.execute("SELECT config_version, status, artifact_path, manifest_json, checksum FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC LIMIT 1", (collector_id,)).fetchone()
        reusable = False
        if not requested and latest_same and str(latest_same["checksum"] or "") == str(manifest.get("checksum") or ""):
            try:
                if not latest_same["artifact_path"]: raise CompileError("ARTIFACT_NOT_FOUND")
                src_m = validate_artifact(str(latest_same["artifact_path"]))["manifest"]
                reusable = src_m.get("collector_id") == collector_id and int(src_m.get("config_version") or 0) == int(latest_same["config_version"]) and src_m.get("checksum") == manifest.get("checksum")
            except (CompileError, OSError, ValueError, TypeError):
                reusable = False
        if reusable:
            compile_succeeded = True
            already_applied = str(latest_same["status"] or "").upper() == "APPLIED" and collector_artifact_is_current(str(latest_same["artifact_path"]), config_version=int(latest_same["config_version"]), checksum=str(latest_same["checksum"]), require_runtime=is_primary)
            return {"status": "UNCHANGED", "collector_id": collector_id, "config_version": int(latest_same["config_version"]), "assignment_count": assignment_count, "manifest": _parse_json(latest_same["manifest_json"], manifest), "artifact_path": latest_same["artifact_path"] or "", "already_applied": already_applied, "skipped_devices": skipped_devices}
        artifact = compile_artifact(assignments, output_root=collector_root, use_version_subdir=True, **compile_kwargs)
        validate_artifact(artifact)
        manifest, now, config_id = artifact["manifest"], _now(), f"config-{uuid.uuid4().hex[:16]}"
        conn.execute("UPDATE monitoring_collection_assignments SET enabled = 0, updated_at = ? WHERE collector_id = ?", (now, collector_id))
        for a in assignments:
            _upsert_assignment(conn, collector_id, a, aid=a["id"], enabled=1, version=version, now=now)
            conn.execute("INSERT INTO monitoring_collection_assignment_versions (collector_id, config_version, assignment_id, asset_id, module_variant_id, credential_id, auth_alias, interval_seconds, scrape_timeout_seconds, enabled, source_type, source_plan_id, assignment_hash, compiled_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?) ON CONFLICT (collector_id, config_version, assignment_id) DO UPDATE SET asset_id = excluded.asset_id, module_variant_id = excluded.module_variant_id, credential_id = excluded.credential_id, auth_alias = excluded.auth_alias, interval_seconds = excluded.interval_seconds, scrape_timeout_seconds = excluded.scrape_timeout_seconds, enabled = excluded.enabled, source_type = excluded.source_type, source_plan_id = excluded.source_plan_id, assignment_hash = excluded.assignment_hash, compiled_at = excluded.compiled_at", (collector_id, version, a["id"], a["asset_id"], a["module_variant_id"], a.get("credential_id", ""), a.get("auth_alias", ""), a["interval_seconds"], a["scrape_timeout_seconds"], a["source_type"], a["source_plan_id"], a["assignment_hash"], now))
        conn.execute("INSERT INTO monitoring_target_snapshots (id, collector_id, config_version, snapshot_json, checksum, is_last_known_good, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)", (f"snapshot-{uuid.uuid4().hex[:16]}", collector_id, version, json.dumps(artifact["snapshot"], ensure_ascii=False, sort_keys=True), manifest["checksum"], now))
        conn.execute("INSERT INTO monitoring_config_versions (id, collector_id, config_version, status, artifact_path, manifest_json, checksum, created_at) VALUES (?, ?, ?, 'COMPILED', ?, ?, ?, ?)", (config_id, collector_id, version, artifact.get("artifact_path") or "", json.dumps(manifest, ensure_ascii=False), manifest["checksum"], now))
        conn.execute("UPDATE monitoring_collectors SET last_config_version = ?, last_config_status = 'COMPILED', updated_at = ? WHERE id = ?", (version, now, collector_id))
        conn.commit()
        _prune_collector_retention(conn, collector_id, collector_root, is_primary_local=is_primary, latest_version=version)
        compile_succeeded = True
        _audit(_user, "MONITORING_CONFIG_COMPILED", f"Compiled monitoring config {collector_id} v{version}", target_type="monitoring_config", target_id=f"{collector_id}:{version}", details={"collector_id": collector_id, "config_version": version, "assignment_count": len(assignments), "duration_ms": round((time.perf_counter() - compile_started) * 1000, 2), "status": "COMPILED", "skipped_device_count": len(skipped_devices)})
        return {"status": "COMPILED", "collector_id": collector_id, "config_version": version, "assignment_count": len(assignments), "manifest": manifest, "artifact_path": artifact.get("artifact_path"), "skipped_devices": skipped_devices}
    except HTTPException: raise
    except CompileError as exc: conn.rollback(); raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc: conn.rollback(); raise HTTPException(status_code=500, detail=f"Config compile failed: {exc}") from exc
    finally:
        metrics_registry.record_monitoring_compile(success=compile_succeeded, assignment_count=assignment_count); conn.close()

@router.post("/collectors/{collector_id}/rollback")
def rollback_collector(collector_id: str, _user=require_role("Operator")):
    with _collector_mutation_lock(collector_id):
        with _db() as conn:
            collector_item, _ = _require_collector(conn, collector_id, _user, cols="id, site_id, enabled, collector_type", mutate=True)
            is_primary = _is_primary_local_collector(collector_item)
            rows = conn.execute("SELECT config_version, artifact_path FROM monitoring_config_versions WHERE collector_id = ? AND status IN ('APPLIED', 'COMPILED') ORDER BY config_version DESC LIMIT 2", (collector_id,)).fetchall()
            if len(rows) < 2: raise HTTPException(status_code=409, detail="No previous collector configuration is available")
            current_version, target = int(rows[0]["config_version"]), int(rows[1]["config_version"])
            art_path, tgt_path = str(rows[0]["artifact_path"] or ""), str(rows[1]["artifact_path"] or "")
            if not (art_path and tgt_path): raise HTTPException(status_code=409, detail="COLLECTOR_ARTIFACT_MISSING_RECOMPILE_REQUIRED")
        try: CollectorArtifactStore(store_root_for_artifact(art_path), create_runtime_dir=is_primary).rollback(sync_runtime=is_primary, expected_version=target)
        except ArtifactStoreError as exc: raise HTTPException(status_code=409, detail=str(exc)) from exc
        reload_status = _reload_primary_runtime(target) if is_primary else {"snmp_exporter": None, "vmagent": None}
        exporter_reload, vmagent_reload = reload_status["snmp_exporter"], reload_status["vmagent"]
        now = _now()
        with _db() as conn:
            latest_rows = conn.execute("SELECT config_version FROM monitoring_config_versions WHERE collector_id = ? AND status IN ('APPLIED', 'COMPILED') ORDER BY config_version DESC LIMIT 2", (collector_id,)).fetchall()
            if len(latest_rows) < 2 or int(latest_rows[0]["config_version"]) != current_version or int(latest_rows[1]["config_version"]) != target:
                conn.rollback(); raise HTTPException(status_code=409, detail="COLLECTOR_VERSION_CHANGED_CONCURRENTLY")
            conn.execute("UPDATE monitoring_config_versions SET status = 'ROLLED_BACK', rolled_back_at = ? WHERE collector_id = ? AND config_version > ?", (now, collector_id, target))
            conn.execute("UPDATE monitoring_config_versions SET status = 'APPLIED', applied_at = ? WHERE collector_id = ? AND config_version = ?", (now, collector_id, target))
            conn.execute("UPDATE monitoring_target_snapshots SET is_last_known_good = CASE WHEN config_version = ? THEN 1 ELSE 0 END WHERE collector_id = ?", (target, collector_id))
            ver_rows = conn.execute("SELECT assignment_id, asset_id, module_variant_id, credential_id, auth_alias, interval_seconds, scrape_timeout_seconds, enabled, source_type, source_plan_id, assignment_hash FROM monitoring_collection_assignment_versions WHERE collector_id = ? AND config_version = ?", (collector_id, target)).fetchall()
            assignments_restored = bool(ver_rows)
            if assignments_restored:
                conn.execute("UPDATE monitoring_collection_assignments SET enabled = 0, updated_at = ? WHERE collector_id = ?", (now, collector_id))
                for vr in ver_rows:
                    v = _dict(vr)
                    _upsert_assignment(conn, collector_id, v, aid=v["assignment_id"], enabled=v["enabled"], version=target, now=now, full_update=True)
            conn.execute("UPDATE monitoring_collectors SET last_config_version = ?, last_config_status = 'ROLLED_BACK', updated_at = ? WHERE id = ?", (target, now, collector_id))
            conn.commit()
    _audit(_user, "MONITORING_CONFIG_ROLLED_BACK", f"Rolled back monitoring config {collector_id} to v{target}", target_type="monitoring_config", target_id=f"{collector_id}:{target}", details={"collector_id": collector_id, "config_version": target, "status": "ROLLED_BACK", "assignments_restored": assignments_restored, "restored_assignment_count": len(ver_rows), "snmp_exporter_reload": exporter_reload, "vmagent_reload": vmagent_reload})
    return {"status": "ROLLED_BACK", "collector_id": collector_id, "config_version": target, "assignments_restored": assignments_restored, "restored_assignment_count": len(ver_rows), "snmp_exporter_reload": exporter_reload, "vmagent_reload": vmagent_reload, "reload_status": reload_status}

@router.get("/collectors/{collector_id}/configs")
def list_collector_configs(collector_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        _require_collector(conn, collector_id, _user, cols="id, site_id, collector_type")
        result = []
        for row in conn.execute("SELECT id, collector_id, config_version, status, artifact_path, manifest_json, checksum, error_code, error_message, created_at, applied_at, rolled_back_at FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC", (collector_id,)).fetchall():
            item = _dict(row)
            item["manifest"] = _parse_json(item.pop("manifest_json", "{}"), {})
            result.append(item)
        return {"items": result}

@router.get("/collectors/{collector_id}/snapshot")
def collector_target_snapshot(collector_id: str, _user=require_role("Viewer")):
    with _db() as conn:
        _require_collector(conn, collector_id, _user, cols="id, site_id, collector_type")
        item = _require_one(conn, "SELECT collector_id, config_version, snapshot_json, checksum, is_last_known_good, created_at FROM monitoring_target_snapshots WHERE collector_id = ? ORDER BY is_last_known_good DESC, config_version DESC LIMIT 1", (collector_id,), "Collector target snapshot not found")
        item["targets"] = _parse_json(item.pop("snapshot_json", "[]"), [])
        return item

@router.post("/collectors/{collector_id}/publish")
def publish_collector(collector_id: str, _user=require_role("Operator")):
    with _collector_mutation_lock(collector_id):
        with _db() as check_conn:
            collector_item, _ = _require_collector(check_conn, collector_id, _user, cols="id, site_id, enabled, collector_type", mutate=True)
        is_primary = _is_primary_local_collector(collector_item)
        if not _collector_is_enabled(collector_item.get("enabled")):
            if not is_primary: raise HTTPException(status_code=409, detail="Disabled non-primary collectors cannot be published")
            compile_collector(collector_id, _user=_user)
        with _db() as conn:
            latest = conn.execute("SELECT config_version, artifact_path, status FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC LIMIT 1", (collector_id,)).fetchone()
            if not latest: raise HTTPException(status_code=409, detail="Compile a collector configuration before publishing")
            if str((latest.get("status") if hasattr(latest, "get") else latest[2]) or "").upper() == "ROLLED_BACK":
                raise HTTPException(status_code=409, detail="LATEST_VERSION_ROLLED_BACK: compile a new version before publishing")
            version, art_path = int(latest["config_version"]), str((latest.get("artifact_path") if hasattr(latest, "get") else latest[1]) or "")
            if not art_path: raise HTTPException(status_code=409, detail="COLLECTOR_ARTIFACT_MISSING_RECOMPILE_REQUIRED")
        store_root = store_root_for_artifact(art_path)
        try:
            store = CollectorArtifactStore(store_root, create_runtime_dir=is_primary)
            store.publish(art_path, config_version=version, runtime_status="RELOAD_PENDING" if is_primary else "APPLIED", sync_runtime=is_primary)
        except ArtifactStoreError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if is_primary:
            reload_status = _reload_primary_runtime(version)
            store.mark_runtime_applied(config_version=version)
        else:
            reload_status = {"snmp_exporter": None, "vmagent": None}
        exporter_reload, vmagent_reload = reload_status["snmp_exporter"], reload_status["vmagent"]
        now = _now()
        with _db() as conn:
            check_latest = conn.execute("SELECT config_version, status FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC LIMIT 1", (collector_id,)).fetchone()
            check_status = str((check_latest.get("status") if hasattr(check_latest, "get") else check_latest[1]) or "").upper() if check_latest else ""
            if not check_latest or int(check_latest["config_version"]) != version or check_status == "ROLLED_BACK":
                conn.rollback(); raise HTTPException(status_code=409, detail="COLLECTOR_VERSION_CHANGED_CONCURRENTLY")
            conn.execute("UPDATE monitoring_config_versions SET status = 'APPLIED', applied_at = ? WHERE collector_id = ? AND config_version = ?", (now, collector_id, version))
            conn.execute("UPDATE monitoring_target_snapshots SET is_last_known_good = CASE WHEN config_version = ? THEN 1 ELSE 0 END WHERE collector_id = ?", (version, collector_id))
            conn.execute("UPDATE monitoring_collectors SET last_config_status = 'APPLIED', last_config_version = ?, last_config_applied_at = ?, updated_at = ? WHERE id = ?", (version, now, now, collector_id))
            conn.commit()
            _prune_collector_retention(conn, collector_id, store_root, is_primary_local=is_primary, latest_version=version)
    _audit(_user, "MONITORING_CONFIG_PUBLISHED", f"Published monitoring config {collector_id} v{version}", target_type="monitoring_config", target_id=f"{collector_id}:{version}", details={"collector_id": collector_id, "config_version": version, "status": "APPLIED", "snmp_exporter_reload": exporter_reload, "vmagent_reload": vmagent_reload, "reload_status": reload_status})
    return {"status": "APPLIED", "collector_id": collector_id, "config_version": version, "snmp_exporter_reload": exporter_reload, "vmagent_reload": vmagent_reload, "reload_status": reload_status}
def _timed_metric_query(fn):
    started = time.perf_counter()
    try:
        result = fn()
        metrics_registry.record_monitoring_query((time.perf_counter() - started) * 1000, success=result.get("status", "success") != "error")
        return result
    except ValueError as exc:
        metrics_registry.record_monitoring_query((time.perf_counter() - started) * 1000, success=False)
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.get("/metrics/latest")
def metrics_latest(asset_id: str, metric_key: str, provider: str | None = Query(default=None), _user=require_role("Viewer")):
    _assert_asset_visible(asset_id, _user)
    return _timed_metric_query(lambda: provider_from_environment(mode=provider).latest(asset_id=asset_id, metric_key=metric_key))

@router.get("/metrics/range")
def metrics_range(asset_id: str, metric_key: str, hours: int = Query(default=24, ge=1, le=720), step_seconds: int = Query(default=60, ge=1, le=86400), provider: str | None = Query(default=None), _user=require_role("Viewer")):
    _assert_asset_visible(asset_id, _user)
    end = datetime.now(timezone.utc)
    return _timed_metric_query(lambda: provider_from_environment(mode=provider).range(query=metric_key, metric_key=metric_key, asset_id=asset_id, start=end - timedelta(hours=hours), end=end, step_seconds=step_seconds))

@router.get("/metrics/device")
def metrics_device(asset_id: str, metric_key: str = "cpu_usage_percent", provider: str | None = Query(default=None), _user=require_role("Viewer")):
    return metrics_latest(asset_id=asset_id, metric_key=metric_key, provider=provider if isinstance(provider, str) else None, _user=_user)

@router.get("/metrics/interface")
def metrics_interface(asset_id: str, metric_key: str = "interface_rx_bps", hours: int = Query(default=24, ge=1, le=720), provider: str | None = Query(default=None), _user=require_role("Viewer")):
    hours_val = hours if isinstance(hours, int) and not isinstance(hours, bool) else 24
    return metrics_range(asset_id=asset_id, metric_key=metric_key, hours=hours_val, provider=provider if isinstance(provider, str) else None, _user=_user)

@router.get("/metrics/availability")
def metrics_availability(asset_id: str, metric_key: str, provider: str | None = Query(default=None), window_seconds: int = Query(default=300, ge=1, le=86400), _user=require_role("Viewer")):
    _assert_asset_visible(asset_id, _user)
    try:
        return provider_from_environment(mode=provider).availability(asset_id=asset_id, metric_key=metric_key, window_seconds=window_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
def _classify_vmagent_scrape_error(last_error: Any) -> str:
    text = str(last_error or "").strip().lower()
    if not text:
        return "EXPORTER_ERROR"
    if "timeout" in text or "deadline exceeded" in text:
        return "SCRAPE_TIMEOUT"
    if any(t in text for t in ("auth", "community", "wrong digest", "usm", "unauthorized")):
        return "AUTH_FAILED"
    if any(t in text for t in ("connection refused", "no route", "unreachable", "lookup ", "i/o timeout")):
        return "NETWORK_UNREACHABLE"
    return "EXPORTER_ERROR"
def _vmagent_target_module(target: Mapping[str, Any]) -> str:
    for field, keys in (("discoveredLabels", ("nexora_module", "__param_module")), ("labels", ("__param_module", "nexora_module"))):
        mapping = target.get(field)
        if isinstance(mapping, Mapping):
            if mod := str(mapping.get(keys[0]) or mapping.get(keys[1]) or "").strip():
                return mod
    if scrape_url := str(target.get("scrapeUrl") or "").strip():
        try:
            vals = parse_qs(urlparse(scrape_url).query).get("module")
            if vals and vals[0]:
                return str(vals[0]).strip()
        except ValueError:
            pass
    return ""
def _valid_scrape_timestamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        return None if value.year <= 1 else value.isoformat()
    text = str(value or "").strip()
    if not text or text.startswith("0001-01-01"):
        return None
    try:
        return None if datetime.fromisoformat(text.replace("Z", "+00:00")).year <= 1 else text
    except ValueError:
        return None
def _load_hardware_collection_status(conn, device_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Summarize latest Python hardware poller/discovery status per device_id."""
    unique_ids = sorted({str(i or "").strip() for i in device_ids if str(i or "").strip()})
    if not unique_ids: return {}
    ph, status_map = ",".join("?" for _ in unique_ids), {}
    try:
        for row in conn.execute(f"SELECT device_id, MAX(last_sample_at) AS last_attempt_at, MAX(last_success) AS last_success_at, COUNT(*) FILTER (WHERE last_quality IS DISTINCT FROM 'good') AS failed_count, COUNT(*) AS sensor_count FROM snmp_hardware_sensors WHERE device_id IN ({ph}) AND COALESCE(lifecycle_status, 'active') = 'active' GROUP BY device_id", tuple(unique_ids)).fetchall():
            it = _dict(row)
            if dev_id := str(it.get("device_id") or ""):
                status_map[dev_id] = {"last_sample_at": it.get("last_success_at"), "last_success_at": it.get("last_success_at"), "last_attempt_at": it.get("last_attempt_at"), "failed_count": int(it.get("failed_count") or 0), "sensor_count": int(it.get("sensor_count") or 0)}
        for row in conn.execute(f"SELECT DISTINCT ON (device_id) device_id, status, reason_code, finished_at FROM snmp_hardware_discovery_runs WHERE device_id IN ({ph}) ORDER BY device_id, finished_at DESC NULLS LAST, started_at DESC", tuple(unique_ids)).fetchall():
            it = _dict(row)
            if dev_id := str(it.get("device_id") or ""):
                status_map.setdefault(dev_id, {}).update({"discovery_status": str(it.get("status") or "").lower(), "discovery_reason_code": str(it.get("reason_code") or ""), "discovery_finished_at": it.get("finished_at")})
    except Exception as exc:
        conn.rollback(); raise HTTPException(status_code=503, detail="HARDWARE_STATUS_UNAVAILABLE") from exc
    return status_map

@router.get("/collection-health")
def collection_health(collector_id: str | None = Query(default=None), _user=require_role("Viewer")):
    with _db() as conn:
        clauses, params = _scoped_clauses(conn, _user, "d")
        if collector_id: clauses.append("a.collector_id = ?"); params.append(collector_id)
        records = [_dict(r) for r in conn.execute(
            f"SELECT a.id, a.asset_id, a.collector_id, a.module_variant_id, a.interval_seconds, a.enabled, a.last_compiled_at, d.id AS device_id, d.status AS device_health, COALESCE(v.variant_key, '') AS variant_key, cs.status AS collection_status, cs.last_attempt_at, cs.last_success_at, cs.duration_ms, cs.consecutive_failures, cs.error_code FROM monitoring_collection_assignments a JOIN devices d ON COALESCE(NULLIF(d.asset_id, ''), d.id) = a.asset_id LEFT JOIN snmp_module_variants v ON v.id = a.module_variant_id LEFT JOIN LATERAL (SELECT status, last_attempt_at, last_success_at, duration_ms, consecutive_failures, error_code FROM device_collection_status WHERE device_id = d.id AND collector LIKE 'snmp_%' AND LOWER(COALESCE(status, '')) NOT IN ('skipped', 'unsupported') AND LOWER(COALESCE(error_code, '')) NOT IN ('librenms_interface_rule_unsupported', 'hardware_sampling_scheduled', 'snmp_collection_disabled') ORDER BY updated_at DESC LIMIT 1) cs ON TRUE WHERE {' AND '.join(clauses)} ORDER BY a.collector_id, a.asset_id, a.module_variant_id",
            tuple(params),
        ).fetchall()]
        vm_pair, vm_untyped = {}, {}
        if any(str(i.get("collector_id") or "") == PRIMARY_LOCAL_COLLECTOR_ID for i in records):
            vm_ok, active_targets = _fetch_vmagent_active_targets()
            if vm_ok:
                for target in active_targets:
                    labels = target.get("labels") if isinstance(target.get("labels"), Mapping) else {}
                    disc = target.get("discoveredLabels") if isinstance(target.get("discoveredLabels"), Mapping) else {}
                    if not (t_asset := str(labels.get("asset_id") or disc.get("nexora_asset_id") or "").strip()): continue
                    if mod_key := _vmagent_target_module(target): vm_pair[(t_asset, mod_key)] = target
                    else: vm_untyped.setdefault(t_asset, target)
        hw_map, items = _load_hardware_collection_status(conn, [str(i.get("device_id") or "") for i in records]), []
        for item in records:
            dev_id, v_key = str(item.pop("device_id", "") or ""), str(item.pop("variant_key", "") or "")
            raw_status, raw_error = str(item.pop("collection_status", "") or "").strip().lower(), str(item.pop("error_code", "") or "").strip()
            if raw_status in {"skipped", "unsupported"} or raw_error.lower() in _RETIRED_COLLECTION_ERROR_CODES: raw_error = raw_status = ""
            item["error_code"] = raw_error or ("COLLECTION_FAILED" if raw_status == "failed" else "")
            a_key = str(item.get("asset_id") or "")
            matched = ((vm_pair.get((a_key, v_key)) if v_key else None) or vm_untyped.get(a_key)) if str(item.get("collector_id") or "") == PRIMARY_LOCAL_COLLECTOR_ID else None
            if matched is not None:
                t_health, scrape_ts = str(matched.get("health") or "").strip().lower(), _valid_scrape_timestamp(matched.get("lastScrape"))
                if (raw_dur := matched.get("lastScrapeDuration")) is not None:
                    try: item["duration_ms"] = round(float(raw_dur) * 1000.0, 2)
                    except (TypeError, ValueError): pass
                if t_health == "up" and scrape_ts:
                    item.update({"last_success_at": scrape_ts, "last_attempt_at": scrape_ts, "error_code": "", "consecutive_failures": 0})
                elif t_health == "down":
                    if scrape_ts: item["last_attempt_at"] = scrape_ts
                    item["error_code"], item["consecutive_failures"] = _classify_vmagent_scrape_error(matched.get("lastError")), max(1, int(item.get("consecutive_failures") or 0))
            elif hw := hw_map.get(dev_id):
                if not item.get("last_success_at") and (hw_ok := _valid_scrape_timestamp(hw.get("last_success_at"))): item["last_success_at"] = hw_ok
                if not item.get("last_attempt_at"): item["last_attempt_at"] = _valid_scrape_timestamp(hw.get("last_attempt_at")) or _valid_scrape_timestamp(hw.get("discovery_finished_at"))
                if not item.get("error_code"):
                    if hw.get("failed_count"): item["error_code"] = "HARDWARE_PARTIAL" if hw["failed_count"] < hw["sensor_count"] else "HARDWARE_POLL_FAILED"
                    elif hw.get("discovery_status") == "failed": item["error_code"] = str(hw.get("discovery_reason_code") or "DISCOVERY_FAILED").upper()
            classified = classify_collection_health(item)
            if dev_id in hw_map: classified["hardware_status"] = hw_map[dev_id]
            items.append(classified)
        return {"items": items, "summary": summarize_collection_health(items), "provider": str(os.environ.get("MONITORING_METRIC_BACKEND", "native")).lower()}

@router.get("/reports/data")
def get_monitoring_report_data(
    report_type: str = Query(default="interfaces"), keyword: str | None = Query(default=None),
    vendor: str | None = Query(default=None), site: str | None = Query(default=None),
    role: str | None = Query(default=None), status: str | None = Query(default=None),
    min_util: float | None = Query(default=None), has_errors: bool | None = Query(default=None),
    high_load_only: bool | None = Query(default=None), isp: str | None = Query(default=None),
    target_type: str | None = Query(default=None), _user=require_role("Viewer"),
):
    if not (fetcher := _REPORT_FETCHERS.get(report_type)):
        raise HTTPException(status_code=422, detail="Unsupported monitoring report type")
    scope_filters = _validated_report_scope_filters(_user)
    result = fetcher(filters={**scope_filters, "keyword": keyword, "vendor": vendor, "site": site, "role": role, "status": status, "min_util": min_util, "has_errors": has_errors, "high_load_only": high_load_only, "isp": isp, "target_type": target_type})
    summary, items = result.get("summary") or {}, result.get("items") or []
    scope_restricted = _report_scope_is_restricted(scope_filters)
    empty_scope = scope_restricted and _report_scope_is_empty(scope_filters)
    total = result.get("total", summary.get("total_interfaces", summary.get("total_devices", summary.get("total_probes", 0))))
    qualities = [str(i.get("sample_quality") or "unknown").lower() for i in items]
    has_metric_error = any(q == "error" or any(str(v).lower() == "error" for v in (i.get("metric_quality") or {}).values()) for i, q in zip(items, qualities))
    ds_status = "empty_scope" if empty_scope else ("no_matching_records" if not total else ("no_data" if qualities and all(q == "no_data" for q in qualities) else ("stale" if qualities and all(q == "stale" for q in qualities) else ("error" if has_metric_error and not any(q == "current" for q in qualities) else ("partial" if any(q != "current" for q in qualities) else "current")))))
    result.update({"schema_version": 2, "queried_at": result.get("queried_at") or result.get("generated_at"), "scope_restricted": scope_restricted, "empty_scope": empty_scope, "no_matching_records": bool(not empty_scope and not total), "telemetry_error": has_metric_error, "data_source_status": ds_status})
    return result
def _export_response(generator, format_type: str, user: Any, **extra_filters: Any) -> Response:
    content, filename, media_type = generator(format_type=format_type, filters={**_validated_report_scope_filters(user), **extra_filters})
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})

@router.get("/export/interfaces")
def export_interfaces_report(format: str = Query(default="xlsx"), keyword: str | None = Query(default=None), vendor: str | None = Query(default=None), site: str | None = Query(default=None), role: str | None = Query(default=None), status: str | None = Query(default=None), min_util: float | None = Query(default=None), has_errors: bool | None = Query(default=None), _user=require_role("Viewer")):
    return _export_response(generate_interfaces_report, format, _user, keyword=keyword, vendor=vendor, site=site, role=role, status=status, min_util=min_util, has_errors=has_errors)

@router.get("/export/devices")
def export_devices_report(format: str = Query(default="xlsx"), keyword: str | None = Query(default=None), vendor: str | None = Query(default=None), site: str | None = Query(default=None), role: str | None = Query(default=None), status: str | None = Query(default=None), high_load_only: bool | None = Query(default=None), _user=require_role("Viewer")):
    return _export_response(generate_devices_report, format, _user, keyword=keyword, vendor=vendor, site=site, role=role, status=status, high_load_only=high_load_only)

@router.get("/export/outbound")
def export_outbound_report(format: str = Query(default="xlsx"), keyword: str | None = Query(default=None), isp: str | None = Query(default=None), target_type: str | None = Query(default=None), _user=require_role("Viewer")):
    return _export_response(generate_outbound_report, format, _user, keyword=keyword, isp=isp, target_type=target_type)

@router.get("/shadow-comparisons")
def shadow_comparisons(asset_id: str | None = Query(default=None), metric_key: str | None = Query(default=None), limit: int = Query(default=100, ge=1, le=1000), _user=require_role("Viewer")):
    with _db() as conn:
        clauses, params = _scoped_clauses(conn, _user, "d")
        if asset_id: clauses.append("(s.asset_id = ? OR d.id = ?)"); params.extend([asset_id, asset_id])
        if metric_key: clauses.append("s.metric_key = ?"); params.append(metric_key)
        rows = conn.execute(f"SELECT s.id, s.asset_id, s.metric_key, s.native_value, s.vm_value, s.delta, s.tolerance, s.status, s.sampled_at FROM monitoring_shadow_comparisons s LEFT JOIN devices d ON COALESCE(NULLIF(d.asset_id, ''), d.id) = s.asset_id WHERE {' AND '.join(clauses)} ORDER BY s.sampled_at DESC LIMIT ?", (*params, limit)).fetchall()
        return {"items": [_dict(r) for r in rows]}

@router.post("/shadow-comparisons/run")
def run_shadow_compare(asset_id: str, _user=require_role("Operator")):
    _assert_asset_visible(asset_id, _user)
    provider = provider_from_environment(mode="shadow")
    if not isinstance(provider, ShadowMetricProvider):
        raise HTTPException(status_code=500, detail="Shadow provider is unavailable")
    return {"asset_id": asset_id, "items": provider.compare_metrics(asset_id=asset_id)}