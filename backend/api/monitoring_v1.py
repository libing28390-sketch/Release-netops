"""Monitoring V1 control-plane APIs.

These endpoints expose only metadata and secret-free target labels.  SNMP
credentials are resolved into an opaque alias during compilation and are never
returned by this module.
"""

from __future__ import annotations

import json
import hashlib
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, urlparse
from urllib.request import Request as UrlRequest, ProxyHandler, build_opener

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, ValidationError

from core.rbac import require_role
from core.tenant_policy import tenant_scope_for_user
from core.metrics import metrics_registry
from core.crypto import decrypt_credential
from database import get_db_connection
from services.audit_service import log_audit_event
from services.metric_provider import ShadowMetricProvider, provider_from_environment
from services.vault_service import resolve_collector_credentials
from services.monitoring_export_service import (
    generate_interfaces_report,
    generate_devices_report,
    generate_outbound_report,
    fetch_interfaces_report_data,
    fetch_devices_report_data,
    fetch_outbound_report_data,
)
from services.monitoring_compiler import (
    CompileError,
    build_assignments,
    build_assignments_isolated,
    compile_artifact,
    duration_seconds,
    opaque_auth_alias,
    plan_entry_matches_device,
    plan_entry_match_reason,
    variant_match_reason,
    variant_matches_device,
    plan_target_matches_device,
    render_exporter_modules,
    validate_oid_config,
    validate_assignments,
    validate_artifact,
)
from services.monitoring_health_service import classify_collection_health, summarize_collection_health
from services.collector_artifact_service import (
    ArtifactStoreError,
    CollectorArtifactStore,
    DEFAULT_ARTIFACT_RETENTION_COUNT,
    PRIMARY_LOCAL_COLLECTOR_ID,
    collector_artifact_is_current,
    collector_artifact_root,
    store_root_for_artifact,
)
from services.rack_scope_service import RackScope, allowed_resource_scope, device_scope_predicate
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_MS, SNMP_COLLECTION_TIMEOUT_SECONDS


router = APIRouter(prefix="/monitoring", tags=["monitoring-v1"])
logger = logging.getLogger(__name__)

CANONICAL_PLAN_ID = "plan-generic-ifmib"
CANONICAL_PLAN_NAME = "SNMP 基线采集计划"
CANONICAL_PLAN_NAME_ALIASES = {CANONICAL_PLAN_NAME, "Generic IF-MIB baseline"}
DEFAULT_SCRAPE_INTERVAL_SECONDS = 60
SCRAPE_STALE_INTERVAL_MULTIPLIER = 3
DEFAULT_VMAGENT_URL = "http://vmagent:8429"
DEFAULT_SNMP_EXPORTER_URL = "http://snmp-exporter:9116"
_RETIRED_COLLECTION_ERROR_CODES = frozenset({
    "librenms_interface_rule_unsupported",
    "hardware_sampling_scheduled",
    "snmp_collection_disabled",
})
_SCRAPE_INTERVAL_PART_RE = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")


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
        return (
            self.snmp_devices,
            self.plans,
            self.modules,
            self.variants,
            self.collectors,
            self.credentials,
            self.credential_aliases,
            self.servers,
            self.interface_profiles,
        )

    def __getitem__(self, index: int | slice) -> Any:
        return self.as_tuple()[index]

    def __iter__(self):
        return iter(self.as_tuple())

    def __len__(self) -> int:
        return 9


def _coerce_compile_inputs(value: CompileInputs | tuple[Any, ...]) -> CompileInputs:
    if isinstance(value, CompileInputs):
        return value
    return CompileInputs(*value)


def _vmagent_base_url() -> str:
    raw = str(os.environ.get("MONITORING_VMAGENT_URL") or "").strip().rstrip("/")
    return raw or DEFAULT_VMAGENT_URL


def _snmp_exporter_base_url() -> str:
    raw = str(os.environ.get("MONITORING_SNMP_EXPORTER_URL") or "").strip().rstrip("/")
    return raw or DEFAULT_SNMP_EXPORTER_URL


def _artifact_retention_count() -> int:
    raw = str(os.environ.get("MONITORING_ARTIFACT_RETENTION_COUNT") or "").strip()
    if not raw:
        return DEFAULT_ARTIFACT_RETENTION_COUNT
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_ARTIFACT_RETENTION_COUNT


def _artifact_base_root() -> str:
    return os.environ.get("MONITORING_ARTIFACT_ROOT") or os.path.join(os.getcwd(), "artifacts", "monitoring")


def _is_global_collector(collector: Mapping[str, Any]) -> bool:
    collector_id = str(collector.get("id") or "").strip()
    site_id = str(collector.get("site_id") or "").strip()
    return collector_id == PRIMARY_LOCAL_COLLECTOR_ID or not site_id


def _is_primary_local_collector(collector: Mapping[str, Any]) -> bool:
    return (
        str(collector.get("id") or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID
        and str(collector.get("collector_type") or "LOCAL").strip().upper() == "LOCAL"
    )


def _scope_is_unrestricted(scope: RackScope) -> bool:
    return scope.site_ids is None and scope.device_group_ids is None and not scope.tenant_id


def _assert_collector_mutation_scope(conn, collector: Mapping[str, Any], user: Any) -> RackScope:
    """Block site/group-restricted callers from mutating global or out-of-scope collectors."""
    scope = _asset_scope(conn, user, "update")
    if _is_global_collector(collector):
        if not _scope_is_unrestricted(scope):
            raise HTTPException(
                status_code=403,
                detail="GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE",
            )
        return scope
    collector_site_id = str(collector.get("site_id") or "").strip()
    if not _scope_is_unrestricted(scope):
        allowed_sites = set(scope.site_ids or ())
        if not collector_site_id or collector_site_id not in allowed_sites:
            raise HTTPException(
                status_code=403,
                detail="COLLECTOR_SCOPE_FORBIDDEN",
            )
    return scope


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _audit(user: Any, event_type: str, summary: str, *, target_type: str, target_id: str, details: dict[str, Any] | None = None) -> None:
    """Persist a redacted control-plane audit event without leaking secrets."""
    try:
        log_audit_event(
            event_type=event_type,
            category="monitoring",
            severity="info",
            status="success",
            summary=summary,
            actor_id=(user or {}).get("id") if isinstance(user, dict) else None,
            actor_username=(user or {}).get("username", "system") if isinstance(user, dict) else "system",
            actor_role=(user or {}).get("role", "system") if isinstance(user, dict) else "system",
            target_type=target_type,
            target_id=target_id,
            details=details or {},
        )
    except Exception:
        logger.warning("Monitoring audit event could not be persisted", exc_info=True)


def _dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        return {key: row[key] for key in row.keys()}
    return dict(row)


def _parse_json(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _scope_list(value: Any, *, field: str, max_items: int = 128) -> list[str]:
    """Normalize a user supplied compatibility scope to a bounded string list."""

    if value in (None, ""):
        return []
    raw = value
    if isinstance(value, str):
        parsed = _parse_json(value, None)
        raw = parsed if isinstance(parsed, list) else value.replace("，", ",").replace(";", ",").split(",")
    if not isinstance(raw, (list, tuple, set)):
        raise HTTPException(status_code=422, detail=f"{field} must be a list or comma-separated string")
    result: list[str] = []
    for item in raw:
        text = " ".join(str(item or "").strip().split())
        if text and text not in result:
            result.append(text[:160])
    if len(result) > max_items:
        raise HTTPException(status_code=422, detail=f"{field} has too many entries")
    return result


def _tenant_id(user: Any) -> str | None:
    if not isinstance(user, dict) or str(user.get("role") or "") == "Administrator":
        return None
    return tenant_scope_for_user(user)


def _asset_scope(conn, user: Any, action: str = "view") -> RackScope:
    if not isinstance(user, dict):
        return RackScope()
    return allowed_resource_scope(conn, user, "asset", action)


def _device_scope_filter(scope: RackScope, alias: str = "d") -> tuple[str, tuple[Any, ...]]:
    predicate, params = device_scope_predicate(scope, device_alias=alias)
    clauses = [predicate] if predicate else []
    values = list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return " AND ".join(clauses), tuple(values)


def _physical_asset_scope_filter(scope: RackScope, alias: str = "pa") -> tuple[str, tuple[Any, ...]]:
    """Build site/group visibility for unpaired physical-asset projections."""
    predicates: list[str] = []
    params: list[Any] = []
    if scope.site_ids is not None and scope.site_ids:
        placeholders = ",".join("?" for _ in scope.site_ids)
        predicates.append(f"{alias}.site_id IN ({placeholders})")
        params.extend(scope.site_ids)
    if scope.device_group_ids is not None and scope.device_group_ids:
        placeholders = ",".join("?" for _ in scope.device_group_ids)
        predicates.append(
            f"EXISTS (SELECT 1 FROM devices scope_device "
            f"WHERE scope_device.asset_id = {alias}.id "
            f"AND scope_device.device_group_id IN ({placeholders}))"
        )
        params.extend(scope.device_group_ids)
    if scope.site_ids is None and scope.device_group_ids is None:
        predicates = []
    elif not predicates:
        return "1 = 0", ()
    if scope.tenant_id:
        predicates.append(
            f"EXISTS (SELECT 1 FROM sites scope_site WHERE scope_site.id = {alias}.site_id "
            "AND scope_site.tenant_id = ?)"
        )
        params.append(scope.tenant_id)
    return " AND ".join(predicates), tuple(params)


def _report_scope_filters(user: Any) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        scope = _asset_scope(conn, user, "view")
    finally:
        conn.close()
    return {
        "tenant_id": scope.tenant_id,
        "site_ids": scope.site_ids,
        "device_group_ids": scope.device_group_ids,
    }


def _validated_report_scope_filters(user: Any) -> dict[str, Any]:
    scope = _report_scope_filters(user)
    required = {"tenant_id", "site_ids", "device_group_ids"}
    if not isinstance(scope, dict) or not required.issubset(scope):
        raise HTTPException(status_code=403, detail="Report authorization scope is unavailable")
    return {key: scope[key] for key in required}


def _report_scope_is_restricted(scope: Mapping[str, Any]) -> bool:
    return any(scope.get(key) is not None for key in ("tenant_id", "site_ids", "device_group_ids"))


def _report_scope_is_empty(scope: Mapping[str, Any]) -> bool:
    bounded_scopes = [scope.get(key) for key in ("site_ids", "device_group_ids") if scope.get(key) is not None]
    return bool(bounded_scopes) and not any(tuple(values or ()) for values in bounded_scopes)


def _assert_asset_visible(asset_id: str, user: Any) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        scope = _asset_scope(conn, user, "view")
        scope_sql, scope_params = _device_scope_filter(scope, "d")
        scope_clause = f" AND {scope_sql}" if scope_sql else ""
        row = conn.execute(
            "SELECT d.id, COALESCE(NULLIF(d.asset_id, ''), d.id) AS resolved_asset_id "
            "FROM devices d WHERE (d.id = ? OR NULLIF(d.asset_id, '') = ?)" + scope_clause,
            (asset_id, asset_id, *scope_params),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Device not found")
        return _dict(row)
    finally:
        conn.close()


def _validate_remote_write_endpoint(value: str) -> str:
    endpoint = str(value or "").strip()
    if not endpoint:
        return ""
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise HTTPException(status_code=422, detail="remote_write_endpoint must be an http(s) URL without embedded credentials")
    return endpoint


def _safe_collector_view(
    row: Any,
    local_runtime: dict[str, Any] | None = None,
    collection_probe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item = _dict(row)
    endpoint = str(item.get("remote_write_endpoint") or "")
    try:
        parsed = urlparse(endpoint)
        if parsed.username or parsed.password:
            item["remote_write_endpoint"] = "[REDACTED]"
    except ValueError:
        item["remote_write_endpoint"] = "[REDACTED]"

    if not _collector_is_enabled(item.get("enabled")):
        item["status"] = "DISABLED"
        item["runtime_status"] = "DISABLED"
        item["runtime_probe"] = "NOT_RUN"
        if collection_probe is not None:
            item["collection_probe"] = collection_probe
        return item

    if _is_primary_local_collector(item):
        runtime = local_runtime or _probe_local_collector_runtime()
        item.update(runtime)
        item["status"] = runtime["runtime_status"]
    elif str(item.get("collector_type") or "LOCAL").strip().upper() == "LOCAL":
        # Non-primary LOCAL collectors do not share the primary Compose vmagent/snmp-exporter probe.
        item["status"] = "UNKNOWN"
        item["runtime_status"] = "UNKNOWN"
        item["runtime_probe"] = "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED"
        item["runtime_checked_at"] = None
    else:
        # The stored status was previously set to ONLINE by config publishing.
        # No remote/edge heartbeat receiver exists yet, so that value is not a
        # trustworthy runtime signal.
        item["status"] = "UNKNOWN"
        item["runtime_status"] = "UNKNOWN"
        item["runtime_probe"] = "HEARTBEAT_NOT_CONFIGURED"
        item["runtime_checked_at"] = None
    if collection_probe is not None:
        item["collection_probe"] = collection_probe
    return item


def _collector_is_enabled(value: Any) -> bool:
    return value is True or str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _normalize_collector_enabled(value: Any) -> int:
    """Store collector enablement as the integer used by the PostgreSQL schema."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in {0, 1}:
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return 1
        if normalized in {"0", "false", "no", "off"}:
            return 0
    raise HTTPException(status_code=422, detail="enabled must be a boolean value")


def _scrape_interval_seconds(value: Any) -> int:
    """Parse simple or Go-style compound durations returned by vmagent."""
    try:
        return duration_seconds(value, field="scrapeInterval")
    except (CompileError, TypeError, ValueError):
        pass

    text = str(value or "").strip().lower()
    parts = list(_SCRAPE_INTERVAL_PART_RE.finditer(text))
    if not parts or "".join(part.group(0) for part in parts) != text:
        return DEFAULT_SCRAPE_INTERVAL_SECONDS

    factors = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1, "m": 60, "h": 3600}
    total = sum(float(part.group(1)) * factors[part.group(2)] for part in parts)
    return max(1, int(total)) if total > 0 else DEFAULT_SCRAPE_INTERVAL_SECONDS


def _target_scrape_interval_seconds(target: Mapping[str, Any]) -> int:
    """Resolve the effective interval from vmagent target metadata or file-SD labels."""
    discovered_labels = target.get("discoveredLabels")
    if isinstance(discovered_labels, Mapping):
        # vmagent omits scrapeInterval from activeTargets in some versions. The
        # compiler writes the per-target interval into this file-SD label; it
        # must take precedence over the job's default __scrape_interval__.
        interval = (
            discovered_labels.get("nexora_scrape_interval")
            or target.get("scrapeInterval")
            or discovered_labels.get("__scrape_interval__")
        )
    else:
        interval = target.get("scrapeInterval")
    return _scrape_interval_seconds(interval)


def _probe_local_collector_runtime(*, include_collection_probe_data: bool = False) -> dict[str, Any]:
    """Check local service health; optionally fetch vmagent targets once for the list view."""
    vmagent_url = _vmagent_base_url()
    snmp_exporter_url = _snmp_exporter_base_url()
    endpoints = {
        "vmagent_health": f"{vmagent_url}/health",
        "vmagent_targets": f"{vmagent_url}/api/v1/targets",
        "snmp_exporter": f"{snmp_exporter_url}/metrics",
    }
    opener = build_opener(ProxyHandler({}))
    component_status: dict[str, str] = {}

    target_probe: dict[str, Any] = {
        "api_ok": False,
        "api_error_code": "VMAGENT_API_UNAVAILABLE",
        "target_count": 0,
        "healthy_count": 0,
        "failed_count": 0,
        "waiting_count": 0,
        "stale_count": 0,
        "last_scrape_at": None,
        "vmagent_online": False,
        "snmp_exporter_online": False,
    }

    try:
        with opener.open(UrlRequest(endpoints["vmagent_health"], method="GET"), timeout=2.0) as response:
            component_status["vmagent"] = "ONLINE" if 200 <= int(response.status) < 300 else "OFFLINE"
    except Exception as exc:
        logger.warning("Local collector health probe failed for vmagent (%s)", type(exc).__name__)
        component_status["vmagent"] = "OFFLINE"
    target_probe["vmagent_online"] = component_status.get("vmagent") == "ONLINE"

    if include_collection_probe_data:
        try:
            with opener.open(UrlRequest(endpoints["vmagent_targets"], method="GET"), timeout=2.0) as response:
                if not 200 <= int(response.status) < 300:
                    raise RuntimeError("vmagent targets API unavailable")
                payload = json.loads(response.read().decode("utf-8"))

            data = payload.get("data") if isinstance(payload, dict) and payload.get("status") == "success" else None
            active_targets = data.get("activeTargets") if isinstance(data, dict) else None
            if not isinstance(active_targets, list):
                raise ValueError("invalid vmagent targets response")

            asset_targets = []
            for target in active_targets:
                if not isinstance(target, dict):
                    continue
                labels = target.get("labels")
                asset_id = labels.get("asset_id") if isinstance(labels, dict) else None
                if str(asset_id or "").strip():
                    asset_targets.append(target)

            parsed_scrapes: list[datetime] = []
            checked_at = datetime.now(timezone.utc)
            for target in asset_targets:
                last_scrape = target.get("lastScrape")
                scrape_time = None
                if isinstance(last_scrape, str) and last_scrape.strip():
                    try:
                        scrape_time = datetime.fromisoformat(
                            last_scrape.strip().replace("Z", "+00:00")
                        )
                        if scrape_time.tzinfo is None:
                            scrape_time = scrape_time.replace(tzinfo=timezone.utc)
                        scrape_time = scrape_time.astimezone(timezone.utc)
                        parsed_scrapes.append(scrape_time)
                    except ValueError:
                        pass

                health = str(target.get("health") or "").strip().lower()
                if health == "down":
                    target_probe["failed_count"] += 1
                elif health == "up" and scrape_time is not None:
                    scrape_interval_seconds = _target_scrape_interval_seconds(target)
                    stale_after_seconds = scrape_interval_seconds * SCRAPE_STALE_INTERVAL_MULTIPLIER
                    if (checked_at - scrape_time).total_seconds() > stale_after_seconds:
                        target_probe["failed_count"] += 1
                        target_probe["stale_count"] += 1
                    else:
                        target_probe["healthy_count"] += 1
                else:
                    target_probe["waiting_count"] += 1

            target_probe.update(
                {
                    "api_ok": True,
                    "api_error_code": None,
                    "target_count": len(asset_targets),
                    "last_scrape_at": (
                        max(parsed_scrapes).isoformat().replace("+00:00", "Z")
                        if parsed_scrapes
                        else None
                    ),
                }
            )
        except Exception as exc:
            logger.warning("Local vmagent targets probe failed (%s)", type(exc).__name__)
            if isinstance(exc, (ValueError, json.JSONDecodeError, UnicodeDecodeError)):
                target_probe["api_error_code"] = "VMAGENT_API_INVALID_RESPONSE"

    try:
        with opener.open(UrlRequest(endpoints["snmp_exporter"], method="GET"), timeout=2.0) as response:
            component_status["snmp_exporter"] = "ONLINE" if 200 <= int(response.status) < 300 else "OFFLINE"
    except Exception as exc:
        logger.warning("Local collector health probe failed for snmp_exporter (%s)", type(exc).__name__)
        component_status["snmp_exporter"] = "OFFLINE"

    target_probe["snmp_exporter_online"] = component_status.get("snmp_exporter") == "ONLINE"
    runtime_status = "ONLINE" if all(value == "ONLINE" for value in component_status.values()) else "OFFLINE"
    result = {
        "runtime_status": runtime_status,
        "runtime_probe": "LOCAL_COMPONENT_HEALTH",
        "runtime_checked_at": _now(),
        "runtime_components": component_status,
    }
    if include_collection_probe_data:
        result["_collection_probe_data"] = target_probe
    return result


def _latest_applied_collector_configs(conn) -> dict[str, dict[str, Any]]:
    """Read expected target counts only from the latest applied config manifests."""
    rows = conn.execute(
        """
        SELECT config.collector_id, config.config_version, config.manifest_json
          FROM monitoring_config_versions AS config
          JOIN (
                SELECT collector_id, MAX(config_version) AS config_version
                  FROM monitoring_config_versions
                 WHERE status = 'APPLIED'
                 GROUP BY collector_id
          ) AS latest
            ON latest.collector_id = config.collector_id
           AND latest.config_version = config.config_version
         WHERE config.status = 'APPLIED'
        """
    ).fetchall()
    applied_configs: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = _dict(row)
        manifest = _parse_json(item.get("manifest_json"), {})
        expected_target_count = None
        if isinstance(manifest, Mapping):
            try:
                assignment_count = int(manifest.get("assignment_count"))
                server_target_count = int(manifest.get("server_target_count"))
                if assignment_count >= 0 and server_target_count >= 0:
                    expected_target_count = assignment_count + server_target_count
            except (TypeError, ValueError):
                pass
        applied_configs[str(item.get("collector_id") or "")] = {
            "expected_target_count": expected_target_count,
        }
    return applied_configs


def _load_hardware_poller_summary(conn) -> dict[str, Any]:
    """Summarize Python SNMP hardware poller sweeps and task queue health."""
    summary: dict[str, Any] = {
        "state": "IDLE",
        "sweeps": [],
        "queue": {"pending": 0, "running": 0, "failed": 0, "completed": 0},
        "last_completed_at": None,
        "last_successful": 0,
        "last_failed": 0,
    }
    try:
        sweep_rows = conn.execute(
            """SELECT collector, last_started_at, last_completed_at,
                      last_eligible, last_selected, last_successful, last_failed, last_collected
                 FROM collector_sweep_state
                WHERE LOWER(collector) LIKE 'snmp%' OR LOWER(collector) LIKE '%hardware%'
                ORDER BY collector"""
        ).fetchall()
        completed_timestamps: list[str] = []
        total_ok = 0
        total_failed = 0
        for row in sweep_rows:
            item = _dict(row)
            ok_count = int(item.get("last_successful") or 0)
            fail_count = int(item.get("last_failed") or 0)
            total_ok += ok_count
            total_failed += fail_count
            completed = _valid_scrape_timestamp(item.get("last_completed_at"))
            if completed:
                completed_timestamps.append(completed)
            summary["sweeps"].append({
                "collector": str(item.get("collector") or ""),
                "last_started_at": _valid_scrape_timestamp(item.get("last_started_at")),
                "last_completed_at": completed,
                "last_eligible": int(item.get("last_eligible") or 0),
                "last_successful": ok_count,
                "last_failed": fail_count,
                "last_collected": int(item.get("last_collected") or 0),
            })
        summary["last_successful"] = total_ok
        summary["last_failed"] = total_failed
        if completed_timestamps:
            summary["last_completed_at"] = max(completed_timestamps)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass

    try:
        queue_rows = conn.execute(
            """SELECT LOWER(COALESCE(status, '')) AS status, COUNT(*) AS count
                 FROM collector_task_queue
                WHERE LOWER(collector) LIKE 'snmp%' OR LOWER(collector) LIKE '%hardware%'
                GROUP BY LOWER(COALESCE(status, ''))"""
        ).fetchall()
        for row in queue_rows:
            item = _dict(row)
            status_key = str(item.get("status") or "")
            if status_key in summary["queue"]:
                summary["queue"][status_key] = int(item.get("count") or 0)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass

    if summary["last_failed"] > 0 or summary["queue"]["failed"] > 0:
        summary["state"] = "DEGRADED"
    elif summary["last_successful"] > 0 or summary["last_completed_at"] or summary["queue"]["running"] > 0:
        summary["state"] = "HEALTHY"
    return summary


def _collection_probe_for_collector(
    collector: Mapping[str, Any],
    target_probe: Mapping[str, Any] | None,
    applied_config: Mapping[str, Any] | None,
    *,
    hardware_poller: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a secret-free collection state from persisted config and active targets."""
    probe: dict[str, Any] = {
        "state": "UNKNOWN",
        "checked_at": _now(),
        "target_count": 0,
        "healthy_count": 0,
        "failed_count": 0,
        "waiting_count": 0,
        "last_scrape_at": None,
        "error_code": None,
    }
    if hardware_poller is not None and _is_primary_local_collector(collector):
        probe["hardware_poller"] = dict(hardware_poller)

    if not _collector_is_enabled(collector.get("enabled")):
        probe["state"] = "DISABLED"
        return probe

    collector_type = str(collector.get("collector_type") or "LOCAL").strip().upper()
    if not _is_primary_local_collector(collector):
        if collector_type == "LOCAL":
            probe["error_code"] = "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED"
        else:
            probe["error_code"] = (
                "HEARTBEAT_NOT_RECEIVED"
                if not str(collector.get("last_heartbeat_at") or "").strip()
                else "REMOTE_STATUS_UNAVAILABLE"
            )
        return probe

    config_version = collector.get("last_config_version")
    config_status = str(collector.get("last_config_status") or "").strip().upper()
    has_config_history = (
        config_version not in (None, "", 0, "0")
        or bool(config_status)
        or bool(collector.get("last_config_applied_at"))
    )
    has_applied_config = isinstance(applied_config, Mapping)
    if not has_applied_config:
        probe["state"] = "CONFIG_PENDING" if has_config_history else "NOT_INITIALIZED"
        return probe

    if not isinstance(target_probe, Mapping):
        probe["error_code"] = "VMAGENT_API_UNAVAILABLE"
        return probe

    if not target_probe.get("vmagent_online") or not target_probe.get("snmp_exporter_online"):
        probe["state"] = "SERVICE_OFFLINE"
        probe["error_code"] = (
            "VMAGENT_UNAVAILABLE"
            if not target_probe.get("vmagent_online")
            else "SNMP_EXPORTER_UNAVAILABLE"
        )
        return probe

    if not target_probe.get("api_ok"):
        probe["error_code"] = str(
            target_probe.get("api_error_code") or "VMAGENT_API_UNAVAILABLE"
        )
        return probe

    for field in ("target_count", "healthy_count", "failed_count", "waiting_count"):
        try:
            probe[field] = max(0, int(target_probe.get(field) or 0))
        except (TypeError, ValueError):
            probe[field] = 0
    probe["last_scrape_at"] = target_probe.get("last_scrape_at")

    if probe["target_count"] == 0:
        expected_target_count = applied_config.get("expected_target_count")
        if expected_target_count is None:
            probe["error_code"] = "APPLIED_CONFIG_TARGET_COUNT_UNAVAILABLE"
        elif expected_target_count > 0:
            probe["state"] = "WAITING_FOR_TARGETS"
            probe["error_code"] = "TARGETS_NOT_LOADED"
        else:
            probe["state"] = "NO_TARGETS"
        return probe
    healthy_count = probe["healthy_count"]
    failed_count = probe["failed_count"]
    waiting_count = probe["waiting_count"]
    stale_count = max(0, int(target_probe.get("stale_count") or 0))
    if healthy_count == probe["target_count"]:
        probe["state"] = "HEALTHY"
    elif failed_count == probe["target_count"]:
        probe["state"] = "FAILED"
        probe["error_code"] = "SCRAPE_STALE" if stale_count else "TARGET_SCRAPE_FAILED"
    elif healthy_count == 0 and failed_count == 0:
        probe["state"] = "WAITING_FIRST_SCRAPE"
        probe["error_code"] = "FIRST_SCRAPE_PENDING"
    else:
        probe["state"] = "DEGRADED"
        if stale_count:
            probe["error_code"] = "SCRAPE_STALE"
        elif failed_count:
            probe["error_code"] = "TARGET_SCRAPE_FAILED"
        elif waiting_count:
            probe["error_code"] = "TARGET_STATUS_PENDING"
    return probe


def _safe_variant_view(row: Any) -> dict[str, Any]:
    """Return variant metadata with parsed, secret-free OID configuration."""
    item = _dict(row)
    item["oid_config"] = _parse_json(item.pop("oid_config_json", "{}"), {})
    for key in ("supported_platforms", "supported_models", "supported_version_scope", "verified_models", "verified_versions"):
        item[key] = _parse_json(item.get(key), [])
        if not isinstance(item[key], list):
            item[key] = []
    return item


def _oid_config_hashes(config: Mapping[str, Any]) -> tuple[str, str]:
    canonical = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    mib_sources = json.dumps(config.get("mib_sources") or [], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), hashlib.sha256(mib_sources.encode("utf-8")).hexdigest()


def _is_canonical_plan(value: Mapping[str, Any]) -> bool:
    return str(value.get("id") or "") == CANONICAL_PLAN_ID or str(value.get("name") or "") in CANONICAL_PLAN_NAME_ALIASES


def _reload_snmp_exporter_config() -> bool:
    """Ask the local Compose exporter to reload its published config."""
    request = UrlRequest(f"{_snmp_exporter_base_url()}/-/reload", method="POST")
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
            return 200 <= int(response.status) < 300
    except Exception:
        logger.warning("SNMP exporter configuration reload is pending", exc_info=True)
        return False


def _reload_vmagent_config() -> bool:
    """Ask the local Compose vmagent to hot-reload its scrape/target config."""
    request = UrlRequest(f"{_vmagent_base_url()}/-/reload", method="POST")
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
            return 200 <= int(response.status) < 300
    except Exception:
        logger.warning("vmagent configuration reload is pending", exc_info=True)
        return False


def _fetch_vmagent_active_targets() -> tuple[bool, list[dict[str, Any]]]:
    """Fetch active scrape targets from local vmagent without throwing on outage."""
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(UrlRequest(f"{_vmagent_base_url()}/api/v1/targets", method="GET"), timeout=2.0) as response:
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


ALLOWED_COLLECTOR_TYPES = frozenset({"LOCAL", "REMOTE", "EDGE"})


def _validate_collector_type(value: Any) -> str:
    normalized = str(value or "").strip().upper()
    if normalized not in ALLOWED_COLLECTOR_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"collector_type must be one of {sorted(ALLOWED_COLLECTOR_TYPES)}",
        )
    return normalized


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


@router.get("/provider")
def monitoring_provider(provider: str | None = Query(default=None), _user=require_role("Viewer")):
    selected = str(provider or os.environ.get("MONITORING_METRIC_BACKEND", "native")).lower()
    if selected not in {"native", "shadow", "victoriametrics"}:
        raise HTTPException(status_code=422, detail="Unsupported monitoring metric provider")
    return {"provider": selected, "supported": ["native", "shadow", "victoriametrics"]}


@router.get("/modules")
def list_modules(_user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM snmp_modules ORDER BY module_key").fetchall()
        return {"items": [_dict(row) for row in rows]}
    finally:
        conn.close()


@router.post("/modules")
def create_module(body: ModuleRequest, _user=require_role("Operator")):
    module_id = f"module-{uuid.uuid4().hex[:16]}"
    now = _now()
    conn = get_db_connection()
    try:
        conn.execute(
            """INSERT INTO snmp_modules
               (id, module_key, display_name, vendor, cli_platform, feature_domain,
                description, metric_group, walk_fingerprint, enabled, built_in, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (module_id, body.module_key, body.display_name, body.vendor, body.cli_platform,
             body.feature_domain, body.description, body.metric_group, body.walk_fingerprint,
             int(body.enabled), now, now),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Module already exists or is invalid: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_MODULE_CREATED", f"Created monitoring module {module_id}", target_type="snmp_module", target_id=module_id, details={"module_key": body.module_key})
    return {"id": module_id, **body.model_dump(), "built_in": False, "created_at": now, "updated_at": now}


@router.get("/modules/{module_id}")
def get_module(module_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM snmp_modules WHERE id = ?", (module_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module not found")
        return _dict(row)
    finally:
        conn.close()


@router.patch("/modules/{module_id}")
def update_module(module_id: str, body: dict[str, Any], _user=require_role("Operator")):
    allowed = {"display_name", "vendor", "cli_platform", "feature_domain", "description", "metric_group", "walk_fingerprint", "enabled"}
    updates = {key: value for key, value in body.items() if key in allowed}
    if not updates:
        raise HTTPException(status_code=422, detail="No module fields to update")
    updates["updated_at"] = _now()
    conn = get_db_connection()
    try:
        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE snmp_modules SET {assignments} WHERE id = ?", tuple(updates.values()) + (module_id,))
        if conn.execute("SELECT 1 FROM snmp_modules WHERE id = ?", (module_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Module not found")
        conn.commit()
        result = get_module(module_id, _user=_user)
        _audit(_user, "MONITORING_MODULE_UPDATED", f"Updated monitoring module {module_id}", target_type="snmp_module", target_id=module_id, details={"fields": sorted(updates)})
        return result
    finally:
        conn.close()


@router.delete("/modules/{module_id}")
def delete_module(module_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id, module_key, built_in FROM snmp_modules WHERE id = ?", (module_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module not found")
        module = _dict(row)
        if bool(module.get("built_in")):
            raise HTTPException(status_code=409, detail="Built-in modules cannot be deleted")
        references = []
        for plan_row in conn.execute("SELECT id, name, config_json FROM monitoring_collection_plans").fetchall():
            plan = _dict(plan_row)
            config = _parse_json(plan.get("config_json"), {})
            entries = config.get("modules") if isinstance(config, dict) else []
            if any(str(_dict(entry).get("module") or _dict(entry).get("module_key") or "") == str(module.get("module_key")) for entry in entries if isinstance(entry, dict)):
                references.append(str(plan.get("name") or plan.get("id") or ""))
        if references:
            raise HTTPException(status_code=409, detail=f"Module is used by collection plans: {', '.join(references[:5])}")
        conn.execute("DELETE FROM snmp_modules WHERE id = ?", (module_id,))
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Module deletion failed: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_MODULE_DELETED", f"Deleted monitoring module {module_id}", target_type="snmp_module", target_id=module_id, details={"module_key": module.get("module_key", "")})
    return {"id": module_id, "deleted": True}


@router.get("/module-variants")
def list_module_variants(module_id: str | None = Query(default=None), _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        if module_id:
            rows = conn.execute("SELECT * FROM snmp_module_variants WHERE module_id = ? ORDER BY variant_key", (module_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM snmp_module_variants ORDER BY variant_key").fetchall()
        return {"items": [_safe_variant_view(row) for row in rows]}
    finally:
        conn.close()


@router.get("/module-variants/{variant_id}")
def get_module_variant(variant_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM snmp_module_variants WHERE id = ?", (variant_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module variant not found")
        return _safe_variant_view(row)
    finally:
        conn.close()


@router.patch("/module-variants/{variant_id}")
def update_module_variant(variant_id: str, body: dict[str, Any], _user=require_role("Operator")):
    allowed = {"display_name", "max_repetitions", "retries", "request_timeout_ms", "scrape_timeout_ms", "status", "enabled"}
    updates = {key: value for key, value in body.items() if key in allowed}
    for key in ("supported_platforms", "supported_models", "supported_version_scope"):
        if key in body:
            updates[key] = json.dumps(_scope_list(body.get(key), field=key), ensure_ascii=False)
    if "oid_config" in body:
        if not isinstance(body["oid_config"], dict):
            raise HTTPException(status_code=422, detail="oid_config must be an object")
        try:
            validated_oid_config = validate_oid_config(body["oid_config"])
        except CompileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        generator_hash, mib_hash = _oid_config_hashes(validated_oid_config)
        updates["oid_config_json"] = json.dumps(validated_oid_config, ensure_ascii=False, sort_keys=True)
        updates["generator_config_hash"] = generator_hash
        updates["mib_hash"] = mib_hash
    if not updates:
        raise HTTPException(status_code=422, detail="No module variant fields to update")
    if "status" in updates:
        updates["status"] = str(updates["status"]).upper()
    updates["updated_at"] = _now()
    conn = get_db_connection()
    try:
        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE snmp_module_variants SET {assignments} WHERE id = ?", tuple(updates.values()) + (variant_id,))
        if conn.execute("SELECT 1 FROM snmp_module_variants WHERE id = ?", (variant_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Module variant not found")
        conn.commit()
        result = get_module_variant(variant_id, _user=_user)
        _audit(_user, "MONITORING_VARIANT_UPDATED", f"Updated monitoring module variant {variant_id}", target_type="snmp_module_variant", target_id=variant_id, details={"fields": sorted(updates)})
        return result
    finally:
        conn.close()


@router.delete("/module-variants/{variant_id}")
def delete_module_variant(variant_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id, variant_key FROM snmp_module_variants WHERE id = ?", (variant_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module variant not found")
        variant = _dict(row)
        references = []
        for plan_row in conn.execute("SELECT id, name, config_json FROM monitoring_collection_plans").fetchall():
            plan = _dict(plan_row)
            config = _parse_json(plan.get("config_json"), {})
            entries = config.get("modules") if isinstance(config, dict) else []
            if any(str(_dict(entry).get("variant") or _dict(entry).get("variant_key") or "") == str(variant.get("variant_key")) for entry in entries if isinstance(entry, dict)):
                references.append(str(plan.get("name") or plan.get("id") or ""))
        if references:
            raise HTTPException(status_code=409, detail=f"Module variant is used by collection plans: {', '.join(references[:5])}")
        conn.execute("DELETE FROM snmp_module_variants WHERE id = ?", (variant_id,))
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Module variant deletion failed: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_VARIANT_DELETED", f"Deleted monitoring module variant {variant_id}", target_type="snmp_module_variant", target_id=variant_id, details={"variant_key": variant.get("variant_key", "")})
    return {"id": variant_id, "deleted": True}


@router.post("/module-variants")
def create_module_variant(body: VariantRequest, _user=require_role("Operator")):
    try:
        validated_oid_config = validate_oid_config(body.oid_config)
    except CompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    variant_id = f"variant-{uuid.uuid4().hex[:16]}"
    generator_hash, mib_hash = _oid_config_hashes(validated_oid_config)
    now = _now()
    conn = get_db_connection()
    try:
        conn.execute(
            """INSERT INTO snmp_module_variants
               (id, module_id, variant_key, display_name, max_repetitions, retries,
                request_timeout_ms, scrape_timeout_ms, supported_platforms,
                supported_models, supported_version_scope, status, enabled,
                oid_config_json, generator_config_hash, mib_hash, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (variant_id, body.module_id, body.variant_key, body.display_name, body.max_repetitions,
             body.retries, body.request_timeout_ms, body.scrape_timeout_ms,
             json.dumps(_scope_list(body.supported_platforms, field="supported_platforms"), ensure_ascii=False),
             json.dumps(_scope_list(body.supported_models, field="supported_models"), ensure_ascii=False),
             json.dumps(_scope_list(body.supported_version_scope, field="supported_version_scope"), ensure_ascii=False),
             body.status.upper(), int(body.enabled),
             json.dumps(validated_oid_config, ensure_ascii=False, sort_keys=True), generator_hash, mib_hash, now, now),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Module variant is invalid: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_VARIANT_CREATED", f"Created monitoring module variant {variant_id}", target_type="snmp_module_variant", target_id=variant_id, details={"variant_key": body.variant_key, "module_id": body.module_id})
    return {"id": variant_id, **body.model_dump(), "status": body.status.upper(), "created_at": now, "updated_at": now}


@router.post("/module-variants/{variant_id}/test")
def test_module_variant(variant_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id, status, enabled, max_repetitions, retries, request_timeout_ms, oid_config_json FROM snmp_module_variants WHERE id = ?", (variant_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module variant not found")
        item = _dict(row)
        oid_error = None
        oid_metric_count = 0
        try:
            oid_config = validate_oid_config(item.get("oid_config_json") or "{}")
            oid_metric_count = len(oid_config.get("metrics") or [])
        except CompileError as exc:
            oid_error = str(exc)
        valid = bool(item.get("enabled")) and str(item.get("status") or "").upper() not in {"FAILED", "DEPRECATED"} and oid_error is None
        return {"variant_id": variant_id, "status": "SUCCESS" if valid else "FAILED", "samples": 0, "duration_seconds": 0, "snmp_retries": int(item.get("retries") or 0), "oid_metric_count": oid_metric_count, "error_code": oid_error or (None if valid else "MODULE_ERROR")}
    finally:
        conn.close()


@router.post("/module-variants/{variant_id}/publish")
def publish_module_variant(variant_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id, oid_config_json FROM snmp_module_variants WHERE id = ?", (variant_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Module variant not found")
        try:
            validate_oid_config(row["oid_config_json"] if hasattr(row, "keys") else row[1])
        except CompileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        conn.execute("UPDATE snmp_module_variants SET status = 'PUBLISHED', enabled = 1, updated_at = ? WHERE id = ?", (_now(), variant_id))
        conn.commit()
        _audit(_user, "MONITORING_VARIANT_PUBLISHED", f"Published monitoring module variant {variant_id}", target_type="snmp_module_variant", target_id=variant_id)
        return {"status": "PUBLISHED", "variant_id": variant_id}
    finally:
        conn.close()


@router.post("/modules/{module_id}/validate")
def validate_module(module_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        module = conn.execute("SELECT * FROM snmp_modules WHERE id = ?", (module_id,)).fetchone()
        if not module:
            raise HTTPException(status_code=404, detail="Module not found")
        variants = conn.execute("SELECT * FROM snmp_module_variants WHERE module_id = ? AND enabled = 1", (module_id,)).fetchall()
        return {"valid": bool(variants), "module": _dict(module), "variant_count": len(variants), "errors": [] if variants else ["MODULE_HAS_NO_ENABLED_VARIANT"]}
    finally:
        conn.close()


@router.post("/modules/{module_id}/test")
def test_module(module_id: str, _user=require_role("Operator")):
    validation = validate_module(module_id, _user=_user)
    return {
        "module_id": module_id,
        "status": "SUCCESS" if validation["valid"] else "FAILED",
        "variant_count": validation["variant_count"],
        "samples": 0,
        "duration_seconds": 0,
        "error_code": None if validation["valid"] else "MODULE_ERROR",
    }


@router.post("/modules/{module_id}/publish")
def publish_module(module_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        module = conn.execute("SELECT id FROM snmp_modules WHERE id = ?", (module_id,)).fetchone()
        if not module:
            raise HTTPException(status_code=404, detail="Module not found")
        conn.execute("UPDATE snmp_modules SET enabled = 1, updated_at = ? WHERE id = ?", (_now(), module_id))
        conn.commit()
        _audit(_user, "MONITORING_MODULE_PUBLISHED", f"Published monitoring module {module_id}", target_type="snmp_module", target_id=module_id)
        return {"status": "PUBLISHED", "module_id": module_id}
    finally:
        conn.close()


@router.get("/collectors")
def list_collectors(_user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM monitoring_collectors ORDER BY code").fetchall()
        records = [_dict(row) for row in rows]
        applied_configs = _latest_applied_collector_configs(conn)
        has_enabled_primary_local = any(
            _collector_is_enabled(item.get("enabled")) and _is_primary_local_collector(item)
            for item in records
        )
        local_runtime = (
            _probe_local_collector_runtime(include_collection_probe_data=True)
            if has_enabled_primary_local
            else None
        )
        hardware_poller = _load_hardware_poller_summary(conn) if has_enabled_primary_local else None
        if local_runtime is not None and hardware_poller is not None:
            local_runtime["hardware_poller"] = hardware_poller
        collection_data = (local_runtime or {}).pop("_collection_probe_data", None)
        return {
            "items": [
                _safe_collector_view(
                    item,
                    local_runtime=local_runtime if _is_primary_local_collector(item) else None,
                    collection_probe=_collection_probe_for_collector(
                        item,
                        collection_data if _is_primary_local_collector(item) else None,
                        applied_configs.get(str(item.get("id") or "")),
                        hardware_poller=hardware_poller if _is_primary_local_collector(item) else None,
                    ),
                )
                for item in records
            ]
        }
    finally:
        conn.close()


@router.get("/collectors/{collector_id}")
def get_collector(collector_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collector not found")
        return _safe_collector_view(row)
    finally:
        conn.close()


@router.patch("/collectors/{collector_id}")
def update_collector(collector_id: str, body: CollectorUpdateRequest | dict[str, Any], _user=require_role("Operator")):
    allowed = {"name", "site_id", "collector_type", "management_address", "remote_write_endpoint", "max_concurrency", "queue_disk_limit_mb", "enabled"}
    if isinstance(body, CollectorUpdateRequest):
        provided_fields = set(body.model_fields_set) & allowed
        raw_updates = {key: getattr(body, key) for key in provided_fields}
    elif isinstance(body, Mapping):
        filtered = {key: value for key, value in body.items() if key in allowed}
        if not filtered:
            raise HTTPException(status_code=422, detail="No collector fields to update")
        try:
            validated = CollectorUpdateRequest.model_validate(filtered)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        raw_updates = {key: getattr(validated, key) for key in filtered}
    else:
        raise HTTPException(status_code=422, detail="Invalid collector update payload")

    if not raw_updates:
        raise HTTPException(status_code=422, detail="No collector fields to update")

    updates: dict[str, Any] = {}
    for key, value in raw_updates.items():
        if value is None:
            continue
        if key == "name":
            cleaned_name = str(value).strip()
            if not cleaned_name:
                raise HTTPException(status_code=422, detail="name must not be empty")
            updates["name"] = cleaned_name
        elif key == "enabled":
            updates["enabled"] = _normalize_collector_enabled(value)
        elif key == "collector_type":
            updates["collector_type"] = _validate_collector_type(value)
        elif key == "remote_write_endpoint":
            if str(value) == "[REDACTED]":
                continue
            updates["remote_write_endpoint"] = _validate_remote_write_endpoint(str(value))
        else:
            updates[key] = value

    if not updates:
        raise HTTPException(status_code=422, detail="No collector fields to update")

    updates["updated_at"] = _now()
    conn = get_db_connection()
    enabled_changed = False
    try:
        current = conn.execute("SELECT enabled FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()
        if current is None:
            raise HTTPException(status_code=404, detail="Collector not found")
        if "enabled" in updates:
            enabled_changed = _collector_is_enabled(_dict(current).get("enabled")) != bool(updates["enabled"])
        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE monitoring_collectors SET {assignments} WHERE id = ?", tuple(updates.values()) + (collector_id,))
        conn.commit()
        updated_row = conn.execute("SELECT * FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()
        if not updated_row:
            raise HTTPException(status_code=404, detail="Collector not found")
        result = _safe_collector_view(updated_row)
        _audit(_user, "MONITORING_COLLECTOR_UPDATED", f"Updated monitoring collector {collector_id}", target_type="monitoring_collector", target_id=collector_id, details={"fields": sorted(updates)})
        if enabled_changed:
            try:
                from services.collector_sync_service import trigger_async_monitoring_sync

                trigger_async_monitoring_sync()
                result["configuration_sync"] = "SCHEDULED"
            except Exception:
                logger.exception("Failed to schedule collector configuration sync after enablement change")
                result["configuration_sync"] = "SCHEDULE_FAILED"
        return result
    finally:
        conn.close()


@router.delete("/collectors/{collector_id}")
def delete_collector(collector_id: str, _user=require_role("Operator")):
    if str(collector_id or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID:
        raise HTTPException(status_code=409, detail="Primary local collector cannot be deleted")
    conn = get_db_connection()
    removed_configs = 0
    try:
        row = conn.execute("SELECT id, code, enabled FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collector not found")
        collector = _dict(row)
        active_assignments = int(
            _dict(
                conn.execute(
                    "SELECT COUNT(*) AS count FROM monitoring_collection_assignments WHERE collector_id = ? AND enabled = 1",
                    (collector_id,),
                ).fetchone()
            ).get("count")
            or 0
        )
        config_count = int(
            _dict(
                conn.execute(
                    "SELECT COUNT(*) AS count FROM monitoring_config_versions WHERE collector_id = ?",
                    (collector_id,),
                ).fetchone()
            ).get("count")
            or 0
        )
        if active_assignments > 0:
            raise HTTPException(status_code=409, detail="Collector has active assignments and cannot be deleted")
        if config_count > 0 and _collector_is_enabled(collector.get("enabled")):
            raise HTTPException(
                status_code=409,
                detail="Disable the collector before deleting a collector with configuration history",
            )
        removed_configs = config_count
        if config_count > 0:
            conn.execute("DELETE FROM monitoring_collection_assignments WHERE collector_id = ? AND enabled = 0", (collector_id,))
            conn.execute("DELETE FROM monitoring_target_snapshots WHERE collector_id = ?", (collector_id,))
            conn.execute("DELETE FROM monitoring_config_versions WHERE collector_id = ?", (collector_id,))
        conn.execute("DELETE FROM monitoring_collectors WHERE id = ?", (collector_id,))
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Collector deletion failed: {exc}") from exc
    finally:
        conn.close()

    artifact_dir_cleaned = False
    try:
        isolated_dir = collector_artifact_root(_artifact_base_root(), collector_id)
        if isolated_dir.is_dir() and isolated_dir != Path(_artifact_base_root()).resolve():
            shutil.rmtree(isolated_dir, ignore_errors=True)
            artifact_dir_cleaned = True
    except Exception:
        logger.warning("Failed to clean artifact directory for deleted collector %s", collector_id, exc_info=True)

    _audit(
        _user,
        "MONITORING_COLLECTOR_DELETED",
        f"Deleted monitoring collector {collector_id}",
        target_type="monitoring_collector",
        target_id=collector_id,
        details={
            "code": collector.get("code", ""),
            "removed_config_versions": removed_configs,
            "artifact_dir_cleaned": artifact_dir_cleaned,
        },
    )
    return {"id": collector_id, "deleted": True}


@router.post("/collectors")
def create_collector(body: CollectorRequest, _user=require_role("Operator")):
    cleaned_name = str(body.name or "").strip()
    if not cleaned_name:
        raise HTTPException(status_code=422, detail="name must not be empty")
    collector_type = _validate_collector_type(body.collector_type)
    remote_write_endpoint = _validate_remote_write_endpoint(body.remote_write_endpoint)
    collector_id = f"collector-{uuid.uuid4().hex[:16]}"
    now = _now()
    conn = get_db_connection()
    try:
        conn.execute(
            """INSERT INTO monitoring_collectors
               (id, name, code, site_id, collector_type, enabled, management_address,
                remote_write_endpoint, max_concurrency, queue_disk_limit_mb, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (collector_id, cleaned_name, body.code, body.site_id, collector_type, int(body.enabled),
             body.management_address, remote_write_endpoint, body.max_concurrency,
             body.queue_disk_limit_mb, now, now),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Collector already exists or is invalid: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_COLLECTOR_CREATED", f"Created monitoring collector {collector_id}", target_type="monitoring_collector", target_id=collector_id, details={"code": body.code})
    record = {
        "id": collector_id,
        **body.model_dump(),
        "name": cleaned_name,
        "collector_type": collector_type,
        "remote_write_endpoint": remote_write_endpoint,
        "status": "UNKNOWN",
        "created_at": now,
        "updated_at": now,
    }
    return _safe_collector_view(record)


@router.post("/collectors/{collector_id}/test")
def test_collector(collector_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id, code, enabled, collector_type, last_heartbeat_at FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collector not found")
        item = _dict(row)
        if not _collector_is_enabled(item.get("enabled")):
            return {
                "collector_id": collector_id,
                "status": "DISABLED",
                "runtime_status": "DISABLED",
                "runtime_probe": "NOT_RUN",
                "runtime_checked_at": None,
                "runtime_components": {},
                "last_heartbeat_at": item.get("last_heartbeat_at"),
            }

        if _is_primary_local_collector(item):
            runtime = _probe_local_collector_runtime()
            return {
                "collector_id": collector_id,
                "status": "PASS" if runtime["runtime_status"] == "ONLINE" else "FAILED",
                **runtime,
                "last_heartbeat_at": item.get("last_heartbeat_at"),
            }

        if str(item.get("collector_type") or "LOCAL").strip().upper() == "LOCAL":
            return {
                "collector_id": collector_id,
                "status": "UNKNOWN",
                "runtime_status": "UNKNOWN",
                "runtime_probe": "SECONDARY_LOCAL_PROBE_NOT_CONFIGURED",
                "runtime_checked_at": None,
                "runtime_components": {},
                "last_heartbeat_at": item.get("last_heartbeat_at"),
            }

        return {
            "collector_id": collector_id,
            "status": "UNKNOWN",
            "runtime_status": "UNKNOWN",
            "runtime_probe": "HEARTBEAT_NOT_CONFIGURED",
            "runtime_checked_at": None,
            "runtime_components": {},
            "last_heartbeat_at": item.get("last_heartbeat_at"),
        }
    finally:
        conn.close()


@router.post("/collectors/{collector_id}/validate")
def validate_collector_config(collector_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT config_version, status, artifact_path, manifest_json, checksum FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC LIMIT 1", (collector_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collector configuration not found")
        item = _dict(row)
        manifest = _parse_json(item.get("manifest_json"), {})
        errors = []
        if not manifest.get("schema_version"):
            errors.append("MANIFEST_SCHEMA_MISSING")
        if int(manifest.get("config_version") or 0) != int(item.get("config_version") or 0):
            errors.append("MANIFEST_VERSION_MISMATCH")
        if item.get("artifact_path"):
            try:
                validate_artifact(str(item["artifact_path"]))
            except CompileError as exc:
                errors.append(str(exc))
        return {"collector_id": collector_id, "config_version": item.get("config_version"), "valid": not errors, "errors": errors, "status": item.get("status")}
    finally:
        conn.close()


@router.get("/collection-plans")
def list_monitoring_plans(_user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM monitoring_collection_plans ORDER BY name").fetchall()
        result = []
        for row in rows:
            item = _dict(row)
            item["config"] = _parse_json(item.pop("config_json", "{}"), {})
            item["is_canonical"] = _is_canonical_plan(item)
            result.append(item)
        return {"items": result}
    finally:
        conn.close()


@router.get("/collection-plans/{plan_id}/preview")
def preview_monitoring_plan(plan_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        plan = conn.execute("SELECT * FROM monitoring_collection_plans WHERE id = ?", (plan_id,)).fetchone()
        if not plan:
            raise HTTPException(status_code=404, detail="Collection plan not found")
        row = _dict(plan)
        config = _parse_json(row.pop("config_json", "{}"), {})
        row["is_canonical"] = _is_canonical_plan(row)
        try:
            device_sql = """
                SELECT d.*,
                       COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site_name
                FROM devices d
                LEFT JOIN sites s ON (s.id = d.site_id OR s.id = d.site OR s.site_code = d.site OR s.site_name = d.site)
                WHERE (d.status IS NULL OR LOWER(d.status) IN ('online', 'offline'))
            """
            monitoring_scope = _asset_scope(conn, _user)
            scope_sql, device_params = _device_scope_filter(monitoring_scope, "d")
            if scope_sql:
                device_sql += f" AND ({scope_sql})"
            devices = conn.execute(device_sql, device_params).fetchall()
        except Exception:
            conn.rollback()
            # Read-only preview remains useful on an installation where CMDB
            # access is temporarily unavailable; the compile/apply path still
            # fails closed when it needs real device rows.
            devices = []
        entries = config.get("modules") if isinstance(config, dict) else []
        module_rows = {
            str(item["module_key"]): _dict(item)
            for item in conn.execute("SELECT * FROM snmp_modules WHERE enabled = 1").fetchall()
            if item["module_key"]
        }
        variant_rows = {
            str(item["variant_key"]): _dict(item)
            for item in conn.execute("SELECT * FROM snmp_module_variants WHERE enabled = 1").fetchall()
            if item["variant_key"]
        }
        matched_devices = []
        matched_variants: dict[str, int] = {}
        for device_row in devices:
            device = _dict(device_row)
            if not plan_target_matches_device(device, config):
                continue
            selected = []
            if isinstance(entries, list):
                for raw_entry in entries:
                    if not isinstance(raw_entry, dict) or raw_entry.get("enabled", True) is False:
                        continue
                    entry = _dict(raw_entry)
                    if not plan_entry_matches_device(entry, device):
                        continue
                    variant_key = str(entry.get("variant") or entry.get("variant_key") or "")
                    variant = variant_rows.get(variant_key) or {}
                    module_key = str(entry.get("module") or entry.get("module_key") or "")
                    module = module_rows.get(module_key) or {}
                    if variant and not variant_matches_device(variant, device, module):
                        continue
                    selected.append(entry)
            if not selected:
                continue
            for entry in selected:
                variant_key = str(entry.get("variant") or entry.get("variant_key") or "")
                if variant_key:
                    matched_variants[variant_key] = matched_variants.get(variant_key, 0) + 1
            match_reasons: set[str] = set()
            for entry in selected:
                variant_key = str(entry.get("variant") or entry.get("variant_key") or "")
                module_key = str(entry.get("module") or entry.get("module_key") or "")
                variant = variant_rows.get(variant_key) or {}
                module = module_rows.get(module_key) or {}
                reason = plan_entry_match_reason(entry, device)
                variant_reason = variant_match_reason(variant, device, module)
                match_reasons.add(reason if variant_reason == "variant scope unrestricted" else f"{reason}; {variant_reason}")
            matched_devices.append({
                "id": device.get("id"),
                "hostname": device.get("hostname") or device.get("id"),
                "vendor": device.get("vendor") or "",
                "platform": device.get("platform") or device.get("cli_platform") or "",
                "variants": sorted({str(entry.get("variant") or entry.get("variant_key") or "") for entry in selected if entry.get("variant") or entry.get("variant_key")}),
                "match_reasons": sorted(match_reasons),
            })
        coverage = {
            "target_count": len(matched_devices),
            "variant_hits": matched_variants,
            "unmatched_online_devices": max(len(devices) - len(matched_devices), 0),
        }
        return {"plan": {**row, "config": config, "coverage": coverage}, "preview": "read-only"}
    finally:
        conn.close()


@router.post("/collection-plans/{plan_id}/compile-test")
def compile_test_monitoring_plan(plan_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM monitoring_collection_plans WHERE id = ?", (plan_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collection plan not found")
        plan = _dict(row)
        config = _parse_json(plan.get("config_json"), {})
        modules = conn.execute("SELECT * FROM snmp_modules WHERE enabled = 1").fetchall()
        variants = conn.execute("SELECT * FROM snmp_module_variants WHERE enabled = 1").fetchall()
        entries = config.get("modules") if isinstance(config, dict) else []
        errors: list[str] = []
        if not isinstance(entries, list) or not entries:
            errors.append("PLAN_HAS_NO_MODULES")
        module_keys = {str(_dict(item).get("module_key") or "") for item in modules}
        variant_keys = {str(_dict(item).get("variant_key") or "") for item in variants}
        variant_statuses = {str(_dict(item).get("variant_key") or ""): str(_dict(item).get("status") or "DRAFT").upper() for item in variants}
        for entry in entries if isinstance(entries, list) else []:
            item = _dict(entry)
            if str(item.get("module") or item.get("module_key") or "") not in module_keys:
                errors.append(f"MODULE_NOT_FOUND:{item.get('module') or item.get('module_key')}")
            if str(item.get("variant") or item.get("variant_key") or "") not in variant_keys:
                errors.append(f"MODULE_VARIANT_NOT_FOUND:{item.get('variant') or item.get('variant_key')}")
            elif variant_statuses.get(str(item.get("variant") or item.get("variant_key") or "")) not in {"TESTED", "PUBLISHED"}:
                errors.append(f"MODULE_VARIANT_NOT_PUBLISHED:{item.get('variant') or item.get('variant_key')}")
            try:
                interval = duration_seconds(item.get("interval", 60), field="interval")
                timeout = duration_seconds(item.get("scrape_timeout", item.get("scrape_timeout_seconds", SNMP_COLLECTION_TIMEOUT_SECONDS)), field="scrape_timeout")
                if timeout >= interval:
                    errors.append("TIMEOUT_INVALID")
            except CompileError as exc:
                errors.append(str(exc))
        try:
            render_exporter_modules(
                [{"variant_key": _dict(item).get("variant") or _dict(item).get("variant_key"), "enabled": _dict(item).get("enabled", True)} for item in entries if isinstance(item, dict)],
                modules=[_dict(item) for item in modules],
                variants=[_dict(item) for item in variants],
            )
        except CompileError as exc:
            errors.append(str(exc))
        target_scope = config.get("target_scope") if isinstance(config, dict) and isinstance(config.get("target_scope"), dict) else {}
        target_ips = {str(value).strip() for value in (config.get("target_ips") or []) if str(value).strip()} if isinstance(config, dict) else set()
        target_device_ids = {str(value).strip() for value in (config.get("device_ids") or []) if str(value).strip()} if isinstance(config, dict) else set()
        matched_targets: list[dict[str, Any]] = []
        if target_scope or target_ips or target_device_ids:
            device_rows = conn.execute(
                "SELECT id, hostname, ip_address, management_address, vendor, platform, cli_platform, model, version, os_version, firmware_version, role, device_role, device_category, site, site_id, status FROM devices WHERE status IS NULL OR LOWER(status) = 'online'"
            ).fetchall()
            module_lookup = {str(_dict(item).get("module_key") or ""): _dict(item) for item in modules}
            variant_lookup = {str(_dict(item).get("variant_key") or ""): _dict(item) for item in variants}
            try:
                from services.tag_service import get_device_tags
            except Exception:
                get_device_tags = None
            for device_row in device_rows:
                item = _dict(device_row)
                if get_device_tags:
                    try:
                        item["tag_ids"] = [str(tag.get("id") or "") for tag in get_device_tags(conn, str(item.get("id") or "")) if tag.get("id")]
                    except Exception:
                        item["tag_ids"] = []
                if plan_target_matches_device(item, {"target_scope": target_scope, "target_ips": target_ips, "device_ids": target_device_ids}):
                    scope_matches = []
                    for raw_entry in entries if isinstance(entries, list) else []:
                        entry = _dict(raw_entry)
                        if entry.get("enabled", True) is False or not plan_entry_matches_device(entry, item):
                            continue
                        variant_key = str(entry.get("variant") or entry.get("variant_key") or "")
                        module_key = str(entry.get("module") or entry.get("module_key") or "")
                        variant = variant_lookup.get(variant_key) or {}
                        module = module_lookup.get(module_key) or {}
                        if variant and variant_matches_device(variant, item, module):
                            scope_matches.append(variant_key)
                    if entries and not scope_matches:
                        errors.append(f"MODULE_VARIANT_SCOPE_NO_MATCH:{item.get('id')}")
                    matched_targets.append({
                        "id": item.get("id"),
                        "hostname": item.get("hostname") or item.get("id"),
                        "ip_address": item.get("ip_address") or item.get("management_address"),
                        "platform": item.get("platform") or "",
                    })
            known_ips = {str(item.get("ip_address") or "").strip() for item in matched_targets}
            missing_ips = sorted(target_ips - known_ips)
            errors.extend(f"TARGET_IP_NOT_FOUND:{value}" for value in missing_ips)
            if target_device_ids and not matched_targets:
                errors.append("TARGET_DEVICE_NOT_FOUND")
        return {
            "plan_id": plan_id,
            "valid": not errors,
            "errors": sorted(set(errors)),
            "module_count": len(entries) if isinstance(entries, list) else 0,
            "target_count": len(matched_targets) if (target_scope or target_ips or target_device_ids) else None,
            "targets": matched_targets,
        }
    finally:
        conn.close()


@router.post("/collection-plans")
def create_monitoring_plan(body: PlanRequest, _user=require_role("Operator")):
    plan_id = f"plan-{uuid.uuid4().hex[:16]}"
    now = _now()
    conn = get_db_connection()
    try:
        conn.execute(
            """INSERT INTO monitoring_collection_plans
               (id, name, cli_platform, description, config_json, enabled, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (plan_id, body.name, body.cli_platform, body.description, json.dumps(body.config, ensure_ascii=False), int(body.enabled), now, now),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Collection plan already exists or is invalid: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_PLAN_CREATED", f"Created monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"name": body.name, "cli_platform": body.cli_platform, "module_count": len(body.config.get("modules") or [])})
    return {"id": plan_id, "name": body.name, "cli_platform": body.cli_platform, "description": body.description, "config": body.config, "enabled": body.enabled, "created_at": now, "updated_at": now}


@router.put("/collection-plans/{plan_id}")
def update_monitoring_plan(plan_id: str, body: PlanRequest, _user=require_role("Operator")):
    now = _now()
    conn = get_db_connection()
    try:
        existing = conn.execute("SELECT id FROM monitoring_collection_plans WHERE id = ?", (plan_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Collection plan not found")
        conn.execute(
            """UPDATE monitoring_collection_plans
                  SET name = ?, cli_platform = ?, description = ?, config_json = ?, enabled = ?, updated_at = ?
                WHERE id = ?""",
            (body.name, body.cli_platform, body.description, json.dumps(body.config, ensure_ascii=False), int(body.enabled), now, plan_id),
        )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Collection plan update failed: {exc}") from exc
    finally:
        conn.close()
    _audit(_user, "MONITORING_PLAN_UPDATED", f"Updated monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"name": body.name, "cli_platform": body.cli_platform, "module_count": len(body.config.get("modules") or [])})
    return {"id": plan_id, "name": body.name, "cli_platform": body.cli_platform, "description": body.description, "config": body.config, "enabled": body.enabled, "updated_at": now}


@router.post("/collection-plans/{plan_id}/apply")
def apply_monitoring_plan(plan_id: str, _user=require_role("Operator")):
    """Save-and-apply entry point for the normal plan workflow.

    Users do not need to reason about the intermediate compiler state.  The
    control plane still keeps the versioned compile/publish records and calls
    the same audited operations used by collector administration.
    """

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, name, enabled FROM monitoring_collection_plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collection plan not found")
        if not bool(row["enabled"] if hasattr(row, "keys") else row[2]):
            raise HTTPException(status_code=409, detail="Disabled collection plan cannot be applied")
        monitoring_scope = _asset_scope(conn, _user, "update")
        scope_sql, scope_params = _device_scope_filter(monitoring_scope, "d")
        device_visibility = f" AND ({scope_sql})" if scope_sql else ""
        collector_rows = conn.execute(
            f"""SELECT c.id, c.site_id, c.collector_type FROM monitoring_collectors c
                WHERE c.enabled = 1 AND EXISTS (
                    SELECT 1 FROM devices d
                     WHERE 1 = 1{device_visibility}
                       AND (c.id = 'collector-local' OR c.site_id IS NULL OR c.site_id = ''
                            OR c.site_id IN (d.site_id, d.site))
                ) ORDER BY c.id""",
            scope_params,
        ).fetchall()
        collector_records = [_dict(item) for item in collector_rows]
        for collector_record in collector_records:
            _assert_collector_mutation_scope(conn, collector_record, _user)
        collectors = [str(item.get("id") or "") for item in collector_records if item.get("id")]
    finally:
        conn.close()

    if not collectors:
        raise HTTPException(status_code=409, detail="No enabled collector is available")
    results = []
    try:
        for collector_id in collectors:
            compiled = compile_collector(collector_id, _user=_user)
            published = publish_collector(collector_id, _user=_user)
            results.append({"collector_id": collector_id, "config_version": published.get("config_version"), "status": published.get("status"), "assignment_count": compiled.get("assignment_count", 0)})
    except HTTPException as exc:
        detail = exc.detail
        raise HTTPException(status_code=exc.status_code, detail={"code": "PLAN_APPLY_FAILED", "plan_id": plan_id, "collector_results": results, "cause": detail}) from exc
    _audit(
        _user,
        "MONITORING_PLAN_APPLIED",
        f"Applied monitoring collection plan {plan_id}",
        target_type="monitoring_collection_plan",
        target_id=plan_id,
        details={"plan_id": plan_id, "collector_count": len(results), "status": "APPLIED"},
    )
    return {"plan_id": plan_id, "status": "APPLIED", "collectors": results}


@router.delete("/collection-plans/{plan_id}")
def delete_monitoring_plan(plan_id: str, _user=require_role("Operator")):
    """Delete a plan and the assignments compiled exclusively from it.

    Assignments do not have a database foreign key to plans, so they must be
    removed in the same transaction; otherwise a deleted plan could continue
    to be collected until a later compilation run.
    """
    conn = get_db_connection()
    try:
        existing = conn.execute("SELECT id, name FROM monitoring_collection_plans WHERE id = ?", (plan_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Collection plan not found")
        existing_plan = _dict(existing)
        if _is_canonical_plan(existing_plan):
            raise HTTPException(status_code=409, detail="The canonical SNMP baseline plan cannot be deleted")
        removed_assignments = conn.execute(
            "DELETE FROM monitoring_collection_assignments WHERE source_type = ? AND source_plan_id = ?",
            ("PLAN", plan_id),
        ).rowcount
        conn.execute("DELETE FROM monitoring_collection_plans WHERE id = ?", (plan_id,))
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Collection plan deletion failed: {exc}") from exc
    finally:
        conn.close()
    plan = _dict(existing)
    _audit(_user, "MONITORING_PLAN_DELETED", f"Deleted monitoring collection plan {plan_id}", target_type="monitoring_collection_plan", target_id=plan_id, details={"name": plan.get("name", ""), "removed_assignment_count": removed_assignments or 0})
    return {"id": plan_id, "deleted": True, "removed_assignment_count": removed_assignments or 0}


@router.get("/assignments")
def list_assignments(collector_id: str | None = Query(default=None), asset_id: str | None = Query(default=None), _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        clauses, params = ["1=1"], []
        monitoring_scope = _asset_scope(conn, _user)
        scope_sql, scope_params = _device_scope_filter(monitoring_scope, "d")
        join = " JOIN devices d ON COALESCE(NULLIF(d.asset_id, ''), d.id) = a.asset_id"
        if scope_sql:
            clauses.append(scope_sql)
            params.extend(scope_params)
        if collector_id:
            clauses.append("a.collector_id = ?"); params.append(collector_id)
        if asset_id:
            clauses.append("(a.asset_id = ? OR d.id = ?)")
            params.extend([asset_id, asset_id])
        rows = conn.execute(f"SELECT a.* FROM monitoring_collection_assignments a{join} WHERE {' AND '.join(clauses)} ORDER BY a.asset_id, a.module_variant_id", tuple(params)).fetchall()
        return {"items": [_dict(row) for row in rows]}
    finally:
        conn.close()


@router.get("/devices/{device_id}/assignments")
def device_assignments(device_id: str, _user=require_role("Viewer")):
    resolved = _assert_asset_visible(device_id, _user)
    target_asset_id = str((resolved or {}).get("resolved_asset_id") or device_id)
    return list_assignments(collector_id=None, asset_id=target_asset_id, _user=_user)


@router.get("/devices/{device_id}/snmp-discovery")
def device_snmp_discovery(device_id: str, _user=require_role("Viewer")):
    """Return device identity and native Python SNMP hardware discovery status."""
    _assert_asset_visible(device_id, _user)
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, asset_id, vendor, platform, model, version FROM devices "
            "WHERE id = ? OR NULLIF(asset_id, '') = ?",
            (device_id, device_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Device not found")
        device = _dict(row)
        resolved_device_id = str(device.get("id") or device_id)
        runs: list[dict[str, Any]] = []
        active_sensor_count = 0
        component_classes: list[str] = []
        try:
            run_rows = conn.execute(
                """SELECT component_class, source_type, status, coverage_complete,
                          discovered_count, reason_code, started_at, finished_at
                     FROM snmp_hardware_discovery_runs
                    WHERE device_id = ?
                    ORDER BY finished_at DESC NULLS LAST, started_at DESC
                    LIMIT 20""",
                (resolved_device_id,),
            ).fetchall()
            for run_row in run_rows:
                item = _dict(run_row)
                runs.append({
                    "component_class": str(item.get("component_class") or ""),
                    "source_type": str(item.get("source_type") or ""),
                    "status": str(item.get("status") or ""),
                    "coverage_complete": bool(item.get("coverage_complete")),
                    "discovered_count": int(item.get("discovered_count") or 0),
                    "reason_code": str(item.get("reason_code") or ""),
                    "started_at": _valid_scrape_timestamp(item.get("started_at")),
                    "finished_at": _valid_scrape_timestamp(item.get("finished_at")),
                })
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass

        try:
            sensor_rows = conn.execute(
                """SELECT component_class, COUNT(*) AS count
                     FROM snmp_hardware_sensors
                    WHERE device_id = ?
                      AND COALESCE(lifecycle_status, 'active') = 'active'
                    GROUP BY component_class
                    ORDER BY component_class""",
                (resolved_device_id,),
            ).fetchall()
            for sensor_row in sensor_rows:
                item = _dict(sensor_row)
                cnt = int(item.get("count") or 0)
                active_sensor_count += cnt
                cls_name = str(item.get("component_class") or "")
                if cls_name:
                    component_classes.append(cls_name)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass

        if runs:
            run_statuses = {item["status"].lower() for item in runs}
            if "success" in run_statuses:
                discovery_status = "discovered"
                reason = "Hardware discovery is managed by the local Python SNMP poller"
            elif "partial" in run_statuses:
                discovery_status = "partial"
                reason = "Hardware discovery partially succeeded on the local Python SNMP poller"
            elif "failed" in run_statuses:
                discovery_status = "failed"
                reason = "Latest local Python SNMP hardware discovery run failed"
            else:
                discovery_status = "not_supported"
                reason = "No matching hardware sensors were discovered for this device"
        elif active_sensor_count > 0:
            discovery_status = "discovered"
            reason = "Active hardware sensors are polled by the local Python SNMP poller"
        else:
            discovery_status = "not_run"
            reason = "Hardware discovery has not run yet on the local Python SNMP poller"

        return {
            "device_id": resolved_device_id,
            "status": discovery_status,
            "engine": "nexora_python_snmp_poller",
            "reason": reason,
            "identity": {
                key: device.get(key) or ""
                for key in ("vendor", "platform", "model", "version")
            },
            "hardware_discovery": {
                "last_run_at": runs[0]["finished_at"] if runs else None,
                "active_sensor_count": active_sensor_count,
                "component_classes": component_classes,
                "runs": runs,
            },
            "metrics": {},
            "interface": {},
            "exporter_module": {},
        }
    finally:
        conn.close()


@router.post("/devices/{device_id}/preview-assignments")
def preview_device_assignments(device_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        device = conn.execute(
            "SELECT * FROM devices WHERE id = ? OR NULLIF(asset_id, '') = ?",
            (device_id, device_id),
        ).fetchone()
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")
        _assert_asset_visible(device_id, _user)
        device_item = _dict(device)
        resolved_device_id = str(device_item.get("id") or "")
        resolved_asset_id = str(device_item.get("asset_id") or resolved_device_id)
        target_collector_id = str(device_item.get("collector_id") or PRIMARY_LOCAL_COLLECTOR_ID)
        inputs = _coerce_compile_inputs(_load_compile_inputs(conn, target_collector_id, _user))
        device_rows = [
            dict(item)
            for item in inputs.snmp_devices
            if str(item.get("id") or "") == resolved_device_id
            or str(item.get("asset_id") or "") == resolved_asset_id
        ] or [device_item]
        device_rows[0].setdefault("collector_id", target_collector_id)
        assignments = build_assignments(
            device_rows,
            inputs.plans,
            inputs.modules,
            inputs.variants,
            inputs.collectors,
            credential_aliases=inputs.credential_aliases,
        )
        return {"device_id": device_id, "items": assignments}
    except CompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        conn.close()


def _apply_resolved_snmpv3(item: dict[str, Any], snmp: Mapping[str, Any]) -> None:
    """Overlay a resolved (Vault-aware) SNMPv3 profile onto a compiler credential."""
    for target, source in (
        ("username", "username"),
        ("security_level", "security_level"),
        ("auth_protocol", "auth_protocol"),
        ("auth_password", "auth_password"),
        ("priv_protocol", "priv_protocol"),
        ("priv_password", "priv_password"),
        ("context_name", "context_name"),
    ):
        value = snmp.get(source)
        if value not in (None, ""):
            item[target] = str(value)
    if item.get("auth_password"):
        item["password"] = item["auth_password"]


def _sync_compile_skip_alerts(collector_id: str, skipped_devices: list[dict[str, str]]) -> None:
    """Review #38: raise one alert per skipped device and close resolved ones."""
    try:
        from services.background_monitor_service import _db_quick, set_alert_state
    except Exception:
        return
    prefix = f"collector_target_skipped:{collector_id}:"
    current: dict[str, dict[str, str]] = {}
    for item in skipped_devices or []:
        device_key = str(item.get("device_id") or item.get("asset_id") or item.get("hostname") or "").strip()
        if device_key:
            current[prefix + device_key] = item
    for dedupe_key, item in current.items():
        try:
            label = item.get("hostname") or item.get("asset_id") or item.get("device_id")
            set_alert_state(
                dedupe_key, True, "major", "Collector Target Skipped",
                f"{label} 的采集配置无效，已从采集器 {collector_id} 的下发目标中跳过：{str(item.get('error') or '')[:300]}",
                str(item.get("device_id") or ""), status="active", source="monitoring_compiler",
            )
        except Exception as exc:
            logger.warning("[CollectorCompile] Could not raise skipped-target alert %s (%s)", dedupe_key, type(exc).__name__)
    try:
        open_rows = _db_quick(
            "SELECT dedupe_key, device_id FROM alert_events WHERE resolved_at IS NULL AND dedupe_key LIKE ?",
            (prefix + "%",), fetchall=True,
        ) or []
    except Exception:
        open_rows = []
    for row in open_rows:
        dedupe_key = str(row["dedupe_key"] or "")
        if not dedupe_key.startswith(prefix) or dedupe_key in current:
            continue
        try:
            set_alert_state(
                dedupe_key, False, "major", "Collector Target Skipped",
                f"采集器 {collector_id} 已重新为该设备生成采集目标",
                str(row["device_id"] or ""), status="resolved", notify=False, source="monitoring_compiler",
            )
        except Exception as exc:
            logger.warning("[CollectorCompile] Could not resolve skipped-target alert %s (%s)", dedupe_key, type(exc).__name__)


def _load_compile_inputs(conn, collector_id: str, user: Any = None) -> CompileInputs:
    del user  # Collector inputs are bounded by collector scope, never a single caller's RackScope.
    collector_row = conn.execute(
        "SELECT id, site_id, collector_type, enabled FROM monitoring_collectors WHERE id = ?",
        (collector_id,),
    ).fetchone()
    collector_record = _dict(collector_row) if collector_row else {"id": collector_id, "site_id": ""}
    is_primary_collector = str(collector_id or "").strip() == PRIMARY_LOCAL_COLLECTOR_ID
    collector_site_id = str(collector_record.get("site_id") or "").strip()

    device_sql = """
        SELECT d.*,
               COALESCE(profile.verification_status, '') AS snmp_profile_verification_status,
               COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site_name
        FROM devices d
        LEFT JOIN snmp_metric_profiles profile ON profile.id = d.snmp_metric_profile_id
        LEFT JOIN sites s ON (s.id = d.site_id OR s.id = d.site OR s.site_code = d.site OR s.site_name = d.site)
        WHERE d.status IS NULL OR LOWER(d.status) IN ('online', 'offline')
    """
    # Review #39: offline devices keep their scrape targets (they report up=0),
    # so an online/offline flip no longer forces a full recompile + reload.
    devices = [_dict(row) for row in conn.execute(device_sql).fetchall()]

    servers: list[dict[str, Any]] = []
    if is_primary_collector or collector_site_id:
        physical_scope_clause = " AND pa.site_id = ?" if not is_primary_collector else ""
        device_scope_clause = (
            " AND (NULLIF(d.site_id, '') = ? OR NULLIF(d.site, '') = ?)"
            if not is_primary_collector
            else ""
        )
        server_sql = """
            SELECT pa.id, 'server' AS asset_type, pa.management_ip, pa.hostname, pa.platform, pa.status,
                   COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), '') AS site_name,
                   pa.site_id, 'tenant-default' AS tenant_id
            FROM physical_assets pa
            LEFT JOIN sites s ON s.id = pa.site_id
            WHERE pa.asset_type = 'server'
              AND (pa.status IS NULL OR pa.status = 'active' OR pa.status = 'in_production' OR pa.status = 'online')
              {physical_scope_clause}
            UNION
            SELECT COALESCE(NULLIF(d.asset_id, ''), d.id) AS id, 'server' AS asset_type, d.ip_address AS management_ip, d.hostname, d.platform, d.status,
                   COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site_name,
                   d.site_id, COALESCE(d.tenant_id, 'tenant-default') AS tenant_id
            FROM devices d
            LEFT JOIN sites s ON (s.id = d.site_id OR s.id = d.site OR s.site_code = d.site OR s.site_name = d.site)
            WHERE (d.role = 'server' OR LOWER(COALESCE(d.device_category, '')) LIKE ? OR LOWER(COALESCE(d.platform, '')) IN ('linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows', 'windows_server'))
              AND (d.status IS NULL OR LOWER(d.status) IN ('online', 'offline', 'active'))
              {device_scope_clause}
        """.format(
            physical_scope_clause=physical_scope_clause,
            device_scope_clause=device_scope_clause,
        )
        server_params: tuple[Any, ...] = (
            ('%server%',)
            if is_primary_collector
            else (collector_site_id, '%server%', collector_site_id, collector_site_id)
        )
        try:
            servers = [_dict(row) for row in conn.execute(server_sql, server_params).fetchall()]
        except Exception as exc:
            conn.rollback()
            logger.warning("[CollectorCompile] Failed to query server targets: %s", exc, exc_info=True)
            servers = []

    interface_sql = """
        SELECT COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') AS tenant_id,
               COALESCE(NULLIF(d.asset_id, ''), d.id) AS asset_id,
               i.if_index,
               i.interface_name, i.interface_role,
               i.utilization_warn_pct, i.utilization_high_pct,
               i.utilization_critical_pct
        FROM interfaces i
        JOIN devices d ON d.id = i.device_id
        WHERE (d.status IS NULL OR LOWER(d.status) IN ('online', 'offline'))
    """
    interface_params: tuple[Any, ...] = ()
    if not is_primary_collector and collector_site_id:
        interface_sql += " AND (NULLIF(d.site_id, '') = ? OR NULLIF(d.site, '') = ?)"
        interface_params = (collector_site_id, collector_site_id)
    try:
        interface_profiles = [
            _dict(row) for row in conn.execute(interface_sql, interface_params).fetchall()
        ]
    except Exception as exc:
        # Keep legacy installations compilable while their schema migration is
        # pending; the dashboard still receives safe default interface labels.
        conn.rollback()
        logger.warning("[CollectorCompile] Failed to query interface profiles: %s", exc)
        interface_profiles = []
    modules = [_dict(row) for row in conn.execute("SELECT * FROM snmp_modules WHERE enabled = 1").fetchall()]
    variants = [_dict(row) for row in conn.execute("SELECT * FROM snmp_module_variants WHERE enabled = 1").fetchall()]
    collectors = [_dict(row) for row in conn.execute("SELECT * FROM monitoring_collectors WHERE enabled = 1").fetchall()]
    plans = [_dict(row) for row in conn.execute("SELECT * FROM monitoring_collection_plans WHERE enabled = 1").fetchall()]
    credentials = []
    try:
        credentials = []
        for row in conn.execute("""SELECT id, credential_type, username, snmp_community,
                                         encrypted_password, snmp_security_level,
                                         snmp_auth_protocol, snmp_auth_password,
                                         snmp_priv_protocol, snmp_priv_password,
                                         snmp_context_name
                                    FROM credentials
                                   WHERE LOWER(COALESCE(credential_type, '')) LIKE 'snmp%'""").fetchall():
            item = _dict(row)
            # Secrets are decrypted only inside the compiler boundary so they
            # can be written to the protected collector artifact.  They are
            # never placed in assignments, labels, manifests, or responses.
            item["community"] = decrypt_credential(item.pop("snmp_community", "") or "") or ""
            item["password"] = decrypt_credential(item.pop("encrypted_password", "") or "") or ""
            item["auth_protocol"] = item.pop("snmp_auth_protocol", "SHA") or "SHA"
            item["security_level"] = item.pop("snmp_security_level", "authPriv") or "authPriv"
            item["priv_protocol"] = item.pop("snmp_priv_protocol", "AES") or "AES"
            item["context_name"] = item.pop("snmp_context_name", "") or ""
            item["priv_password"] = decrypt_credential(item.pop("snmp_priv_password", "") or "") or ""
            item["auth_password"] = decrypt_credential(item.pop("snmp_auth_password", "") or "") or ""
            if item.get("auth_password"):
                item["password"] = item["auth_password"]
            credentials.append(item)
    except Exception:
        conn.rollback()
        try:
            # Fallback for environments where snmpv3 columns are not present yet
            for row in conn.execute("""SELECT id, credential_type, username, snmp_community, encrypted_password
                                         FROM credentials
                                        WHERE LOWER(COALESCE(credential_type, '')) LIKE 'snmp%'""").fetchall():
                item = _dict(row)
                item["community"] = decrypt_credential(item.pop("snmp_community", "") or "") or ""
                item["password"] = decrypt_credential(item.pop("encrypted_password", "") or "") or ""
                item["auth_protocol"] = "SHA"
                item["security_level"] = "authPriv"
                item["priv_protocol"] = "AES"
                item["context_name"] = ""
                item["priv_password"] = ""
                item["auth_password"] = ""
                credentials.append(item)
        except Exception:
            conn.rollback()
            credentials = []
    aliases = {str(item["id"]): opaque_auth_alias(str(item["id"])) for item in credentials if item.get("id")}
    snmp_devices = []
    missing_snmp_credentials = []
    for device in devices:
        if str(device.get("role") or "").lower() == "server" or "server" in str(device.get("device_category") or "").lower():
            continue
        explicit_collector = str(device.get("collector_id") or "").strip()
        if not explicit_collector:
            device_sites = {
                str(device.get("site_id") or "").strip(),
                str(device.get("site") or "").strip(),
            } - {""}
            if is_primary_collector:
                device["collector_id"] = PRIMARY_LOCAL_COLLECTOR_ID
            elif collector_site_id and collector_site_id in device_sites:
                device["collector_id"] = collector_id
            else:
                # Non-primary collectors must never grab unbound CMDB devices
                # that do not match their site_id.
                continue
        elif explicit_collector != collector_id:
            continue
        # The vault is the sole credential resolution boundary.  Do not read
        # device-local communities directly when a credential binding exists.
        try:
            resolved = resolve_collector_credentials(device)
            resolved_snmp = resolved.get("snmp") or {}
            # Review #41: scrape the same SNMP endpoint the hardware poller and
            # reachability probe use (credential snmp_server, else device IP).
            resolved_server = str(resolved_snmp.get("server") or "").strip()
            if resolved_server:
                device["snmp_target_address"] = resolved_server
            resolved_is_v3 = (
                str(resolved_snmp.get("version") or "").strip() == "3"
                and bool(resolved_snmp.get("configured"))
            )
            # SNMP credentials are independent from SSH credentials. Never
            # fall back to the device's management credential here.
            credential_id = str(device.get("snmp_credential_id") or "")
            resolved_community = str(resolved_snmp.get("community") or "")
            if not credential_id and resolved_is_v3:
                # Review #42: a Vault/device-local SNMPv3 profile without a
                # credential-center binding gets an opaque inline credential.
                asset_key = str(device.get("asset_id") or device.get("id") or "")
                credential_id = f"inline-snmpv3-{opaque_auth_alias(asset_key)}"
                device["snmp_credential_id"] = credential_id
                inline_v3 = {"id": credential_id, "credential_type": "snmpv3", "community": ""}
                _apply_resolved_snmpv3(inline_v3, resolved_snmp)
                credentials.append(inline_v3)
                aliases[credential_id] = opaque_auth_alias(credential_id)
            elif not credential_id and resolved_community:
                # Legacy/device-local SNMP Community is a valid alternative to
                # a credential-center binding. Keep it ephemeral and opaque so
                # the plaintext secret never enters assignments or the DB.
                asset_key = str(device.get("asset_id") or device.get("id") or "")
                credential_id = f"inline-snmp-{opaque_auth_alias(asset_key)}"
                device["snmp_credential_id"] = credential_id
                credentials.append({
                    "id": credential_id,
                    "credential_type": "snmpv2",
                    "community": resolved_community,
                })
                aliases[credential_id] = opaque_auth_alias(credential_id)
            if credential_id:
                for item in credentials:
                    if str(item.get("id") or "") == credential_id:
                        item["community"] = resolved_community or str(item.get("community") or "")
                        if resolved_is_v3:
                            # Review #42: SNMPv3 secrets come from the same
                            # Vault-aware resolver as v2c communities.
                            _apply_resolved_snmpv3(item, resolved_snmp)
                        break
            explicit_alias = str(device.get("auth_alias") or "")
            auth_alias = str(explicit_alias or aliases.get(credential_id) or "")
            if auth_alias or (credential_id and credential_id in aliases):
                snmp_devices.append(device)
            else:
                missing_snmp_credentials.append(
                    str(device.get("hostname") or device.get("ip_address") or device.get("id") or "unknown")
                )
        except Exception:
            # A legacy/incomplete CMDB row is left for the compiler to mark as
            # unconfigured; no plaintext fallback is introduced here.
            pass
    if missing_snmp_credentials:
        examples = ", ".join(missing_snmp_credentials[:5])
        logger.warning(
            "[CollectorCompile] Excluded %d online device(s) from SNMP collection because no SNMP credential/community is configured (examples: %s)",
            len(missing_snmp_credentials),
            examples,
        )
    try:
        from services.tag_service import get_device_tags
        for device in snmp_devices:
            device["tag_ids"] = [
                str(item.get("id") or "")
                for item in get_device_tags(conn, str(device.get("id") or ""))
                if item.get("id")
            ]
    except Exception:
        conn.rollback()
        for device in snmp_devices:
            device.setdefault("tag_ids", [])
    return CompileInputs(
        snmp_devices=snmp_devices,
        plans=plans,
        modules=modules,
        variants=variants,
        collectors=collectors,
        credentials=credentials,
        credential_aliases=aliases,
        servers=servers,
        interface_profiles=interface_profiles,
    )


def _prune_collector_retention(
    conn,
    collector_id: str,
    store_root: Path,
    *,
    is_primary_local: bool,
    latest_version: int | None = None,
) -> dict[str, int]:
    """Prune old artifact version dirs, temp leftovers, and stale DB target snapshots."""
    keep_count = _artifact_retention_count()
    protected_versions: set[int] = set()
    if latest_version is not None and int(latest_version) > 0:
        protected_versions.add(int(latest_version))
    try:
        applied_row = conn.execute(
            """SELECT MAX(config_version) AS v
                 FROM monitoring_config_versions
                WHERE collector_id = ? AND status = 'APPLIED'""",
            (collector_id,),
        ).fetchone()
        if applied_row and _dict(applied_row).get("v"):
            protected_versions.add(int(_dict(applied_row)["v"]))

        latest_row = conn.execute(
            "SELECT MAX(config_version) AS v FROM monitoring_config_versions WHERE collector_id = ?",
            (collector_id,),
        ).fetchone()
        if latest_row and _dict(latest_row).get("v"):
            protected_versions.add(int(_dict(latest_row)["v"]))

        lkg_rows = conn.execute(
            """SELECT DISTINCT config_version
                 FROM monitoring_target_snapshots
                WHERE collector_id = ? AND is_last_known_good = 1""",
            (collector_id,),
        ).fetchall()
        for row in lkg_rows:
            ver = _dict(row).get("config_version")
            if ver:
                protected_versions.add(int(ver))

        store = CollectorArtifactStore(store_root, create_runtime_dir=is_primary_local)
        for reader in (store.current_version, store.previous_version):
            try:
                ver = reader()
                if ver is not None and ver > 0:
                    protected_versions.add(ver)
            except ArtifactStoreError:
                pass

        fs_stats = store.prune(
            keep_count=keep_count,
            protected_versions=protected_versions,
        )

        snapshot_rows = conn.execute(
            """SELECT DISTINCT config_version
                 FROM monitoring_target_snapshots
                WHERE collector_id = ?
                ORDER BY config_version DESC""",
            (collector_id,),
        ).fetchall()
        snapshot_versions = [
            int(_dict(row)["config_version"])
            for row in snapshot_rows
            if _dict(row).get("config_version") is not None
        ]
        keep_db_versions = sorted(set(snapshot_versions[:keep_count]) | protected_versions)
        pruned_snapshots = 0
        if snapshot_versions:
            if keep_db_versions:
                placeholders = ",".join("?" for _ in keep_db_versions)
                cursor = conn.execute(
                    f"""DELETE FROM monitoring_target_snapshots
                         WHERE collector_id = ?
                           AND is_last_known_good = 0
                           AND config_version NOT IN ({placeholders})""",
                    (collector_id, *keep_db_versions),
                )
            else:
                cursor = conn.execute(
                    """DELETE FROM monitoring_target_snapshots
                        WHERE collector_id = ?
                          AND is_last_known_good = 0""",
                    (collector_id,),
                )
            pruned_snapshots = max(0, int(getattr(cursor, "rowcount", 0) or 0))
            conn.commit()
        return {**fs_stats, "pruned_snapshots": pruned_snapshots}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.warning(
            "[CollectorGC] Retention pruning failed for collector %s",
            collector_id,
            exc_info=True,
        )
        return {
            "pruned_versions": 0,
            "pruned_temps": 0,
            "pruned_legacy": 0,
            "pruned_snapshots": 0,
        }


@router.post("/collectors/{collector_id}/compile")
def compile_collector(collector_id: str, body: CompileRequest | None = None, _user=require_role("Operator")):
    compile_started = time.perf_counter()
    compile_succeeded = False
    assignment_count = 0
    conn = get_db_connection()
    try:
        collector = conn.execute("SELECT * FROM monitoring_collectors WHERE id = ?", (collector_id,)).fetchone()
        if not collector:
            raise HTTPException(status_code=404, detail="Collector not found")
        collector_item = _dict(collector)
        _assert_collector_mutation_scope(conn, collector_item, _user)
        collector_enabled = _collector_is_enabled(collector_item.get("enabled"))
        is_primary_local = _is_primary_local_collector(collector_item)
        inputs = _coerce_compile_inputs(_load_compile_inputs(conn, collector_id, _user))
        skipped_devices: list[dict[str, str]] = []
        if collector_enabled:
            # Review #38: a single bad device is skipped and reported instead
            # of failing the whole collector compile.
            assignments, skipped_devices = build_assignments_isolated(
                inputs.snmp_devices,
                inputs.plans,
                inputs.modules,
                inputs.variants,
                inputs.collectors,
                credential_aliases=inputs.credential_aliases,
            )
            if skipped_devices:
                logger.warning(
                    "[CollectorCompile] Skipped %d device(s) with invalid collection settings for collector %s (examples: %s)",
                    len(skipped_devices),
                    collector_id,
                    ", ".join(f"{item['asset_id'] or item['hostname']}={item['error']}" for item in skipped_devices[:5]),
                )
            _sync_compile_skip_alerts(collector_id, skipped_devices)
        elif is_primary_local:
            # A disabled primary local collector compiles to an empty target set.
            # Publishing this artifact removes old scrape targets from shared runtime.
            assignments = []
        else:
            raise HTTPException(status_code=409, detail="Disabled non-primary collectors cannot be compiled")
        assignment_count = len(assignments)
        validation_errors = validate_assignments(assignments)
        if validation_errors:
            raise HTTPException(status_code=422, detail={"code": "COMPILE_FAILED", "errors": validation_errors})
        version_row = conn.execute("SELECT COALESCE(MAX(config_version), 0) AS version FROM monitoring_config_versions WHERE collector_id = ?", (collector_id,)).fetchone()
        requested = body.config_version if body else None
        version = int(requested or ((version_row["version"] if version_row else 0) or 0) + 1)
        used_credentials = {str(item.get("credential_id") or "") for item in assignments}
        artifact_credentials = [item for item in inputs.credentials if str(item.get("id") or "") in used_credentials]
        collector_root = collector_artifact_root(_artifact_base_root(), collector_id)
        artifact = compile_artifact(
            assignments,
            collector_id=collector_id,
            config_version=version,
            credentials=artifact_credentials,
            modules=inputs.modules,
            variants=inputs.variants,
            servers=inputs.servers if collector_enabled else [],
            interface_profiles=inputs.interface_profiles,
            output_root=None,
        )
        validate_artifact(artifact)
        manifest = artifact["manifest"]
        latest_same = conn.execute(
            """SELECT config_version, status, artifact_path, manifest_json, checksum
                 FROM monitoring_config_versions
                WHERE collector_id = ?
                ORDER BY config_version DESC LIMIT 1""",
            (collector_id,),
        ).fetchone()
        reusable_artifact = False
        if not requested and latest_same and str(latest_same["checksum"] or "") == str(manifest.get("checksum") or ""):
            # The database can survive a lost/recreated artifact volume. Rebuild
            # a missing or damaged source rather than reusing its APPLIED row.
            try:
                if not latest_same["artifact_path"]:
                    raise CompileError("ARTIFACT_NOT_FOUND")
                source_manifest = validate_artifact(str(latest_same["artifact_path"] or ""))["manifest"]
                reusable_artifact = (
                    bool(latest_same["artifact_path"])
                    and source_manifest.get("collector_id") == collector_id
                    and int(source_manifest.get("config_version") or 0) == int(latest_same["config_version"])
                    and source_manifest.get("checksum") == manifest.get("checksum")
                )
            except (CompileError, OSError, ValueError, TypeError):
                reusable_artifact = False
        if reusable_artifact:
            compile_succeeded = True
            existing_manifest = _parse_json(latest_same["manifest_json"], manifest)
            already_applied = (
                str(latest_same["status"] or "").upper() == "APPLIED"
                and collector_artifact_is_current(
                    str(latest_same["artifact_path"]),
                    config_version=int(latest_same["config_version"]),
                    checksum=str(latest_same["checksum"]),
                    require_runtime=is_primary_local,
                )
            )
            return {
                "status": "UNCHANGED",
                "collector_id": collector_id,
                "config_version": int(latest_same["config_version"]),
                "assignment_count": assignment_count,
                "manifest": existing_manifest,
                "artifact_path": latest_same["artifact_path"] or "",
                "already_applied": already_applied,
                "skipped_devices": skipped_devices,
            }
        artifact = compile_artifact(
            assignments,
            collector_id=collector_id,
            config_version=version,
            credentials=artifact_credentials,
            modules=inputs.modules,
            variants=inputs.variants,
            servers=inputs.servers if collector_enabled else [],
            interface_profiles=inputs.interface_profiles,
            output_root=collector_root,
            use_version_subdir=True,
        )
        validate_artifact(artifact)
        manifest = artifact["manifest"]
        now = _now()
        config_id = f"config-{uuid.uuid4().hex[:16]}"
        conn.execute("UPDATE monitoring_collection_assignments SET enabled = 0, updated_at = ? WHERE collector_id = ?", (now, collector_id))
        for assignment in assignments:
            conn.execute(
                """INSERT INTO monitoring_collection_assignments
                   (id, asset_id, collector_id, module_variant_id, credential_id, auth_alias,
                    interval_seconds, scrape_timeout_seconds, enabled, source_type, source_plan_id,
                    assignment_hash, last_compiled_at, last_config_version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET enabled = 1, last_compiled_at = excluded.last_compiled_at,
                     last_config_version = excluded.last_config_version, updated_at = excluded.updated_at""",
                (assignment["id"], assignment["asset_id"], assignment["collector_id"], assignment["module_variant_id"], assignment.get("credential_id", ""), assignment.get("auth_alias", ""), assignment["interval_seconds"], assignment["scrape_timeout_seconds"], assignment["source_type"], assignment["source_plan_id"], assignment["assignment_hash"], now, version, now, now),
            )
        snapshot_json = json.dumps(artifact["snapshot"], ensure_ascii=False, sort_keys=True)
        # A compiled artifact is not Last Known Good until the collector
        # validation/publish step succeeds; the previous snapshot remains the
        # runtime fallback while this version is being reviewed.
        conn.execute("INSERT INTO monitoring_target_snapshots (id, collector_id, config_version, snapshot_json, checksum, is_last_known_good, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)", (f"snapshot-{uuid.uuid4().hex[:16]}", collector_id, version, snapshot_json, manifest["checksum"], now))
        conn.execute("INSERT INTO monitoring_config_versions (id, collector_id, config_version, status, artifact_path, manifest_json, checksum, created_at) VALUES (?, ?, ?, 'COMPILED', ?, ?, ?, ?)", (config_id, collector_id, version, artifact.get("artifact_path") or "", json.dumps(manifest, ensure_ascii=False), manifest["checksum"], now))
        conn.execute("UPDATE monitoring_collectors SET last_config_version = ?, last_config_status = 'COMPILED', updated_at = ? WHERE id = ?", (version, now, collector_id))
        conn.commit()
        _prune_collector_retention(
            conn,
            collector_id,
            collector_root,
            is_primary_local=is_primary_local,
            latest_version=version,
        )
        compile_succeeded = True
        _audit(_user, "MONITORING_CONFIG_COMPILED", f"Compiled monitoring config {collector_id} v{version}", target_type="monitoring_config", target_id=f"{collector_id}:{version}", details={"collector_id": collector_id, "config_version": version, "assignment_count": len(assignments), "duration_ms": round((time.perf_counter() - compile_started) * 1000, 2), "status": "COMPILED", "skipped_device_count": len(skipped_devices)})
        return {"status": "COMPILED", "collector_id": collector_id, "config_version": version, "assignment_count": len(assignments), "manifest": manifest, "artifact_path": artifact.get("artifact_path"), "skipped_devices": skipped_devices}
    except HTTPException:
        raise
    except CompileError as exc:
        conn.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Config compile failed: {exc}") from exc
    finally:
        metrics_registry.record_monitoring_compile(success=compile_succeeded, assignment_count=assignment_count)
        conn.close()


@router.post("/collectors/{collector_id}/rollback")
def rollback_collector(collector_id: str, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        collector = conn.execute(
            "SELECT id, site_id, enabled, collector_type FROM monitoring_collectors WHERE id = ?",
            (collector_id,),
        ).fetchone()
        if not collector:
            raise HTTPException(status_code=404, detail="Collector not found")
        collector_item = _dict(collector)
        _assert_collector_mutation_scope(conn, collector_item, _user)
        is_primary_local = _is_primary_local_collector(collector_item)

        rows = conn.execute("SELECT config_version FROM monitoring_config_versions WHERE collector_id = ? AND status IN ('APPLIED', 'COMPILED') ORDER BY config_version DESC LIMIT 2", (collector_id,)).fetchall()
        if len(rows) < 2:
            raise HTTPException(status_code=409, detail="No previous collector configuration is available")
        target = int(rows[1]["config_version"])
        current_config = conn.execute("SELECT artifact_path FROM monitoring_config_versions WHERE collector_id = ? AND config_version = ?", (collector_id, int(rows[0]["config_version"]))).fetchone()
        target_path = conn.execute("SELECT artifact_path FROM monitoring_config_versions WHERE collector_id = ? AND config_version = ?", (collector_id, target)).fetchone()
        artifact_path = str((current_config or {}).get("artifact_path") if hasattr(current_config, "get") else (current_config[0] if current_config else "") or "")
        target_artifact_path = str((target_path or {}).get("artifact_path") if hasattr(target_path, "get") else (target_path[0] if target_path else "") or "")
        if artifact_path and target_artifact_path:
            try:
                store = CollectorArtifactStore(
                    store_root_for_artifact(artifact_path),
                    create_runtime_dir=is_primary_local,
                )
                store.rollback(sync_runtime=is_primary_local)
            except ArtifactStoreError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            if is_primary_local:
                exporter_reload = _reload_snmp_exporter_config()
                vmagent_reload = _reload_vmagent_config()
            else:
                exporter_reload = None
                vmagent_reload = None
        else:
            exporter_reload = None
            vmagent_reload = None
        now = _now()
        conn.execute("UPDATE monitoring_config_versions SET status = 'ROLLED_BACK', rolled_back_at = ? WHERE collector_id = ? AND config_version > ?", (now, collector_id, target))
        conn.execute("UPDATE monitoring_config_versions SET status = 'APPLIED', applied_at = ? WHERE collector_id = ? AND config_version = ?", (now, collector_id, target))
        conn.execute("UPDATE monitoring_target_snapshots SET is_last_known_good = CASE WHEN config_version = ? THEN 1 ELSE 0 END WHERE collector_id = ?", (target, collector_id))
        conn.execute("UPDATE monitoring_collectors SET last_config_version = ?, last_config_status = 'ROLLED_BACK', updated_at = ? WHERE id = ?", (target, now, collector_id))
        conn.commit()
        _audit(_user, "MONITORING_CONFIG_ROLLED_BACK", f"Rolled back monitoring config {collector_id} to v{target}", target_type="monitoring_config", target_id=f"{collector_id}:{target}", details={"collector_id": collector_id, "config_version": target, "status": "ROLLED_BACK", "snmp_exporter_reload": exporter_reload, "vmagent_reload": vmagent_reload})
        return {
            "status": "ROLLED_BACK",
            "collector_id": collector_id,
            "config_version": target,
            "snmp_exporter_reload": exporter_reload,
            "vmagent_reload": vmagent_reload,
            "reload_status": {
                "snmp_exporter": exporter_reload,
                "vmagent": vmagent_reload,
            },
        }
    finally:
        conn.close()


@router.get("/collectors/{collector_id}/configs")
def list_collector_configs(collector_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT id, collector_id, config_version, status, artifact_path, manifest_json, checksum, error_code, error_message, created_at, applied_at, rolled_back_at FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC", (collector_id,)).fetchall()
        result = []
        for row in rows:
            item = _dict(row)
            item["manifest"] = _parse_json(item.pop("manifest_json", "{}"), {})
            result.append(item)
        return {"items": result}
    finally:
        conn.close()


@router.get("/collectors/{collector_id}/snapshot")
def collector_target_snapshot(collector_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        row = conn.execute(
            """SELECT collector_id, config_version, snapshot_json, checksum, is_last_known_good, created_at
                 FROM monitoring_target_snapshots
                WHERE collector_id = ?
                ORDER BY is_last_known_good DESC, config_version DESC LIMIT 1""",
            (collector_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collector target snapshot not found")
        item = _dict(row)
        item["targets"] = _parse_json(item.pop("snapshot_json", "[]"), [])
        return item
    finally:
        conn.close()


@router.post("/collectors/{collector_id}/publish")
def publish_collector(collector_id: str, _user=require_role("Operator")):
    check_conn = get_db_connection()
    try:
        collector = check_conn.execute(
            "SELECT id, site_id, enabled, collector_type FROM monitoring_collectors WHERE id = ?",
            (collector_id,),
        ).fetchone()
        if not collector:
            raise HTTPException(status_code=404, detail="Collector not found")
        collector_item = _dict(collector)
        _assert_collector_mutation_scope(check_conn, collector_item, _user)
    finally:
        check_conn.close()
    is_primary_local = _is_primary_local_collector(collector_item)
    if not _collector_is_enabled(collector_item.get("enabled")):
        if not is_primary_local:
            raise HTTPException(status_code=409, detail="Disabled non-primary collectors cannot be published")
        # Ensure a stale, previously active artifact cannot be republished after
        # the primary local collector has been disabled.
        compile_collector(collector_id, _user=_user)

    conn = get_db_connection()
    try:
        latest = conn.execute("SELECT config_version, artifact_path FROM monitoring_config_versions WHERE collector_id = ? ORDER BY config_version DESC LIMIT 1", (collector_id,)).fetchone()
        if not latest:
            raise HTTPException(status_code=409, detail="Compile a collector configuration before publishing")
        version = int(latest["config_version"])
        artifact_path = str(latest.get("artifact_path") or "") if hasattr(latest, "get") else str(latest[1] or "")
        if not artifact_path:
            raise HTTPException(status_code=409, detail="COLLECTOR_ARTIFACT_MISSING_RECOMPILE_REQUIRED")
        store_root = store_root_for_artifact(artifact_path)
        try:
            store = CollectorArtifactStore(store_root, create_runtime_dir=is_primary_local)
            store.publish(
                artifact_path,
                config_version=version,
                runtime_status="RELOAD_PENDING" if is_primary_local else "APPLIED",
                sync_runtime=is_primary_local,
            )
        except ArtifactStoreError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if is_primary_local:
            exporter_reload = _reload_snmp_exporter_config()
            vmagent_reload = _reload_vmagent_config()
            reload_status: dict[str, bool | None] = {
                "snmp_exporter": bool(exporter_reload),
                "vmagent": bool(vmagent_reload),
            }
            if not exporter_reload or not vmagent_reload:
                # Keep the runtime marker pending so a prior APPLIED database
                # row cannot make the next automatic sync skip this retry.
                raise HTTPException(
                    status_code=503,
                    detail={
                        "code": (
                            "SNMP_EXPORTER_RELOAD_PENDING"
                            if not exporter_reload
                            else "VMAGENT_RELOAD_PENDING"
                        ),
                        "artifact_written": True,
                        "config_version": version,
                        "reload_status": reload_status,
                    },
                )
            store.mark_runtime_applied(config_version=version)
        else:
            exporter_reload = None
            vmagent_reload = None
            reload_status = {"snmp_exporter": None, "vmagent": None}
        now = _now()
        conn.execute("UPDATE monitoring_config_versions SET status = 'APPLIED', applied_at = ? WHERE collector_id = ? AND config_version = ?", (now, collector_id, version))
        conn.execute("UPDATE monitoring_target_snapshots SET is_last_known_good = CASE WHEN config_version = ? THEN 1 ELSE 0 END WHERE collector_id = ?", (version, collector_id))
        conn.execute("UPDATE monitoring_collectors SET last_config_status = 'APPLIED', last_config_version = ?, last_config_applied_at = ?, updated_at = ? WHERE id = ?", (version, now, now, collector_id))
        conn.commit()
        _prune_collector_retention(
            conn,
            collector_id,
            store_root,
            is_primary_local=is_primary_local,
            latest_version=version,
        )
        _audit(_user, "MONITORING_CONFIG_PUBLISHED", f"Published monitoring config {collector_id} v{version}", target_type="monitoring_config", target_id=f"{collector_id}:{version}", details={"collector_id": collector_id, "config_version": version, "status": "APPLIED", "snmp_exporter_reload": exporter_reload, "vmagent_reload": vmagent_reload, "reload_status": reload_status})
        return {
            "status": "APPLIED",
            "collector_id": collector_id,
            "config_version": version,
            "snmp_exporter_reload": exporter_reload,
            "vmagent_reload": vmagent_reload,
            "reload_status": reload_status,
        }
    finally:
        conn.close()


@router.get("/metrics/latest")
def metrics_latest(asset_id: str, metric_key: str, provider: str | None = Query(default=None), _user=require_role("Viewer")):
    _assert_asset_visible(asset_id, _user)
    started = time.perf_counter()
    try:
        result = provider_from_environment(mode=provider).latest(asset_id=asset_id, metric_key=metric_key)
        metrics_registry.record_monitoring_query((time.perf_counter() - started) * 1000, success=result.get("status", "success") != "error")
        return result
    except ValueError as exc:
        metrics_registry.record_monitoring_query((time.perf_counter() - started) * 1000, success=False)
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/metrics/range")
def metrics_range(asset_id: str, metric_key: str, hours: int = Query(default=24, ge=1, le=720), step_seconds: int = Query(default=60, ge=1, le=86400), provider: str | None = Query(default=None), _user=require_role("Viewer")):
    _assert_asset_visible(asset_id, _user)
    end = datetime.now(timezone.utc)
    started = time.perf_counter()
    try:
        result = provider_from_environment(mode=provider).range(query=metric_key, metric_key=metric_key, asset_id=asset_id, start=end - timedelta(hours=hours), end=end, step_seconds=step_seconds)
        metrics_registry.record_monitoring_query((time.perf_counter() - started) * 1000, success=result.get("status", "success") != "error")
        return result
    except ValueError as exc:
        metrics_registry.record_monitoring_query((time.perf_counter() - started) * 1000, success=False)
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/metrics/device")
def metrics_device(asset_id: str, metric_key: str = "cpu_usage_percent", provider: str | None = Query(default=None), _user=require_role("Viewer")):
    provider_value = provider if isinstance(provider, str) else None
    return metrics_latest(asset_id=asset_id, metric_key=metric_key, provider=provider_value, _user=_user)


@router.get("/metrics/interface")
def metrics_interface(asset_id: str, metric_key: str = "interface_rx_bps", hours: int = Query(default=24, ge=1, le=720), provider: str | None = Query(default=None), _user=require_role("Viewer")):
    hours_value = hours if isinstance(hours, int) and not isinstance(hours, bool) else 24
    provider_value = provider if isinstance(provider, str) else None
    return metrics_range(asset_id=asset_id, metric_key=metric_key, hours=hours_value, provider=provider_value, _user=_user)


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
    if any(token in text for token in ("auth", "community", "wrong digest", "usm", "unauthorized")):
        return "AUTH_FAILED"
    if any(token in text for token in ("connection refused", "no route", "unreachable", "lookup ", "i/o timeout")):
        return "NETWORK_UNREACHABLE"
    return "EXPORTER_ERROR"


def _vmagent_target_module(target: Mapping[str, Any]) -> str:
    discovered = target.get("discoveredLabels")
    if isinstance(discovered, Mapping):
        module = str(discovered.get("nexora_module") or discovered.get("__param_module") or "").strip()
        if module:
            return module
    labels = target.get("labels")
    if isinstance(labels, Mapping):
        module = str(labels.get("__param_module") or labels.get("nexora_module") or "").strip()
        if module:
            return module
    scrape_url = str(target.get("scrapeUrl") or "").strip()
    if scrape_url:
        try:
            values = parse_qs(urlparse(scrape_url).query).get("module")
            if values and values[0]:
                return str(values[0]).strip()
        except ValueError:
            pass
    return ""


def _valid_scrape_timestamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        if value.year <= 1:
            return None
        return value.isoformat()
    text = str(value or "").strip()
    if not text or text.startswith("0001-01-01"):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.year <= 1:
            return None
        return text
    except ValueError:
        return None


def _load_hardware_collection_status(conn, device_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Summarize latest Python hardware poller/discovery status per device_id."""
    unique_ids = sorted({str(item or "").strip() for item in device_ids if str(item or "").strip()})
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    status_by_device: dict[str, dict[str, Any]] = {}
    try:
        sensor_rows = conn.execute(
            f"""SELECT device_id,
                       MAX(last_sample_at) AS last_sample_at,
                       COUNT(*) AS sensor_count
                  FROM snmp_hardware_sensors
                 WHERE device_id IN ({placeholders})
                   AND COALESCE(lifecycle_status, 'active') = 'active'
                   AND COALESCE(last_quality, '') = 'good'
                 GROUP BY device_id""",
            tuple(unique_ids),
        ).fetchall()
        for row in sensor_rows:
            item = _dict(row)
            dev_id = str(item.get("device_id") or "")
            if dev_id:
                status_by_device[dev_id] = {
                    "last_sample_at": item.get("last_sample_at"),
                    "sensor_count": int(item.get("sensor_count") or 0),
                }
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass

    try:
        run_rows = conn.execute(
            f"""SELECT DISTINCT ON (device_id)
                       device_id, status, reason_code, finished_at
                  FROM snmp_hardware_discovery_runs
                 WHERE device_id IN ({placeholders})
                 ORDER BY device_id, finished_at DESC NULLS LAST, started_at DESC""",
            tuple(unique_ids),
        ).fetchall()
        for row in run_rows:
            item = _dict(row)
            dev_id = str(item.get("device_id") or "")
            if dev_id:
                entry = status_by_device.setdefault(dev_id, {})
                entry["discovery_status"] = str(item.get("status") or "").lower()
                entry["discovery_reason_code"] = str(item.get("reason_code") or "")
                entry["discovery_finished_at"] = item.get("finished_at")
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    return status_by_device


@router.get("/collection-health")
def collection_health(collector_id: str | None = Query(default=None), _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        clauses, params = ["1=1"], []
        monitoring_scope = _asset_scope(conn, _user)
        scope_sql, scope_params = _device_scope_filter(monitoring_scope, "d")
        if scope_sql:
            clauses.append(scope_sql)
            params.extend(scope_params)
        if collector_id:
            clauses.append("a.collector_id = ?")
            params.append(collector_id)
        rows = conn.execute(
            f"""SELECT a.id, a.asset_id, a.collector_id, a.module_variant_id, a.interval_seconds, a.enabled,
                       a.last_compiled_at, d.id AS device_id, d.status AS device_health,
                       COALESCE(v.variant_key, '') AS variant_key,
                       cs.status AS collection_status, cs.last_attempt_at, cs.last_success_at,
                       cs.duration_ms, cs.consecutive_failures, cs.error_code
                FROM monitoring_collection_assignments a
                JOIN devices d ON COALESCE(NULLIF(d.asset_id, ''), d.id) = a.asset_id
                LEFT JOIN snmp_module_variants v ON v.id = a.module_variant_id
                LEFT JOIN LATERAL (
                    SELECT status, last_attempt_at, last_success_at, duration_ms, consecutive_failures, error_code
                      FROM device_collection_status
                     WHERE device_id = d.id
                       AND collector LIKE 'snmp_%'
                       AND LOWER(COALESCE(status, '')) NOT IN ('skipped', 'unsupported')
                       AND LOWER(COALESCE(error_code, '')) NOT IN (
                           'librenms_interface_rule_unsupported',
                           'hardware_sampling_scheduled',
                           'snmp_collection_disabled'
                       )
                     ORDER BY updated_at DESC LIMIT 1
                ) cs ON TRUE
               WHERE {' AND '.join(clauses)}
               ORDER BY a.collector_id, a.asset_id, a.module_variant_id""",
            tuple(params),
        ).fetchall()
        records = [_dict(row) for row in rows]
        has_primary_local = any(
            str(item.get("collector_id") or "") == PRIMARY_LOCAL_COLLECTOR_ID
            for item in records
        )
        vmagent_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
        vmagent_by_asset_untyped: dict[str, dict[str, Any]] = {}
        if has_primary_local:
            vmagent_ok, active_targets = _fetch_vmagent_active_targets()
            if vmagent_ok:
                for target in active_targets:
                    labels = target.get("labels") if isinstance(target.get("labels"), Mapping) else {}
                    discovered = target.get("discoveredLabels") if isinstance(target.get("discoveredLabels"), Mapping) else {}
                    target_asset_id = str(
                        labels.get("asset_id") or discovered.get("nexora_asset_id") or ""
                    ).strip()
                    if not target_asset_id:
                        continue
                    module_key = _vmagent_target_module(target)
                    if module_key:
                        vmagent_by_pair[(target_asset_id, module_key)] = target
                    else:
                        vmagent_by_asset_untyped.setdefault(target_asset_id, target)

        hardware_status_map = _load_hardware_collection_status(
            conn,
            [str(item.get("device_id") or "") for item in records],
        )

        items = []
        for item in records:
            device_id = str(item.pop("device_id", "") or "")
            variant_key = str(item.pop("variant_key", "") or "")
            raw_status = str(item.pop("collection_status", "") or "").strip().lower()
            raw_error = str(item.pop("error_code", "") or "").strip()
            if raw_status in {"skipped", "unsupported"} or raw_error.lower() in _RETIRED_COLLECTION_ERROR_CODES:
                raw_error = ""
                raw_status = ""
            item["error_code"] = raw_error or ("COLLECTION_FAILED" if raw_status == "failed" else "")

            matched_target = None
            if str(item.get("collector_id") or "") == PRIMARY_LOCAL_COLLECTOR_ID:
                asset_key = str(item.get("asset_id") or "")
                matched_target = (
                    vmagent_by_pair.get((asset_key, variant_key))
                    if variant_key
                    else None
                ) or vmagent_by_asset_untyped.get(asset_key)

            if matched_target is not None:
                target_health = str(matched_target.get("health") or "").strip().lower()
                scrape_ts = _valid_scrape_timestamp(matched_target.get("lastScrape"))
                raw_duration = matched_target.get("lastScrapeDuration")
                if raw_duration is not None:
                    try:
                        item["duration_ms"] = round(float(raw_duration) * 1000.0, 2)
                    except (TypeError, ValueError):
                        pass
                if target_health == "up" and scrape_ts:
                    item["last_success_at"] = scrape_ts
                    item["last_attempt_at"] = scrape_ts
                    item["error_code"] = ""
                    item["consecutive_failures"] = 0
                elif target_health == "down":
                    if scrape_ts:
                        item["last_attempt_at"] = scrape_ts
                    item["error_code"] = _classify_vmagent_scrape_error(matched_target.get("lastError"))
                    item["consecutive_failures"] = max(1, int(item.get("consecutive_failures") or 0))
            else:
                hw = hardware_status_map.get(device_id)
                if hw:
                    hw_sample_ts = _valid_scrape_timestamp(hw.get("last_sample_at"))
                    hw_discovery_ts = _valid_scrape_timestamp(hw.get("discovery_finished_at"))
                    hw_discovery_status = str(hw.get("discovery_status") or "").lower()
                    if hw_sample_ts and not item.get("last_success_at"):
                        item["last_success_at"] = hw_sample_ts
                        item["last_attempt_at"] = item.get("last_attempt_at") or hw_sample_ts
                        item["error_code"] = ""
                    elif hw_discovery_status in {"discovered", "ok", "success", "partial"} and hw_discovery_ts and not item.get("last_success_at"):
                        item["last_success_at"] = hw_discovery_ts
                        item["last_attempt_at"] = item.get("last_attempt_at") or hw_discovery_ts
                    elif hw_discovery_status == "failed" and not item.get("error_code"):
                        reason_code = str(hw.get("discovery_reason_code") or "").strip().upper()
                        item["error_code"] = reason_code or "TIMEOUT"
                        item["last_attempt_at"] = item.get("last_attempt_at") or hw_discovery_ts

            classified = classify_collection_health(item)
            if device_id in hardware_status_map:
                classified["hardware_status"] = hardware_status_map[device_id]
            items.append(classified)
        return {"items": items, "summary": summarize_collection_health(items), "provider": str(os.environ.get("MONITORING_METRIC_BACKEND", "native")).lower()}
    finally:
        conn.close()


@router.get("/reports/data")
def get_monitoring_report_data(
    report_type: str = Query(default="interfaces"),
    keyword: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    site: str | None = Query(default=None),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None),
    min_util: float | None = Query(default=None),
    has_errors: bool | None = Query(default=None),
    high_load_only: bool | None = Query(default=None),
    isp: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    _user=require_role("Viewer"),
):
    if report_type not in {"interfaces", "devices", "outbound"}:
        raise HTTPException(status_code=422, detail="Unsupported monitoring report type")
    scope_filters = _validated_report_scope_filters(_user)
    filters = {
        **scope_filters,
        "keyword": keyword,
        "vendor": vendor,
        "site": site,
        "role": role,
        "status": status,
        "min_util": min_util,
        "has_errors": has_errors,
        "high_load_only": high_load_only,
        "isp": isp,
        "target_type": target_type,
    }
    if report_type == "devices":
        result = fetch_devices_report_data(filters=filters)
    elif report_type == "outbound":
        result = fetch_outbound_report_data(filters=filters)
    else:
        result = fetch_interfaces_report_data(filters=filters)
    summary = result.get("summary") or {}
    items = result.get("items") or []
    scope_restricted = _report_scope_is_restricted(scope_filters)
    empty_scope = scope_restricted and _report_scope_is_empty(scope_filters)
    total = result.get("total", summary.get("total_interfaces", summary.get("total_devices", summary.get("total_probes", 0))))
    qualities = [str(item.get("sample_quality") or "unknown").lower() for item in items]
    has_metric_error = any(
        quality == "error"
        or any(str(value).lower() == "error" for value in (item.get("metric_quality") or {}).values())
        for item, quality in zip(items, qualities)
    )
    if empty_scope:
        data_source_status = "empty_scope"
    elif not total:
        data_source_status = "no_matching_records"
    elif qualities and all(quality == "no_data" for quality in qualities):
        data_source_status = "no_data"
    elif qualities and all(quality == "stale" for quality in qualities):
        data_source_status = "stale"
    elif has_metric_error and not any(quality == "current" for quality in qualities):
        data_source_status = "error"
    elif any(quality != "current" for quality in qualities):
        data_source_status = "partial"
    else:
        data_source_status = "current"
    result["schema_version"] = 2
    result["queried_at"] = result.get("queried_at") or result.get("generated_at")
    result["scope_restricted"] = scope_restricted
    result["empty_scope"] = empty_scope
    result["no_matching_records"] = bool(not empty_scope and not total)
    result["telemetry_error"] = has_metric_error
    result["data_source_status"] = data_source_status
    return result


@router.get("/export/interfaces")
def export_interfaces_report(
    format: str = Query(default="xlsx"),
    keyword: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    site: str | None = Query(default=None),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None),
    min_util: float | None = Query(default=None),
    has_errors: bool | None = Query(default=None),
    _user=require_role("Viewer"),
):
    filters = {
        **_validated_report_scope_filters(_user),
        "keyword": keyword,
        "vendor": vendor,
        "site": site,
        "role": role,
        "status": status,
        "min_util": min_util,
        "has_errors": has_errors,
    }
    content, filename, media_type = generate_interfaces_report(format_type=format, filters=filters)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/export/devices")
def export_devices_report(
    format: str = Query(default="xlsx"),
    keyword: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    site: str | None = Query(default=None),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None),
    high_load_only: bool | None = Query(default=None),
    _user=require_role("Viewer"),
):
    filters = {
        **_validated_report_scope_filters(_user),
        "keyword": keyword,
        "vendor": vendor,
        "site": site,
        "role": role,
        "status": status,
        "high_load_only": high_load_only,
    }
    content, filename, media_type = generate_devices_report(format_type=format, filters=filters)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/export/outbound")
def export_outbound_report(
    format: str = Query(default="xlsx"),
    keyword: str | None = Query(default=None),
    isp: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    _user=require_role("Viewer"),
):
    filters = {
        **_validated_report_scope_filters(_user),
        "keyword": keyword,
        "isp": isp,
        "target_type": target_type,
    }
    content, filename, media_type = generate_outbound_report(format_type=format, filters=filters)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/shadow-comparisons")
def shadow_comparisons(asset_id: str | None = Query(default=None), metric_key: str | None = Query(default=None), limit: int = Query(default=100, ge=1, le=1000), _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        clauses, params = ["1=1"], []
        monitoring_scope = _asset_scope(conn, _user)
        scope_sql, scope_params = _device_scope_filter(monitoring_scope, "d")
        if scope_sql:
            clauses.append(scope_sql)
            params.extend(scope_params)
        if asset_id:
            clauses.append("(s.asset_id = ? OR d.id = ?)")
            params.extend([asset_id, asset_id])
        if metric_key:
            clauses.append("s.metric_key = ?")
            params.append(metric_key)
        params.append(limit)
        rows = conn.execute(
            f"""SELECT s.id, s.asset_id, s.metric_key, s.native_value, s.vm_value, s.delta,
                       s.tolerance, s.status, s.sampled_at
                  FROM monitoring_shadow_comparisons s
                  LEFT JOIN devices d ON COALESCE(NULLIF(d.asset_id, ''), d.id) = s.asset_id
                 WHERE {' AND '.join(clauses)}
                 ORDER BY s.sampled_at DESC LIMIT ?""",
            tuple(params),
        ).fetchall()
        return {"items": [_dict(row) for row in rows]}
    finally:
        conn.close()


@router.post("/shadow-comparisons/run")
def run_shadow_compare(asset_id: str, _user=require_role("Operator")):
    _assert_asset_visible(asset_id, _user)
    provider = provider_from_environment(mode="shadow")
    if not isinstance(provider, ShadowMetricProvider):
        raise HTTPException(status_code=500, detail="Shadow provider is unavailable")
    return {"asset_id": asset_id, "items": provider.compare_metrics(asset_id=asset_id)}
